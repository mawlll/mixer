"""Restauro prudente di una traccia, sempre su copia: declip, clic, ronzio di rete, rumore di fondo, in quest'ordine.

Regola comune: ogni passo prima controlla che il difetto ci sia. Se non lo trova lascia il suono com'è e lo dice.
"""
import math
import os
import shutil
import time
from concurrent.futures import ALL_COMPLETED, ThreadPoolExecutor, wait
from pathlib import Path

import numba
import numpy as np
from scipy import fft
from scipy.linalg import LinAlgError, cho_factor, cho_solve, solve_toeplitz
from scipy.ndimage import maximum_filter1d, median_filter, percentile_filter, uniform_filter1d
from scipy.signal import lfilter

from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

from . import io_audio
from .io_audio import FS

_FFT, _SALTO = 2048, 512
PROGRAMMA_VOCE = os.environ.get("DEEP_FILTER", "/usr/local/bin/deep-filter")


def pulisci(ingresso: Path, uscita: Path, p: dict, *, avanza: Avanza = muto) -> dict:
    """`p` = parametri del lavoro «pulisci» (schema.LAVORI). Scrive `uscita` (float32, lunga uguale) e torna
    {"passi": [{"cosa", "testo", "valore"}]}: cosa si è fatto davvero, o perché no."""
    fasi = []
    if p["declip"]:
        fasi.append((3, lambda x, a: declip(x, avanza=a)))
    if p["clic"]:
        fasi.append((3, lambda x, a: togli_clic(x, avanza=a)))
    if p["ronzio"]["attivo"]:
        fasi.append((2, lambda x, a: togli_ronzio(x, p["ronzio"]["freq"], round(p["ronzio"]["armoniche"]), avanza=a)))
    r = p["rumore"]
    if r["attivo"] and r["metodo"] == "voce":
        fasi.append((6, lambda x, a: rumore_voce(x, r["riduzione_db"], uscita.parent, avanza=a)))
    elif r["attivo"]:                        # lavora già a blocchi, con un solo profilo per tutto il brano
        def spettrale(x, a):
            return rumore_spettrale(x, r["riduzione_db"], r["profilo_da"], r["profilo_a"], avanza=a)
        spettrale.intero = True
        fasi.append((3, spettrale))
    if not fasi:
        raise ErroreLavoro("scegli almeno una pulizia")
    avanza(0.0, "leggo la traccia")
    x = io_audio.leggi(ingresso)
    if not len(x) or io_audio.picco(x) < 1e-6:
        raise ErroreLavoro("la traccia è muta: non c'è niente da pulire")
    io_audio.spazio_libero(uscita.parent, x.nbytes)
    tutto, fatto, passi = sum(f[0] for f in fasi), 0, []
    for peso, fai in fasi:
        x, passo = _a_tratti(fai, x, fetta(avanza, 0.02 + 0.93 * fatto / tutto, 0.02 + 0.93 * (fatto + peso) / tutto))
        passi.append(passo)
        fatto += peso
    avanza(0.96, "scrivo la traccia pulita")
    io_audio.scrivi(uscita, x)
    avanza(1.0)
    return {"passi": passi}


_TRATTO, _BORDO = 600 * FS, 10 * FS     # i brani lunghi si puliscono dieci minuti per volta


def _a_tratti(fai, x: np.ndarray, avanza: Avanza) -> tuple[np.ndarray, dict]:
    """Un passo di pulizia su un brano lungo: tratti di dieci minuti con dieci secondi di contesto per lato, uniti con
    un secondo di incrocio. Sotto i venti minuti, tutto insieme."""
    n = len(x)
    if n <= 2 * _TRATTO or getattr(fai, "intero", False):
        return fai(x, avanza)
    capi = list(range(0, n - _TRATTO // 2, _TRATTO)) + [n]
    y, meta, passi = io_audio.vuoto(x.shape), FS // 2, []
    for k, (da, a) in enumerate(zip(capi, capi[1:])):
        p, u = max(0, da - _BORDO), min(n, a + _BORDO)
        z, passo = fai(np.array(x[p:u]), fetta(avanza, k / (len(capi) - 1), (k + 1) / (len(capi) - 1)))
        passi.append(passo)
        i, f = da - meta if da else 0, a + meta if a < n else n
        z = z[i - p:f - p]
        rampa = ((np.arange(2 * meta) + 0.5) / (2 * meta)).astype(np.float32)[:, None]
        if da:
            z[:2 * meta] *= rampa
        if a < n:
            z[-2 * meta:] *= rampa[::-1]
        y[i:f] += z
    toccati = [q for q in passi if q["valore"]]
    if not toccati:
        return y, passi[0]
    peggio = max(toccati, key=lambda q: q["valore"])
    return y, {**peggio, "testo": f"Brano lungo, pulito in {len(passi)} tratti: intervento in {len(toccati)}. Nel tratto più colpito: {peggio['testo']}"}


def _potenza(x: np.ndarray) -> float:
    return sum(float(np.square(x[i:i + 20 * FS], dtype=np.float64).sum()) for i in range(0, len(x), 20 * FS)) / max(1, x.size)


def _it(v: float, cifre: int = 1) -> str:
    return f"{v:.{cifre}f}".replace(".", ",")


# ------------------------------------------------------------------------------ ricostruire campioni mancanti
_ORDINE, _INTORNO = 32, 1024


def _ricostruisci(x: np.ndarray, ignoti: np.ndarray, giri: int = 2) -> np.ndarray | None:
    """I campioni `ignoti` (indici) di `x` (tratto corto) come li prevede un modello autoregressivo stimato sul
    resto del tratto (Janssen): per buchi di pochi millisecondi segue la forma d'onda. None se il conto non torna."""
    y = x.astype(np.float64, copy=True)
    n = len(y)
    noto = np.ones(n, bool)
    noto[ignoti] = False
    if noto.sum() < 4 * _ORDINE:
        return None
    y[ignoti] = np.interp(ignoti, np.flatnonzero(noto), y[noto])
    finestra = np.hanning(n + 2)[1:-1]
    for _ in range(giri):
        w = y * finestra
        r = np.array([w[:n - k] @ w[k:] for k in range(_ORDINE + 1)])
        if r[0] <= 1e-18:
            return None
        r[0] *= 1 + 1e-7
        try:
            a = np.concatenate([[1.0], solve_toeplitz(r[:-1], -r[1:])])
        except (LinAlgError, ValueError):
            return None
        # minimo dell'errore di previsione: B u = -(parte dei noti); B è la correlazione dei coefficienti
        b = np.correlate(a, a, "full")[_ORDINE:]
        distanza = np.abs(ignoti[:, None] - ignoti[None])
        B = np.where(distanza <= _ORDINE, b[np.minimum(distanza, _ORDINE)], 0.0)
        z = np.where(noto, y, 0.0)
        destra = np.convolve(z, np.concatenate([b[:0:-1], b]), "same")[ignoti]
        B[np.diag_indices(len(ignoti))] *= 1 + 1e-9
        try:
            u = cho_solve(cho_factor(B, lower=True, check_finite=False), -destra, check_finite=False)
        except LinAlgError:
            return None
        if not np.isfinite(u).all():
            return None
        y[ignoti] = u
    return y[ignoti]


def _gruppi(maschera: np.ndarray, unisci: int) -> list[tuple[int, int]]:
    """Tratti [inizio, fine) di campioni veri; quelli più vicini di `unisci` diventano uno solo."""
    i = np.flatnonzero(maschera)
    if not len(i):
        return []
    tagli = np.flatnonzero(np.diff(i) > max(1, unisci))
    return list(zip(i[np.r_[0, tagli + 1]].tolist(), (i[np.r_[tagli, len(i) - 1]] + 1).tolist()))


# ------------------------------------------------------------------------------ declip
def _livello_taglio(x: np.ndarray) -> float | None:
    """Il livello a cui una semionda (x >= 0) è stata tagliata, o None. Un taglio ammucchia campioni in una fascia
    stretta vicino al massimo, dove la musica normale ne ha sempre meno."""
    m = float(x.max())
    if m < 1e-3:
        return None
    conti, bordi = np.histogram(x, bins=100, range=(0.5 * m, m))        # fasce dello 0,5% del massimo
    if conti.sum() < 50:
        return None
    for i in range(99, 14, -1):             # il massimo può stare sopra il taglio (ricampionamento, MP3)
        vicini = float(np.mean(conti[i - 12:i - 3]))
        gruppo = int(conti[i - 1:i + 2].sum())
        if gruppo >= 30 and gruppo > 9 * max(vicini, 1.0) and gruppo > 1.5 * conti[i + 2:].sum():
            livello = float(bordi[i - 1])
            return livello if _piatte(x, livello) else None
    return None


def _piatte(x: np.ndarray, livello: float) -> bool:
    """Una nota tenuta ha tutte le creste alte uguali, ma tonde: si arriva in cima piano. Un taglio ha lo spigolo:
    appena fuori dalla cresta il suono sale molto più ripido di quanto la cresta sia alta e lunga."""
    ripide = []
    for da, a in _gruppi(x >= livello, 0)[:5000]:
        if a - da >= 3 and da >= 4 and a + 3 < len(x):
            fuori = (x[da] - x[da - 4] + x[a - 1] - x[a + 3]) / 8
            ripide.append(fuori * (a - da) / (4 * max(float(x[da:a].max()) - livello, 1e-3 * livello)))
    return len(ripide) >= 3 and float(np.median(ripide)) > 3


def declip(x: np.ndarray, *, avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """Ricostruisce le creste tagliate di netto cercando il suono più semplice (poche frequenze) che passa per i
    campioni buoni e sta oltre il taglio (A-SPADE, Kitić e altri 2015). Cambia solo i campioni tagliati: mai sotto
    il livello di taglio, mai oltre il doppio (+6 dB)."""
    y, creste, toccati, alzo = x.copy(), 0, 0, 1.0
    compiti = []
    for c in range(x.shape[1]):
        lati = []
        for segno in (1.0, -1.0):
            livello = _livello_taglio(np.maximum(segno * x[:, c], 0))
            m = np.zeros(len(x), bool) if livello is None else segno * x[:, c] >= livello
            for da, a in _gruppi(m, 0):
                if a - da < 3:                  # una cresta tagliata dura almeno 3 campioni
                    m[da:a] = False
                else:
                    creste += 1
            lati.append((m, livello or 0.0))
        (su, l_su), (giu, l_giu) = lati
        for da in range(0, len(x), _TRATTO_DECLIP):
            if su[da:da + _TRATTO_DECLIP].any() or giu[da:da + _TRATTO_DECLIP].any():
                compiti.append((c, da, su, giu, l_su, l_giu))
    if not creste:
        avanza(1.0)
        return y, {"cosa": "declip", "testo": "Nessun picco tagliato di netto: non ho toccato niente.", "valore": 0}

    def fai(compito) -> tuple:
        c, da, su, giu, l_su, l_giu = compito
        p, u = da - _FFT, min(len(x), da + _TRATTO_DECLIP) + _FFT

        def ritaglia(v: np.ndarray) -> np.ndarray:
            return np.pad(v[max(0, p):min(len(v), u)], (max(0, -p), max(0, u - len(v))))
        z, s, g = ritaglia(x[:, c]), ritaglia(su), ritaglia(giu)
        r = _spade(z, s, g, l_su, l_giu)
        dentro = slice(_FFT, u - p - _FFT)
        z, s, g, r = z[dentro], s[dentro], g[dentro], r[dentro]
        # il vero valore stava oltre il taglio: sotto non si va; il tetto evita invenzioni
        r = np.where(s, np.clip(r, np.maximum(z, l_su), 2 * l_su), np.where(g, np.clip(r, -2 * l_giu, np.minimum(z, -l_giu)), z))
        return c, da, r, int(s.sum() + g.sum()), max([1.0] + [float(np.abs(r[m]).max() / t) for m, t in ((s, l_su), (g, l_giu)) if m.any()])

    fili = min(6, os.cpu_count() or 1)
    with ThreadPoolExecutor(fili) as gruppo:
        attesi = [gruppo.submit(fai, k) for k in compiti]
        try:
            while True:
                fatti = sum(f.done() for f in attesi)
                avanza(0.02 + 0.97 * fatti / len(attesi), "ricostruisco i picchi tagliati")
                if fatti == len(attesi):
                    break
                wait(attesi, timeout=0.5, return_when=ALL_COMPLETED)
        except BaseException:
            gruppo.shutdown(cancel_futures=True)
            raise
        for f in attesi:
            c, da, r, quanti, su_di = f.result()
            y[da:da + len(r), c] = r
            toccati += quanti
            alzo = max(alzo, su_di)
    quota = 100 * toccati / x.size
    testo = f"Ricostruite {creste} creste tagliate ({_it(quota, 2)}% dei campioni), fino a +{_it(20 * math.log10(alzo))} dB sopra il taglio."
    if quota > 2:
        testo += " Il taglio è pesante: resta distorsione che nessun programma toglie del tutto."
    avanza(1.0)
    return y, {"cosa": "declip", "testo": testo, "valore": creste}


_TRATTO_DECLIP, _GIRI_SPADE, _PASSO_SPADE = FS * 5, 80, 3


def _spade(z: np.ndarray, su: np.ndarray, giu: np.ndarray, l_su: float, l_giu: float) -> np.ndarray:
    h = _FFT // 4
    w = np.sin(np.pi * (np.arange(_FFT) + 0.5) / _FFT).astype(np.float32)
    z = np.pad(z.astype(np.float32), (0, -(len(z) - _FFT) % h))
    su, giu = (np.pad(m, (0, len(z) - len(m))) for m in (su, giu))
    quadri, qs, qg = (np.lib.stride_tricks.sliding_window_view(v, _FFT)[::h] for v in (z, su, giu))
    fuori = np.zeros(len(z), np.float32)
    guasti = np.flatnonzero((qs | qg).any(axis=1))
    fatti = quadri * w
    for i in range(0, len(guasti), 64):
        q = guasti[i:i + 64]
        y, s, g, sopra, sotto = quadri[q] * w, qs[q], qg[q], w * np.float32(l_su), -w * np.float32(l_giu)
        v, u, k = y, 0.0, 0
        for giro in range(_GIRI_SPADE):
            X = fft.rfft(v, 2 * _FFT, axis=1)
            if giro:
                u = u + X - Z
            A = X + u
            k += _PASSO_SPADE                   # a ogni giro il suono può avere qualche frequenza in più
            m = np.abs(A)
            soglia = np.partition(m, m.shape[1] - k, axis=1)[:, m.shape[1] - k, None]
            Z = np.where(m >= soglia, A, 0)
            v = fft.irfft(Z - u, 2 * _FFT, axis=1)[:, :_FFT]
            v = np.where(s, np.maximum(v, sopra), np.where(g, np.minimum(v, sotto), y))
        fatti[q] = v
    for i in range(4):
        o = (fatti[i::4] * w).reshape(-1)
        fuori[i * h:i * h + len(o)] += o
    return fuori / 2


# ------------------------------------------------------------------------------ clic
_FORZA_CLIC, _LUNGO_CLIC = 20.0, 48         # volte il livello normale (sotto, i dischi finiti danno falsi allarmi); un millisecondo


def togli_clic(x: np.ndarray, *, avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """Toglie gli impulsi isolati più corti di un millisecondo (difetti digitali, contatti). Un colpo di batteria
    ha una coda: se dopo l'impulso il suono resta agitato non è un clic e non si tocca."""
    y, tolti = x.copy(), 0
    pezzo, bordo = 8192, 2048
    for c in range(x.shape[1]):
        for da in range(0, len(x), pezzo):
            if da // pezzo % 40 == 0:
                avanza((c + da / len(x)) / x.shape[1], "cerco i clic")
            p, u = max(0, da - bordo), min(len(x), da + pezzo + bordo)
            s = x[p:u, c].astype(np.float64)
            if len(s) < 4 * _ORDINE or np.abs(s).max() < 1e-4:
                continue
            # quello che un modello del suono non sa prevedere: la musica quasi sparisce, i clic restano
            w = s * np.hanning(len(s))
            r = np.array([w[:len(w) - k] @ w[k:] for k in range(_ORDINE + 1)])
            r[0] = r[0] * (1 + 1e-6) + 1e-12
            e = np.abs(lfilter(np.concatenate([[1.0], solve_toeplitz(r[:-1], -r[1:])]), [1.0], s))
            e[:_ORDINE] = 0
            normale = median_filter(e[::8], 121, mode="nearest").repeat(8)[:len(e)] / 0.6745 + 1e-5      # 20 ms attorno
            forti = e > _FORZA_CLIC * normale
            for g0, g1 in _gruppi(forti, _ORDINE):
                if not da <= g0 + p < da + pezzo or g1 - g0 > _LUNGO_CLIC:
                    continue
                dopo, prima = e[g1 + _ORDINE:g1 + _ORDINE + 480], e[max(0, g0 - 480):max(0, g0 - 4)]
                if len(dopo) < 100 or len(prima) < 100:
                    continue
                quiete = 2.5 * float(np.median(prima)) / 0.6745 + 1e-7
                if np.sqrt(np.mean(dopo ** 2)) > quiete or np.sqrt(np.mean(prima ** 2)) > 2 * quiete:
                    continue
                k = np.arange(max(0, g0 - 3), min(len(s), g1 + 3)) + p
                q0, q1 = max(0, int(k[0]) - _INTORNO), min(len(y), int(k[-1]) + 1 + _INTORNO)
                nuovi = _ricostruisci(y[q0:q1, c], k - q0)
                if nuovi is not None and np.abs(nuovi).max() <= 1.5 * np.abs(y[q0:q1, c]).max():
                    y[k, c] = nuovi
                    tolti += 1
    avanza(1.0)
    testo = f"Tolti {tolti} clic." if tolti else "Nessun clic isolato trovato: non ho toccato niente."
    return y, {"cosa": "clic", "testo": testo, "valore": tolti}


# ------------------------------------------------------------------------------ ronzio
_QUOTA_RONZIO, _VOLTE_RONZIO = 0.6, 4.0    # presente almeno per tanto tempo, e tanto più forte dei dintorni
_PASSO_RONZIO = FS // 4         # un quarto di secondo: numero intero di cicli sia a 50 sia a 60 Hz


def _onde_lente(x: np.ndarray, hz: float) -> np.ndarray:
    """Ampiezza e fase di `hz` ogni quarto di secondo (finestra di mezzo secondo): complesso, un valore per passo."""
    h = _PASSO_RONZIO
    n = len(x) // h + 1
    pieno = np.zeros((n + 1) * h)
    pieno[h // 2:h // 2 + len(x)] = x
    onda = np.exp(-2j * np.pi * hz * (np.arange(h) / FS))
    # ogni finestra comincia a (k*h - h/2): la fase si riporta all'origine del brano
    finestra = np.hanning(2 * h + 1)[:-1]
    a = pieno[:n * h].reshape(n, h) @ (onda * finestra[:h])
    b = pieno[h:].reshape(n, h) @ (onda * finestra[h:])
    capi = np.arange(n) * h - h // 2
    giro = np.exp(-2j * np.pi * hz * capi / FS)
    return (a + b * np.exp(-2j * np.pi * hz * h / FS)) * giro * 2 / finestra.sum()


def _parte_ferma(fermo: np.ndarray, largo: int) -> tuple[np.ndarray, np.ndarray]:
    """(direzione e ampiezza costanti, ampiezza che non manca quasi mai). Il ronzio c'è anche fra una nota e
    l'altra, la musica no: conta il quarto più debole di otto secondi, nella direzione dell'onda ferma."""
    costante = median_filter(fermo.real, largo, mode="nearest") + 1j * median_filter(fermo.imag, largo, mode="nearest")
    modulo = np.abs(costante)
    verso = (fermo * np.conj(costante)).real / (modulo + 1e-12)
    return costante, np.clip(percentile_filter(verso, 25, largo, mode="nearest"), 0, modulo)


def togli_ronzio(x: np.ndarray, freq: int = 50, armoniche: int = 8, *, avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """Toglie il ronzio di rete e le sue armoniche sottraendo l'onda, non con filtri: un ronzio è costante e in fase
    per secondi, una nota di basso no. Così il basso a 50 Hz resta. Segue le piccole derive della rete."""
    y = x.copy()
    n = len(x)
    passi = n // _PASSO_RONZIO + 1
    if passi < 12:
        return y, {"cosa": "ronzio", "testo": "Traccia troppo corta per riconoscere il ronzio: servono almeno 3 secondi.", "valore": 0}
    largo = min(33, passi // 2 * 2 - 1)     # otto secondi di memoria
    meta = np.arange(passi) * _PASSO_RONZIO
    trovate, piu_forte = [], 0.0
    for c in range(x.shape[1]):
        s = x[:, c].astype(np.float64)
        z = []
        for k in range(1, armoniche + 1):
            avanza((c + 0.6 * k / armoniche) / x.shape[1], "cerco il ronzio")
            z.append(_onde_lente(s, k * freq))
        z = np.array(z)
        # deriva della rete: di quanto gira la fase fra un passo e l'altro, dalle armoniche insieme
        ordine = np.arange(1, armoniche + 1)[:, None]
        giro = z[:, 1:] * np.conj(z[:, :-1])
        giro = giro / (np.abs(giro) + 1e-12) * np.minimum(np.abs(z[:, 1:]), np.abs(z[:, :-1]))
        liscio = uniform_filter1d(giro.real, largo, axis=1) + 1j * uniform_filter1d(giro.imag, largo, axis=1)
        costanza = np.abs(liscio) / (uniform_filter1d(np.abs(giro), largo, axis=1) + 1e-12)
        peso = np.abs(liscio) * costanza ** 4 * ordine
        deriva = (peso * np.angle(liscio) / ordine).sum(axis=0) / (peso.sum(axis=0) + 1e-15)
        deriva = np.clip(deriva, -np.pi / 4, np.pi / 4)             # al massimo mezzo hertz
        fase = np.concatenate([[0.0], np.cumsum(deriva)])
        togliere = np.zeros(n)
        for k in range(1, armoniche + 1):
            costante, sicura = _parte_ferma(z[k - 1] * np.exp(-1j * k * fase), largo)
            # controprova a pochi hertz di distanza, dove la rete non c'è: se anche lì qualcosa sembra fermo è musica fitta
            avanza((c + 0.6 + 0.3 * k / armoniche) / x.shape[1], "cerco il ronzio")
            altrove = np.mean([_parte_ferma(_onde_lente(s, k * freq + d), largo)[1] for d in (-7.3, -4.7, 4.7, 7.3)], axis=0)
            sicura[(sicura < _VOLTE_RONZIO * altrove) | (sicura < 1e-4)] = 0        # sotto -80 dB non si sente
            sicura = uniform_filter1d(sicura, 5, mode="nearest")
            if np.count_nonzero(sicura) < _QUOTA_RONZIO * passi:
                continue
            trovate.append(k)
            piu_forte = max(piu_forte, float(sicura.max()))
            onda = costante / (np.abs(costante) + 1e-12) * sicura
            for da in range(0, n, FS * 30):
                t = np.arange(da, min(n, da + FS * 30))
                f = np.interp(t, meta, fase) * k + 2 * np.pi * ((k * freq * t) % FS) / FS
                togliere[t] += np.interp(t, meta, onda.real) * np.cos(f) - np.interp(t, meta, onda.imag) * np.sin(f)
        y[:, c] = (s - togliere).astype(np.float32)
    avanza(1.0)
    if not trovate:
        return y, {"cosa": "ronzio", "testo": f"Nessun ronzio costante a {freq} Hz: non ho toccato niente.", "valore": 0}
    quali = sorted({k * freq for k in trovate})
    return y, {"cosa": "ronzio", "testo": f"Tolto il ronzio a {', '.join(map(str, quali))} Hz; il punto più forte era a {_it(20 * math.log10(piu_forte), 0)} dB.",
               "valore": len(quali)}


# ------------------------------------------------------------------------------ rumore di fondo

@numba.njit(cache=True)
def _guadagni(P, rumore, minimo, stato, G):
    """Regola di Wiener con stima a priori «decision directed» (Ephraim e Malah): poco rumore musicale.
    `stato` = [energia pulita del quadro prima, guadagno prima] per banda, conservato fra un blocco e l'altro."""
    quadri, bande = P.shape
    for t in range(quadri):
        for b in range(bande):
            post = P[t, b] / (rumore[b] + 1e-20)
            priori = 0.96 * stato[0, b] / (rumore[b] + 1e-20) + 0.04 * max(post - 1.0, 0.0)
            g = priori / (1.0 + priori)
            stato[0, b] = g * g * P[t, b]
            g = minimo + (1.0 - minimo) * g
            # apre subito, chiude in circa 60 ms: gli attacchi restano
            stato[1, b] = g if g > stato[1, b] else g + (stato[1, b] - g) * 0.84
            G[t, b] = stato[1, b]


def _quadri(x: np.ndarray, finestra: np.ndarray) -> np.ndarray:
    """Spettri [quadro][banda][canale] di un pezzo già imbottito."""
    q = np.lib.stride_tricks.sliding_window_view(x, _FFT, axis=0)[::_SALTO]        # [quadro][canale][campione]
    return np.fft.rfft(q * finestra, axis=2).transpose(0, 2, 1).astype(np.complex64)


def _profilo(x: np.ndarray, finestra: np.ndarray, da: float | None, a: float | None, avanza: Avanza) -> np.ndarray:
    """Potenza media del rumore per banda. Col tratto indicato: la media lì. Senza: per ogni banda la potenza dei
    momenti più quieti (10% più basso su medie di 85 ms), riportata alla media di un rumore casuale."""
    if da is not None:
        tratto = x[round(da * FS):round(a * FS)]
        if len(tratto) < 0.2 * FS:
            raise ErroreLavoro("il tratto di solo rumore è fuori dalla traccia o troppo corto")
        quanti, somma = (len(tratto) - _FFT) // _SALTO + 1, 0.0
        for i in range(0, quanti, 1000):                # a pezzi: un tratto può durare ore
            fine = (min(quanti, i + 1000) - 1) * _SALTO + _FFT
            somma = somma + (np.abs(_quadri(tratto[i * _SALTO:fine], finestra)) ** 2).sum(axis=(0, 2), dtype=np.float64)
        return somma / quanti
    medie = []
    for i in range(0, len(x), FS * 20):
        avanza(i / len(x), "ascolto il rumore di fondo")
        pezzo = x[i:i + FS * 20]
        if len(pezzo) < 2 * _FFT:
            break
        P = (np.abs(_quadri(pezzo, finestra)) ** 2).sum(axis=2)
        k = len(P) // 8
        if k:
            medie.append(P[:k * 8].reshape(k, 8, -1).mean(axis=1))
    if not medie:
        raise ErroreLavoro("la traccia è troppo corta per riconoscere il rumore")
    medie = np.concatenate(medie)
    vive = medie.sum(axis=1)
    medie = medie[vive > 1e-12]             # il silenzio digitale non è il rumore di fondo
    if len(medie) < 4:
        raise ErroreLavoro("la traccia è troppo corta per riconoscere il rumore")
    basso = np.percentile(medie, 10, axis=0).astype(np.float64)
    return uniform_filter1d(basso, 5, mode="nearest") * 1.4         # il 10% più basso sta circa 1,5 dB sotto la media


def rumore_spettrale(x: np.ndarray, riduzione_db: float, da: float | None = None, a: float | None = None, *,
                     avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """Abbassa il rumore costante (soffio, ventole, pubblico lontano) al massimo di `riduzione_db`, mai a zero.
    Lo stesso guadagno sui due canali: l'immagine stereo non si muove."""
    finestra = np.sqrt(np.hanning(_FFT + 1)[:-1])
    rumore = _profilo(x, finestra, da, a, fetta(avanza, 0, 0.25))
    minimo = 10 ** (-riduzione_db / 20)
    n, canali = x.shape
    y = io_audio.vuoto(x.shape)
    stato = np.stack([np.zeros(len(rumore)), np.full(len(rumore), minimo)])
    quadri_tot = (n + _FFT) // _SALTO + 1
    coda = np.zeros((_FFT, canali))
    blocco, somma_g, prima = 512, 0.0, _FFT - _SALTO
    norma = _FFT / _SALTO / 2               # somma dei quadrati della finestra sovrapposta
    for q0 in range(0, quadri_tot, blocco):
        avanza(0.25 + 0.75 * q0 / quadri_tot, "abbasso il rumore di fondo")
        quanti = min(blocco, quadri_tot - q0)
        inizio = q0 * _SALTO - prima        # il primo quadro comincia prima del brano
        fine = inizio + (quanti - 1) * _SALTO + _FFT
        pezzo = np.zeros((fine - inizio, canali), np.float32)
        p, u = max(0, inizio), min(n, fine)
        if u > p:
            pezzo[p - inizio:u - inizio] = x[p:u]
        X = _quadri(pezzo, finestra)
        P = (np.abs(X) ** 2).sum(axis=2).astype(np.float64)
        G = np.empty_like(P)
        _guadagni(P, rumore, minimo, stato, G)
        G = uniform_filter1d(maximum_filter1d(G, 3, axis=1), 3, axis=1).astype(np.float32)      # niente bande che lampeggiano da sole
        somma_g += float((20 * np.log10(G)).mean(axis=1).sum())
        s = np.fft.irfft(X * G[..., None], _FFT, axis=1) * finestra[None, :, None]
        fuori = np.zeros(((quanti - 1) * _SALTO + _FFT, canali))
        for i in range(quanti):
            fuori[i * _SALTO:i * _SALTO + _FFT] += s[i]
        fuori[:_FFT] += coda
        pronti = quanti * _SALTO
        coda = np.zeros((_FFT, canali))
        coda[:len(fuori) - pronti] = fuori[pronti:]
        p, u = max(0, inizio), min(n, inizio + pronti)
        if u > p:
            y[p:u] = fuori[p - inizio:u - inizio] / norma
    fondo = 10 * math.log10(max(float(rumore.sum()) / (_FFT * _FFT / 4) / canali, 1e-16))
    dubbio = "" if da is not None or fondo < 10 * math.log10(_potenza(x) + 1e-16) - 20 else (
        " Qui la musica non si ferma quasi mai: la stima può contenerne un po'. Più sicuro indicare un tratto di solo rumore.")
    come = "misurato nel tratto scelto" if da is not None else "stimato dai momenti più quieti"
    avanza(1.0)
    return y, {"cosa": "rumore", "testo": f"Rumore di fondo ({come}, {_it(fondo, 0)} dB) abbassato al massimo di {_it(riduzione_db, 0)} dB; "
               f"in media {_it(-somma_g / quadri_tot)} dB per banda.{dubbio}", "valore": round(riduzione_db, 1)}


def rumore_voce(x: np.ndarray, riduzione_db: float, cartella: Path, *, avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """DeepFilterNet: tiene la voce e abbassa il resto. È fatto per il parlato: su un gruppo intero rovina la musica."""
    ritardo = 1440                          # con -D il programma restituisce 30 ms in meno, in coda
    coda = ritardo + -len(x) % 480          # e butta l'ultimo blocco di 480 se è incompleto
    appoggio = cartella / f".voce-{os.getpid()}"
    appoggio.mkdir(parents=True, exist_ok=True)
    try:
        # lavora a 16 bit: si porta il picco a -1 dB e si torna indietro dopo
        guadagno = 10 ** (-1 / 20) / max(float(np.abs(x).max()), 1e-9)
        dentro, fuori = appoggio / "voce.wav", appoggio / "u"
        # in coda la fine allo specchio, non zeri: appena l'ingresso tace il programma dà silenzio, 30 ms prima del dovuto
        z = np.pad(x * np.float32(guadagno), ((0, coda), (0, 0)), "symmetric")
        # stessa cosa prima di ogni pausa sotto -70 dB: lì si mette un soffio, e in uscita torna quello che c'era
        quadri = z.reshape(-1, 480, z.shape[1])
        zitti = np.repeat(np.square(quadri, dtype=np.float64).mean(axis=1) < 10 ** (-70 / 10), 480, axis=0)
        z[zitti] = np.random.default_rng(1).normal(0, 10 ** (-65 / 20), int(zitti.sum())).astype(np.float32)
        io_audio.scrivi(dentro, z, "pcm16")
        inizio, atteso = time.monotonic(), max(2.0, len(x) / FS / 15)

        def passo(_riga: str | None) -> None:       # il programma non dice a che punto è: si va a stima
            t = (time.monotonic() - inizio) / atteso
            avanza(0.05 + 0.85 * (1 - math.exp(-t)), "tengo la voce e abbasso il resto")
        try:
            io_audio.esegui_programma([PROGRAMMA_VOCE, "-D", "-a", f"{riduzione_db:g}", "-o", str(fuori), str(dentro)], passo,
                                      stallo_s=1800, massimo_s=1800)
        except ErroreLavoro as e:
            raise ErroreLavoro("la pulizia della voce non è riuscita su questa traccia") from e
        y = io_audio.leggi(fuori / "voce.wav")[:len(x)] / np.float32(guadagno)
        if len(y) < len(x):
            y = np.pad(y, ((0, len(x) - len(y)), (0, 0)))
        zitti = zitti[:len(x)]
        y[zitti] = x[zitti] * np.float32(10 ** (-riduzione_db / 20))
    finally:
        shutil.rmtree(appoggio, ignore_errors=True)
    avanza(1.0)
    return y, {"cosa": "rumore", "testo": f"Tenuta la voce, tutto il resto abbassato al massimo di {_it(riduzione_db, 0)} dB (DeepFilterNet).",
               "valore": round(riduzione_db, 1)}
