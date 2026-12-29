"""motore/operaio.py: ogni tipo di lavoro dall'archivio al file, e la vita del ciclo (annullo, spegnimento, cadute)."""
import os
import signal
import subprocess
import sys
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
import soundfile as sf

from comune import archivio, onda, percorsi, schema
from comune.errori import Annullato, ErroreLavoro
from motore import io_audio as io
from motore import operaio, separa

from test_separa import strumenti, voce

FS = io.FS
RADICE = Path(__file__).resolve().parent.parent


def fai(tipo, parametri=None):
    """Mette in coda (o prende quello già in coda) ed esegue come farebbe il ciclo. Torna il lavoro finito."""
    lav = archivio.lavoro_accoda(tipo, parametri) if parametri is not None else None
    preso = archivio.lavoro_prendi()
    assert preso["tipo"] == tipo and (lav is None or preso["id"] == lav["id"])
    operaio._svolgi(preso)
    assert not list((percorsi.AUDIO / "_lavori").iterdir())
    return archivio.lavoro(preso["id"])


def importa(nome="live.wav", x=None, progetto=None):
    x = strumenti(12) + voce(12) if x is None else x
    sf.write(percorsi.SORGENTI / nome, x, FS, subtype="PCM_24")
    p = progetto or archivio.progetto_crea("Prova")["id"]
    s = archivio.sorgente_da_disco(p, nome)
    lav = fai("analizza_sorgente")
    assert lav["stato"] == "fatto", lav["errore"]
    return p, s["id"]


def brano(tracce, secondi=12.0):
    """Un brano pronto con queste tracce {nome: (ruolo, audio)}, senza passare da motore.brani."""
    p, s = importa()
    b = archivio.brano_crea(p, "Canzone", [{"sorgente_id": s, "ruolo": "mix_stereo"}])
    lav = archivio.lavoro_prendi()
    nuove = []
    for i, (nome, (ruolo, x)) in enumerate(tracce.items()):
        f = percorsi.cartella_lavoro(lav["id"]) / f"{i}.wav"
        io.scrivi(f, x)
        io.picchi(f)
        nuove.append({"file": f, "nome": nome, "ruolo": ruolo, "origine": "ritaglio", "sorgente_id": s})
    archivio.brano_pronto(b["id"], nuove, secondi)
    archivio.lavoro_chiudi(lav["id"], "fatto")
    percorsi.togli_cartella(percorsi.cartella_lavoro(lav["id"]))
    return archivio.brano(b["id"])


# ------------------------------------------------------------------------------ i lavori, uno per uno
def test_analizza_sorgente(studio):
    _, sid = importa()
    s = archivio.sorgente(sid)
    assert s["stato"] == "pronta" and abs(s["durata_s"] - 12) < 0.01 and s["canali"] == 2 and s["codec"] == "pcm_s24le"
    assert s["analisi"]["v"] == 1 and s["analisi"]["lufs"] < 0
    f = archivio.sorgente_file(sid)
    assert onda.info_wav(f).decimale and onda.leggi_picchi(percorsi.file_picchi(f))["durata_s"] == s["durata_s"]
    originale = archivio.sorgente_file(sid, lavoro=False)
    assert originale.read_bytes() == (percorsi.SORGENTI / "live.wav").read_bytes()
    # rifarla non ricopia e non rompe niente
    assert fai("analizza_sorgente", {"sorgente_id": sid})["stato"] == "fatto"


def test_analizza_sorgente_guasti(studio, monkeypatch):
    p = archivio.progetto_crea("Prova")["id"]
    (percorsi.SORGENTI / "rotto.mp3").write_bytes(b"niente" * 1000)
    s = archivio.sorgente_da_disco(p, "rotto.mp3")
    lav = fai("analizza_sorgente")
    assert lav["stato"] == "errore" and "non si legge" in lav["errore"] and archivio.sorgente(s["id"])["stato"] == "errore"
    # disco scollegato: si può ritentare dopo
    s = archivio.sorgente_da_disco(p, "rotto.mp3")
    (percorsi.SORGENTI / "rotto.mp3").unlink()
    lav = fai("analizza_sorgente")
    assert "non è collegato" in lav["errore"] and archivio.sorgente(s["id"])["stato"] == "da_copiare"
    # disco pieno
    sf.write(percorsi.SORGENTI / "a.wav", strumenti(1), FS)
    archivio.sorgente_da_disco(p, "a.wav")
    monkeypatch.setattr(io.shutil, "disk_usage", lambda _p: type("D", (), {"free": 1000})())
    assert "spazio" in fai("analizza_sorgente")["errore"]


def test_pulisci_e_sottrai(studio):
    s, v = strumenti(12), voce(12)
    b = brano({"Completo": ("mix_stereo", s + v), "Base": ("mix_stereo", s), "Altra": ("mix_stereo", strumenti(12, seme=8))})
    completo, base, altra = (t["id"] for t in b["tracce"])
    lav = fai("pulisci", {"traccia_id": completo, "clic": True, "rumore": {"attivo": True}})
    assert lav["stato"] == "fatto", lav["errore"]
    t = archivio.traccia(lav["risultato"]["tracce"][0])
    assert (t["nome"], t["ruolo"], t["origine"], t["madre_id"]) == ("Completo (pulita)", "mix_stereo", "pulizia", completo)
    assert [x["cosa"] for x in t["dettagli"]["pulizia"]["passi"]] == ["clic", "rumore"] and t["dettagli"]["lufs"] < 0
    lav = fai("sottrai", {"completo_id": completo, "strumentale_id": base})
    assert lav["stato"] == "fatto", lav["errore"]
    t = archivio.traccia(lav["risultato"]["tracce"][0])
    assert t["ruolo"] == "voce" and t["madre_id"] == completo and t["dettagli"]["sottrazione"]["credibile"]
    y = io.leggi(archivio.traccia_file(t["id"]))
    assert np.sqrt(np.mean((y - v) ** 2)) < 0.03 * np.sqrt(np.mean(s ** 2))
    # un'altra esecuzione: il file c'è, ma non prende il posto della traccia
    t = archivio.traccia(fai("sottrai", {"completo_id": completo, "strumentale_id": altra})["risultato"]["tracce"][0])
    assert not t["dettagli"]["sottrazione"]["credibile"] and t["madre_id"] is None and t["nome"].startswith("Differenza non riuscita")


def test_separa_con_semaforo(studio, tmp_path, monkeypatch):
    """Aspetta, lo dice, si annulla o parte comunque. Demucs è finto: quello vero sta in test_separa."""
    b = brano({"Live": ("mix_stereo", strumenti(4))}, 4.0)
    finto = tmp_path / "sem"
    finto.mkdir()
    (finto / "semaforo.py").write_text('''
import contextlib
RISERVA_RAM_MB, LIBERA, stato = 8192, 4000, []
class Segno:
    def __init__(self, dove, nome): stato.append("su " + dove)
    def togli(self): stato.append("giu")
def ram_libera_mb(): return LIBERA
@contextlib.contextmanager
def gpu(nome, serve_mb, attesa_max=None, dice=print, ram_mb=0):
    if LIBERA - ram_mb < RISERVA_RAM_MB: raise TimeoutError
    s = Segno("uso", nome)
    try: yield
    finally: s.togli()
''')
    monkeypatch.setattr(operaio, "SEMAFORO", str(finto))
    monkeypatch.setattr(operaio, "ATTESA_SEMAFORO_S", 0.05)
    sys.modules.pop("semaforo", None)

    def parti_finte(file, cartella, parti, qualita, *, avanza):
        assert archivio.lavoro(archivio.lavori(aperti=True)[0]["id"])["stato"] == "in_corso"
        fuori = []
        for i, r in enumerate(("batteria", "voce")):
            io.scrivi(cartella / f"{i}.wav", io.leggi(file) / 2)
            fuori.append({"file": cartella / f"{i}.wav", "nome": r.title(), "ruolo": r, "dettagli": {"separazione": {"modello": "m", "residuo_db": -30}}})
        return fuori
    monkeypatch.setattr(separa, "separa", parti_finte)
    visti = []
    vero = archivio.lavoro_progresso

    def guarda(quale):
        def progresso(lid, f, m=None):
            lav = archivio.lavoro(lid)
            if lav["stato"] == "in_attesa" and not visti:
                visti.append(lav["messaggio"])
                quale(lid)
            return vero(lid, f, m)
        return progresso
    tid = b["tracce"][0]["id"]
    monkeypatch.setattr(archivio, "lavoro_progresso", guarda(archivio.lavoro_annulla))
    lav = fai("separa", {"traccia_id": tid})
    assert lav["stato"] == "annullato" and "aspetto memoria libera: servono" in visti[0] and "liberi 3,9" in visti[0]
    visti.clear()
    monkeypatch.setattr(archivio, "lavoro_progresso", guarda(archivio.lavoro_parti))
    lav = fai("separa", {"traccia_id": tid})
    assert lav["stato"] == "fatto", lav["errore"]
    import semaforo
    assert semaforo.stato == ["su uso", "giu"]
    t = archivio.traccia(lav["risultato"]["tracce"][1])
    assert (t["nome"], t["ruolo"], t["origine"], t["madre_id"]) == ("Voce (da Live)", "voce", "separazione", tid)
    assert t["dettagli"]["separazione"]["residuo_db"] == -30 and t["dettagli"]["spettro"]
    semaforo.LIBERA = 20000
    visti.clear()
    assert fai("separa", {"traccia_id": tid})["stato"] == "fatto" and not visti
    sys.modules.pop("semaforo", None)


def test_rendi_ed_esporta(studio):
    b = brano({"Base": ("mix_stereo", strumenti(12)), "Voce/1: «prova»": ("voce", voce(12)), "Muta": ("altro", voce(12))})
    ids = [t["id"] for t in b["tracce"]]
    p = schema.predefiniti({t["id"]: t["ruolo"] for t in b["tracce"]})
    p["tracce"][str(ids[1])]["compressore"] |= {"attivo": True, "soglia_db": -30}
    p["tracce"][str(ids[2])]["mute"] = True
    v = archivio.versione_crea(b["id"], p, "Mia")
    lav = fai("rendi", {"versione_id": v["id"]})
    assert lav["stato"] == "fatto", lav["errore"]
    r = archivio.resa(lav["risultato"]["resa_id"])
    m = r["misure"]
    print(m)
    assert r["ascolto"] and r["formato"] == "wav24" and abs(m["lufs"] + 14) < 0.5 and m["picco_vero_db"] <= -0.9
    assert {"lufs", "lra", "picco_vero_db", "picco_db", "cresta_db", "correlazione", "guadagno_db", "riduzione_limiter_db", "riduzioni",
            "avvisi"} <= set(m) and m["riduzioni"][str(ids[1])] > 0
    assert sf.info(archivio.resa_file(r["id"])[0]).subtype == "PCM_24"
    for formato, codec in (("wav16", "pcm_s16le"), ("flac", "flac"), ("mp3", "mp3")):
        lav = fai("esporta", {"versione_id": v["id"], "formato": formato})
        assert lav["stato"] == "fatto", lav["errore"]
        f, nome = archivio.resa_file(lav["risultato"]["resa_id"])
        assert io.sonda(f)["codec"] == codec and nome.startswith("Canzone - Mia.")
    lav = fai("esporta", {"versione_id": v["id"], "formato": "tracce_zip"})
    assert lav["stato"] == "fatto", lav["errore"]
    with zipfile.ZipFile(archivio.resa_file(lav["risultato"]["resa_id"])[0]) as z:
        assert z.testzip() is None and z.namelist() == ["01 Base.wav", "02 Voce_1_ «prova».wav"]
        with z.open(z.namelist()[0]) as g:
            assert sf.info(g).subtype == "FLOAT"
    for t in p["tracce"].values():
        t["mute"] = True
    muta = archivio.versione_crea(b["id"], p, "Muta")
    assert "mute" in fai("rendi", {"versione_id": muta["id"]})["errore"]


def test_trova_e_crea_brano(studio):
    pytest.importorskip("motore.brani")
    silenzio = np.zeros((FS * 8, 2), np.float32) + 1e-4
    x = np.concatenate([silenzio, strumenti(40), silenzio, strumenti(35, seme=3), silenzio])
    p, sid = importa(x=x)
    lav = fai("trova_brani", {"sorgente_id": sid, "durata_min_s": 20, "durata_max_s": 60})
    assert lav["stato"] == "fatto", lav["errore"]
    print(lav["risultato"]["proposte"])
    assert archivio.proposte(sid) == lav["risultato"] and len(lav["risultato"]["proposte"]) == 2
    b = archivio.brano_crea(p, "Uno", [{"sorgente_id": sid, "da": 8, "a": 20, "ruolo": "mix_stereo"}])
    lav = fai("crea_brano")
    assert lav["stato"] == "fatto", lav["errore"]
    b = archivio.brano(b["id"])
    assert b["stato"] == "pronto" and abs(b["durata_s"] - 12) < 0.01 and len(b["tracce"]) == 1 and len(archivio.versioni(b["id"])) == 1
    y = io.leggi(archivio.traccia_file(b["tracce"][0]["id"]))
    assert np.sqrt(np.mean((y - x[8 * FS:20 * FS])[FS:-FS] ** 2)) < 1e-3


def test_automix(studio):
    pytest.importorskip("motore.automatico")
    b = brano({"Base": ("mix_stereo", strumenti(12)), "Voce": ("voce", voce(12))})
    _, rif = importa("disco.wav", strumenti(20, seme=5), b["progetto_id"])
    archivio.sorgente_modifica(rif, {"riferimento": True})
    lav = fai("automix", {"brano_id": b["id"], "riferimento_id": rif})
    assert lav["stato"] == "fatto", lav["errore"]
    fatte = [archivio.versione(v) for v in lav["risultato"]["versioni"]]
    assert {v["stile"] for v in fatte} == set(schema.STILI)
    assert all(v["origine"] == "auto" and v["lavoro_id"] == lav["id"] and v["motivi"] for v in fatte)
    lav = fai("rendi", {"versione_id": fatte[0]["id"]})
    assert lav["stato"] == "fatto", lav["errore"]


# ------------------------------------------------------------------------------ esiti
def test_tutto_o_niente_ed_errori(studio, monkeypatch):
    b = brano({"Live": ("mix_stereo", strumenti(4))}, 4.0)
    tid = b["tracce"][0]["id"]
    from motore import pulizia

    def solleva(e):
        def f(*a, **k):
            raise e
        monkeypatch.setattr(pulizia, "pulisci", f)
        return fai("pulisci", {"traccia_id": tid, "clic": True})
    assert solleva(ErroreLavoro("spiegato"))["errore"] == "spiegato"
    assert solleva(ValueError("/audio/p1/segreto"))["errore"] == operaio.GENERICO
    assert solleva(RuntimeError("DefaultCPUAllocator: can't allocate memory"))["errore"] == operaio.SENZA_MEMORIA
    assert "disco è pieno" in solleva(OSError(28, "No space left"))["errore"]
    assert solleva(Annullato())["stato"] == "annullato"

    def copia(ingresso, uscita, p, *, avanza):
        io.scrivi(uscita, io.leggi(ingresso))
        archivio.lavoro_annulla(archivio.lavori(aperti=True)[0]["id"])      # l'annullo arriva all'ultimo istante
        return {"passi": []}
    monkeypatch.setattr(pulizia, "pulisci", copia)
    assert fai("pulisci", {"traccia_id": tid, "clic": True})["stato"] == "annullato"
    assert len(archivio.tracce(b["id"])) == 1
    # la chiusura fallisce: le tracce appena registrate tornano indietro
    monkeypatch.setattr(pulizia, "pulisci", lambda i, u, p, *, avanza: io.scrivi(u, io.leggi(i)) or {"passi": []})
    vero = archivio.lavoro_chiudi
    monkeypatch.setattr(archivio, "lavoro_chiudi", lambda lid, stato, *a, **k: False if stato == "fatto" else vero(lid, stato, *a, **k))
    assert fai("pulisci", {"traccia_id": tid, "clic": True})["stato"] == "annullato"
    assert len(archivio.tracce(b["id"])) == 1 and len(list((percorsi.cartella_brano(b["progetto_id"], b["id"]) / "tracce").iterdir())) == 2


# ------------------------------------------------------------------------------ il ciclo vero, in processi veri
@pytest.fixture
def ciclo(studio):
    env = os.environ | {"MIXAGGIO_DATI": str(percorsi.DATI), "MIXAGGIO_AUDIO": str(percorsi.AUDIO), "MIXAGGIO_SORGENTI": str(percorsi.SORGENTI)}
    vivi = []

    def avvia():
        p = subprocess.Popen([sys.executable, "-m", "motore.operaio"], cwd=RADICE, env=env, start_new_session=True)
        vivi.append(p)
        return p
    yield avvia
    for p in vivi:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
            p.wait()


def aspetta(cosa, secondi=60):
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        if r := cosa():
            return r
        time.sleep(0.05)
    raise AssertionError(f"tempo scaduto: {archivio.lavori()}")


def figlio(p):
    """Il processo del lavoro in corso."""
    for d in Path("/proc").iterdir():
        try:
            if d.name.isdigit() and (d / "stat").read_text().rsplit(")", 1)[1].split()[1] == str(p.pid):
                return int(d.name)
        except OSError:
            continue
    return None


def test_ciclo(ciclo, studio):
    x = np.tile(strumenti(20), (30, 1))         # 10 minuti: abbastanza da fermarlo a metà
    sf.write(percorsi.SORGENTI / "lungo.flac", x, FS, subtype="PCM_16")
    pid = archivio.progetto_crea("Prova")["id"]
    lav = lambda: archivio.lavori()[0]      # noqa: E731
    in_corso = lambda: lav()["stato"] == "in_corso" and lav()["progresso"] > 0.02       # noqa: E731

    # annullo dell'utente
    s = archivio.sorgente_da_disco(pid, "lungo.flac")
    p = ciclo()
    aspetta(in_corso)
    inizio = time.monotonic()
    archivio.lavoro_annulla(lav()["id"])
    aspetta(lambda: lav()["stato"] == "annullato", 10)
    print("annullato in", time.monotonic() - inizio)
    assert archivio.battito_eta("operaio") < 20

    # il processo del lavoro viene ucciso (memoria finita): errore chiaro, il ciclo resta vivo
    archivio.lavoro_accoda("analizza_sorgente", {"sorgente_id": s["id"]})
    aspetta(in_corso)
    os.kill(figlio(p), signal.SIGKILL)
    aspetta(lambda: lav()["stato"] == "errore", 10)
    assert "memoria" in lav()["errore"] and p.poll() is None
    aspetta(lambda: not list((percorsi.AUDIO / "_lavori").iterdir()), 5)

    # spegnimento ordinato: esce presto, il lavoro torna in coda e il tentativo non si conta
    archivio.lavoro_accoda("analizza_sorgente", {"sorgente_id": s["id"]})
    aspetta(in_corso)
    inizio = time.monotonic()
    p.send_signal(signal.SIGTERM)
    assert p.wait(20) == 0
    print("spento in", time.monotonic() - inizio)
    assert lav()["stato"] == "in_coda" and lav()["tentativi"] == 0 and not list((percorsi.AUDIO / "_lavori").iterdir())

    # caduta brusca di tutto (corrente): al riavvio il lavoro riparte e finisce
    p = ciclo()
    aspetta(in_corso)
    os.killpg(p.pid, signal.SIGKILL)
    p.wait()
    assert lav()["stato"] == "in_corso"
    p = ciclo()
    aspetta(lambda: lav()["stato"] == "fatto", 90)
    assert lav()["tentativi"] == 2 and archivio.sorgente(s["id"])["stato"] == "pronta" and len(archivio.lavori()) == 3
    assert not [f for f in percorsi.AUDIO.rglob(".*") if f.is_file()]
    p.send_signal(signal.SIGTERM)
    assert p.wait(20) == 0


def test_memoria_senza_semaforo(monkeypatch):
    """Su un computer qualunque non c'è nessun semaforo: la separazione parte se c'è posto, altrimenti dice quanto manca."""
    from pathlib import Path

    from motore import operaio
    monkeypatch.setattr(operaio, "SEMAFORO", "")
    assert operaio._semaforo() is None
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: "MemTotal: 16000000 kB\nMemAvailable: 8388608 kB\n")
    assert operaio._memoria_che_manca(4096) == ""
    assert operaio._memoria_che_manca(9216) == "aspetto memoria libera: servono 9,0 GB, liberi 8,0"
    monkeypatch.setattr(Path, "read_text", lambda self, *a, **k: "boh")
    assert operaio._memoria_che_manca(9216) == ""
