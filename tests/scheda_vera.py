"""Il ponte su un driver audio vero, con una scheda ad anello (quello che suona le torna in ingresso): su Linux snd-aloop, su Mac BlackHole.
   python tests/scheda_vera.py "<pezzo del nome dell'ingresso>" ["<pezzo del nome dell'uscita>"]
Suona un tono che parte a 1 s mentre registra, poi guarda durata, livello, altezza e ritardo."""
import math
import sys
import tempfile
import time
import wave
from array import array
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "ponte"))
import ponte  # noqa: E402

FS, A, HZ, SECONDI = 48000, .5, 1000, 6
elenco = ponte.schede()
for s in elenco:
    print(s)
entra = next(s for s in elenco if sys.argv[1] in s["nome"] and s["ingressi"])
esce = next(s for s in elenco if sys.argv[-1] in s["nome"] and s["uscite"] >= 2)
with tempfile.TemporaryDirectory() as d:
    mix, presa = Path(d) / "mix.wav", Path(d) / "presa.wav"
    with wave.open(str(mix), "wb") as w:
        w.setparams((2, 2, FS, 0, "NONE", ""))
        w.writeframes(array("h", (round(32767 * A * math.sin(2 * math.pi * HZ * (i // 2) / FS)) if i // 2 >= FS else 0 for i in range(2 * FS * SECONDI))).tobytes())
    p = ponte.Presa({"scheda": entra["id"], "uscita": esce["id"], "canali": [1, 2], "freq": FS}, elenco, ponte.Base(mix), presa)
    time.sleep(SECONDI - 1)
    p.ferma()
    dati = presa.read_bytes()[80:]
assert not p.guasto, p.guasto
x = [int.from_bytes(dati[i:i + 3], "little", signed=True) / 2 ** 23 for i in range(0, len(dati) - 5, 6)]
print(f"{len(x) / FS:.2f} s, buchi {p.persi}, buchi del mix {p.buchi_mix}, ritardo dichiarato {p.ritardo / FS * 1000:.1f} ms")
inizio = next((i for i, y in enumerate(x) if abs(y) > A / 10), None)
assert inizio is not None, "l'ingresso è rimasto muto"
muti, da = [], None                     # buchi dentro il tono: silenzio per almeno 1 ms
for i in range(inizio, len(x)):
    if abs(x[i]) > 1e-4:
        if da is not None and i - da >= FS // 1000:
            muti.append((round(da / FS, 3), round((i - da) / FS * 1000, 1)))
        da = None
    elif da is None:
        da = i
print("silenzi dentro il tono (secondo, ms):", muti or "nessuno")
tono = x[inizio + FS // 2:inizio + FS // 2 + 2 * FS]
hz, picco = sum(a < 0 <= b for a, b in zip(tono, tono[1:])) / 2, max(map(abs, tono))
print(f"tono a {hz:.1f} Hz, picco {picco:.3f} (atteso {A}), spostato di {(inizio - FS) / FS * 1000:+.1f} ms")
assert abs(hz - HZ) < 3 and abs(picco - A) < .03 and abs(inizio - FS) < .06 * FS and not p.persi and not p.buchi_mix and not muti
print("TUTTO A POSTO")
