"""Il ponte vero sopra una scheda finta, e il suo lato nel pannello."""
import importlib.util
import math
import os
import struct
import sys
import threading
import time
from pathlib import Path

import pytest

RADICE = Path(__file__).resolve().parents[1]


@pytest.fixture
def p(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(RADICE / "tests" / "ponte_finto"))
    monkeypatch.setenv("PONTE_REGISTRAZIONI", str(tmp_path / "reg"))
    sys.modules.pop("sounddevice", None)
    spec = importlib.util.spec_from_file_location("ponte_vero", RADICE / "ponte" / "ponte.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    m.MODI = {"ASIO": 0, "Windows WASAPI": 1}
    yield m
    sys.modules.pop("sounddevice", None)


def campioni(f):
    from comune.onda import info_wav
    i, d = info_wav(f), f.read_bytes()
    d = d[i.inizio:i.inizio + i.campioni * i.canali * 3]
    v = [int.from_bytes(d[k:k + 3], "little", signed=True) / 8388607 for k in range(0, len(d), 3)]
    return i, [v[c::i.canali] for c in range(i.canali)]


def presa(p, tmp_path, base=None, secondi=0.6, **c):
    f = tmp_path / "presa.wav"
    x = p.Presa({"scheda": 0, "freq": 48000, "canali": [1], **c}, p.schede(), base, f)
    time.sleep(secondi)
    livelli = x.prendi_livelli()
    x.ferma()
    return x, f, livelli


def test_elenco(p):
    s = p.schede()
    assert [x["nome"] for x in s] == ["Scheda finta 8", "Cuffie finte", "Microfono finto"]      # ASIO prima, MME fuori
    assert s[2]["freq"] == [44100, 48000] and 96000 in s[0]["freq"]


def test_linux_solo_schede_vere(p, monkeypatch):
    monkeypatch.setattr(p, "MODI", {"ALSA": 1})
    monkeypatch.setattr(p.sd, "query_hostapis", lambda: [{"name": "ALSA"}])
    nomi = ("USB Audio: - (hw:2,0)", "default", "pulse", "pipewire", "jack")
    monkeypatch.setattr(p.sd, "query_devices", lambda: [{"name": n, "hostapi": 0, "max_input_channels": 8, "max_output_channels": 2, "default_samplerate": 48000.0} for n in nomi])
    assert [s["nome"] for s in p.schede()] == [nomi[0]]


def test_linux_zittisce_il_colpo_di_accensione(p, tmp_path):
    s = {**p.schede()[0], "modo": "ALSA"}
    f = tmp_path / "presa.wav"
    x = p.Presa({"scheda": s["id"], "freq": 48000, "canali": [3, 7]}, [s], None, f)
    time.sleep(0.6)
    x.ferma()
    i, v = campioni(f)
    assert i.campioni == x.campioni > 9600                  # zittito, non tagliato
    for c, y in zip((3, 7), v):
        assert not any(y[:4800])
        assert max(abs(a - 0.1 * c * math.sin(2 * math.pi * 100 * c * k / 48000)) for k, a in enumerate(y[4800:7000], 4800)) < 1e-5


@pytest.mark.parametrize("scheda,canali", [(0, [3, 7]), (0, [1, 2, 3, 4, 5, 6, 7, 8]), (1, [2])])
def test_ingressi_giusti(p, tmp_path, scheda, canali):
    x, f, livelli = presa(p, tmp_path, scheda=scheda, canali=canali)
    i, v = campioni(f)
    assert (i.canali, i.freq, i.bit) == (len(canali), 48000, 24) and i.campioni == x.campioni > 9600 and not x.persi
    for c, y, l in zip(canali, v, livelli):
        atteso = [0.1 * c * math.sin(2 * math.pi * 100 * c * k / 48000) for k in range(2000)]
        muti = 960 if scheda == 1 else 0                # WASAPI: i primi 20 ms sono sporchi, si azzerano
        assert not any(y[:muti]) and max(abs(a - b) for a, b in zip(y[muti:], atteso[muti:])) < 1e-5
        assert abs(l - 0.1 * c) < 0.002


def test_base_e_ritardo_tolto(p, tmp_path):
    import sounddevice as sd
    b = tmp_path / "base.wav"
    w = p.Wav24(b, 2, 48000)
    suono = b"".join(struct.pack("<i", k * 50)[:3] * 2 for k in range(9600))
    w.scrivi(suono)
    w.chiudi()
    x, f, _ = presa(p, tmp_path, p.Base(b), uscita=0, freq=44100)
    assert x.ritardo == 480 and x.freq == 48000 and x.fine_base
    _, (y,) = campioni(f)
    assert max(abs(a - 0.1 * math.sin(2 * math.pi * 100 * (k + 480) / 48000)) for k, a in enumerate(y[:2000])) < 1e-5
    assert bytes(sd.SUONATO[:len(suono)]) == suono and not any(sd.SUONATO[len(suono):])


def test_scheda_troppo_veloce(p, tmp_path, monkeypatch):
    import sounddevice as sd
    monkeypatch.setattr(sd, "FRETTA", 1.5)
    x, _, _ = presa(p, tmp_path, secondi=4, scheda=1)
    assert "velocità sbagliata" in x.guasto and x.sbagliata
    monkeypatch.setattr(sd, "FRETTA", 1.0)
    x, _, _ = presa(p, tmp_path, secondi=4, scheda=1)
    assert x.guasto is None and abs(x.campioni / 48000 - 4) < 0.2


def test_oltre_quattro_giga(p, tmp_path):
    f = tmp_path / "g.wav"
    w = p.Wav24(f, 2, 48000)
    w.f.truncate(80 + 6 * 800_000_000)
    w.byte = 6 * 800_000_000
    w.chiudi()
    from comune.onda import info_wav
    i = info_wav(f)
    assert i.campioni == 800_000_000 and i.canali == 2


def test_testata_riparata_dopo_una_caduta(p, tmp_path):
    from comune.onda import info_wav
    f, copia = tmp_path / "a.wav", tmp_path / "caduta.wav"
    w = p.Wav24(f, 2, 48000)
    for _ in range(127):
        w.scrivi(bytes(6 * 4800))                       # 12,7 s, e poi va via la corrente
    w.f.flush()
    copia.write_bytes(f.read_bytes() + b"\1\2\3\4")      # con un campione a metà
    w.chiudi()
    assert info_wav(copia).campioni == 480_000           # al sicuro fino a 10 s
    assert p.ripara(copia) and info_wav(copia).campioni == 609_600
    assert not p.ripara(copia) and not p.ripara(f)
    d = p.testata24(1, 48000, 3000)
    copia.write_bytes(d)
    os.truncate(copia, 80 + 3 * 1_600_000_000)          # oltre 4 GB: diventa RF64
    assert p.ripara(copia) and info_wav(copia).campioni == 1_600_000_000 and not p.ripara(copia)


def test_blocchi_buttati_restano_zeri(p, tmp_path):
    import queue
    f = tmp_path / "presa.wav"
    x = p.Presa({"scheda": 0, "freq": 48000, "canali": [1]}, p.schede(), None, f)
    metti, giri = x.fila.put_nowait, []

    def pieno(v):
        giri.append(1)
        if 10 <= len(giri) < 20:
            raise queue.Full
        metti(v)
    x.fila.put_nowait = pieno
    time.sleep(0.6)
    x.ferma()
    _, (y,) = campioni(f)
    assert len(y) == x.contati == x.campioni and x.persi == 1
    k = round(x.buchi[0] * 48000)
    assert not any(y[k:k + 4800]) and any(y[k + 4801:k + 4900])
    atteso = [0.1 * math.sin(2 * math.pi * 100 * i / 48000) for i in range(len(y))]
    assert max(abs(a - b) for i, (a, b) in enumerate(zip(y, atteso)) if not k <= i < k + 4800) < 1e-5


def test_buco_in_cuffia_non_sposta_il_mix(p, tmp_path, monkeypatch):
    import sounddevice as sd
    b = tmp_path / "base.wav"
    w = p.Wav24(b, 2, 48000)
    suono = b"".join(struct.pack("<i", k * 50 + 1)[:3] * 2 for k in range(96000))
    w.scrivi(suono)
    w.chiudi()
    riempi, leggi = p.Presa._riempi, p.Presa._leggi_base
    monkeypatch.setattr(p.Presa, "_riempi", lambda s, n: riempi(s, 1))

    def disco_lento(s):
        time.sleep(0.4)
        leggi(s)
    monkeypatch.setattr(p.Presa, "_leggi_base", disco_lento)
    x, _, _ = presa(p, tmp_path, p.Base(b), uscita=0, secondi=1)
    n, muto = len(sd.SUONATO), 4096 * 6
    assert not any(sd.SUONATO[muto:muto + 6 * 4800])
    assert bytes(sd.SUONATO[:muto]) == suono[:muto] and bytes(sd.SUONATO[n - 6 * 9600:n]) == suono[n - 6 * 9600:n]
    assert x.buchi_mix == 1 and x.persi == 0


def test_errori_chiari(p, tmp_path):
    for c in ({"scheda": 9}, {"canali": [9]}, {"canali": []}):
        with pytest.raises(p.Guasto):
            presa(p, tmp_path, **c)
    with pytest.raises(p.Guasto, match="192000"):
        presa(p, tmp_path, freq=192000)
    (tmp_path / "x").write_bytes(b"niente")
    with pytest.raises(p.Guasto):
        p.Base(tmp_path / "x")
    for via in ("http://example.org", "https://127.0.0.1", "file:///x"):
        with pytest.raises(SystemExit):
            p.Studio(via)


# ------------------------------------------------------------------------------ col pannello
@pytest.fixture
def servizio(studio, monkeypatch):
    import socket

    import uvicorn
    from pannello import ponte as lato
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    porta = s.getsockname()[1]
    monkeypatch.setenv("MIXAGGIO_OSPITI", f"127.0.0.1:{porta}")
    import pannello
    vecchia = sys.modules.pop("pannello.app", None)
    from pannello.app import app
    monkeypatch.setattr(lato, "_stato", None)
    monkeypatch.setattr(lato, "_comando", None)
    u = uvicorn.Server(uvicorn.Config(app, log_level="warning", timeout_graceful_shutdown=1))
    filo = threading.Thread(target=u.run, kwargs={"sockets": [s]}, daemon=True)
    filo.start()
    while not u.started:
        time.sleep(0.02)
    yield porta
    u.should_exit = True
    filo.join(10)
    sys.modules.pop("pannello.app")                 # le altre prove vogliono la loro, con gli indirizzi di serie
    if vecchia:
        sys.modules["pannello.app"] = pannello.app = vecchia


def gira(ponte, secondi):
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        time.sleep(ponte.giro())


def test_giro_completo(p, servizio, monkeypatch):
    from comune import archivio
    from comune.errori import Conflitto, ErroreSchema
    from pannello import accesso
    from pannello import ponte as lato
    pid = archivio.progetto_crea("Prove", "")["id"]
    ordine = {"azione": "registra", "scheda": 0, "freq": 48000, "canali": [2, 5], "progetto_id": pid, "nome": "Sala prove"}
    with pytest.raises(Conflitto):
        lato.comanda(ordine)                                # ponte spento
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    b.giro()
    assert lato.leggi()["vivo"] and len(lato.leggi()["stato"]["schede"]) == 3
    lato.comanda(ordine)
    gira(b, 0.8)
    s = lato.leggi()["stato"]
    assert s["presa"]["registra"] and s["presa"]["canali"] == [2, 5] and abs(s["presa"]["livelli"][1] - 0.5) < 0.01
    lato.comanda({"azione": "ferma"})
    gira(b, 1.5)
    s = lato.leggi()["stato"]
    assert s["presa"] is None and s["errore"] is None and s["ferme"] == [] and not list(p.REGISTRAZIONI.glob("*.wav"))
    (x,) = archivio.sorgenti(pid)
    assert x["nome"] == "Sala prove.wav"
    for male in ({"azione": "spegni"}, {**ordine, "canali": []}, {**ordine, "canali": [1, 1]}, {**ordine, "canali": [True]}, {**ordine, "nome": "../x"}, {**ordine, "nome": ""}, {**ordine, "altro": 1}):
        with pytest.raises(ErroreSchema):
            lato.comanda(male)
    monkeypatch.setattr(accesso, "DA_INTERNET", True)
    assert lato.leggi() == {"casa": False, "vivo": False}
    for f in (lambda: lato.comanda({"azione": "prova", "scheda": 0, "freq": 48000, "canali": [1]}), lambda: lato.battito({"schede": []})):
        with pytest.raises(Conflitto):
            f()


def test_presa_guasta_si_riconosce(p, servizio, monkeypatch):
    import sounddevice as sd
    from comune import archivio
    monkeypatch.setattr(sd, "FRETTA", 1.5)
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    b.esegui({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": pid, "nome": "Presa"})
    gira(b, 5)
    assert b.presa is None and "velocità sbagliata" in b.errore
    assert [x["nome"] for x in archivio.sorgenti(pid)] == ["Presa (velocità sbagliata).wav"]


def test_invio_caduto_non_perde_niente(p, servizio):
    from comune import archivio
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    buono, b.studio = b.studio, p.Studio("http://127.0.0.1:9")
    b.esegui({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": pid, "nome": "Caduta"})
    time.sleep(0.4)
    b.esegui({"azione": "ferma"})
    for _ in range(50):
        if b.invio["frazione"] == 1:
            break
        time.sleep(0.1)
    assert "resta sul computer" in b.errore and len(list(p.REGISTRAZIONI.glob("*.wav"))) == 1
    b.studio = buono
    b.esegui({"azione": "rimanda"})
    for _ in range(50):
        if archivio.sorgenti(pid):
            break
        time.sleep(0.1)
    time.sleep(0.2)
    assert archivio.sorgenti(pid)[0]["nome"] == "Caduta.wav" and not list(p.REGISTRAZIONI.glob("*.wav"))


def test_una_rifiutata_non_ferma_le_altre(p, servizio, monkeypatch):
    from comune import archivio
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    manda = b.studio.manda

    def scegli(f, progetto, nome, passo):
        if nome.startswith("Enorme"):
            raise p.Guasto("troppo grande")
        return manda(f, progetto, nome, passo)
    monkeypatch.setattr(b.studio, "manda", scegli)
    for i, nome in enumerate(("Enorme", "Piccola")):
        f = p.REGISTRAZIONI / f"{i}.wav"
        w = p.Wav24(f, 1, 48000)
        w.scrivi(b"\0\0\0" * 48000)
        w.chiudi()
        b._scheda(f, {"progetto_id": pid, "nome": nome})
    b._manda()
    assert [x["nome"] for x in archivio.sorgenti(pid)] == ["Piccola.wav"]
    assert "Enorme" in b.errore and [f.name for f in p.REGISTRAZIONI.glob("*.wav")] == ["0.wav"]


def test_disco_quasi_pieno_ferma_e_salva(p, servizio, monkeypatch):
    from comune import archivio
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    assert b.stato()["libero"] > 0
    ordine = {"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": pid, "nome": "Piena"}
    monkeypatch.setattr(p, "SPAZIO_S", 0.3)
    b.esegui(ordine)
    monkeypatch.setattr(p, "libero", lambda: 0)
    gira(b, 1.5)
    assert b.presa is None and "disco quasi pieno" in b.errore
    assert [x["nome"] for x in archivio.sorgenti(pid)] == ["Piena.wav"]
    with pytest.raises(p.Guasto, match="disco quasi pieno"):
        b.esegui(ordine)


def test_disco_che_non_scrive_non_blocca_la_chiusura(p, servizio, monkeypatch):
    from comune import archivio
    from comune.onda import info_wav
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    b.esegui({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": pid, "nome": "Rotta"})
    time.sleep(0.4)

    def rotto(*a):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(b.presa.wav, "testata", rotto)
    b.presa.wav.f.flush()
    monkeypatch.setattr(b.presa.wav, "scrivi", rotto)
    arrivati, manda = [], b.studio.manda
    monkeypatch.setattr(b.studio, "manda", lambda f, *a: (arrivati.append(info_wav(f).campioni), manda(f, *a)))
    gira(b, 1.5)
    assert b.presa is None and "il disco non scrive" in b.errore
    assert arrivati and arrivati[0] >= 9600 and [x["nome"] for x in archivio.sorgenti(pid)] == ["Rotta.wav"]     # testata rifatta prima dell'invio


def test_buchi_segnati_accanto_e_nello_stato(p, servizio, monkeypatch):
    import json

    import sounddevice as sd
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    monkeypatch.setattr(b, "manda_ferme", lambda: None)
    b.esegui({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": 1, "nome": "Bucata"})
    time.sleep(0.3)
    monkeypatch.setattr(sd._Stato, "input_overflow", True)
    time.sleep(0.8)
    b.esegui({"azione": "ferma"})
    u = b.stato()["ultima"]
    assert u["nome"] == "Bucata" and u["persi"] > 50 == len(u["buchi"]) and 0.2 < u["buchi"][0] < 0.5
    (j,) = p.REGISTRAZIONI.glob("*.json")
    assert json.loads(j.read_text("utf-8")) == {"progetto_id": 1, **u}


def test_motivo_della_fermata_resta(p, servizio, monkeypatch):
    """Fermata da sola e poi rifiutata: si leggono tutti e due i motivi."""
    from comune import archivio
    from pannello import ponte
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    pid = archivio.progetto_crea("Prove", "")["id"]
    f = p.REGISTRAZIONI / "x.wav"
    w = p.Wav24(f, 1, 48000)
    w.scrivi(b"\0\0\0" * 48000)
    w.chiudi()
    b._scheda(f, {"progetto_id": pid, "nome": "Presa"})
    monkeypatch.setattr(b.studio, "manda", lambda *_: (_ for _ in ()).throw(p.Guasto("non c'è spazio")))
    b.errore = "disco quasi pieno"
    b._manda()
    assert "disco quasi pieno" in b.errore and "non c'è spazio" in b.errore and f.exists()
    assert ponte.leggi()["libero_studio"] >= 0


def test_scheda_staccata_si_vede(p, servizio, monkeypatch):
    from comune import archivio
    from pannello import ponte as lato
    pid = archivio.progetto_crea("Prove", "")["id"]
    monkeypatch.setattr(p, "MUTA_S", 0.5)
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    b.giro()
    lato.comanda({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [2], "progetto_id": pid, "nome": "Staccata"})
    gira(b, 0.8)
    assert b.presa and not b.errore
    b.presa.flusso.callback = b.presa._giro = lambda *a: None          # da qui la scheda tace
    b.presa.visto = time.monotonic() - 1
    b.presa.flusso.stop()
    gira(b, 1.5)
    assert b.presa is None and "staccata" in b.errore and len(archivio.sorgenti(pid)) == 1


def test_mac_solo_la_frequenza_della_scheda(p, tmp_path, monkeypatch):
    s = {"id": 0, "nome": "X", "modo": "Core Audio", "ingressi": 2, "uscite": 2, "freq": [44100], "freq_propria": 44100}
    with pytest.raises(p.Guasto, match="sta a 44100 Hz"):
        p.Presa({"scheda": 0, "canali": [1], "freq": 48000}, [s], None, tmp_path / "x.wav")


def test_vuoti_detti_dal_driver(p, tmp_path, monkeypatch):
    import sounddevice as sd
    monkeypatch.setattr(sd._Stato, "input_underflow", True)
    monkeypatch.setattr(sd._Stato, "output_underflow", True)
    x, _, _ = presa(p, tmp_path, secondi=1)
    assert x.persi and x.buchi_mix and min(x.buchi) >= 0.4          # quelli dell'avvio non contano


def test_presa_finita_durante_un_invio_parte_anche_lei(p, servizio):
    from comune import archivio
    pid = archivio.progetto_crea("Prove", "")["id"]
    b = p.Ponte(p.Studio(f"http://127.0.0.1:{servizio}"))
    vero, via = b.studio.manda, threading.Event()
    b.studio.manda = lambda *a: (via.wait(10), vero(*a))
    for nome in ("Prima", "Seconda"):
        b.esegui({"azione": "registra", "scheda": 0, "freq": 48000, "canali": [1], "progetto_id": pid, "nome": nome})
        time.sleep(1.1)                         # il nome del file ha i secondi
        b.esegui({"azione": "ferma"})
    via.set()
    fine = time.monotonic() + 10
    while b.invio["frazione"] < 1 and time.monotonic() < fine:
        time.sleep(0.05)
    assert sorted(x["nome"] for x in archivio.sorgenti(pid)) == ["Prima.wav", "Seconda.wav"] and not list(p.REGISTRAZIONI.glob("*.wav"))


@pytest.mark.parametrize("errore", [KeyboardInterrupt, "occupata"])
def test_apertura_interrotta_non_lascia_niente(p, tmp_path, monkeypatch, errore):
    import sounddevice as sd
    e = sd.PortAudioError("Device unavailable") if errore == "occupata" else errore()

    vero = sd.RawInputStream.start

    def rompi(self):
        vero(self)
        raise e
    monkeypatch.setattr(sd.RawInputStream, "start", rompi)
    prima = threading.active_count()
    with pytest.raises(p.Guasto if errore == "occupata" else KeyboardInterrupt):
        presa(p, tmp_path)
    assert threading.active_count() == prima and not (tmp_path / "presa.wav").exists()


def test_comando_vecchio_e_prova_dimenticata(p, servizio, monkeypatch):
    from pannello import ponte as lato
    prova = {"azione": "prova", "scheda": 0, "freq": 48000, "canali": [1]}
    lato.battito({"schede": [], "fatto": 0})
    lato.comanda(prova)
    monkeypatch.setattr(lato, "_visto", time.monotonic() - 8)              # solo lento: il comando vale ancora
    assert lato.battito({"schede": [], "fatto": 0})["comando"]["azione"] == "prova"
    monkeypatch.setattr(lato, "_chiesto", time.monotonic() - 3600)
    monkeypatch.setattr(lato, "_visto", time.monotonic() - 3600)            # spento prima di eseguirlo, riacceso un'ora dopo
    assert lato.battito({"schede": [], "fatto": 0})["comando"] is None
    accesa = {"schede": [], "fatto": 0, "presa": {"registra": False}}
    lato.leggi()
    assert lato.battito(accesa)["comando"] is None
    monkeypatch.setattr(lato, "_letto", time.monotonic() - lato.SOLA_S - 1)
    assert lato.battito({**accesa, "presa": {"registra": True}})["comando"] is None        # una registrazione non si ferma mai da sola
    c = lato.battito(accesa)["comando"]
    assert c["azione"] == "ferma" and lato.battito({"schede": [], "fatto": c["id"]})["comando"] is None
