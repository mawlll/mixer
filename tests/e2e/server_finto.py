"""Studio di prova per le prove col browser: il pannello VERO (pannello.app) su cartelle provvisorie, con un operaio FINTO
che fa gli stessi lavori con audio sintetico, in un istante e senza numpy. Mai dati veri: tutto sta in /tmp e sparisce.

  docker run --rm --name mixaggio_prova_e2e -p 127.0.0.1:28485:8000 --tmpfs /tmp:size=1500m -v "$PWD":/app:ro \
    mixaggio_pannello:prove python tests/e2e/server_finto.py
"""
import copy
import math
import os
import random
import struct
import sys
import threading
import time
from array import array
from pathlib import Path

RADICE = Path("/tmp/studio")
for n in ("dati", "audio", "sorgenti/Live 2019", "sorgenti/Prove"):
    (RADICE / n).mkdir(parents=True, exist_ok=True)
os.environ |= {"MIXAGGIO_DATI": str(RADICE / "dati"), "MIXAGGIO_AUDIO": str(RADICE / "audio"), "MIXAGGIO_SORGENTI": str(RADICE / "sorgenti"),
               "MIXAGGIO_OSPITI": ",".join(f"127.0.0.1:{p}" for p in (8000, *range(28485, 28491)))}
sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from comune import archivio, onda, percorsi, schema  # noqa: E402

FS = 48000
LENTO = float(os.environ.get("FINTO_LENTO", "0.03"))


def suono(ruolo: str) -> array:
    """Due secondi stereo intrecciati, che si ripetono."""
    r, n = random.Random(ruolo), 2 * FS
    f = {"voce": 440, "basso": 82, "chitarra": 330, "altro": 220, "tastiera": 523}.get(ruolo)
    a = array("f", bytes(n * 8))
    for i in range(n):
        t = i / FS
        if ruolo == "batteria":
            q = i % 24000
            v = 0.7 * math.exp(-q / 2500) * math.sin(6.283 * 60 * q / FS) + 0.12 * math.exp(-(i % 12000) / 900) * r.uniform(-1, 1)
            s = d = v
        elif f:
            inv = 0.55 + 0.45 * math.sin(6.283 * (0.5 if ruolo != "voce" else 1.5) * t)
            s = 0.22 * inv * sum(math.sin(6.283 * f * k * t) / k for k in (1, 2, 3))
            d = s if ruolo in ("voce", "basso") else 0.8 * s + 0.05 * math.sin(6.283 * f * 1.01 * t)
        else:
            s = 0.18 * sum(math.sin(6.283 * h * t) for h in (82, 220, 440)) + 0.5 * math.exp(-(i % 24000) / 3000) * math.sin(6.283 * 60 * t)
            d = 0.9 * s
        a[2 * i], a[2 * i + 1] = s, d
    return a


_pronti: dict[str, array] = {}


def scrivi(dest: Path, secondi: float, ruolo: str, livello: float = 1.0, bit: int = 32) -> Path:
    """WAV stereo con accanto i picchi: `secondi` ripetendo il motivo, con ogni tanto dieci secondi più piano."""
    m = _pronti.setdefault(ruolo, None) or suono(ruolo)
    _pronti[ruolo] = m
    m = array("f", (x * livello for x in m)) if livello != 1 else m
    dest.parent.mkdir(parents=True, exist_ok=True)
    giri, piano = math.ceil(secondi / 2), array("f", (x * 0.15 for x in m))
    n = round(secondi * FS)

    def byte(a: array) -> bytes:
        return a.tobytes() if bit == 32 else b"".join(struct.pack("<i", max(-8388608, min(8388607, round(x * 8388607))))[:3] for x in a)
    blocchi = (byte(m), byte(piano))
    passo = 2 * bit // 8
    with open(dest, "wb") as f:
        f.write(onda.testata_wav(2, FS, bit, bit == 32, n * passo))
        resta = n * passo
        for g in range(giri):
            b = blocchi[1 if g % 30 >= 27 else 0][:resta]
            f.write(b)
            resta -= len(b)
    if bit == 32:
        livelli = []
        for salto in onda.PASSI_PICCHI:
            fuori = array("h")
            per = [[min(1, max(-1, x)) for x in (min(s[0::2]), max(s[0::2]), min(s[1::2]), max(s[1::2]))]
                   for q in (m, piano) for s in (q[k * 2:(k + salto) * 2] for k in range(0, 2 * FS, salto))]
            meta = len(per) // 2
            for p in range(-(-n // salto)):
                pos = p * salto
                g, k = pos // (2 * FS), min(meta - 1, pos % (2 * FS) // salto)
                fuori.extend(round(x * 32767) for x in per[k + (meta if g % 30 >= 27 else 0)])
            livelli.append((salto, fuori.tobytes()))
        onda.scrivi_picchi(percorsi.file_picchi(dest), FS, 2, n, livelli)
    return dest


ANALISI = {"v": 1, "lufs": -18.2, "lra": 7.1, "picco_db": -0.1, "picco_vero_db": 0.3, "rms_db": -20.4, "cresta_db": 20.3, "correlazione": 0.72,
           "clipping": {"campioni": 812, "tratti": 95, "gravita": "lieve", "secondi": [12.3]}, "ronzio": {"presente": True, "freq": 50, "sporgenza_db": 14.2},
           "rumore": {"fondo_db": -61.0, "rapporto_db": 42.0}, "spettro": {"freq": [20, 25], "db": [-60.1, -55.0]},
           "avvisi": [{"livello": "attenzione", "testo": "95 tratti tagliati: i picchi più forti sono schiacciati"},
                      {"livello": "attenzione", "testo": "C'è un ronzio di rete a 50 Hz"}]}
DETTAGLI = {"lufs": -20.1, "picco_db": -3.2, "rms_db": -22.0, "cresta_db": 18.8, "correlazione": 0.9, "spettro": {"freq": [], "db": []}}


def esegui(lav: dict) -> dict:
    p, app = lav["parametri"], percorsi.cartella_lavoro(lav["id"])
    app.mkdir(parents=True, exist_ok=True)
    giri = 40 if lav["tipo"] == "separa" else 12

    def passi(testo: str) -> None:
        for i in range(giri):
            time.sleep(LENTO)
            archivio.lavoro_progresso(lav["id"], (i + 1) / giri, testo)
            if archivio.lavoro(lav["id"])["annulla"]:
                raise InterruptedError
    if lav["tipo"] == "analizza_sorgente":
        s = archivio.sorgente(p["sorgente_id"])
        if s["stato"] == "da_copiare":
            o = percorsi.sorgente_disco(s["percorso_origine"])
            with percorsi.scrittura_atomica(percorsi.file_originale(s["progetto_id"], s["id"], s["nome"])) as tmp:
                tmp.write_bytes(o.read_bytes())
            archivio.sorgente_copiata(s["id"], o.stat().st_size)
        passi("Misuro volume e rumore")
        durata = 800.0 if "concerto" in s["nome"].lower() else 60.0
        scrivi(percorsi.file_lavoro(s["progetto_id"], s["id"]), durata, "mix_stereo")
        archivio.sorgente_analizzata(s["id"], {"durata_s": durata, "canali": 2, "freq": 44100, "codec": "mp3"}, ANALISI)
        return {"sorgente_id": s["id"]}
    if lav["tipo"] == "trova_brani":
        passi("Cerco le pause")
        return {"proposte": [{"da": i * 190 + 12.0, "a": i * 190 + 180.0, "durata_s": 168.0, "tipo": ("brano", "brano", "parlato", "spezzone")[i % 4], "fiducia": 0.9 - i * 0.1,
                              "lufs": -17.5, "perche": "Tre secondi di silenzio prima e applausi dopo."} for i in range(4)], "curva": {"passo_s": 1.0, "db": [-20.0] * 60}}
    if lav["tipo"] == "crea_brano":
        passi("Ritaglio")
        r = p["ritagli"]
        durata = min((x["a"] or 60.0) - x["da"] for x in r)
        with archivio.transazione():
            t = archivio.brano_pronto(p["brano_id"], [{"file": scrivi(app / f"{i}.wav", durata, x["ruolo"]), "nome": x["nome"] or schema.RUOLI[x["ruolo"]]["nome"], "ruolo": x["ruolo"],
                                                       "origine": "ritaglio", "sorgente_id": x["sorgente_id"], "dettagli": DETTAGLI} for i, x in enumerate(r)], durata)
            fuori = {"brano_id": p["brano_id"], "tracce": [x["id"] for x in t]}
            archivio.lavoro_chiudi(lav["id"], "fatto", fuori)
        return fuori
    if lav["tipo"] == "converti":
        passi("Converto")
        s, est = archivio.sorgente(p["sorgente_id"]), {"wav16": "wav", "wav24": "wav", "wav32f": "wav"}.get(p["formato"], p["formato"])
        f = app / f"uscita.{est}"
        f.write_bytes(b"finto" * 1000)
        archivio.convertito(lav["id"], f)
        return {"sorgente_id": s["id"], "byte": 5000, "formato": p["formato"], "canali_ingresso": 2, "file": 1, "guadagno_db": 0.0, "nome": percorsi.nome_file(s["nome"].rsplit(".", 1)[0], est)}
    if lav["tipo"] == "disco":
        passi("Rendo i brani")
        f = app / "disco.zip"
        f.write_bytes(b"finto" * 1000)
        archivio.convertito(lav["id"], f)
        return {"progetto_id": p["progetto_id"], "byte": 5000, "nome": percorsi.nome_file(p["titolo"], "zip"), "file": len(p["brani"]), "durata_s": 125.0, "formato": p["formato"],
                "brani": [{"titolo": "Brano", "durata_s": 60.0, "lufs": -14.0, "guadagno_db": x["guadagno_db"]} for x in p["brani"]], "avvisi": []}
    if lav["tipo"] == "dividi_canali":
        passi("Divido")
        fatti = [(scrivi(app / f"{i}.wav", 2, "voce"), n) for i, n in enumerate(("sinistra", "destra"))]
        return {"sorgente_id": p["sorgente_id"], "sorgenti": [x["id"] for x in archivio.sorgenti_dai_canali(p["sorgente_id"], fatti)]}
    if lav["tipo"] in ("separa", "pulisci", "sottrai", "dividi_stereo"):
        if lav["tipo"] == "separa" and not lav["forza"]:
            archivio.lavoro_aspetta(lav["id"], "Aspetto memoria libera")
            while not archivio.lavoro(lav["id"])["forza"]:
                time.sleep(0.1)
                if archivio.lavoro(lav["id"])["annulla"]:
                    raise InterruptedError
            archivio.lavoro_riparte(lav["id"])
        passi("Separo")
        madre = archivio.traccia(p.get("traccia_id") or p["completo_id"])
        quali = [("Voce", "voce"), ("Batteria", "batteria"), ("Basso", "basso"), ("Altro", "altro")] if lav["tipo"] == "separa" else \
            [(f"{madre['nome']}, {x}", madre["ruolo"]) for x in ("sinistra", "destra")] if lav["tipo"] == "dividi_stereo" else [(madre["nome"] + " pulita", madre["ruolo"])]
        origine = {"separa": "separazione", "pulisci": "pulizia", "sottrai": "sottrazione", "dividi_stereo": "separazione"}[lav["tipo"]]
        nuove = archivio.tracce_aggiungi(madre["brano_id"], [{"file": scrivi(app / f"{i}.wav", madre["durata_s"], r), "nome": n, "ruolo": r, "origine": origine, "madre_id": madre["id"],
                                                              "dettagli": DETTAGLI} for i, (n, r) in enumerate(quali)])
        return {"brano_id": madre["brano_id"], "tracce": [x["id"] for x in nuove]}
    if lav["tipo"] == "automix":
        passi("Preparo i mix")
        ids = []
        for k, stile in enumerate(p["stili"]):
            par = copy.deepcopy(schema.predefiniti(archivio.ruoli(p["brano_id"])))
            motivi = []
            for tid, t in par["tracce"].items():
                t["gain_db"] = -2.0 - k
                t["hpf"]["attivo"] = True
                motivi.append({"traccia": int(tid), "cosa": "Taglia bassi", "campo": f"tracce.{tid}.hpf.freq", "valore": t["hpf"]["freq"], "unita": "Hz",
                               "perche": "Sotto questa frequenza c'è solo rimbombo del palco.", "misura": {"nome": "energia sotto 80 Hz", "valore": -18.3, "unita": "dB"}})
            motivi.append({"traccia": "master", "cosa": "Volume finale", "campo": "master.lufs", "valore": -14.0, "unita": "LUFS", "perche": "È il livello a cui suonano le piattaforme di ascolto.", "misura": None})
            v = archivio.versione_crea(p["brano_id"], par, stile.capitalize(), "auto", motivi=motivi, stile=stile, lavoro_id=lav["id"])
            ids.append(v["id"])
        return {"brano_id": p["brano_id"], "versioni": ids}
    v = archivio.versione(p["versione_id"])
    passi("Scrivo il file")
    b = archivio.brano(v["brano_id"])
    # volumi diversi apposta: il confronto deve pareggiarli
    file = scrivi(app / "resa.wav", b["durata_s"], b["tracce"][0]["ruolo"], (0.9, 0.35, 0.6)[v["id"] % 3], 24)
    r = archivio.resa_aggiungi(v["id"], file, p.get("formato", "wav24"), b["durata_s"], {"lufs": -14.0, "lra": 6.0, "picco_vero_db": -1.0, "picco_db": -1.2, "cresta_db": 12.0, "correlazione": 0.8,
                               "guadagno_db": 3.0, "riduzione_limiter_db": 1.1, "riduzioni": {}, "avvisi": []}, lav["tipo"] == "rendi")
    return {"resa_id": r["id"]}


def operaio() -> None:
    while True:
        archivio.battito("operaio")
        lav = archivio.lavoro_prendi()
        if not lav:
            time.sleep(0.1)
            continue
        try:
            fuori = esegui(lav)
            archivio.lavoro_chiudi(lav["id"], "fatto", fuori)
        except InterruptedError:
            archivio.lavoro_chiudi(lav["id"], "annullato")
        except Exception as e:
            print("operaio finto:", type(e).__name__, e, flush=True)
            archivio.lavoro_chiudi(lav["id"], "errore", errore="Il lavoro di prova non è riuscito")
        finally:
            percorsi.togli_cartella(percorsi.cartella_lavoro(lav["id"]))


def semina() -> None:
    """Un gruppo inventato: concerto lungo, multitraccia, riferimento, un brano pronto con quattro tracce."""
    for n in ("Live 2019/Concerto in piazza.wav", "Live 2019/Bis.wav", "Prove/Prova del martedì.wav", "Master in studio.wav"):
        (RADICE / "sorgenti" / n).write_bytes(onda.testata_wav(2, FS, 16, False, 4800) + bytes(4800))
    p = archivio.progetto_crea("Gruppo di prova", "Registrazioni inventate per le prove")
    s = [archivio.sorgente_da_disco(p["id"], n) for n in ("Live 2019/Concerto in piazza.wav", "Live 2019/Bis.wav", "Master in studio.wav")]
    while archivio.lavori(aperti=True):
        time.sleep(0.1)
    archivio.sorgente_modifica(s[2]["id"], {"riferimento": True})
    archivio.brano_crea(p["id"], "Strada di polvere", [{"sorgente_id": s[1]["id"], "ruolo": r, "nome": n} for n, r in (("Voce", "voce"), ("Batteria", "batteria"), ("Basso", "basso"), ("Chitarra", "chitarra"))], False)
    archivio.brano_crea(p["id"], "Bis dal vivo", [{"sorgente_id": s[1]["id"], "ruolo": "mix_stereo"}])
    while archivio.lavori(aperti=True):
        time.sleep(0.1)


if __name__ == "__main__":
    import uvicorn

    archivio.prepara()
    threading.Thread(target=operaio, daemon=True).start()
    semina()
    from pannello.app import app
    print("PRONTO", flush=True)
    uvicorn.run(app, host="0.0.0.0", port=8000, log_level="warning", server_header=False)
