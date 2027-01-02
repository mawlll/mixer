"""Il mix automatico: regole da fonico applicate a quello che si misura, ogni scelta col suo perché.

Si procede come al banco. Prima si decide CHE COSA suona (mai una registrazione e le sue parti insieme), poi volumi,
filtri, equalizzazione, spazio fra gli strumenti, dinamica, posizione, ambiente, master. I tre caratteri partono dalle
stesse misure e fanno scelte diverse:
  naturale  poca compressione, niente saturazione, stanza piccola, volume finale basso: il gruppo com'era;
  calda     nastro e valvole, medio-bassi pieni, alti morbidi, piastra lunga;
  moderna   dinamica stretta, batteria e voce davanti, alti aperti, largo, volume alto.

Casi più comuni: un solo stereo di un live (allora ritocchi da master), le sue parti separate
da Demucs (mano leggera, mai gate, niente spinta sugli alti: verrebbero fuori gli artefatti) o mixer più registratore di sala.
"""
import math
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from scipy import fft as sfft
from scipy.signal import butter, sosfilt, sosfiltfilt

from comune import schema
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro
from comune.filtri import biquad_filtro, risposta_db, risposta_eq_db
from comune.onda import info_wav

from . import analisi, effetti, io_audio

FS = 48000
CENTRI = np.array(analisi.TERZI)
_SIBILO = butter(2, 5500, "highpass", fs=FS, output="sos")
_N = 8192
_MONO_DB = 10 * math.log10(0.5)  # una traccia mono al centro esce dal pan a -3,01 dB per lato
_ATTESO_LUFS = -20.0            # volume della voce (o del mix stereo) prima del master: tanto margine, nessun picco

# Equilibrio di un disco rock finito, terzi d'ottava rispetto alla media 500-2000 Hz: è la media misurata su cinque
# master in studio di genere rock (fra un brano e l'altro cambia di circa 1 dB). Vale quando non c'è un riferimento.
CURVA_DISCO = np.array([-24.3, -16.4, -7.0, -2.4, -0.6, 2.6, 0.7, 3.2, 1.9, 2.4, 2.0, 1.1, 2.3, 1.4, 1.0, 2.5, 1.7, -0.2, -0.7, -2.9, -1.4,
                        -4.4, -5.9, -6.9, -8.2, -9.8, -11.1, -13.0, -15.4, -19.2, -23.9])

# Volume percepito di ogni ruolo rispetto alla voce (LU)
EQUILIBRIO = {"voce": 0.0, "cori": -6.0, "cassa": -3.0, "rullante": -3.0, "panoramici": -9.0, "batteria": -1.0, "basso": -4.0,
              "chitarra": -5.0, "tastiera": -8.0, "altro": -5.0, "ambiente": -13.0, "mix_stereo": 0.0}
MANDATE = {"voce": -15.0, "cori": -12.0, "rullante": -14.0, "panoramici": -22.0, "batteria": -23.0, "chitarra": -20.0, "tastiera": -18.0,
           "altro": -22.0}
# (frequenza minima, massima) dove può stare il taglia bassi
TAGLIO = {"cassa": (25, 40), "rullante": (70, 120), "panoramici": (120, 300), "batteria": (25, 40), "basso": (28, 45), "chitarra": (70, 120),
          "tastiera": (40, 100), "voce": (70, 130), "cori": (100, 180), "ambiente": (90, 180), "mix_stereo": (22, 35), "altro": (30, 60)}
RAPPORTI = {"cassa": 4.0, "rullante": 4.0, "panoramici": 2.0, "batteria": 2.0, "basso": 4.0, "chitarra": 2.5, "tastiera": 2.0, "voce": 3.0, "cori": 3.5,
            "altro": 2.0}
CORTO = {"cassa": 5, "rullante": 6, "panoramici": 9, "batteria": 8, "basso": 4, "chitarra": 5, "tastiera": 6, "voce": 5, "cori": 5, "altro": 6}
# (nome, banda sotto esame, banda di confronto, dislivello normale, verso, tipo, frequenza, q, massimo)
# verso -1 = se supera il normale si taglia; +1 = se manca si alza
TIMBRO = {
    "voce": [("fango", (180, 450), (800, 3000), 4.0, -1, "campana", 300, 0.9, 4.0),
             ("presenza", (2500, 5000), (400, 1500), -13.0, 1, "campana", 3500, 0.8, 3.0),
             ("aria", (9000, 15000), (1000, 3000), -22.0, 1, "scaffale_alto", 10000, 1.0, 2.5)],
    "chitarra": [("fango", (150, 350), (700, 2500), 3.0, -1, "campana", 250, 0.9, 4.0),
                 ("asprezza", (2500, 4500), (700, 2000), 1.0, -1, "campana", 3300, 1.2, 3.0)],
    "tastiera": [("fango", (180, 450), (700, 2500), 4.0, -1, "campana", 300, 0.9, 3.0)],
    "basso": [("rimbombo", (150, 300), (50, 120), 0.0, -1, "campana", 210, 1.0, 3.0),
              ("definizione", (700, 1500), (60, 200), -26.0, 1, "campana", 900, 0.9, 3.0)],
    "cassa": [("scatola", (250, 500), (45, 110), -10.0, -1, "campana", 350, 1.0, 5.0),
              ("battente", (2500, 5000), (45, 110), -24.0, 1, "campana", 3500, 0.9, 4.0)],
    "rullante": [("scatola", (400, 800), (150, 300), 0.0, -1, "campana", 550, 1.1, 4.0),
                 ("schiocco", (3000, 6000), (150, 300), -10.0, 1, "campana", 4500, 0.8, 3.0)],
    "panoramici": [("asprezza", (2500, 5000), (7000, 14000), 4.0, -1, "campana", 3500, 0.9, 3.0)],
    "batteria": [("scatola", (300, 600), (50, 120), -4.0, -1, "campana", 420, 0.9, 3.0)],
    "cori": [("fango", (180, 500), (800, 3000), 2.0, -1, "campana", 320, 0.8, 4.0)],
    "altro": [("fango", (180, 400), (700, 2500), 6.0, -1, "campana", 280, 0.9, 2.5)],
}
# chi ha bisogno di quale banda, e chi gli si mette davanti: (ruolo da liberare, banda, chi si sposta)
SPAZIO = [(("voce",), (1000, 4000), ("chitarra", "tastiera", "altro", "cori")), (("cassa", "batteria"), (45, 100), ("basso",)),
          (("basso",), (63, 200), ("chitarra", "tastiera", "altro"))]

# Quello che distingue i caratteri. `mano` = quanto si interviene su equilibrio e mascheramento (0..1).
CARATTERI = {
    "naturale": {"nome": "Naturale", "mano": 0.5, "ruoli": {"ambiente": 2.0, "voce": 0.0, "panoramici": 0.5}, "schiaccia": 0.6, "maschera_max": 2.0,
                 "gate_db": 0.0, "pan": 0.7, "mandate": -4.0, "eco": False, "automazione": 0.0,
                 "riverbero": {"tipo": "stanza", "decadimento_s": 0.7, "predelay_ms": 8.0, "smorzamento_hz": 6500.0, "hpf_hz": 200.0},
                 "saturazione": {}, "master_eq": [], "colla": (1.5, 1.0, 40.0, 300.0), "master_sat": 0.0, "larghezza": 1.0, "mono_sotto": 0.0,
                 "lufs": -16.0, "schiaccio_max": 2.5, "abbina": 0.25, "tono_max": 2.0},
    "calda": {"nome": "Calda", "mano": 0.7, "ruoli": {"basso": 1.0, "panoramici": -1.5, "chitarra": 0.5, "voce": -0.5}, "schiaccia": 1.0, "maschera_max": 2.5,
              "gate_db": 6.0, "pan": 0.85, "mandate": 0.0, "eco": False, "automazione": 0.3,
              "riverbero": {"tipo": "piastra", "decadimento_s": 1.9, "predelay_ms": 20.0, "smorzamento_hz": 4500.0, "hpf_hz": 220.0},
              "saturazione": {"voce": ("valvola", -4.0, 0.35), "basso": ("nastro", -2.0, 0.5), "chitarra": ("nastro", -4.0, 0.35),
                              "batteria": ("nastro", -4.0, 0.35), "cassa": ("nastro", -4.0, 0.4), "rullante": ("nastro", -4.0, 0.4),
                              "altro": ("nastro", -5.0, 0.3), "tastiera": ("nastro", -5.0, 0.3)},
              "master_eq": [("scaffale_basso", 110.0, 1.2, "più corpo sotto"), ("scaffale_alto", 8000.0, -1.5, "alti più morbidi")],
              "colla": (2.0, 2.0, 30.0, 250.0), "master_sat": 0.4, "larghezza": 1.0, "mono_sotto": 70.0, "lufs": -14.0, "schiaccio_max": 4.0,
              "abbina": 0.35, "tono_max": 2.5},
    "moderna": {"nome": "Moderna", "mano": 1.0, "ruoli": {"cassa": 1.5, "rullante": 1.5, "batteria": 1.5, "voce": 0.5, "chitarra": -0.5, "ambiente": -3.0},
                "schiaccia": 1.6, "maschera_max": 4.0, "gate_db": 12.0, "pan": 1.0, "mandate": -2.0, "eco": True, "automazione": 0.5,
                "riverbero": {"tipo": "piastra", "decadimento_s": 1.1, "predelay_ms": 35.0, "smorzamento_hz": 9000.0, "hpf_hz": 300.0},
                "saturazione": {"basso": ("morbida", 0.0, 0.3), "voce": ("nastro", -2.0, 0.25)},
                "master_eq": [("scaffale_basso", 70.0, 1.0, "peso sotto"), ("campana", 300.0, -1.2, "meno nebbia"), ("scaffale_alto", 10000.0, 1.5, "alti aperti")],
                "colla": (2.5, 3.0, 15.0, 120.0), "master_sat": 0.5, "larghezza": 1.12, "mono_sotto": 110.0, "lufs": -10.5, "schiaccio_max": 7.0,
                "abbina": 0.5, "tono_max": 3.0},
}


def _it(v: float, cifre: int = 1) -> str:
    return f"{v:.{cifre}f}".replace(".", ",").replace("-", "−")


def _hz(f: float) -> str:
    return f"{_it(f / 1000, 1)} kHz".replace(",0 ", " ") if f >= 1000 else f"{f:.0f} Hz"


# ------------------------------------------------------------------------------ misure
@dataclass
class Canale:
    """Una traccia che suona, con le sue misure."""
    id: str
    nome: str
    ruolo: str
    percorso: Path
    separata: bool              # parte nata da Demucs o da una sottrazione: mano leggera
    famiglia: str               # tracce con la stessa famiglia sommate ridanno la registrazione madre
    lufs: float = -70.0
    picco_db: float = -120.0
    cresta_db: float = 0.0
    correlazione: float | None = None
    mono: bool = False
    terzi: np.ndarray = field(default_factory=lambda: np.full(31, -120.0))
    risonanze: list = field(default_factory=list)
    picchi: np.ndarray = field(default_factory=lambda: np.zeros(0))         # dB, uno ogni 50 ms, solo dove suona
    sibilo: np.ndarray = field(default_factory=lambda: np.zeros(0))         # come sopra, sopra i 5,5 kHz
    energia: np.ndarray = field(default_factory=lambda: np.zeros(0))        # K, ogni 100 ms
    bande: np.ndarray = field(default_factory=lambda: np.zeros((0, 31)))    # dB, ogni 171 ms
    estratto: np.ndarray | None = None

    @property
    def muta(self) -> bool:
        return self.lufs <= -65 or not len(self.picchi)

    @property
    def largo(self) -> bool:
        return self.correlazione is not None and self.correlazione < 0.97

    def p(self, quale: float) -> float:
        return float(np.percentile(self.picchi, quale))

    def banda(self, da: float, a: float) -> float:
        dentro = (CENTRI >= da * 0.99) & (CENTRI <= a * 1.01)
        return float(10 * np.log10(np.mean(10 ** (self.terzi[dentro] / 10)) + 1e-13))


def _misura(c: Canale, avanza: Avanza) -> None:
    info = info_wav(c.percorso)
    m = analisi.Misuratore(info.canali, tutto=False)
    freq = np.arange(_N // 2 + 1) * FS / _N
    terzi, finestra = analisi.matrice_terzi(freq), np.hanning(_N).astype(np.float32)
    stato, resto = np.zeros((1, 2, info.canali)), np.zeros((0, info.canali), np.float32)
    picchi, sibilo, bande = [], [], []
    letti = 0
    for x in io_audio.blocchi(c.percorso, 128 * _N / FS):       # 22 secondi: abbastanza corto per `avanza`
        m.dai(x)
        letti += len(x)
        k = np.arange(0, len(x), 2400)
        picchi.append(np.maximum.reduceat(np.abs(x).max(axis=1), k))
        if c.ruolo in ("voce", "cori"):
            y, stato = sosfilt(_SIBILO, x, axis=0, zi=stato)
            sibilo.append(np.maximum.reduceat(np.abs(y).max(axis=1), k))
        z = np.concatenate([resto, x])
        n = len(z) // _N
        if n:
            s = sfft.rfft(z[:n * _N].reshape(n, _N, -1) * finestra[None, :, None], axis=1, workers=4)
            p = (s.real ** 2 + s.imag ** 2).mean(axis=2) * 2 / (_N * float((finestra ** 2).sum()))
            bande.append(p @ terzi)
        resto = z[n * _N:]
        avanza(letti / max(1, info.campioni), f"ascolto «{c.nome}»")
    b = m.base()
    c.lufs = b["lufs"] if b["lufs"] is not None else -70.0
    c.picco_db, c.cresta_db, c.correlazione = b["picco_db"], b["cresta_db"], b["correlazione"]
    c.mono = info.canali == 1
    mono = _MONO_DB if c.mono else 0.0
    c.terzi, c.risonanze, c.energia = np.array(b["spettro"]["db"]) + mono, m.risonanze(4), m.energie_k
    v = 20 * np.log10(np.concatenate(picchi) + 1e-8) if picchi else np.zeros(0)
    vivo = v > max(-80.0, v.max(initial=-120) - 40)
    c.picchi = v[vivo]
    if sibilo:
        c.sibilo = (20 * np.log10(np.concatenate(sibilo) + 1e-8))[vivo]
    c.bande = 10 * np.log10(np.concatenate(bande) + 1e-13) + mono if bande else np.zeros((0, 31))


# ------------------------------------------------------------------------------ motivi
class Motivi:
    def __init__(self) -> None:
        self.voci: list[dict] = []

    def __call__(self, traccia, cosa: str, campo: str, valore, unita: str, perche: str, misura: tuple[str, float, str] | None = None) -> None:
        if isinstance(traccia, str) and traccia.isdigit():
            traccia = int(traccia)
        for v in self.voci:                     # un passo dopo ha ritoccato lo stesso valore: il motivo di prima dica quello finale
            if v["campo"] == campo:
                v["valore"] = valore
        self.voci.append({"traccia": traccia, "cosa": cosa, "campo": campo, "valore": valore, "unita": unita, "perche": perche,
                          "misura": None if misura is None else {"nome": misura[0], "valore": round(float(misura[1]), 2), "unita": misura[2]}})


# ------------------------------------------------------------------------------ che cosa suona
def scegli(tracce: list[dict]) -> tuple[list[dict], list[tuple[dict, str]], dict[int, int]]:
    """(tracce che suonano, [(traccia muta, perché)], {traccia: madre più antica}).

    Le figlie prendono il posto della madre. Se una madre ha più serie di figlie (4 parti, poi 6; o una copia pulita dopo
    la separazione) vale l'ultima fatta: insieme sarebbero due volte lo stesso suono."""
    per_id = {t["id"]: t for t in tracce}
    figlie: dict[int, list[dict]] = {}
    radici, mute, capostipite = [], [], {}
    for t in tracce:
        if (t.get("dettagli") or {}).get("sottrazione", {}).get("credibile") is False:
            mute.append((t, "la sottrazione non è riuscita: quello che resta non è la voce pulita"))
        elif t.get("madre_id") in per_id and t["madre_id"] != t["id"]:
            figlie.setdefault(t["madre_id"], []).append(t)
        else:
            radici.append(t)
    suona: list[dict] = []

    def discendi(t: dict, capo: int, visti: frozenset) -> None:
        serie: list[list[dict]] = []
        for f in sorted(figlie.get(t["id"], []), key=lambda f: f["id"]):
            # nate nello stesso lavoro = scritte a pochi istanti l'una dall'altra
            if serie and f["origine"] == "separazione" == serie[-1][-1]["origine"] and abs(f.get("creato", 0) - serie[-1][-1].get("creato", 0)) < 15:
                serie[-1].append(f)
            else:
                serie.append([f])
        if not serie or t["id"] in visti:
            capostipite[t["id"]] = capo
            suona.append(t)
            return
        nomi = ", ".join(f"«{f['nome']}»" for f in serie[-1])
        mute.append((t, f"al suo posto {'suona' if len(serie[-1]) == 1 else 'suonano'} {nomi}: insieme sarebbe lo stesso suono due volte"))
        for vecchia in serie[:-1]:
            for f in vecchia:
                mute.append((f, f"c'è una lavorazione più recente della stessa traccia ({nomi})"))
                for n in _discendenza(f, figlie):
                    mute.append((n, "viene da una lavorazione superata"))
        for f in serie[-1]:
            discendi(f, capo, visti | {t["id"]})

    for r in radici:
        discendi(r, r["id"], frozenset())
    return suona, mute, capostipite


def _discendenza(t: dict, figlie: dict[int, list[dict]]) -> list[dict]:
    fuori, da_fare = [], list(figlie.get(t["id"], []))
    while da_fare:
        n = da_fare.pop()
        if n not in fuori:
            fuori.append(n)
            da_fare += figlie.get(n["id"], [])
    return fuori


def _somiglianza(a: np.ndarray, b: np.ndarray) -> float:
    """Correlazione fra due estratti in pari (0..1), sulla banda dove contano le note."""
    n = min(len(a), len(b))
    f = butter(2, [100, 3000], "bandpass", fs=FS, output="sos")
    x, y = (sosfilt(f, v[:n].mean(axis=1)) for v in (a, b))
    k = sfft.next_fast_len(2 * n, real=True)
    c = sfft.irfft(sfft.rfft(x, k) * np.conj(sfft.rfft(y, k)), k)
    vicino = np.concatenate([c[:240], c[-240:]])                # ±5 ms
    return float(np.abs(vicino).max() / (math.sqrt(float((x ** 2).sum() * (y ** 2).sum())) + 1e-12))


def _colpi(x: np.ndarray) -> np.ndarray:
    """Attacchi sugli alti (piatti, rullante), 100 al secondo."""
    y = sosfilt(butter(2, [5000, 12000], "bandpass", fs=FS, output="sos"), x.mean(axis=1))
    n = len(y) // 480
    e = np.log((y[:n * 480].reshape(n, 480) ** 2).mean(axis=1) + 1e-10)
    return np.maximum(0, np.diff(e, prepend=e[:1]))


def _tempo(estratti: list[np.ndarray]) -> tuple[float, float] | None:
    """(battiti al minuto, sicurezza 0..1) dagli attacchi, o None se il ritmo non si legge."""
    if not estratti:
        return None
    n = min(len(e) for e in estratti) // 480
    if n < 1000:
        return None
    somma = np.sum([e[:n * 480].mean(axis=1) for e in estratti], axis=0)
    e = np.log((somma.reshape(n, 480) ** 2).mean(axis=1) + 1e-8)
    o = np.maximum(0, np.diff(e, prepend=e[:1]))
    o = o - o.mean()
    c = np.correlate(o, o, "full")[n - 1:]
    if c[0] <= 0:
        return None
    c = c / c[0]
    ritardi = np.arange(33, 90)                                  # 182..67 al minuto
    punti = np.array([c[r] + 0.5 * c[min(n - 1, 2 * r)] for r in ritardi])
    k = int(np.argmax(punti))
    a, b, d = (c[ritardi[k] + i] for i in (-1, 0, 1))
    fine = 0.5 * (a - d) / (a - 2 * b + d) if a - 2 * b + d < 0 else 0.0
    return 6000 / (ritardi[k] + max(-0.5, min(0.5, fine))), float(np.clip(punti[k] / 0.6, 0, 1))


# ------------------------------------------------------------------------------ una versione
class _Versione:
    def __init__(self, canali: list[Canale], ruoli: dict[str, str], stile: str, contesto: dict, gusto: dict):
        self.canali, self.stile, self.car, self.ctx, self.gusto = canali, stile, CARATTERI[stile], contesto, gusto
        self.p = schema.predefiniti(ruoli)
        self.motivi = Motivi()
        self.perche_volume: dict[str, list[str]] = {c.id: [] for c in canali}
        self.tolti: dict[str, float] = {}           # dB che il compressore di ogni traccia toglie davvero ai colpi forti

    # ---- attrezzi
    def t(self, c: Canale) -> dict:
        return self.p["tracce"][c.id]

    def eq(self, dove: str, c: Canale | None, tipo: str, freq: float, gain: float, q: float, cosa: str, perche: str, misura=None, riserva: int = 3) -> bool:
        """Aggiunge una banda (al massimo 8, `riserva` posti restano per il gusto). Meno di 0,4 dB non si sente."""
        bande = self.t(c)["eq"] if c else self.p["master"]["eq"]
        riserva = riserva if c else 0
        gain = round(gain, 1)
        if abs(gain) < 0.4 or len(bande) >= 8 - riserva:
            return False
        bande.append({"attivo": True, "tipo": tipo, "freq": round(float(min(20000, max(20, freq))), 1), "gain_db": gain, "q": round(float(min(18, max(0.1, q))), 2)})
        self.motivi(c.id if c else "master", cosa, f"{dove}.eq[{len(bande) - 1}].gain_db", gain, "dB", perche, misura)
        return True

    # ---- passi
    def volumi(self) -> None:
        ancora = {c.famiglia: [] for c in self.canali}
        for c in self.canali:
            ancora[c.famiglia].append(c)
        soli_mix = all(c.ruolo in ("mix_stereo", "ambiente") for c in self.canali)
        for famiglia, gruppo in ancora.items():
            if len(gruppo) > 1 and all(c.separata for c in gruppo):
                self._volumi_separate(gruppo)
                continue
            for c in gruppo:
                p = self.t(c)
                obiettivo = _ATTESO_LUFS + EQUILIBRIO[c.ruolo] + self.car["ruoli"].get(c.ruolo, 0.0)
                base = c.ruolo == "mix_stereo" and any(d.ruolo == "voce" for d in self.canali)
                if base:
                    obiettivo += 3
                stessi = sum(1 for d in self.canali if d.ruolo == c.ruolo and d is not c)
                if stessi and c.ruolo not in ("mix_stereo",):
                    obiettivo -= 3 * math.log2(1 + stessi)
                if c.ruolo == "ambiente" and self.ctx["manca"]:
                    q = self.ctx["manca"]
                    su = min(8.0, 0.5 * (q["alti"] + q["bassi"]))
                    if q["colpi"] < 0.4:
                        su = max(su, 5.0)
                    if su >= 1:
                        obiettivo += su
                        self.perche_volume[c.id].append(
                            f"{_it(su)} dB più del solito, perché dal mixer batteria e amplificatori arrivano deboli e qui ci sono "
                            f"({_it(q['alti'])} dB di alti e {_it(q['bassi'])} dB di bassi in più, attacchi in comune {_it(q['colpi'] * 100, 0)}%)")
                p["gain_db"] = obiettivo - c.lufs
                rispetto = "del mix" if soli_mix else "della voce"
                self.perche_volume[c.id].insert(0, f"registrata a {_it(c.lufs)} LUFS, portata a {_it(obiettivo - _ATTESO_LUFS)} dB rispetto al livello {rispetto}"
                                                if c.ruolo != "mix_stereo" else f"registrato a {_it(c.lufs)} LUFS, portato al livello di lavoro"
                                                + (": è la base e la voce ci sta sopra" if base else ""))

    def _volumi_separate(self, gruppo: list[Canale]) -> None:
        """Le parti di uno stereo hanno già l'equilibrio che gli diede chi mixava: lo si corregge solo in parte."""
        forti = [c for c in gruppo if c.lufs > max(d.lufs for d in gruppo) - 25]
        insieme = 10 * math.log10(sum(10 ** (c.lufs / 10) for c in gruppo))
        comune = _ATTESO_LUFS + 2 - insieme
        voluto = {c.id: EQUILIBRIO[c.ruolo] + self.car["ruoli"].get(c.ruolo, 0.0) - (4 if c.ruolo == "altro" and any(d.ruolo == "chitarra" for d in forti) else 0)
                  for c in forti}
        centro = np.mean([c.lufs - voluto[c.id] for c in forti])
        limite = 1.5 + 2.5 * self.car["mano"]
        for c in gruppo:
            if c not in forti:
                self.t(c)["gain_db"] = comune
                self.perche_volume[c.id].append(f"parte quasi vuota ({_it(c.lufs)} LUFS): lo strumento qui non c'è, si lascia com'è uscita")
                continue
            scarto = voluto[c.id] - (c.lufs - centro)
            mossa = max(-limite, min(limite, 0.6 * self.car["mano"] * scarto))
            self.t(c)["gain_db"] = comune + mossa
            verso = "alzata" if mossa > 0.2 else "abbassata" if mossa < -0.2 else "lasciata"
            quanto = f" di {_it(abs(mossa))} dB" if verso != "lasciata" else " dov'era"
            self.perche_volume[c.id].append(f"parte separata, nell'originale stava {_it(abs(scarto))} dB {'sotto' if scarto > 0 else 'sopra'} l'equilibrio tipico: "
                                            f"{verso}{quanto}, di più si sentirebbero i residui delle altre parti")

    def filtri(self) -> None:
        for c in self.canali:
            p, (minimo, massimo) = self.t(c), TAGLIO[c.ruolo]
            energia = 10 ** (c.terzi / 10)
            quota = np.cumsum(energia) / energia.sum()
            # sale finché sotto resta meno dell'1% dell'energia
            freq = float(np.clip(CENTRI[int(np.searchsorted(quota, 0.01))] * 0.9, minimo, massimo))
            porta_bassi = c.ruolo == "ambiente" and self.ctx["manca"] and self.ctx["manca"]["bassi"] > 4
            if porta_bassi:
                freq = 45.0                         # cassa e basso stanno solo qui: tagliarli svuoterebbe il mix
            sotto = float(10 * np.log10(energia[CENTRI < freq].sum() / energia.sum() + 1e-12))
            p["hpf"] = {"attivo": True, "freq": round(freq), "pendenza": 24 if c.ruolo == "panoramici" or c.ruolo == "ambiente" and not porta_bassi or sotto > -12 else 12}
            if c.ruolo == "ambiente" and len(self.canali) > 1 and not porta_bassi:
                continue                            # si decide in `sala_in_fase`, quando le altre tracce hanno volume e filtri
            self.motivi(c.id, "Taglia bassi", f"tracce.{c.id}.hpf.freq", p["hpf"]["freq"], "Hz",
                        f"sotto i {freq:.0f} Hz c'è quasi solo rimbombo, che ruba spazio a cassa e basso.",
                        (f"energia sotto {freq:.0f} Hz", sotto, "dB"))

    def _in_catena(self, c: Canale) -> np.ndarray:
        """L'estratto come arriva al compressore: dopo taglia bassi ed eq, senza volume."""
        p = self.t(c)
        return effetti.eq(effetti.filtro(c.estratto, p["hpf"], "passa_alto"), p["eq"])

    def _a_due(self, c: Canale, x: np.ndarray) -> np.ndarray:
        """Su due canali col pan vero, come nel mixer (`effetti.pan` lavora su una copia)."""
        pan = self.t(c)["pan"]
        return x if x.shape[1] == 2 and pan == 0 else effetti.pan(x, pan)

    def _nella_somma(self, c: Canale) -> np.ndarray:
        x = self._a_due(c, self._in_catena(c))
        g = 10 ** (max(-59.0, min(24.0, self.t(c)["gain_db"])) / 20)
        return x * np.float32(-g if self.t(c)["inverti_fase"] else g)

    def sala_in_fase(self) -> None:
        """La sala è la stessa esecuzione, in pari col mixer: un taglio ripido le gira la fase e, invece di farsi da parte,
        cancella cassa e basso delle altre tracce. Si prende il taglio più deciso che, SOMMATO, non toglie niente."""
        porta = self.ctx["manca"] and self.ctx["manca"]["bassi"] > 4
        sale = [c for c in self.canali if c.ruolo == "ambiente" and c.estratto is not None]
        altri = [c for c in self.canali if c.ruolo != "ambiente" and c.estratto is not None]
        if porta or not sale or not (altri or len(sale) > 1):
            return
        base = [self._nella_somma(c) for c in altri]
        somma = np.sum(base, axis=0) if base else None
        for c in sale:
            p = self.t(c)
            if somma is None:
                somma = self._nella_somma(c)
                continue
            prima, eq = _bassi(somma), p["eq"]
            scaffale = lambda g: [*eq, {"attivo": True, "tipo": "scaffale_basso", "freq": 140.0, "gain_db": g, "q": 0.7}]     # noqa: E731
            prove = [("ripido", dict(p["hpf"]), eq)]
            if len(eq) < 8:
                prove += [("scaffale", {**p["hpf"], "attivo": False}, scaffale(g)) for g in (-9.0, -6.0, -3.0)]
            prove.append(("intero", {**p["hpf"], "attivo": False}, eq))
            esiti = []
            for nome, hpf, bande in prove:
                p["hpf"], p["eq"] = hpf, bande
                insieme = somma + self._nella_somma(c)
                esiti.append((float((_bassi(insieme) - prima).min()), nome, hpf, bande, insieme))
                if esiti[-1][0] >= -0.5:
                    break
            peggio, nome, p["hpf"], p["eq"], somma = esiti[-1] if esiti[-1][0] >= -0.5 else max(esiti, key=lambda e: e[0])
            misura = ("bassi delle altre tracce con la sala aggiunta, nel punto peggiore", peggio, "dB")
            if nome == "ripido":
                self.motivi(c.id, "Taglia bassi", f"tracce.{c.id}.hpf.freq", p["hpf"]["freq"], "Hz",
                            f"sotto i {p['hpf']['freq']:.0f} Hz la sala impasta tutto: i bassi puliti li porta l'altra registrazione.", misura)
            else:
                rovina = f"un taglia bassi ripido qui cancellava fino a {_it(-esiti[0][0])} dB di cassa e basso delle altre tracce, perché gira la fase"
                if nome == "scaffale":
                    self.motivi(c.id, "Meno bassi", f"tracce.{c.id}.eq[{len(p['eq']) - 1}].gain_db", p["eq"][-1]["gain_db"], "dB",
                                f"la sala impasta i bassi: si abbassano con una curva dolce. {rovina[0].upper() + rovina[1:]}.", misura)
                else:
                    self.motivi(c.id, "Nessun taglia bassi", f"tracce.{c.id}.hpf.attivo", False, "", f"{rovina[0].upper() + rovina[1:]}: si lascia com'è.", misura)

    def risonanze(self) -> None:
        for c in self.canali:
            leggera = c.separata or c.ruolo in ("mix_stereo", "ambiente")
            tetto = 2.0 if c.ruolo in ("mix_stereo", "ambiente") else 2.5 if c.separata else 5.0
            fatte = 0
            for r in sorted(c.risonanze, key=lambda r: -r["sporgenza_db"]):
                # sotto i 150 Hz una riga ferma è quasi sempre la tonica del basso
                if r["freq"] < (150 if c.ruolo != "basso" else 250) or c.ruolo == "cassa" and r["freq"] < 200 or fatte >= (2 if leggera else 3) or leggera and r["sporgenza_db"] < 7:
                    continue
                taglio = min(tetto, (0.3 + 0.2 * self.car["mano"]) * r["sporgenza_db"])
                if self.eq(f"tracce.{c.id}", c, "campana", r["freq"], -taglio, min(8.0, r["q"]), "Attenua una risonanza",
                           f"a {_hz(r['freq'])} c'è una punta che resta quasi sempre{' (può essere anche una nota del brano: per questo si taglia poco)' if leggera else ''}.",
                           ("sporgenza sui vicini", r["sporgenza_db"], "dB"), riserva=5):
                    fatte += 1

    def timbro(self) -> None:
        for c in self.canali:
            for nome, sotto, contro, normale, verso, tipo, freq, q, massimo in TIMBRO.get(c.ruolo, []):
                misurato = c.banda(*sotto) - c.banda(*contro)
                eccesso = (misurato - normale) if verso < 0 else (normale - misurato)
                if eccesso < 1:
                    continue
                if c.separata:
                    massimo = min(massimo, 2.5 if verso < 0 else 1.0)
                    if verso > 0 and freq > 5000:
                        continue                        # niente spinta sugli alti: lì stanno gli artefatti della separazione
                forza = min(massimo, 0.4 * eccesso * (0.6 + 0.4 * self.car["mano"]))
                if verso < 0:
                    self.eq(f"tracce.{c.id}", c, tipo, freq, -forza, q, f"Meno {nome}",
                            f"fra {_hz(sotto[0])} e {_hz(sotto[1])} c'è più energia di quanta ne serva {_al(c.ruolo)}.",
                            (f"{_hz(sotto[0])}-{_hz(sotto[1])} rispetto a {_hz(contro[0])}-{_hz(contro[1])}", misurato, "dB"))
                else:
                    self.eq(f"tracce.{c.id}", c, tipo, freq, forza, q, f"Più {nome}",
                            f"fra {_hz(sotto[0])} e {_hz(sotto[1])} manca energia: {_articolo(c.ruolo)} resterebbe indietro.",
                            (f"{_hz(sotto[0])}-{_hz(sotto[1])} rispetto a {_hz(contro[0])}-{_hz(contro[1])}", misurato, "dB"))

    def _nel_mix(self, c: Canale) -> np.ndarray:
        """Bande della traccia nel tempo, dopo volume, taglia bassi ed eq."""
        p = self.t(c)
        curva = np.array([risposta_eq_db(p["eq"], f) + (sum(risposta_db(b, f) for b in biquad_filtro("passa_alto", p["hpf"]["freq"], p["hpf"]["pendenza"]))
                                                        if p["hpf"]["attivo"] else 0) for f in CENTRI])
        return c.bande + p["gain_db"] + curva

    def spazio(self) -> None:
        for liberi, (da, a), davanti in SPAZIO:
            primi = [c for c in self.canali if c.ruolo in liberi]
            if not primi:
                continue
            dentro = np.flatnonzero((CENTRI >= da * 0.99) & (CENTRI <= a * 1.01))
            primo = max(primi, key=lambda c: c.lufs + self.t(c)["gain_db"])
            mio = self._nel_mix(primo)[:, dentro]
            for c in self.canali:
                if c.ruolo not in davanti or c is primo:
                    continue
                suo = self._nel_mix(c)[:, dentro]
                n = min(len(mio), len(suo))
                if n < 6:
                    continue
                m, s = mio[:n], suo[:n]
                suonano = m > np.percentile(m, 95, axis=0) - 18           # solo quando chi va liberato sta suonando
                coperti = np.array([np.mean(s[suonano[:, k], k] > m[suonano[:, k], k] - 3) if suonano[:, k].sum() > 5 else 0 for k in range(len(dentro))])
                k = int(np.argmax(coperti))
                if coperti[k] < 0.4:
                    continue
                supera = float(np.median((s - m)[suonano[:, k], k]))
                tetto = min(self.car["maschera_max"], 2.5 if c.separata else 9)
                taglio = min(tetto, max(0.5, 0.35 * (supera + 6)) * (0.5 + 0.5 * self.car["mano"]))
                f = float(CENTRI[dentro[k]])
                self.eq(f"tracce.{c.id}", c, "campana", f, -taglio, 1.2, f"Lascia spazio {_al(primo.ruolo)}",
                        f"intorno a {_hz(f)} copre «{primo.nome}» quando suonano insieme.",
                        ("tempo in cui la copre", 100 * coperti[k], "%"))

    def dinamica(self) -> None:
        for c in self.canali:
            if c.ruolo in ("mix_stereo", "ambiente"):
                continue                                    # la dinamica dello stereo si tocca una volta sola, nel master
            p = self.t(c)
            forte, medio = c.p(95), c.p(50)
            escursione = forte - medio
            minimo = CORTO[c.ruolo]
            if escursione <= minimo:
                self.motivi(c.id, "Nessuna compressione", f"tracce.{c.id}.compressore.attivo", False, "",
                            "i colpi forti stanno già vicini a quelli medi: comprimere toglierebbe solo vita.", ("scarto fra colpi forti e medi", escursione, "dB"))
            else:
                rapporto = 1 + (RAPPORTI[c.ruolo] - 1) * (0.7 + 0.3 * self.car["schiaccia"])
                riduzione = min(7.0, 0.45 * (escursione - minimo + 2)) * self.car["schiaccia"]
                if c.separata:
                    rapporto, riduzione = min(rapporto, 2.0), min(riduzione, 3.0)
                if riduzione >= 0.7:
                    s = 1 - 1 / rapporto
                    k = p["compressore"]
                    k.update(attivo=True, rapporto=round(rapporto, 1), soglia_db=round(max(-60, min(0, forte - riduzione / s)), 1))
                    if self.stile == "moderna" and c.ruolo in ("cassa", "rullante", "batteria"):
                        k["attacco_ms"] = round(k["attacco_ms"] * 1.3, 1)
                    x = None if c.estratto is None else self._in_catena(c)
                    if x is not None and _livello_colpi(x) > forte - 8:
                        # si prova il compressore vero: con l'attacco che ha, i colpi corti gli scappano e la formula mente
                        k["soglia_db"], tolti, perso = _cerca_soglia(x, k, riduzione, 8 + 4 * self.car["schiaccia"])
                        k["trucco_db"] = round(max(0.0, min(perso, tolti)), 1)      # mai più di quanto toglie
                        quanto = f"{_it(tolti)} dB in meno sui più forti, misurati"
                    else:
                        tolti, k["trucco_db"] = riduzione, 0.0
                        quanto = f"al massimo {_it(riduzione)} dB in meno sui più forti (nel tratto di prova questa traccia quasi non suona: non misurato)"
                    if tolti < 0.3:
                        k.update(attivo=False, trucco_db=0.0)
                        self.motivi(c.id, "Nessuna compressione", f"tracce.{c.id}.compressore.attivo", False, "",
                                    "i colpi sono così corti che il compressore non fa in tempo a prenderli: acceso non cambierebbe niente.", ("quanto toglierebbe", tolti, "dB"))
                    else:
                        self.tolti[c.id] = tolti
                        self.motivi(c.id, "Compressore", f"tracce.{c.id}.compressore.soglia_db", k["soglia_db"], "dB",
                                    f"i colpi forti escono di {_it(escursione)} dB su quelli medi: rapporto {_it(k['rapporto'])}:1, {quanto}"
                                    + (", poco perché è una parte separata." if c.separata else "."), ("scarto fra colpi forti e medi", escursione, "dB"))
            self._gate(c)
            self._saturazione(c)

    def _gate(self, c: Canale) -> None:
        if c.ruolo not in ("cassa", "rullante") or c.separata or not self.car["gate_db"]:
            return
        p, basso, alto = self.t(c), c.p(30), c.p(95)
        if alto - basso < 18:
            return
        soglia = round(max(-90, min(0, basso + 0.6 * (alto - basso))), 1)
        p["gate"].update(attivo=True, soglia_db=soglia, riduzione_db=self.car["gate_db"])
        self.motivi(c.id, "Gate", f"tracce.{c.id}.gate.soglia_db", soglia, "dB",
                    f"fra un colpo e l'altro entra il resto della batteria: si abbassa di {_it(self.car['gate_db'], 0)} dB, senza chiudere del tutto.",
                    ("scarto fra colpi e rientri", alto - basso, "dB"))

    def _sibilo_in_catena(self, c: Canale, freq: float, alto: float) -> float:
        """Di quanti dB eq e compressore spostano le esse prima che arrivino al de-esser. Dal tratto di prova si impara
        quanto si sposta ogni livello, e lo si applica a tutto il brano: le esse di un ritornello forte sono anche più compresse."""
        if c.estratto is not None:
            prima, dopo = (_picchi(sosfilt(_SIBILO, x, axis=0)) for x in
                           (c.estratto, effetti.compressore(self._in_catena(c), self.t(c)["compressore"])[0]))
            ordine = np.argsort(prima)
            sposta = np.convolve(np.pad((dopo - prima)[ordine], 5, mode="edge"), np.ones(11) / 11, "valid")
            posto = np.clip(np.searchsorted(prima[ordine], c.sibilo), 0, len(ordine) - 1)
            return float(np.percentile(c.sibilo + sposta[posto], 97)) - alto
        return risposta_eq_db(self.t(c)["eq"], freq)

    def _sibilanti(self, c: Canale) -> None:
        if c.ruolo not in ("voce", "cori") or not len(c.sibilo):
            return
        alto = float(np.percentile(c.sibilo, 97))
        rapporto = alto - c.p(97)
        if rapporto < -13:
            return
        dentro = (CENTRI >= 5000) & (CENTRI <= 9000)
        freq = float(CENTRI[dentro][int(np.argmax(c.terzi[dentro]))])
        d = self.t(c)["deesser"]
        alto += self._sibilo_in_catena(c, freq, alto)
        d.update(attivo=True, freq=max(4500.0, round(freq * 0.85)), soglia_db=round(max(-60, min(0, alto - 6)), 1), max_db=3.0 if c.separata else round(3 + 3 * self.car["mano"], 1))
        self.motivi(c.id, "De-esser", f"tracce.{c.id}.deesser.soglia_db", d["soglia_db"], "dB",
                    f"le esse saltano fuori intorno a {_hz(freq)}: si abbassano solo quando arrivano.", ("esse rispetto alla voce", rapporto, "dB"))

    def sibilanti(self) -> None:
        for c in self.canali:
            self._sibilanti(c)

    def _saturazione(self, c: Canale) -> None:
        if c.ruolo not in self.car["saturazione"]:
            return
        tipo, punto, mix = self.car["saturazione"][c.ruolo]
        k = self.t(c)["compressore"]
        uscita = c.p(95) + (k["trucco_db"] - self.tolti.get(c.id, 0.0) if k["attivo"] else 0)
        if c.separata:
            punto, mix = punto - 3, mix * 0.7
        # la spinta si sceglie perché i picchi arrivino alla parte curva, qualunque sia il livello di registrazione
        spinta = round(max(0.0, min(24.0, punto - uscita + 3)), 1)
        self.t(c)["saturazione"] = {"attivo": True, "tipo": tipo, "drive_db": spinta, "mix": round(mix, 2)}
        self.motivi(c.id, "Saturazione", f"tracce.{c.id}.saturazione.drive_db", spinta, "dB",
                    f"{ {'nastro': 'effetto nastro', 'valvola': 'effetto valvola', 'morbida': 'saturazione morbida'}[tipo]} al {_it(mix * 100, 0)}%: "
                    "arrotonda i picchi e aggiunge armoniche, per il carattere di questa versione.", ("livello dei picchi in ingresso", uscita, "dB"))

    def posizioni(self) -> None:
        def metti(c: Canale, v: float, perche: str) -> None:
            v = round(v * self.car["pan"], 2)
            self.t(c)["pan"] = v
            self.motivi(c.id, "Posizione", f"tracce.{c.id}.pan", v, "", perche,
                        None if c.correlazione is None else ("correlazione fra i canali", c.correlazione, ""))

        def mobili(ruolo: str) -> list[Canale]:
            # uno stereo vero ha già le sue posizioni dentro
            return [c for c in self.canali if c.ruolo == ruolo and not c.separata and not c.largo]
        for ruolo, uno, larghi in (("chitarra", 0.3, 0.75), ("tastiera", -0.35, 0.5), ("cori", 0.25, 0.55), ("panoramici", 0.0, 0.85)):
            gruppo = mobili(ruolo)
            if len(gruppo) == 1:
                altri = [c for c in self.canali if c is not gruppo[0] and c.ruolo in ("chitarra", "tastiera", "altro")]
                if uno and (altri or ruolo == "cori"):
                    metti(gruppo[0], uno, "da sola e in mono: un po' di lato, così il centro resta a voce, cassa e basso.")
            else:
                for i, c in enumerate(gruppo):
                    metti(c, larghi * (2 * i / (len(gruppo) - 1) - 1), f"{len(gruppo)} tracce dello stesso tipo: aperte a destra e a sinistra, si distinguono e il centro resta libero.")

    def ambiente(self) -> None:
        r = self.p["riverbero"]
        r.update(self.car["riverbero"])
        live = self.ctx["dal_vivo"]
        mandano = []
        for c in self.canali:
            if c.ruolo not in MANDATE or c.lufs < -60:
                continue
            v = MANDATE[c.ruolo] + self.car["mandate"] - (6 if c.separata or live else 0)
            self.t(c)["mandate"]["riverbero_db"] = round(v, 1)
            self.motivi(c.id, "Mandata al riverbero", f"tracce.{c.id}.mandate.riverbero_db", round(v, 1), "dB",
                        "poco: la registrazione ha già dentro l'aria della sala." if c.separata or live else "ripresa asciutta: serve uno spazio comune agli altri strumenti.")
            mandano.append(c)
        if mandano:
            self.motivi("riverbero", "Riverbero", "riverbero.decadimento_s", r["decadimento_s"], "s",
                        {"stanza": "una stanza piccola: tiene insieme gli strumenti senza farsi notare.",
                         "piastra": "una piastra: " + ("coda lunga e scura, avvolgente." if self.stile == "calda" else "corta, brillante e staccata dalla voce, che resta davanti.")}[r["tipo"]])
        voci = [c for c in self.canali if c.ruolo == "voce"]
        if self.car["eco"] and voci:
            tempo = self.ctx["tempo"]
            if tempo and tempo[1] >= 0.35:
                ms = 30000 / tempo[0]
                perche, misura = f"un'eco a tempo (un ottavo a {_it(tempo[0], 0)} battiti al minuto) dà profondità senza riempire.", ("tempo del brano", tempo[0], "BPM")
            else:
                ms, perche, misura = 110.0, "un'eco corta, che ingrossa la voce: il tempo del brano non si legge con sicurezza, quindi non è a ritmo.", None
            self.p["eco"].update(tempo_ms=round(ms, 1), ripetizioni=0.25, lpf_hz=4000.0, pingpong=True)
            self.motivi("eco", "Eco", "eco.tempo_ms", round(ms, 1), "ms", perche, misura)
            for c in voci:
                v = round(-22.0 - (5 if c.separata or live else 0), 1)
                self.t(c)["mandate"]["eco_db"] = v
                self.motivi(c.id, "Mandata all'eco", f"tracce.{c.id}.mandate.eco_db", v, "dB", "appena percettibile: si nota se la togli.")

    def bus(self) -> None:
        if self.stile == "naturale":
            return
        batteria = [c for c in self.canali if c.ruolo in ("cassa", "rullante", "panoramici", "batteria")]
        if not batteria:
            return
        k = self.p["bus"]["batteria"]["compressore"]
        livelli = [c.p(95) + self.t(c)["gain_db"] + (_MONO_DB if c.mono else 0) for c in batteria]
        picco = 10 * math.log10(sum(10 ** (v / 10) for v in livelli))
        vera = len(batteria) > 1
        if self.stile == "moderna":
            k.update(attivo=True, rapporto=4.0, soglia_db=round(max(-60, picco - 10), 1), attacco_ms=8.0, rilascio_ms=90.0, trucco_db=5.0, mix=0.35 if vera else 0.2)
            perche = f"compressione parallela al {_it(k['mix'] * 100, 0)}%: il colpo resta, la coda della batteria viene su."
        elif vera:
            k.update(attivo=True, rapporto=2.0, soglia_db=round(max(-60, picco - 4), 1), attacco_ms=30.0, rilascio_ms=200.0, trucco_db=0.0, mix=1.0)
            pezzi = [self._nella_somma(c) for c in batteria if c.estratto is not None]
            tolti = 0.0
            if pezzi:
                k["soglia_db"], tolti, perso = _cerca_soglia(np.sum(pezzi, axis=0), k, 2.0)
                k["trucco_db"] = round(max(0.0, min(perso, tolti)), 1)      # mai più di quanto toglie
            perche = f"{_it(tolti)} dB in meno sui colpi forti di tutta la batteria: i pezzi suonano come uno strumento solo."
        else:
            return
        self.motivi("batteria", "Compressore del gruppo", "bus.batteria.compressore.soglia_db", k["soglia_db"], "dB", perche, ("picchi della batteria nel mix", picco, "dB"))

    def cavalca(self) -> None:
        """Il fonico che muove il fader della voce: automazione lenta verso il livello medio."""
        forza = self.car["automazione"]
        for c in self.canali:
            if c.ruolo != "voce" or not forza or len(c.energia) < 200:
                continue
            forza_c, tetto = (forza * 0.6, 2.0) if c.separata else (forza, 4.0)
            n = 30                                                      # 3 secondi
            e = c.energia[:len(c.energia) // n * n].reshape(-1, n).mean(axis=1)
            v = -0.691 + 10 * np.log10(e + 1e-12)
            canta = v > c.lufs - 12
            if canta.sum() < 8:
                continue
            scarti = v[canta] - np.median(v[canta])
            escursione = float(np.percentile(scarti, 90) - np.percentile(scarti, 10))
            if escursione < 3:
                continue
            t = (np.flatnonzero(canta) + 0.5) * n / 10
            db = np.clip(-forza_c * scarti, -tetto, tetto)
            db = np.convolve(np.pad(db, 1, mode="edge"), [0.25, 0.5, 0.25], "valid")
            tutti, errore = [(float(a), float(b)) for a, b in zip(t, db)], 0.4
            while len(punti := _semplifica(tutti, errore)) > schema.AUTOMAZIONE_MAX_PUNTI:      # brano di ore: meno fine, mai troncata
                errore *= 1.5
            self.t(c)["automazione"] = [{"t": round(a, 2), "db": round(b, 1)} for a, b in punti]
            self.motivi(c.id, "Fader che segue la voce", f"tracce.{c.id}.automazione", len(punti), "punti",
                        f"alza le frasi piane e trattiene quelle forti, al massimo di {_it(float(np.abs(db).max()))} dB: meno lavoro per il compressore.",
                        ("escursione fra le frasi", escursione, "dB"))

    def fasi(self) -> None:
        for i, (ms, base) in self.ctx["tempi"].items():
            c = next(c for c in self.canali if c.id == i)
            self.t(c)["ritardo_ms"] = ms
            self.motivi(i, "Ritardo", f"tracce.{i}.ritardo_ms", ms, "ms", f"{'aspetta' if ms > 0 else 'anticipa per raggiungere'} «{base}», "
                        "che sente gli stessi colpi da un'altra distanza: in pari l'attacco è uno solo e i bassi si sommano.",
                        ("distanza nell'aria", abs(ms) * 0.343, "m") if c.ruolo != "basso" else None)
        for i, corr in self.ctx["controfase"].items():
            c = next(c for c in self.canali if c.id == i)
            self.t(c)["inverti_fase"] = True
            self.motivi(i, "Inverti fase", f"tracce.{i}.inverti_fase", True, "", f"sui bassi va al contrario rispetto a «{corr[1]}»: insieme si svuotavano.",
                        ("correlazione sui bassi", corr[0], ""))

    def applica_gusto(self) -> None:
        nomi = {"bassi_db": ("scaffale_basso", 200.0, 1.0), "medi_db": ("campana", 1000.0, 0.7), "alti_db": ("scaffale_alto", 4000.0, 1.0)}
        for c in [*self.canali, None]:
            g = self.gusto.get(c.ruolo if c else "master") or {}
            p = self.t(c) if c else self.p["master"]
            dove, chi = (f"tracce.{c.id}", c.id) if c else ("master", "master")
            frase = lambda k: f"di solito qui cambi così: l'ho imparato da {_volte(g[k]['osservazioni'])}."       # noqa: E731
            for k, (tipo, freq, q) in nomi.items():
                if k in g:
                    self.eq(dove, c, tipo, freq, g[k]["valore"], q, "Il tuo gusto", frase(k), ("tuo ritocco tipico", g[k]["mediana"], "dB"), riserva=0)
            if "larghezza" in g and c and c.correlazione is not None:
                p["larghezza"] = round(max(0.0, min(2.0, p["larghezza"] + g["larghezza"]["valore"])), 2)
                self.motivi(chi, "Il tuo gusto", f"{dove}.larghezza", p["larghezza"], "", frase("larghezza"), ("tuo ritocco tipico", g["larghezza"]["mediana"], ""))
            if c is None:
                continue
            if "volume_db" in g:
                p["gain_db"] += g["volume_db"]["valore"]
                self.perche_volume[c.id].append(f"{'più' if g['volume_db']['valore'] > 0 else 'meno'} {_it(abs(g['volume_db']['valore']))} dB per il tuo gusto, imparato da {_volte(g['volume_db']['osservazioni'])}")
            for k in ("riverbero_db", "eco_db"):
                if k in g and p["mandate"][k] > schema.SPENTO_DB:
                    p["mandate"][k] = round(max(-59.0, min(6.0, p["mandate"][k] + g[k]["valore"])), 1)
                    self.motivi(chi, "Il tuo gusto", f"{dove}.mandate.{k}", p["mandate"][k], "dB", frase(k), ("tuo ritocco tipico", g[k]["mediana"], "dB"))

    def chiudi_volumi(self) -> None:
        for c in self.canali:
            p = self.t(c)
            v = round(max(-59.0, min(24.0, p["gain_db"])), 1)
            if p["gain_db"] > 24:
                self.perche_volume[c.id].append("è registrata così bassa che il fader è al massimo")
            p["gain_db"] = v
            testo = "; ".join(self.perche_volume[c.id]) or "lasciata al suo livello"
            self.motivi(c.id, "Volume", f"tracce.{c.id}.gain_db", v, "dB", testo[0].upper() + testo[1:] + ".", ("volume percepito della registrazione", c.lufs, "LUFS"))

    # ---- master
    def master(self) -> None:
        m, car, ctx = self.p["master"], self.car, self.ctx
        provino = self._provino()
        spettro = 10 * np.log10(sum(10 ** ((self._curva_media(c)) / 10) for c in self.canali) + 1e-13)
        for tipo, freq, g, perche in car["master_eq"]:
            if g > 0 and freq >= 8000 and ctx["separate"]:
                g = 0.6 * g
            self.eq("master", None, tipo, freq, g, 0.9, "Carattere", f"{perche}: è il segno di questa versione.")
        if ctx["riferimento_id"] is not None and ctx["riferimento"] is not None:
            m["abbina"] = {"attivo": True, "riferimento_id": ctx["riferimento_id"], "intensita": car["abbina"]}
            distanza = float(np.sqrt(np.mean((_a_zero(spettro) - _a_zero(ctx["riferimento"]))[5:28] ** 2)))
            self.motivi("master", "Abbina al riferimento", "master.abbina.intensita", car["abbina"], "",
                        "avvicina il timbro al brano che hai scelto, solo in parte: copiarlo del tutto snaturerebbe la registrazione. Il volume lo decide «Volume finale».",
                        ("distanza media di timbro", distanza, "dB"))
        else:
            meta = ctx["riferimento"] if ctx["riferimento"] is not None else CURVA_DISCO
            chi = "nel riferimento" if ctx["riferimento"] is not None else "in un disco rock finito"
            scarto = _a_zero(spettro) - _a_zero(meta)
            for nome, da, a, tipo, freq, q in (("bassi", 50, 125, "scaffale_basso", 120.0, 1.0), ("medio-bassi", 200, 400, "campana", 290.0, 0.8),
                                               ("presenza", 2500, 5000, "campana", 3500.0, 0.8), ("alti", 8000, 14000, "scaffale_alto", 8000.0, 1.0)):
                d = float(scarto[(CENTRI >= da) & (CENTRI <= a)].mean())
                if abs(d) < 1.5:
                    continue
                g = max(-car["tono_max"], min(car["tono_max"], -0.5 * (d - math.copysign(1.0, d))))
                if ctx["separate"] and freq >= 8000:
                    g = min(g, 1.0)
                self.eq("master", None, tipo, freq, g, q, f"{'Più' if g > 0 else 'Meno'} {nome}",
                        f"in questa zona il mix ha {_it(abs(d))} dB {'in più' if d > 0 else 'in meno'} che {chi}: si corregge solo in parte.", (f"scarto fra {_hz(da)} e {_hz(a)}", d, "dB"))
        if provino is None:
            return
        self._colla(provino)
        if car["master_sat"] and provino["cresta"] > 9:
            m["saturazione"] = {"attivo": True, "tipo": "nastro" if self.stile == "calda" else "morbida",
                                "drive_db": round(max(0.0, min(24.0, -3 - provino["p95"])), 1), "mix": car["master_sat"]}
            self.motivi("master", "Saturazione", "master.saturazione.drive_db", m["saturazione"]["drive_db"], "dB", "un velo di nastro su tutto: picchi più tondi e medi più pieni." if self.stile == "calda" else "arrotonda i picchi più alti prima del limiter: così il volume sale senza pompare.",
                        ("picchi del mix", provino["p95"], "dB"))
        self._larghezza(provino)
        self._volume_finale(provino)

    def _curva_media(self, c: Canale) -> np.ndarray:
        p = self.t(c)
        curva = np.array([risposta_eq_db(p["eq"], f) + (sum(risposta_db(b, f) for b in biquad_filtro("passa_alto", p["hpf"]["freq"], p["hpf"]["pendenza"]))
                                                        if p["hpf"]["attivo"] else 0) for f in CENTRI])
        return c.terzi + p["gain_db"] + curva

    def _provino(self) -> dict | None:
        """Mezzo minuto, il più forte, sommato coi soli volumi: basta per sapere picchi, larghezza e quanto spingere."""
        somma = None
        for c in self.canali:
            if c.estratto is None:
                continue
            x = self._a_due(c, c.estratto) * ((-1 if self.t(c)["inverti_fase"] else 1) * 10 ** (self.t(c)["gain_db"] / 20))
            somma = x if somma is None else somma + x
        if somma is None:
            return None
        b = analisi.misura_traccia(somma.astype(np.float32))
        if b["lufs"] is None:
            return None
        v = 20 * np.log10(np.maximum.reduceat(np.abs(somma).max(axis=1), np.arange(0, len(somma), 2400)) + 1e-8)
        f = sosfiltfilt(butter(2, 120, fs=FS, output="sos"), somma, axis=0)
        lato, centro = float(((f[:, 0] - f[:, 1]) ** 2).mean()), float(((f[:, 0] + f[:, 1]) ** 2).mean())
        # il volume di tutto il brano, non del solo mezzo minuto forte: in un pezzo che cresce cambia molto
        intera = np.zeros(max(len(c.energia) for c in self.canali))
        for c in self.canali:
            intera[:len(c.energia)] += c.energia * 10 ** (self.t(c)["gain_db"] / 10)
        tutto = analisi.lufs_da_quarti(intera)
        picchi = [c.picco_db + self.t(c)["gain_db"] + (20 * math.log10(math.cos((1 - abs(self.t(c)["pan"])) * math.pi / 4)) if c.mono else 0) for c in self.canali]
        return {"lufs": b["lufs"] if tutto is None else min(tutto, b["lufs"]),
                "picco_qui": b["picco_db"], "lufs_qui": b["lufs"], "somma": somma.astype(np.float32),
                "picco": max(b["picco_db"], *picchi), "cresta": b["cresta_db"], "corr": b["correlazione"], "p95": float(np.percentile(v, 95)),
                "p50": float(np.percentile(v, 50)), "lato_bassi": 10 * math.log10((lato + 1e-12) / (centro + 1e-12))}

    def _colla(self, provino: dict) -> None:
        rapporto, riduzione, attacco, rilascio = self.car["colla"]
        escursione = provino["p95"] - provino["p50"]
        if provino["cresta"] < 10.5 or escursione < 2:
            self.motivi("master", "Nessuna compressione", "master.compressore.attivo", False, "", "è già schiacciato: comprimere ancora gli toglierebbe il fiato.",
                        ("distanza fra picchi e media", provino["cresta"], "dB"))
            return
        k = self.p["master"]["compressore"]
        k.update(attivo=True, rapporto=rapporto, soglia_db=0.0, attacco_ms=attacco, rilascio_ms=rilascio, ginocchio_db=9.0, trucco_db=0.0, mix=1.0, ascolta_da_hz=100.0)
        k["soglia_db"], tolti, _ = _cerca_soglia(effetti.eq(provino["somma"], self.p["master"]["eq"]), k, riduzione)
        self.motivi("master", "Compressore", "master.compressore.soglia_db", k["soglia_db"], "dB",
                    f"{_it(tolti)} dB in meno nei momenti forti, misurati sul mezzo minuto più forte, con attacco lento: tiene insieme il gruppo e lascia passare i colpi. Ascolta solo sopra i 100 Hz: la cassa non fa abbassare tutto il resto.", ("distanza fra picchi e media", provino["cresta"], "dB"))

    def _larghezza(self, provino: dict) -> None:
        m, corr = self.p["master"], provino["corr"]
        if corr is None or corr > 0.985:
            return
        w, tuo = self.car["larghezza"], (self.gusto.get("master") or {}).get("larghezza")
        if corr < 0.1:
            w = 0.85
            perche = "i due canali si somigliano poco: si stringe un po', così in mono (telefono, cassa Bluetooth) non sparisce niente."
        elif corr < 0.35:
            w, perche = min(w, 1.0), ""
        else:
            perche = "c'è spazio per aprire i lati senza perdere niente in mono."
        if tuo:
            w = round(max(0.0, min(2.0, w + tuo["valore"])), 2)
            perche = f"{perche} Più il tuo ritocco abituale, imparato da {_volte(tuo['osservazioni'])}.".strip()
        if w != 1.0:
            m["larghezza"] = w
            self.motivi("master", "Larghezza", "master.larghezza", w, "", perche, ("correlazione fra i canali", corr, ""))
        if self.car["mono_sotto"] and provino["lato_bassi"] > -25:
            m["mono_sotto_hz"] = self.car["mono_sotto"]
            self.motivi("master", "Bassi al centro", "master.mono_sotto_hz", m["mono_sotto_hz"], "Hz", "sotto questa frequenza i lati si tolgono: cassa e basso più solidi.",
                        ("lati rispetto al centro sotto 120 Hz", provino["lato_bassi"], "dB"))

    def _picchi_dopo(self, provino: dict) -> float:
        """Distanza fra picchi e volume dopo eq, compressore, saturazione e larghezza del master, provati sul mezzo minuto."""
        m = self.p["master"]
        y, _ = effetti.compressore(effetti.eq(provino["somma"], m["eq"]), m["compressore"])
        y = effetti.larghezza(effetti.saturazione(y, m["saturazione"]), m["larghezza"])
        b = analisi.misura_traccia(np.asarray(y, np.float32))
        return b["picco_db"] - b["lufs"] + (provino["picco"] - provino["picco_qui"]) + (provino["lufs_qui"] - provino["lufs"])

    def _volume_finale(self, provino: dict) -> None:
        m, voluto = self.p["master"], self.car["lufs"]
        tetto = m["limiter"]["tetto_db"]
        distanza = self._picchi_dopo(provino)           # tolto il volume finale, il resto lo schiaccia il limiter
        riduzione = voluto + distanza - tetto
        finale = voluto
        if riduzione > self.car["schiaccio_max"]:
            finale = max(-20.0, voluto - (riduzione - self.car["schiaccio_max"]))
        m["lufs"] = round(finale * 2) / 2
        perche = {"naturale": "volume tranquillo, i colpi restano liberi", "calda": "il volume a cui i servizi di ascolto riportano tutto", "moderna": "volume da disco rock di oggi"}[self.stile]
        if finale < voluto - 0.25:
            perche = f"si voleva {_it(voluto)} LUFS, ma i picchi sono troppo alti: oltre questo punto il limiter si sentirebbe"
        self.motivi("master", "Volume finale", "master.lufs", m["lufs"], "LUFS", perche[0].upper() + perche[1:] + ".", ("picchi sopra il volume medio", distanza, "dB"))
        m["limiter"]["rilascio_ms"] = {"naturale": 200.0, "calda": 150.0, "moderna": 80.0}[self.stile]
        m["limiter"]["bande"] = 3           # la cassa che arriva al tetto non tira giù voce e piatti
        self.motivi("master", "Limiter", "master.limiter.tetto_db", tetto, "dBTP", "un decibel di margine: gli MP3 e i servizi di ascolto non distorcono.")


def _picchi(x: np.ndarray) -> np.ndarray:
    """Picco in dB di ogni 50 ms."""
    return 20 * np.log10(np.maximum.reduceat(np.abs(x).max(axis=1), np.arange(0, len(x), 2400)) + 1e-8)


def _blocchi_forti(x: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """(picco in dB di ogni 50 ms, quali sono il 5% più forte). I silenzi fra un colpo e l'altro non contano."""
    v = _picchi(x)
    return v, v >= np.percentile(v[v > v.max() - 40], 95)


def _livello_colpi(x: np.ndarray) -> float:
    v, forti = _blocchi_forti(x)
    return float(v[forti].min())


def _cerca_soglia(x: np.ndarray, k: dict, voluta: float, fondo: float = 10.0) -> tuple[float, float, float]:
    """(soglia, dB tolti in media al 5% dei colpi più forti, dB di volume persi in tutto), provando il compressore vero.
    La soglia non scende sotto il livello tipico, né oltre `fondo` dB sotto i colpi forti: più giù schiaccerebbe tutto."""
    # i colpi forti si scelgono su quello che il rivelatore sente: una cassa che non lo fa scattare non conta
    hz = k.get("ascolta_da_hz", 0)
    v, forti = _blocchi_forti(effetti.filtro(x, {"attivo": hz > 0, "freq": hz, "pendenza": 12}, "passa_alto"))
    passi = np.arange(0, len(x), 2400)
    entra = np.add.reduceat((x.astype(np.float64) ** 2).sum(axis=1), passi) + 1e-12

    def prova(soglia: float) -> tuple[float, float]:
        y, _ = effetti.compressore(x, {**k, "attivo": True, "soglia_db": soglia, "trucco_db": 0.0})
        esce = np.add.reduceat((y.astype(np.float64) ** 2).sum(axis=1), passi) + 1e-12
        return float((10 * np.log10(entra / esce))[forti].mean()), float(10 * np.log10(entra.sum() / esce.sum()))

    vivi = v[v > v.max() - 40]
    basso, alto = float(np.clip(max(np.percentile(vivi, 50), v[forti].min() - fondo), -60, 0)), float(np.clip(v.max(), -60, 0))
    if prova(basso)[0] > voluta:
        for _ in range(7):
            mezzo = (basso + alto) / 2
            if prova(mezzo)[0] > voluta:
                basso = mezzo
            else:
                alto = mezzo
    soglia = round(basso, 1)
    return soglia, *prova(soglia)


def _bassi(x: np.ndarray) -> np.ndarray:
    """Livello in dB dei terzi d'ottava fra 63 e 200 Hz, in ogni terzo dell'estratto."""
    freq = np.arange(_N // 2 + 1) * FS / _N
    quali = np.flatnonzero((CENTRI >= 62) & (CENTRI <= 201))
    m = analisi.matrice_terzi(freq)[:, quali]
    n = len(x) // _N
    s = sfft.rfft(x[:n * _N].reshape(n, _N, -1) * np.hanning(_N).astype(np.float32)[None, :, None], axis=1, workers=4)
    e = (s.real ** 2 + s.imag ** 2).mean(axis=2) @ m
    return 10 * np.log10(np.array([z.mean(axis=0) for z in np.array_split(e, min(3, n))]) + 1e-13)


def _volte(n: int) -> str:
    return "una tua scelta" if n == 1 else f"{n} tue scelte"


def _articolo(ruolo: str) -> str:
    return {"voce": "la voce", "cori": "i cori", "cassa": "la cassa", "rullante": "il rullante", "panoramici": "i panoramici", "batteria": "la batteria",
            "basso": "il basso", "chitarra": "la chitarra", "tastiera": "la tastiera"}.get(ruolo, "questa parte")


def _al(ruolo: str) -> str:
    n = _articolo(ruolo)
    return {"la ": "alla ", "il ": "al ", "i ": "ai "}.get(n[:n.find(" ") + 1], "a ") + (n.split(" ", 1)[1] if not n.startswith("questa") else n)


def _a_zero(terzi: np.ndarray) -> np.ndarray:
    return terzi - terzi[(CENTRI >= 500) & (CENTRI <= 2000)].mean()


def _semplifica(punti: list[tuple[float, float]], errore: float) -> list[tuple[float, float]]:
    """Toglie i punti che stanno già sulla retta fra i vicini (Douglas-Peucker sui dB)."""
    if len(punti) < 3:
        return punti
    (t0, d0), (t1, d1) = punti[0], punti[-1]
    scarti = [abs(d - (d0 + (d1 - d0) * (t - t0) / (t1 - t0))) for t, d in punti[1:-1]]
    k = int(np.argmax(scarti)) + 1
    if scarti[k - 1] <= errore:
        return [punti[0], punti[-1]]
    return _semplifica(punti[:k + 1], errore)[:-1] + _semplifica(punti[k:], errore)


# ------------------------------------------------------------------------------ da fuori
def _estratti(canali: list[Canale]) -> None:
    """Gli stessi 30 secondi per tutti, dove il brano è più forte."""
    n = max((len(c.energia) for c in canali), default=0)
    somma = np.zeros(n)
    for c in canali:
        somma[:len(c.energia)] += c.energia * 10 ** ((_ATTESO_LUFS + EQUILIBRIO[c.ruolo] - c.lufs) / 10)
    largo = min(n, 300 if len(canali) <= 24 else 150)
    if not largo:
        return
    s = np.concatenate([[0.0], np.cumsum(somma)])
    inizio = int(np.argmax(s[largo:] - s[:-largo])) / 10
    for c in canali:
        c.estratto = io_audio.leggi(c.percorso, inizio, inizio + largo / 10)
        manca = round(largo / 10 * FS) - len(c.estratto)
        if manca > 0:
            c.estratto = np.pad(c.estratto, ((0, manca), (0, 0)))


_TEMPO_MAX_MS = 15.0         # cinque metri d'aria: oltre non è più un microfono della stessa batteria


def _gruppi_vicini(canali: list[Canale]) -> list[tuple[Canale, list[Canale]]]:
    """(chi fa da riferimento, chi riprende lo stesso suono da vicino): panoramici con cassa e rullante, basso in linea con l'amplificatore."""
    vere = [c for c in canali if not c.separata and c.estratto is not None]
    bassi = [c for c in vere if c.ruolo == "basso"]
    alti = [c for c in vere if c.ruolo == "panoramici"][:1]
    return ([(a, d) for a in alti if (d := [c for c in vere if c.ruolo in ("cassa", "rullante")])]
            + ([(bassi[0], bassi[1:])] if len(bassi) > 1 else []))


def _distanza(vicino: np.ndarray, lontano: np.ndarray) -> float | None:
    """Di quanti millisecondi `lontano` sente dopo lo stesso colpo; None se non è sicuro.

    Correlazione sbiancata sulla somma di tanti colpi: il picco stretto viene dall'attacco, non dalla coda che ondeggia.
    Vale solo se metà dei colpi e l'altra metà danno la stessa risposta."""
    a, b = vicino.mean(axis=1).astype(np.float64), lontano.mean(axis=1).astype(np.float64)
    passo = FS // 200
    forza = np.sqrt(np.add.reduceat(a * a, np.arange(0, len(a), passo)) / passo)
    salto = np.diff(forza, prepend=0.0)
    colpi: list[int] = []
    for k in np.argsort(-salto):
        if salto[k] < max(1e-5, 0.15 * salto.max()) or len(colpi) >= 60:
            break
        if all(abs(k - j) > 24 for j in colpi):                         # 120 ms fra un colpo e l'altro
            colpi.append(int(k))
    if len(colpi) < 8:
        return None
    lungo, nfft, prima = int(0.045 * FS), 8192, int(0.02 * FS)
    fin = np.ones(lungo)
    fin[:96], fin[-480:] = np.linspace(0, 1, 96), np.linspace(1, 0, 480)
    f = np.arange(nfft // 2 + 1) * FS / nfft
    banda = np.clip((f - 60) / 60, 0, 1) * np.clip((6000 - f) / 2000, 0, 1)
    massimo = round(_TEMPO_MAX_MS * 48)
    croci = []
    for k in colpi:
        i = k * passo - prima
        if i < 0 or i + lungo + massimo > len(a):
            continue
        A = sfft.rfft(a[i:i + lungo] * fin, nfft)
        B = sfft.rfft(b[i:i + lungo + massimo] * np.concatenate((fin[:96], np.ones(lungo + massimo - 576), fin[-480:])), nfft)
        croci.append(np.conj(A) * B / (np.sqrt((np.abs(A) ** 2).sum() * (np.abs(B) ** 2).sum()) + 1e-20))
    if len(croci) < 8:
        return None

    def punto(quali: list) -> tuple[float, float]:
        C = np.sum(quali, axis=0)
        r = sfft.irfft(C * banda / (np.abs(C) ** 0.8 + 1e-3 * float(np.abs(C).max()) ** 0.8 + 1e-20), 4 * nfft)
        zona = np.abs(r[:4 * massimo])                                  # solo in avanti: chi sta vicino sente per primo
        q = int(zona.argmax())
        attorno = np.delete(zona, slice(max(0, q - 48), q + 49))        # un millimetro di dubbio non è un secondo picco
        return q / (4 * 48), float(zona[q] / (attorno.max() + 1e-20))
    (t, netto), (t1, _), (t2, _) = punto(croci), punto(croci[::2]), punto(croci[1::2])
    return t if netto > 1.25 and abs(t1 - t) < 0.15 and abs(t2 - t) < 0.15 else None


def _tempi(canali: list[Canale]) -> dict[str, tuple[float, str]]:
    """{id: (ritardo in ms, riferimento)}: chi è vicino aspetta chi è lontano. Sposta anche gli estratti, così tutte le
    decisioni dopo (fase, maschere, somma di prova) sentono già il suono in pari."""
    fuori: dict[str, tuple[float, str]] = {}
    for base, altri in _gruppi_vicini(canali):
        for c in altri:
            ms = _distanza(c.estratto, base.estratto)
            if not ms and base.ruolo == "basso":                        # fra linea e amplificatore non si sa chi arriva prima
                dopo = _distanza(base.estratto, c.estratto)
                ms = -dopo if dopo else ms
            if ms is None or abs(ms) < 0.1:
                continue
            ms = round(ms, 2)
            fuori[c.id] = (ms, base.nome)
            c.estratto = effetti.fase_ritardo(c.estratto, False, ms)
    return fuori


def _controfasi(canali: list[Canale]) -> dict[str, tuple[float, str]]:
    """Microfoni della stessa batteria, o due riprese dello stesso basso, che sui bassi si cancellano."""
    fuori: dict[str, tuple[float, str]] = {}
    f = butter(2, [40, 250], "bandpass", fs=FS, output="sos")

    def corr(a: Canale, b: Canale) -> float:
        x, y = (sosfilt(f, c.estratto.mean(axis=1)) for c in (a, b))
        return float((x * y).sum() / (math.sqrt(float((x ** 2).sum() * (y ** 2).sum())) + 1e-12))
    for base, altri in _gruppi_vicini(canali):
        for d in altri:
            r = corr(base, d)
            if r < -0.3:
                fuori[d.id] = (r, base.nome)
    return fuori


def _che_manca(principali: list[Canale], sala: Canale) -> dict:
    """In un locale piccolo dal mixer passa quasi solo la voce: batteria e amplificatori si sentono già in sala e nessuno
    li manda all'impianto. Una sala normale ha MENO alti del mixer: se ne ha di più, quei piatti al mixer non arrivano."""
    mix = _a_zero(10 * np.log10(sum(10 ** (c.terzi / 10) for c in principali) + 1e-13))
    aria = _a_zero(sala.terzi)
    a = _colpi(sum(c.estratto.mean(axis=1, keepdims=True) for c in principali))
    b = _colpi(sala.estratto)
    colpi = 0.0
    if a.std() > 0 and b.std() > 0:
        colpi = max(float(np.corrcoef(a[max(0, k):len(a) + min(0, k)], b[max(0, -k):len(b) - max(0, k)])[0, 1]) for k in range(-3, 4))
    zona = lambda da, a_: max(0.0, float((aria - mix)[(CENTRI >= da) & (CENTRI <= a_)].mean()))       # noqa: E731
    return {"alti": zona(5000, 12500), "bassi": zona(50, 100), "colpi": max(0.0, colpi)}


def automix(tracce: list[dict], stili: list[str], riferimento: Path | None = None, riferimento_id: int | None = None,
            gusto: dict | None = None, *, avanza: Avanza = muto) -> list[dict]:
    """[{"stile","nome","parametri","motivi"}], una voce per stile. Le misure si fanno una volta sola."""
    if not tracce:
        raise ErroreLavoro("il brano non ha tracce")
    ruoli = {str(t["id"]): t["ruolo"] for t in tracce}
    suona, mute, capo = scegli(tracce)
    canali = [Canale(str(t["id"]), t["nome"], t["ruolo"], t["percorso"], _separata(t, tracce), str(capo[t["id"]])) for t in suona]
    fine = 0.85 if riferimento is not None else 0.95
    for i, c in enumerate(canali):
        _misura(c, fetta(avanza, fine * i / len(canali), fine * (i + 1) / len(canali)))
    zitte = [c for c in canali if c.muta]
    mute += [(next(t for t in tracce if str(t["id"]) == c.id), "è vuota: non c'è suono") for c in zitte]
    canali = [c for c in canali if not c.muta]
    if not canali:
        raise ErroreLavoro("tutte le tracce sono mute: non c'è niente da mixare")
    _estratti(canali)

    # più stereo dello stesso momento: uno solo fa da mix, gli altri o sono doppioni o sono un'altra ripresa della sala
    stereo = [c for c in canali if c.ruolo == "mix_stereo"]
    seconde: list[str] = []
    ha_parti = any(c.ruolo not in ("mix_stereo", "ambiente") for c in canali)
    if len(stereo) > 1:
        primo = stereo[0]
        for c in stereo[1:]:
            if _somiglianza(primo.estratto, c.estratto) > 0.6 and not ha_parti:
                meno, piu = sorted((primo, c), key=lambda k: k.lufs)
                mute.append((next(t for t in tracce if str(t["id"]) == meno.id), f"è quasi lo stesso suono di «{piu.nome}»: insieme farebbero solo confusione"))
                canali.remove(meno)
                primo = piu
            else:
                seconde.append(c.id)
        for c in canali:
            if c.id in seconde:
                c.ruolo = "ambiente"                    # solo nei conti: il ruolo scritto dall'utente non si tocca
    tempi = _tempi(canali)
    principali = [c for c in canali if c.ruolo != "ambiente"]
    sale = [c for c in canali if c.ruolo == "ambiente"]
    manca = _che_manca(principali, sale[0]) if principali and sale else None
    contesto = {"manca": manca, "dal_vivo": bool(sale) or any(c.ruolo == "mix_stereo" for c in canali), "separate": any(c.separata for c in canali),
                "tempo": _tempo([c.estratto for c in canali if c.ruolo in ("cassa", "rullante", "batteria", "panoramici", "mix_stereo")] or [c.estratto for c in canali]),
                "tempi": tempi, "controfase": _controfasi(canali), "riferimento": None, "riferimento_id": riferimento_id}
    if riferimento is not None:
        r = Canale("0", "riferimento", "mix_stereo", riferimento, False, "")
        _misura(r, fetta(avanza, 0.85, 0.96))
        if r.muta:
            raise ErroreLavoro("il riferimento scelto è muto")
        contesto["riferimento"] = r.terzi

    fatte = []
    for i, stile in enumerate(stili):
        avanza(0.96 + 0.04 * i / len(stili), f"preparo la versione {CARATTERI[stile]['nome'].lower()}")
        v = _Versione(canali, ruoli, stile, contesto, gusto or {})
        for t, perche in mute:
            v.p["tracce"][str(t["id"])]["mute"] = True
            v.motivi(t["id"], "Muta", f"tracce.{t['id']}.mute", True, "", perche[0].upper() + perche[1:] + ".")
        for i_ in seconde:
            v.motivi(i_, "Trattata come ambiente", f"tracce.{i_}.bus", v.p["tracce"][i_]["bus"], "", "è una seconda ripresa della stessa esecuzione: sta sotto la prima e porta aria.")
        v.volumi()
        v.fasi()
        v.filtri()
        v.risonanze()
        v.timbro()
        v.spazio()
        v.dinamica()
        v.posizioni()
        v.ambiente()
        v.bus()
        v.cavalca()
        v.applica_gusto()
        v.sibilanti()           # dopo il gusto: la soglia dipende dall'eq che resta
        v.sala_in_fase()
        v.chiudi_volumi()
        v.master()
        fatte.append({"stile": stile, "nome": CARATTERI[stile]["nome"], "parametri": schema.valida(v.p, ruoli), "motivi": v.motivi.voci})
    avanza(1.0)
    return fatte


def _separata(t: dict, tracce: list[dict]) -> bool:
    """Vero se la traccia, o una da cui discende, è nata da una separazione o da una sottrazione."""
    per_id, visti = {x["id"]: x for x in tracce}, set()
    while t is not None and t["id"] not in visti:
        visti.add(t["id"])
        if t.get("origine") in ("separazione", "sottrazione"):
            return True
        t = per_id.get(t.get("madre_id"))
    return False
