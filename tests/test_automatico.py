"""Mix automatico: difetti messi apposta nelle tracce, e si guarda se li trova, li spiega e li corregge."""
import json
import re

import numpy as np
import pytest

pytest.importorskip("numba")
from scipy.signal import butter, sosfilt  # noqa: E402

from comune import schema  # noqa: E402
from comune.errori import ErroreLavoro  # noqa: E402
from motore import analisi, automatico, effetti, io_audio, master, mixer  # noqa: E402

FS, SEC = 48000, 24


def banda(x, da, a):
    return sosfilt(butter(2, [da, a], "bandpass", fs=FS, output="sos"), x)


def strumento(cosa, seme=0, secondi=SEC):
    """Tracce mono verosimili nello spettro e nella dinamica, a 120 battiti al minuto."""
    r = np.random.default_rng(seme)
    n = secondi * FS
    x = np.zeros(n + FS)
    k = np.arange(FS // 2) / FS
    for i in range(secondi * 2):
        j, forza = i * FS // 2, r.uniform(0.35, 1.0)
        if cosa == "cassa":
            if i % 2 == 0:
                x[j:j + len(k)] += forza * (np.sin(2 * np.pi * (52 * k + 5 * (1 - np.exp(-k * 50)))) * np.exp(-k * 13) + 0.05 * r.standard_normal(len(k)) * np.exp(-k * 200))
        elif cosa == "rullante":
            if i % 2 == 1:
                x[j:j + len(k)] += forza * (0.5 * np.sin(2 * np.pi * 190 * k) * np.exp(-k * 25) + 0.4 * banda(r.standard_normal(len(k)), 300, 9000) * np.exp(-k * 20))
        elif cosa == "basso":
            f = 55 * 2 ** (r.integers(0, 8) / 12)
            x[j:j + len(k)] += forza * sum(np.sin(2 * np.pi * f * a * k) / a ** 1.5 for a in range(1, 12)) * np.exp(-k * 3) * 0.5
        elif cosa == "chitarra":
            f = 165 * 2 ** (r.integers(0, 8) / 12)
            x[j:j + len(k)] += forza * sum(np.sin(2 * np.pi * f * q * a * k + a * q) / a for a in range(1, 18) for q in (1, 1.498)) * np.exp(-k * 2) * 0.25
        elif cosa == "voce" and i % 8 < 6:
            f = 200 * 2 ** (r.integers(0, 8) / 12) * (1 + 0.006 * np.sin(2 * np.pi * 5.5 * k))
            v = sum(np.sin(2 * np.pi * np.cumsum(f * a) / FS) / a ** (0.9 if 500 < 200 * a < 3500 else 1.4) for a in range(1, 30))
            x[j:j + len(k)] += forza * v * np.hanning(len(k)) * 0.4
    x = x[:n] + 1e-5 * r.standard_normal(n)
    return x.astype(np.float32)


@pytest.fixture(scope="module")
def suoni():
    s = {k: strumento(k, i) for i, k in enumerate(("cassa", "rullante", "basso", "chitarra", "voce"))}
    s["chitarra2"] = strumento("chitarra", 77)
    return s


def tracce_da(cartella, voci):
    """[(ruolo, audio, altro)] -> righe come quelle di archivio.tracce, id da 1."""
    fuori = []
    for i, (ruolo, x, *altro) in enumerate(voci, 1):
        f = cartella / f"{i}.wav"
        io_audio.scrivi(f, (x[:, None] if x.ndim == 1 else x).astype(np.float32))
        fuori.append({"id": i, "nome": f"{ruolo} {i}", "ruolo": ruolo, "origine": "ritaglio", "madre_id": None, "dettagli": None, "creato": 1000.0 * i,
                      "percorso": f, **(altro[0] if altro else {})})
    return fuori


def valore(p, campo):
    for pezzo in re.findall(r"[^.\[\]]+", campo):
        p = p[int(pezzo)] if isinstance(p, list) else p[pezzo]
    return p


def controlla(fatte, tracce):
    """Quello che vale sempre: parametri validi, motivi leggibili e che dicono il valore vero."""
    ruoli = {t["id"]: t["ruolo"] for t in tracce}
    for v in fatte:
        assert schema.valida(v["parametri"], ruoli) == v["parametri"]
        json.dumps(v, allow_nan=False)
        chi = {m["traccia"] for m in v["motivi"]}
        assert {t["id"] for t in tracce} <= chi and "master" in chi
        for m in v["motivi"]:
            assert set(m) == {"traccia", "cosa", "campo", "valore", "unita", "perche", "misura"}
            assert len(m["perche"]) > 15
            vero = valore(v["parametri"], m["campo"])
            assert (len(vero) if isinstance(vero, list) else vero) == m["valore"], m


def rendi(v, tracce):
    x = mixer.mixa({t["id"]: t["percorso"] for t in tracce}, v["parametri"])
    y, info = master.masterizza(x, v["parametri"]["master"])
    return y, master.misura(y), info


@pytest.fixture(scope="module")
def gruppo(suoni, tmp_path_factory):
    # livelli di registrazione a caso: l'equilibrio lo deve fare il programma
    livelli = {"cassa": 0.9, "rullante": 0.1, "basso": 0.05, "chitarra": 0.6, "chitarra2": 0.2, "voce": 0.08}
    tracce = tracce_da(tmp_path_factory.mktemp("gruppo"), [(k.rstrip("2"), a * suoni[k]) for k, a in livelli.items()])
    return tracce, {v["stile"]: v for v in automatico.automix(tracce, list(schema.STILI))}


def test_multitraccia(gruppo):
    tracce, fatte = gruppo
    controlla(fatte.values(), tracce)
    for v in fatte.values():
        p = v["parametri"]["tracce"]
        # volumi: la voce torna davanti qualunque fosse il livello di registrazione
        dopo = {t["ruolo"] + str(t["id"]): analisi.misura_traccia(io_audio.leggi(t["percorso"]))["lufs"] + p[str(t["id"])]["gain_db"] for t in tracce}
        assert max(dopo, key=dopo.get).startswith("voce") or v["stile"] == "moderna"
        assert max(dopo.values()) - min(dopo.values()) < 14
        assert [p[str(i)]["pan"] for i in (1, 2, 3, 6)] == [0, 0, 0, 0] and p["4"]["pan"] == -p["5"]["pan"] != 0
        assert all(t["hpf"]["attivo"] for t in p.values()) and p["3"]["hpf"]["freq"] < 46 < p["6"]["hpf"]["freq"]


def test_tre_caratteri_diversi_davvero(gruppo):
    """Si rendono e si misurano: non basta che i numeri nei parametri siano diversi."""
    tracce, fatte = gruppo
    m, tono = {}, {}
    for s, v in fatte.items():
        audio, m[s], info = rendi(v, tracce)
        assert m[s]["picco_vero_db"] <= -0.9 and abs(m[s]["lufs"] - v["parametri"]["master"]["lufs"]) < 1.0, (s, m[s], info)
        d = dict(zip(analisi.TERZI, analisi.spettro(audio)["db"]))
        tono[s] = np.mean([d[f] for f in (8000, 10000, 12500)]) - np.mean([d[f] for f in (100, 125, 160, 200)])
    assert m["naturale"]["lufs"] < m["calda"]["lufs"] - 0.5 < m["moderna"]["lufs"] - 1
    assert m["naturale"]["cresta_db"] > m["moderna"]["cresta_db"] + 2
    assert tono["calda"] < tono["moderna"] - 2
    p = {s: v["parametri"] for s, v in fatte.items()}
    assert len({p[s]["riverbero"]["tipo"] + str(p[s]["riverbero"]["decadimento_s"]) for s in p}) == 3
    assert not any(t["saturazione"]["attivo"] for t in p["naturale"]["tracce"].values()) and any(t["saturazione"]["attivo"] for t in p["calda"]["tracce"].values())
    assert p["moderna"]["eco"]["tempo_ms"] == pytest.approx(250, abs=6)          # un ottavo a 120
    assert p["moderna"]["tracce"]["6"]["mandate"]["eco_db"] > -60 >= p["naturale"]["tracce"]["6"]["mandate"]["eco_db"]


def test_mascheramento_imposto(suoni, tmp_path):
    """La chitarra copre la voce a 2 kHz: il taglio cade lì, sulla chitarra e non sulla voce. Senza, niente taglio."""
    def tagli(chitarra, nome):
        (tmp_path / nome).mkdir()
        t = tracce_da(tmp_path / nome, [("voce", suoni["voce"]), ("chitarra", chitarra)])
        v = automatico.automix(t, ["moderna"])[0]
        controlla([v], t)
        eq = v["parametri"]["tracce"]["2"]["eq"]
        trovati = [(int(m["campo"].split("[")[1].split("]")[0]), m) for m in v["motivi"] if m["cosa"].startswith("Lascia spazio") and m["traccia"] == 2]
        assert not [m for m in v["motivi"] if m["cosa"].startswith("Lascia spazio") and m["traccia"] == 1]
        return [(eq[i]["freq"], eq[i]["gain_db"], m) for i, m in trovati]
    r = np.random.default_rng(0)
    invadente = suoni["chitarra"] * 0.15 + 0.5 * banda(r.standard_normal(len(suoni["chitarra"])), 1700, 2400).astype(np.float32)
    trovati = tagli(invadente, "copre")
    assert trovati and 1500 <= trovati[0][0] <= 2700 and trovati[0][1] <= -1.5
    assert trovati[0][2]["misura"]["valore"] > 40 and "«voce 1»" in trovati[0][2]["perche"]
    assert not tagli(banda(suoni["chitarra"], 80, 350).astype(np.float32), "non_copre")


def test_risonanza_e_ripresa_scura(suoni, tmp_path):
    r = np.random.default_rng(1)
    scatola = suoni["chitarra"] + 0.8 * banda(r.standard_normal(len(suoni["chitarra"])), 610, 650).astype(np.float32)
    t = tracce_da(tmp_path, [("voce", sosfilt(butter(2, 900, fs=FS, output="sos"), suoni["voce"])), ("chitarra", scatola)])
    v = automatico.automix(t, ["calda"])[0]
    controlla([v], t)
    assert any(abs(b["freq"] - 630) < 40 and b["gain_db"] < -1 for b in v["parametri"]["tracce"]["2"]["eq"])
    assert any(m["cosa"] == "Più presenza" and m["traccia"] == 1 for m in v["motivi"])


# ------------------------------------------------------------------------------ che cosa suona
def _t(i, madre=None, origine="ritaglio", creato=0.0, **d):
    return {"id": i, "nome": f"t{i}", "ruolo": "altro", "origine": origine, "madre_id": madre, "creato": creato, "dettagli": d or None}


def test_mai_due_volte_lo_stesso_suono():
    suona = lambda t: sorted(x["id"] for x in automatico.scegli(t)[0])       # noqa: E731
    parti = [_t(i, 1, "separazione", 100.0 + i / 100) for i in (2, 3, 4, 5)]
    assert suona([_t(1)]) == [1]
    assert suona([_t(1), *parti]) == [2, 3, 4, 5]
    sei = [_t(i, 1, "separazione", 900.0 + i / 100) for i in range(6, 12)]
    assert suona([_t(1), *parti, *sei]) == list(range(6, 12))               # separata due volte: vale l'ultima
    assert suona([_t(1), *parti, _t(20, 2, "pulizia", 950.0)]) == [3, 4, 5, 20]     # una parte ripulita
    assert suona([_t(1), *parti, _t(20, 1, "pulizia", 950.0)]) == [20]              # l'originale ripulito dopo
    assert suona([_t(1), *parti, _t(20, 2, "pulizia", 200.0), _t(30, 1, "pulizia", 950.0)]) == [30]
    assert suona([_t(1), _t(2, None, "sottrazione", 5.0, sottrazione={"credibile": False})]) == [1]
    assert suona([_t(1), _t(2), _t(3, 1, "sottrazione", 5.0, sottrazione={"credibile": True})]) == [2, 3]
    assert suona([_t(5, 99)]) == [5]                                        # la madre è stata cancellata
    tutte, mute, _ = automatico.scegli([_t(1), *parti, *sei])
    assert len(tutte) + len({t["id"] for t, _ in mute}) == 11


def test_parti_separate_mano_leggera(suoni, tmp_path):
    x = {"batteria": suoni["cassa"] * 0.5 + suoni["rullante"] * 0.4, "basso": suoni["basso"] * 0.5, "voce": suoni["voce"] * 0.05, "altro": suoni["chitarra"] * 0.3,
         "tastiera": suoni["chitarra2"] * 4e-3}
    sep = {"origine": "separazione", "madre_id": 1, "creato": 5000.0}
    t = tracce_da(tmp_path, [("mix_stereo", sum(x.values())), *[(k, np.stack([v, v * 0.9], 1), sep) for k, v in x.items()]])
    fatte = automatico.automix(t, list(schema.STILI))
    controlla(fatte, t)
    for v in fatte:
        p = v["parametri"]["tracce"]
        assert p["1"]["mute"] and not any(p[str(i)]["mute"] for i in range(2, 7))
        assert any("due volte" in m["perche"] for m in v["motivi"] if m["traccia"] == 1)
        volumi = [p[str(i)]["gain_db"] for i in range(2, 7)]
        assert max(volumi) - min(volumi) <= 8.1                             # la voce era sepolta: su, ma non di 20 dB
        assert volumi[2] == max(volumi) > min(volumi) + 1
        for i in range(2, 7):
            c = p[str(i)]
            assert not c["gate"]["attivo"] and c["pan"] == 0 and c["compressore"]["rapporto"] <= 4
            assert not c["compressore"]["attivo"] or c["compressore"]["rapporto"] <= 2
            assert not [b for b in c["eq"] if b["gain_db"] > 1.01]
        assert any("quasi vuota" in m["perche"] for m in v["motivi"] if m["traccia"] == 6)


def test_solo_uno_stereo(suoni, tmp_path):
    """Il caso più comune: un live a due canali. Ritocchi da master, e niente riverbero sopra tutto."""
    s = [suoni[k] for k in ("cassa", "rullante", "basso", "chitarra", "voce", "chitarra2")]
    x = np.stack([s[0] + s[1] + s[2] + 0.6 * s[3] + s[4], s[0] + s[1] + s[2] + 0.6 * s[5] + s[4]], 1) * 0.15
    x = sosfilt(butter(1, 1500, fs=FS, output="sos"), x, axis=0)            # ripresa scura
    t = tracce_da(tmp_path, [("mix_stereo", x)])
    fatte = automatico.automix(t, list(schema.STILI))
    controlla(fatte, t)
    for v in fatte:
        c, m = v["parametri"]["tracce"]["1"], v["parametri"]["master"]
        assert c["mandate"] == {"riverbero_db": -60, "eco_db": -60} and not c["compressore"]["attivo"] and not c["gate"]["attivo"]
        assert all(abs(b["gain_db"]) <= 3 for b in c["eq"] + m["eq"])
        assert not m["compressore"]["attivo"] or m["compressore"]["rapporto"] <= 2.5
        assert any(b["freq"] >= 3000 and b["gain_db"] > 0.5 for b in m["eq"])       # riapre
        _, misure, _ = rendi(v, t)
        assert misure["picco_vero_db"] <= -0.9


def test_mixer_e_sala(suoni, tmp_path):
    """Dal mixer solo voce e basso, dalla sala tutto: la sala sta sotto, ma più su se porta lei la batteria."""
    pieno = (suoni["cassa"] + suoni["rullante"]) * 0.4
    r = np.random.default_rng(2)
    piatti = np.zeros(len(pieno), np.float32)
    for i in range(0, len(piatti) - 6000, FS // 4):
        piatti[i:i + 6000] += (0.1 * r.standard_normal(6000) * np.exp(-np.arange(6000) / 1500)).astype(np.float32)
    voce = suoni["voce"] * 0.3 + suoni["basso"] * 0.3
    sala = 0.3 * (0.5 * voce + pieno + piatti)
    volumi = []
    for nome, mixer_ in (("senza", voce + 0.001 * r.standard_normal(len(voce)).astype(np.float32)), ("con", voce + pieno + piatti)):
        (tmp_path / nome).mkdir()
        t = tracce_da(tmp_path / nome, [("mix_stereo", mixer_), ("ambiente", sala)])
        v = automatico.automix(t, ["naturale"])[0]
        controlla([v], t)
        p = v["parametri"]["tracce"]
        dopo = [analisi.misura_traccia(io_audio.leggi(q["percorso"]))["lufs"] + p[str(q["id"])]["gain_db"] for q in t]
        volumi.append(dopo[1] - dopo[0])
        assert not p["2"]["mute"] and dopo[1] < dopo[0]
    assert volumi[0] > volumi[1] + 3


def test_due_stereo_quasi_uguali(suoni, tmp_path):
    base = suoni["cassa"] + suoni["basso"] + suoni["chitarra"]
    t = tracce_da(tmp_path, [("mix_stereo", 0.2 * (base + 0.5 * suoni["voce"])), ("mix_stereo", 0.2 * base)])
    v = automatico.automix(t, ["naturale"])[0]
    controlla([v], t)
    assert [v["parametri"]["tracce"][i]["mute"] for i in ("1", "2")].count(True) == 1


def test_controfase(suoni, tmp_path):
    pan = suoni["cassa"] + suoni["rullante"] * 0.5
    t = tracce_da(tmp_path, [("panoramici", np.stack([pan, pan], 1)), ("cassa", -suoni["cassa"]), ("voce", suoni["voce"])])
    v = automatico.automix(t, ["naturale"])[0]
    controlla([v], t)
    assert [v["parametri"]["tracce"][i]["inverti_fase"] for i in ("1", "2", "3")] == [False, True, False]


def test_gusto(gruppo):
    tracce, fatte = gruppo
    g = lambda v: {"valore": v, "mediana": v * 1.5, "osservazioni": 6, "unita": "dB"}       # noqa: E731
    con = automatico.automix(tracce, ["naturale"], gusto={"voce": {"volume_db": g(2.0), "bassi_db": g(-1.5), "riverbero_db": g(3.0)},
                                                          "master": {"alti_db": g(1.4), "larghezza": g(0.1)}, "tastiera": {"volume_db": g(3.0)}})[0]
    controlla([con], tracce)
    a, b = fatte["naturale"]["parametri"], con["parametri"]
    assert b["tracce"]["6"]["gain_db"] - a["tracce"]["6"]["gain_db"] == pytest.approx(2.0, abs=0.11)
    assert b["tracce"]["6"]["mandate"]["riverbero_db"] - a["tracce"]["6"]["mandate"]["riverbero_db"] == pytest.approx(3.0, abs=0.11)
    assert a["tracce"]["1"]["gain_db"] == b["tracce"]["1"]["gain_db"]
    assert sum("gusto" in m["cosa"] for m in con["motivi"]) >= 3


def test_riferimento(suoni, gruppo, tmp_path):
    tracce, _ = gruppo
    io_audio.scrivi(tmp_path / "rif.wav", 0.2 * (suoni["voce"] + suoni["basso"])[:, None])
    con = automatico.automix(tracce, ["moderna", "naturale"], tmp_path / "rif.wav", 9)
    controlla(con, tracce)
    assert all(v["parametri"]["master"]["abbina"]["riferimento_id"] == 9 and v["parametri"]["master"]["abbina"]["attivo"] for v in con)
    assert con[0]["parametri"]["master"]["abbina"]["intensita"] > con[1]["parametri"]["master"]["abbina"]["intensita"]


def test_vuote_e_annullo(suoni, tmp_path):
    zitta = np.zeros(SEC * FS, np.float32)
    t = tracce_da(tmp_path, [("voce", suoni["voce"]), ("basso", zitta)])
    v = automatico.automix(t, ["naturale"])[0]
    controlla([v], t)
    assert v["parametri"]["tracce"]["2"]["mute"]
    with pytest.raises(ErroreLavoro):
        automatico.automix(t[1:], ["naturale"])

    def ferma(f, m=""):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        automatico.automix(t, ["naturale"], avanza=ferma)
    passi = []
    automatico.automix(t, list(schema.STILI), avanza=lambda f, m="": passi.append(f))
    assert passi == sorted(passi) and passi[-1] == 1.0


# ------------------------------------------------------------------------------ difetti trovati e corretti
def test_la_sala_non_cancella_i_bassi(tmp_path):
    """Stessa esecuzione dal mixer e in sala, in pari: aggiungere la sala non deve svuotare fra 63 e 200 Hz."""
    r = np.random.default_rng(5)
    n = SEC * FS
    basso = banda(r.standard_normal(n), 60, 220) * 0.5
    resto = banda(r.standard_normal(n), 300, 6000) * 0.25
    mixer_ = (0.4 * (basso + resto)).astype(np.float32)
    sala = (0.4 * (0.9 * basso + 1.1 * banda(r.standard_normal(n), 25, 50) + 0.8 * resto + 0.1 * r.standard_normal(n))).astype(np.float32)
    t = tracce_da(tmp_path, [("mix_stereo", mixer_), ("ambiente", sala)])
    for v in automatico.automix(t, list(schema.STILI)):
        controlla([v], t)
        p = json.loads(json.dumps(v["parametri"]))
        con = mixer.mixa({q["id"]: q["percorso"] for q in t}, p, 2, 20)
        p["tracce"]["2"]["mute"] = True
        senza = mixer.mixa({q["id"]: q["percorso"] for q in t}, p, 2, 20)
        assert (automatico._bassi(con) - automatico._bassi(senza)).min() > -0.8, v["stile"]


def test_il_compressore_toglie_quello_che_dice(gruppo):
    tracce, fatte = gruppo
    visti = 0
    for v in fatte.values():
        for m in v["motivi"]:
            if m["cosa"] != "Compressore" or m["traccia"] == "master":
                continue
            detto = float(re.search(r"([\d,]+) dB in meno sui più forti, misurati", m["perche"])[1].replace(",", "."))
            q, x = v["parametri"]["tracce"][str(m["traccia"])], io_audio.leggi(next(t["percorso"] for t in tracce if t["id"] == m["traccia"]))
            x = effetti.eq(effetti.filtro(x, q["hpf"], "passa_alto"), q["eq"])
            y = effetti.compressore(x, {**q["compressore"], "trucco_db": 0.0})[0]
            passi = np.arange(0, len(x), 2400)
            forti = automatico._blocchi_forti(x)[1]
            vero = 10 * np.log10(np.add.reduceat((x ** 2).sum(axis=1), passi) / (np.add.reduceat((y ** 2).sum(axis=1), passi) + 1e-12))[forti].mean()
            assert detto == pytest.approx(vero, abs=0.4), (v["stile"], m)
            assert q["compressore"]["trucco_db"] <= max(vero, 0) + 0.2
            visti += 1
    assert visti >= 4


def test_calda_resta_piu_scura_col_riferimento(suoni, tmp_path):
    x = sum(suoni[k] for k in ("cassa", "rullante", "basso", "chitarra", "voce")) * 0.2
    x = (x + 0.02 * np.random.default_rng(1).standard_normal(len(x))).astype(np.float32)
    t = tracce_da(tmp_path, [("mix_stereo", x)])
    rif = tracce_da(tmp_path / "..", [("mix_stereo", np.roll(x, FS))])[0]["percorso"]
    alti = {}
    for v in automatico.automix(t, ["naturale", "calda"], rif, 9):
        y = master.masterizza(mixer.mixa({1: t[0]["percorso"]}, v["parametri"]), v["parametri"]["master"], rif)[0]
        s = np.array(analisi.misura_traccia(y)["spettro"]["db"])
        c = automatico.CENTRI
        alti[v["stile"]] = s[c >= 8000][:4].mean() - s[(c >= 500) & (c <= 2000)].mean()
    assert alti["calda"] < alti["naturale"] - 0.7, alti


def test_fader_di_un_brano_di_ore(monkeypatch):
    """Troppi punti: l'automazione diventa meno fine, ma arriva fino in fondo (non si tronca la coda)."""
    from types import SimpleNamespace
    monkeypatch.setattr(automatico.schema, "AUTOMAZIONE_MAX_PUNTI", 60)
    lufs = -20 + np.random.default_rng(1).uniform(-8, 8, 400)
    c = SimpleNamespace(id=1, ruolo="voce", separata=False, lufs=-20.0, energia=np.repeat(10 ** ((lufs + 0.691) / 10), 30))
    traccia, detti = {}, []
    finto = SimpleNamespace(car={"automazione": 0.5}, canali=[c], t=lambda _: traccia, motivi=lambda *a: detti.append(a))
    automatico._Versione.cavalca(finto)
    p = traccia["automazione"]
    assert 10 < len(p) <= 60 and p[-1]["t"] > 1150 and detti[0][3] == len(p)


@pytest.fixture(scope="module")
def mono_e_doppia(suoni, tmp_path_factory):
    """Le stesse tracce in mono e in stereo già a 0,7071 per lato: al mixer sono lo stesso suono."""
    fatte = []
    for nome, giro in (("mono", lambda x: x), ("doppia", lambda x: np.stack([x, x], 1) * np.float32(0.5 ** 0.5))):
        t = tracce_da(tmp_path_factory.mktemp(nome), [(k, a * giro(suoni[k])) for k, a in (("cassa", 0.6), ("rullante", 0.3), ("basso", 0.3), ("voce", 0.3))])
        fatte.append((t, automatico.automix(t, list(schema.STILI))))
        controlla(fatte[-1][1], t)
    return fatte


def test_mono_come_al_mixer(mono_e_doppia):
    for a, b in zip(mono_e_doppia[0][1], mono_e_doppia[1][1]):
        m, d = a["parametri"], b["parametri"]
        for via in ("compressore.soglia_db", "saturazione.drive_db", "lufs"):
            assert valore(m["master"], via) == pytest.approx(valore(d["master"], via), abs=0.2), (a["stile"], via)
        assert m["bus"]["batteria"]["compressore"]["soglia_db"] == pytest.approx(d["bus"]["batteria"]["compressore"]["soglia_db"], abs=0.2), a["stile"]


def test_deesser_ascolta_dopo_eq_e_compressore(suoni, tmp_path, monkeypatch):
    """Il gusto alza gli alti di 6 dB: anche la soglia sale, meno quello che il compressore toglie alle esse."""
    x = suoni["voce"] * 0.2
    r = np.random.default_rng(3)
    for i in range(FS // 2, len(x) - 9600, FS):
        x[i:i + 4800] += (0.25 * np.hanning(4800) * banda(r.standard_normal(4800), 6000, 9000)).astype(np.float32)
    t = tracce_da(tmp_path, [("voce", x)])
    g = {"voce": {"alti_db": {"valore": 6.0, "mediana": 6.0, "osservazioni": 6, "unita": "dB"}}}
    senza, con = (automatico.automix(t, ["naturale"], gusto=k)[0] for k in (None, g))
    controlla([senza, con], t)
    s, c = (v["parametri"]["tracce"]["1"] for v in (senza, con))
    assert s["deesser"]["attivo"] and c["deesser"]["soglia_db"] > s["deesser"]["soglia_db"] + 3
    for p in (s, c):                                    # soglia = 6 dB sotto le esse che arrivano davvero al de-esser
        y = effetti.compressore(effetti.eq(effetti.filtro(x[:, None], p["hpf"], "passa_alto"), p["eq"]), p["compressore"])[0]
        v = automatico._picchi(x[:, None])
        esse = np.percentile(automatico._picchi(sosfilt(automatico._SIBILO, y, axis=0))[v > v.max() - 40], 97)
        assert p["deesser"]["soglia_db"] == pytest.approx(esse - 6, abs=1)


def test_deesser_brano_con_ritornello_forte(suoni, tmp_path):
    """La soglia vale per tutto il brano, non solo per il mezzo minuto più forte che si usa come prova."""
    x = suoni["voce"] * 0.2
    r = np.random.default_rng(3)
    for i in range(FS // 2, len(x) - 9600, FS):
        x[i:i + 4800] += (0.25 * np.hanning(4800) * banda(r.standard_normal(4800), 6000, 9000)).astype(np.float32)
    x = np.concatenate([x * 0.4, x * 0.4, x, x, x * 0.4, x * 0.4, x * 0.4]).astype(np.float32)
    t = tracce_da(tmp_path, [("voce", x)])
    for v in automatico.automix(t, ["naturale", "calda", "moderna"]):
        p = v["parametri"]["tracce"]["1"]
        y = effetti.compressore(effetti.eq(effetti.filtro(x[:, None], p["hpf"], "passa_alto"), p["eq"]), p["compressore"])[0]
        forte = automatico._picchi(x[:, None])
        esse = np.percentile(automatico._picchi(sosfilt(automatico._SIBILO, y, axis=0))[forte > forte.max() - 40], 97)
        assert p["deesser"]["soglia_db"] == pytest.approx(esse - 6, abs=1.5), v["stile"]


def test_abbina_non_promette_il_volume(suoni, tmp_path):
    t = tracce_da(tmp_path, [("voce", suoni["voce"] * 0.2)])
    m = next(m for m in automatico.automix(t, ["naturale"], t[0]["percorso"], 9)[0]["motivi"] if m["cosa"] == "Abbina al riferimento")
    assert "timbro e livello" not in m["perche"] and "«Volume finale»" in m["perche"]


def test_colla_non_ascolta_la_cassa(mono_e_doppia):
    """Solo il master ha il filtro, e la soglia toglie quello che si voleva scegliendo i colpi che il rivelatore sente."""
    for v in mono_e_doppia[0][1]:
        p = v["parametri"]
        assert p["master"]["compressore"]["attivo"] and p["master"]["compressore"]["ascolta_da_hz"] == 100
        assert not any(q["compressore"]["ascolta_da_hz"] for q in [*p["tracce"].values(), *p["bus"].values()])


def test_soglia_sui_colpi_sentiti():
    """Cassa forte e chitarra piano: i blocchi della cassa non fanno scattare il rivelatore filtrato, quindi non si contano."""
    n, i = 10 * FS, np.arange(10 * FS)
    k = np.arange(9600) / FS
    x = 0.1 * np.sin(2 * np.pi * 1000 * i / FS) * (0.4 + 0.6 * ((i // 12000) % 4 == 1))
    for j in range(0, n - 9600, FS // 2):
        x[j:j + 9600] += 0.8 * np.sin(2 * np.pi * 45 * k) * np.exp(-k * 15)
    p = {"attivo": True, "soglia_db": 0.0, "rapporto": 2.0, "attacco_ms": 10.0, "rilascio_ms": 80.0, "ginocchio_db": 6.0, "trucco_db": 0.0, "mix": 1.0,
         "ascolta_da_hz": 100.0}
    soglia, tolti, _ = automatico._cerca_soglia(x[:, None].astype(np.float32), p, 1.0)
    assert tolti == pytest.approx(1.0, abs=0.15) and -30 < soglia < -18, (soglia, tolti)


def _batteria(distanze, seme=3):
    """Cassa e rullante da vicino, panoramici che li sentono dopo, con rimbalzi della stanza, piatti e fruscio."""
    r = np.random.default_rng(seme)
    n = 20 * FS
    vicini = {}
    for nome, hz, dec, passo, sfasa in (("cassa", 55, 0.12, 1.0, 0.0), ("rullante", 190, 0.08, 1.0, 0.5)):
        x = np.zeros(n)
        for j in range(20):
            i, u = int((j * passo + sfasa + r.uniform(-.01, .01) + 0.1) * FS), np.arange(FS // 3) / FS
            if i + len(u) < n:
                x[i:i + len(u)] += r.uniform(.6, 1) * (np.sin(2 * np.pi * hz * u) * np.exp(-u / dec) + 0.5 * r.standard_normal(len(u)) * np.exp(-u / 0.006))
        vicini[nome] = x
    sopra = 0.02 * r.standard_normal(n)
    for nome, ms in distanze.items():
        for quanto, piu in ((0.4, 0.0), (0.12, 3.1), (0.1, 7.3), (-0.08, 11.9)):
            d = round((ms + piu) * 48)
            sopra[d:] += quanto * vicini[nome][:n - d]
    con_rientri = {"cassa": vicini["cassa"] + 0.08 * vicini["rullante"], "rullante": vicini["rullante"] + 0.1 * vicini["cassa"]}
    return [automatico.Canale(str(i), k, k, None, False, str(i), estratto=x[:, None].astype(np.float32))
            for i, (k, x) in enumerate({**con_rientri, "panoramici": sopra}.items())]


def test_microfoni_della_batteria_in_pari():
    canali = _batteria({"cassa": 5.2, "rullante": 3.4})
    prima = {c.id: c.estratto.copy() for c in canali}
    t = automatico._tempi(canali)
    assert abs(t["0"][0] - 5.2) < 0.06 and abs(t["1"][0] - 3.4) < 0.06, t
    somma = lambda c: float((sosfilt(butter(2, [40, 250], "bandpass", fs=FS, output="sos"), (c[0] + 2 * c[2])[:, 0]) ** 2).sum())     # noqa: E731
    assert somma([c.estratto for c in canali]) > somma([prima[c.id] for c in canali])


def test_tempi_non_inventati():
    """Due suoni senza niente in comune, o già in pari: nessun ritardo."""
    canali = _batteria({"cassa": 5.2, "rullante": 3.4})
    canali[2].estratto = np.random.default_rng(9).standard_normal(canali[2].estratto.shape).astype(np.float32) * 0.1
    assert automatico._tempi(canali) == {}
    assert automatico._tempi(_batteria({"cassa": 0.0, "rullante": 0.0})) == {}
