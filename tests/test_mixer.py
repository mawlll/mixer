"""Mixer: somma nulla, blocchi uguali all'intero, instradamento, allineamento delle strade, coda, annullo."""
import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("numba")
sf = pytest.importorskip("soundfile")

from comune.errori import Annullato, ErroreLavoro  # noqa: E402
from comune.schema import predefiniti, valida  # noqa: E402
from motore import effetti, mixer  # noqa: E402

FS = 48000


@pytest.fixture
def brano(tmp_path):
    """brano({id: (ruolo, audio)}) -> (file, parametri neutri)."""
    def fai(tracce):
        file = {}
        for i, (_, x) in tracce.items():
            file[i] = tmp_path / f"{i}.wav"
            sf.write(str(file[i]), x, FS, subtype="FLOAT")
        return file, predefiniti({i: r for i, (r, _) in tracce.items()})
    return fai


def rumore(secondi=2.0, canali=2, seme=0, amp=0.1):
    return np.random.default_rng(seme).normal(0, amp, (round(secondi * FS), canali)).astype(np.float32)


def colpi(secondi=2.0, canali=2, seme=0):
    x = rumore(secondi, canali, seme)
    return (x * (np.sin(np.arange(len(x)) / FS * 2 * np.pi * 2.3) > 0.2)[:, None] * 4).astype(np.float32)


def pieno(p):
    """Accende tutto quello che si può accendere."""
    for k, (i, t) in enumerate(p["tracce"].items()):
        for n in ("hpf", "lpf", "gate", "compressore", "deesser", "saturazione"):
            t[n]["attivo"] = True
        t["saturazione"]["attivo"] = k % 2 == 0
        t["eq"] = [{"attivo": True, "tipo": "campana", "freq": 900.0, "gain_db": 4.0, "q": 1.0, "din_db": -5.0, "soglia_db": -35.0}]
        t.update(pan=[-0.5, 0.0, 0.7][k % 3], gain_db=-3.0, larghezza=1.3, ritardo_ms=[-12.0, 0.0, 7.5][k % 3],
                 automazione=[{"t": 0.2, "db": 0.0}, {"t": 1.4, "db": -9.0}])
        t["mandate"] = {"riverbero_db": -12.0, "eco_db": -15.0}
    for n, b in p["bus"].items():
        b["compressore"]["attivo"] = True
        b["saturazione"]["attivo"] = n == "batteria"
        b["gain_db"] = -1.0
    p["riverbero"]["decadimento_s"] = 0.8
    return valida(p, {i: "altro" for i in p["tracce"]})


TRE = {1: ("batteria", colpi(seme=1)), 2: ("voce", rumore(canali=1, seme=2)), 3: ("ambiente", colpi(seme=3))}


def test_somma_nulla_coi_parametri_neutri(brano):
    x = {i: rumore(12.0, seme=i, amp=0.5) for i in range(1, 5)}
    file, p = brano({i: (r, x[i]) for i, r in zip(x, ("batteria", "voce", "chitarra", "mix_stereo"))})
    y = mixer.mixa(file, p)
    attesa = sum(v.astype(np.float64) for v in x.values()).astype(np.float32)
    assert y.shape == attesa.shape and y.dtype == np.float32 and np.array_equal(y, attesa)
    p["tracce"]["2"]["inverti_fase"] = True             # la stessa traccia due volte, una capovolta: silenzio
    assert not mixer.mixa({1: file[1], 2: file[1]}, {**p, "tracce": {"1": p["tracce"]["1"], "2": p["tracce"]["2"]}}).any()


def test_a_blocchi_uguale_all_intero(brano):
    file, p = brano(TRE)
    p = pieno(p)
    intero = mixer.mixa(file, p, blocco=10 ** 7)
    for blocco in (4096, 33333, FS):
        y = mixer.mixa(file, p, blocco=blocco)
        assert y.shape == intero.shape and np.abs(y - intero).max() < 2e-6
    assert np.array_equal(mixer.mixa(file, p, blocco=FS), mixer.mixa(file, p, blocco=FS))      # ripetibile al bit
    assert np.isfinite(intero).all() and np.abs(intero).max() > 0.05


def test_uguale_alla_somma_degli_effetti_a_mano(brano):
    """Stessa catena rifatta con le funzioni pubbliche, un effetto per volta."""
    file, p = brano(TRE)
    p = pieno(p)
    n = 2 * FS
    bus, invio_r, invio_e = {k: np.zeros((n, 2)) for k in ("voci", "batteria", "strumenti", "master")}, 0, 0
    for i, (_, x) in TRE.items():
        t = p["tracce"][str(i)]
        x = effetti.fase_ritardo(x, t["inverti_fase"], t["ritardo_ms"])
        x = effetti.larghezza(x, t["larghezza"])
        x = effetti.filtro(effetti.filtro(x, t["hpf"], "passa_alto"), t["lpf"], "passa_basso")
        x = effetti.compressore(effetti.eq(effetti.gate(x, t["gate"]), t["eq"]), t["compressore"])[0]
        x = effetti.saturazione(effetti.deesser(x, t["deesser"]), t["saturazione"])
        x = effetti.pan(effetti.volume(x, t["gain_db"], t["automazione"]), t["pan"])
        bus[t["bus"]] += x
        invio_r, invio_e = invio_r + x * effetti.lin(-12), invio_e + x * effetti.lin(-15)
    y = bus["master"]
    for k, b in p["bus"].items():
        z = effetti.compressore(effetti.eq(bus[k], b["eq"]), b["compressore"])[0]
        y = y + effetti.volume(effetti.saturazione(z, b["saturazione"]), b["gain_db"], [])
    y = y + effetti.riverbero(invio_r, p["riverbero"])[:n] + effetti.eco(invio_e, p["eco"])[:n]
    # lo scarto ai bordi viene dai ritardi: il mixer legge oltre il bordo, la funzione no
    diff = np.abs(mixer.mixa(file, p, 0.0, 2.0) - y)[2000:-2000]
    assert diff.max() < 1e-5


def test_tratta_traccia_uguale_al_mixer(brano):
    file, p = brano({2: TRE[2]})
    p = pieno(p)
    for m in ("riverbero", "eco"):
        p[m]["attivo"] = False
    p["tracce"]["2"]["bus"] = "master"
    assert np.array_equal(mixer.tratta_traccia(TRE[2][1], p["tracce"]["2"]), mixer.mixa(file, p, 0.0, 2.0))


def test_solo_muto_e_bus(brano):
    x = {i: rumore(1.0, seme=i) for i in (1, 2, 3)}
    file, p = brano({1: ("voce", x[1]), 2: ("basso", x[2]), 3: ("mix_stereo", x[3])})
    t = p["tracce"]
    t["2"]["mute"] = True
    assert np.allclose(mixer.mixa(file, p), x[1] + x[3], atol=1e-6)
    t["1"]["solo"] = t["2"]["solo"] = True              # il muto vince sul solo
    assert np.array_equal(mixer.mixa(file, p), x[1])
    p["bus"]["voci"]["gain_db"] = -60.0
    assert not mixer.mixa(file, p).any()
    t["1"]["mute"] = True
    t["1"]["mandate"]["riverbero_db"] = 0.0             # muta anche nelle mandate
    assert not mixer.mixa(file, p).any()


def test_strade_in_pari_con_la_saturazione(brano):
    """Un bus con saturazione (che ha un ritardo suo) non deve sfasare le altre strade."""
    x = np.zeros((FS, 2), np.float32)
    x[1000] = 1e-3                                      # piano: la curva è trasparente
    file, p = brano({1: ("batteria", x), 2: ("voce", x), 3: ("mix_stereo", x)})
    p["bus"]["batteria"]["saturazione"].update(attivo=True, mix=1.0)
    p["tracce"]["2"]["saturazione"].update(attivo=True, tipo="morbida", mix=1.0)
    y = mixer.mixa(file, p)
    assert y[1000, 0] == pytest.approx(3e-3, rel=0.01) and np.abs(np.delete(y, 1000, axis=0)).max() < 2e-5


def test_ritardi_leggono_oltre_i_bordi(brano):
    x = rumore(1.0)
    file, p = brano({1: ("mix_stereo", x)})
    p["tracce"]["1"]["ritardo_ms"] = 100.0
    y = mixer.mixa(file, p)
    assert len(y) > len(x) and not y[:4800].any() and np.array_equal(y[4800:FS], x[:-4800])
    p["tracce"]["1"]["ritardo_ms"] = -100.0
    y = mixer.mixa(file, p)
    assert np.array_equal(y[:-4800], x[4800:]) and not y[-4800:].any()


def test_tratto_uguale_alla_resa_intera(brano):
    lunghe = {1: ("batteria", colpi(14.0, seme=1)), 2: ("voce", rumore(14.0, 1, 2)), 3: ("ambiente", colpi(14.0, seme=3))}
    file, p = brano(lunghe)
    p = pieno(p)
    intero, tratto = mixer.mixa(file, p), mixer.mixa(file, p, 11.5, 13.0)
    assert len(tratto) == 1.5 * FS and np.abs(tratto - intero[round(11.5 * FS):13 * FS]).max() < 1e-4


def test_coda(brano):
    x = np.zeros((FS, 2), np.float32)
    x[-2000:] = rumore(1.0)[-2000:] * 5
    file, p = brano({1: ("voce", x)})
    p["tracce"]["1"]["mandate"]["riverbero_db"] = 0.0
    corti = {}
    for dec in (0.3, 10.0):
        p["riverbero"]["decadimento_s"] = dec
        y = corti[dec] = mixer.mixa(file, p)
        assert np.abs(y[-1]).max() < 1e-4               # finisce a zero, senza scalino
    assert FS < len(corti[0.3]) < FS * 1.6 and len(corti[10.0]) == 4 * FS
    assert len(mixer.mixa(file, p, 0.0, 1.0)) == FS


def test_progresso_annullo_ed_errori(brano, tmp_path):
    file, p = brano({i: ("altro", rumore(12.0, seme=i)) for i in (1, 2)})
    visti = []
    mixer.mixa(file, p, avanza=lambda f, m="": visti.append(f))
    assert visti == sorted(visti) and visti[0] == 0 and visti[-1] == pytest.approx(1)

    def basta(f, m=""):
        if f > 0.3:
            raise Annullato()
    with pytest.raises(Annullato):
        mixer.mixa(file, p, avanza=basta)
    (tmp_path / "rotto.wav").write_bytes(b"non sono un wav")
    sf.write(str(tmp_path / "44.wav"), rumore(0.1), 44100)
    for cattivo in ("rotto.wav", "44.wav", "assente.wav"):
        with pytest.raises(ErroreLavoro) as err:
            mixer.mixa({1: tmp_path / cattivo, 2: file[2]}, p)
        assert str(tmp_path) not in str(err.value)
    with pytest.raises(ErroreLavoro):
        mixer.mixa({1: file[1]}, p)
    with pytest.raises(ErroreLavoro):
        mixer.mixa(file, p, 5.0, 5.0)


def test_nan_nel_file_non_avvelena(brano):
    x = rumore(1.0)
    x[500:600] = np.nan
    file, p = brano({1: ("batteria", x), 2: ("voce", rumore(1.0))})
    y = mixer.mixa(file, pieno(p))
    assert np.isfinite(y).all() and np.abs(y[FS // 2:]).max() > 0.01


def test_info_riduzioni(brano):
    file, p = brano(TRE)
    info = {}
    mixer.mixa(file, pieno(p), info=info)
    assert set(info["riduzioni"]) == {"1", "2", "3", "voci", "batteria"}
    assert info["riduzioni"]["1"] > 0.5


def test_muto_e_solo_dei_gruppi(brano):
    file, p = brano(TRE)
    for i, b in (("1", "voci"), ("2", "batteria"), ("3", "batteria")):
        p["tracce"][i]["bus"] = b
    assert mixer.suonano(p) == ["1", "2", "3"]
    p["bus"]["batteria"]["solo"] = True
    assert mixer.suonano(p) == ["2", "3"]
    p["tracce"]["1"]["solo"] = True
    assert mixer.suonano(p) == ["1", "2", "3"]
    p["bus"]["batteria"]["mute"] = True
    assert mixer.suonano(p) == ["1"]
    p["tracce"]["2"]["mandate"]["riverbero_db"] = 0.0
    q = {**p, "tracce": {"1": p["tracce"]["1"]}}
    assert np.array_equal(mixer.mixa(file, p, 0.0, 1.0), mixer.mixa({1: file[1]}, q, 0.0, 1.0))


def test_compressore_comandato(brano):
    """Il basso (2) scende sui colpi della cassa (1), anche se la cassa è muta; a blocchi viene uguale."""
    t = np.arange(4 * FS) / FS
    cassa = np.where((t % 1.0) < 0.1, 0.8 * np.sin(2 * np.pi * 60 * t), 0.0)[:, None].astype(np.float32)
    basso = (0.2 * np.sin(2 * np.pi * 220 * t))[:, None].astype(np.float32)
    file, p = brano({1: ("cassa", cassa), 2: ("basso", basso)})
    p["tracce"]["1"]["mute"] = True
    k = p["tracce"]["2"]["compressore"]
    k.update(attivo=True, soglia_db=-20.0, rapporto=10.0, attacco_ms=2.0, rilascio_ms=100.0, comando_id=1)
    valida(p, {1: "cassa", 2: "basso"})
    y = mixer.mixa(file, p, 0.0, 4.0)
    forza = lambda a, b: float(np.sqrt((y[int(a * FS):int(b * FS)] ** 2).mean()))     # noqa: E731
    assert forza(1.05, 1.1) < 0.3 * forza(1.8, 1.95) and abs(forza(1.8, 1.95) / forza(2.8, 2.95) - 1) < 0.01
    assert np.allclose(y, mixer.mixa(file, p, 0.0, 4.0, blocco=7777), atol=1e-6)
    p["tracce"]["1"]["ritardo_ms"] = 300.0          # chi comanda si sposta: si sposta anche il buco
    z = mixer.mixa(file, p, 0.0, 4.0)
    assert np.allclose(z[int(1.3 * FS):2 * FS], y[FS:int(1.7 * FS)], atol=0.25)
    assert float(np.sqrt((z[int(1.35 * FS):int(1.4 * FS)] ** 2).mean())) < 0.3 * forza(1.8, 1.95)
    p["tracce"]["1"]["ritardo_ms"] = 0.0            # lo stesso per un gruppo intero
    k.update(attivo=False)
    p["bus"][p["tracce"]["2"]["bus"]]["compressore"].update(k, attivo=True)
    assert np.allclose(mixer.mixa(file, p, 0.0, 4.0), y, atol=1e-6)


def test_dissolvenza_in_uscita_senza_coda(brano):
    file, p = brano(TRE)
    p["tracce"]["1"]["mandate"]["riverbero_db"] = 0.0
    lungo = len(mixer.mixa(file, p))
    p["master"]["dissolvenza"]["fine_s"] = 1.0
    assert len(mixer.mixa(file, p)) < lungo
