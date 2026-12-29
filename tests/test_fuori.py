"""Il cancello per internet: si guarda il comportamento. Solo IP TEST-NET."""
import base64
import json
import logging
import subprocess
import sys

import pytest
from starlette.testclient import TestClient

SITO, PAROLA = "mixer.example.org", "parola di prova lunga"


@pytest.fixture
def cancello(studio, tmp_path, monkeypatch):
    from pannello import accesso
    monkeypatch.setattr(accesso, "DA_INTERNET", False)
    accesso.imposta("prova", PAROLA)
    for k, v in {"ACCESSO_SITO": SITO, "SICUREZZA_LOG": str(tmp_path / "f.log")}.items():
        monkeypatch.setenv(k, v)
    sys.modules.pop("pannello.fuori", None)
    import pannello.fuori as f
    assert accesso.DA_INTERNET
    monkeypatch.setattr(accesso, "DA_INTERNET", False)            # le prove cambiano la parola come da casa
    with TestClient(f.app, base_url=f"https://{SITO}", follow_redirects=False) as c:
        c.headers["cf-connecting-ip"] = "192.0.2.10"
        c.registro = tmp_path / "f.log"
        yield c
    logging.getLogger("sicurezza.mixaggio").handlers.clear()


def entra(c, parola=PAROLA, nome="prova", **altre):
    return c.post("/entra", data={"nome": nome, "parola": parola}, headers={"origin": f"https://{SITO}", **altre})


def test_senza_sessione_tutto_uguale(cancello):
    corpi = set()
    for metodo, via in [("GET", "/"), ("GET", "/api/progetti"), ("GET", "/api/rese/1/audio"), ("GET", "/statici/js/app.js"), ("GET", "/.env"), ("POST", "/api/progetti"), ("DELETE", "/api/cestino"), ("GET", "/api/eventi"), ("GET", "/api/salute")]:
        r = cancello.request(metodo, via)
        corpi.add((r.status_code, r.content))
        for k in ("content-security-policy", "strict-transport-security", "x-content-type-options", "referrer-policy", "permissions-policy"):
            assert k in r.headers, (via, k)
        assert "ixaggio" not in r.text and r.headers["cache-control"] == "no-store"
    assert len(corpi) == 1


def test_fuori_dal_tunnel_o_altro_nome(cancello):
    assert cancello.get("/", headers={"host": "192.0.2.1"}).status_code == 403
    cancello.headers.pop("cf-connecting-ip")
    assert cancello.get("/", headers={"x-forwarded-for": "192.0.2.10"}).status_code == 403
    assert cancello.get("/api/salute", headers={"host": "127.0.0.1:28484"}).status_code == 403


def test_entra_lavora_esce(cancello):
    r = entra(cancello)
    b = r.headers["set-cookie"]
    assert r.status_code == 303 and all(x in b for x in ("__Host-", "HttpOnly", "Secure", "SameSite=Lax"))
    assert cancello.get("/api/progetti").json() == []
    assert cancello.post("/api/progetti", json={"nome": "Da fuori"}).status_code == 403                     # senza Origin nostro
    assert cancello.post("/api/progetti", json={"nome": "x"}, headers={"origin": "https://altro.example.org"}).status_code == 403
    qui = {"origin": f"https://{SITO}"}
    p = cancello.post("/api/progetti", json={"nome": "Da fuori"}, headers=qui)
    assert p.status_code == 201
    r = cancello.post(f"/api/progetti/{p.json()['id']}/carica?nome=a.wav&totale=6000000&offset=0", content=bytes(6_000_000), headers=qui)
    assert r.status_code == 201 and r.json()["ricevuti"] == 6_000_000
    r = cancello.get("/")
    assert "/statici/js/app.js" in r.text and "script-src 'self'" in r.headers["content-security-policy"] and "strict-transport-security" in r.headers
    assert cancello.get("/statici/js/app.js").status_code == 200
    cancello.get("/esci", follow_redirects=False)                                                             # un link non fa uscire
    cancello.post("/esci", headers={"origin": "https://altro.example.org"}, follow_redirects=False)            # nemmeno un altro sito
    assert cancello.get("/api/progetti").json()[0]["nome"] == "Da fuori"
    assert cancello.post("/esci", headers=qui, follow_redirects=False).status_code == 303
    assert "ixaggio" not in cancello.get("/api/progetti").text


def test_parola_sbagliata_blocca_e_si_registra(cancello, monkeypatch):
    import pannello.fuori as f
    monkeypatch.setitem(f.TETTI, "entra", 100)
    pagina = cancello.get("/").content
    for i in range(10):
        r = entra(cancello, "sbagliata " + str(i))
        assert r.status_code == 200 and r.content == pagina and "set-cookie" not in r.headers
    assert entra(cancello).status_code == 429                      # anche con la parola giusta
    assert entra(cancello, **{"cf-connecting-ip": "192.0.2.77"}).status_code == 303
    righe = [json.loads(x.split("SICUREZZA ")[1]) for x in cancello.registro.read_text("utf-8").splitlines()]
    assert {"login_fallito", "blocco"} <= {x["tipo"] for x in righe} and "sbagliata" not in cancello.registro.read_text("utf-8")


def test_tetti(cancello):
    assert [cancello.get("/").status_code for _ in range(40)].count(429) >= 1


def test_solo_da_casa(cancello, monkeypatch):
    assert entra(cancello).status_code == 303
    for metodo, via in (("POST", "accesso"), ("DELETE", "accesso"), ("POST", "ponte"), ("POST", "ponte/battito")):
        r = cancello.request(metodo, "/api/" + via, json={"nome": "altro", "password": "un'altra parola lunga"}, headers={"origin": "https://" + SITO})
        assert r.status_code == 403
    from comune.errori import ErroreSchema
    from pannello import accesso
    monkeypatch.setattr(accesso, "DA_INTERNET", True)
    for f in (accesso.togli, lambda: accesso.imposta("altro", "un'altra parola lunga")):
        with pytest.raises(ErroreSchema):
            f()
    assert accesso.leggi()[0] == "prova"


def test_parola_cambiata_o_tolta(cancello):
    from pannello import accesso
    assert entra(cancello).status_code == 303
    assert cancello.get("/api/progetti").headers["content-type"].startswith("application/json")
    accesso.imposta("prova", "tutta un'altra frase 7")
    assert not cancello.get("/api/progetti").headers["content-type"].startswith("application/json")   # sessione vecchia fuori
    assert entra(cancello).status_code == 200                      # la parola vecchia non vale più
    accesso.togli()
    assert entra(cancello).status_code == 200 and entra(cancello, parola="").status_code == 200
    assert not cancello.get("/api/progetti").headers["content-type"].startswith("application/json")


def test_parole_deboli(cancello):
    from comune.errori import ErroreSchema
    from pannello import accesso
    for nome, parola in (("admin", "changeme"), ("admin", "aaaaaaaaaaaaaaa"), ("nome-lunghissimo", "nome-lunghissimo"), ("a b", "una frase lunga"), (None, None)):
        with pytest.raises(ErroreSchema):
            accesso.imposta(nome, parola)
    testo = (accesso._file()).read_text("utf-8")
    assert PAROLA not in testo


def test_senza_sito_non_parte(tmp_path):
    import os
    e = {**os.environ, "ACCESSO_SITO": "", "SICUREZZA_LOG": str(tmp_path / "x.log"), "MIXAGGIO_DATI": str(tmp_path / "d"), "MIXAGGIO_AUDIO": str(tmp_path / "a")}
    assert subprocess.run([sys.executable, "-c", "import pannello.fuori"], env=e, capture_output=True).returncode != 0
