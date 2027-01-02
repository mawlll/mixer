"""Effetti della catena. Formule passo per passo: motore/FORMULE.md (le stesse dell'anteprima nel browser).

Ogni effetto è uno «stadio»: un oggetto con stato che lavora a blocchi di qualunque misura e dà lo stesso
risultato dell'audio intero. Le funzioni pubbliche in fondo sono gli stessi stadi usati in un colpo solo.
Dentro: float64, forma (campioni, canali). Fuori: float32. Nessun taglio a 1.0.
Uno stadio può avere un ritardo proprio (`lat`, campioni): chi lo usa a blocchi lo compensa (vedi `Catena`).
"""
import math
from collections.abc import Callable
from functools import lru_cache

import numpy as np
import scipy.fft
from numba import njit
from scipy.signal import firwin, lfilter

from comune.filtri import Q_24, biquad, biquad_filtro
from comune.schema import SPENTO_DB

FS = 48000
_MINUSCOLO = 1e-30          # sotto, lo stato dei filtri si azzera: i numeri denormali rallentano di cento volte
_COLPI_STANZA = ((0.0079, 0.0131, 0.0193, 0.0277, 0.0389), (0.0097, 0.0151, 0.0223, 0.0311, 0.0431))
_AMPIEZZE_STANZA = (1.5, -1.2, 1.0, -0.8, 0.6)
CODA_MAX_S = 10.0           # tetto alla coda dell'eco nella funzione pubblica


def lin(db: float) -> float:
    return 10.0 ** (db / 20.0)


def livello(db: float) -> float:
    """Fader, mandata, livello: a SPENTO_DB o meno è silenzio vero."""
    return 0.0 if db <= SPENTO_DB else lin(db)


def arrotonda(v: float) -> int:
    """Come Math.round di JavaScript."""
    return math.floor(v + 0.5)


def _coef(ms: float) -> float:
    return math.exp(-1.0 / (ms * 0.001 * FS))


def entra(x: np.ndarray) -> np.ndarray:
    """Copia float64 (campioni, canali); NaN e infiniti diventano silenzio invece di avvelenare i filtri."""
    x = np.asarray(x)
    if x.ndim == 1:
        x = x[:, None]
    y = np.array(x, dtype=np.float64, order="C")
    if not np.isfinite(y).all():
        y[~np.isfinite(y)] = 0.0
    return y


# ------------------------------------------------------------------------------ nuclei compilati
@njit(cache=True, nogil=True)
def _k_biquad(x, coef, z):
    for k in range(coef.shape[0]):
        b0, b1, b2, a1, a2 = coef[k]
        for c in range(x.shape[1]):
            z1, z2 = z[k, c, 0], z[k, c, 1]
            for i in range(x.shape[0]):
                v = x[i, c]
                y = b0 * v + z1
                z1 = b1 * v - a1 * y + z2
                z2 = b2 * v - a2 * y
                if abs(z1) < _MINUSCOLO:
                    z1 = 0.0
                if abs(z2) < _MINUSCOLO:
                    z2 = 0.0
                x[i, c] = y
            z[k, c, 0], z[k, c, 1] = z1, z2


@njit(cache=True, nogil=True)
def _k_compressore(x, ascolto, soglia, s, k, ca, cr, trucco, mix, R):
    massimo = 0.0
    canali = x.shape[1]
    for i in range(x.shape[0]):
        a = 1e-8
        for c in range(canali):
            a = max(a, abs(ascolto[i, c]))
        o = 20.0 * math.log10(a) - soglia
        if 2 * o <= -k:
            r = 0.0
        elif 2 * o < k:
            r = s * (o + k / 2) ** 2 / (2 * k)
        else:
            r = s * o
        R = r + (R - r) * (ca if r > R else cr)
        if R < _MINUSCOLO:
            R = 0.0
        massimo = max(massimo, R)
        g = mix * 10.0 ** ((trucco - R) / 20.0) + 1.0 - mix
        for c in range(canali):
            x[i, c] *= g
    return R, massimo


@njit(cache=True, nogil=True)
def _k_gate(x, soglia, chiuso, tenuta, ci, ca, cr, inv, aperto, conta, g):
    canali = x.shape[1]
    for i in range(x.shape[0]):
        a = 0.0
        for c in range(canali):
            a = max(a, abs(x[i, c]))
        inv = max(a, inv * ci)
        if inv < _MINUSCOLO:
            inv = 0.0
        d = 20.0 * math.log10(max(inv, 1e-8))
        if d > soglia:
            aperto, conta = True, tenuta
        elif aperto:
            if d >= soglia - 3.0:
                conta = tenuta
            elif conta > 0:
                conta -= 1
            else:
                aperto = False
        ob = 0.0 if aperto else chiuso
        g = ob + (g - ob) * (ca if ob > g else cr)
        if abs(g) < _MINUSCOLO:
            g = 0.0
        w = 10.0 ** (g / 20.0)
        for c in range(canali):
            x[i, c] *= w
    return inv, aperto, conta, g


@njit(cache=True, nogil=True)
def _k_deesser(x, alta, spola, soglia, massimo, ca, cr, R):
    canali = x.shape[1]
    for i in range(x.shape[0]):
        a = 1e-8
        for c in range(canali):
            a = max(a, abs(alta[i, c]))
        r = min(massimo, 0.75 * max(0.0, 20.0 * math.log10(a) - soglia))
        R = r + (R - r) * (ca if r > R else cr)
        if R < _MINUSCOLO:
            R = 0.0
        g = 10.0 ** (-R / 20.0)
        for c in range(canali):
            x[i, c] = (x[i, c] - spola[i, c]) + spola[i, c] * g
    return R


@njit(cache=True, nogil=True)
def _k_eqdin(x, coef, soglia, massimo, segno, ca, cr, z, R):
    b0, b1, b2, a1, a2 = coef
    canali = x.shape[1]
    zona = np.empty(canali)
    for i in range(x.shape[0]):
        a = 1e-8
        for c in range(canali):
            y = b0 * x[i, c] + z[c, 0]
            z[c, 0] = b1 * x[i, c] - a1 * y + z[c, 1]
            z[c, 1] = b2 * x[i, c] - a2 * y
            if abs(z[c, 0]) < _MINUSCOLO:
                z[c, 0] = 0.0
            if abs(z[c, 1]) < _MINUSCOLO:
                z[c, 1] = 0.0
            zona[c] = y
            a = max(a, abs(y))
        r = min(massimo, 0.75 * max(0.0, 20.0 * math.log10(a) - soglia))
        R = r + (R - r) * (ca if r > R else cr)
        if R < _MINUSCOLO:
            R = 0.0
        k = 10.0 ** (segno * R / 20.0) - 1.0
        for c in range(canali):
            x[i, c] += k * zona[c]
    return R


_TV = math.tanh(0.2)


@njit(cache=True, nogil=True, inline="always")
def _curva(x, tipo, g):
    if tipo == 0:
        return math.tanh(g * x) / g
    if tipo == 1:
        return (math.tanh(g * x + 0.2) - _TV) / (g * (1.0 - _TV * _TV))
    return x / (1.0 + abs(g * x))


@njit(cache=True, nogil=True)
def _k_curva(x, tipo, g):
    for i in range(x.shape[0]):
        for c in range(x.shape[1]):
            x[i, c] = _curva(x[i, c], tipo, g)


# FIR a 4x: piatto fino a 20 kHz, oltre 90 dB da 28 kHz. 161 prese = 40 campioni esatti di ritardo fra salita e discesa.
_PRESE = 161
_LAT_SAT = (_PRESE - 1) // 4
_FIR4 = firwin(_PRESE, 24000, window=("kaiser", 9.0), fs=4 * FS)
_FASI4 = np.zeros((4, _LAT_SAT + 1))
for _p in range(4):
    _t = 4 * _FIR4[_p::4]
    _FASI4[_p, _LAT_SAT + 1 - len(_t):] = _t[::-1]


@njit(cache=True, nogil=True, fastmath={"reassoc", "contract", "nsz"})
def _k_sat4(xx, dd, y, fasi, fir, tipo, g):
    """Un canale. xx = 40 campioni di storia + blocco; dd = 160 valori di storia + 4*blocco; y = uscita (ritardata di 40)."""
    n = y.shape[0]
    prese, lat = fir.shape[0], fasi.shape[1] - 1
    for i in range(n):
        for p in range(4):
            u = 0.0
            for k in range(lat + 1):
                u += fasi[p, k] * xx[i + k]
            dd[prese - 1 + 4 * i + p] = _curva(u, tipo, g) - u
        s = 0.0
        for k in range(prese):
            s += fir[k] * dd[4 * i + k]
        y[i] = xx[i] + s


@njit(cache=True, nogil=True)
def _k_eco(x, wl, wr, pos, coef, z, rip, pingpong):
    b0, b1, b2, a1, a2 = coef
    D = wl.shape[0]
    e = (0.0, 0.0)
    for i in range(x.shape[0]):
        v = wl[pos]
        el = b0 * v + z[0, 0]
        z[0, 0] = b1 * v - a1 * el + z[0, 1]
        z[0, 1] = b2 * v - a2 * el
        v = wr[pos]
        er = b0 * v + z[1, 0]
        z[1, 0] = b1 * v - a1 * er + z[1, 1]
        z[1, 1] = b2 * v - a2 * er
        if abs(el) < _MINUSCOLO:
            el = 0.0
        if abs(er) < _MINUSCOLO:
            er = 0.0
        if pingpong:
            wl[pos] = (x[i, 0] + x[i, 1]) / 2 + rip * er
            wr[pos] = el
        else:
            wl[pos] = x[i, 0] + rip * el
            wr[pos] = x[i, 1] + rip * er
        x[i, 0], x[i, 1] = el, er
        pos = pos + 1 if pos + 1 < D else 0
    for a in range(2):
        for b in range(2):
            if abs(z[a, b]) < _MINUSCOLO:
                z[a, b] = 0.0
    return pos


@njit(cache=True)
def _mulberry32(seme, n):
    fuori = np.empty(n)
    a = np.uint32(seme)
    for i in range(n):
        a = np.uint32(a + np.uint32(0x6D2B79F5))
        t = np.uint32(np.uint32(a ^ (a >> np.uint32(15))) * np.uint32(a | np.uint32(1)))
        t = np.uint32(np.uint32(t + np.uint32(np.uint32(t ^ (t >> np.uint32(7))) * np.uint32(t | np.uint32(61)))) ^ t)
        fuori[i] = np.uint32(t ^ (t >> np.uint32(14))) / 4294967296.0
    return fuori


# ------------------------------------------------------------------------------ stadi
class Stadio:
    """`elabora(x)` prende un blocco float64 (può modificarlo) e ne torna uno lungo uguale."""
    lat = 0

    def elabora(self, x: np.ndarray) -> np.ndarray:
        raise NotImplementedError


class Biquad(Stadio):
    def __init__(self, coef: list):
        self._c = np.array(coef, dtype=np.float64).reshape(-1, 5)
        self._z = None

    def elabora(self, x):
        if self._z is None:
            self._z = np.zeros((len(self._c), x.shape[1], 2))
        _k_biquad(x, self._c, self._z)
        return x


class Larghezza(Stadio):
    def __init__(self, w: float):
        self._w = w

    def elabora(self, x):
        if x.shape[1] == 2:
            m, s = (x[:, 0] + x[:, 1]) / 2, (x[:, 0] - x[:, 1]) / 2 * self._w
            x[:, 0], x[:, 1] = m + s, m - s
        return x


class MonoSotto(Stadio):
    """Sotto `freq` resta solo il centro: passa alto a 24 dB/ottava sulla differenza fra i canali."""
    def __init__(self, freq: float):
        self._f = Biquad([biquad("passa_alto", freq, 0.0, q) for q in Q_24])

    def elabora(self, x):
        if x.shape[1] == 2:
            m = (x[:, 0] + x[:, 1]) / 2
            s = self._f.elabora((x[:, :1] - x[:, 1:]) / 2)[:, 0]
            x[:, 0], x[:, 1] = m + s, m - s
        return x


class Gate(Stadio):
    def __init__(self, p: dict):
        self._p = (float(p["soglia_db"]), -float(p["riduzione_db"]), arrotonda(p["tenuta_ms"] * 48), _coef(10),
                   _coef(p["attacco_ms"]), _coef(p["rilascio_ms"]))
        self._s = (0.0, False, 0, self._p[1])

    def elabora(self, x):
        self._s = _k_gate(x, *self._p, *self._s)
        return x


class EqDinamico(Stadio):
    """Una banda che si muove da sola: x + (g-1) * zona, dove `zona` è il pezzo di suono attorno a `freq` (un passa banda
    per la campana, la divisione del primo ordine per gli scaffali). Con g=1 il suono passa identico."""
    def __init__(self, b: dict):
        w, t = 2 * math.pi * b["freq"] / FS, math.tan(math.pi * min(b["freq"], FS * 0.499) / FS)
        if b["tipo"] == "campana":
            alfa = math.sin(w) / (2 * b["q"])
            self._c = (alfa / (1 + alfa), 0.0, -alfa / (1 + alfa), -2 * math.cos(w) / (1 + alfa), (1 - alfa) / (1 + alfa))
        elif b["tipo"] == "scaffale_basso":
            self._c = (t / (1 + t), t / (1 + t), 0.0, (t - 1) / (t + 1), 0.0)
        else:
            self._c = (1 / (1 + t), -1 / (1 + t), 0.0, (t - 1) / (t + 1), 0.0)
        # un periodo almeno per salire, o il guadagno inseguirebbe la forma dell'onda
        self._p = (float(b["soglia_db"]), abs(float(b["din_db"])), 1.0 if b["din_db"] > 0 else -1.0,
                   _coef(max(5.0, 1000.0 / b["freq"])), _coef(120))
        self._z, self._R = None, 0.0

    def elabora(self, x):
        if self._z is None:
            self._z = np.zeros((x.shape[1], 2))
        self._R = _k_eqdin(x, self._c, *self._p, self._z, self._R)
        return x


Chiave = Callable[[int], np.ndarray]        # dammi i prossimi n campioni di chi comanda, in pari con quello che sto per trattare


class Compressore(Stadio):
    """`riduzione` = la massima vista finora, in dB. Con `ascolta_da_hz` il rivelatore sente una copia senza i bassi
    (passa alto a 12 dB/ottava); con `chiave` sente un'altra traccia. Il guadagno va sempre sul segnale intero."""
    def __init__(self, p: dict, chiave: Chiave | None = None):
        self._chiave = chiave
        hz = p.get("ascolta_da_hz", 0)
        self._f = Biquad(biquad_filtro("passa_alto", hz, 12)) if hz > 0 else None
        self._p = (float(p["soglia_db"]), 1 - 1 / p["rapporto"], float(p["ginocchio_db"]), _coef(p["attacco_ms"]),
                   _coef(p["rilascio_ms"]), float(p["trucco_db"]), float(p["mix"]))
        self._R = 0.0
        self.riduzione = 0.0

    def elabora(self, x):
        ascolto = self._chiave(len(x)) if self._chiave else x
        if self._f:
            ascolto = self._f.elabora(ascolto.copy())
        if ascolto.shape[1] != x.shape[1]:
            ascolto = np.repeat(np.abs(ascolto).max(axis=1, keepdims=True), x.shape[1], axis=1)
        self._R, m = _k_compressore(x, ascolto, *self._p, self._R)
        self.riduzione = max(self.riduzione, m)
        return x


class Deesser(Stadio):
    """Il rivelatore ascolta un passa alto a 12 dB/ottava; il taglio usa la divisione del primo ordine, dove
    basso + alto = segnale in fase: la riduzione cresce regolare sopra `freq` e non alza mai niente."""
    def __init__(self, p: dict):
        self._f = Biquad(biquad_filtro("passa_alto", p["freq"], 12))
        t = math.tan(math.pi * p["freq"] / FS)
        self._s = Biquad([(1 / (1 + t), -1 / (1 + t), 0.0, (t - 1) / (t + 1), 0.0)])
        self._p = (float(p["soglia_db"]), float(p["max_db"]), _coef(1), _coef(60))
        self._R = 0.0

    def elabora(self, x):
        self._R = _k_deesser(x, self._f.elabora(x.copy()), self._s.elabora(x.copy()), *self._p, self._R)
        return x


class Saturazione(Stadio):
    """Sovracampiona 4x solo la DIFFERENZA fra curva e originale: la parte lineare resta intatta fino a 24 kHz."""
    def __init__(self, p: dict, sovracampiona: bool = True):
        self._tipo = ("nastro", "valvola", "morbida").index(p["tipo"])
        self._g, self._mix = lin(p["drive_db"]), float(p["mix"])
        self._dc = Biquad([biquad("passa_alto", 10.0, 0.0, math.sqrt(0.5))]) if self._tipo == 1 else None
        self.lat = _LAT_SAT if sovracampiona else 0
        self._x = self._d = None

    def elabora(self, x):
        n, canali = x.shape
        if not self.lat:
            asciutto, s = x, x.copy()
            _k_curva(s, self._tipo, self._g)
        else:
            if self._x is None:
                self._x, self._d = np.zeros((canali, self.lat)), np.zeros((canali, _PRESE - 1))
            asciutto, s = np.empty_like(x), np.empty_like(x)
            for c in range(canali):
                xx = np.concatenate((self._x[c], x[:, c]))
                dd = np.empty(_PRESE - 1 + 4 * n)
                dd[:_PRESE - 1] = self._d[c]
                y = np.empty(n)
                _k_sat4(xx, dd, y, _FASI4, _FIR4, self._tipo, self._g)
                self._x[c], self._d[c] = xx[n:], dd[4 * n:]
                asciutto[:, c], s[:, c] = xx[:n], y
        if self._dc:
            s = self._dc.elabora(s)
        return self._mix * s + (1 - self._mix) * asciutto


class Volume(Stadio):
    """Fader più automazione. `inizio` = posizione nel brano (campioni) del primo campione che arriva."""
    def __init__(self, gain_db: float, automazione: list, inizio: int = 0):
        self._db = gain_db
        self._t = np.array([a["t"] for a in automazione], dtype=np.float64)
        self._v = np.array([a["db"] for a in automazione], dtype=np.float64)
        self._pos = inizio

    def elabora(self, x):
        if not len(self._t):
            return x * livello(self._db)
        db = self._db + np.interp((self._pos + np.arange(len(x))) / FS, self._t, self._v)
        self._pos += len(x)
        x *= np.where(db <= SPENTO_DB, 0.0, 10.0 ** (db / 20.0))[:, None]
        return x


class Pan(Stadio):
    """Esce sempre a due canali."""
    def __init__(self, p: float):
        self._p = p

    def elabora(self, x):
        p = self._p
        if x.shape[1] == 1:
            a = (p + 1) / 2 * math.pi / 2
            return np.column_stack((x[:, 0] * math.cos(a), x[:, 0] * math.sin(a)))
        if p == 0:
            return x
        a = (p + 1 if p < 0 else p) * math.pi / 2
        if p < 0:
            x[:, 0] += x[:, 1] * math.cos(a)
            x[:, 1] *= math.sin(a)
        else:
            x[:, 1] += x[:, 0] * math.sin(a)
            x[:, 0] *= math.cos(a)
        return x


class Attesa(Stadio):
    """Ritardo puro: mette in pari le strade che non hanno uno stadio con ritardo proprio."""
    def __init__(self, campioni: int):
        self.lat = campioni
        self._coda = None

    def elabora(self, x):
        if not self.lat:
            return x
        if self._coda is None:
            self._coda = np.zeros((self.lat, x.shape[1]))
        t = np.concatenate((self._coda, x))
        self._coda = t[len(x):].copy()
        return t[:len(x)]


class Convolutore(Stadio):
    """Convoluzione con FFT, canale per canale: impulso (n, canali). La coda resta nello stato (`resto`)."""
    def __init__(self, impulso: np.ndarray):
        self._h = np.asarray(impulso, dtype=np.float64)
        self._H: dict[int, np.ndarray] = {}
        self.resto = np.zeros((len(self._h) - 1, self._h.shape[1]))

    def elabora(self, x):
        n, m = len(x), len(self._h) - 1
        if not n:
            return x
        nfft = scipy.fft.next_fast_len(n + m, real=True)
        if nfft not in self._H:
            self._H = {nfft: scipy.fft.rfft(self._h, nfft, axis=0)}
        y = scipy.fft.irfft(scipy.fft.rfft(x, nfft, axis=0) * self._H[nfft], nfft, axis=0)[:n + m]
        y[:m] += self.resto
        self.resto = y[n:].copy()
        return y[:n]


class Eco(Stadio):
    def __init__(self, p: dict):
        D = max(1, arrotonda(p["tempo_ms"] * 48))
        self._wl, self._wr, self._pos = np.zeros(D), np.zeros(D), 0
        self._c, self._z = biquad_filtro("passa_basso", p["lpf_hz"], 12)[0], np.zeros((2, 2))
        self._rip, self._pp, self._liv = float(p["ripetizioni"]), bool(p["pingpong"]), livello(p["livello_db"])

    def elabora(self, x):
        self._pos = _k_eco(x, self._wl, self._wr, self._pos, self._c, self._z, self._rip, self._pp)
        return x * self._liv


class Catena(Stadio):
    """Stadi in fila; `lat` è la somma dei loro ritardi."""
    def __init__(self, stadi: list[Stadio]):
        self.stadi = stadi
        self.lat = sum(s.lat for s in stadi)

    def elabora(self, x):
        for s in self.stadi:
            x = s.elabora(x)
        return x

    @property
    def riduzione(self) -> float:
        """La massima dei compressori della fila."""
        return max((s.riduzione for s in self.stadi if isinstance(s, Compressore)), default=0.0)


def stadi_eq(bande: list) -> list[Stadio]:
    c = [biquad(b["tipo"], b["freq"], b["gain_db"], b["q"]) for b in bande
         if b["attivo"] and (b["gain_db"] != 0 or b["tipo"] == "notch")]
    mobili = [EqDinamico(b) for b in bande if b["attivo"] and b.get("din_db") and b["tipo"] != "notch"]
    return ([Biquad(c)] if c else []) + mobili


def comandato(p: dict) -> int | None:
    """La traccia che comanda il compressore di questo canale, se il compressore è acceso."""
    return p["compressore"].get("comando_id") if p["compressore"]["attivo"] else None


def stadi_dinamica(p: dict, chiave: Chiave | None = None) -> list[Stadio]:
    """eq, compressore, de-esser (se c'è), saturazione: la parte comune a tracce, bus e master."""
    s = stadi_eq(p["eq"])
    if p["compressore"]["attivo"]:
        s.append(Compressore(p["compressore"], chiave))
    if p.get("deesser", {}).get("attivo"):
        s.append(Deesser(p["deesser"]))
    if p["saturazione"]["attivo"] and p["saturazione"]["mix"] > 0:
        s.append(Saturazione(p["saturazione"]))
    return s


def _intero(s: Stadio, x: np.ndarray) -> np.ndarray:
    """Uno stadio su tutto l'audio, col ritardo tolto."""
    x = entra(x)
    n = len(x)
    if s.lat:
        x = np.concatenate((x, np.zeros((s.lat, x.shape[1]))))
    return s.elabora(x)[s.lat:s.lat + n].astype(np.float32)


# ------------------------------------------------------------------------------ funzioni pubbliche
def fase_ritardo(x: np.ndarray, inverti: bool, ritardo_ms: float) -> np.ndarray:
    """Ritardo positivo = più tardi; quello che esce dai bordi si perde (il mixer invece legge oltre i bordi)."""
    d, n = arrotonda(ritardo_ms * 48), len(x)
    if d:
        y = np.zeros_like(x)
        if 0 < d < n:
            y[d:] = x[:n - d]
        elif -n < d < 0:
            y[:n + d] = x[-d:]
        x = y
    return -x if inverti else x


def larghezza(x: np.ndarray, w: float) -> np.ndarray:
    return x if w == 1 else _intero(Larghezza(w), x)


def mono_sotto(x: np.ndarray, freq: float) -> np.ndarray:
    return x if freq <= 0 else _intero(MonoSotto(freq), x)


def filtro(x: np.ndarray, p: dict, tipo: str) -> np.ndarray:
    return _intero(Biquad(biquad_filtro(tipo, p["freq"], p["pendenza"])), x) if p["attivo"] else x


def eq(x: np.ndarray, bande: list) -> np.ndarray:
    s = stadi_eq(bande)
    return _intero(Catena(s), x) if s else x


def gate(x: np.ndarray, p: dict) -> np.ndarray:
    return _intero(Gate(p), x) if p["attivo"] else x


def compressore(x: np.ndarray, p: dict) -> tuple[np.ndarray, float]:
    if not p["attivo"]:
        return x, 0.0
    s = Compressore(p)
    return _intero(s, x), s.riduzione


def deesser(x: np.ndarray, p: dict) -> np.ndarray:
    return _intero(Deesser(p), x) if p["attivo"] else x


def saturazione(x: np.ndarray, p: dict, sovracampiona: bool = True) -> np.ndarray:
    """`sovracampiona=False` = come suona l'anteprima nel browser."""
    return _intero(Saturazione(p, sovracampiona), x) if p["attivo"] else x


def volume(x: np.ndarray, gain_db: float, automazione: list) -> np.ndarray:
    return x if gain_db == 0 and not automazione else _intero(Volume(gain_db, automazione), x)


def pan(x: np.ndarray, p: float) -> np.ndarray:
    return _intero(Pan(p), x)


@lru_cache(maxsize=4)
def _impulso(tipo: str, decadimento: float, predelay: float, smorzamento: float, hpf: float) -> np.ndarray:
    n = math.ceil(min(10.0, 1.2 * decadimento) * FS)
    t = np.arange(n) / FS
    fuori = []
    for canale in (0, 1):
        r = 2 * _mulberry32(canale + 1, n) - 1
        basso = _lfiltro("passa_basso", smorzamento, r)
        h = basso * 10 ** (-3 * t / decadimento) + (r - basso) * 10 ** (-3 * t / (0.35 * decadimento))
        if tipo == "sala":
            h *= np.minimum(1.0, t / 0.03)
        elif tipo == "stanza":
            for quando, amp in zip(_COLPI_STANZA[canale], _AMPIEZZE_STANZA):
                if arrotonda(quando * FS) < n:
                    h[arrotonda(quando * FS)] += amp
        h = _lfiltro("passa_alto", hpf, h)
        fuori.append(h / math.sqrt(float(np.dot(h, h))))
    y = np.concatenate((np.zeros((arrotonda(predelay * 48), 2)), np.column_stack(fuori)))
    y.flags.writeable = False
    return y


def _lfiltro(tipo: str, freq: float, x: np.ndarray) -> np.ndarray:
    b0, b1, b2, a1, a2 = biquad_filtro(tipo, freq, 12)[0]
    return lfilter((b0, b1, b2), (1.0, a1, a2), x)


def impulso_riverbero(p: dict) -> np.ndarray:
    """(n, 2) float64, energia 1 per canale, predelay compreso, senza il livello. In sola lettura."""
    return _impulso(p["tipo"], p["decadimento_s"], p["predelay_ms"], p["smorzamento_hz"], p["hpf_hz"])


def riverbero(x: np.ndarray, p: dict) -> np.ndarray:
    """Solo suono trattato, con la coda intera."""
    if not p["attivo"]:
        return np.zeros_like(x)
    s = Convolutore(impulso_riverbero(p))
    y = s.elabora(entra(x))
    return (np.concatenate((y, s.resto)) * livello(p["livello_db"])).astype(np.float32)


def eco(x: np.ndarray, p: dict) -> np.ndarray:
    """Solo suono trattato; la coda arriva a -60 dB sotto il primo colpo (massimo CODA_MAX_S)."""
    if not p["attivo"]:
        return np.zeros_like(x)
    r = p["ripetizioni"]
    giri = 1 if r <= 0.001 else 1 + math.ceil(math.log(0.001) / math.log(r))
    coda = arrotonda(min(CODA_MAX_S, giri * (2 if p["pingpong"] else 1) * p["tempo_ms"] / 1000 + 0.05) * FS)
    return Eco(p).elabora(np.concatenate((entra(x), np.zeros((coda, 2))))).astype(np.float32)


def stadi_traccia(p: dict, inizio: int = 0, chiave: Chiave | None = None) -> Catena:
    """La catena di una traccia dopo il ritardo (che si fa leggendo il file spostato), fino al pan compreso.
    `inizio` = posizione nel brano del primo campione che entra."""
    s: list[Stadio] = []
    if p["larghezza"] != 1:
        s.append(Larghezza(p["larghezza"]))
    for nome, tipo in (("hpf", "passa_alto"), ("lpf", "passa_basso")):
        if p[nome]["attivo"]:
            s.append(Biquad(biquad_filtro(tipo, p[nome]["freq"], p[nome]["pendenza"])))
    if p["gate"]["attivo"]:
        s.append(Gate(p["gate"]))
    s += stadi_dinamica(p, chiave)
    if p["gain_db"] != 0 or p["automazione"]:
        s.append(Volume(p["gain_db"], p["automazione"], inizio - sum(q.lat for q in s)))
    s.append(Pan(p["pan"]))
    return Catena(s)


Lettore = Callable[[int, int], np.ndarray]          # leggi(primo campione, quanti) -> (quanti, canali), zeri fuori dai bordi
