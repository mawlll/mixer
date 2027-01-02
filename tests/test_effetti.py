"""Effetti: misure vere contro le formule, contro i vettori e contro il riferimento scritto in Python semplice."""
import importlib.util
import json
import math
from pathlib import Path

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("numba")

from comune.filtri import risposta_db, risposta_eq_db, biquad_filtro  # noqa: E402
from comune.schema import predefiniti_traccia, predefiniti  # noqa: E402
from motore import effetti as e  # noqa: E402

VETTORI = Path(__file__).parent / "vettori"
_s = importlib.util.spec_from_file_location("genera", VETTORI / "genera.py")
genera = importlib.util.module_from_spec(_s)
_s.loader.exec_module(genera)
FS = 48000


def seno(hz, secondi=1.0, amp=0.5, canali=2):
    t = np.arange(round(secondi * FS)) / FS
    return np.repeat((amp * np.sin(2 * np.pi * hz * t))[:, None], canali, axis=1).astype(np.float32)


def rumore(secondi=1.0, amp=0.3, canali=2, seme=1):
    return (np.random.default_rng(seme).normal(0, amp, (round(secondi * FS), canali))).astype(np.float32)


def db(x):
    return 20 * np.log10(np.maximum(np.abs(x), 1e-12))


def stadio(effetto, p):
    return {"compressore": lambda: e.Compressore(p), "gate": lambda: e.Gate(p), "deesser": lambda: e.Deesser(p),
            "saturazione": lambda: e.Saturazione(p, sovracampiona=False), "larghezza": lambda: e.Larghezza(p["larghezza"]),
            "mono_sotto": lambda: e.MonoSotto(p["mono_sotto_hz"]), "pan": lambda: e.Pan(p["pan"]),
            "volume": lambda: e.Volume(p["gain_db"], p["automazione"]), "eco": lambda: e.Eco(p)}[effetto]()


# ------------------------------------------------------------------------------ vettori
@pytest.mark.parametrize("file", sorted(VETTORI.glob("*.json")), ids=lambda f: f.stem)
def test_vettori(file):
    d = json.loads(file.read_text(encoding="utf-8"))
    atteso = np.array(d["atteso"]).T
    if d["effetto"] == "impulso_riverbero":
        avuto = e.impulso_riverbero(d["parametri"])
    else:
        x = np.array(d["ingresso"]).T
        s = stadio(d["effetto"], d["parametri"])
        # come nel browser: 128 campioni per volta
        avuto = np.concatenate([s.elabora(np.array(x[i:i + 128], order="C")) for i in range(0, len(x), 128)])
    assert avuto.shape == atteso.shape
    assert np.abs(avuto - atteso).max() < 1e-8         # molto più stretto della tolleranza lasciata al browser


def test_vettori_aggiornati_e_non_banali():
    """I file corrispondono al generatore di adesso, e ogni effetto fa davvero qualcosa."""
    casi = {f"{c[0]}_{c[1]}" for c in genera.CASI}
    assert casi == {f.stem for f in VETTORI.glob("*.json")}
    for effetto, caso, _, p, canali in genera.CASI:
        d = json.loads((VETTORI / f"{effetto}_{caso}.json").read_text(encoding="utf-8"))
        assert d["parametri"] == p
        if canali == 2:
            assert np.abs(np.array(d["atteso"]) - np.array(d["ingresso"])).max() > 0.01


# ------------------------------------------------------------------------------ filtri
def risposta_misurata(funzione, freq):
    x = np.zeros((FS * 2, 1), np.float32)
    x[0] = 1
    H = np.fft.rfft(funzione(x)[:, 0].astype(np.float64))
    return [float(db(H[round(f * 2)])) for f in freq]


def test_risposta_in_frequenza_contro_formula():
    freq = [20, 50, 100, 300, 1000, 3000, 5000, 10000, 16000, 20000]
    bande = [{"attivo": True, "tipo": "campana", "freq": 1000, "gain_db": 9, "q": 2},
             {"attivo": True, "tipo": "scaffale_basso", "freq": 120, "gain_db": -6, "q": 1},
             {"attivo": True, "tipo": "scaffale_alto", "freq": 8000, "gain_db": 5, "q": 1},
             {"attivo": False, "tipo": "campana", "freq": 3000, "gain_db": 18, "q": 1},
             {"attivo": True, "tipo": "notch", "freq": 5000, "gain_db": 0, "q": 4}]
    for f, m in zip(freq, risposta_misurata(lambda x: e.eq(x, bande), freq)):
        assert max(m, -60) == pytest.approx(max(risposta_eq_db(bande, f), -60), abs=0.02), f
    for tipo, taglio in (("passa_alto", 100), ("passa_basso", 3000)):
        for pend in (12, 24):
            p = {"attivo": True, "freq": taglio, "pendenza": pend}
            mis = risposta_misurata(lambda x: e.filtro(x, p, tipo), [*freq, taglio])
            for f, m in zip([*freq, taglio], mis):
                teoria = sum(risposta_db(b, f) for b in biquad_filtro(tipo, taglio, pend))
                assert max(m, -80) == pytest.approx(max(teoria, -80), abs=0.05)
            assert mis[-1] == pytest.approx(-3.01, abs=0.02)


# ------------------------------------------------------------------------------ dinamica
COMP = {"attivo": True, "soglia_db": -20.0, "rapporto": 4.0, "attacco_ms": 10.0, "rilascio_ms": 100.0, "ginocchio_db": 0.0,
        "trucco_db": 0.0, "mix": 1.0}


@pytest.mark.parametrize("ginocchio", [0.0, 12.0])
def test_compressore_statica(ginocchio):
    p = COMP | {"ginocchio_db": ginocchio}
    for livello in (-40, -27, -24, -20, -16, -10, 0):
        x = np.full((FS, 1), e.lin(livello), np.float32)
        y, rid = e.compressore(x, p)
        o = livello + 20
        atteso = 0 if 2 * o <= -ginocchio else 0.75 * (o + ginocchio / 2) ** 2 / (2 * ginocchio) if 2 * o < ginocchio else 0.75 * o
        assert livello - db(y[-1, 0]) == pytest.approx(atteso, abs=0.01)
        assert rid == pytest.approx(atteso, abs=0.01)


def test_compressore_tempi_e_collegamento():
    x = np.full((FS, 2), 0.01, np.float32)
    x[4800:24000, 0] = 1.0                              # solo a sinistra: deve scendere anche la destra
    y, _ = e.compressore(x, COMP)
    rid = db(x[:, 1]) - db(y[:, 1])
    assert np.allclose(rid, db(x[:, 0]) - db(y[:, 0]), atol=1e-4)
    su = np.argmax(rid[4800:24000] >= 15 * (1 - math.exp(-1)))      # 63% di 15 dB
    giu = np.argmax(rid[24000:] <= 15 * math.exp(-1))
    assert su == pytest.approx(480, abs=3) and giu == pytest.approx(4800, abs=5)


def test_compressore_miscela_e_recupero():
    x = np.full((FS, 1), 1.0, np.float32)
    y, _ = e.compressore(x, COMP | {"mix": 0.5, "trucco_db": 6.0})
    assert y[-1, 0] == pytest.approx(0.5 * e.lin(6 - 15) + 0.5, abs=1e-4)
    y, _ = e.compressore(x, COMP | {"mix": 0.0, "trucco_db": 6.0})
    assert np.abs(y - x).max() < 1e-7


def test_gate_apre_tiene_chiude():
    p = {"attivo": True, "soglia_db": -30.0, "riduzione_db": 40.0, "attacco_ms": 1.0, "tenuta_ms": 100.0, "rilascio_ms": 50.0}
    x = np.full((FS * 2, 2), 0.001, np.float32)
    x[FS // 2:FS] = 0.5
    g = db(e.gate(x, p)[:, 1]) - db(x[:, 1])
    assert g[FS // 2 - 1] == pytest.approx(-40, abs=0.01)
    assert g[FS // 2 + 480] == pytest.approx(0, abs=0.05)
    scende = (np.argmax(g[FS:] < -0.05)) / 48           # inviluppo da -6 a -33 dB: 31 ms; poi 100 di tenuta
    assert 129 < scende < 134
    assert g[-1] == pytest.approx(-40, abs=0.05)


def test_deesser_prende_solo_i_sibili():
    p = {"attivo": True, "freq": 5000.0, "soglia_db": -30.0, "max_db": 6.0}
    basso = seno(300)
    assert np.abs(e.deesser(basso, p) - basso)[FS // 4:].max() < 0.003
    # divisione del primo ordine: riduzione regolare sopra il taglio, e mai un aumento da nessuna parte
    forte = p | {"soglia_db": -80.0}
    prima = 0.0
    for hz in (500, 1500, 3500, 5000, 9000, 12000, 18000):
        x = seno(hz)
        w = (np.tan(np.pi * hz / FS) / np.tan(np.pi * 5000 / FS)) ** 2
        tolti = db(e.deesser(x, forte)[FS // 2:].std()) - db(x[FS // 2:].std())
        assert tolti == pytest.approx(10 * np.log10((1 + w * e.lin(-6) ** 2) / (1 + w)), abs=0.05), hz
        assert tolti < prima, hz
        prima = tolti
    assert prima < -5.5


# ------------------------------------------------------------------------------ saturazione
@pytest.mark.parametrize("tipo", ["nastro", "valvola", "morbida"])
def test_saturazione(tipo):
    p = {"attivo": True, "tipo": tipo, "drive_db": 12.0, "mix": 1.0}
    piano = seno(1000, amp=1e-4)
    assert db(e.saturazione(piano, p)[4800:-4800].std()) == pytest.approx(db(piano[4800:-4800].std()), abs=0.02)
    # in pari: nessun ritardo residuo, a bassa frequenza uguale alla curva pura
    x = seno(200, amp=0.5)
    assert np.abs(e.saturazione(x, p) - e.saturazione(x, p, sovracampiona=False))[200:-200].max() < 1e-4
    # aliasing: seno a 9 kHz esatto (una riga), le armoniche oltre 24 kHz non devono tornare giù
    x = seno(9000, 2.0, amp=0.9, canali=1)
    fin = np.blackman(FS)

    def sporco(y):
        s = np.abs(np.fft.rfft(y[FS // 2:FS // 2 + FS, 0] * fin))
        for f in (0, 9000, 18000):
            s[max(0, f - 5):f + 6] = 0
        return float(db(s[:20000].max() / (0.45 * fin.sum())))
    con, senza = sporco(e.saturazione(x, p)), sporco(e.saturazione(x, p, sovracampiona=False))
    assert con < -60 and con < senza - 25, (con, senza)


def test_saturazione_valvola_senza_continua():
    y = e.saturazione(seno(100, 3.0, 0.8), {"attivo": True, "tipo": "valvola", "drive_db": 18.0, "mix": 1.0})
    assert abs(y[FS:FS * 2].mean()) < 1e-3


# ------------------------------------------------------------------------------ posizione, volume
def test_pan_e_larghezza():
    m = seno(440, canali=1)
    c = e.pan(m, 0.0)
    assert db(c[:, 0].std()) - db(m.std()) == pytest.approx(-3.01, abs=0.01)
    for p in (-1, -0.4, 0.3, 1):                        # potenza costante
        assert (e.pan(m, p) ** 2).sum() == pytest.approx((m ** 2).sum(), rel=1e-5)
    assert np.abs(e.pan(m, -1.0)[:, 1]).max() == 0
    s = rumore()
    assert np.array_equal(e.pan(s, 0.0), s) and e.larghezza(s, 1.0) is s
    assert np.array_equal(*e.larghezza(s, 0.0).T)
    larga = e.larghezza(s, 2.0)
    assert np.allclose(larga.sum(axis=1), s.sum(axis=1), atol=1e-6)     # la somma mono non cambia


def test_volume_e_automazione():
    x = np.ones((FS * 3, 2), np.float32)
    y = e.volume(x, -6.0, [{"t": 1.0, "db": 0.0}, {"t": 2.0, "db": -20.0}])
    assert db(y[100, 0]) == pytest.approx(-6, abs=1e-3)
    assert db(y[FS * 3 // 2, 0]) == pytest.approx(-16, abs=1e-3)
    assert db(y[-1, 0]) == pytest.approx(-26, abs=1e-3)
    assert not e.volume(x, -60.0, []).any() and not e.volume(x, -40.0, [{"t": 0.0, "db": -30.0}]).any()


def test_fase_ritardo():
    x = rumore(0.1)
    assert np.array_equal(e.fase_ritardo(x, True, 0.0), -x)
    y = e.fase_ritardo(x, False, 10.0)
    assert not y[:480].any() and np.array_equal(y[480:], x[:-480])
    assert np.array_equal(e.fase_ritardo(x, False, -10.0)[:-480], x[480:])
    assert not e.fase_ritardo(x, False, 500.0).any()


# ------------------------------------------------------------------------------ riverbero ed eco
RIV = {"attivo": True, "tipo": "stanza", "decadimento_s": 1.2, "predelay_ms": 0.0, "smorzamento_hz": 7000.0, "hpf_hz": 180.0,
       "livello_db": 0.0}


@pytest.mark.parametrize("tipo,dec", [("stanza", 0.5), ("sala", 2.5), ("piastra", 1.5)])
def test_riverbero_decade_ed_e_denso(tipo, dec):
    h = e.impulso_riverbero(RIV | {"tipo": tipo, "decadimento_s": dec})
    assert np.allclose((h ** 2).sum(axis=0), 1)
    # RT60 sulla curva di Schroeder, da -5 a -35 dB
    banda = e.filtro(h, {"attivo": True, "freq": 2000, "pendenza": 24}, "passa_basso").astype(np.float64)[:, 0]
    sch = 10 * np.log10(np.cumsum(banda[::-1] ** 2)[::-1] / (banda ** 2).sum())
    t5, t35 = np.argmax(sch < -5), np.argmax(sch < -35)
    assert (t35 - t5) / FS * 2 == pytest.approx(dec, rel=0.15)
    # densità: normalizzata sull'inviluppo la coda è gaussiana (curtosi 3), non una fila di echi
    coda = banda[round(0.1 * dec * FS):round(0.8 * dec * FS)]
    coda = coda * 10 ** (3 * np.arange(len(coda)) / FS / dec)
    assert (coda ** 4).mean() / (coda ** 2).mean() ** 2 == pytest.approx(3, abs=0.4)
    # niente metallo: nessuna periodicità, nessuna riga che spicca sullo spettro lisciato, canali scorrelati
    ac = np.fft.irfft(np.abs(np.fft.rfft(coda, 2 * len(coda))) ** 2)
    assert np.abs(ac[48:len(coda) // 2]).max() / ac[0] < 0.1
    assert abs(np.corrcoef(h.T)[0, 1]) < 0.1


def test_riverbero_predelay_livello_e_blocchi():
    x = np.zeros((4800, 2), np.float32)
    x[0] = 1
    y = e.riverbero(x, RIV | {"predelay_ms": 50.0, "tipo": "piastra", "livello_db": -6.0})
    assert np.abs(y[:2399]).max() < 1e-6 and np.abs(y[2400:2500]).max() > 1e-3
    assert db(np.sqrt((y ** 2).sum(axis=0))) == pytest.approx([-6, -6], abs=0.01)
    h = e.impulso_riverbero(RIV)
    r = rumore(3.0).astype(np.float64)
    c1, c2 = e.Convolutore(h), e.Convolutore(h)
    intero = c1.elabora(r)
    pezzi = np.concatenate([c2.elabora(r[a:b]) for a, b in ((0, 1000), (1000, 1001), (1001, 90000), (90000, len(r)))])
    assert np.abs(intero - pezzi).max() < 1e-10 and np.abs(c1.resto - c2.resto).max() < 1e-10


def test_eco_tempi():
    x = np.zeros((100, 2), np.float32)
    x[0, 0] = 1
    p = {"attivo": True, "tempo_ms": 100.0, "ripetizioni": 0.5, "lpf_hz": 20000.0, "livello_db": 0.0, "pingpong": False}
    y = e.eco(x, p)
    somme = [y[k * 4800:k * 4800 + 2000, 0].sum() for k in range(5)]
    assert somme == pytest.approx([0, 1, 0.5, 0.25, 0.125], abs=0.01) and not y[:, 1].any()
    y = e.eco(x, p | {"pingpong": True})
    assert y[4800:6000, 0].sum() == pytest.approx(0.5, abs=0.01) and y[9600:11000, 1].sum() == pytest.approx(0.5, abs=0.01)
    assert abs(y[4800:6000, 1]).max() == 0
    lungo = e.eco(x, p | {"ripetizioni": 0.95, "tempo_ms": 2000.0})
    assert np.isfinite(lungo).all() and len(lungo) <= 100 + 10 * FS


# ------------------------------------------------------------------------------ robustezza
def test_nessun_nan_su_segnali_cattivi_e_parametri_estremi():
    cattivi = {
        "silenzio": np.zeros((9600, 2), np.float32), "fondo": np.full((9600, 2), 4.0, np.float32),
        "nan": np.where(rumore(0.2) > 0.5, np.nan, rumore(0.2)).astype(np.float32),
        "inf": np.where(rumore(0.2) > 0.5, np.inf, rumore(0.2)).astype(np.float32),
        "minuscolo": np.full((9600, 2), 1e-40, np.float32), "un_campione": np.ones((1, 1), np.float32),
        "nyquist": np.tile([[1.0], [-1.0]], (4800, 2)).astype(np.float32)}
    estremi = [{**COMP, "soglia_db": -60.0, "rapporto": 20.0, "attacco_ms": 0.1, "rilascio_ms": 5.0, "ginocchio_db": g, "trucco_db": 24.0}
               for g in (0.0, 24.0)]
    for nome, x in cattivi.items():
        fatti = [e.compressore(x, p)[0] for p in estremi]
        fatti += [e.gate(x, {"attivo": True, "soglia_db": s, "riduzione_db": 80.0, "attacco_ms": 0.1, "tenuta_ms": 0.0, "rilascio_ms": 5.0})
                  for s in (-90.0, 0.0)]
        fatti += [e.deesser(x, {"attivo": True, "freq": 12000.0, "soglia_db": -60.0, "max_db": 18.0})]
        fatti += [e.saturazione(x, {"attivo": True, "tipo": t, "drive_db": 24.0, "mix": 1.0}) for t in ("nastro", "valvola", "morbida")]
        fatti += [e.eq(x, [{"attivo": True, "tipo": t, "freq": f, "gain_db": 18, "q": 18} for f in (20, 20000)])
                  for t in ("campana", "scaffale_basso", "scaffale_alto", "notch")]
        fatti += [e.pan(x, 0.3), e.larghezza(x, 2.0), e.mono_sotto(x, 300.0), e.volume(x, 24.0, [])]
        for y in fatti:
            assert np.isfinite(y).all() and len(y) == len(x) and y.dtype == np.float32, nome


def test_spento_e_identico():
    x, p = rumore(0.1), predefiniti_traccia("voce")
    assert e.eq(x, []) is x and e.gate(x, p["gate"]) is x and e.compressore(x, p["compressore"])[0] is x
    assert e.deesser(x, p["deesser"]) is x and e.saturazione(x, p["saturazione"]) is x and e.filtro(x, p["hpf"], "passa_alto") is x
    assert e.volume(x, 0.0, []) is x and predefiniti({})["master"]["mono_sotto_hz"] == 0 and e.mono_sotto(x, 0.0) is x


def cassa_e_tono():
    """Cassa finta a 60 Hz ogni mezzo secondo più un tono a 1 kHz."""
    i = np.arange(2 * FS)
    t = (i % (FS // 2)) / FS
    return (0.7 * np.sin(2 * np.pi * 60 * t) * np.exp(-t / 0.08) + 0.15 * np.sin(2 * np.pi * 1000 * i / FS))[:, None]


COLLA = COMP | {"rapporto": 2.5, "attacco_ms": 15.0, "rilascio_ms": 120.0, "ginocchio_db": 9.0}


def test_compressore_ascolta_da():
    x = cassa_e_tono()
    vecchio = e.Compressore(COLLA).elabora(x.copy())
    assert np.array_equal(vecchio, e.Compressore(COLLA | {"ascolta_da_hz": 0.0}).elabora(x.copy()))       # spento o mancante: gli stessi campioni
    p = COLLA | {"ascolta_da_hz": 100.0}
    s = e.Compressore(p)
    y = np.concatenate([s.elabora(np.array(x[k:k + 128], order="C")) for k in range(0, len(x), 128)])
    assert np.array_equal(y, e.Compressore(p).elabora(x.copy()))
    filtro = genera.Filtro("passa_alto", 100.0)             # il riferimento in Python semplice: riduzione calcolata sulla copia filtrata
    sente = [filtro(float(v)) for v in x[:4800, 0]]
    ridotto = genera.compressore([sente], COLLA)[0]
    guadagni = np.array([b / a if a else 1.0 for a, b in zip(sente, ridotto)])
    assert np.abs(y[:4800, 0] - x[:4800, 0] * guadagni).max() < 1e-9
    onda = [np.ptp((db(z[FS:, 0]) - db(x[FS:, 0]))[np.abs(x[FS:, 0]) > 1e-3]) for z in (vecchio, y)]
    assert onda[0] > 4 and onda[1] < 0.5 * onda[0], onda    # il tono non pompa più con la cassa
    for k, v in ((1000, 0.32615716787897703), (24500, -0.2746249486071698), (50123, -0.12605059094594556),
                 (95999, -0.016221280211649904)):      # gli stessi numeri di tests/e2e/vettori.test.mjs
        assert y[k, 0] == pytest.approx(v, abs=1e-9)


def test_eq_dinamico():
    """Fermo sotto soglia, si muove sopra, mai oltre il massimo; lontano dalla banda non tocca niente."""
    t = np.arange(2 * 48000) / 48000
    b = {"attivo": True, "tipo": "campana", "freq": 3000.0, "gain_db": 0.0, "q": 1.0, "din_db": -6.0, "soglia_db": -30.0}
    tono = lambda hz, db: (10 ** (db / 20) * np.sin(2 * np.pi * hz * t))[:, None].astype(np.float32)     # noqa: E731
    dbdi = lambda y, x: 20 * np.log10(np.abs(y[48000:]).max() / np.abs(x[48000:]).max())                # noqa: E731
    piano, forte = tono(3000, -40), tono(3000, -6)
    assert np.allclose(e.eq(piano, [b]), piano, atol=1e-7)
    assert abs(dbdi(e.eq(forte, [b]), forte) + 6) < 0.3
    assert abs(dbdi(e.eq(forte, [{**b, "din_db": 4.0}]), forte) - 4) < 0.3
    assert abs(dbdi(e.eq(tono(100, -6), [b]), tono(100, -6))) < 0.1
    for tipo, dentro, lontano in (("scaffale_basso", 50, 15000), ("scaffale_alto", 15000, 50)):
        k = {**b, "tipo": tipo, "freq": 800.0}
        assert dbdi(e.eq(tono(dentro, -6), [k]), tono(dentro, -6)) < -5
        assert abs(dbdi(e.eq(tono(lontano, -6), [k]), tono(lontano, -6))) < 0.5
    fermo = {**b, "gain_db": 3.0, "din_db": 0.0}
    vecchio = {k: v for k, v in fermo.items() if k not in ("din_db", "soglia_db")}
    assert np.array_equal(e.eq(forte, [fermo]), e.eq(forte, [vecchio]))
