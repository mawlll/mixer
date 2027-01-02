"""Copie di sicurezza: si fanno, si sfoltiscono, si rimettono."""
import os
import sqlite3
import time

import pytest

from comune import archivio, copie, percorsi
from comune.errori import Conflitto, ErroreUtente, NonTrovato


def _nomi():
    return [v["nome"] for v in copie.elenco()]


def test_una_al_giorno_e_sana(studio):
    archivio.progetto_crea("Uno")
    assert copie.giornaliera() and not copie.giornaliera()
    assert len(_nomi()) == 1 and copie.stato()["errore"] is None
    f = percorsi.AUDIO / "_copie" / _nomi()[0]
    c = sqlite3.connect(f)
    assert c.execute("SELECT nome FROM progetti").fetchone() == ("Uno",) and c.execute("PRAGMA journal_mode").fetchone() == ("delete",)
    c.close()
    assert copie.copia()["nome"] == _nomi()[0]                    # chiesta due volte in un minuto: una sola
    assert not [x for x in f.parent.iterdir() if x.name.startswith(".")]


def test_sfoltisce(studio):
    d = percorsi.AUDIO / "_copie"
    d.mkdir()
    for g in range(0, 500):
        for ora in ("080000", "200000"):
            (d / f"studio-{time.strftime('%Y-%m-%d', time.localtime(time.time() - g * 86400))}-{ora}.db").write_bytes(b"x")
    (d / "studio-2020-01-01-000000-prima-del-ripristino.db").write_bytes(b"x")
    (d / "foto-mia.jpg").write_bytes(b"x")
    copie._sfoltisci()
    n = _nomi()
    oggi = time.strftime("%Y-%m-%d")
    assert sum(oggi in x for x in n) == 2 and 14 + 10 <= len(n) <= 14 + 16
    assert not any("2020" in x for x in n) and (d / "foto-mia.jpg").exists()
    passati = [x for x in n if oggi not in x][:12]
    assert all(x.endswith("200000.db") for x in passati if not x[15:17] == "01")       # di ogni giorno l'ultima


def test_ripristina(brano_pronto, monkeypatch):
    b = brano_pronto()
    buona = copie.copia("prova")["nome"]
    archivio.brano_modifica(b["id"], {"nome": "Rovinato"})
    archivio.battito("operaio")
    with pytest.raises(Conflitto):
        copie.ripristina(buona)
    monkeypatch.setattr(archivio, "battito_eta", lambda n: 999)
    r = copie.ripristina(buona)
    assert archivio.brano(b["id"])["nome"] == b["nome"] and r["tracce"] == 2 and r["senza_file"] == 0
    assert any(x.endswith("prima-del-ripristino.db") for x in _nomi())
    with pytest.raises(NonTrovato):
        copie.ripristina("../dati/mixaggio.db")
    (percorsi.AUDIO / "_copie" / "studio-2026-01-01-000000-rotta.db").write_bytes(b"non un archivio" * 500)
    with pytest.raises(ErroreUtente):
        copie.ripristina("studio-2026-01-01-000000-rotta.db")
    assert archivio.brano(b["id"])["nome"] == b["nome"]


def test_prima_di_aggiornare_si_copia(studio):
    archivio.progetto_crea("Vecchio")
    c = sqlite3.connect(archivio._file_db())
    c.executescript("ALTER TABLE progetti DROP COLUMN scaletta; PRAGMA user_version=2")
    c.close()
    archivio.prepara()
    archivio.prepara()
    assert len(_nomi()) == 1 and "prima-della-versione-3" in _nomi()[0]
    assert archivio.progetti()[0]["nome"] == "Vecchio" and archivio.progetti()[0]["scaletta"] is None


def test_errore_resta_scritto(studio, monkeypatch):
    monkeypatch.setattr(copie, "copia", lambda *a: (_ for _ in ()).throw(OSError("E:/segreto")))
    assert not copie.giornaliera()
    assert copie.stato()["errore"] == "il disco non risponde o non si può scrivere"


def test_intera(brano_pronto, studio, monkeypatch):
    monkeypatch.setenv("COPIA_INTERA", "si")
    monkeypatch.setattr(copie, "MARGINE", 0)
    monkeypatch.setenv("MIXAGGIO_COPIE", str(studio / "copie"))
    b = brano_pronto()
    assert copie.giornaliera()
    i = copie.stato()["intera"]
    qui = copie._file_audio(percorsi.AUDIO)
    assert i["nuovi"] == i["file"] == len(qui) > 2 and not i["errore"]
    assert copie._file_audio(studio / "copie" / "audio").keys() == qui.keys()
    assert copie.intera()["nuovi"] == 0                           # la seconda volta non ricopia
    t = archivio.tracce(b["id"])[0]
    f = archivio.traccia_file(t["id"]).relative_to(percorsi.AUDIO)
    archivio.cestina("traccia", t["id"])
    copie.intera()
    assert not (studio / "copie" / "audio" / f).exists()
    assert (studio / "copie" / "_tolti" / time.strftime("%Y-%m-%d") / f).is_file()
    vecchia = studio / "copie" / "_tolti" / "2020-01-01"
    vecchia.mkdir()
    copie.intera()
    assert not vecchia.exists()
    os.rename(percorsi.AUDIO / "p1", percorsi.AUDIO / "altrove")  # disco dell'audio staccato: lo specchio non si svuota
    with pytest.raises(ErroreUtente):
        copie.intera()
    assert copie._file_audio(studio / "copie" / "audio")
