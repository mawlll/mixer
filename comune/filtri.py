"""Coefficienti dei filtri biquad (RBJ), un solo posto: li usano il motore e il calcolo del gusto.

Sono gli stessi di BiquadFilterNode di Web Audio, perciò anteprima e resa coincidono. Attenzione a due cose
che Web Audio decide da sé: gli scaffali ignorano Q (pendenza S = 1) e, per passa alto e passa basso, il
campo Q del nodo è in dB (qui è lineare: Q_nodo = 20*log10(q)).
"""
import cmath
import math

Biquad = tuple[float, float, float, float, float]       # b0, b1, b2, a1, a2 con a0 = 1

Q_12 = (math.sqrt(0.5),)                                 # Butterworth 2° ordine
Q_24 = (0.5411961001461969, 1.3065629648763764)          # Butterworth 4° ordine: due biquad in fila


def biquad(tipo: str, freq: float, gain_db: float = 0.0, q: float = 1.0, fs: float = 48000.0) -> Biquad:
    """tipo: campana, scaffale_basso, scaffale_alto, notch, passa_alto, passa_basso."""
    w = 2 * math.pi * min(max(freq, 1.0), fs * 0.499) / fs
    cos, sen = math.cos(w), math.sin(w)
    amp = 10 ** (gain_db / 40)
    alfa = sen / (2 * q)
    if tipo == "campana":
        b = (1 + alfa * amp, -2 * cos, 1 - alfa * amp)
        a = (1 + alfa / amp, -2 * cos, 1 - alfa / amp)
    elif tipo == "notch":
        b = (1.0, -2 * cos, 1.0)
        a = (1 + alfa, -2 * cos, 1 - alfa)
    elif tipo == "passa_alto":
        b = ((1 + cos) / 2, -(1 + cos), (1 + cos) / 2)
        a = (1 + alfa, -2 * cos, 1 - alfa)
    elif tipo == "passa_basso":
        b = ((1 - cos) / 2, 1 - cos, (1 - cos) / 2)
        a = (1 + alfa, -2 * cos, 1 - alfa)
    elif tipo in ("scaffale_basso", "scaffale_alto"):
        s = 1.0 if tipo == "scaffale_basso" else -1.0
        r = 2 * math.sqrt(amp) * (sen / 2 * math.sqrt(2))
        b = (amp * ((amp + 1) - s * (amp - 1) * cos + r), s * 2 * amp * ((amp - 1) - s * (amp + 1) * cos),
             amp * ((amp + 1) - s * (amp - 1) * cos - r))
        a = ((amp + 1) + s * (amp - 1) * cos + r, -s * 2 * ((amp - 1) + s * (amp + 1) * cos),
             (amp + 1) + s * (amp - 1) * cos - r)
    else:
        raise ValueError(f"filtro sconosciuto: {tipo}")
    return b[0] / a[0], b[1] / a[0], b[2] / a[0], a[1] / a[0], a[2] / a[0]


def biquad_filtro(tipo: str, freq: float, pendenza: int, fs: float = 48000.0) -> list[Biquad]:
    """hpf/lpf dello schema: un biquad a 12 dB/ottava, due in fila a 24."""
    return [biquad(tipo, freq, 0.0, q, fs) for q in (Q_24 if pendenza == 24 else Q_12)]


def risposta_db(biquad_: Biquad, freq: float, fs: float = 48000.0) -> float:
    z = cmath.exp(-2j * math.pi * freq / fs)
    b0, b1, b2, a1, a2 = biquad_
    m = abs((b0 + b1 * z + b2 * z * z) / (1 + a1 * z + a2 * z * z))
    return 20 * math.log10(max(m, 1e-10))


def risposta_eq_db(bande: list[dict], freq: float, fs: float = 48000.0) -> float:
    """Guadagno totale dell'equalizzatore (elenco `eq` dello schema) a una frequenza."""
    return sum(risposta_db(biquad(b["tipo"], b["freq"], b["gain_db"], b["q"], fs), freq, fs) for b in bande if b["attivo"])
