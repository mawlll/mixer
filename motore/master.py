"""Master: catena finale, abbinamento al riferimento, volume percepito e limiter a picco vero. In più, le misure.

LUFS secondo ITU-R BS.1770 (finestre di 400 ms, soglie -70 e -10), LRA secondo EBU 3342, picco vero a 4x.
Ordine: eq, compressore, saturazione, larghezza, mono sotto, abbina, dissolvenze, volume verso `lufs`, limiter.
"""
import math
import os
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, wait
from pathlib import Path

import numpy as np
import scipy.fft
import soundfile
from numba import njit

from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

from .io_audio import copia, picco as picco_campioni, vuoto
from .effetti import FS, Catena, Compressore, Convolutore, Larghezza, MonoSotto, Stadio, entra, lin, stadi_dinamica

BLOCCO = 10 * FS
FILI = min(8, os.cpu_count() or 1)
PASSO = FS // 10                    # le energie si tengono ogni 100 ms: bastano per LUFS e LRA
ANTICIPO = 240                      # 5 ms: il limiter vede arrivare il picco e scende con dolcezza
TENUTA = 1000                       # 21 ms, con l'anticipo un periodo a 39 Hz: fra una cima e l'altra di un basso il limiter non risale
MARGINE_DB = 0.1                    # il limiter punta appena sotto il tetto
GUADAGNO_MAX_DB = 40.0              # oltre, si alzerebbe solo il fruscio
SPINTA_MAX_DB = 20.0                # quanto si insiste oltre il guadagno semplice, quando il limiter mangia volume

_MEDIE = (61, 4)                     # limiter a tre bande: campioni delle medie mobili, cioè tagli a circa 250 Hz e 4 kHz

_K = np.array([[1.53512485958697, -2.69169618940638, 1.19839281085285, -1.69065929318241, 0.73248077421585],
               [1.0, -2.0, 1.0, -1.99004745483398, 0.99007225036621]])

# Interpolatori per il picco vero, tre posizioni fra due campioni. Due filtri, si prende il peggiore: uno lungo, piatto
# fino a 23 kHz, e uno corto come quello dei misuratori comuni. Sopra i 23 kHz ogni misuratore dice la sua: da qui MARGINE_DB.
_META = 48


def _interpolatore(meta: int, beta: float) -> np.ndarray:
    k = np.arange(-_META + 1, _META + 1) - np.array([[0.25], [0.5], [0.75]])
    w = np.where(np.abs(k) < meta, np.i0(beta * np.sqrt(np.clip(1 - (k / meta) ** 2, 0, None))), 0.0)
    h = np.sinc(k) * w
    return h / h.sum(axis=1, keepdims=True)


_FASI = np.concatenate((_interpolatore(48, 4.0), _interpolatore(24, 6.0))).astype(np.float32)


# ------------------------------------------------------------------------------ nuclei compilati
@njit(cache=True, nogil=True)
def _k_energie(x, R, guadagno, k, passo):
    """Energia pesata K di un canale, un numero ogni `passo` campioni (l'ultimo può essere corto).
    R = riduzione in dB campione per campione, o vuoto."""
    n = x.shape[0]
    fuori = np.zeros((n + passo - 1) // passo)
    z1 = z2 = w1 = w2 = 0.0
    for b in range(fuori.shape[0]):
        s = 0.0
        for i in range(b * passo, min(n, (b + 1) * passo)):
            v = x[i] * guadagno
            if R.shape[0] and R[i] > 0:
                v *= 10.0 ** (-R[i] / 20.0)
            y = k[0, 0] * v + z1
            z1 = k[0, 1] * v - k[0, 3] * y + z2
            z2 = k[0, 2] * v - k[0, 4] * y
            u = k[1, 0] * y + w1
            w1 = k[1, 1] * y - k[1, 3] * u + w2
            w2 = k[1, 2] * y - k[1, 4] * u
            s += u * u
        if max(abs(z1), abs(z2), abs(w1), abs(w2)) < 1e-25:      # niente denormali nei silenzi
            z1 = z2 = w1 = w2 = 0.0
        fuori[b] = s
    return fuori


@njit(cache=True, nogil=True, fastmath={"reassoc", "contract", "nsz"})
def _k_picchi(x, da, a, fasi, fuori):
    """fuori[i-da] = massimo di |x| (un canale, con _META zeri prima e dopo) fra il campione i e il successivo, a 4x."""
    prese = fasi.shape[1]
    meta = prese // 2
    for i in range(da, a):
        m = abs(x[i + meta])
        for f in range(fasi.shape[0]):
            s = np.float32(0)
            for k in range(prese):
                s += fasi[f, k] * x[i + 1 + k]
            m = max(m, abs(s))
        fuori[i - da] = max(fuori[i - da], m)


@njit(cache=True, nogil=True)
def _k_gravi(x, m, tenuta):
    """Strada dei gravi del limiter: alza m (inviluppo del picco vero) al massimo dei gravi negli ultimi `tenuta` campioni.

    Gravi = passa basso a 500 Hz, un polo, col 2% in più che gli toglie sotto i 100 Hz: se no la strada dei picchi
    spunterebbe ancora a ogni mezza onda. Il resto del suono non è trattenuto: colpi e voci rilasciano come sempre."""
    a = 1.0 - math.exp(-2 * math.pi * 500 / FS)
    z = np.zeros(x.shape[1])
    coda_i = np.empty(tenuta + 1, np.int64)     # coda monotona, come in _k_riduzione
    coda_v = np.empty(tenuta + 1)
    testa = quanti = 0
    for i in range(x.shape[0]):
        v = 0.0
        for c in range(x.shape[1]):
            z[c] += a * (x[i, c] - z[c])
            if abs(z[c]) < 1e-25:               # niente denormali nei silenzi
                z[c] = 0.0
            v = max(v, abs(z[c]))
        while quanti and coda_v[(testa + quanti - 1) % (tenuta + 1)] <= v:
            quanti -= 1
        q = (testa + quanti) % (tenuta + 1)
        coda_i[q], coda_v[q] = i, v
        quanti += 1
        if coda_i[testa] <= i - tenuta:
            testa = (testa + 1) % (tenuta + 1)
            quanti -= 1
        m[i] = max(m[i], coda_v[testa] * 1.02)


@njit(cache=True, nogil=True)
def _k_riduzione(m, guadagno, tetto_db, cr, meta, R):
    """Riduzione in dB (R, float32) che tiene m*guadagno sotto il tetto.

    1. quanto serve campione per campione; 2. massimo sui prossimi 2*meta campioni; 3. rilascio esponenziale;
    4. due medie mobili di meta+1 campioni. La media sta sempre sopra il necessario perché ogni valore
    mediato copriva già quel campione."""
    n, L = m.shape[0], 2 * meta
    coda_i = np.empty(L + 2, np.int64)          # coda monotona per il massimo mobile
    coda_v = np.empty(L + 2)
    testa = quanti = 0
    giro1, giro2 = np.zeros(meta + 1), np.zeros(meta + 1)
    s1 = s2 = tenuto = massimo = 0.0
    soglia = 10.0 ** (tetto_db / 20.0)
    p = 0
    for j in range(-L, n):                      # j = campione in uscita; entra il campione j+L
        e = j + L
        v = 0.0
        if e < n:
            a = m[e] * guadagno
            if a > soglia:
                v = 20.0 * math.log10(a / soglia)
        while quanti and coda_v[(testa + quanti - 1) % (L + 2)] <= v:
            quanti -= 1
        q = (testa + quanti) % (L + 2)
        coda_i[q], coda_v[q] = e, v
        quanti += 1
        while coda_i[testa] < j:
            testa = (testa + 1) % (L + 2)
            quanti -= 1
        tenuto = max(coda_v[testa], tenuto * cr)
        if tenuto < 1e-6:
            tenuto = 0.0
        s1 += tenuto - giro1[p]
        giro1[p] = tenuto
        t = s1 / (meta + 1)
        s2 += t - giro2[p]
        giro2[p] = t
        p = p + 1 if p < meta else 0
        if j >= 0:
            r = s2 / (meta + 1)
            R[j] = r if r > 1e-6 else 0.0
            massimo = max(massimo, R[j])
    return massimo


@njit(cache=True, nogil=True)
def _k_liscia(x, n, y):
    """Quattro medie mobili di `n` campioni in fila, centrate: un passa basso a fase lineare che non suona mai (tutti pesi positivi)."""
    lat = 2 * (n - 1)
    giri, somme = np.zeros((4, n)), np.zeros(4)
    p = 0
    for i in range(x.shape[0] + lat):
        v = float(x[i]) if i < x.shape[0] else 0.0
        for k in range(4):
            somme[k] += v - giri[k, p]
            giri[k, p] = v
            v = somme[k] / n
        p = p + 1 if p + 1 < n else 0
        if i >= lat:
            y[i - lat] = v


@njit(cache=True, nogil=True)
def _k_ripartisci(x, sotto, mezzo, m, guadagno, soglia, tenuta, mb):
    """Chi deve scendere quando il totale passa la soglia: mb[banda, i] = di quanto (rapporto, 1 = niente).

    Bande: bassi = `sotto`, medi = `mezzo` - `sotto`, alti = x - `mezzo`; la somma è il segnale esatto. Dove m*guadagno
    supera la soglia si cerca un livello unico t che riporti la somma delle bande al giusto: scende solo chi sta sopra t,
    cioè la banda che sta facendo il picco. I bassi si trattengono come in _k_gravi."""
    coda_i = np.empty(tenuta + 1, np.int64)
    coda_v = np.empty(tenuta + 1)
    testa = quanti = 0
    e = np.empty(3)
    for i in range(x.shape[0]):
        e[:] = 1e-12
        for c in range(x.shape[1]):
            b, a = sotto[c, i], mezzo[c, i]
            e[0], e[1], e[2] = max(e[0], abs(b)), max(e[1], abs(a - b)), max(e[2], abs(x[i, c] - a))
        while quanti and coda_v[(testa + quanti - 1) % (tenuta + 1)] <= e[0]:
            quanti -= 1
        q = (testa + quanti) % (tenuta + 1)
        coda_i[q], coda_v[q] = i, e[0]
        quanti += 1
        if coda_i[testa] <= i - tenuta:
            testa = (testa + 1) % (tenuta + 1)
            quanti -= 1
        e[0] = coda_v[testa]
        tot = m[i] * guadagno / soglia
        if tot <= 1.0:
            mb[0, i] = mb[1, i] = mb[2, i] = 1.0
            continue
        somma = e[0] + e[1] + e[2]
        resta, piccolo, grande = somma / tot, min(e[0], e[1], e[2]), max(e[0], e[1], e[2])
        medio = somma - piccolo - grande
        if 3 * piccolo >= resta:
            t = resta / 3
        elif piccolo + 2 * medio >= resta:
            t = (resta - piccolo) / 2
        else:
            t = resta - piccolo - medio
        for k in range(3):
            mb[k, i] = max(1.0, e[k] / t)


@njit(cache=True, nogil=True)
def _k_bande(x, sotto, mezzo, R, guadagno, y):
    """Le tre bande, ognuna con la sua riduzione (dB), di nuovo insieme."""
    for c in range(x.shape[1]):
        for i in range(x.shape[0]):
            v = float(x[i, c])
            if R[0, i] + R[1, i] + R[2, i] > 0:
                b, a = float(sotto[c, i]), float(mezzo[c, i])
                v = b * 10.0 ** (-R[0, i] / 20.0) + (a - b) * 10.0 ** (-R[1, i] / 20.0) + (v - a) * 10.0 ** (-R[2, i] / 20.0)
            y[i, c] = v * guadagno


@njit(cache=True, nogil=True)
def _k_applica(x, R, guadagno, y):
    for i in range(x.shape[0]):
        g = guadagno
        if R.shape[0] and R[i] > 0:
            g *= 10.0 ** (-R[i] / 20.0)
        for c in range(x.shape[1]):
            y[i, c] = x[i, c] * g


_NIENTE = np.empty(0, dtype=np.float32)


def _sorveglia(avanza: Avanza, frazione: float, funzione, *argomenti):
    """Un conto lungo in un filo a parte, mentre qui si continua a chiamare `avanza` (così l'annullo passa subito)."""
    avanza(frazione)      # anche prima: tanti conti brevi in fila, ognuno sotto il mezzo secondo, non lo chiamerebbero mai
    with ThreadPoolExecutor(1) as filo:
        c = filo.submit(funzione, *argomenti)
        while not wait((c,), timeout=0.5).done:
            avanza(frazione)
        return c.result()


# ------------------------------------------------------------------------------ misure
def _energie(x: np.ndarray, R: np.ndarray = _NIENTE, guadagno: float = 1.0) -> np.ndarray:
    """Somma sui canali delle energie K ogni 100 ms."""
    with ThreadPoolExecutor(2) as fili:
        return sum(fili.map(lambda c: _k_energie(x[:, c], R, guadagno, _K, PASSO), range(x.shape[1])))


def _db_energia(e: float) -> float:
    return -0.691 + 10 * math.log10(max(e, 1e-20))


def _finestre(energie: np.ndarray, campioni: int, passi: int) -> np.ndarray:
    """Potenza media su finestre di `passi` decimi di secondo, una ogni decimo; il pezzo finale incompleto non conta."""
    e = energie[:campioni // PASSO]
    if len(e) < passi:                          # più corto della finestra: una sola, su quello che c'è
        return np.array([energie.sum() / max(campioni, 1)])
    s = np.concatenate(([0.0], np.cumsum(e)))
    return (s[passi:] - s[:-passi]) / (passi * PASSO)


def _lufs(energie: np.ndarray, campioni: int) -> float | None:
    f = _finestre(energie, campioni, 4)
    f = f[f > 10 ** ((-70 + 0.691) / 10)]
    if not len(f):
        return None
    f = f[f > f.mean() / 10]
    return _db_energia(float(f.mean()))


def _lra(energie: np.ndarray, campioni: int) -> float | None:
    if campioni < 3 * FS:
        return None
    f = _finestre(energie, campioni, 30)
    f = f[f > 10 ** ((-70 + 0.691) / 10)]
    if not len(f):
        return None
    f = f[f > f.mean() / 100]
    basso, alto = np.percentile(10 * np.log10(f), (10, 95))
    return float(alto - basso)


def lufs(audio: np.ndarray) -> float | None:
    """Volume percepito integrato; None se è silenzio."""
    x = _prepara(audio)
    return _lufs(_energie(x), len(x))


def _prepara(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x)
    if x.ndim == 1:
        x = x[:, None]
    x = np.ascontiguousarray(x, dtype=np.float32)
    if not all(np.isfinite(x[i:i + BLOCCO]).all() for i in range(0, len(x), BLOCCO)):
        x = copia(x)
        for i in range(0, len(x), BLOCCO):
            np.nan_to_num(x[i:i + BLOCCO], copy=False, nan=0.0, posinf=0.0, neginf=0.0)
    return x


def _inviluppo_vero(x: np.ndarray, avanza: Avanza = muto) -> np.ndarray:
    """Per ogni campione il massimo assoluto (tutti i canali) del segnale a 4x nel suo intorno: da quello prima a quello dopo."""
    n = len(x)
    fuori = vuoto(n + 1)   # fuori[i] = fra il campione i-1 e il campione i
    canali = [vuoto(n + 2 * (_META + 1)) for _ in range(x.shape[1])]
    for c, riga in enumerate(canali):
        for i in range(0, n, BLOCCO):
            v = x[i:i + BLOCCO, c]
            riga[_META + 1 + i:_META + 1 + i + len(v)] = v

    def pezzo(da: int) -> None:
        a = min(n + 1, da + BLOCCO)
        for c in canali:
            _k_picchi(c, da, a, _FASI, fuori[da:a])

    tagli = range(0, n + 1, BLOCCO)
    with ThreadPoolExecutor(FILI) as fili:
        for i, _ in enumerate(fili.map(pezzo, tagli)):
            avanza((i + 1) / len(tagli))
    for i in range(0, n, BLOCCO):               # sul posto, un blocco per volta: quello dopo non è ancora stato toccato
        a = min(n, i + BLOCCO)
        fuori[i:a] = np.maximum(fuori[i:a], fuori[i + 1:a + 1])
    return fuori[:-1]


def picco_vero(audio: np.ndarray) -> float:
    """Ampiezza (non dB) del picco vero a 4x."""
    x = _prepara(audio)
    return float(_inviluppo_vero(x).max(initial=0.0))


def picco_vero_pezzi(pezzi: Iterable[np.ndarray]) -> float:
    """picco_vero di un file letto a pezzi. Un taglio netto inventa picchi: attorno a ogni giunta contano solo i campioni
    che hanno tutti i vicini veri. I pezzi, tranne l'ultimo, sono lunghi almeno due bordi."""
    bordo, massimo, prima = _META + 1, 0.0, None
    for x in pezzi:
        if prima is not None:
            massimo = max(massimo, float(_inviluppo_vero(prima)[salta:-bordo].max(initial=0.0)))
            x, salta = np.concatenate((prima[-2 * bordo:], x)), bordo
        else:
            salta = 0
        prima = _prepara(x)
    return massimo if prima is None else max(massimo, float(_inviluppo_vero(prima)[salta:].max(initial=0.0)))


def _db(a: float) -> float | None:
    return round(20 * math.log10(a), 2) if a > 1e-8 else None


def misura(audio: np.ndarray, *, avanza: Avanza = muto) -> dict:
    """Misure della resa. L'operaio ci aggiunge `info` di `masterizza` e le riduzioni di `mixa`."""
    return _sorveglia(avanza, 0.5, _misura, audio)


def _misura(audio: np.ndarray) -> dict:
    x = _prepara(audio)
    e = _energie(x)
    lu, lra = _lufs(e, len(x)), _lra(e, len(x))
    picco = picco_campioni(x)
    quadrati = np.zeros(x.shape[1])
    incrocio = 0.0
    for i in range(0, len(x), BLOCCO):
        b = x[i:i + BLOCCO].astype(np.float64)
        quadrati += (b * b).sum(axis=0)
        if x.shape[1] == 2:
            incrocio += float(np.dot(b[:, 0], b[:, 1]))
    rms = math.sqrt(quadrati.sum() / max(1, x.size))
    correl = incrocio / math.sqrt(quadrati[0] * quadrati[1]) if x.shape[1] == 2 and quadrati.min() > 1e-12 else None
    return {"lufs": None if lu is None else round(lu, 2), "lra": None if lra is None else round(lra, 2),
            "picco_vero_db": _db(float(_inviluppo_vero(x).max(initial=0.0))), "picco_db": _db(picco),
            "cresta_db": round(20 * math.log10(picco / rms), 2) if rms > 1e-8 else None,
            "correlazione": None if correl is None else round(correl, 3)}


# ------------------------------------------------------------------------------ limiter
def _dividi(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(sotto i 250 Hz circa, sotto i 4 kHz circa), canale per canale."""
    fuori = vuoto((2 * x.shape[1], len(x)))
    with ThreadPoolExecutor(FILI) as fili:
        list(fili.map(lambda k: _k_liscia(x[:, k % x.shape[1]], _MEDIE[k // x.shape[1]], fuori[k]), range(len(fuori))))
    return fuori[:x.shape[1]], fuori[x.shape[1]:]


def _per_bande(x: np.ndarray, divise: tuple[np.ndarray, np.ndarray], m: np.ndarray, guadagno_db: float, tetto_db: float,
               rilascio_ms: float) -> tuple[np.ndarray, list[float]]:
    """Primo passo del limiter a tre bande: (audio col guadagno, quasi sotto il tetto; riduzione massima per banda in dB).
    Quello che resta sopra lo prende il limiter intero, che viene sempre dopo."""
    mb, R, y = vuoto((3, len(x))), vuoto((3, len(x))), vuoto(x.shape)
    g, cr = lin(guadagno_db), math.exp(-1 / (rilascio_ms * 0.001 * FS))
    _k_ripartisci(x, *divise, m, g, lin(tetto_db - MARGINE_DB), TENUTA, mb)
    with ThreadPoolExecutor(3) as fili:
        massimi = list(fili.map(lambda k: _k_riduzione(mb[k], 1.0, 0.0, cr, ANTICIPO // 2, R[k]), range(3)))
    _k_bande(x, *divise, R, g, y)
    return y, massimi


def _limita(x: np.ndarray, m: np.ndarray, guadagno_db: float, tetto_db: float, rilascio_ms: float) -> tuple[np.ndarray, float]:
    """Applica guadagno e limiter (m = _inviluppo_vero(x) passato da _k_gravi), ricontrolla il picco vero e, se serve, stringe."""
    R, y = vuoto(len(x)), vuoto(x.shape)
    cr, mira, g = math.exp(-1 / (rilascio_ms * 0.001 * FS)), tetto_db - MARGINE_DB, lin(guadagno_db)
    for _ in range(6):
        massimo = _k_riduzione(m, g, mira, cr, ANTICIPO // 2, R)
        _k_applica(x, R, g, y)
        eccesso = 20 * math.log10(max(picco_vero(y), 1e-8)) - (tetto_db - MARGINE_DB / 2)
        if eccesso <= 0:
            return y, massimo
        mira -= eccesso + 0.01
    y *= np.float32(lin(-eccesso - 0.01))       # segnale impossibile: si abbassa tutto, ma il tetto è il tetto
    return y, massimo + eccesso + 0.01


def limiter(x: np.ndarray, tetto_db: float, rilascio_ms: float) -> tuple[np.ndarray, float]:
    """Picco vero sotto `tetto_db`, con 5 ms di anticipo già compensati. Se non serve, l'audio non si tocca."""
    x = _prepara(x)
    m = _inviluppo_vero(x)
    if float(m.max(initial=0.0)) <= lin(tetto_db):
        return copia(x), 0.0
    _k_gravi(x, m, TENUTA)
    return _limita(x, m, 0.0, tetto_db, rilascio_ms)


# ------------------------------------------------------------------------------ abbinamento al riferimento
_NFFT = 8192
_BANDE = np.geomspace(20, 20000, 61)            # sesti d'ottava


def _pesi() -> np.ndarray:
    """Da potenza per riga della FFT a potenza media per banda: triangoli larghi un terzo d'ottava, mai meno di una riga."""
    f = np.arange(_NFFT // 2 + 1) * FS / _NFFT
    largo = np.maximum(_BANDE * (2 ** (1 / 3) - 1), FS / _NFFT)
    w = np.clip(1 - np.abs(f[None, :] - _BANDE[:, None]) / largo[:, None], 0, None)
    return w / w.sum(axis=1, keepdims=True)


class _Media:
    """Spettro medio (dB per banda) dei momenti pieni, raccolto a blocchi. I silenzi e i parlati bassi non contano."""

    def __init__(self) -> None:
        self._w, self._fin, self._righe = _pesi(), np.hanning(_NFFT), []

    def aggiungi(self, x: np.ndarray) -> None:
        for i in range(0, len(x) - _NFFT + 1, 256 * _NFFT // 2):
            tanti = min(256, (len(x) - i - _NFFT) // (_NFFT // 2) + 1)
            idx = i + np.arange(tanti)[:, None] * (_NFFT // 2) + np.arange(_NFFT)[None, :]
            s = sum(np.abs(scipy.fft.rfft(x[:, c][idx] * self._fin, axis=1)) ** 2 for c in range(x.shape[1]))
            self._righe.append(s @ self._w.T / x.shape[1])

    def db(self) -> np.ndarray | None:
        if not self._righe:
            return None
        r = np.concatenate(self._righe)
        forza = r[:, (_BANDE > 60) & (_BANDE < 12000)].mean(axis=1)
        if forza.max(initial=0) < 1e-6:
            return None
        return 10 * np.log10(np.maximum(r[forza >= forza.mean() * 0.25].mean(axis=0), 1e-12))


def _spettro_riferimento(percorso: Path, avanza: Avanza) -> tuple[np.ndarray, float]:
    """(spettro medio, LUFS). Di un file lungo prende 60 tratti da 10 s sparsi in modo regolare."""
    media, energie, tot = _Media(), [], 0
    try:
        with soundfile.SoundFile(str(percorso)) as f:
            if f.samplerate != FS:
                raise ErroreLavoro("il riferimento non è a 48 kHz: va analizzato di nuovo")
            tratto = 10 * FS
            pezzi = max(1, -(-f.frames // tratto))
            scelti = sorted({int(k) for k in np.linspace(0, pezzi - 1, min(60, pezzi))})
            for j, k in enumerate(scelti):
                f.seek(k * tratto)
                x = _prepara(f.read(tratto, dtype="float32", always_2d=True))
                media.aggiungi(x)
                intere = len(x) // PASSO * PASSO
                energie.append(_energie(x[:intere]) * (2 if x.shape[1] == 1 else 1))
                tot += intere
                avanza((j + 1) / len(scelti))
    except (soundfile.SoundFileError, OSError) as e:
        raise ErroreLavoro("il file del riferimento non si legge") from e
    s, lu = media.db(), _lufs(np.concatenate(energie), tot)
    if s is None or lu is None:
        raise ErroreLavoro("il riferimento è muto o troppo corto")
    return s, lu


def curva_abbina(mix_db: np.ndarray, rif_db: np.ndarray, intensita: float) -> np.ndarray:
    """Guadagno in dB per ogni banda di _BANDE: differenza smussata, senza il livello, limitata a circa ±8 dB."""
    ottave = np.log2(_BANDE)
    diff = rif_db - mix_db
    centro = (_BANDE >= 80) & (_BANDE <= 10000)
    diff = diff - diff[centro].mean()
    k = np.exp(-0.5 * ((ottave[:, None] - ottave[None, :]) / 0.35) ** 2)
    diff = (k / k.sum(axis=1, keepdims=True)) @ diff
    # agli estremi non si alza molto: lì c'è rombo o fruscio, o un MP3 tagliato
    su = np.interp(ottave, np.log2([20, 30, 50, 12000, 17000, 20000]), [0.5, 2, 8, 8, 2, 0.5])
    lim = np.where(diff > 0, su, 8.0)
    return intensita * diff / (1 + (np.abs(diff) / lim) ** 4) ** 0.25


def _fir(curva_db: np.ndarray, prese: int = 4097) -> np.ndarray:
    """FIR a fase lineare (ritardo = metà delle prese) con quella curva."""
    f = np.arange(_NFFT // 2 + 1) * FS / _NFFT
    db = np.interp(np.log2(np.maximum(f, 1.0)), np.log2(_BANDE), curva_db)
    h = np.roll(scipy.fft.irfft(10 ** (db / 20)), prese // 2)[:prese]
    return h * np.blackman(prese)


def _abbina(x: np.ndarray, riferimento: Path, intensita: float, avanza: Avanza, misura: np.ndarray | None = None) -> tuple[np.ndarray, dict | None]:
    """La curva si calcola su `misura` (il mix com'era prima dell'eq del master): così l'eq del master resta una scelta
    che si sente, invece di essere misurata come un difetto e annullata."""
    if intensita <= 0:
        return x, None
    da_misurare = x if misura is None else misura
    rif_db, rif_lufs = _spettro_riferimento(riferimento, fetta(avanza, 0, 0.3))
    media = _Media()
    for i in range(0, len(da_misurare), BLOCCO):
        media.aggiungi(da_misurare[i:i + BLOCCO])
        avanza(0.3 + 0.3 * i / len(da_misurare))
    mix_db = media.db()
    if mix_db is None:
        return x, None
    curva = curva_abbina(mix_db, rif_db, intensita)
    h = _fir(curva)
    lat, conv = len(h) // 2, Convolutore(np.repeat(h[:, None], x.shape[1], axis=1))
    y = vuoto(x.shape)
    for i in range(0, len(x) + lat, BLOCCO):
        b = np.zeros((min(BLOCCO, len(x) + lat - i), x.shape[1]))
        vero = x[i:i + len(b)]
        b[:len(vero)] = vero
        b = conv.elabora(b)
        a = i - lat
        y[max(a, 0):a + len(b)] = b[max(0, -a):]
        avanza(0.6 + 0.3 * i / len(x))
    mio = _sorveglia(avanza, 0.95, lufs, y)
    alza = 0.0 if mio is None else intensita * min(20.0, max(-20.0, rif_lufs - mio))
    y *= np.float32(lin(alza))
    return y, {"freq": [round(float(f), 1) for f in _BANDE], "db": [round(float(d), 2) for d in curva],
               "livello_db": round(alza, 2), "intensita": intensita, "riferimento_lufs": round(rif_lufs, 2)}


def abbina(audio: np.ndarray, riferimento: Path, intensita: float) -> np.ndarray:
    """Avvicina timbro medio e livello al riferimento (WAV 48 kHz). 0 = invariato, 1 = tutta la correzione ammessa."""
    return _abbina(_prepara(audio), riferimento, intensita, muto)[0]


# ------------------------------------------------------------------------------ master intero
def _catena(p: dict) -> Catena:
    s: list[Stadio] = stadi_dinamica(p)
    if p["larghezza"] != 1:
        s.append(Larghezza(p["larghezza"]))
    if p["mono_sotto_hz"] > 0:
        s.append(MonoSotto(p["mono_sotto_hz"]))
    return Catena(s)


def _passa(x: np.ndarray, catena: Catena, avanza: Avanza) -> np.ndarray:
    n, lat = len(x), catena.lat
    y = vuoto(x.shape)
    for i in range(0, n + lat, BLOCCO):
        m = min(BLOCCO, n + lat - i)
        b = np.zeros((m, x.shape[1]))
        vero = x[i:i + m]
        b[:len(vero)] = vero
        b = catena.elabora(b)
        a = i - lat
        y[max(a, 0):a + m] = b[max(0, -a):]
        avanza(min(1.0, (i + m) / n))
    return y


def _sfuma(x: np.ndarray, inizio_s: float, fine_s: float) -> np.ndarray:
    """Dissolvenza in entrata e in uscita (mezza campana, senza spigoli), su una copia."""
    y, n = copia(x), len(x)
    for quanti, verso in ((min(n, round(inizio_s * FS)), 1), (min(n, round(fine_s * FS)), -1)):
        for i in range(0, quanti, BLOCCO):
            k = np.arange(i, min(quanti, i + BLOCCO))
            y[k if verso > 0 else n - 1 - k] *= (np.sin(np.pi / 2 * (k + 0.5) / quanti) ** 2).astype(np.float32)[:, None]
    return y


def _limita_a_bande(x, divise, m, guadagno_db, tetto_db, rilascio_ms) -> tuple[np.ndarray, float, list[float]]:
    y, bande = _per_bande(x, divise, m, guadagno_db, tetto_db, rilascio_ms)
    m = _inviluppo_vero(y)
    if float(m.max(initial=0.0)) <= lin(tetto_db):
        return y, 0.0, bande
    _k_gravi(y, m, TENUTA)
    return *_limita(y, m, 0.0, tetto_db, rilascio_ms), bande


def _cerca_guadagno(x, m, divise, bersaglio, partenza, tetto_db, rilascio_ms, avanza) -> tuple[float, float]:
    """Il guadagno che, DOPO il limiter, dà il volume voluto. Torna (guadagno in dB, LUFS ottenuti)."""
    R = vuoto(len(x))
    cr = math.exp(-1 / (rilascio_ms * 0.001 * FS))
    g = bersaglio - partenza
    fine = min(GUADAGNO_MAX_DB, g + SPINTA_MAX_DB)
    g = min(g, fine)
    prima = None

    def prova(g: float) -> float | None:
        if divise:
            y = _per_bande(x, divise, m, g, tetto_db, rilascio_ms)[0]
            m2 = _inviluppo_vero(y)
            _k_gravi(y, m2, TENUTA)
            _k_riduzione(m2, 1.0, tetto_db - MARGINE_DB, cr, ANTICIPO // 2, R)
            return _lufs(_energie(y, R), len(x))
        _k_riduzione(m, lin(g), tetto_db - MARGINE_DB, cr, ANTICIPO // 2, R)
        return _lufs(_energie(x, R, lin(g)), len(x))

    for giro in range(10):
        ora = _sorveglia(avanza, giro / 10, prova, g)
        ora = -70.0 if ora is None else ora
        if abs(bersaglio - ora) < 0.03 or (g >= fine and ora < bersaglio):
            break
        # col limiter al lavoro 1 dB in più ne rende meno di uno: la pendenza si misura dagli ultimi due giri
        pend = min(1.0, max(0.15, (ora - prima[1]) / (g - prima[0]))) if prima and g != prima[0] else 1.0
        prima = (g, ora)
        g = min(fine, g + (bersaglio - ora) / pend)
    return g, ora


def masterizza(mix: np.ndarray, p: dict, riferimento: Path | None = None, *, avanza: Avanza = muto) -> tuple[np.ndarray, dict]:
    """(audio finito, info). `p` = parametri["master"], `riferimento` = WAV 48 kHz se `abbina` è attivo.

    info = {"guadagno_db", "riduzione_limiter_db", "riduzioni": {"master"?: dB}, "abbina": curva|None,
            "avvisi": [{"livello", "testo"}]}. Il mix in ingresso non viene toccato."""
    x = _prepara(mix)
    avvisi: list[dict] = []
    info = {"guadagno_db": 0.0, "riduzione_limiter_db": 0.0, "riduzioni": {}, "abbina": None, "avvisi": avvisi}
    if not len(x):
        raise ErroreLavoro("non c'è audio da finire")

    avanza(0.0, "rifinisco il master")
    catena, com_era = _catena(p), x
    if catena.stadi:
        x = _passa(x, catena, fetta(avanza, 0.0, 0.3))
        if p["compressore"]["attivo"]:
            info["riduzioni"]["master"] = round(catena.riduzione, 2)

    if p["abbina"]["attivo"]:
        if riferimento is None:
            raise ErroreLavoro("manca il file del riferimento da imitare")
        avanza(0.3, "avvicino il suono al riferimento")
        x, info["abbina"] = _abbina(x, riferimento, p["abbina"]["intensita"], fetta(avanza, 0.3, 0.55), com_era)
    del com_era

    sfuma = p.get("dissolvenza") or {"inizio_s": 0, "fine_s": 0}
    if sfuma["inizio_s"] or sfuma["fine_s"]:            # prima del volume: così LUFS e limiter vedono il brano com'è davvero
        x = _sfuma(x, sfuma["inizio_s"], sfuma["fine_s"])

    avanza(0.55, "regolo il volume finale")
    lim, voluto = p["limiter"], p["lufs"]
    m = _inviluppo_vero(x, fetta(avanza, 0.55, 0.65))
    picco = float(m.max(initial=0.0))
    parte = _sorveglia(avanza, 0.65, lufs, x)
    if lim["attivo"]:
        _sorveglia(avanza, 0.65, _k_gravi, x, m, TENUTA)        # dopo `picco`: da qui m serve solo al limiter
    divise = None                                       # le bande si preparano solo se il limiter lavorerà

    def a_bande():
        return _sorveglia(avanza, 0.65, _dividi, x) if lim.get("bande", 1) == 3 else None

    guadagno = 0.0
    if voluto is not None:
        if parte is None:
            avvisi.append({"livello": "attenzione", "testo": "Il mix è muto: volume non regolato."})
        else:
            guadagno = min(GUADAGNO_MAX_DB, voluto - parte)
            if lim["attivo"] and picco * lin(guadagno) > lin(lim["tetto_db"] - MARGINE_DB):
                divise = a_bande()
                guadagno, ottenuto = _cerca_guadagno(x, m, divise, voluto, parte, lim["tetto_db"], lim["rilascio_ms"],
                                                     fetta(avanza, 0.65, 0.9))
            else:
                ottenuto = parte + guadagno
            if abs(ottenuto - voluto) > 0.2:
                avvisi.append({"livello": "attenzione", "testo": f"Volume chiesto {voluto:g} LUFS, raggiunto {ottenuto:.1f}: "
                               "con questo mix di più non si può senza rovinarlo."})

    avanza(0.9, "controllo i picchi")
    if lim["attivo"] and picco * lin(guadagno) > lin(lim["tetto_db"]):
        divise = divise or a_bande()
        if divise:
            y, rid, bande = _sorveglia(avanza, 0.92, _limita_a_bande, x, divise, m, guadagno, lim["tetto_db"], lim["rilascio_ms"])
            info["riduzioni_limiter"] = [round(b, 2) for b in bande]
            rid += max(bande)
        else:
            y, rid = _sorveglia(avanza, 0.92, _limita, x, m, guadagno, lim["tetto_db"], lim["rilascio_ms"])
        info["riduzione_limiter_db"] = round(rid, 2)
        if rid > (12 if divise else 8):                 # a bande scende solo chi fa il picco: si sente più tardi
            avvisi.append({"livello": "attenzione", "testo": f"Il limiter toglie fino a {rid:.0f} dB: il suono può schiacciarsi. "
                           "Prova un volume finale più basso."})
    else:
        if not lim["attivo"] and picco * lin(guadagno) > 1.0:
            di = 20 * math.log10(picco * lin(guadagno)) + 0.02
            guadagno -= di
            avvisi.append({"livello": "attenzione", "testo": f"Limiter spento e picchi oltre il massimo: volume abbassato di {di:.1f} dB "
                           "per non distorcere."})
        y = copia(x) if guadagno == 0 else vuoto(x.shape)
        if guadagno != 0:
            _k_applica(x, _NIENTE, lin(guadagno), y)
    info["guadagno_db"] = round(guadagno, 2)
    avanza(1.0)
    return y, info
