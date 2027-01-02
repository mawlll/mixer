"""Vettori che nascono dal motore vero (limiter e saturazione sovracampionata): li rilegge l'anteprima in Node.

    docker run --rm --tmpfs /tmp -v "$PWD":/app mixaggio_operaio:prove python tests/vettori/genera_motore.py
Per non pesare: l'ingresso è uno per tutti e dell'uscita resta un campione ogni PASSO. Base64 di float32."""
import base64
import json
import sys
from pathlib import Path

import numpy as np

QUI = Path(__file__).resolve().parent
sys.path.insert(0, str(QUI.parent.parent))
from motore import effetti, master  # noqa: E402

FS, PASSO = 48000, 13


def b64(x):
    return [base64.b64encode(np.ascontiguousarray(c, dtype="<f4").tobytes()).decode() for c in np.asarray(x).T]


def brano(secondi=0.6):
    r, t = np.random.default_rng(5), np.arange(int(secondi * FS)) / FS
    k = np.zeros(len(t))
    for j in range(0, len(t), FS // 3):
        u = np.arange(len(t) - j) / FS
        k[j:] += np.sin(2 * np.pi * 55 * u) * np.exp(-u / 0.1) + 0.3 * r.standard_normal(len(u)) * np.exp(-u / 0.004)
    voce = 0.2 * np.sin(2 * np.pi * 700 * t + 3 * np.sin(2 * np.pi * 5 * t))
    piatti = 0.05 * np.diff(r.standard_normal(len(t) + 1)) * (np.sin(2 * np.pi * 3 * t) > 0)
    return np.column_stack([0.8 * k + voce + piatti, 0.8 * k + 0.7 * voce - piatti]).astype(np.float32)


def casi():
    x = brano()
    for bande in (1, 3):
        for g, tetto, ril in ((6.0, -1.0, 100.0), (12.0, -3.0, 30.0)):
            m = master._inviluppo_vero(x)
            master._k_gravi(x, m, master.TENUTA)
            # un giro solo, come nell'anteprima: la stretta finale del motore serve al decimo di dB
            y, d = x * np.float32(effetti.lin(g)), None
            if bande == 3:
                y, d = master._per_bande(x, master._dividi(x), m, g, tetto, ril)
            m = master._inviluppo_vero(y)
            master._k_gravi(y, m, master.TENUTA)
            R, z = np.zeros(len(y), np.float32), np.zeros_like(y)
            master._k_riduzione(m, 1.0, tetto - master.MARGINE_DB, effetti._coef(ril), master.ANTICIPO // 2, R)
            master._k_applica(y, R, 1.0, z)
            yield f"limiter_{bande}_{g:g}", {"effetto": "finale", "parametri": {"attivo": True, "guadagno_db": g, "tetto_db": tetto, "rilascio_ms": ril, "bande": bande}}, x, z
    for tipo in ("nastro", "valvola", "morbida"):
        p = {"attivo": True, "tipo": tipo, "drive_db": 9.0, "mix": 0.7}
        yield f"saturazione4_{tipo}", {"effetto": "saturazione", "parametri": p}, x, effetti.saturazione(x, p)
    for tipo, f in (("campana", 700.0), ("scaffale_basso", 200.0), ("scaffale_alto", 4000.0)):
        for din in (-8.0, 5.0):
            p = {"attivo": True, "tipo": tipo, "freq": f, "gain_db": 0.0, "q": 1.4, "din_db": din, "soglia_db": -30.0}
            yield f"eqdin_{tipo}_{'su' if din > 0 else 'giu'}", {"effetto": "eqdin", "parametri": [p]}, x, effetti.eq(x, [p])
    p = {"attivo": True, "soglia_db": -25.0, "rapporto": 5.0, "attacco_ms": 3.0, "rilascio_ms": 90.0, "ginocchio_db": 6.0, "trucco_db": 2.0, "mix": 0.9, "ascolta_da_hz": 40.0}
    chiave = x[:, :1].astype(np.float64)
    c = effetti.Compressore(p, lambda n: chiave[:n])
    voce = x[:, ::-1] * np.float32(0.5)
    yield "comandato", {"effetto": "comandato", "parametri": p}, voce, effetti._intero(c, voce)


if __name__ == "__main__":
    tutti = list(casi())
    (QUI / "motore").mkdir(exist_ok=True)
    fuori = {"fs": FS, "passo": PASSO, "ingresso": b64(brano()), "casi": {n: {**v, "atteso": b64(y[::PASSO])} for n, v, _, y in tutti}}
    curva = np.interp(np.log2(master._BANDE), np.log2([20, 120, 900, 6000, 20000]), [3.0, -4.0, 0.5, 5.0, -2.0])
    fuori["abbina"] = {"freq": [round(float(f), 1) for f in master._BANDE], "db": [round(float(d), 2) for d in curva], "livello_db": -3.0, "intensita": 0.6,
                       "atteso": b64((master._fir(curva) * 10 ** (-3.0 / 20)).astype(np.float32)[:, None])}
    (QUI / "motore" / "tutti.json").write_text(json.dumps(fuori), encoding="utf-8")
    print(len(tutti), "casi")
