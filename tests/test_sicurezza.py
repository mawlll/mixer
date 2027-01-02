"""Il pannello sotto attacco: si guarda il comportamento, non il codice."""
import re
import json
import socket
import sqlite3
import threading
import time

import pytest
import uvicorn
from starlette.testclient import TestClient

from comune import archivio, percorsi
from pannello import app as modulo
from pannello.app import app

QUI = "127.0.0.1:28484"
OBBLIGATORIE = ("content-security-policy", "x-content-type-options", "referrer-policy", "permissions-policy",
                "cross-origin-resource-policy", "x-frame-options", "cache-control")


@pytest.fixture
def c(studio):
    with TestClient(app, base_url=f"http://{QUI}", follow_redirects=False) as cliente:
        yield cliente


@pytest.fixture
def statici(tmp_path, monkeypatch):
    """Un'interfaccia finta, così la prova non dipende da quella vera."""
    d = tmp_path / "statici"
    (d / "js").mkdir(parents=True)
    (d / "index.html").write_text("<!doctype html><title>Mixaggio</title>", "utf-8")
    (d / "js" / "app.js").write_text("export const a = 1;", "utf-8")
    (tmp_path / "segreto.txt").write_text("SEGRETO", "utf-8")
    monkeypatch.setattr(modulo, "STATICI", d)
    monkeypatch.setattr(modulo._file, "all_directories", [d])
    return d


def protetta(r):
    for k in OBBLIGATORIE:
        assert k in r.headers, (r.status_code, k)
    assert r.headers["referrer-policy"] == "same-origin" and r.headers["x-content-type-options"] == "nosniff"


# ------------------------------------------------------------------------------ chi può chiamare
@pytest.mark.parametrize("ospite", ["cattivo.example:28484", "127.0.0.1", "127.0.0.1:8000", "localhost.cattivo.example:28484", "[::1]:28484",
                                    "127.0.0.1:28484.cattivo.example", "192.0.2.1:28484", ""])
def test_host_estraneo(c, statici, ospite):
    corpi = set()
    for dove in ("/", "/api/progetti", "/api/salute", "/__salute", "/non-esiste", "/statici/js/app.js"):
        r = c.get(dove, headers={"Host": ospite})
        assert r.status_code == 403
        protetta(r)
        corpi.add(r.content)
    assert len(corpi) == 1          # non si capisce nemmeno che cosa esiste


def test_host_buoni(c, statici):
    for ospite in (QUI, "localhost:28484", "LOCALHOST:28484"):
        assert c.get("/", headers={"Host": ospite}).status_code == 200


@pytest.mark.parametrize("testate", [{"Origin": "http://cattivo.example"}, {"Origin": "null"}, {"Origin": "http://127.0.0.1:8080"},
                                     {"Origin": "https://127.0.0.1:28484"}, {"Origin": "http://localhost:28484"}, {"Origin": ""},
                                     {"Sec-Fetch-Site": "cross-site"}, {"Sec-Fetch-Site": "same-site"}])
def test_origine_estranea_non_modifica_niente(c, testate):
    p = archivio.progetto_crea("Resta")["id"]
    for metodo, dove in (("POST", "/api/progetti"), ("PATCH", f"/api/progetti/{p}"), ("DELETE", f"/api/progetti/{p}"),
                         ("DELETE", "/api/cestino?conferma=si"), ("POST", f"/api/progetti/{p}/carica?nome=a.wav&totale=3")):
        r = c.request(metodo, dove, headers=testate, content=b'{"nome":"x"}')
        assert r.status_code == 403, (metodo, dove)
        protetta(r)
    assert [x["nome"] for x in archivio.progetti()] == ["Resta"]
    assert archivio.cestino() == []


def test_origine_buona(c):
    r = c.post("/api/progetti", json={"nome": "x"}, headers={"Origin": f"http://{QUI}", "Sec-Fetch-Site": "same-origin"})
    assert r.status_code == 201


def test_letture_da_altri_siti(c, statici):
    assert c.get("/api/progetti", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert c.get("/", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 200      # un collegamento alla pagina funziona
    assert "access-control-allow-origin" not in c.get("/api/progetti", headers={"Origin": "http://cattivo.example"}).headers


# ------------------------------------------------------------------------------ intestazioni
def test_intestazioni_ovunque(c, statici, monkeypatch):
    casi = {200: c.get("/"), 404: c.get("/api/niente"), 405: c.put("/api/progetti"), 400: c.post("/api/progetti", content=b"{"),
            422: c.post("/api/progetti", json={})}
    monkeypatch.setattr(archivio, "progetti", lambda: 1 / 0)
    casi[500] = c.get("/api/progetti")
    for codice, r in casi.items():
        assert r.status_code == codice
        protetta(r)
        if codice >= 400:
            assert isinstance(r.json()["errore"], str)
    assert "ZeroDivision" not in casi[500].text and "division" not in casi[500].text
    assert casi[405].headers["allow"] == "GET, POST, HEAD"
    for dove in ("/non-esiste", "/statici/no.js"):
        r = c.get(dove)
        assert r.status_code == 404 and r.json() == {"errore": "questo indirizzo non esiste"}
        protetta(r)


def test_csp(c, statici):
    regole = {x.split()[0]: x.split()[1:] for x in c.get("/").headers["content-security-policy"].split(";")}
    assert regole["script-src"] == ["'self'"] and regole["worker-src"] == ["'self'"] and regole["connect-src"] == ["'self'"]
    assert regole["default-src"] == ["'none'"] and regole["frame-ancestors"] == ["'none'"]
    assert "blob:" in regole["media-src"]


def test_archivio_occupato_e_503(c, monkeypatch):
    def occupato():
        e = sqlite3.OperationalError("database is locked")
        e.sqlite_errorcode = sqlite3.SQLITE_BUSY
        raise e
    monkeypatch.setattr(archivio, "progetti", occupato)
    r = c.get("/api/progetti")
    assert r.status_code == 503 and "database" not in r.text


# ------------------------------------------------------------------------------ percorsi
CATTIVI = ["..", "../segreto", "a/../../x", "/etc", "\\\\server\\c", "..\\..", "C:/Windows", "a\x00b", "a\nb", "x" * 3000, "%2e%2e", "collegamento",
           "collegamento/segreto.wav"]


@pytest.mark.parametrize("dir", CATTIVI)
def test_sfoglia_non_esce(c, studio, dir):
    (studio / "segreto.wav").write_bytes(b"x")
    try:
        (studio / "sorgenti" / "collegamento").symlink_to(studio, target_is_directory=True)
    except OSError:
        pytest.skip("qui i collegamenti non si possono creare")
    r = c.get("/api/sorgenti-disco", params={"dir": dir})
    assert r.status_code in (400, 404)
    assert str(studio) not in r.text and "segreto.wav" not in r.text
    p = archivio.progetto_crea("P")["id"]
    r = c.post(f"/api/progetti/{p}/importa", json={"percorsi": [dir]})
    assert r.status_code in (400, 404) and archivio.sorgenti(p) == []


def test_importa_solo_audio(c, studio):
    (studio / "sorgenti" / "note.txt").write_bytes(b"x")
    p = archivio.progetto_crea("P")["id"]
    assert c.post(f"/api/progetti/{p}/importa", json={"percorsi": ["note.txt"]}).status_code == 400
    for male in ([], [1], "note.txt", {}, None, ["a.wav"] * 201):
        assert c.post(f"/api/progetti/{p}/importa", json={"percorsi": male}).status_code == 422


@pytest.mark.parametrize("dove", ["/statici/../segreto.txt", "/statici/%2e%2e/segreto.txt", "/%2e%2e/segreto.txt", "/statici/..%2fsegreto.txt",
                                  "/statici/%00", "/statici//etc/passwd", "/..%5csegreto.txt", "/statici/js", "/statici/" + "a" * 5000, "/app.py", "/statici/../app.py"])
def test_statici_non_escono(c, statici, dove):
    r = c.get(dove)
    assert r.status_code == 404 and "SEGRETO" not in r.text


def test_statici_si_servono(c, statici):
    dove = "/statici/js/app.js"
    r = c.get(dove)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript") and r.headers["cache-control"] == "no-cache"
    assert c.get(dove, headers={"If-None-Match": r.headers["etag"]}).status_code == 304
    assert c.get("/").headers["content-type"] == "text/html; charset=utf-8"
    assert c.post("/").status_code == 405


@pytest.mark.parametrize("nome", ["../../etc/x.wav", "C:\\x\\con.wav", "a\x00.wav", "\u202evaw.exe.wav", "x" * 5000 + ".wav"])
def test_nome_del_file_mai_su_disco(c, studio, nome):
    p = archivio.progetto_crea("P")["id"]
    r = c.post(f"/api/progetti/{p}/carica", params={"nome": nome, "totale": 3}, content=b"abc")
    assert r.status_code in (201, 400)
    fuori = [f.name for f in studio.rglob("*") if f.is_file() and not f.name.startswith(("mixaggio.db", "caricamenti.lock"))
             and not (f.parent.name == "_copie" and re.fullmatch(r"\.?[\d-]*studio-[\d-]{17}\.db(-journal)?|stato\.json", f.name))]
    assert set(fuori) <= {"originale.wav"}


# ------------------------------------------------------------------------------ id e corpi
IDI = ["0", "-1", "abc", "1.5", "999999", str(2 ** 63 - 1), str(2 ** 63), str(2 ** 64), "9" * 400, "%C2%B2", "%D9%A1", "1%00", " 1", "true", "+1", "1e3"]


@pytest.mark.parametrize("i", IDI)
def test_id_inesistenti(c, i):
    for metodo, dove in (("GET", "progetti/{}"), ("PATCH", "progetti/{}"), ("DELETE", "progetti/{}"), ("GET", "progetti/{}/brani"), ("GET", "progetti/{}/sorgenti"),
                         ("POST", "progetti/{}/carica?nome=a.wav&totale=3"), ("GET", "sorgenti/{}"), ("GET", "sorgenti/{}/audio"), ("GET", "sorgenti/{}/picchi"),
                         ("GET", "brani/{}"), ("GET", "brani/{}/versioni"), ("GET", "tracce/{}/audio"), ("GET", "tracce/{}/picchi"), ("DELETE", "tracce/{}"),
                         ("GET", "versioni/{}"), ("DELETE", "versioni/{}"), ("GET", "rese/{}/audio"), ("GET", "rese/{}/scarica"), ("DELETE", "rese/{}"),
                         ("GET", "lavori/{}"), ("POST", "lavori/{}/annulla"), ("POST", "lavori/{}/parti"), ("DELETE", "caricamenti/{}"),
                         ("POST", "cestino/{}/ripristina"), ("DELETE", "cestino/{}?conferma=si"), ("GET", "lavori?progetto={}")):
        r = c.request(metodo, "/api/" + dove.format(i), content=b'{"nome":"abc"}' if metodo in ("PATCH", "POST") else None)
        if dove.startswith("lavori?") and i == "999999":
            assert r.json() == []          # un filtro su un progetto che non c'è: elenco vuoto
        elif dove.startswith("lavori?") and i == "+1":
            assert r.status_code == 404         # «+» in una ricerca è uno spazio
        else:
            assert r.status_code == 404, (metodo, dove, i, r.status_code)


@pytest.mark.parametrize("corpo", [b"", b"{", b"nome=x", b"\xff\xfe", b'{"nome": NaN}', b'{"nome": Infinity}', b"[" * 200000, b'{"a":' * 100000,
                                   b'{"nome":"\\ud800"}', b'{"nome":"x","nota":"\\udfff"}', b"9" * 5000, b'{"nome":"x"} altro'])
def test_json_malato(c, corpo):
    r = c.post("/api/progetti", content=corpo)
    assert r.status_code == 400 and r.json() == {"errore": "la richiesta non è JSON valido"}
    assert archivio.progetti() == []


def test_faccina_passa(c):
    assert c.post("/api/progetti", content=b'{"nome":"rock \\ud83e\\udd18"}').json()["nome"] == "rock \U0001f918"


@pytest.mark.parametrize("corpo", [[], None, "x", 3, {}, {"nome": None}, {"nome": 3}, {"nome": ""}, {"nome": " \u200b "}, {"nome": "x", "id": 5},
                                   {"nome": "x", "nota": "n" * 5001}, {"nome": ["x"]}])
def test_modello_chiuso(c, corpo):
    grezzo_json = json.dumps(corpo)
    assert c.post("/api/progetti", content=grezzo_json).status_code == 422
    p = archivio.progetto_crea("P")["id"]
    if corpo != {"nome": "x", "nota": "n" * 5001}:
        assert c.patch(f"/api/progetti/{p}", content=grezzo_json).status_code == 422
    assert archivio.progetto(p)["nome"] == "P"


def test_corpo_troppo_grande(c):
    grande = json.dumps({"nome": "x", "nota": "n" * (3 * 1024 ** 2)}).encode()
    assert c.post("/api/progetti", content=grande).status_code == 413
    assert c.post("/api/progetti", content=iter([grande[:10 ** 6], grande[10 ** 6:]])).status_code == 413       # senza lunghezza dichiarata


def test_numeri_assurdi_nei_parametri(c, brano_pronto):
    b = brano_pronto()
    p = archivio.versione(1)["parametri"]
    t = str(b["tracce"][0]["id"])
    testo = json.dumps({"nome": "x", "parametri": p})
    for v in ("1e999", "9" * 400, "-" + "9" * 400, "true", '"3"', "null", "[]"):
        malato = json.loads(testo)
        malato["parametri"]["tracce"][t]["gain_db"] = "QUI"
        assert c.post(f"/api/brani/{b['id']}/versioni", content=json.dumps(malato).replace('"QUI"', v)).status_code == 422, v
    malato = json.loads(testo)
    malato["parametri"]["tracce"]["999"] = {}
    assert c.post(f"/api/brani/{b['id']}/versioni", json=malato).status_code == 422
    annidato = b'{"nome":"x","parametri":{"tracce":' + b"[" * 900 + b"]" * 900 + b"}}"
    assert c.post(f"/api/brani/{b['id']}/versioni", content=annidato).status_code in (400, 422)


def test_niente_percorsi_interni(c, brano_pronto):
    b = brano_pronto()
    archivio.traccia_file(b["tracce"][0]["id"]).unlink()
    testi = [c.get(f"/api/tracce/{b['tracce'][0]['id']}/audio").text, c.get(f"/api/brani/{b['id']}").text, c.get("/api/sorgenti/1").text,
             c.get("/api/lavori").text, c.get(f"/api/progetti/{b['progetto_id']}").text, c.delete(f"/api/brani/{b['id']}").text, c.get("/api/cestino").text]
    for t in testi:
        assert str(percorsi.AUDIO) not in t and "_cestino" not in t and "originale." not in t and "/tracce/" not in t


# ------------------------------------------------------------------------------ rete grezza, con uvicorn vero
@pytest.fixture
def porta(studio):
    s = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error", server_header=False, timeout_graceful_shutdown=1))
    filo = threading.Thread(target=s.run, daemon=True)
    filo.start()
    fine = time.monotonic() + 10
    while not s.started and time.monotonic() < fine:
        time.sleep(0.02)
    yield s.servers[0].sockets[0].getsockname()[1]
    s.should_exit = True
    filo.join(10)


def grezzo(porta, testo: bytes) -> bytes:
    with socket.create_connection(("127.0.0.1", porta), timeout=5) as s:
        s.sendall(testo)
        fuori = b""
        try:
            while pezzo := s.recv(65536):
                fuori += pezzo
        except TimeoutError:
            pass
        return fuori


def test_richieste_grezze(porta):
    h = f"Host: {QUI}\r\nConnection: close\r\n".encode()
    assert grezzo(porta, b"GET /api/salute HTTP/1.1\r\n" + h + b"\r\n").startswith(b"HTTP/1.1 200")
    assert b" 400 " in grezzo(porta, b"GET /api/salute HTTP/1.1\r\nConnection: close\r\n\r\n")[:20]                              # senza Host
    due = grezzo(porta, b"GET /api/salute HTTP/1.1\r\nHost: cattivo.example\r\n" + h + b"\r\n")
    assert due[9:12] in (b"400", b"403")
    assert grezzo(porta, b"GET /api/salute HTTP/1.0\r\nConnection: close\r\n\r\n")[9:12] == b"403"
    # l'indirizzo assoluto non scavalca Host
    assert grezzo(porta, b"GET http://127.0.0.1:28484/api/salute HTTP/1.1\r\nHost: cattivo.example\r\nConnection: close\r\n\r\n")[9:12] in (b"400", b"403")
    ws = grezzo(porta, b"GET /api/eventi2 HTTP/1.1\r\nHost: " + QUI.encode() + b"\r\nUpgrade: websocket\r\nConnection: Upgrade, close\r\n"
                b"Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n")  # gitleaks:allow (chiave di esempio)
    assert ws[9:12] in (b"403", b"404")
    testa = grezzo(porta, b"HEAD /api/salute HTTP/1.1\r\n" + h + b"\r\n").lower()
    assert b"\r\nserver:" not in testa and testa.endswith(b"\r\n\r\n")


def test_errore_dopo_corpo_lungo_arriva_al_browser(porta):
    """Un rifiuto mentre il file sta ancora partendo si deve leggere, non diventare «errore di rete»."""
    n = 20 * 1024 ** 2
    r = grezzo(porta, f"POST /api/progetti/77/carica?nome=a.wav&totale={n} HTTP/1.1\r\nHost: {QUI}\r\nContent-Length: {n}\r\nConnection: close\r\n\r\n".encode() + b"x" * n)
    assert r[9:12] == b"404" and "il progetto non c'è" in json.loads(r.split(b"\r\n\r\n", 1)[1])["errore"]
