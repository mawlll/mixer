"""Mette a tempo due registrazioni della stessa esecuzione fatte da apparecchi diversi.

Il caso tipico è mixer più registratore di sala: timbri lontanissimi, uno acceso anche un'ora prima dell'altro,
orologi che non vanno alla stessa velocità. Si lavora in due passate:

  1. GROSSO. Di ogni registrazione si tiene un'impronta: quanto cresce l'energia in 20 bande, 100 volte al secondo.
     Volume, equalizzazione e riverbero la toccano poco. Tanti pezzi del riferimento si cercano dentro tutto
     l'altro file; ognuno propone una posizione e vince la retta su cui se ne mettono d'accordo di più.
  2. FINE. In tanti punti lontani si confronta l'onda vera (correlazione a fase, GCC-PHAT) intorno alla posizione
     prevista. Dalla retta che passa per questi punti escono scarto e deriva, con precisione sotto il millisecondo.

Un registratore messo in pausa, o che perde un pezzo, lascia un SALTO: prima e dopo valgono due rette diverse. Con i
file si cerca anche quello (`tratti`).

La stessa canzone suonata due volte inganna la prima passata, non la seconda: le onde non coincidono mai.

Convenzione: `t_altro = t_riferimento * (1 + deriva_ppm / 1e6) + scarto_s`. Scarto positivo = nell'altro file lo
stesso suono arriva dopo.
"""
import hashlib
import os
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from numba import njit, prange
from scipy import fft as sfft

from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro
from comune.onda import info_wav

from . import io_audio

FS = 48000
SOGLIA_FIDUCIA = 0.6            # sotto: non si applica, lo si dice
DERIVA_MAX_PPM = 400.0          # un registratore sano sta entro 100; oltre 400 è un altro problema

RICORDI_BYTE = 400 * 10 ** 6     # impronte tenute in /tmp: una da 24 ore ne pesa 346
_PASSO = 480                    # 10 ms fra una riga di impronta e l'altra
_RIGHE_S = FS / _PASSO
_FINESTRA = 2048
_BANDE = 20
_TOLLERANZA_S = 0.0015          # un punto fine «torna» se dista meno di così dalla retta (riflessi di sala compresi)
_NITIDEZZA_MIN = 7.0            # altezza del picco fine, in deviazioni standard del resto della curva
_RUOTA_S = 0.06                 # finestra di ricerca fine, prima passata
_ALTO_HZ = 7000.0               # sopra, fra mp3 e sale, non c'è più accordo di fase


# ------------------------------------------------------------------------------ da dove si legge
@dataclass(frozen=True)
class _Fonte:
    """Una registrazione in memoria o su disco, vista allo stesso modo."""
    durata: float
    chiave: tuple | None                                # chi è, per non rifare l'impronta dello stesso file
    leggi: Callable[[float, float], np.ndarray]         # (da, a) -> mono float32; fuori dai bordi: zeri
    scorri: Callable[[float, float], object]            # (da, a) -> pezzi (n, canali)


def _mono(x: np.ndarray) -> np.ndarray:
    """Somma dei canali; se si cancellano (un canale in controfase) vale il più forte."""
    if x.ndim == 1:
        return x.astype(np.float32, copy=False)
    if x.shape[1] == 1:
        return x[:, 0].astype(np.float32, copy=False)
    m = x.mean(axis=1, dtype=np.float32)
    energie = np.einsum("ij,ij->j", x, x, dtype=np.float64)
    if float(np.dot(m, m)) < 0.1 * energie.max():
        return x[:, int(energie.argmax())].astype(np.float32, copy=False)
    return m


def _con_bordi(prendi: Callable[[int, int], np.ndarray], totale: int, da: float, a: float) -> np.ndarray:
    i, f = round(da * FS), round(a * FS)
    fuori = np.zeros(max(0, f - i), np.float32)
    ii, ff = max(0, i), min(totale, f)
    if ff > ii:
        x = _mono(prendi(ii, ff))
        fuori[ii - i:ii - i + len(x)] = x
    return fuori


def _da_memoria(x: np.ndarray) -> _Fonte:
    n = len(x)

    def scorri(da: float, a: float):
        for i in range(round(da * FS), min(n, round(a * FS)), 30 * FS):
            yield x[i:min(i + 30 * FS, round(a * FS))]
    return _Fonte(n / FS, None, lambda da, a: _con_bordi(lambda i, f: x[i:f], n, da, a), scorri)


def _da_file(percorso: Path) -> _Fonte:
    info = info_wav(percorso)
    if info.freq != FS:
        raise ErroreLavoro("per allineare servono registrazioni già convertite a 48 kHz")
    n = info.campioni

    def prendi(i: int, f: int) -> np.ndarray:
        return io_audio.leggi(percorso, i / FS, f / FS)[:f - i]

    def scorri(da: float, a: float):
        t, fine = da, min(a, n / FS)
        while t < fine - 1e-6:
            yield io_audio.leggi(percorso, t, min(fine, t + 30.0))
            t += 30.0
    stato = percorso.stat()
    return _Fonte(n / FS, (str(percorso), stato.st_size, stato.st_mtime_ns), lambda da, a: _con_bordi(prendi, n, da, a), scorri)


# ------------------------------------------------------------------------------ passata grossa
def _matrice_bande() -> np.ndarray:
    """20 bande in scala logaritmica fra 80 Hz e 8 kHz."""
    freq = np.arange(_FINESTRA // 2 + 1) * FS / _FINESTRA
    bordi = np.geomspace(80, 8000, _BANDE + 1)
    m = np.zeros((len(freq), _BANDE), np.float32)
    for b in range(_BANDE):
        dentro = (freq >= bordi[b]) & (freq < bordi[b + 1])
        if not dentro.any():
            dentro[int(np.argmin(np.abs(freq - (bordi[b] * bordi[b + 1]) ** 0.5)))] = True
        m[dentro, b] = 1.0
    return m


def _impronta(fonte: _Fonte, da: float, a: float, avanza: Avanza) -> np.ndarray:
    """L'impronta del tratto. Quella di un file intero si tiene fra i file provvisori (30 MB per due ore, al
    massimo RICORDI_BYTE in tutto): ogni lavoro gira in un processo suo, e i brani dello stesso live la rifarebbero ogni volta da capo."""
    if fonte.chiave is None or da > 0 or a < fonte.durata:
        return _calcola_impronta(fonte, da, a, avanza)
    cartella = Path(tempfile.gettempdir()) / "mixaggio_impronte"
    file = cartella / (hashlib.sha256(repr((1, fonte.chiave)).encode()).hexdigest()[:32] + ".npy")
    try:
        im = np.load(file, allow_pickle=False).astype(np.float32)
        os.utime(file)
        avanza(1.0)
        return im
    except (OSError, ValueError):
        pass
    im = _calcola_impronta(fonte, da, a, avanza)
    tmp, resta = file.with_suffix(f".{os.getpid()}.npy"), RICORDI_BYTE - im.size * 2
    if resta < 0:
        return im
    try:
        cartella.mkdir(exist_ok=True)
        # prima si fa posto e poi si scrive: /tmp è piccolo e serve anche ad altri
        for vecchia in sorted(cartella.iterdir(), key=lambda f: -f.stat().st_mtime):
            resta -= vecchia.stat().st_size
            if resta < 0:
                vecchia.unlink(missing_ok=True)
        np.save(tmp, im.astype(np.float16))
        os.replace(tmp, file)
    except OSError:
        tmp.unlink(missing_ok=True)         # è solo un ricordo: senza posto si rifà il conto la prossima volta
    return im


def _calcola_impronta(fonte: _Fonte, da: float, a: float, avanza: Avanza) -> np.ndarray:
    """(righe, bande) float32: crescita dell'energia, senza media e a varianza simile nel tempo."""
    bande, finestra = _matrice_bande(), np.hanning(_FINESTRA).astype(np.float32)
    coda = np.zeros(_FINESTRA - _PASSO, np.float32)
    righe, visti, totale = [], 0.0, max(1e-3, a - da)
    for pezzo in fonte.scorri(da, a):
        x = np.concatenate([coda, _mono(pezzo)])
        n = (len(x) - _FINESTRA) // _PASSO + 1
        if n > 0:
            quadri = np.lib.stride_tricks.sliding_window_view(x, _FINESTRA)[::_PASSO][:n]
            for i in range(0, n, 1000):
                spettro = sfft.rfft(quadri[i:i + 1000] * finestra, axis=1, workers=4)
                righe.append((spettro.real ** 2 + spettro.imag ** 2) @ bande)
        coda = x[max(0, n) * _PASSO:]
        visti += len(pezzo) / FS
        avanza(min(1.0, visti / totale))
    if not righe:
        return np.zeros((0, _BANDE), np.float32)
    e = np.concatenate(righe)
    # il fondo evita che il silenzio digitale diventi un gradino enorme
    livello = np.log(e + 1e-3 * np.median(e, axis=0) + 1e-7)
    cresce = np.zeros_like(livello)
    cresce[2:] = np.maximum(0.0, livello[2:] - livello[:-2])
    # togliere la media di 2 secondi lascia il ritmo e leva i livelli
    largo = int(2 * _RIGHE_S)
    return (cresce - _media_mobile(cresce, largo)).astype(np.float32)


def _media_mobile(x: np.ndarray, n: int) -> np.ndarray:
    s = np.cumsum(np.concatenate([np.zeros((1, x.shape[1])), x.astype(np.float64)]), axis=0)
    i = np.arange(len(x))
    da, a = np.maximum(0, i - n // 2), np.minimum(len(x), i + n // 2 + 1)
    return (s[a] - s[da]) / (a - da)[:, None]


def _candidati(ri: np.ndarray, al: np.ndarray, inizi: np.ndarray, lungo: int, quanti: int = 4) -> list[list[tuple[float, float]]]:
    """Per ogni pezzo del riferimento, le posizioni migliori nell'altro: [(riga, somiglianza -1..1)]."""
    n = sfft.next_fast_len(len(al) + lungo, real=True)
    al_f = sfft.rfft(al, n, axis=0, workers=4)
    energia = np.concatenate([[0.0], np.cumsum(np.einsum("ij,ij->i", al, al, dtype=np.float64))])
    pos = np.arange(-lungo + 1, len(al))
    locale = energia[np.clip(pos + lungo, 0, len(al))] - energia[np.clip(pos, 0, len(al))]
    # un pezzo che sporge dal file non deve vincere perché ha poca energia: si conta almeno la metà della media
    locale = np.maximum(locale, 0.5 * lungo * energia[-1] / max(1, len(al)))
    fuori = []
    for i in inizi:
        p = ri[i:i + lungo]
        c = sfft.irfft((al_f * np.conj(sfft.rfft(p, n, axis=0, workers=4))).sum(axis=1), n)
        norma = np.sqrt(np.einsum("ij,ij->", p, p, dtype=np.float64) * locale) + 1e-9
        s = np.concatenate([c[n - lungo + 1:], c[:len(al)]]) / norma
        trovati = []
        for _ in range(quanti):
            k = int(np.argmax(s))
            if s[k] <= 0:
                break
            trovati.append((float(pos[k]), float(s[k])))
            s[max(0, k - 30):k + 31] = -1.0
        fuori.append(trovati)
    return fuori


def _vota(t_ri: np.ndarray, candidati: list[list[tuple[float, float]]], dur_al: float, lungo_s: float,
          massimo_s: float | None) -> tuple[float, float, float] | None:
    """La retta (scarto, deriva) su cui si trovano d'accordo più pezzi, con la quota di accordo pesata."""
    punti = [(t, k / _RIGHE_S - t, s, j) for j, (t, c) in enumerate(zip(t_ri, candidati)) for k, s in c]
    if massimo_s is not None:
        punti = [p for p in punti if abs(p[1]) <= massimo_s + 0.05]
    if not punti:
        return None
    t = np.array([p[0] for p in punti])
    d = np.array([p[1] for p in punti])
    s = np.array([p[2] for p in punti])
    quale = np.array([p[3] for p in punti])
    migliore = None
    for i in range(len(punti)):
        vicino = np.abs(d - d[i]) <= 0.03 + DERIVA_MAX_PPM * 1e-6 * np.abs(t - t[i])
        voto = np.zeros(len(t_ri))
        np.maximum.at(voto, quale[vicino], s[vicino])
        if migliore is None or voto.sum() > migliore[0]:
            migliore = (float(voto.sum()), vicino, i)
    _, vicino, centro = migliore
    tt, dd, ss = t[vicino], d[vicino], s[vicino]
    deriva = 0.0
    if len(tt) >= 4 and np.ptp(tt) >= 60:
        i, j = np.triu_indices(len(tt), 1)
        lontani = np.abs(tt[i] - tt[j]) >= 0.25 * np.ptp(tt)
        deriva = float(np.median((dd[j] - dd[i])[lontani] / (tt[j] - tt[i])[lontani]))
        deriva = max(-DERIVA_MAX_PPM * 1e-6, min(DERIVA_MAX_PPM * 1e-6, deriva))
    scarto = float(np.median(dd - deriva * tt))
    # quota: contano solo i pezzi che, secondo questa retta, nell'altro file ci sono per intero
    dove = t_ri * (1 + deriva) + scarto
    attesi = (dove >= -0.1) & (dove + lungo_s <= dur_al + 0.1)
    if not attesi.any():
        attesi[quale[centro]] = True
    buoni = np.zeros(len(t_ri), bool)
    buoni[quale[vicino][np.abs(dd - deriva * tt - scarto) <= 0.04]] = True
    return scarto, deriva, float((buoni & attesi).sum() / attesi.sum())


# ------------------------------------------------------------------------------ passata fine
def _picco_fase(a: np.ndarray, b: np.ndarray, ruota_s: float) -> tuple[float, float, int]:
    """Di quanti secondi `b` è in ritardo su `a` (stessa lunghezza), nitidezza del picco e polarità.

    GCC-PHAT su finestre di 0,68 s sommate: ogni frequenza pesa uguale, quindi contano i tempi e non il timbro.
    """
    n = 32768
    if len(a) < n:
        a, b = np.pad(a, (0, n - len(a))), np.pad(b, (0, n - len(b)))
    finestra = np.hanning(n).astype(np.float32)
    inizi = range(0, len(a) - n + 1, n // 2)
    fa = sfft.rfft(np.stack([a[i:i + n] * finestra for i in inizi]), axis=1, workers=4)
    fb = sfft.rfft(np.stack([b[i:i + n] * finestra for i in inizi]), axis=1, workers=4)
    incrocio = (fb * np.conj(fa)).sum(axis=0)
    freq = np.arange(n // 2 + 1) * FS / n
    pa, pb = (np.abs(fa) ** 2).sum(axis=0), (np.abs(fb) ** 2).sum(axis=0)
    dentro = (freq >= 80) & (freq <= _ALTO_HZ) & (pa > 1e-9 * pa.max()) & (pb > 1e-9 * pb.max())
    if dentro.sum() < 50:
        return 0.0, 0.0, 1
    # coerenza: le frequenze su cui i due file non sono d'accordo pesano poco
    coerenza = np.abs(incrocio) ** 2 / (pa * pb + 1e-30)
    g = np.where(dentro, incrocio / (np.abs(incrocio) + 1e-30) * np.sqrt(coerenza), 0)
    fitto = 4
    c = sfft.irfft(g, n * fitto)
    r = min(n * fitto // 2 - 1, int(ruota_s * FS * fitto))
    c = np.concatenate([c[-r:], c[:r + 1]])
    k = int(np.argmax(np.abs(c)))
    resto = np.concatenate([c[:max(0, k - 60)], c[k + 61:]])
    nitido = float(abs(c[k]) / (resto.std() + 1e-12)) if len(resto) > 100 else 0.0
    sotto = 0.0
    if 0 < k < len(c) - 1:
        p, q, s = np.abs(c[k - 1:k + 2])
        if p - 2 * q + s < 0:
            sotto = 0.5 * float((p - s) / (p - 2 * q + s))
    return (k - r + sotto) / (FS * fitto), nitido, 1 if c[k] > 0 else -1


def _punti_fini(ri: _Fonte, al: _Fonte, centri: np.ndarray, lungo: float, scarto: float, deriva: float, ruota_s: float,
                avanza: Avanza) -> list[dict]:
    fuori = []
    for j, t in enumerate(centri):
        a = ri.leggi(t - lungo / 2, t + lungo / 2)
        inizio = (t - lungo / 2) * (1 + deriva) + scarto
        grezzo = al.leggi(inizio - 0.01, inizio + lungo * (1 + deriva) + 0.01)
        primo = inizio - 0.01 - (round((inizio - 0.01) * FS) / FS)          # la lettura parte da un campione intero
        b = applica(grezzo[:, None], 0.01 + primo, deriva * 1e6, len(a))[:, 0]
        muti = min(float(np.abs(a).max(initial=0)), float(np.abs(b).max(initial=0))) < 1e-5
        d, nitido, pol = (0.0, 0.0, 1) if muti else _picco_fase(a, b, ruota_s)
        fuori.append({"t": float(t), "scarto": t * deriva + scarto + d, "nitido": nitido, "polarita": pol, "muto": muti})
        avanza((j + 1) / len(centri))
    return fuori


def _retta(t: np.ndarray, d: np.ndarray, peso: np.ndarray, deriva0: float) -> tuple[float, float, np.ndarray]:
    """Retta robusta: punto di partenza per consenso, poi minimi quadrati pesati sui soli punti che tornano."""
    miglior, dentro = -1.0, np.ones(len(t), bool)
    prove = [(deriva0, d[i] - deriva0 * t[i]) for i in range(len(t))]
    distanza = 0.2 * max(1e-9, float(np.ptp(t)))
    for i in range(len(t)):
        for j in range(i + 1, len(t)):
            if abs(t[j] - t[i]) >= distanza:
                m = (d[j] - d[i]) / (t[j] - t[i])
                if abs(m) <= DERIVA_MAX_PPM * 1e-6:
                    prove.append((m, d[i] - m * t[i]))
    for m, q in prove:
        ok = np.abs(d - m * t - q) <= _TOLLERANZA_S
        voto = float((peso * ok).sum())
        if voto > miglior:
            miglior, dentro, m0, q0 = voto, ok, m, q
    for _ in range(3):
        tt, dd, w = t[dentro], d[dentro], peso[dentro]
        if len(tt) >= 3 and np.ptp(tt) > 0:
            tm, dm = np.average(tt, weights=w), np.average(dd, weights=w)
            m0 = float(np.sum(w * (tt - tm) * (dd - dm)) / np.sum(w * (tt - tm) ** 2))
            q0 = float(dm - m0 * tm)
        else:
            q0 = float(np.average(dd - m0 * tt, weights=w))
        dentro = np.abs(d - m0 * t - q0) <= _TOLLERANZA_S
        if not dentro.any():
            break
    return float(q0), float(m0), dentro


def _nullo(perche: str) -> dict:
    return {"scarto_s": 0.0, "deriva_ppm": 0.0, "fiducia": 0.0, "polarita": 1, "quota_segno": 0.0, "residuo_ms": None, "accordo_grosso": 0.0,
            "punti": [], "tratti": [], "perche": perche}


def _cerca(ri: _Fonte, al: _Fonte, da: float, a: float, al_da: float, al_a: float, massimo_s: float | None,
           avanza: Avanza) -> dict:
    """Cerca il tratto da..a di `ri` dentro il tratto al_da..al_a di `al`. Tempi e risultato nei tempi dei due file."""
    a, al_da, al_a = min(a, ri.durata), max(0.0, al_da), min(al_a, al.durata)
    if a - da < 3 or al_a - al_da < 3:
        return _nullo("le registrazioni sono troppo corte per essere confrontate")
    im_ri = _impronta(ri, da, a, fetta(avanza, 0.0, 0.25))
    im_al = _impronta(al, al_da, al_a, fetta(avanza, 0.25, 0.7))
    if not len(im_ri) or not len(im_al) or not im_ri.any() or not im_al.any():
        return _nullo("una delle registrazioni è muta")

    durata = len(im_ri) / _RIGHE_S
    lungo_s = min(max(durata / 6, 4.0), 45.0, durata, len(im_al) / _RIGHE_S)
    lungo = int(lungo_s * _RIGHE_S)
    quanti = int(min(24, max(1, 2 * (durata - lungo_s) // lungo_s + 1)))
    # in ogni fetta si prende il pezzo con più colpi: il silenzio fra un brano e l'altro non dice niente
    forza = np.concatenate([[0.0], np.cumsum(np.einsum("ij,ij->i", im_ri, im_ri, dtype=np.float64))])
    ultimo = len(im_ri) - lungo
    confini = np.linspace(0, ultimo + 1, quanti + 1).astype(int)
    inizi = []
    for x, y in zip(confini, np.maximum(confini[1:], confini[:-1] + 1)):
        k = np.arange(x, min(y, ultimo + 1))
        if len(k):
            inizi.append(int(k[np.argmax(forza[k + lungo] - forza[k])]))
    inizi = np.array(inizi)
    # prova a finestra stretta quando il massimo è dato: lo scarto si conta fra i tempi dei due tratti
    voto = _vota(inizi / _RIGHE_S, _candidati(im_ri, im_al, inizi, lungo), len(im_al) / _RIGHE_S, lungo_s, massimo_s)
    avanza(0.75)
    if voto is None:
        return _nullo("non c'è nessun punto in comune entro la distanza chiesta")
    scarto, deriva, accordo = voto
    # dai tempi dei tratti ai tempi dei file:  t_al = al_da + (t_ri - da)*(1+deriva) + scarto
    scarto = al_da + scarto - da * (1 + deriva)

    # il tratto comune, dove ha senso controllare l'onda
    primo = max(da, (al_da - scarto) / (1 + deriva))
    ultimo_t = min(a, (al_a - scarto) / (1 + deriva))
    if ultimo_t - primo < 3:
        return _nullo("le due registrazioni si toccano per meno di tre secondi")
    pezzo = min(8.0, (ultimo_t - primo) / 2)
    n_punti = int(min(24, max(3, (ultimo_t - primo) // pezzo)))
    centri = np.linspace(primo + pezzo / 2, ultimo_t - pezzo / 2, n_punti)
    punti = _punti_fini(ri, al, centri, pezzo, scarto, deriva, _RUOTA_S, fetta(avanza, 0.75, 0.88))

    def riga(punti: list[dict], deriva0: float):
        t = np.array([p["t"] for p in punti])
        d = np.array([p["scarto"] for p in punti])
        peso = np.array([0.0 if p["muto"] else min(1.0, p["nitido"] / _NITIDEZZA_MIN) for p in punti])
        if not (peso > 0.3).any():
            return None
        return (*_retta(t, d, peso + 1e-6, deriva0), peso)

    r = riga(punti, deriva)
    if r is None:
        return _nullo("le due onde non si somigliano in nessun punto")
    # seconda volta con la retta buona: senza deriva dentro la finestra il picco diventa netto
    punti = _punti_fini(ri, al, centri, pezzo, r[0], r[1], 0.02, fetta(avanza, 0.88, 1.0))
    r = riga(punti, r[1])
    if r is None:
        return _nullo("le due onde non si somigliano in nessun punto")
    q, m, dentro, peso = r

    vivi = ~np.array([p["muto"] for p in punti])
    t, d = np.array([p["t"] for p in punti]), np.array([p["scarto"] for p in punti])
    netti = dentro & vivi & (peso >= 1.0)
    # deriva più piccola del suo stesso errore: è zero, non un numero inventato
    if netti.sum() >= 2:
        tt, resti = t[netti], d[netti] - m * t[netti] - q
        largo = float(np.sqrt(np.sum((tt - tt.mean()) ** 2)))
        errore = max(float(resti.std()), 0.25 / FS) / largo if largo > 0 else np.inf
        if abs(m) < 2 * errore:
            m, q = 0.0, float(np.median(d[netti]))
    elif abs(m) > 0:
        m, q = 0.0, float(np.average(d, weights=peso + 1e-6))
    residuo = float(np.median(np.abs(d[netti] - m * t[netti] - q))) if netti.any() else None

    # Fiducia: quanti punti lontani tornano, contando solo quelli dove suonano entrambi. Tre punti netti sono il
    # minimo per parlare di accordo: con uno o due può essere un caso. L'accordo grosso conferma, da solo non basta.
    quota = float(netti.sum() / max(1, vivi.sum()))
    minimo = min(1.0, netti.sum() / 3)
    chiarezza = float(np.clip((np.median([p["nitido"] for p, k in zip(punti, netti) if k]) - 6) / 6, 0, 1)) if netti.any() else 0.0
    fiducia = minimo * (0.75 * min(1.0, quota / 0.85) + 0.1 * accordo + 0.15 * chiarezza)
    pol = [p["polarita"] for p, k in zip(punti, netti) if k]
    return {"scarto_s": float(q), "deriva_ppm": float(m * 1e6), "fiducia": round(float(min(1.0, fiducia)), 3),
            "polarita": -1 if pol and sum(pol) < 0 else 1,
            "quota_segno": round((1 + abs(sum(pol)) / len(pol)) / 2, 3) if pol else 0.0,      # punti netti d'accordo sul segno
            "residuo_ms": None if residuo is None else round(residuo * 1000, 3),
            "accordo_grosso": round(accordo, 3),
            "punti": [{"t": round(p["t"], 2), "scarto_s": round(p["scarto"], 6), "nitidezza": round(p["nitido"], 1), "torna": bool(k)}
                      for p, k in zip(punti, netti)],
            "tratti": [{"da": float(da), "a": float(a), "scarto_s": float(q), "deriva_ppm": float(m * 1e6)}],
            "perche": f"{int(netti.sum())} punti su {int(vivi.sum())} si trovano d'accordo"}


# ------------------------------------------------------------------------------ salti
def _cerca_con_salti(ri: _Fonte, al: _Fonte, da: float, a: float, al_da: float, al_a: float, avanza: Avanza) -> dict:
    """Come `_cerca`; se una fila di punti non torna, guarda se lì vale un'altra retta e trova dove si passa dall'una all'altra."""
    r = _cerca(ri, al, da, a, al_da, al_a, None, fetta(avanza, 0.0, 0.8))
    if r["fiducia"] < 0.35 or not r["tratti"]:
        avanza(1.0)
        return r
    rette = [{"t": [p["t"] for p in r["punti"] if p["torna"]], "scarto_s": r["scarto_s"], "deriva_ppm": r["deriva_ppm"]}]
    passo = r["punti"][1]["t"] - r["punti"][0]["t"] if len(r["punti"]) > 1 else 0.0
    file, fila = [], []
    for p in (*r["punti"], None):
        if p is None or p["torna"]:
            if len(fila) >= 2:
                file.append(fila)
            fila = []
        else:
            fila.append(p["t"])
    for k, fila in enumerate(file[:6]):
        x, y = max(da, fila[0] - passo / 2), min(a, fila[-1] + passo / 2)
        if y - x < 12:
            continue
        dove = x + r["scarto_s"]
        # una pausa può essere lunga: si guarda fino a dieci minuti prima e dopo
        s = _cerca(ri, al, x, y, max(al_da, dove - 600), min(al_a, dove + (y - x) + 600), None, fetta(avanza, 0.8 + 0.03 * k, 0.83 + 0.03 * k))
        buoni = [p["t"] for p in s["punti"] if p["torna"]]
        if s["fiducia"] >= SOGLIA_FIDUCIA and len(buoni) >= 3:
            rette.append({"t": buoni, "scarto_s": s["scarto_s"], "deriva_ppm": s["deriva_ppm"]})
    if len(rette) == 1:
        avanza(1.0)
        return r
    # ogni punto alla sua retta, in ordine di tempo: da qui i tratti
    segni = sorted((t, i) for i, x in enumerate(rette) for t in x["t"])
    tratti: list[dict] = []
    for t, i in segni:
        if tratti and tratti[-1]["i"] == i:
            tratti[-1]["a"] = t
        else:
            tratti.append({"i": i, "da": t, "a": t})
    tratti = [t for t in tratti if t["a"] > t["da"]]
    fuori = []
    for k, t in enumerate(tratti):
        q = rette[t["i"]]
        inizio, fine = da if k == 0 else fuori[-1].pop("poi"), a
        voce = {"da": inizio, "a": fine, "scarto_s": q["scarto_s"], "deriva_ppm": q["deriva_ppm"]}
        if k + 1 < len(tratti):
            voce["a"], voce["poi"] = _confine(ri, al, q, rette[tratti[k + 1]["i"]], t["a"], tratti[k + 1]["da"], avanza)
        fuori.append(voce)
    r["tratti"] = fuori = _riempi(ri, al, fuori, avanza)
    vivi = [p for p in r["punti"] if p["nitidezza"] > 0]
    spiegati = 0
    for p in vivi:
        t = next((t for t in fuori if t["da"] <= p["t"] <= t["a"]), None)
        spiegati += p["torna"] or (t is not None and (t["scarto_s"], t["deriva_ppm"]) != (r["scarto_s"], r["deriva_ppm"]))
    if vivi:
        r["fiducia"] = round(max(r["fiducia"], min(1.0, 0.95 * spiegati / len(vivi))), 3)
    r["perche"] += f"; le registrazioni si interrompono in {len(fuori) - 1} " + ("punto" if len(fuori) == 2 else "punti")
    avanza(1.0)
    return r


def _riempi(ri: _Fonte, al: _Fonte, tratti: list[dict], avanza: Avanza) -> list[dict]:
    """Fra due pause vicine può restare un pezzo che la prima ricerca, a maglie larghe nei brani lunghi, non ha visto:
    si cerca lì dentro, prima di lasciarlo muto."""
    fuori = tratti[:1]
    for dopo in tratti[1:]:
        prima = fuori[-1]
        x, y = prima["a"], dopo["da"]
        if y - x >= 12:
            u, v = (t * (1 + q["deriva_ppm"] * 1e-6) + q["scarto_s"] for t, q in ((x, prima), (y, dopo)))
            s = _cerca(ri, al, x, y, max(0.0, u - 5), v + 5, None, lambda *_: avanza(0.98)) if v - u >= 3 else _nullo("")
            buoni = [p["t"] for p in s["punti"] if p["torna"]]
            if s["fiducia"] >= SOGLIA_FIDUCIA and len(buoni) >= 3:
                q = {"scarto_s": s["scarto_s"], "deriva_ppm": s["deriva_ppm"]}
                prima["a"], q["da"] = _confine(ri, al, prima, q, x, buoni[0], avanza)
                q["a"], dopo["da"] = _confine(ri, al, q, dopo, buoni[-1], y, avanza)
                fuori.append(q)
        fuori.append(dopo)
    return fuori


def _confine(ri: _Fonte, al: _Fonte, prima: dict, dopo: dict, t0: float, t1: float, avanza: Avanza) -> tuple[float, float]:
    """(fine della prima retta, inizio della seconda) fra due tempi in cui si sa quale vale. Se nell'altro file manca
    un pezzo i due tempi sono lontani e in mezzo c'è silenzio."""
    largo = 1.4                     # due finestre di confronto: meno non basta a riconoscere un'onda

    def vale(q: dict, t: float) -> bool:
        avanza(0.98)
        p = _punti_fini(ri, al, np.array([t]), largo, q["scarto_s"], q["deriva_ppm"] * 1e-6, 0.01, muto)[0]
        dista = abs(p["scarto"] - t * q["deriva_ppm"] * 1e-6 - q["scarto_s"])
        return p["nitido"] >= 5 and dista <= _TOLLERANZA_S

    def ultimo(q: dict, buono: float, cattivo: float) -> float:
        while abs(cattivo - buono) > 0.1:
            m = (buono + cattivo) / 2
            # una pausa della musica non deve sembrare il confine: basta che torni in uno di tre punti vicini
            verso = 1 if cattivo > buono else -1
            buono, cattivo = (m, cattivo) if any(vale(q, m + verso * d) for d in (0.0, 0.35, 0.8) if d < abs(cattivo - m)) else (buono, m)
        return buono

    fine, inizio = ultimo(prima, t0, t1), ultimo(dopo, t1, t0)
    # la finestra di confronto deborda oltre il salto: i due tempi si accavallano o quasi. Vero buco solo se è largo.
    if inizio - fine < largo:
        fine = inizio = (fine + inizio) / 2
    return float(fine), float(inizio)


# ------------------------------------------------------------------------------ da fuori
def trova_scarto(riferimento: np.ndarray, altro: np.ndarray, massimo_s: float = 120.0) -> dict:
    """{"scarto_s","deriva_ppm","fiducia"} più "polarita", "quota_segno", "residuo_ms", "punti", "perche".

    `fiducia` sotto SOGLIA_FIDUCIA: i numeri sono il tentativo migliore, non un risultato da usare.
    """
    ri, al = _da_memoria(riferimento), _da_memoria(altro)
    return _cerca(ri, al, 0.0, ri.durata, 0.0, al.durata, massimo_s, muto)


def trova_scarto_file(riferimento: Path, altro: Path, da: float = 0.0, a: float | None = None,
                      vicino_a: float | None = None, raggio_s: float = 90.0, *, avanza: Avanza = muto) -> dict:
    """Come `trova_scarto`, ma su WAV a 48 kHz di qualunque durata: cerca il tratto da..a del riferimento.

    `vicino_a` = dove l'utente crede che quel tratto cominci nell'altro file: si guarda prima lì intorno (veloce),
    poi in tutto il file. Lo scarto è fra i tempi dei due FILE, non dei tratti.
    In più "tratti": [{"da","a","scarto_s","deriva_ppm"}] nei tempi del riferimento; più d'uno = c'è stata una pausa.
    """
    ri, al = _da_file(riferimento), _da_file(altro)
    a = ri.durata if a is None else min(a, ri.durata)
    prima = None
    if vicino_a is not None and al.durata > (a - da) + 4 * raggio_s:
        prima = _cerca_con_salti(ri, al, da, a, vicino_a - raggio_s, vicino_a + (a - da) + raggio_s, fetta(avanza, 0, 0.3))
        if prima["fiducia"] >= 0.8:
            avanza(1.0)
            return prima
        avanza = fetta(avanza, 0.3, 1.0)
    tutto = _cerca_con_salti(ri, al, da, a, 0.0, al.durata, avanza)
    return prima if prima is not None and prima["fiducia"] > tutto["fiducia"] else tutto


# ------------------------------------------------------------------------------ applicare
_MEZZA, _FASI = 24, 1024


def _tavola() -> np.ndarray:
    """Seno cardinale con finestra di Kaiser: 48 punti, 1024 posizioni fra un campione e l'altro."""
    fase = np.arange(_FASI + 1)[:, None] / _FASI
    x = np.arange(-_MEZZA + 1, _MEZZA + 1)[None, :] - fase
    h = np.sinc(x) * np.i0(9.0 * np.sqrt(np.maximum(0.0, 1 - (x / _MEZZA) ** 2))) / np.i0(9.0)
    return h / h.sum(axis=1, keepdims=True)


_TAVOLA = _tavola()


@njit(parallel=True, cache=True)
def _interpola(x: np.ndarray, inizio: float, passo: float, n: int, tavola: np.ndarray) -> np.ndarray:
    canali, lungo, fasi, punti = x.shape[1], x.shape[0], tavola.shape[0] - 1, tavola.shape[1]
    fuori = np.zeros((n, canali), np.float32)
    for i in prange(n):
        t = inizio + i * passo
        k = int(np.floor(t))
        f = (t - k) * fasi
        j = min(int(f), fasi - 1)
        resto = f - j
        primo = k - punti // 2 + 1
        if primo + punti <= 0 or primo >= lungo:
            continue
        for c in range(canali):
            s = 0.0
            for z in range(punti):
                p = primo + z
                if 0 <= p < lungo:
                    s += x[p, c] * (tavola[j, z] * (1 - resto) + tavola[j + 1, z] * resto)
            fuori[i, c] = s
    return fuori


def applica(audio: np.ndarray, scarto_s: float, deriva_ppm: float, campioni: int) -> np.ndarray:
    """L'altro file riportato sul tempo del riferimento, lungo esattamente `campioni` (silenzio dove manca)."""
    if abs(scarto_s * FS - round(scarto_s * FS)) < 1e-4 and deriva_ppm == 0:
        i = round(scarto_s * FS)                    # spostamento intero: copia esatta
        fuori = np.zeros((campioni, audio.shape[1]), np.float32)
        da, a = max(0, i), min(len(audio), i + campioni)
        if a > da:
            fuori[da - i:a - i] = audio[da:a]
        return fuori
    x = np.ascontiguousarray(audio, dtype=np.float32)
    return _interpola(x, scarto_s * FS, 1 + deriva_ppm * 1e-6, int(campioni), _TAVOLA)


_PEZZO = 300 * FS
_SFUMA = 480                    # 10 ms fra un tratto e l'altro


def riporta(altro: Path, tratti: list[dict], da: float, campioni: int) -> np.ndarray:
    """Il pezzo di `altro` (file) che suona insieme al riferimento da `da` secondi in poi, `campioni` lungo.
    Un tratto per volta, coi suoi scarto e deriva; dove l'altro file non ha niente resta silenzio."""
    fuori = io_audio.vuoto((campioni, info_wav(altro).canali))
    for k, t in enumerate(tratti):
        # primo e ultimo tratto arrivano fino ai bordi; gli interni sconfinano di mezza sfumatura
        i0 = 0 if k == 0 else round((t["da"] - da) * FS) - _SFUMA // 2
        i1 = campioni if k == len(tratti) - 1 else round((t["a"] - da) * FS) + _SFUMA // 2
        i0, i1 = max(0, i0), min(campioni, i1)
        if i1 <= i0:
            continue
        passo = 1 + t["deriva_ppm"] * 1e-6
        inizio = (da + i0 / FS) * passo + t["scarto_s"]
        n = min(_SFUMA, i1 - i0)
        rampa = np.linspace(0, 1, n, dtype=np.float32)[:, None]
        for j0 in range(i0, i1, _PEZZO):            # cinque minuti per volta: la durata non pesa sulla memoria
            j1 = min(i1, j0 + _PEZZO)
            qui = inizio + (j0 - i0) / FS * passo
            letto = max(0.0, round((qui - 0.01) * FS) / FS)
            x = io_audio.leggi(altro, letto, max(letto, qui + (j1 - j0) / FS * passo + 0.01))
            if not len(x):
                continue
            y = applica(x, qui - letto, t["deriva_ppm"], j1 - j0)
            if k > 0 and i0 > 0 and j0 < i0 + n:
                y[:i0 + n - j0] *= rampa[j0 - i0:j1 - i0]
            if k < len(tratti) - 1 and i1 < campioni and j1 > i1 - n:
                da_qui = max(j0, i1 - n)
                y[da_qui - j0:] *= rampa[::-1][da_qui - (i1 - n):j1 - (i1 - n)]
            fuori[j0:j1] += y
    return fuori
