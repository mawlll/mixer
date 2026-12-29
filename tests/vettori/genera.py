"""Riferimento in Python semplice (un campione per volta, come motore/FORMULE.md) e generatore dei vettori.

Non importa il motore: le prove confrontano tutti e due. Per rigenerare i .json:
    python tests/vettori/genera.py            (dalla cartella del progetto, con scrittura permessa)
"""
import json
import math
import random
import sys
from pathlib import Path

QUI = Path(__file__).resolve().parent
if str(QUI.parent.parent) not in sys.path:
    sys.path.insert(0, str(QUI.parent.parent))

from comune.filtri import Q_12, Q_24, biquad  # noqa: E402

FS = 48000


def db(a: float) -> float:
    return 20 * math.log10(max(a, 1e-8))


def lin(d: float) -> float:
    return 10 ** (d / 20)


def coef(ms: float) -> float:
    return math.exp(-1 / (ms * 0.001 * FS))


class Filtro:
    def __init__(self, tipo, freq, q=Q_12[0]):
        self.c = biquad(tipo, freq, 0.0, q)
        self.z1 = self.z2 = 0.0

    def __call__(self, x):
        b0, b1, b2, a1, a2 = self.c
        y = b0 * x + self.z1
        self.z1 = b1 * x - a1 * y + self.z2
        self.z2 = b2 * x - a2 * y
        return y


def per_campione(funzione):
    """Da «una lista di canali per campione» a canali interi."""
    def intera(canali, p):
        passo = funzione(p, len(canali))
        fuori = [passo([c[i] for c in canali]) for i in range(len(canali[0]))]
        return [list(c) for c in zip(*fuori)]
    return intera


@per_campione
def compressore(p, canali):
    s, k = 1 - 1 / p["rapporto"], p["ginocchio_db"]
    ca, cr = coef(p["attacco_ms"]), coef(p["rilascio_ms"])
    R = 0.0

    def passo(x):
        nonlocal R
        o = db(max(abs(v) for v in x)) - p["soglia_db"]
        r = 0.0 if 2 * o <= -k else s * (o + k / 2) ** 2 / (2 * k) if 2 * o < k else s * o
        R = r + (R - r) * (ca if r > R else cr)
        g = p["mix"] * lin(p["trucco_db"] - R) + 1 - p["mix"]
        return [v * g for v in x]
    return passo


@per_campione
def gate(p, canali):
    H = math.floor(p["tenuta_ms"] * 48 + 0.5)
    ci, ca, cr = coef(10), coef(p["attacco_ms"]), coef(p["rilascio_ms"])
    inv, aperto, conta, g = 0.0, False, 0, -p["riduzione_db"]

    def passo(x):
        nonlocal inv, aperto, conta, g
        inv = max(max(abs(v) for v in x), inv * ci)
        d = db(inv)
        if d > p["soglia_db"]:
            aperto, conta = True, H
        elif aperto:
            if d >= p["soglia_db"] - 3:
                conta = H
            elif conta > 0:
                conta -= 1
            else:
                aperto = False
        ob = 0.0 if aperto else -p["riduzione_db"]
        g = ob + (g - ob) * (ca if ob > g else cr)
        return [v * lin(g) for v in x]
    return passo


@per_campione
def deesser(p, canali):
    filtri = [Filtro("passa_alto", p["freq"]) for _ in range(canali)]
    ca, cr = coef(1), coef(60)
    t = math.tan(math.pi * p["freq"] / FS)
    prima = [[0.0, 0.0] for _ in range(canali)]     # ingresso e uscita precedenti del passa alto del primo ordine
    R = 0.0

    def divide(v, s):
        y = (v - s[0] + (1 - t) * s[1]) / (1 + t)
        s[:] = v, y
        return y

    def passo(x):
        nonlocal R
        alta = [f(v) for f, v in zip(filtri, x)]
        r = min(p["max_db"], 0.75 * max(0.0, db(max(abs(v) for v in alta)) - p["soglia_db"]))
        R = r + (R - r) * (ca if r > R else cr)
        return [(v - a) + a * lin(-R) for v, a in ((v, divide(v, s)) for v, s in zip(x, prima))]
    return passo


@per_campione
def saturazione(p, canali):
    g, mix, t = lin(p["drive_db"]), p["mix"], math.tanh(0.2)
    filtri = [Filtro("passa_alto", 10.0) for _ in range(canali)]

    def uno(x, f):
        if p["tipo"] == "nastro":
            s = math.tanh(g * x) / g
        elif p["tipo"] == "morbida":
            s = x / (1 + abs(g * x))
        else:
            s = f((math.tanh(g * x + 0.2) - t) / (g * (1 - t * t)))
        return mix * s + (1 - mix) * x
    return lambda x: [uno(v, f) for v, f in zip(x, filtri)]


@per_campione
def larghezza(p, canali):
    def passo(x):
        M, S = (x[0] + x[1]) / 2, (x[0] - x[1]) / 2 * p["larghezza"]
        return [M + S, M - S]
    return passo


@per_campione
def mono_sotto(p, canali):
    f1, f2 = (Filtro("passa_alto", p["mono_sotto_hz"], q) for q in Q_24)

    def passo(x):
        M, S = (x[0] + x[1]) / 2, f2(f1((x[0] - x[1]) / 2))
        return [M + S, M - S]
    return passo


@per_campione
def pan(p, canali):
    v = p["pan"]

    def passo(x):
        if canali == 1:
            a = (v + 1) / 2 * math.pi / 2
            return [x[0] * math.cos(a), x[0] * math.sin(a)]
        a = (v + 1 if v <= 0 else v) * math.pi / 2
        if v <= 0:
            return [x[0] + x[1] * math.cos(a), x[1] * math.sin(a)]
        return [x[0] * math.cos(a), x[1] + x[0] * math.sin(a)]
    return passo


@per_campione
def volume(p, canali):
    punti, n = p["automazione"], -1

    def automazione(t):
        if not punti:
            return 0.0
        if t <= punti[0]["t"]:
            return punti[0]["db"]
        for a, b in zip(punti, punti[1:]):
            if t <= b["t"]:
                return a["db"] + (b["db"] - a["db"]) * (t - a["t"]) / (b["t"] - a["t"])
        return punti[-1]["db"]

    def passo(x):
        nonlocal n
        n += 1
        d = p["gain_db"] + automazione(n / FS)
        return [0.0 if d <= -60 else v * lin(d) for v in x]
    return passo


@per_campione
def eco(p, canali):
    D = math.floor(p["tempo_ms"] * 48 + 0.5)
    fL, fR = Filtro("passa_basso", p["lpf_hz"]), Filtro("passa_basso", p["lpf_hz"])
    wL, wR = [0.0] * D, [0.0] * D
    rip, liv = p["ripetizioni"], 0.0 if p["livello_db"] <= -60 else lin(p["livello_db"])

    def passo(x):
        eL, eR = fL(wL.pop(0)), fR(wR.pop(0))
        if p["pingpong"]:
            wL.append((x[0] + x[1]) / 2 + rip * eR)
            wR.append(eL)
        else:
            wL.append(x[0] + rip * eL)
            wR.append(x[1] + rip * eR)
        return [eL * liv, eR * liv]
    return passo


def mulberry32(a: int):
    def i32(v):
        v &= 0xFFFFFFFF
        return v - (1 << 32) if v >> 31 else v

    def dopo():
        nonlocal a
        a = i32(a + 0x6D2B79F5)
        t = i32((a ^ ((a & 0xFFFFFFFF) >> 15)) * (1 | a))
        t = i32(i32(t + i32((t ^ ((t & 0xFFFFFFFF) >> 7)) * (61 | t))) ^ t)
        return ((t ^ ((t & 0xFFFFFFFF) >> 14)) & 0xFFFFFFFF) / 4294967296
    return dopo


COLPI = {0: (0.0079, 0.0131, 0.0193, 0.0277, 0.0389), 1: (0.0097, 0.0151, 0.0223, 0.0311, 0.0431)}


def impulso_riverbero(_, p):
    fuori, T = [], p["decadimento_s"]
    for canale in (0, 1):
        caso, lp, hp = mulberry32(canale + 1), Filtro("passa_basso", p["smorzamento_hz"]), Filtro("passa_alto", p["hpf_hz"])
        h = []
        for i in range(math.ceil(min(10, 1.2 * T) * FS)):
            t, r = i / FS, 2 * caso() - 1
            basso = lp(r)
            v = basso * 10 ** (-3 * t / T) + (r - basso) * 10 ** (-3 * t / (0.35 * T))
            h.append(v * min(1, t / 0.03) if p["tipo"] == "sala" else v)
        if p["tipo"] == "stanza":
            for t, amp in zip(COLPI[canale], (1.5, -1.2, 1.0, -0.8, 0.6)):
                if math.floor(t * FS + 0.5) < len(h):
                    h[math.floor(t * FS + 0.5)] += amp
        h = [hp(v) for v in h]
        e = math.sqrt(sum(v * v for v in h))
        fuori.append([0.0] * math.floor(p["predelay_ms"] * 48 + 0.5) + [v / e for v in h])
    return fuori


EFFETTI = {f: globals()[f] for f in ("compressore", "gate", "deesser", "saturazione", "larghezza", "mono_sotto", "pan",
                                    "volume", "eco", "impulso_riverbero")}


# ------------------------------------------------------------------------------ segnali e casi
def segnale(n: int, canali: int, seme: int) -> list[list[float]]:
    """Colpi, seni e rumore a livelli diversi, con un tratto di silenzio esatto."""
    caso = random.Random(seme)
    fuori = []
    for c in range(canali):
        s = []
        for i in range(n):
            q = i / n
            amp = 0.9 if q < 0.3 else 0.02 if q < 0.5 else 0.0 if q < 0.55 else 0.4 if q < 0.8 else 0.003
            v = 0.7 * math.sin(2 * math.pi * (220 + 90 * c) * i / FS) + 0.2 * math.sin(2 * math.pi * 7300 * i / FS)
            s.append(round(amp * (v + 0.1 * caso.uniform(-1, 1)), 6))
        fuori.append(s)
    return fuori


COMP = {"attivo": True, "soglia_db": -20.0, "rapporto": 4.0, "attacco_ms": 2.0, "rilascio_ms": 10.0, "ginocchio_db": 6.0,
        "trucco_db": 3.0, "mix": 1.0}
GATE = {"attivo": True, "soglia_db": -25.0, "riduzione_db": 24.0, "attacco_ms": 0.5, "tenuta_ms": 1.0, "rilascio_ms": 4.0}
DEES = {"attivo": True, "freq": 5000.0, "soglia_db": -34.0, "max_db": 9.0}
ECO = {"attivo": True, "tempo_ms": 9.0, "ripetizioni": 0.6, "lpf_hz": 5000.0, "livello_db": -3.0, "pingpong": False}
RIV = {"attivo": True, "tipo": "stanza", "decadimento_s": 0.1, "predelay_ms": 2.0, "smorzamento_hz": 6000.0, "hpf_hz": 200.0,
       "livello_db": 0.0}


def sat(tipo, drive, mix):
    return {"attivo": True, "tipo": tipo, "drive_db": drive, "mix": mix}


CASI = [  # effetto, caso, descrizione, parametri, canali
    ("compressore", "base", "ginocchio 6 dB, recupero 3 dB", COMP, 2),
    ("compressore", "duro", "ginocchio 0, rapporto 20, attacco minimo, mono", COMP | {"ginocchio_db": 0.0, "rapporto": 20.0, "attacco_ms": 0.1}, 1),
    ("compressore", "parallelo", "miscela 0,4 con ginocchio largo", COMP | {"mix": 0.4, "ginocchio_db": 24.0, "soglia_db": -35.0}, 2),
    ("gate", "base", "apre, tiene, chiude", GATE, 2),
    ("gate", "secco", "tenuta 0, riduzione 80 dB, mono", GATE | {"tenuta_ms": 0.0, "riduzione_db": 80.0}, 1),
    ("deesser", "base", "sibili a 7,3 kHz", DEES, 2),
    ("saturazione", "nastro", "nastro 12 dB", sat("nastro", 12.0, 1.0), 2),
    ("saturazione", "valvola", "valvola 9 dB, miscela 0,7", sat("valvola", 9.0, 0.7), 2),
    ("saturazione", "morbida", "morbida 18 dB, miscela 0,5, mono", sat("morbida", 18.0, 0.5), 1),
    ("larghezza", "stretta", "0,4", {"larghezza": 0.4}, 2),
    ("larghezza", "larga", "1,7", {"larghezza": 1.7}, 2),
    ("mono_sotto", "base", "120 Hz", {"mono_sotto_hz": 120.0}, 2),
    ("pan", "mono", "mono a sinistra", {"pan": -0.35}, 1),
    ("pan", "stereo_sinistra", "stereo a sinistra", {"pan": -0.6}, 2),
    ("pan", "stereo_destra", "stereo a destra", {"pan": 0.45}, 2),
    ("volume", "automazione", "retta in dB fino al silenzio", {"gain_db": -3.0, "automazione": [
        {"t": 0.01, "db": 0.0}, {"t": 0.02, "db": 6.0}, {"t": 0.04, "db": -60.0}]}, 2),
    ("eco", "base", "tre giri", ECO, 2),
    ("eco", "pingpong", "destra e sinistra", ECO | {"pingpong": True}, 2),
    ("impulso_riverbero", "stanza", "impulso intero", RIV, 0),
    ("impulso_riverbero", "sala", "impulso intero", RIV | {"tipo": "sala"}, 0),
    ("impulso_riverbero", "piastra", "impulso intero", RIV | {"tipo": "piastra", "predelay_ms": 0.0}, 0),
]


def main() -> None:
    for i, (effetto, caso, descrizione, p, canali) in enumerate(CASI):
        x = segnale(2400, canali, i) if canali else None
        y = EFFETTI[effetto](x, p)
        d = {"effetto": effetto, "descrizione": descrizione, "fs": FS, "parametri": p}
        if x:
            d["ingresso"] = x
        d |= {"atteso": [[float(f"{v:.10g}") for v in c] for c in y], "tolleranza": 1e-6}
        (QUI / f"{effetto}_{caso}.json").write_text(json.dumps(d, separators=(",", ":"), ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
    m1, m2 = mulberry32(1), mulberry32(2)
    print("mulberry32", m1(), m1(), m1(), m2())
