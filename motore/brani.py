"""Trovare i brani in un live o in una prova, e ritagliarli da una o più registrazioni.

`trova` guarda il file quattro volte al secondo: quanto è forte, quanto c'è sotto i 110 Hz (cassa e basso: a parlare
non ci arriva nessuno), quante micropause ha (il parlato ne è pieno), quanto somiglia a un fruscio (gli applausi).
Ne esce la probabilità che sia musica; poi contano le pause. Sono proposte: i bordi si ritoccano a orecchio.
"""
import math
from pathlib import Path

import numpy as np
from scipy import fft as sfft
from scipy.ndimage import uniform_filter1d
from scipy.signal import sosfilt

from comune import percorsi
from comune.archivio import TracciaNuova
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro
from comune.onda import info_wav
from comune.schema import DURATA_MAX_BRANO_S

from . import allinea as _allinea
from . import analisi, io_audio

FS = 48000
_PASSO = 1200                   # 25 ms: il quadro più piccolo
_GRUPPO = 10                    # 10 quadri = 0,25 s: una riga di misure
_RIGA_S = _PASSO * _GRUPPO / FS
_PIANO_S = 40.0                 # quanto può durare un'introduzione (o un finale) molto più piano del resto
_PRIMA_S, _DOPO_S = 2.0, 4.0    # aria lasciata prima dell'attacco e dopo l'ultimo suono


def _it(v: float, cifre: int = 0) -> str:
    return f"{v:.{cifre}f}".replace(".", ",").replace("-", "−")


def _ora(s: float) -> str:
    s = round(s)
    return f"{s // 3600}:{s // 60 % 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60}:{s % 60:02d}"


# ------------------------------------------------------------------------------ misure nel tempo
def _misure(percorso: Path, avanza: Avanza) -> dict[str, np.ndarray]:
    """Per ogni quarto di secondo: livello, bassi, piattezza, micropause; più le energie K ogni 100 ms."""
    info = info_wav(percorso)
    n_fft = 2048
    finestra = np.hanning(n_fft).astype(np.float32)
    freq = np.arange(n_fft // 2 + 1) * FS / n_fft
    gravi, tutto, alte = (freq >= 35) & (freq < 110), (freq >= 35) & (freq < 12000), (freq >= 500) & (freq < 9000)
    stato = np.zeros((2, 2, info.canali))
    coda, coda_k = np.zeros((0, info.canali), np.float32), np.zeros((0, info.canali))
    parti = {k: [] for k in ("energia", "gravi", "piatto", "quarti")}
    letti = 0
    for x in io_audio.blocchi(percorso, 20.0):
        letti += len(x)
        k, stato = sosfilt(analisi.FILTRO_K, x.astype(np.float64), axis=0, zi=stato)
        k = np.concatenate([coda_k, k])
        n = len(k) // 4800
        parti["quarti"].append((k[:n * 4800].reshape(n, 4800, -1) ** 2).mean(axis=1).sum(axis=1))
        coda_k = k[n * 4800:]
        x = np.concatenate([coda, x])
        n = max(0, (len(x) - n_fft) // _PASSO + 1)
        if n:
            potenza = 0.0
            for c in range(info.canali):            # canali separati: in controfase la somma mentirebbe
                q = np.lib.stride_tricks.sliding_window_view(x[:, c], n_fft)[::_PASSO][:n]
                s = sfft.rfft(q * finestra, axis=1, workers=4)
                potenza = potenza + (s.real ** 2 + s.imag ** 2) / info.canali
            potenza = potenza * 2 / (n_fft * float((finestra ** 2).sum()))
            parti["energia"].append(potenza[:, tutto].sum(axis=1))
            parti["gravi"].append(potenza[:, gravi].sum(axis=1))
            a = potenza[:, alte] + 1e-14
            parti["piatto"].append(np.exp(np.log(a).mean(axis=1)) / a.mean(axis=1))
        coda = x[n * _PASSO:]
        avanza(letti / max(1, info.campioni), "ascolto la registrazione")
    if not parti["energia"]:
        raise ErroreLavoro("la registrazione è troppo corta")
    e, g, f = (np.concatenate(parti[k]).astype(np.float64) for k in ("energia", "gravi", "piatto"))
    m = max(1, len(e) // _GRUPPO)
    if len(e) < _GRUPPO:
        e, g, f = (np.resize(v, _GRUPPO) for v in (e, g, f))
    e4, g4, f4 = (v[:m * _GRUPPO].reshape(m, _GRUPPO) for v in (e, g, f))
    # micropause: quadri da 25 ms molto sotto la media dei 2 secondi intorno
    media = uniform_filter1d(e, 81, mode="nearest")
    buchi = (e < 0.1 * media)[:m * _GRUPPO].reshape(m, _GRUPPO).mean(axis=1)
    return {"livello": analisi.db(e4.mean(axis=1)), "gravi": g4.mean(axis=1), "energia": e4.mean(axis=1),
            "piatto": f4.mean(axis=1), "buchi": buchi, "quarti": np.concatenate(parti["quarti"])}


def _musica(m: dict[str, np.ndarray]) -> tuple[np.ndarray, np.ndarray]:
    """Punteggio per riga (positivo = musica) e livello tipico della musica in quel punto della registrazione."""
    def liscio(v: np.ndarray, secondi: float = 1.5) -> np.ndarray:
        return uniform_filter1d(v, int(secondi / _RIGA_S), mode="nearest")

    energia = liscio(m["energia"])
    livello = analisi.db(energia)
    gravi = 10 * np.log10((liscio(m["gravi"]) + 1e-14) / (energia + 1e-13))
    vivi = livello > -90
    if not vivi.any():
        return np.full(len(livello), -5.0), np.full(len(livello), -90.0)
    # quanto è forte la musica qui: il livello alto delle righe che hanno anche cassa e basso
    con_gravi = vivi & (gravi > -15)
    buone = con_gravi if con_gravi.sum() > 40 else vivi
    generale = float(np.percentile(livello[buone], 75))
    # una parte del concerto può stare 10 dB sotto il resto: il metro segue il livello locale (±5 minuti)
    capi, largo_m = np.arange(0, len(livello), 40), int(300 / _RIGA_S)
    locali = []
    for i in capi:
        v = livello[max(0, i - largo_m):i + largo_m][buone[max(0, i - largo_m):i + largo_m]]
        locali.append(np.percentile(v, 75) if len(v) > 240 else generale)
    forte = np.interp(np.arange(len(livello)), capi, np.clip(locali, generale - 14, generale))
    p = 1.2 * np.clip((livello - (forte - 13)) / 4, -3, 2)
    p += np.clip((gravi + 13) / 4, -1.5, 1.2)
    p -= np.clip((liscio(m["buchi"], 3) - 0.22) / 0.12, -0.6, 1.5)
    fruscio = (liscio(m["piatto"], 3) > 0.35) & (gravi < -15)              # applausi: pieni di alti, senza bassi
    p -= 1.5 * fruscio
    p[~vivi] = -5
    return p, forte


def _stati(p: np.ndarray, cambio: float) -> np.ndarray:
    """Viterbi a due stati: cambiare idea costa `cambio`, così un colpo isolato o una sospensione non spezzano."""
    n = len(p)
    scelta = np.zeros((n, 2), np.int8)
    v = np.array([-p[0], p[0]]) / 2
    for i in range(1, n):
        da0, da1 = (v[0], v[1] - cambio), (v[0] - cambio, v[1])
        scelta[i] = int(da0[1] > da0[0]), int(da1[1] >= da1[0])
        v = np.array([max(da0) - p[i] / 2, max(da1) + p[i] / 2])
    s = np.zeros(n, bool)
    k = int(v[1] > v[0])
    for i in range(n - 1, -1, -1):
        s[i] = k
        k = scelta[i][k]
    return s


def _corse(s: np.ndarray) -> list[tuple[int, int]]:
    d = np.diff(np.concatenate([[0], s.astype(np.int8), [0]]))
    return list(zip(np.flatnonzero(d == 1).tolist(), np.flatnonzero(d == -1).tolist()))


# ------------------------------------------------------------------------------ proposte
def trova(percorso: Path, sensibilita: float = 0.5, durata_min_s: float = 90, durata_max_s: float = 900, *,
          avanza: Avanza = muto) -> dict:
    """`sensibilita` 0..1: più alta = bastano pause più corte per separare due brani (da 12 a 2,5 secondi)."""
    m = _misure(percorso, fetta(avanza, 0, 0.95))
    totale = info_wav(percorso).durata_s
    p, forte = _musica(m)
    livello = m["livello"]
    n = len(livello)
    pausa = 12.0 * (2.5 / 12.0) ** sensibilita
    corse = _corse(_stati(p, 14.0 - 8.0 * sensibilita))

    def vuoto(a: int, b: int) -> float:
        """Quanto scende, in dB, il livello fra due pezzi di musica (mediana della pausa)."""
        return float(np.median(forte[a:b] - livello[a:b])) if b > a else 0.0

    # i bordi: dallo stato liscio (±1 s) al punto dove il livello sale o scende davvero
    def bordo(k: int, verso: int) -> int:
        """Dalla riga k verso fuori finché il suono resta sopra la pausa (la coda di un accordo fa parte del brano), o
        verso dentro finché non comincia. Taglio largo di proposito: togliere aria è facile, l'attacco perso no.
        `verso` 1 = inizio, -1 = fine."""
        dentro = livello[max(0, k):k + 24] if verso > 0 else livello[max(0, k - 24):k]
        fuori = livello[max(0, k - 16):max(0, k - 3)] if verso > 0 else livello[k + 3:k + 16]
        if not len(dentro) or not len(fuori):
            return k
        musica = float(np.median(dentro))
        sotto = float(np.median(fuori))
        soglia = max(musica - 30, sotto + 0.3 * (musica - sotto))
        i = k if verso > 0 else k - 1
        if 0 <= i < n and livello[i] > soglia:
            for _ in range(int(6 / _RIGA_S)):
                if not 0 <= i - verso < n or livello[i - verso] <= soglia:
                    break
                i -= verso
        else:
            for _ in range(int(4 / _RIGA_S)):
                if not 0 <= i + verso < n or livello[i] > soglia:
                    break
                i += verso
        return i if verso > 0 else i + 1

    corse = [(x, y) for x, y in ((bordo(a, 1), bordo(b, -1)) for a, b in corse) if y > x]
    uniti: list[list[int]] = []
    for a, b in corse:
        if uniti:
            c, d = uniti[-1]
            buco = (a - d) * _RIGA_S
            lunghi = min(d - c, b - a) * _RIGA_S >= durata_min_s
            # due pezzi già lunghi come brani, separati da un vero silenzio: brani attaccati, non uno stop
            separati = buco >= pausa or (lunghi and buco >= max(1.5, pausa / 3) and vuoto(d, a) >= 18)
            if not separati:
                uniti[-1][1] = max(d, b)
                continue
        uniti.append([a, b])

    # introduzioni e finali piano: senza cassa e basso, molto sotto il resto, ma sopra il fondo della sala e senza le
    # pause di chi parla né il fruscio degli applausi. Conta solo se prima (o dopo) il suono si ferma davvero.
    def allunga(k: int, verso: int, limite: int) -> int:
        """Dalla riga k verso fuori, al massimo fino a `limite` e per _PIANO_S secondi."""
        largo = int(_PIANO_S / _RIGA_S)
        fine = max(limite, k - largo) if verso > 0 else min(limite, k + largo)
        zona = livello[max(limite, k - 2 * largo):k] if verso > 0 else livello[k:min(limite, k + 2 * largo)]
        if len(zona) < 8:
            return k
        soglia = float(np.percentile(zona, 5)) + 8
        i = k
        while i != fine:
            j = i - 1 if verso > 0 else i
            vicino = abs(i - k) < 14           # accanto al pezzo forte la misura delle pause è falsata: tutto pare una pausa
            if continuo[j] <= soglia or (parla[j] > 0.15 and not vicino) or fruscia[j] > 0.35:
                if abs(i - k) < 20:                     # meno di 5 s: è una coda di voci o di applausi, non un'introduzione
                    return k
                if parla[j] > 0.15:      # la misura è larga 3 s: il parlato finisce un secondo e mezzo prima
                    i = max(fine, i - 6) if verso > 0 else min(fine, i + 6)
                return i
            i -= verso
        return i if fine == limite and fine in (0, n) else k     # mai fermo: non è un'introduzione, è un sottofondo

    continuo, parla, fruscia = (uniform_filter1d(v, int(s / _RIGA_S), mode="nearest")
                                for v, s in ((livello, 1.0), (m["buchi"], 3.0), (m["piatto"], 2.0)))
    for i, u in enumerate(uniti):
        u[0] = allunga(u[0], 1, uniti[i - 1][1] + 4 if i else 0)
        u[1] = allunga(u[1], -1, uniti[i + 1][0] - 4 if i + 1 < len(uniti) else n)

    # troppo lungo: si divide dove cala di più, lontano dai bordi
    pezzi: list[tuple[int, int, bool]] = []
    liscio = uniform_filter1d(livello, int(4 / _RIGA_S), mode="nearest")
    da_fare = [(a, b, False) for a, b in reversed(uniti)]
    while da_fare:
        a, b, forzato = da_fare.pop()
        if (b - a) * _RIGA_S <= durata_max_s:
            pezzi.append((a, b, forzato))
            continue
        margine = max(1, int(min(durata_min_s, durata_max_s / 3) / _RIGA_S))
        k = a + margine + int(np.argmin(liscio[a + margine:b - margine]))
        da_fare += [(k, b, True), (a, k, True)]

    proposte = []
    for a, b, forzato in pezzi:
        lungo = (b - a) * _RIGA_S
        if lungo < 15:
            continue
        sicuro = float(np.mean(1 / (1 + np.exp(-p[a:b]))))
        prima = vuoto(max(0, a - int(6 / _RIGA_S)), a - 2) if a > 8 else 20.0
        dopo = vuoto(b + 2, min(n, b + int(8 / _RIGA_S))) if b < n - 10 else 20.0
        bordi = float(np.clip((min(prima, dopo) - 3) / 15, 0, 1))
        tipo = "brano" if lungo >= durata_min_s else "spezzone"
        fiducia = sicuro * (0.55 + 0.45 * bordi) * (0.6 if forzato else 1.0)
        perche = f"{_ora(lungo)} di musica con bassi e ritmo; prima il livello è {_it(prima)} dB più basso, dopo {_it(dopo)} dB"
        if forzato:
            perche = f"musica senza una vera pausa per più di {_ora(durata_max_s)}: tagliata dove il volume cala di più, controlla i bordi"
        elif tipo == "spezzone":
            perche = f"solo {_ora(lungo)} di musica: una prova interrotta, un'introduzione o un finale"
        proposte.append({"da": a * _RIGA_S, "a": b * _RIGA_S, "tipo": tipo, "fiducia": round(fiducia, 2), "perche": perche})

    proposte += _parlato(m, livello, forte, pezzi, n)
    proposte.sort(key=lambda q: q["da"])
    _allarga(proposte, totale)
    for q in proposte:
        q["da"], q["a"] = round(q["da"], 2), round(q["a"], 2)
        q["durata_s"] = round(q["a"] - q["da"], 2)
        lufs = analisi.lufs_da_quarti(m["quarti"][int(q["da"] * 10):int(q["a"] * 10)])
        q["lufs"] = None if lufs is None else round(lufs, 1)
    secondo = int(1 / _RIGA_S)
    capi = np.arange(0, n, secondo)
    curva = analisi.db(np.add.reduceat(m["energia"], capi) / np.diff(np.append(capi, n)))
    avanza(1.0)
    ordine = ("da", "a", "durata_s", "tipo", "fiducia", "lufs", "perche")
    return {"proposte": [{k: q[k] for k in ordine} for q in proposte],
            "curva": {"passo_s": 1.0, "db": [round(float(v), 1) for v in curva]}}


def _parlato(m, livello, forte, pezzi, n) -> list[dict]:
    """Fra un brano e l'altro: chi parla per almeno 20 secondi."""
    fuori, fine = [], 0
    voce = uniform_filter1d(((m["buchi"] > 0.12) & (livello > np.maximum(forte - 40, -65))).astype(float), int(8 / _RIGA_S), mode="nearest")
    for a, b in [(a, b) for a, b, _ in pezzi] + [(n, n)]:
        s = np.zeros(n, bool)
        s[fine:a] = voce[fine:a] > 0.3
        for x, y in _corse(s):
            if (y - x) * _RIGA_S >= 20:
                buchi = float(m["buchi"][x:y].mean())
                fuori.append({"da": x * _RIGA_S, "a": y * _RIGA_S, "tipo": "parlato", "fiducia": round(min(0.9, 0.3 + 2 * buchi), 2),
                              "perche": f"voce con molte pause ({_it(buchi * 100)}% del tempo) e livello {_it(float(np.median(forte[x:y] - livello[x:y])))} dB sotto la musica"})
        fine = b
    return fuori


def _allarga(proposte: list[dict], totale: float) -> None:
    """Un po' d'aria prima e dopo, senza mai accavallarsi."""
    for q in proposte:
        q["da"], q["a"] = max(0.0, q["da"]), min(totale, q["a"])
    for i, q in enumerate(proposte):
        sotto = proposte[i - 1]["a"] if i else 0.0
        sopra = proposte[i + 1]["da"] if i + 1 < len(proposte) else totale
        q["da"] = max(sotto, q["da"] - _PRIMA_S)
        q["a"] = min(q["a"] + _DOPO_S, sopra - min(_PRIMA_S, max(0.0, sopra - q["a"]) / 3) if i + 1 < len(proposte) else totale)


# ------------------------------------------------------------------------------ ritaglio
def ritaglia(ritagli: list[dict], sorgenti: dict[int, dict], cartella: Path, allinea: bool = True, *,
             avanza: Avanza = muto) -> tuple[list[TracciaNuova], float, dict | None]:
    """Una traccia per ritaglio, tutte lunghe uguali.

    Con `allinea` il PRIMO ritaglio è il riferimento: i suoi `da` e `a` decidono il brano; negli altri i tempi sono solo
    un indizio, il punto giusto si cerca. Se non si trova con fiducia sufficiente restano i tempi scritti dall'utente.
    """
    if not ritagli:
        raise ErroreLavoro("non c'è niente da ritagliare")
    voci = []
    for r in ritagli:
        s = sorgenti[r["sorgente_id"]]
        totale = info_wav(s["percorso"]).durata_s
        fine = totale if r.get("a") is None else min(totale, r["a"])
        if fine - r["da"] < 1:
            raise ErroreLavoro(f"in «{s['nome']}» il tratto scelto è vuoto o dura meno di un secondo")
        if fine - r["da"] > DURATA_MAX_BRANO_S + 0.01 and (not allinea or not voci):
            raise ErroreLavoro(f"in «{s['nome']}» il tratto scelto supera le 24 ore: taglia un pezzo più corto")
        voci.append({**r, "fine": fine, "percorso": s["percorso"], "sorgente": s["nome"]})
    prima = voci[0]
    durata = prima["fine"] - prima["da"] if allinea else max(v["fine"] - v["da"] for v in voci)
    campioni = round(durata * FS)
    io_audio.spazio_libero(cartella, campioni * 8 * len(voci))

    esiti: dict[int, dict] = {}
    quote = np.linspace(0, 1, 2 * len(voci) + 1)
    allineamento = []
    nuove: list[TracciaNuova] = []
    for i, v in enumerate(voci):
        avanti = fetta(avanza, float(quote[2 * i]), float(quote[2 * i + 1]))
        tratti = None
        if allinea and i and v["sorgente_id"] != prima["sorgente_id"]:
            if v["sorgente_id"] not in esiti:
                avanti(0.0, f"allineo «{v['sorgente']}»")
                esiti[v["sorgente_id"]] = _allinea.trova_scarto_file(prima["percorso"], v["percorso"], prima["da"], prima["fine"],
                                                                     v["da"], avanza=avanti)
            e = esiti[v["sorgente_id"]]
            si = e["fiducia"] >= _allinea.SOGLIA_FIDUCIA
            tratti = e["tratti"] if si else None
            # solo un avviso: il segno può venire anche dalla sala. Soglia prudente, non tarata su registrazioni vere
            rovescia = si and e["polarita"] < 0 and e["quota_segno"] >= 0.8 and sum(p["torna"] for p in e["punti"]) >= 3
            allineamento.append({"sorgente_id": v["sorgente_id"], "scarto_s": round(e["scarto_s"], 6), "deriva_ppm": round(e["deriva_ppm"], 2),
                                 "fiducia": e["fiducia"], "applicato": si, "polarita": -1 if rovescia else 1,
                                 "testo": _racconta(v, e, si, rovescia)})
        avanti = fetta(avanza, float(quote[2 * i + 1]), float(quote[2 * i + 2]))
        avanti(0.0, f"taglio «{v['sorgente']}»")
        if tratti:
            y = _allinea.riporta(v["percorso"], tratti, prima["da"], campioni)
        else:
            x = io_audio.leggi(v["percorso"], v["da"], min(v["fine"], v["da"] + durata))
            y = io_audio.vuoto((campioni, x.shape[1]))
            y[:min(len(x), campioni)] = x[:campioni]
            del x
        n = min(240, campioni // 2)                     # 5 ms in entrata e in uscita: niente schiocchi sul taglio
        rampa = np.linspace(0, 1, n, dtype=np.float32)[:, None]
        y[:n] *= rampa
        y[-n:] *= rampa[::-1]
        avanti(0.4)
        file = cartella / f"ritaglio_{i + 1}.wav"
        io_audio.scrivi(file, y)
        avanti(0.6)
        dettagli = analisi.misura_traccia(y)
        del y
        io_audio.picchi(file, percorsi.file_picchi(file))
        nuove.append({"file": file, "nome": v.get("nome") or Path(v["sorgente"]).stem, "ruolo": v["ruolo"], "origine": "ritaglio",
                      "sorgente_id": v["sorgente_id"], "dettagli": dettagli})
        avanti(1.0)
    esito = {"riferimento_id": prima["sorgente_id"], "voci": allineamento} if allineamento else None
    return nuove, campioni / FS, esito


def _racconta(v: dict, e: dict, si: bool, rovescia: bool) -> str:
    nome, quanto = v["sorgente"], f"fiducia {_it(e['fiducia'] * 100)}%, {e['perche']}"
    if not si:
        return (f"«{nome}»: non sono sicuro che sia la stessa esecuzione ({quanto}). Ho lasciato i tempi che hai scritto tu: "
                "controlla a orecchio e correggi col ritardo della traccia.")
    prima = "dopo" if e["scarto_s"] >= 0 else "prima"
    testo = f"«{nome}»: lo stesso suono arriva {_ora(abs(e['scarto_s']))} {prima} ({_it(abs(e['scarto_s']), 3)} s), {quanto}."
    if abs(e["deriva_ppm"]) >= 1:
        verso = "corre" if e["deriva_ppm"] > 0 else "resta indietro"
        testo += f" L'orologio {verso} di {_it(abs(e['deriva_ppm']) * 3.6, 0)} millesimi di secondo ogni ora: corretto."
    for a, b in zip(e["tratti"], e["tratti"][1:]):
        salto = b["scarto_s"] + b["da"] * b["deriva_ppm"] * 1e-6 - a["scarto_s"] - a["a"] * a["deriva_ppm"] * 1e-6
        chi = "nel riferimento" if salto > 0 else f"in «{nome}»"
        testo += f" A {_ora(a['a'])} {chi} mancano {_it(abs(salto), 2)} s: i due pezzi sono stati rimessi in pari separatamente."
        if b["da"] - a["a"] > 2:
            testo += f" Fino a {_ora(b['da'])} non ho trovato il suono corrispondente: lì la traccia è muta."
    if rovescia:
        testo += " L'onda sembra rovesciata rispetto al riferimento: prova «Inverti fase» su questa traccia e tienilo se i bassi crescono."
    return testo
