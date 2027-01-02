"""Mixer: tracce -> bus -> somma prima del master, più riverbero ed eco.

Si va avanti a blocchi di pochi secondi su tutte le tracce insieme: in memoria c'è un blocco per traccia e il
risultato, mai i brani interi. Ogni stadio tiene il proprio stato, quindi la misura del blocco non cambia il suono.
"""
import math
import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import soundfile

from comune.avanzamento import Avanza, muto
from comune.errori import ErroreLavoro
from comune.schema import BUS

from .io_audio import vuoto
from .effetti import (FS, Attesa, Catena, Chiave, Convolutore, Eco, Lettore, Stadio, Volume, arrotonda, entra, impulso_riverbero, livello,
                      comandato, stadi_dinamica, stadi_traccia)

BLOCCO = 5 * FS             # campioni per giro: con molte tracce un giro resta sotto i 2 s fra due chiamate ad `avanza`
CODA_MAX = 3 * FS
RINCORSA_MAX = 10 * FS      # quanto si parte prima di `da`, perché compressori e code arrivino già «caldi»
FILI = min(8, os.cpu_count() or 1)


class _File:
    """WAV aperto, letto a caso; zeri prima dell'inizio e dopo la fine."""

    def __init__(self, percorso: Path):
        try:
            self._f = soundfile.SoundFile(str(percorso))
        except (soundfile.SoundFileError, OSError) as e:
            raise ErroreLavoro("il file di una traccia non si apre") from e
        self.campioni, self.canali = self._f.frames, self._f.channels
        if self._f.samplerate != FS or self.canali not in (1, 2):
            self.chiudi()
            raise ErroreLavoro("una traccia non è a 48 kHz mono o stereo")

    def __call__(self, inizio: int, n: int) -> np.ndarray:
        y = np.zeros((n, self.canali))
        a, b = max(inizio, 0), min(inizio + n, self.campioni)
        if b > a:
            try:
                self._f.seek(a)
                d = entra(self._f.read(b - a, dtype="float32", always_2d=True))
            except soundfile.SoundFileError as e:
                raise ErroreLavoro("il file di una traccia non si legge fino in fondo") from e
            y[a - inizio:a - inizio + len(d)] = d
        return y

    def chiudi(self) -> None:
        self._f.close()


class _Traccia:
    """Una traccia che esce già trattata, stereo e in pari col brano, un blocco dopo l'altro."""

    def __init__(self, leggi: Lettore, p: dict, inizio: int = 0, chiave: Chiave | None = None):
        self._leggi, self._segno = leggi, -1.0 if p["inverti_fase"] else 1.0
        self._pos = inizio - arrotonda(p["ritardo_ms"] * 48)
        self.catena = stadi_traccia(p, inizio, chiave)
        self._scarta = self.catena.lat

    def prossimo(self, n: int) -> np.ndarray:
        tanti = n + self._scarta
        x = self._leggi(self._pos, tanti)
        self._pos += tanti
        if self._segno < 0:
            x = -x
        y = self.catena.elabora(x)[self._scarta:]
        self._scarta = 0
        return y


def _chiave(leggi: Lettore, p: dict, inizio: int = 0) -> Chiave:
    """La traccia che comanda, com'è registrata ma al suo posto nel tempo. Vuole un lettore tutto suo: i fili sono tanti."""
    pos = inizio - arrotonda(p["ritardo_ms"] * 48)

    def prossimi(n: int) -> np.ndarray:
        nonlocal pos
        x = leggi(pos, n)
        pos += n
        return x
    return prossimi


def tratta_traccia(audio: np.ndarray, p: dict, *, comando: tuple[Path, dict] | None = None, avanza: Avanza = muto) -> np.ndarray:
    """Tutta la catena della traccia (volume, automazione e pan compresi), stereo, lunga uguale. Ignora muto e solo.
    `comando` = (file, parametri) della traccia che comanda il compressore."""
    audio = np.asarray(audio)
    if audio.ndim == 1:
        audio = audio[:, None]
    n = len(audio)

    def leggi(inizio: int, quanti: int) -> np.ndarray:
        y = np.zeros((quanti, audio.shape[1]))
        a, b = max(inizio, 0), min(inizio + quanti, n)
        if b > a:
            y[a - inizio:b - inizio] = entra(audio[a:b])
        return y

    capo = _File(comando[0]) if comando else None
    try:
        t = _Traccia(leggi, p, chiave=_chiave(capo, comando[1]) if capo else None)
        fuori = vuoto((n, 2))
        for i in range(0, n, BLOCCO):
            fuori[i:i + BLOCCO] = t.prossimo(min(BLOCCO, n - i))
            avanza(min(1.0, (i + BLOCCO) / n))
        return fuori
    finally:
        if capo:
            capo.chiudi()


def suonano(parametri: dict) -> list[str]:
    """Le tracce che si sentono: con almeno un «solo» (suo o del gruppo), soltanto quelle; il muto vince sempre.
    Il muto di un gruppo zittisce le sue tracce, mandate comprese."""
    tracce, bus = parametri["tracce"], parametri["bus"]
    solo = any(x["solo"] for x in (*tracce.values(), *bus.values()))
    return [i for i, t in tracce.items() if not t["mute"] and not bus.get(t["bus"], {}).get("mute")
            and (not solo or t["solo"] or bus.get(t["bus"], {}).get("solo"))]


def _bus(p: dict, chiave: Chiave | None = None) -> Catena:
    s: list[Stadio] = stadi_dinamica(p, chiave)
    if p["gain_db"] != 0:
        s.append(Volume(p["gain_db"], []))
    return Catena(s)


def mixa(file: dict[int, Path], parametri: dict, da: float = 0.0, a: float | None = None, *, avanza: Avanza = muto,
         info: dict | None = None, blocco: int = BLOCCO) -> np.ndarray:
    """Il mix prima del master, (n, 2) float32.

    `file` = {traccia_id: WAV 48 kHz}. Con `a=None` va fino in fondo e aggiunge la coda di riverbero, eco e ritardi
    (al massimo 3 s, finché supera -60 dBFS, sfumata); con `a` esce lungo esattamente a-da.
    `info`, se dato, riceve {"riduzioni": {"<traccia>"|"<bus>": dB massimi tolti dal compressore}}.
    """
    tracce = parametri["tracce"]
    percorsi = {str(k): v for k, v in file.items()}
    if not percorsi:
        raise ErroreLavoro("il brano non ha tracce")
    if any(i not in percorsi for i in suonano(parametri)):
        raise ErroreLavoro("manca il file di una traccia")
    lettori: dict[str, _File] = {}
    try:
        for i, f in percorsi.items():
            lettori[i] = _File(f)
        brano = max(f.campioni for f in lettori.values())
        primo = max(0, arrotonda(da * FS))
        ultimo = brano if a is None else arrotonda(a * FS)
        if ultimo <= primo:
            raise ErroreLavoro("il tratto da mixare è vuoto")
        attive = [i for i in suonano(parametri) if i in lettori]
        for dove, p in (*((i, tracce[i]) for i in attive), *parametri["bus"].items()):
            capo = comandato(p)
            if capo is not None:
                if str(capo) not in percorsi:
                    raise ErroreLavoro("manca la traccia che comanda un compressore")
                lettori["comando " + dove] = _File(percorsi[str(capo)])
        # con la dissolvenza in uscita il brano finisce dove finiscono le tracce: la coda suonerebbe dopo il silenzio
        if a is None and ((parametri.get("master") or {}).get("dissolvenza") or {}).get("fine_s"):
            a = brano / FS
        fuori = _somma(lettori, attive, parametri, primo, ultimo, CODA_MAX if a is None else 0, blocco, avanza, info)
    finally:
        for f in lettori.values():
            f.chiudi()
    return _accorcia(fuori, ultimo - primo) if a is None else fuori


def _somma(lettori, attive, parametri, primo, ultimo, coda, blocco, avanza, info) -> np.ndarray:
    tracce = parametri["tracce"]
    partenza = max(0, primo - RINCORSA_MAX)

    def chiave(dove: str, p: dict) -> Chiave | None:
        f = lettori.get("comando " + dove)
        return _chiave(f, tracce[str(comandato(p))], partenza) if f else None
    voci = {i: _Traccia(lettori[i], tracce[i], partenza, chiave(i, tracce[i])) for i in attive}
    usati = [b for b in BUS if any(tracce[i]["bus"] == b for i in attive)]
    bus = {b: _bus(parametri["bus"][b], chiave(b, parametri["bus"][b])) for b in usati}

    # ogni strada verso il master esce con lo stesso ritardo: chi ne ha meno aspetta
    lat = max((c.lat for c in bus.values()), default=0)
    pari = {b: Attesa(lat - c.lat) for b, c in bus.items()}
    diretto = Attesa(lat)
    mandate = {}
    for nome in ("riverbero", "eco"):
        livelli = {i: livello(tracce[i]["mandate"][nome + "_db"]) for i in attive}
        p = parametri[nome]
        if p["attivo"] and livello(p["livello_db"]) and any(livelli.values()):
            stadio = Convolutore(impulso_riverbero(p) * livello(p["livello_db"])) if nome == "riverbero" else Eco(p)
            mandate[nome] = (livelli, stadio)

    n = ultimo - primo + coda
    fuori = vuoto((n, 2))
    pos, fine = partenza - lat, ultimo + coda       # pos = posizione nel brano del prossimo campione in uscita
    totale = fine - pos
    avanza(0.0, "mixo le tracce")
    with ThreadPoolExecutor(FILI) as fili:
        while pos < fine:
            m = min(blocco, fine - pos)
            somme = {b: np.zeros((m, 2)) for b in usati}
            dritto = np.zeros((m, 2))
            invii = {k: np.zeros((m, 2)) for k in mandate}
            for i, y in zip(attive, fili.map(lambda i: voci[i].prossimo(m), attive)):   # ordine fisso: somma ripetibile
                dest = tracce[i]["bus"]
                (dritto if dest == "master" else somme[dest]).__iadd__(y)
                for k, (livelli, _) in mandate.items():
                    if livelli[i]:
                        invii[k] += y * livelli[i]
                avanza((pos - partenza + lat) / totale)
            compiti = [fili.submit(lambda b=b: pari[b].elabora(bus[b].elabora(somme[b]))) for b in usati]
            compiti += [fili.submit(s.elabora, invii[k]) for k, (_, s) in mandate.items()]
            for c in compiti[len(usati):]:
                dritto += c.result()
            tutto = diretto.elabora(dritto)
            for c in compiti[:len(usati)]:
                tutto = tutto + c.result()
            salta = max(0, primo - pos)
            if salta < m:
                fuori[pos + salta - primo:pos + m - primo] = tutto[salta:]
            pos += m
            avanza((pos - partenza + lat) / totale)
    if info is not None:
        r = {i: round(voci[i].catena.riduzione, 2) for i in attive if tracce[i]["compressore"]["attivo"]}
        r |= {b: round(bus[b].riduzione, 2) for b in usati if parametri["bus"][b]["compressore"]["attivo"]}
        info["riduzioni"] = r
    return fuori


def _accorcia(x: np.ndarray, brano: int) -> np.ndarray:
    """Tiene la coda finché supera -60 dBFS (più un soffio) e la sfuma, così non finisce con uno scalino."""
    forti = np.flatnonzero(np.abs(x[brano:]).max(axis=1) > 1e-3)
    if not len(forti):
        return x[:brano]
    resta = min(len(x) - brano, int(forti[-1]) + 1 + FS // 20)
    x = x[:brano + resta]
    # coda già spenta: 50 ms; coda interrotta dal limite di 3 s: un secondo
    sfuma = min(resta, FS // 20 if resta < CODA_MAX else FS)
    x[-sfuma:] *= (0.5 + 0.5 * np.cos(math.pi * np.arange(1, sfuma + 1) / sfuma)).astype(np.float32)[:, None]
    return x
