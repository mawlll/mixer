"""Il pannello visto da fuori: ogni rotta, caricamenti con ripresa, Range, eventi in diretta."""
import http.client
import json
import re
import socket
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
import uvicorn
from starlette.testclient import TestClient

from comune import VERSIONE_PROGRAMMA, archivio, onda, percorsi, schema
from pannello import caricamenti, eventi
from pannello.app import app

QUI = "127.0.0.1:28484"
MB = 1024 ** 2


@pytest.fixture
def c(studio):
    with TestClient(app, base_url=f"http://{QUI}") as cliente:
        yield cliente


@pytest.fixture
def servizio(studio):
    """uvicorn vero su una porta a caso: per quello che il client di prova non imita (flussi, tagli di rete)."""
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning", timeout_graceful_shutdown=1))
    filo = threading.Thread(target=s.run, daemon=True)
    filo.start()
    fine = time.monotonic() + 10
    while not s.started and time.monotonic() < fine:
        time.sleep(0.02)
    assert s.started
    yield s.servers[0].sockets[0].getsockname()[1]
    s.should_exit = True
    filo.join(10)


def chiedi(porta, metodo, dove, corpo=None, **testate):
    h = http.client.HTTPConnection("127.0.0.1", porta, timeout=10)
    h.request(metodo, dove, corpo, {"Host": QUI, **testate})
    r = h.getresponse()
    dati = r.read()
    h.close()
    return r, dati


# ------------------------------------------------------------------------------ progetti, disco, sorgenti
def test_progetti_giro_completo(c):
    r = c.post("/api/progetti", json={"nome": "  Prove\u202e  live ", "nota": "prova"})
    assert r.status_code == 201 and r.json()["nome"] == "Prove live"
    p = r.json()["id"]
    assert c.patch(f"/api/progetti/{p}", json={"nome": "Nuovo"}).json()["nome"] == "Nuovo"
    assert c.get("/api/progetti").json()[0]["n_brani"] == 0
    tutto = c.get(f"/api/progetti/{p}").json()
    assert tutto["sorgenti"] == [] and tutto["brani"] == []
    voce = c.delete(f"/api/progetti/{p}").json()
    assert voce["tipo"] == "progetto"
    assert c.get(f"/api/progetti/{p}").status_code == 404
    assert [v["id"] for v in c.get("/api/cestino").json()] == [voce["id"]]
    assert c.post(f"/api/cestino/{voce['id']}/ripristina").json() == {"tipo": "progetto", "id": p}
    assert c.get(f"/api/progetti/{p}").status_code == 200
    assert c.get("/api/cestino").json() == []


def test_disco_e_importa(c, studio):
    (studio / "sorgenti" / "Live 2019").mkdir()
    (studio / "sorgenti" / "Live 2019" / "sera è.wav").write_bytes(b"x" * 10)
    (studio / "sorgenti" / "Live 2019" / "foto.jpg").write_bytes(b"x")
    assert [x["nome"] for x in c.get("/api/sorgenti-disco").json()["cartelle"]] == ["Live 2019"]
    file = c.get("/api/sorgenti-disco", params={"dir": "Live 2019"}).json()["file"]
    assert [x["nome"] for x in file] == ["sera è.wav"]
    p = c.post("/api/progetti", json={"nome": "P"}).json()["id"]
    r = c.post(f"/api/progetti/{p}/importa", json={"percorsi": [file[0]["percorso"]] * 2})
    assert r.status_code == 201 and len(r.json()) == 1          # lo stesso file due volte conta una
    s = r.json()[0]
    assert s["stato"] == "da_copiare" and "file" not in s
    assert [x["id"] for x in c.get(f"/api/progetti/{p}/sorgenti").json()] == [s["id"]]
    assert c.get(f"/api/sorgenti/{s['id']}").json()["proposte"] is None
    assert c.get(f"/api/sorgenti/{s['id']}/audio").status_code == 409       # non ancora pronta
    assert c.patch(f"/api/sorgenti/{s['id']}", json={"riferimento": True}).json()["riferimento"] is True
    assert c.get(f"/api/lavori?progetto={p}&aperti=1").json()[0]["tipo"] == "analizza_sorgente"


def test_importa_tutto_o_niente(c, studio):
    (studio / "sorgenti" / "a.wav").write_bytes(b"x")
    p = c.post("/api/progetti", json={"nome": "P"}).json()["id"]
    assert c.post(f"/api/progetti/{p}/importa", json={"percorsi": ["a.wav", "manca.wav"]}).status_code == 404
    assert c.get(f"/api/progetti/{p}/sorgenti").json() == [] and c.get("/api/lavori").json() == []


def test_importa_senza_spazio(c, studio, monkeypatch):
    (studio / "sorgenti" / "a.wav").write_bytes(b"x")
    p = c.post("/api/progetti", json={"nome": "P"}).json()["id"]
    monkeypatch.setattr(caricamenti, "MARGINE", 10 ** 18)
    assert c.post(f"/api/progetti/{p}/importa", json={"percorsi": ["a.wav"]}).status_code == 507


def test_disco_che_non_risponde(c, monkeypatch):
    def guasto(rel=""):
        raise OSError(5, "/sorgenti/segreto")
    monkeypatch.setattr(percorsi, "sfoglia", guasto)
    r = c.get("/api/sorgenti-disco")
    assert r.status_code == 503 and "segreto" not in r.text


# ------------------------------------------------------------------------------ caricamento
@pytest.fixture
def p(c):
    return c.post("/api/progetti", json={"nome": "Carichi"}).json()["id"]


def carica(c, p, dati, offset=0, totale=None, nome="prova live.wav"):
    return c.post(f"/api/progetti/{p}/carica", params={"nome": nome, "totale": len(dati) if totale is None else totale, "offset": offset},
                  content=dati)


def test_carica_a_pezzi_e_riprende(c, p):
    dati = bytes(range(256)) * 4096 * 3       # 3 MB
    r = carica(c, p, dati[:MB], 0, len(dati))
    assert r.status_code == 200 and r.json()["ricevuti"] == MB and r.json()["sorgente"] is None
    uid = r.json()["caricamento_id"]
    assert carica(c, p, b"", 0, len(dati)).json() == {"caricamento_id": uid, "ricevuti": MB, "totale": len(dati), "sorgente": None}
    sbagliato = carica(c, p, dati[:10], 0, len(dati))
    assert sbagliato.status_code == 409 and sbagliato.json()["ricevuti"] == MB
    # un pezzo scritto ma mai segnato (corrente mancata) si ritaglia e si rifà
    with open(percorsi.file_caricamento(uid), "ab") as f:
        f.write(b"spazzatura")
    r = carica(c, p, dati[MB:], MB, len(dati))
    assert r.status_code == 201
    s = r.json()["sorgente"]
    assert s["stato"] == "da_analizzare" and s["nome"] == "prova live.wav"
    assert archivio.sorgente_file(s["id"], lavoro=False).read_bytes() == dati
    assert not percorsi.file_caricamento(uid).exists()
    assert archivio.lavori(aperti=True)[0]["tipo"] == "analizza_sorgente"


def test_domanda_chiude_un_file_gia_arrivato(c, p):
    car = archivio.caricamento_apri(p, "a.wav", 4)
    percorsi.file_caricamento(car["id"]).write_bytes(b"1234")
    archivio.caricamento_avanza(car["id"], 0, 4)
    r = carica(c, p, b"", 0, 4, "a.wav")
    assert r.status_code == 201 and r.json()["sorgente"]["byte"] == 4


@pytest.mark.parametrize("cosa", [{"totale": 0}, {"totale": 5 * 1024 ** 3}, {"totale": "abc"}, {"offset": -1}, {"nome": "virus.exe"}, {"totale": 2}])
def test_carica_rifiuta(c, p, cosa):
    params = {"nome": "a.wav", "totale": 3, "offset": 0} | cosa
    assert c.post(f"/api/progetti/{p}/carica", params=params, content=b"abc").status_code == 400


def test_carica_piu_del_dichiarato_senza_lunghezza(c, p):
    r = c.post(f"/api/progetti/{p}/carica", params={"nome": "a.wav", "totale": 5}, content=iter([b"abc", b"defg"]))
    assert r.status_code == 400
    assert list((percorsi.AUDIO / "_caricamenti").iterdir()) == []


def test_carica_parte_persa_ricomincia(c, p):
    uid = carica(c, p, b"abc", 0, 6).json()["caricamento_id"]
    percorsi.file_caricamento(uid).unlink()
    r = carica(c, p, b"def", 3, 6)
    assert r.status_code == 409 and r.json()["ricevuti"] == 0
    assert carica(c, p, b"abcdef").status_code == 201


def test_carica_senza_spazio(c, p, monkeypatch):
    monkeypatch.setattr(caricamenti, "MARGINE", 10 ** 18)
    r = carica(c, p, b"abc")
    assert r.status_code == 507 and "spazio" in r.json()["errore"]


def test_annulla_caricamento(c, p):
    uid = carica(c, p, b"abc", 0, 6).json()["caricamento_id"]
    assert c.delete(f"/api/caricamenti/{uid}").json() == {"annullato": True}
    assert not percorsi.file_caricamento(uid).exists()
    assert c.delete(f"/api/caricamenti/{uid}").json() == {"annullato": False}
    assert c.delete("/api/caricamenti/999").status_code == 404


def _meta_invio(porta, p, totale, dati):
    """Apre un invio che dichiara `totale` byte e ne manda solo una parte. Torna il collegamento aperto."""
    s = socket.create_connection(("127.0.0.1", porta), timeout=10)
    s.sendall(f"POST /api/progetti/{p}/carica?nome=t.wav&totale={totale}&offset=0 HTTP/1.1\r\nHost: {QUI}\r\n"
              f"Content-Length: {totale}\r\n\r\n".encode() + dati)
    return s


def _aspetta(cosa, secondi=8.0):
    fine = time.monotonic() + secondi
    while time.monotonic() < fine:
        if v := cosa():
            return v
        time.sleep(0.03)
    raise AssertionError("non è successo in tempo")


def test_rete_caduta_tiene_quello_che_e_arrivato(servizio):
    p = archivio.progetto_crea("P")["id"]
    s = _meta_invio(servizio, p, 5 * MB, b"a" * (2 * MB))
    _aspetta(lambda: caricamenti._attivi)
    time.sleep(0.3)
    s.close()
    _aspetta(lambda: not caricamenti._attivi)
    ricevuti = archivio.caricamento(1)["ricevuti"]
    assert 0 < ricevuti <= 2 * MB
    r, dati = chiedi(servizio, "POST", f"/api/progetti/{p}/carica?nome=t.wav&totale={5 * MB}&offset={ricevuti}", b"b" * (5 * MB - ricevuti))
    assert r.status == 201
    assert archivio.sorgente_file(json.loads(dati)["sorgente"]["id"], lavoro=False).read_bytes() == b"a" * ricevuti + b"b" * (5 * MB - ricevuti)


def test_due_invii_insieme_dello_stesso_file(servizio):
    p = archivio.progetto_crea("P")["id"]
    s = _meta_invio(servizio, p, 3 * MB, b"a" * MB)
    _aspetta(lambda: caricamenti._attivi)
    r, dati = chiedi(servizio, "POST", f"/api/progetti/{p}/carica?nome=t.wav&totale={3 * MB}&offset=0", b"b" * 3 * MB)
    assert r.status == 409 and "già" in json.loads(dati)["errore"]
    s.sendall(b"a" * 2 * MB)
    assert s.recv(100).startswith(b"HTTP/1.1 201")
    s.close()
    assert archivio.sorgente_file(1, lavoro=False).read_bytes() == b"a" * 3 * MB


def test_annullare_durante_l_invio(servizio):
    p = archivio.progetto_crea("P")["id"]
    s = _meta_invio(servizio, p, 3 * MB, b"a" * MB)
    _aspetta(lambda: caricamenti._attivi)
    assert chiedi(servizio, "DELETE", "/api/caricamenti/1")[0].status == 200
    s.sendall(b"a" * 2 * MB)
    assert s.recv(100).startswith(b"HTTP/1.1 409")
    s.close()
    assert not percorsi.file_caricamento(1).exists() and archivio.sorgenti(p) == []


# ------------------------------------------------------------------------------ audio, picchi, Range
def test_audio_range(c, brano_pronto):
    t = brano_pronto()["tracce"][0]["id"]
    dove = f"/api/tracce/{t}/audio?da=0.5&a=1.0"
    tutto = c.get(dove)
    assert tutto.status_code == 200 and tutto.headers["content-type"] == "audio/wav" and tutto.headers["accept-ranges"] == "bytes"
    corpo = tutto.content
    assert corpo[:4] == b"RIFF" and len(corpo) == int(tutto.headers["content-length"]) == 44 + 24000 * 8
    intero = archivio.traccia_file(t).read_bytes()
    assert corpo[44:] == intero[44 + 24000 * 8:44 + 48000 * 8]
    n = len(corpo)
    for chiesto, a, b in [("bytes=0-9", 0, 10), ("bytes=40-50", 40, 51), ("bytes=100-", 100, n), ("bytes=-7", n - 7, n),
                          (f"bytes=5-{n * 9}", 5, n), (f"bytes=-{n * 9}", 0, n), (f"bytes={n - 1}-", n - 1, n)]:
        r = c.get(dove, headers={"Range": chiesto})
        assert r.status_code == 206 and r.content == corpo[a:b], chiesto
        assert r.headers["content-range"] == f"bytes {a}-{b - 1}/{n}"
    for ignorato in ("bytes=", "bytes=-", "bytes=9-3", "bytes=0-1,5-6", "campioni=0-1", "bytes=a-b", "bytes=" + "9" * 30 + "-"):
        assert c.get(dove, headers={"Range": ignorato}).status_code == 200, ignorato
    for fuori in (f"bytes={n}-", "bytes=-0"):
        r = c.get(dove, headers={"Range": fuori})
        assert r.status_code == 416 and r.headers["content-range"] == f"bytes */{n}"
    e = tutto.headers["etag"]
    assert c.get(dove, headers={"If-None-Match": e}).status_code == 304
    assert c.get(dove, headers={"Range": "bytes=0-1", "If-Range": e}).status_code == 206
    assert c.get(dove, headers={"Range": "bytes=0-1", "If-Range": '"vecchio"'}).status_code == 200
    assert c.get(f"/api/tracce/{t}/audio?da=0.6&a=1.0").headers["etag"] != e
    testa = c.head(dove)
    assert testa.status_code == 200 and testa.content == b"" and int(testa.headers["content-length"]) == n


@pytest.mark.parametrize("q", ["da=nan", "da=inf", "da=-1", "da=x", "da=1&a=1", "da=1.5&a=1", "da=99", "a=1e400"])
def test_tratti_impossibili(c, brano_pronto, q):
    t = brano_pronto()["tracce"][0]["id"]
    assert c.get(f"/api/tracce/{t}/audio?{q}").status_code == 400
    assert c.get(f"/api/tracce/{t}/picchi?{q}").status_code == 400


def _wav_bucato(f, canali, campioni):
    """Un WAV lungo che su disco non pesa (file sparso)."""
    byte = campioni * canali * 4
    f.parent.mkdir(parents=True, exist_ok=True)
    with open(f, "wb") as x:
        x.write(onda.testata_wav(canali, 48000, 32, True, byte) if byte + 36 < 2 ** 32 else
                b"RF64\xff\xff\xff\xffWAVEds64" + struct.pack("<IQQQI", 28, byte + 72, byte, campioni, 0)
                + b"fmt " + struct.pack("<IHHIIHH", 16, 3, canali, 48000, 48000 * canali * 4, canali * 4, 32) + b"data\xff\xff\xff\xff")
        x.truncate(x.tell() + byte)


def test_tratto_troppo_lungo_e_sorgente_enorme(c, brano_pronto, fai_wav):
    b = brano_pronto()
    t = b["tracce"][0]["id"]
    _wav_bucato(archivio.traccia_file(t), 1, 48000 * 200)
    assert c.get(f"/api/tracce/{t}/audio?da=0&a=121").status_code == 400
    assert c.get(f"/api/tracce/{t}/audio?da=10&a=130", headers={"Range": "bytes=0-3"}).status_code == 206
    # 4 ore stereo: oltre 4 GB, RF64
    f = archivio.sorgente_file(1)
    _wav_bucato(f, 2, 48000 * 4 * 3600)
    with open(f, "r+b") as x:
        x.seek(onda.info_wav(f).inizio + 48000 * 8 * 14000)
        x.write(b"SEGNOQUI")
    r = c.get("/api/sorgenti/1/audio?da=14000&a=14001")
    assert r.status_code == 200 and r.content[44:52] == b"SEGNOQUI"
    assert c.get("/api/sorgenti/1/audio").status_code == 400


def test_range_oltre_4_gb_su_una_resa(servizio, brano_pronto):
    v = archivio.versioni(brano_pronto()["id"])[0]
    grande = percorsi.AUDIO / "_lavori" / "g.zip"
    with open(grande, "wb") as x:
        x.seek(5 * 1024 ** 3 - 4)
        x.write(b"FINE")
    r = archivio.resa_aggiungi(v["id"], grande, "tracce_zip", 2.0, {}, False)
    x, dati = chiedi(servizio, "GET", f"/api/rese/{r['id']}/scarica", Range=f"bytes={5 * 1024 ** 3 - 4}-")
    assert x.status == 206 and dati == b"FINE" and x.getheader("content-range").endswith(f"/{5 * 1024 ** 3}")
    # tutto intero, ma il browser smette subito: il pannello resta in piedi
    h = http.client.HTTPConnection("127.0.0.1", servizio, timeout=10)
    h.request("GET", f"/api/rese/{r['id']}/scarica", headers={"Host": QUI})
    y = h.getresponse()
    assert int(y.getheader("content-length")) == 5 * 1024 ** 3 and len(y.read(1000)) == 1000
    h.close()
    assert chiedi(servizio, "GET", "/__salute")[0].status == 200


def test_picchi(c, brano_pronto):
    t = brano_pronto()["tracce"][0]["id"]
    r = c.get(f"/api/tracce/{t}/picchi?da=0&a=1&punti=50").json()
    assert r["canali"] == 2 and len(r["max"][0]) == r["punti"] == 50 and max(r["max"][0]) > 16000
    assert c.get("/api/sorgenti/1/picchi").status_code == 200
    for n in ("0", "8001", "1.5", "x", "9" * 40):
        assert c.get(f"/api/tracce/{t}/picchi?punti={n}").status_code == 400
    percorsi.file_picchi(archivio.traccia_file(t)).unlink()
    assert c.get(f"/api/tracce/{t}/picchi").status_code == 404


# ------------------------------------------------------------------------------ brani, versioni, rese
def test_brani(c, brano_pronto):
    b = brano_pronto()
    pid = b["progetto_id"]
    r = c.post(f"/api/progetti/{pid}/brani", json={"nome": "Due", "ritagli": [{"sorgente_id": 1, "da": 0, "a": 1.5, "ruolo": "mix_stereo"}]})
    assert r.status_code == 201 and r.json()["stato"] == "in_preparazione"
    assert archivio.lavori()[0]["parametri"]["allinea"] is True
    r = c.post(f"/api/progetti/{pid}/brani", json={"nome": "Tre", "multitraccia": [{"sorgente_id": 1, "ruolo": "basso"}]})
    assert r.status_code == 201 and archivio.lavori()[0]["parametri"]["allinea"] is False
    assert r.json()["ritagli"][0]["da"] == 0 and r.json()["ritagli"][0]["a"] is None
    for male in ({"nome": "x"}, {"nome": "x", "ritagli": [], "multitraccia": []}, {"nome": "x", "ritagli": []}, {"nome": "x", "multitraccia": 3},
                 {"nome": "x", "multitraccia": [{"sorgente_id": 1, "da": 5}]}, {"nome": "x", "ritagli": [{"sorgente_id": 1}], "altro": 1},
                 {"nome": "x", "ritagli": [{"sorgente_id": 1}], "allinea": "si"}):
        assert c.post(f"/api/progetti/{pid}/brani", json=male).status_code == 422, male
    assert c.post(f"/api/progetti/{pid}/brani", json={"nome": "x", "ritagli": [{"sorgente_id": 77}]}).status_code == 404
    assert len(c.get(f"/api/progetti/{pid}/brani").json()) == 3
    assert c.patch(f"/api/brani/{b['id']}", json={"nota": "bella"}).json()["nota"] == "bella"
    t = b["tracce"][0]["id"]
    assert c.patch(f"/api/tracce/{t}", json={"ruolo": "cori", "ordine": 9}).json()["ruolo"] == "cori"
    assert c.patch(f"/api/tracce/{t}", json={"file": "/etc/passwd"}).status_code == 422


def test_traccia_nel_cestino_e_ritorno(c, brano_pronto):
    b = brano_pronto()
    t = b["tracce"][0]["id"]
    voce = c.delete(f"/api/tracce/{t}").json()
    assert c.get(f"/api/tracce/{t}/audio").status_code == 404
    assert len(c.get(f"/api/brani/{b['id']}").json()["tracce"]) == 1
    c.post(f"/api/cestino/{voce['id']}/ripristina")
    assert c.get(f"/api/tracce/{t}/audio").status_code == 200


def test_cestino_si_svuota_solo_con_conferma(c, brano_pronto):
    b = brano_pronto()
    voce = c.delete(f"/api/brani/{b['id']}").json()
    assert c.delete("/api/cestino").status_code == 400
    assert c.delete(f"/api/cestino/{voce['id']}?conferma=no").status_code == 400
    assert len(c.get("/api/cestino").json()) == 1
    assert c.delete(f"/api/cestino/{voce['id']}?conferma=si").json()["byte"] > 0
    assert c.delete(f"/api/cestino/{voce['id']}?conferma=si").status_code == 404
    assert c.delete("/api/cestino?conferma=si").json() == {"byte": 0}


def test_versioni_e_gusto(c, brano_pronto):
    b = brano_pronto()
    base = c.get(f"/api/versioni/{c.get(f'/api/brani/{b['id']}/versioni').json()[0]['id']}").json()
    p = base["parametri"]
    auto = archivio.versione_crea(b["id"], p, "Auto", "auto")
    voce = str(b["tracce"][0]["id"])
    p["tracce"][voce]["gain_db"] = 3.0
    r = c.post(f"/api/brani/{b['id']}/versioni", json={"nome": "Mia", "parametri": p, "padre_id": auto["id"]})
    assert r.status_code == 201 and r.json()["origine"] == "manuale"
    assert c.get("/api/gusto").json()["voce"]["volume_db"]["osservazioni"] == 1
    v = r.json()["id"]
    assert c.patch(f"/api/versioni/{v}", json={"preferita": True}).json()["preferita"] is True
    assert c.patch(f"/api/versioni/{v}", json={"parametri": p}).status_code == 422
    assert c.delete("/api/gusto").json()["tolti"] >= 1 and c.get("/api/gusto").json() == {}
    p["tracce"][voce]["pan"] = 7
    r = c.post(f"/api/brani/{b['id']}/versioni", json={"nome": "Rotta", "parametri": p})
    assert r.status_code == 422 and r.json()["errori"][0]["campo"] == f"tracce.{voce}.pan"
    p["tracce"][voce]["pan"] = 0
    for male in ({"origine": "auto"}, {"origine": []}, {"padre_id": "1"}, {"padre_id": True}, {"nota": 3}, {"nome": ""}, {"parametri": []}, {"motivi": []}):
        assert c.post(f"/api/brani/{b['id']}/versioni", json={"nome": "x", "parametri": p} | male).status_code == 422, male


def test_gusto_rotto_non_fa_perdere_il_salvataggio(c, brano_pronto, monkeypatch):
    b = brano_pronto()
    from comune import gusto
    monkeypatch.setattr(gusto, "dopo_salvataggio", lambda v: 1 / 0)
    p = archivio.versione(1)["parametri"]
    assert c.post(f"/api/brani/{b['id']}/versioni", json={"nome": "Mia", "parametri": p}).status_code == 201


def test_rese(c, brano_pronto, fai_wav):
    b = brano_pronto()
    archivio.brano_modifica(b["id"], {"nome": 'Perché "no"?'})
    f = fai_wav(percorsi.AUDIO / "_lavori" / "r.wav", 0.2)
    r = archivio.resa_aggiungi(1, f, "wav24", 0.2, {"lufs": -14.0}, True)
    a = c.get(f"/api/rese/{r['id']}/audio")
    assert a.status_code == 200 and "content-disposition" not in a.headers and len(a.content) == r["byte"]
    d = c.get(f"/api/rese/{r['id']}/scarica").headers["content-disposition"]
    assert d.startswith("attachment;") and d.isascii() and "Perch%C3%A9" in d
    z = percorsi.AUDIO / "_lavori" / "z.zip"
    z.write_bytes(b"PK")
    z = archivio.resa_aggiungi(1, z, "tracce_zip", 0.2, {}, False)
    assert c.get(f"/api/rese/{z['id']}/audio").status_code == 400
    assert c.get(f"/api/rese/{z['id']}/scarica").headers["content-type"] == "application/zip"
    assert c.delete(f"/api/rese/{r['id']}").json()["tipo"] == "resa"
    assert c.get(f"/api/rese/{r['id']}/audio").status_code == 404


# ------------------------------------------------------------------------------ lavori, eventi, studio
def test_lavori(c, brano_pronto):
    b = brano_pronto()
    r = c.post("/api/lavori", json={"tipo": "automix", "brano_id": b["id"]})
    assert r.status_code == 201 and r.json()["parametri"]["stili"] == ["naturale", "calda", "moderna"]
    lid = r.json()["id"]
    assert c.post("/api/lavori", json={"tipo": "automix", "brano_id": b["id"]}).json()["id"] == lid
    assert [x["id"] for x in c.get(f"/api/lavori?brano={b['id']}&aperti=si").json()] == [lid]
    assert len(c.get("/api/lavori?limite=1").json()) == 1
    assert c.post(f"/api/lavori/{lid}/parti").status_code == 409
    archivio.lavoro_prendi()
    archivio.lavoro_aspetta(lid, "aspetto memoria libera")
    assert c.post(f"/api/lavori/{lid}/parti").json()["forza"] is True
    assert c.post(f"/api/lavori/{lid}/annulla").json()["annulla"] is True
    archivio.lavoro_chiudi(lid, "annullato")
    assert c.post(f"/api/lavori/{lid}/annulla").status_code == 409
    for male in ({}, {"tipo": "crea_brano", "brano_id": 1, "ritagli": []}, {"tipo": "rm"}, {"tipo": ["automix"]}, {"tipo": "automix"},
                 {"tipo": "esporta", "versione_id": 1, "formato": "exe"}, {"tipo": "rendi", "versione_id": 2 ** 70}):
        assert c.post("/api/lavori", json=male).status_code == 422, male
    assert c.get("/api/lavori?aperti=forse").status_code == 400
    assert c.get("/api/lavori?limite=0").status_code == 400


def test_schema_spazio_salute(c):
    assert c.get("/api/schema").json() == json.loads(json.dumps(schema.esporta()))
    s = c.get("/api/spazio").json()
    assert s["disco"]["libero"] > 0 and s["versione"] == VERSIONE_PROGRAMMA
    assert c.get("/api/salute").json() == {"ok": True, "operaio_vivo": False}
    archivio.battito("operaio")
    assert c.get("/__salute").json() == {"ok": True, "operaio_vivo": True}


class Ascolto:
    """Un browser che ascolta /api/eventi."""

    def __init__(self, porta, ultimo=None):
        self.h = http.client.HTTPConnection("127.0.0.1", porta, timeout=8)
        self.h.request("GET", "/api/eventi", headers={"Host": QUI} | ({} if ultimo is None else {"Last-Event-ID": str(ultimo)}))
        self.r = self.h.getresponse()
        assert self.r.status == 200 and self.r.getheader("content-type").startswith("text/event-stream")
        assert self.r.readline() == b"retry: 2000\n" and self.r.readline() == b"\n"

    def prossimo(self):
        e = {"id": None}
        while (riga := self.r.readline().decode().rstrip("\n")):
            k, _, v = riga.partition(": ")
            e[k] = v
        return e["event"], e["id"] and int(e["id"]), json.loads(e["data"])

    def chiudi(self):
        self.r.close()
        self.h.close()


def test_eventi_e_riconnessione(servizio, studio):
    for n in "abc":
        (studio / "sorgenti" / f"{n}.wav").write_bytes(b"x")
    p = archivio.progetto_crea("P")["id"]
    archivio.sorgente_da_disco(p, "a.wav")
    a = Ascolto(servizio)
    tipo, rev, dati = a.prossimo()
    assert tipo == "stato" and rev == dati["rev"] and dati["operaio_vivo"] is False
    tipo, segno, lav = a.prossimo()
    assert tipo == "lavoro" and segno is None and lav["stato"] == "in_coda"       # lavoro già aperto: foto senza id
    preso = archivio.lavoro_prendi()
    tipo, visto, lav = a.prossimo()
    assert tipo == "lavoro" and visto == lav["rev"] > rev and lav["stato"] == "in_corso"
    archivio.battito("operaio")
    assert a.prossimo()[2]["operaio_vivo"] is True
    a.chiudi()
    # mentre non ascolta: un lavoro finisce, un altro nasce e muore
    archivio.lavoro_chiudi(preso["id"], "errore", errore="file rotto")
    archivio.sorgente_da_disco(p, "b.wav")
    archivio.lavoro_annulla(2)
    b = Ascolto(servizio, visto)
    assert b.prossimo()[2]["rev"] == visto
    arrivati = [b.prossimo()[2] for _ in range(2)]
    assert [(x["id"], x["stato"]) for x in arrivati] == [(1, "errore"), (2, "annullato")]
    b.chiudi()
    _aspetta(lambda: eventi._aperti == 0)
    for strano in ("999999999", "abc", "-5", "9" * 40):       # segnalibro assurdo: riparte da adesso
        d = Ascolto(servizio, strano)
        assert d.prossimo()[2]["rev"] == archivio.lavori_dopo(-1)[0]
        d.chiudi()


def test_eventi_oltre_200_cambi(servizio, studio):
    (studio / "sorgenti" / "a.wav").write_bytes(b"x")
    p = archivio.progetto_crea("P")["id"]
    for _ in range(120):
        archivio.sorgente_da_disco(p, "a.wav")
    a = Ascolto(servizio, 0)
    a.prossimo()
    visti = [a.prossimo() for _ in range(240)]
    assert [x[1] for x in visti[:120]] == [None] * 120
    segni = [x[1] for x in visti[120:]]
    assert segni == sorted(segni) and len({x[2]["id"] for x in visti[120:]}) == 120
    a.chiudi()


def test_eventi_tetto_e_battito(servizio, studio, monkeypatch):
    monkeypatch.setattr(eventi, "FLUSSI_MAX", 1)
    monkeypatch.setattr(eventi, "VIVO_S", 0.2)
    a = Ascolto(servizio)
    a.prossimo()
    assert a.r.readline() == b": vivo\n"
    assert chiedi(servizio, "GET", "/api/eventi")[0].status == 503
    a.chiudi()
    _aspetta(lambda: eventi._aperti == 0)
    Ascolto(servizio).chiudi()


def test_due_modifiche_insieme(servizio, brano_pronto):
    """Venti salvataggi e venti «preferita» in parallelo: nessun 500, tutte le versioni, una sola preferita."""
    b = brano_pronto()
    p = archivio.versione(1)["parametri"]
    esiti = []

    def salva(i):
        r, d = chiedi(servizio, "POST", f"/api/brani/{b['id']}/versioni", json.dumps({"nome": f"v{i}", "parametri": p}))
        v = json.loads(d)
        r2, _ = chiedi(servizio, "PATCH", f"/api/versioni/{v['id']}", json.dumps({"preferita": True}))
        esiti.append((r.status, r2.status))
    fili = [threading.Thread(target=salva, args=(i,)) for i in range(20)]
    [f.start() for f in fili]
    [f.join(30) for f in fili]
    assert esiti == [(201, 200)] * 20
    tutte = archivio.versioni(b["id"])
    assert len(tutte) == 21 and sum(v["preferita"] for v in tutte) == 1


def test_ripristina_due_volte_insieme(servizio, brano_pronto):
    b = brano_pronto()
    voce = archivio.cestina("brano", b["id"])["id"]
    esiti = []
    fili = [threading.Thread(target=lambda: esiti.append(chiedi(servizio, "POST", f"/api/cestino/{voce}/ripristina")[0].status)) for _ in range(2)]
    [f.start() for f in fili]
    [f.join(20) for f in fili]
    assert sorted(esiti) == [200, 404]


def test_risposta_persa_non_fa_una_sorgente_doppia(c, p):
    r = carica(c, p, b"1234", 0, 4, "a.wav")
    uid, sid = r.json()["caricamento_id"], r.json()["sorgente"]["id"]
    for corpo in (b"", b"1234"):
        r = c.post(f"/api/progetti/{p}/carica", params={"nome": "a.wav", "totale": 4, "offset": 0, "id": uid}, content=corpo)
        assert r.status_code == 201 and r.json()["sorgente"]["id"] == sid
    assert len(archivio.sorgenti(p)) == 1
    assert c.get("/api/caricamenti").json() == []


def test_versione_e_changelog_insieme():
    testo = (Path(__file__).resolve().parents[1] / "CHANGELOG.md").read_text("utf-8")
    assert re.search(r"^## \[(.+?)\] - \d{4}-\d\d-\d\d$", testo, re.M)[1] == VERSIONE_PROGRAMMA


def test_due_pannelli_non_scrivono_lo_stesso_file(c, p, monkeypatch):
    monkeypatch.setattr(caricamenti, "_blocchi", None)          # ogni prova ha la sua cartella dei dati
    dati = bytes(MB)
    uid = carica(c, p, dati[:10], 0, len(dati)).json()["caricamento_id"]
    # l'altro pannello è un altro processo: tiene il byte di questo caricamento
    altro = subprocess.Popen([sys.executable, "-c", "import fcntl,os,sys\nf=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT)\nfcntl.lockf(f,fcntl.LOCK_EX,1,int(sys.argv[2]))\nprint('ok',flush=True)\nsys.stdin.read()",
                              str(percorsi.DATI / "caricamenti.lock"), str(uid)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        altro.stdout.readline()
        r = carica(c, p, dati[10:], 10, len(dati))
        assert r.status_code == 409 and r.json()["ricevuti"] == 10
        assert carica(c, p, dati, 0, len(dati), "un altro.wav").status_code == 201
    finally:
        altro.communicate()
    assert carica(c, p, dati[10:], 10, len(dati)).status_code == 201


def test_versione_salvata_senza_le_tracce_nate_dopo(c, brano_pronto):
    b = brano_pronto()
    v = c.get(f"/api/versioni/{c.get(f'/api/brani/{b['id']}/versioni').json()[0]['id']}").json()
    nuova, altre = str(b["tracce"][-1]["id"]), v["parametri"]["tracce"]
    altre.pop(nuova)
    r = c.post(f"/api/brani/{b['id']}/versioni", json={"nome": "Mia", "parametri": v["parametri"], "padre_id": v["id"]})
    assert r.status_code == 201 and r.json()["parametri"]["tracce"][nuova]["mute"] is True
