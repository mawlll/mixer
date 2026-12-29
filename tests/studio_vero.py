"""Giro intero sullo studio acceso, con suoni generati. Serve solo Python.
   python3 tests/studio_vero.py genera    scrive cinque WAV in registrazioni/ (prova_*.wav)
   python3 tests/studio_vero.py           importa, analizza, mixa, pulisce, separa, converte, esporta e controlla le misure
Lascia nello studio un progetto «Prova»."""
import json
import math
import os
import random
import sys
import time
import urllib.error
import urllib.request
import wave
from array import array
from pathlib import Path

FS, S, RUOLI = 48000, 20, ("batteria", "basso", "chitarra", "voce")
API = os.environ.get("STUDIO", "http://127.0.0.1:28484") + "/api"
DOVE = Path(__file__).resolve().parents[1] / "registrazioni"


def genera():
    r, meta, n = random.Random(5), FS // 2, FS * S
    t = {k: array("d", bytes(8 * n)) for k in RUOLI}
    for i in range(n):
        q, k = divmod(i, meta)
        s, nota = k / FS, (55, 55, 73.4, 82.4)[q // 8 % 4]
        t["batteria"][i] = .7 * math.sin(2 * math.pi * 55 * s + 5 * (1 - math.exp(-30 * s))) * math.exp(-14 * s) if q % 2 == 0 else r.gauss(0, .3) * math.exp(-22 * s)
        t["basso"][i] = .3 * math.exp(-3 * s) * sum(math.sin(2 * math.pi * nota * h * s) / h for h in (1, 2, 3))
        t["chitarra"][i] = .15 * math.exp(-4 * s) * sum(math.sin(2 * math.pi * nota * 4 * m * s) for m in (1, 1.26, 1.5))
        x = 2 * math.pi * 220 * i / FS + .8 * math.sin(2 * math.pi * 5 * i / FS)
        t["voce"][i] = .2 * (math.sin(2 * math.pi * i / FS / 8) > -.2) * (math.sin(2 * x) + .8 * math.sin(3 * x) + .5 * math.sin(4 * x))
    t["stereo"] = array("d", (y for i in range(n) for y in (.5 * sum(t[k][i] for k in RUOLI) + m * t["chitarra"][i] for m in (.2, -.2))))
    for k, v in t.items():
        with wave.open(str(DOVE / f"prova_{k}.wav"), "wb") as w:
            w.setparams((2 if k == "stereo" else 1, 2, FS, 0, "NONE", ""))
            a = array("h", (max(-32767, min(32767, round(32767 * (y + r.gauss(0, .0005))))) for y in v))
            w.writeframes(a.tobytes())
        (DOVE / f"prova_{k}.wav").chmod(0o644)


def api(via, metodo="GET", corpo=None):
    q = urllib.request.Request(API + via, method=metodo, data=None if corpo is None else json.dumps(corpo).encode(), headers={"Content-Type": "application/json"} if corpo else {})
    try:
        with urllib.request.urlopen(q, timeout=60) as x:
            return json.load(x)
    except urllib.error.HTTPError as e:
        raise SystemExit(f"{metodo} {via}: {e.code} {e.read()[:400]!r}")


def finiti(cosa, t):
    while aperti := api("/lavori?aperti=1"):
        if time.time() - t > 2400:
            raise SystemExit(f"{cosa}: fermo, {aperti}")
        time.sleep(.5)
    print(f"{cosa}: {time.time() - t:.0f} s", flush=True)


def lavoro(cosa, **p):
    t, i = time.time(), api("/lavori", "POST", p)["id"]
    finiti(cosa, t)
    x = api(f"/lavori/{i}")
    assert not x["errore"] and x["stato"] != "annullato", x
    return x


def brano(progetto, nome, tracce):
    t, b = time.time(), api(f"/progetti/{progetto}/brani", "POST", {"nome": nome, "multitraccia": tracce})
    finiti(f"brano «{nome}»", t)
    return api(f"/brani/{b['id'] if 'id' in b else b['brano']['id']}")


def giro():
    assert api("/salute")["operaio_vivo"], "il motore non risponde"
    p, t = api("/progetti", "POST", {"nome": "Prova"})["id"], time.time()
    s = dict(zip((*RUOLI, "stereo"), api(f"/progetti/{p}/importa", "POST", {"percorsi": [f"prova_{k}.wav" for k in (*RUOLI, "stereo")]})))
    finiti("copia e analisi di 5 file", t)
    b = brano(p, "Quattro tracce", [{"sorgente_id": s[k]["id"], "ruolo": k} for k in RUOLI])
    assert len(b["tracce"]) == 4
    lavoro("mix automatico", tipo="automix", brano_id=b["id"])
    v = next(x for x in api(f"/brani/{b['id']}/versioni") if x["origine"] == "auto" and x["nome"] != "Così com'è")
    lavoro("resa", tipo="rendi", versione_id=v["id"])
    m = api(f"/versioni/{v['id']}")["rese"][0]["misure"]
    print(f"  {m['lufs']} LUFS, picco vero {m['picco_vero_db']} dB")
    assert -20 < m["lufs"] < -8 and m["picco_vero_db"] <= -.9, m
    lavoro("esporta in MP3", tipo="esporta", versione_id=v["id"], formato="mp3")
    voce = next(x["id"] for x in b["tracce"] if x["ruolo"] == "voce")
    for metodo in ("spettrale", "voce"):
        lavoro(f"pulizia, metodo {metodo}", tipo="pulisci", traccia_id=voce, rumore={"attivo": True, "metodo": metodo})
    lavoro("converti in FLAC", tipo="converti", sorgente_id=s["stereo"]["id"], formato="flac")
    c = brano(p, "Da separare", [{"sorgente_id": s["stereo"]["id"], "ruolo": "mix_stereo"}])
    lavoro("separazione in 4 parti", tipo="separa", traccia_id=c["tracce"][0]["id"], parti=4)
    assert len(api(f"/brani/{c['id']}")["tracce"]) == 5
    print("TUTTO A POSTO")


if __name__ == "__main__":
    genera() if sys.argv[1:] == ["genera"] else giro()
