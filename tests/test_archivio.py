"""Archivio: coda atomica, annullo, recupero, versioni immutabili, cestino, percorsi, tratti di WAV, gusto."""
import json
import os
import struct
import threading

import pytest

from comune import archivio, avanzamento, gusto, onda, percorsi, schema
from comune.errori import Annullato, Conflitto, ErrorePercorso, ErroreSchema, ErroreUtente, NonTrovato


def test_prepara_due_volte_e_versione_ignota(studio):
    archivio.prepara()
    with archivio.transazione() as c:
        c.execute("PRAGMA user_version=99")
    with pytest.raises(RuntimeError):
        archivio.prepara()


# --------------------------------------------------------------------------------- coda
def coda(n: int) -> list[int]:
    p = archivio.progetto_crea("Coda")
    fuori = []
    for i in range(n):
        (percorsi.SORGENTI / f"{i}.wav").write_bytes(b"x")
        archivio.sorgente_da_disco(p["id"], f"{i}.wav")
        fuori.append(archivio.lavori()[0]["id"])
    return fuori


def test_presa_atomica_con_molti_operai(studio):
    ids = coda(40)
    presi, blocco, via = [], threading.Lock(), threading.Barrier(8)

    def operaio():
        via.wait()
        while (lav := archivio.lavoro_prendi()) is not None:
            with blocco:
                presi.append(lav["id"])
    fili = [threading.Thread(target=operaio) for _ in range(8)]
    [f.start() for f in fili]
    [f.join() for f in fili]
    assert sorted(presi) == ids


def test_giro_di_un_lavoro(studio):
    lid = coda(1)[0]
    assert archivio.lavoro_prendi(("rendi",)) is None
    lav = archivio.lavoro_prendi()
    assert lav["id"] == lid and lav["stato"] == "in_corso" and lav["parametri"] == {"sorgente_id": 1} and lav["tentativi"] == 1
    assert archivio.lavoro_prendi() is None
    with pytest.raises(Conflitto):
        archivio.lavoro_parti(lid)
    assert archivio.lavoro_aspetta(lid, "aspetto memoria libera") and not archivio.lavoro_aspetta(lid, "di nuovo")
    assert archivio.lavoro_parti(lid)["forza"] is True
    assert archivio.lavoro_riparte(lid) and archivio.lavoro_progresso(lid, 0.4, "leggo")
    assert archivio.lavoro(lid)["progresso"] == 0.4 and archivio.lavoro(lid)["messaggio"] == "leggo"
    assert archivio.lavoro_chiudi(lid, "fatto", {"x": 1}) and not archivio.lavoro_chiudi(lid, "errore", errore="tardi")
    fine = archivio.lavoro(lid)
    assert (fine["stato"], fine["progresso"], fine["risultato"], fine["errore"]) == ("fatto", 1, {"x": 1}, None)
    assert not archivio.lavoro_progresso(lid, 0.5)
    with pytest.raises(Conflitto):
        archivio.lavoro_annulla(lid)


def test_annullo(studio):
    a, b = coda(2)
    assert archivio.lavoro_annulla(a)["stato"] == "annullato"
    assert archivio.lavoro_prendi()["id"] == b
    avanza = avanzamento.AvanzaLavoro(b, passo_s=0)
    avanza(0.2, "copio")
    avanzamento.fetta(avanza, 0.5, 1.0)(0.5)
    assert archivio.lavoro(b)["progresso"] == 0.75
    avanza(0.1)
    assert archivio.lavoro(b)["progresso"] == 0.75, "il progresso non torna indietro"
    v = archivio.lavoro_annulla(b)
    assert v["stato"] == "in_corso" and v["annulla"]
    with pytest.raises(Annullato):
        avanza(0.8)
    assert archivio.lavoro_chiudi(b, "annullato")
    assert archivio.sorgente(2)["errore"] == "preparazione annullata"


def test_recupero_dopo_un_riavvio(studio):
    a, b, c = coda(3)
    for _ in range(3):
        archivio.lavoro_prendi()
    archivio.lavoro_aspetta(b, "aspetto")
    archivio.lavoro_annulla(c)
    (percorsi.cartella_lavoro(a) / "x").mkdir(parents=True)
    assert archivio.lavori_recupera() == {"in_coda": 2, "errore": 0, "annullato": 1}
    assert not percorsi.cartella_lavoro(a).exists()
    assert archivio.lavoro_prendi()["tentativi"] == 2
    assert archivio.lavori_recupera() == {"in_coda": 0, "errore": 1, "annullato": 0}
    assert "due volte" in archivio.lavoro(a)["errore"]


def test_proposte(studio):
    a = coda(1)[0]
    archivio.lavoro_prendi()
    archivio.sorgente_copiata(1, 1)
    archivio.sorgente_analizzata(1, {"durata_s": 900, "canali": 2, "freq": 44100, "codec": "mp3"}, {"v": 1})
    archivio.lavoro_chiudi(a, "fatto")
    assert archivio.proposte(1) is None
    b = archivio.lavoro_accoda("trova_brani", {"sorgente_id": 1})["id"]
    archivio.lavoro_prendi()
    archivio.lavoro_chiudi(b, "fatto", {"proposte": [{"da": 1.0, "a": 200.0}]})
    assert archivio.proposte(1)["proposte"][0]["a"] == 200.0


def test_doppioni_tetto_ed_eventi(studio, monkeypatch):
    rev, vuoto = archivio.lavori_dopo(-1)
    assert vuoto == []
    a = coda(1)[0]
    assert archivio.lavoro_accoda("analizza_sorgente", {"sorgente_id": 1})["id"] == a
    rev, cambiati = archivio.lavori_dopo(rev)
    assert [x["id"] for x in cambiati] == [a] and archivio.lavori_dopo(rev) == (rev, [])
    archivio.lavoro_prendi()
    archivio.lavoro_progresso(a, 0.3)
    rev2, cambiati = archivio.lavori_dopo(rev)
    assert rev2 > rev and len(cambiati) == 1 and cambiati[0]["progresso"] == 0.3
    monkeypatch.setattr(archivio, "TETTO_CODA", 1)
    (percorsi.SORGENTI / "y.wav").write_bytes(b"x")
    with pytest.raises(Conflitto):
        archivio.sorgente_da_disco(1, "y.wav")
    assert len(archivio.sorgenti(1)) == 1, "coda piena: non resta una sorgente a metà"


def test_accodare_cose_che_non_ci_sono(studio):
    for tipo, p in (("rendi", {"versione_id": 5}), ("separa", {"traccia_id": 5}), ("automix", {"brano_id": 5}), ("trova_brani", {"sorgente_id": 9})):
        with pytest.raises(NonTrovato):
            archivio.lavoro_accoda(tipo, p)
    coda(1)
    with pytest.raises(Conflitto):
        archivio.lavoro_accoda("trova_brani", {"sorgente_id": 1})
    for x in ("0", "-1", "1e3", "٣", "9" * 30, None, 1.0, True, 2 ** 63):
        with pytest.raises(NonTrovato):
            archivio.id_valido(x)
    assert archivio.id_valido("12") == 12


def test_battito(studio):
    assert archivio.battito_eta("operaio") is None
    archivio.battito("operaio")
    assert archivio.battito_eta("operaio") < 5


# --------------------------------------------------------------------------------- brani, tracce, versioni, rese
def test_brano_completo(brano_pronto):
    b = brano_pronto()
    assert b["stato"] == "pronto" and [t["ruolo"] for t in b["tracce"]] == ["voce", "basso"] and "file" not in b["tracce"][0]
    assert archivio.traccia_file(b["tracce"][0]["id"]).name == "t1.wav"
    v = archivio.versioni(b["id"])
    assert len(v) == 1 and v[0]["nome"] == "Così com'è" and "parametri" not in v[0]
    p = archivio.versione(v[0]["id"])["parametri"]
    p["tracce"]["1"]["gain_db"] = -4
    n = archivio.versione_crea(b["id"], p, "Mia", padre_id=v[0]["id"], motivi=[{"cosa": "volume"}])
    assert n["parametri"] == p and archivio.versione(v[0]["id"])["parametri"]["tracce"]["1"]["gain_db"] == 0
    p["tracce"]["1"]["gain_db"] = 99
    with pytest.raises(ErroreSchema):
        archivio.versione_crea(b["id"], p, "No")
    with pytest.raises(ErroreSchema):
        archivio.versione_modifica(n["id"], {"parametri": {}})
    archivio.versione_modifica(v[0]["id"], {"preferita": True})
    archivio.versione_modifica(n["id"], {"preferita": True, "nome": " Bella\n"})
    assert [(x["nome"], x["preferita"]) for x in archivio.versioni(b["id"])] == [("Così com'è", False), ("Bella", True)]


def test_riferimento_deve_esistere(brano_pronto):
    b = brano_pronto()
    p = schema.predefiniti(archivio.ruoli(b["id"]))
    p["master"]["abbina"].update(attivo=True, riferimento_id=1)
    with pytest.raises(ErroreSchema):
        archivio.versione_crea(b["id"], p, "x")
    archivio.sorgente_modifica(1, {"riferimento": True})
    assert archivio.versione_crea(b["id"], p, "x")["parametri"]["master"]["abbina"]["riferimento_id"] == 1


def test_tracce_nuove_mute_nelle_versioni_vecchie_e_tutto_o_niente(brano_pronto, fai_wav):
    b = brano_pronto()
    qui = percorsi.cartella_lavoro(77)
    buona = {"file": fai_wav(qui / "a.wav", 1), "nome": "Batteria", "ruolo": "batteria", "origine": "separazione", "madre_id": 1}
    (qui / "b.wav").write_bytes(b"non e' un wav")
    with pytest.raises(ErroreUtente):
        archivio.tracce_aggiungi(b["id"], [buona, {**buona, "file": qui / "b.wav"}])
    assert len(archivio.tracce(b["id"])) == 2 and buona["file"].is_file(), "il file spostato è tornato indietro"
    assert archivio.tracce_aggiungi(b["id"], [buona])[0]["madre_id"] == 1 and not buona["file"].exists()
    v = archivio.versione(1)["parametri"]["tracce"]
    assert [t["mute"] for t in v.values()] == [False, False, True]


def test_rese(brano_pronto):
    b = brano_pronto()
    qui = percorsi.cartella_lavoro(5)
    qui.mkdir(parents=True)
    for n in (1, 2):
        (qui / "r.wav").write_bytes(b"x" * n)
        r = archivio.resa_aggiungi(1, qui / "r.wav", "wav24", 2.0, {"lufs": -14.0}, ascolto=True)
    f, nome = archivio.resa_file(r["id"])
    assert f.stat().st_size == 2 and nome == "Canzone - Così com'è.wav"
    assert [x["id"] for x in archivio.versione(1)["rese"]] == [r["id"]] and archivio.cestino()[0]["tipo"] == "resa"


def test_crea_brano_annullato_non_resta_appeso(brano_pronto):
    b = brano_pronto()
    n = archivio.brano_crea(b["progetto_id"], "Due", [{"sorgente_id": 1}])
    assert n["stato"] == "in_preparazione"
    archivio.lavoro_annulla(archivio.lavori(brano_id=n["id"])[0]["id"])
    assert archivio.brano(n["id"])["stato"] == "errore"
    with pytest.raises(ErroreSchema):
        archivio.brano_crea(b["progetto_id"], "Tre", [{"sorgente_id": 1, "da": 100}])
    assert len(archivio.brani(b["progetto_id"])) == 2


# --------------------------------------------------------------------------------- cestino
def test_cestino_va_e_torna(brano_pronto):
    b = brano_pronto()
    file = archivio.traccia_file(1)
    ct = archivio.cestina("traccia", 1)
    assert not file.exists() and len(archivio.tracce(b["id"])) == 1
    assert set(archivio.versione(1)["parametri"]["tracce"]) == {"2"}
    cb = archivio.cestina("brano", b["id"])
    with pytest.raises(NonTrovato):
        archivio.versione(1)
    with pytest.raises(NonTrovato):
        archivio.traccia_file(2)
    with pytest.raises(Conflitto):
        archivio.ripristina(ct["id"])
    assert archivio.ripristina(cb["id"]) == {"tipo": "brano", "id": b["id"]}
    assert len(archivio.tracce(b["id"])) == 1, "la traccia tolta prima resta nel cestino"
    archivio.ripristina(ct["id"])
    assert file.is_file() and percorsi.file_picchi(file).is_file() and archivio.cestino() == []


def test_svuota_porta_via_anche_i_contenuti(brano_pronto):
    b = brano_pronto()
    archivio.cestina("traccia", 1)
    altro = archivio.progetto_crea("Resta")
    c = archivio.cestina("progetto", b["progetto_id"])
    archivio.cestina("progetto", altro["id"])
    assert archivio.cestino_svuota(c["id"]) > 0
    assert [v["nome"] for v in archivio.cestino()] == ["Resta"] and len(list((percorsi.AUDIO / "_cestino").iterdir())) == 0
    with archivio.transazione() as x:
        assert x.execute("SELECT COUNT(*) FROM tracce").fetchone()[0] == 0
    assert archivio.cestino_svuota() == 0 and archivio.cestino() == []


def test_cestino_e_lavori_aperti(brano_pronto):
    b = brano_pronto()
    lav = archivio.lavoro_accoda("rendi", {"versione_id": 1})
    archivio.lavoro_prendi()
    for tipo, i in (("brano", b["id"]), ("versione", 1), ("progetto", b["progetto_id"])):
        with pytest.raises(Conflitto):
            archivio.cestina(tipo, i)
    archivio.lavoro_chiudi(lav["id"], "fatto")
    lav = archivio.lavoro_accoda("automix", {"brano_id": b["id"]})
    archivio.cestina("brano", b["id"])
    assert archivio.lavoro(lav["id"])["stato"] == "annullato"


def test_file_torna_se_il_cestino_fallisce(brano_pronto, monkeypatch):
    brano_pronto()
    file = archivio.traccia_file(1)
    monkeypatch.setattr(archivio, "cestino_voce", lambda i: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        archivio.cestina("traccia", 1)
    assert file.is_file() and archivio.traccia(1)["id"] == 1


# --------------------------------------------------------------------------------- caricamenti
def test_caricamento_a_pezzi(studio):
    p = archivio.progetto_crea("P")
    u = archivio.caricamento_apri(p["id"], "prova.mp3", 10)
    f = percorsi.file_caricamento(u["id"])
    f.write_bytes(b"12345")
    assert archivio.caricamento_avanza(u["id"], 0, 5) and not archivio.caricamento_avanza(u["id"], 0, 5)
    with pytest.raises(Conflitto):
        archivio.caricamento_finisci(u["id"])
    assert archivio.caricamento_apri(p["id"], "prova.mp3", 10)["ricevuti"] == 5
    f.write_bytes(b"1234567890")
    assert not archivio.caricamento_avanza(u["id"], 5, 11) and archivio.caricamento_avanza(u["id"], 5, 10)
    s = archivio.caricamento_finisci(u["id"])
    assert s["stato"] == "da_analizzare" and archivio.sorgente_file(s["id"], lavoro=False).read_bytes() == b"1234567890" and not f.exists()
    for nome, n in (("x.exe", 5), ("a.wav", 0), ("a.wav", 5 * 2 ** 30), ("a.wav", True), ("", 5)):
        with pytest.raises(ErroreUtente):
            archivio.caricamento_apri(p["id"], nome, n)


# --------------------------------------------------------------------------------- percorsi
@pytest.mark.parametrize("cattivo", ["../x.wav", "a/../../x.wav", "/etc/passwd", "a\\..\\b", "a\0b", "a\nb", "C:\\x", "x" * 3000, None, 3, "fuori/x.wav"])
def test_percorsi_cattivi(studio, cattivo):
    (studio / "x.wav").write_bytes(b"segreto")
    os.symlink(studio, percorsi.SORGENTI / "fuori")
    with pytest.raises(ErrorePercorso):
        percorsi.sorgente_disco(cattivo)


def test_sfoglia(studio):
    s = percorsi.SORGENTI
    (s / "Live vari").mkdir()
    for n in ("b.MP3", "A.wav", "foto.jpg", ".nascosto.wav", "Live vari/c.mp4"):
        (s / n).write_bytes(b"x")
    os.symlink(s / "A.wav", s / "link.wav")
    e = percorsi.sfoglia()
    assert [c["nome"] for c in e["cartelle"]] == ["Live vari"] and [f["nome"] for f in e["file"]] == ["A.wav", "b.MP3"] and e["sopra"] is None
    d = percorsi.sfoglia("Live vari")
    assert d["sopra"] == "" and d["file"][0]["percorso"] == "Live vari/c.mp4" and d["file"][0]["tipo"] == "video"
    with pytest.raises(NonTrovato):
        percorsi.sfoglia("manca")


def test_togli_cartella_solo_dove_si_puo(studio):
    for p in (percorsi.AUDIO, percorsi.AUDIO / "p1", percorsi.AUDIO / "_cestino", percorsi.AUDIO / "_cestino" / "c1" / "x", percorsi.SORGENTI):
        with pytest.raises(ValueError):
            percorsi.togli_cartella(p)
    with pytest.raises(ZeroDivisionError):
        with percorsi.scrittura_atomica(percorsi.AUDIO / "p1" / "x.wav") as tmp:
            tmp.write_bytes(b"meta'")
            1 / 0
    assert list((percorsi.AUDIO / "p1").iterdir()) == []
    assert percorsi.nome_file("a/b:\u202ec?.", "wav") == "a_b_c_.wav" and percorsi.nome_file("CON", "mp3") == "_CON.mp3"


# --------------------------------------------------------------------------------- WAV e forme d'onda
def test_tratto(studio, fai_wav):
    f = fai_wav(percorsi.AUDIO / "a.wav", 1.0)
    tutto = f.read_bytes()
    assert b"".join(onda.Tratto(f).leggi()) == tutto
    t = onda.Tratto(f, 0.25, 0.5)
    b = b"".join(t.leggi())
    assert len(b) == t.totale == 44 + 12000 * 8 and b[44:] == tutto[44 + 12000 * 8:44 + 24000 * 8]
    assert b"".join(t.leggi(10, 100)) == b[10:100] and b"".join(t.leggi(50, 60)) == b[50:60]
    for da, a, m in ((2, 3, None), (0.5, 0.5, None), (0, 1, 0.5)):
        with pytest.raises(ErroreUtente):
            onda.Tratto(f, da, a, m)
    (percorsi.AUDIO / "rotto.wav").write_bytes(tutto[:30])
    with pytest.raises(ErroreUtente):
        onda.info_wav(percorsi.AUDIO / "rotto.wav")


def test_rf64_ed_extensible(studio):
    fmt = struct.pack("<HHIIHH", 0xFFFE, 1, 48000, 192000, 4, 32) + struct.pack("<HHIH", 22, 32, 4, 3) + b"\0" * 14
    ds = struct.pack("<QQQI", 0, 8, 2, 0)
    f = percorsi.AUDIO / "r.wav"
    f.write_bytes(b"RF64\xff\xff\xff\xffWAVEds64" + struct.pack("<I", 28) + ds + b"fmt " + struct.pack("<I", 40) + fmt
                  + b"PEAK" + struct.pack("<I", 3) + b"abc\0" + b"data\xff\xff\xff\xff" + struct.pack("<ff", 0.5, -0.5) + b"coda dopo i dati")
    i = onda.info_wav(f)
    assert (i.campioni, i.decimale, i.canali) == (2, True, 1)
    assert b"".join(onda.Tratto(f).leggi())[44:] == struct.pack("<ff", 0.5, -0.5)


def test_picchi(studio, fai_wav):
    f = percorsi.file_picchi(fai_wav(percorsi.AUDIO / "a.wav", 2.0, canali=1, hz=100))
    d = onda.leggi_picchi(f, punti=50)
    assert d["punti"] == 50 and d["durata_s"] == 2 and all(abs(x - 16383) < 60 for x in d["max"][0]) and all(abs(x + 16383) < 60 for x in d["min"][0])
    z = onda.leggi_picchi(f, 0.5, 0.6, 1000)
    assert z["punti"] == 20 and z["da"] <= 0.5 and z["a"] >= 0.6
    with pytest.raises(ErroreUtente):
        onda.leggi_picchi(f, 5, 6)


# --------------------------------------------------------------------------------- gusto
def test_gusto(brano_pronto):
    b = brano_pronto((("Voce", "voce"), ("Basso", "basso"), ("Chitarra", "chitarra")))
    p = schema.predefiniti(archivio.ruoli(b["id"]))
    auto = archivio.versione_crea(b["id"], p, "Naturale", "auto", lavoro_id=9, stile="naturale")
    ritocco = json.loads(json.dumps(p))
    for t in ritocco["tracce"].values():
        t["gain_db"] += 2          # tutto più forte: non è un gusto
    ritocco["tracce"]["1"]["gain_db"] += 4
    ritocco["master"]["eq"] = [{"tipo": "scaffale_alto", "freq": 3000, "gain_db": 4}]
    m = archivio.versione_crea(b["id"], ritocco, "Mia", padre_id=auto["id"])
    assert gusto.dopo_salvataggio(m["id"]) and gusto.dopo_salvataggio(m["id"]) and not gusto.dopo_salvataggio(auto["id"])
    g = gusto.leggi()
    assert g["voce"] == {"volume_db": {"valore": 1.0, "mediana": 4.0, "osservazioni": 1, "unita": "dB"}} and "basso" not in g
    assert 0.5 < g["master"]["alti_db"]["valore"] <= 1
    due = archivio.versione_crea(b["id"], ritocco, "Ancora", padre_id=m["id"])
    gusto.dopo_salvataggio(due["id"])
    assert gusto.leggi()["voce"]["volume_db"]["osservazioni"] == 1, "una catena di ritocchi conta una volta"
    calda = archivio.versione_crea(b["id"], ritocco, "Calda", "auto", lavoro_id=9, stile="calda")
    assert gusto.dopo_preferita(calda["id"]) and gusto.leggi()["voce"]["volume_db"] == {"valore": 1.2, "mediana": 3.0, "osservazioni": 2, "unita": "dB"}
    assert gusto.azzera() > 0 and gusto.leggi() == {}


# --------------------------------------------------------------------------------- difetti trovati e corretti
def test_ripresa_solo_dello_stesso_file(studio):
    p = archivio.progetto_crea("P")["id"]
    a = archivio.caricamento_apri(p, "x.wav", 10, "a" * 64)
    assert archivio.caricamento_apri(p, "x.wav", 10, "a" * 64)["id"] == a["id"]
    assert archivio.caricamento_apri(p, "x.wav", 10, "b" * 64)["id"] != a["id"]
    assert len(archivio.caricamenti_aperti()) == 2 and archivio.caricamenti_aperti()[0]["progetto"] == "P"
    for brutta in ("A" * 64, "a" * 63, "'; --", None):
        with pytest.raises(ErroreUtente):
            archivio.caricamento_apri(p, "x.wav", 10, brutta)


def test_pezzi_orfani_e_progetto_cancellato(studio):
    p = archivio.progetto_crea("P")["id"]
    u, resta = archivio.caricamento_apri(p, "x.wav", 10), archivio.caricamento_apri(archivio.progetto_crea("Q")["id"], "y.wav", 10)
    orfano = percorsi.file_caricamento(999)
    for f in (percorsi.file_caricamento(u["id"]), percorsi.file_caricamento(resta["id"]), orfano):
        f.write_bytes(b"12345")
    assert archivio.caricamenti_scaduti() == 1 and not orfano.exists() and percorsi.file_caricamento(u["id"]).exists()
    archivio.cestina("progetto", p)
    assert archivio.cestino_svuota() == 5
    assert not percorsi.file_caricamento(u["id"]).exists() and percorsi.file_caricamento(resta["id"]).exists()


def test_riferimento_in_uso_non_si_cestina(brano_pronto):
    b = brano_pronto()
    archivio.sorgente_modifica(1, {"riferimento": True})
    lav = archivio.lavoro_accoda("automix", {"brano_id": b["id"], "riferimento_id": 1})
    with pytest.raises(Conflitto, match="riferimento"):
        archivio.cestina("sorgente", 1)
    archivio.lavoro_annulla(lav["id"])
    v = archivio.versioni(b["id"])[0]["id"]
    p = archivio.versione(v)["parametri"]
    p["master"]["abbina"].update(attivo=True, riferimento_id=1)
    v = archivio.versione_crea(b["id"], p, "imita")["id"]
    lav = archivio.lavoro_accoda("rendi", {"versione_id": v})
    with pytest.raises(Conflitto, match="riferimento"):
        archivio.cestina("sorgente", 1)
    archivio.lavoro_annulla(lav["id"])
    assert archivio.cestina("sorgente", 1)["tipo"] == "sorgente"


def test_ritaglio_corto_o_fuori_si_spiega(brano_pronto):
    pid = brano_pronto()["progetto_id"]
    for da, a, testo in ((1.5, None, "meno di un secondo"), (5, 9, "oltre la fine")):
        with pytest.raises(ErroreUtente, match=testo) as e:
            archivio.brano_crea(pid, "x", [{"sorgente_id": 1, "da": da, "a": a, "ruolo": "voce"}])
        assert "ritagli" not in str(e.value)


def test_archivio_della_versione_prima(studio):
    pid = archivio.progetto_crea("Vecchio")["id"]
    with archivio._leggi() as c:
        c.execute("ALTER TABLE progetti DROP COLUMN scaletta")
        c.execute("ALTER TABLE caricamenti DROP COLUMN impronta")
        c.execute("PRAGMA user_version=1")
    archivio.prepara()
    archivio.prepara()
    assert archivio.progetti()[0]["nome"] == "Vecchio" and archivio.caricamento_apri(pid, "x.wav", 3, "c" * 64)["ricevuti"] == 0


def test_potatura_tiene_proposte_e_convertiti(studio, monkeypatch):
    a = coda(1)[0]
    archivio.lavoro_prendi()
    archivio.sorgente_copiata(1, 1)
    archivio.sorgente_analizzata(1, {"durata_s": 900, "canali": 2, "freq": 44100, "codec": "mp3"}, {"v": 1})
    archivio.lavoro_chiudi(a, "fatto")
    conv = {"sorgente_id": 1, "formato": "mp3", "qualita": "alta", "canali": "come_sono", "freq": 0, "volume": False}
    fatti = []
    for tipo, p in (("trova_brani", {"sorgente_id": 1}), ("trova_brani", {"sorgente_id": 1}), ("converti", conv), ("converti", conv)):
        n = archivio.lavoro_accoda(tipo, p)["id"]
        archivio.lavoro_prendi()
        archivio.lavoro_chiudi(n, "fatto", {"proposte": []} if tipo == "trova_brani" else {"nome": "x.mp3"})
        fatti.append(n)
    with archivio.transazione() as c:
        c.execute("UPDATE lavori SET finito=finito-? WHERE id=?", (8 * 86400, fatti[2]))
    monkeypatch.setattr(archivio, "LAVORI_TENUTI", 1)
    archivio.lavori_recupera()
    with archivio._leggi() as c:
        assert [r[0] for r in c.execute("SELECT id FROM lavori ORDER BY id")] == [fatti[1], fatti[3]]
    assert archivio.proposte(1) == {"proposte": []}
    archivio.lavoro_accoda("trova_brani", {"sorgente_id": 1})
    assert [x["id"] for x in archivio.lavori(tipo="converti", limite=1)] == [fatti[3]]          # si trova anche dietro ad altri lavori
