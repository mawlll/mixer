"""Misure: volume percepito, picchi, tagli, ronzio, rumore, dinamica, spettro, risonanze, stereo.

Tutto passa da `Misuratore`, che riceve l'audio a pezzi di qualunque lunghezza: tre ore di concerto o un brano in
memoria danno gli stessi numeri. I livelli sono in dBFS, dove 0 dB = ampiezza 1 (un seno pieno vale -3 dB RMS).
"""
import math
from pathlib import Path

import numpy as np
from numba import njit
from scipy import fft as sfft
from scipy.signal import resample_poly, sosfilt

from comune.avanzamento import Avanza, muto
from comune.errori import ErroreLavoro
from comune.onda import info_wav

from . import io_audio
from .io_audio import picchi  # noqa: F401  (firma promessa qui da INTERFACCE.md)

FS = 48000
TERZI = (20, 25, 31.5, 40, 50, 63, 80, 100, 125, 160, 200, 250, 315, 400, 500, 630, 800, 1000, 1250, 1600, 2000, 2500, 3150,
         4000, 5000, 6300, 8000, 10000, 12500, 16000, 20000)
_CENTRI = 1000 * 10 ** (np.arange(-17, 14) / 10)        # i centri esatti dei terzi d'ottava
SILENZIO_DB = -120.0
QUOTA_TAGLI = 0.2                                        # quante cime alte devono essere quadrate per parlare di tagli
_N_SPETTRO = 32768                                       # 1,5 Hz a riga: serve ai terzi sotto i 40 Hz
_N_RONZIO = 262144                                       # 5,5 s: la corrente è una riga sottile, una nota no
_ARMONICHE = 12

# filtro K di ITU-R BS.1770-4 a 48 kHz
FILTRO_K = np.array([[1.53512485958697, -2.69169618940638, 1.19839281085285, 1, -1.69065929318241, 0.73248077421585],
                      [1.0, -2.0, 1.0, 1, -1.99004745483398, 0.99007225036621]])


def db(potenza, minimo: float = SILENZIO_DB):
    """dB di una potenza (non di un'ampiezza)."""
    return np.maximum(minimo, 10 * np.log10(np.maximum(potenza, 1e-30)))


def matrice_terzi(freq: np.ndarray) -> np.ndarray:
    """(righe di frequenza, 31): quanto di ogni riga cade in ogni terzo d'ottava. Le righe a cavallo si dividono."""
    passo = freq[1] - freq[0]
    bassi, alti = _CENTRI * 10 ** (-0.05), _CENTRI * 10 ** 0.05
    sotto, sopra = freq[:, None] - passo / 2, freq[:, None] + passo / 2
    return np.clip(np.minimum(sopra, alti) - np.maximum(sotto, bassi), 0, None) / passo


# ------------------------------------------------------------------------------ volume percepito
def lufs_da_quarti(energia: np.ndarray) -> float | None:
    """LUFS integrato da energie K di 100 ms (canali già sommati), con le due soglie della norma. None = silenzio."""
    if len(energia) < 4:
        if not len(energia) or energia.mean() <= 0:
            return None
        l = -0.691 + 10 * math.log10(energia.mean() + 1e-30)
        return l if l > -70 else None
    s = np.concatenate([[0.0], np.cumsum(energia)])
    blocchi = (s[4:] - s[:-4]) / 4                      # 400 ms, uno ogni 100
    vivi = blocchi[-0.691 + db(blocchi, -200) > -70]
    if not len(vivi):
        return None
    soglia = vivi.mean() * 0.1                          # -10 LU
    return float(-0.691 + 10 * math.log10(vivi[vivi > soglia].mean()))


def lra_da_quarti(energia: np.ndarray) -> float | None:
    """Escursione di volume (EBU 3342): fra il 10° e il 95° percentile del volume su 3 secondi."""
    if len(energia) < 60:
        return None
    s = np.concatenate([[0.0], np.cumsum(energia)])
    b = (s[30:] - s[:-30]) / 30
    b = b[-0.691 + db(b, -200) > -70]
    if not len(b):
        return None
    v = -0.691 + db(b, -200)
    v = v[v > -0.691 + 10 * math.log10(b.mean()) - 20]
    return float(np.percentile(v, 95) - np.percentile(v, 10))


# ------------------------------------------------------------------------------ picco vero e tagli
def picco_vero(x: np.ndarray, minimo: float = 0.0) -> float:
    """Picco (ampiezza) fra i campioni, sovracampionato 4 volte. Guarda solo i pezzi che possono superare `minimo`
    o il picco a campioni: fra due campioni si sale al massimo di pochi dB."""
    passo = 4800
    massimi = np.maximum.reduceat(np.abs(x).max(axis=1), np.arange(0, len(x), passo))
    tetto = max(minimo, float(massimi.max(initial=0)))
    vero = tetto
    for i in np.argsort(-massimi):
        if massimi[i] < 0.6 * vero or massimi[i] <= 0:
            break
        a = max(0, i * passo - 64)
        # il pezzo è tagliato di netto: i primi e ultimi campioni squillano per il taglio, non per la musica
        y = np.abs(resample_poly(x[a:(i + 1) * passo + 64], 4, 1, axis=0))[64:-64]
        vero = max(vero, float(y.max(initial=0)))
    return vero


@njit(cache=True)
def _tagli(x, tetto, tetto_molle, posti):
    """Cime tagliate in un canale: campioni di fila quasi uguali, alti, con un salto deciso prima o dopo. Il salto
    distingue un taglio dalla cima dolce di una nota grave, che a 16 bit è piatta anche lei.
    Due misure. File mai ricampionato: almeno 3 campioni identici. File passato da 44,1 a 48 kHz: la cima ondula, allora
    si prende tutto il tratto sopra l'80% del suo massimo e si guarda se la metà è alta quanto i bordi (una cima vera è
    tonda: ai bordi sta più in basso di un decimo e oltre). Qualche cima quadrata c'è anche in un suono sano: per
    questo si contano pure tutte le cime alte, e decide la quota.
    Scrive l'inizio dei tratti in `posti`; torna (campioni, tratti esatti, tratti ondulati, cime alte)."""
    n, i, campioni, tratti, molli, alte = len(x), 1, 0, 0, 0, 0
    while i < n - 1:
        v = abs(x[i])
        if v < tetto:
            i += 1
            continue
        trovato = 0
        j = i
        while j + 1 < n and abs(x[j + 1] - x[j]) <= 2e-5 and x[j + 1] * x[i] > 0:
            j += 1
        if j - i + 1 >= 3 and j + 1 < n:
            prima = v - abs(x[i - 1]) if x[i - 1] * x[i] > 0 else v
            dopo = abs(x[j]) - abs(x[j + 1]) if x[j + 1] * x[j] > 0 else abs(x[j])
            if min(prima, dopo) > 0 and max(prima, dopo) >= 0.002 * v:
                trovato = j - i + 1
        if not trovato and v >= 0.8 * tetto_molle and (abs(x[i - 1]) < 0.8 * tetto_molle or x[i - 1] * x[i] <= 0):
            # il lobo intero, poi solo la parte sopra l'80% del suo massimo
            j, cima = i, v
            while j + 1 < n and x[j + 1] * x[i] > 0 and abs(x[j + 1]) >= 0.8 * tetto_molle:
                j += 1
                cima = max(cima, abs(x[j]))
            a, b = i, j
            while abs(x[a]) < 0.8 * cima:
                a += 1
            while abs(x[b]) < 0.8 * cima:
                b -= 1
            lungo = b - a + 1
            if cima >= tetto_molle and lungo >= 6 and b + 1 < n:
                alte += 1
                t = lungo // 3
                mezzo = 0.0
                for k in range(a + t, b - t + 1):
                    mezzo += abs(x[k])
                mezzo /= b - t + 1 - a - t
                bordi = (abs(x[a + 1]) + abs(x[b - 1])) / 2
                if mezzo - bordi <= 0.03 * cima and min(abs(x[a + 1]), abs(x[b - 1])) >= 0.9 * mezzo:
                    trovato = lungo
                    molli += 1
                    tratti -= 1
        if trovato:
            campioni += trovato
            if tratti + molli < len(posti):
                posti[tratti + molli] = i
            tratti += 1
            i += trovato
        else:
            i += 1
    return campioni, tratti, molli, alte


# ------------------------------------------------------------------------------ il misuratore
class Misuratore:
    """dai(pezzo) quante volte serve, poi i risultati. Pezzi (n, canali) a 48 kHz."""

    def __init__(self, canali: int, tutto: bool = True):
        self.canali, self.tutto = canali, tutto         # tutto=False: niente tagli e ronzio (più svelto)
        self.campioni = 0
        self.picco = self.vero = 0.0
        self._k = np.zeros((2, 2, canali))
        self._resto = np.zeros((0, canali), np.float32)
        self._bordo = np.zeros((0, canali), np.float32)     # fine del pezzo di prima: il picco vero ci passa sopra
        self._resto_k = np.zeros((0, canali))
        self._quarti, self._piatti = [], []             # energia su 100 ms: K e senza filtro, per canale
        self._somme = np.zeros((canali, canali))
        self._finestra = np.hanning(_N_SPETTRO).astype(np.float32)
        self._potenza = np.zeros(_N_SPETTRO // 2 + 1)
        self._persistenti: list[np.ndarray] = []        # spettri in dB a 1/12 d'ottava, uno ogni 0,7 s
        self._quadri = 0
        self._coda = np.zeros((0, canali), np.float32)
        self._coda_r = np.zeros(0, np.float32)
        self._ronzio: list[np.ndarray] = []
        self._ultimi = np.zeros((2, canali), np.float32)
        self.tagli_campioni = self.tagli_tratti = self.tagli_molli = self.cime_alte = 0
        self.tagli_secondi: list[float] = []
        freq = np.arange(_N_SPETTRO // 2 + 1) * FS / _N_SPETTRO
        self.freq12 = 40 * 2 ** (np.arange(0, 12 * 8.7) / 12)
        bordi = np.searchsorted(freq, np.concatenate([self.freq12 * 2 ** (-1 / 24), [self.freq12[-1] * 2 ** (1 / 24)]]))
        self._dodici = [(a, max(b, a + 1)) for a, b in zip(bordi, bordi[1:])]
        self._terzi = matrice_terzi(freq)

    def dai(self, x: np.ndarray) -> None:
        if not len(x):
            return
        x = x.astype(np.float32, copy=False)
        self._livelli(x)
        self._spettro(x)
        if self.tutto:
            self._cerca_tagli(x)
            self._cerca_ronzio(x)
        self.campioni += len(x)

    def _livelli(self, x: np.ndarray) -> None:
        self.picco = max(self.picco, float(np.abs(x).max()))
        self.vero = picco_vero(np.concatenate([self._bordo, x]), max(self.vero, self.picco))
        self._bordo = x[-128:]
        self._somme += np.einsum("ij,ik->jk", x, x, dtype=np.float64)
        y, self._k = sosfilt(FILTRO_K, x.astype(np.float64), axis=0, zi=self._k)
        y = np.concatenate([self._resto_k, y])
        z = np.concatenate([self._resto, x])
        n = len(y) // 4800
        if n:
            self._quarti.append((y[:n * 4800].reshape(n, 4800, self.canali) ** 2).mean(axis=1))
            self._piatti.append((z[:n * 4800].reshape(n, 4800, self.canali).astype(np.float64) ** 2).mean(axis=1))
        self._resto_k, self._resto = y[n * 4800:], z[n * 4800:]

    def _spettro(self, x: np.ndarray) -> None:
        x = np.concatenate([self._coda, x])
        passo = _N_SPETTRO  # senza sovrapposizione: su un brano intero la media è già stabile
        n = len(x) // passo
        for i in range(0, n, 16):
            q = x[i * passo:min(n, i + 16) * passo].reshape(-1, passo, self.canali)
            s = sfft.rfft(q * self._finestra[None, :, None], axis=1, workers=4)
            p = (s.real ** 2 + s.imag ** 2).mean(axis=2) * 2 / (_N_SPETTRO * float((self._finestra ** 2).sum()))
            self._potenza += p.sum(axis=0)
            self._quadri += len(p)
            c = np.concatenate([np.zeros((len(p), 1)), np.cumsum(p, axis=1, dtype=np.float64)], axis=1)
            self._persistenti.append(np.stack([(c[:, b] - c[:, a]) / (b - a) for a, b in self._dodici], axis=1).astype(np.float32))
        self._coda = x[n * passo:]

    def _cerca_tagli(self, x: np.ndarray) -> None:
        y = np.concatenate([self._ultimi, x])
        for c in range(self.canali):
            tetto = max(0.05, 0.6 * self.picco)
            posti = np.zeros(200, np.int64)
            campioni, tratti, molli, alte = _tagli(np.ascontiguousarray(y[:, c]), tetto, max(0.05, 0.85 * self.picco), posti)
            self.tagli_campioni += campioni
            self.tagli_tratti += tratti
            self.tagli_molli += molli
            self.cime_alte += alte
            for k in posti[:min(tratti + molli, 200)]:
                s = round((self.campioni + int(k) - 2) / FS, 1)
                if len(self.tagli_secondi) < 50 and all(abs(s - v) >= 1 for v in self.tagli_secondi[-3:]):
                    self.tagli_secondi.append(max(0.0, s))
        self._ultimi = y[-2:]

    def _cerca_ronzio(self, x: np.ndarray) -> None:
        """Per ogni finestra: energia intorno a 50, 100, 150... e 60, 120, 180..., e quella dei vicini."""
        m = np.concatenate([self._coda_r, x.mean(axis=1, dtype=np.float32) if self.canali > 1 else x[:, 0]])
        passo = _N_RONZIO // 2
        n = max(0, len(m) // passo - 1)
        for i in range(n):
            q = m[i * passo:i * passo + _N_RONZIO]
            if float(np.abs(q).max()) < 1e-6:
                continue
            s = sfft.rfft(q * np.hanning(_N_RONZIO).astype(np.float32), workers=4)
            p = s.real ** 2 + s.imag ** 2
            riga = np.zeros((2, _ARMONICHE, 2))
            for r, rete in enumerate((50, 60)):
                for h in range(_ARMONICHE):
                    f = rete * (h + 1)
                    k, d = f * _N_RONZIO / FS, FS / _N_RONZIO
                    largo = 1 + 0.0012 * f / d                      # la rete e l'orologio non sono mai esatti
                    a, b = int(k - largo), int(k + largo) + 2
                    cima = a + int(np.argmax(p[a:b]))
                    lato, fianco = int(9 / d), int(0.7 / d)
                    vicini = np.concatenate([p[max(1, cima - lato):cima - fianco], p[cima + fianco:cima + lato]])
                    # una nota ha un attacco e una fine, quindi è larga: alza anche i fianchi a pochi decimi di Hz
                    fianchi = max(p[cima - fianco:cima - 2].max(), p[cima + 3:cima + fianco + 1].max())
                    riga[r, h] = p[cima], max(np.median(vicini), fianchi / 4)
            self._ronzio.append(riga)
        self._coda_r = m[n * passo:]

    # -------------------------------------------------------------------------- risultati
    def _chiudi_spettro(self) -> None:
        if len(self._coda) and (not self._quadri or len(self._coda) > _N_SPETTRO // 2):
            coda, self._coda = self._coda, np.zeros((0, self.canali), np.float32)
            quadro = np.zeros((_N_SPETTRO, self.canali), np.float32)
            quadro[:len(coda)] = coda
            pieno = _N_SPETTRO / len(coda)
            prima = self._potenza.copy()
            self._spettro(quadro)
            self._potenza = prima + (self._potenza - prima) * pieno

    @property
    def energie_k(self) -> np.ndarray:
        """Energia K su 100 ms, canali sommati."""
        return np.concatenate(self._quarti).sum(axis=1) if self._quarti else np.zeros(0)

    @property
    def energie(self) -> np.ndarray:
        """Energia vera su 100 ms, media dei canali."""
        return np.concatenate(self._piatti).mean(axis=1) if self._piatti else np.zeros(0)

    def spettro(self) -> dict:
        self._chiudi_spettro()
        p = (self._potenza / max(1, self._quadri)) @ self._terzi
        return {"freq": list(TERZI), "db": [round(float(v), 1) for v in db(p)]}

    def risonanze(self, massimo: int = 6) -> list[dict]:
        """Frequenze strette che sporgono sempre, non solo in una nota: [{"freq","sporgenza_db","q"}].

        Di ogni dodicesimo d'ottava si guarda la sporgenza sui vicini (un'ottava) quadro per quadro e si tiene quella
        che c'è almeno nel 40% del tempo suonato: una nota che va e viene non passa, una scatola che risuona sì.
        """
        self._chiudi_spettro()
        if not self._persistenti:
            return []
        p = db(np.concatenate(self._persistenti), -140)
        totale = p.max(axis=1)
        p = p[totale > max(totale.max() - 40, -100)]
        if len(p) < 4:
            return []
        n = p.shape[1]
        intorno = np.stack([np.median(p[:, max(0, i - 6):i + 7], axis=1) for i in range(n)], axis=1)
        sporge = np.percentile(p - intorno, 60, axis=0)
        fuori = []
        ordine = [int(i) for i in np.argsort(-sporge) if 80 <= self.freq12[i] <= 12000 and sporge[i] >= 5]
        for i in ordine:
            if any(abs(i - j) <= 3 for j, _ in fuori):
                continue
            largo = 1 + sum(1 for v in (i - 1, i + 1) if 0 <= v < n and sporge[v] > sporge[i] / 2)
            fuori.append((i, largo))
            if len(fuori) == massimo:
                break
        return [{"freq": round(float(self.freq12[i]), 1), "sporgenza_db": round(float(sporge[i]), 1),
                 "q": round(1 / (2 ** (w / 24) - 2 ** (-w / 24)), 1)} for i, w in sorted(fuori)]

    def ronzio(self) -> dict:
        """Il ronzio non smette mai: di ogni riga si guardano i momenti in cui lì intorno la musica tace (il 10% più
        quieto, almeno tre finestre) e si pretende che anche negli altri momenti la riga non scenda mai sotto quel livello.
        Servono una decina di secondi di audio e qualche pausa: sotto la musica piena non si sente e non si misura."""
        vuoto = {"presente": False, "freq": 50, "sporgenza_db": 0.0, "armoniche": []}
        if len(self._ronzio) < 3:
            return vuoto
        r = np.stack(self._ronzio)
        quieti = np.argsort(r[..., 1], axis=0)[:max(3, len(r) // 10)]
        riga = np.take_along_axis(r[..., 0], quieti, axis=0)
        vicini = np.take_along_axis(r[..., 1], quieti, axis=0)
        sporge = 10 * np.log10((np.median(riga, axis=0) + 1e-20) / (np.median(vicini, axis=0) + 1e-20))
        resta = np.percentile(r[..., 0], 5, axis=0) >= 0.15 * np.median(riga, axis=0)
        forti = (sporge >= 10) & (np.mean(riga > 6 * vicini, axis=0) >= 0.8) & resta
        punti = (np.where(forti, sporge, 0)).sum(axis=1)
        rete = int(np.argmax(punti))
        chi = np.flatnonzero(forti[rete])
        massimo = float(sporge[rete][chi].max()) if len(chi) else float(max(0.0, sporge[rete][:4].max()))
        presente = len(chi) >= 2 or (len(chi) == 1 and chi[0] <= 2 and massimo >= 16)
        return {"presente": bool(presente), "freq": (50, 60)[rete], "sporgenza_db": round(massimo, 1),
                "armoniche": [{"freq": (50, 60)[rete] * int(h + 1), "sporgenza_db": round(float(sporge[rete][h]), 1)} for h in chi] if presente else []}

    def rumore(self) -> dict:
        """Il fondo è il livello dei momenti più quieti (1° percentile, su 400 ms). Se la musica non si ferma mai è
        solo un tetto: il rumore vero sta lì o più sotto, e `certo` è falso."""
        e = self.energie
        if len(e) < 8:
            return {"fondo_db": None, "rapporto_db": None, "certo": False}
        s = np.concatenate([[0.0], np.cumsum(e)])
        q = db((s[4:] - s[:-4]) / 4, -140)
        q = q[q > -110]                                 # il silenzio digitale non è rumore di fondo
        if not len(q):
            return {"fondo_db": None, "rapporto_db": None, "certo": False}
        fondo, forte = float(np.percentile(q, 1)), float(np.percentile(q, 90))
        return {"fondo_db": round(fondo, 1), "rapporto_db": round(forte - fondo, 1), "certo": forte - fondo >= 25}

    def dinamica(self) -> dict:
        """Quanto cambia il volume mentre si suona: scarto fra i 100 ms forti (90°) e quelli piani (30° percentile)."""
        v = db(self.energie, -140)
        v = v[v > (v.max() - 45 if len(v) else 0)]
        if len(v) < 10:
            return {"escursione_db": None, "attiva": 0.0}
        return {"escursione_db": round(float(np.percentile(v, 90) - np.percentile(v, 30)), 1),
                "attiva": round(len(v) / len(self.energie), 3)}

    def correlazione(self) -> float | None:
        if self.canali != 2:
            return None
        a, b, c = self._somme[0, 0], self._somme[1, 1], self._somme[0, 1]
        return round(float(c / math.sqrt(a * b)), 3) if a > 1e-9 and b > 1e-9 else None

    def sbilancio_db(self) -> float | None:
        """Quanto il sinistro è più forte del destro; un canale muto dà oltre 30 dB, due danno None."""
        if self.canali != 2:
            return None
        a, b = (float(self._somme[c, c]) / max(1, self.campioni) + 1e-12 for c in (0, 1))
        return round(10 * math.log10(a / b), 1) if max(a, b) > 2e-12 else None

    def rms_db(self) -> float:
        return float(db(np.trace(self._somme) / self.canali / max(1, self.campioni)))

    def base(self) -> dict:
        """I «dettagli» di una traccia (INTERFACCE.md §4)."""
        lufs = lufs_da_quarti(self.energie_k)
        picco, rms = float(db(self.picco ** 2)), self.rms_db()
        return {"lufs": None if lufs is None else round(lufs, 1), "picco_db": round(picco, 1), "rms_db": round(rms, 1),
                "cresta_db": round(picco - rms, 1), "correlazione": self.correlazione(), "spettro": self.spettro()}

    def tagli(self) -> dict:
        minuti = max(1 / 60, self.campioni / FS / 60)
        molli = self.tagli_molli
        if molli < 10 or molli < QUOTA_TAGLI * self.cime_alte:
            if self.tagli_tratti < 3:
                return {"campioni": 0, "tratti": 0, "gravita": "nessuno", "secondi": []}
            molli = 0
        n = self.tagli_tratti + molli
        # qualche tratto isolato in ore di musica non si sente e può essere un caso
        gravita = "nessuno" if n < 3 or n / minuti < 2 else "forte" if n / minuti > 20 else "lieve"
        return {"campioni": self.tagli_campioni, "tratti": n, "gravita": gravita, "secondi": sorted(self.tagli_secondi)}


# ------------------------------------------------------------------------------ da fuori
def misura_traccia(audio: np.ndarray) -> dict:
    m = Misuratore(audio.shape[1], tutto=False)
    for i in range(0, len(audio), 30 * FS):
        m.dai(audio[i:i + 30 * FS])
    return m.base()


def spettro(audio: np.ndarray) -> dict:
    m = Misuratore(audio.shape[1], tutto=False)
    for i in range(0, len(audio), 30 * FS):
        m._spettro(audio[i:i + 30 * FS].astype(np.float32, copy=False))
    return m.spettro()


def analizza(percorso: Path, *, avanza: Avanza = muto) -> dict:
    info = info_wav(percorso)
    if info.campioni < 1:
        raise ErroreLavoro("il file audio è vuoto")
    m = Misuratore(info.canali)
    for x in io_audio.blocchi(percorso, 20.0):
        m.dai(x)
        avanza(0.98 * m.campioni / info.campioni, "misuro livelli, rumore e spettro")
    b = m.base()
    lra = lra_da_quarti(m.energie_k)
    fuori = {"v": 1, "lufs": b["lufs"], "lra": None if lra is None else round(lra, 1), "picco_db": b["picco_db"],
             "picco_vero_db": round(float(db(m.vero ** 2)), 1), "rms_db": b["rms_db"], "cresta_db": b["cresta_db"],
             "correlazione": b["correlazione"], "sbilancio_db": m.sbilancio_db(), "clipping": m.tagli(), "ronzio": m.ronzio(), "rumore": m.rumore(),
             "dinamica": m.dinamica(), "risonanze": m.risonanze(), "spettro": b["spettro"]}
    fuori["avvisi"] = avvisi(fuori)
    avanza(1.0)
    return fuori


def _it(v: float, cifre: int = 1) -> str:
    return f"{v:.{cifre}f}".replace(".", ",").replace("-", "−")


def avvisi(a: dict) -> list[dict]:
    """Quello che un fonico direbbe guardando i numeri."""
    fuori = []

    def di(livello: str, testo: str) -> None:
        fuori.append({"livello": livello, "testo": testo})

    if a["lufs"] is None:
        di("grave", "La registrazione è muta o quasi.")
        return fuori
    c = a["clipping"]
    if c["gravita"] != "nessuno":
        di("grave" if c["gravita"] == "forte" else "attenzione",
           f"Picchi tagliati in {c['tratti']} punti: l'ingresso era troppo alto. «Ricostruisci i picchi tagliati» può aiutare.")
    elif a["picco_vero_db"] > 0.5:
        di("info", f"Fra un campione e l'altro si arriva a {_it(a['picco_vero_db'])} dB sopra il massimo: in ascolto diretto può distorcere.")
    if a["ronzio"]["presente"]:
        di("attenzione", f"Ronzio della corrente a {a['ronzio']['freq']} Hz, {_it(a['ronzio']['sporgenza_db'], 0)} dB sopra quello che ha intorno.")
    r = a["rumore"]
    if r["certo"] and r["rapporto_db"] < 40 and r["fondo_db"] > -60:
        di("info", f"Rumore di fondo a {_it(r['fondo_db'], 0)} dB, solo {_it(r['rapporto_db'], 0)} dB sotto la musica.")
    if a["picco_db"] < -24:
        di("attenzione", f"Registrata molto bassa (picco {_it(a['picco_db'], 0)} dB): alzandola sale anche il fruscio.")
    s = a.get("sbilancio_db") or 0.0            # le analisi vecchie non ce l'hanno
    basso = "destro" if s > 0 else "sinistro"
    if abs(s) > 30:
        di("grave", f"Il canale {basso} è muto o quasi: controlla cavo e ingresso.")
    elif abs(s) > 3:                            # soglia di buon senso, non tarata su registrazioni vere
        di("attenzione", f"Il canale {basso} è {_it(abs(s))} dB più basso dell'altro.")
    if a["correlazione"] is not None:
        if a["correlazione"] < -0.3:
            di("attenzione", "I due canali sono in controfase: in mono la musica quasi sparisce.")
        elif a["correlazione"] > 0.995 and abs(s) < 1:
            di("info", "I due canali sono uguali: è una registrazione mono.")
    if a["cresta_db"] < 9:
        di("info", f"Già molto compressa (solo {_it(a['cresta_db'], 0)} dB fra picchi e media): meglio non comprimere ancora.")
    s = dict(zip(a["spettro"]["freq"], a["spettro"]["db"]))
    if max(s[f] for f in (10000, 12500, 16000)) < max(s.values()) - 65:
        di("info", "Quasi niente sopra i 10 kHz: suono chiuso all'origine.")
    return fuori
