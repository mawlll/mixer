"""Schema dei parametri: predefiniti validi, limiti severi, adattamento alle tracce, filtri."""
import copy
import json
import math

import pytest

from comune import filtri, schema
from comune.errori import ErroreSchema

RUOLI = {1: "voce", 2: "basso"}


def campi(e) -> set[str]:
    return {x["campo"] for x in e.value.errori}


def con(percorso: str, valore):
    p = schema.predefiniti(RUOLI)
    *su, ultimo = percorso.split(".")
    qui = p
    for k in su:
        qui = qui[k]
    qui[ultimo] = valore
    return p


def test_predefiniti_validi_e_stabili_per_ogni_ruolo():
    tutti = dict(enumerate(schema.RUOLI, 1))
    p = schema.predefiniti(tutti)
    assert schema.valida(p, tutti) == p
    assert schema.valida(json.loads(json.dumps(p)), tutti) == p
    assert schema.valida({}, tutti) == p, "le chiavi mancanti prendono i predefiniti del ruolo"
    for t in p["tracce"].values():      # neutro: niente cambia il suono
        assert not any(t[k]["attivo"] for k in ("hpf", "lpf", "gate", "compressore", "deesser", "saturazione"))
        assert t["mandate"] == {"riverbero_db": -60, "eco_db": -60} and t["gain_db"] == 0 and t["eq"] == []
    assert p["master"]["lufs"] == -14 and p["master"]["limiter"] == {"attivo": True, "tetto_db": -1, "rilascio_ms": 100, "bande": 1}


def test_predefiniti_non_condivisi():
    a = schema.predefiniti(RUOLI)
    a["tracce"]["1"]["eq"].append(1)
    a["master"]["limiter"]["tetto_db"] = -9
    b = schema.predefiniti(RUOLI)
    assert b["tracce"]["1"]["eq"] == [] and b["master"]["limiter"]["tetto_db"] == -1
    schema.esporta()["ruoli"].clear()
    assert schema.esporta()["ruoli"]


def test_parziale_prende_il_ruolo():
    v = schema.valida({"tracce": {"1": {"compressore": {"attivo": True}}}}, RUOLI)["tracce"]["1"]
    assert v["compressore"]["attivo"] and v["compressore"]["soglia_db"] == -22 and v["bus"] == "voci"


@pytest.mark.parametrize("percorso", ["tracce.1.gain_db", "tracce.1.compressore.rapporto", "bus.voci.gain_db", "eco.tempo_ms",
                                      "master.lufs", "master.limiter.tetto_db", "riverbero.decadimento_s"])
@pytest.mark.parametrize("cattivo", [math.nan, math.inf, -math.inf, 1e9, 10 ** 5000, "3", True, [], {}],
                         ids=["nan", "inf", "-inf", "1e9", "enorme", "testo", "vero", "lista", "oggetto"])
def test_numeri_cattivi(percorso, cattivo):
    with pytest.raises(ErroreSchema) as e:
        schema.valida(con(percorso, cattivo), RUOLI)
    assert campi(e) == {percorso} and e.value.codice == 422


@pytest.mark.parametrize("percorso,valore", [
    ("tracce.1.gain_db", 24.01), ("tracce.1.gain_db", -60.01), ("tracce.1.pan", 1.01), ("tracce.1.ritardo_ms", 501),
    ("tracce.1.larghezza", 2.1), ("tracce.1.bus", "pippo"), ("tracce.1.mute", 1), ("tracce.1.mute", None),
    ("tracce.1.hpf.pendenza", 18), ("tracce.1.hpf.pendenza", True), ("tracce.1.nuovo", 1), ("tracce.1.mandate.eco_db", 6.5), ("v", 2),
    ("master.abbina.riferimento_id", 0), ("master.abbina.riferimento_id", 2 ** 63), ("master.abbina.riferimento_id", 1.0),
    ("master", None), ("tracce", None), ("tracce", []), ("tracce.1", 5), ("bus.master", {}), ("sconosciuto", 1),
    ("tracce.1.eq", [{}] * 9), ("tracce.1.eq", "x")])
def test_valori_rifiutati(percorso, valore):
    with pytest.raises(ErroreSchema) as e:
        schema.valida(con(percorso, valore), RUOLI)
    assert campi(e) == {percorso}


def test_limiti_inclusi_e_interi():
    p = con("tracce.1.gain_db", 24)
    p["tracce"]["1"]["pan"] = -1
    p["tracce"]["1"]["hpf"]["pendenza"] = 24.0
    p["master"]["lufs"] = None
    v = schema.valida(p, RUOLI)
    assert v["tracce"]["1"]["gain_db"] == 24.0 and isinstance(v["tracce"]["1"]["gain_db"], float)
    assert v["tracce"]["1"]["hpf"]["pendenza"] == 24 and isinstance(v["tracce"]["1"]["hpf"]["pendenza"], int)
    assert v["master"]["lufs"] is None


def test_eq_e_automazione():
    p = con("tracce.1.eq", [{"tipo": "notch", "freq": 50, "q": 18}, {"freq": 19}])
    p["tracce"]["2"]["automazione"] = [{"t": 1, "db": 0}, {"t": 1, "db": 1}]
    with pytest.raises(ErroreSchema) as e:
        schema.valida(p, RUOLI)
    assert campi(e) == {"tracce.1.eq[1].freq", "tracce.2.automazione"}
    with pytest.raises(ErroreSchema) as e:
        schema.valida(con("tracce.1.automazione", [{"t": 1}]), RUOLI)
    assert campi(e) == {"tracce.1.automazione[0].db"}
    ok = schema.valida(con("tracce.1.automazione", [{"t": 0, "db": -60}, {"t": 1.5, "db": 12}]), RUOLI)
    assert len(ok["tracce"]["1"]["automazione"]) == 2


def test_traccia_estranea_abbina_e_ingresso_non_toccato():
    p = schema.predefiniti(RUOLI)
    p["tracce"]["99"] = p["tracce"]["1"]
    with pytest.raises(ErroreSchema) as e:
        schema.valida(p, RUOLI)
    assert campi(e) == {"tracce.99"}
    with pytest.raises(ErroreSchema) as e:
        schema.valida(con("master.abbina.attivo", True), RUOLI)
    assert campi(e) == {"master.abbina.riferimento_id"}
    q = {"tracce": {"1": {"pan": 1}}}
    prima = copy.deepcopy(q)
    schema.valida(q, RUOLI)
    assert q == prima
    for cattivo in (None, [], "x", 3):
        with pytest.raises(ErroreSchema):
            schema.valida(cattivo, RUOLI)


def test_troppi_errori_hanno_un_tetto():
    with pytest.raises(ErroreSchema) as e:
        schema.valida({f"x{i}": 1 for i in range(1000)}, RUOLI)
    assert len(e.value.errori) == schema.TETTO_ERRORI


def test_riallinea():
    p = con("tracce.1.gain_db", -3)
    v = schema.riallinea(p, {1: "voce", 7: "batteria"})
    assert set(v["tracce"]) == {"1", "7"} and v["tracce"]["1"]["gain_db"] == -3
    assert v["tracce"]["7"]["mute"] is True and v["tracce"]["1"]["mute"] is False


def test_lavori():
    v = schema.valida_lavoro
    assert v("automix", {"brano_id": 3}) == {"brano_id": 3, "stili": ["naturale", "calda", "moderna"], "riferimento_id": None, "usa_gusto": True}
    assert v("pulisci", {"traccia_id": 1, "clic": True})["rumore"]["metodo"] == "spettrale"
    assert v("crea_brano", {"brano_id": 1, "ritagli": [{"sorgente_id": 1}]})["ritagli"][0] == {
        "sorgente_id": 1, "da": 0, "a": None, "ruolo": "mix_stereo", "nome": None}
    cattivi = [("boh", {}), (None, {}), ("rendi", {}), ("rendi", None), ("rendi", {"versione_id": "1"}), ("rendi", {"versione_id": 1, "x": 1}),
               ("esporta", {"versione_id": 1}), ("esporta", {"versione_id": 1, "formato": "exe"}), ("pulisci", {"traccia_id": 1}),
               ("pulisci", {"traccia_id": 1, "rumore": {"attivo": True, "profilo_da": 1}}), ("sottrai", {"completo_id": 1, "strumentale_id": 1}),
               ("automix", {"brano_id": 1, "stili": []}), ("automix", {"brano_id": 1, "stili": ["calda", "calda"]}),
               ("crea_brano", {"brano_id": 1, "ritagli": []}), ("crea_brano", {"brano_id": 1, "ritagli": [{"sorgente_id": 1, "da": 5, "a": 5}]}),
               ("crea_brano", {"brano_id": 1, "ritagli": [{"sorgente_id": 1, "da": 0, "a": 86401}]}),
               ("trova_brani", {"sorgente_id": 1, "durata_min_s": 300, "durata_max_s": 200}), ("separa", {"traccia_id": 1, "parti": 5})]
    for tipo, p in cattivi:
        with pytest.raises(ErroreSchema):
            v(tipo, p)


def test_esporta_e_json_coi_predefiniti_nei_limiti():
    e = schema.esporta()
    json.dumps(e, allow_nan=False)

    def gira(d):
        if d["tipo"] == "numero" and d["predefinito"] is not None:
            assert d["min"] <= d["predefinito"] <= d["max"], d
        if d["tipo"] == "scelta":
            assert d["predefinito"] in d["valori"], d
        for c in d.get("campi", {}).values():
            gira(c)
        if "elemento" in d:
            gira(d["elemento"])
    gira(e["parametri"])
    for x in e["lavori"].values():
        gira(x)


def test_filtri_rbj():
    r = lambda t, f, g=0.0, q=1.0, a=1000.0: filtri.risposta_db(filtri.biquad(t, f, g, q), a)     # noqa: E731
    assert r("campana", 1000, 6, 2) == pytest.approx(6, abs=1e-6)
    assert r("scaffale_basso", 1000, 6, a=1) == pytest.approx(6, abs=1e-3) and r("scaffale_basso", 1000, 6, a=23990) == pytest.approx(0, abs=1e-3)
    assert r("scaffale_alto", 1000, -6, a=1) == pytest.approx(0, abs=1e-3) and r("scaffale_alto", 1000, -6, a=23990) == pytest.approx(-6, abs=1e-3)
    assert r("scaffale_basso", 1000, 6) == pytest.approx(3, abs=1e-6) and r("notch", 1000) < -150
    for pend in (12, 24):
        for tipo, sotto in (("passa_alto", 125.0), ("passa_basso", 8000.0)):
            f = filtri.biquad_filtro(tipo, 1000, pend)
            assert sum(filtri.risposta_db(b, 1000) for b in f) == pytest.approx(-3.01, abs=0.01)
            assert sum(filtri.risposta_db(b, sotto) for b in f) == pytest.approx(-3 * pend, abs=5)
    # valori di riferimento calcolati a mano dalle formule RBJ: campana 1 kHz, +6 dB, Q 1, 48 kHz
    amp, w = 10 ** (6 / 40), 2 * math.pi / 48
    al = math.sin(w) / 2
    assert filtri.biquad("campana", 1000, 6, 1)[0] == pytest.approx((1 + al * amp) / (1 + al / amp))


def test_ascolta_da_manca_nelle_versioni_vecchie():
    p = schema.predefiniti(RUOLI)
    for c in (p["tracce"]["1"], p["tracce"]["2"], *p["bus"].values(), p["master"]):
        assert c["compressore"].pop("ascolta_da_hz") == 0
    assert schema.valida(p, RUOLI) == schema.riallinea(p, RUOLI) == schema.predefiniti(RUOLI)
    assert schema.valida(con("master.compressore.ascolta_da_hz", 100), RUOLI)["master"]["compressore"]["ascolta_da_hz"] == 100
    for cattivo in (-1, 501, "100", None):
        with pytest.raises(ErroreSchema):
            schema.valida(con("master.compressore.ascolta_da_hz", cattivo), RUOLI)
