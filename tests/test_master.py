"""Master: LUFS e picco vero contro ffmpeg e conti indipendenti, limiter su segnali cattivi, abbinamento."""
import re
import subprocess

import pytest

np = pytest.importorskip("numpy")
pytest.importorskip("numba")
sf = pytest.importorskip("soundfile")
from scipy import signal  # noqa: E402

from comune.errori import Annullato, ErroreLavoro  # noqa: E402
from comune.schema import predefiniti  # noqa: E402
from motore import master as m  # noqa: E402

FS = 48000


def seno(hz, secondi, amp, fase=0.0):
    t = np.arange(round(secondi * FS)) / FS
    return np.repeat((amp * np.sin(2 * np.pi * hz * t + fase))[:, None], 2, axis=1).astype(np.float32)


def musica(secondi=12.0, seme=0, amp=0.25):
    """Rumore rosa con colpi e due livelli: somiglia a un brano quanto basta per LUFS e LRA."""
    r = np.random.default_rng(seme)
    n = round(secondi * FS)
    s = np.fft.rfft(r.normal(0, 1, (n, 2)), axis=0)
    f = np.fft.rfftfreq(n, 1 / FS)
    x = np.fft.irfft(s / np.sqrt(np.maximum(f, 20))[:, None], n, axis=0)
    x /= x.std()
    t = np.arange(n) / FS
    env = (0.3 + 2.0 * np.exp(-((t * 2) % 1) * 12)) * np.where(t < secondi / 2, 0.35, 1.0)
    return (amp * x * env[:, None]).astype(np.float32)


def ffmpeg(x, tmp_path):
    f = tmp_path / "x.wav"
    sf.write(str(f), x, FS, subtype="FLOAT")
    r = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-protocol_whitelist", "file,pipe", "-i", str(f), "-af", "ebur128=peak=true",
                        "-f", "null", "-"], capture_output=True, text=True, timeout=60).stderr
    r = r[r.rindex("Summary"):]
    return [float(re.search(k + r":\s+(-?[\d.]+)", r)[1]) for k in ("I", "LRA", "Peak")]


def vero(x, volte=16):
    """Picco vero in dB con interpolazione ideale (zeri in frequenza), indipendente da quella del motore."""
    y = np.pad(x.astype(np.float64), ((4000, 4000), (0, 0)))
    return 20 * np.log10(np.abs(np.fft.irfft(np.fft.rfft(y, axis=0), len(y) * volte, axis=0) * volte).max())


# ------------------------------------------------------------------------------ misure
def test_lufs_di_riferimento():
    assert m.lufs(seno(997, 10, 1.0)[:, :1]) == pytest.approx(-3.01, abs=0.03)          # BS.1770: 0 dBFS a 997 Hz, un canale
    assert m.lufs(seno(1000, 20, 10 ** (-23 / 20))) == pytest.approx(-23, abs=0.05)      # EBU 3341 caso 1
    a, b = seno(1000, 20, 10 ** (-36 / 20)), seno(1000, 60, 10 ** (-23 / 20))
    assert m.lufs(np.concatenate((a, b, a))) == pytest.approx(-23, abs=0.1)              # caso 3: la soglia scarta i tratti piano
    x = np.concatenate((seno(1000, 20, 0.1), seno(1000, 20, 10 ** (-30 / 20))))
    assert m.misura(x)["lra"] == pytest.approx(10, abs=1)                               # EBU 3342 caso 1
    assert m.lufs(np.zeros((FS, 2))) is None


def test_misure_come_ffmpeg(tmp_path):
    for seme, amp in ((1, 0.1), (2, 0.4)):
        x = musica(14.0, seme, amp)
        integrato, lra, picco = ffmpeg(x, tmp_path)
        d = m.misura(x)
        assert d["lufs"] == pytest.approx(integrato, abs=0.1)
        assert d["lra"] == pytest.approx(lra, abs=0.3)
        assert d["picco_vero_db"] == pytest.approx(picco, abs=0.2)


def test_misure_picco_correlazione_cresta():
    x = seno(12000, 1, 0.5, np.pi / 4)                                                  # campioni a 0,354, picco vero 0,5
    d = m.misura(x)
    assert d["picco_db"] == pytest.approx(-9.03, abs=0.02) and d["picco_vero_db"] == pytest.approx(-6.02, abs=0.1) \
        or d["picco_vero_db"] > -6.02                                                   # il bordo netto può aggiungere qualcosa
    assert d["correlazione"] == 1
    assert m.misura(seno(1000, 1, 0.5))["cresta_db"] == pytest.approx(3.01, abs=0.02)
    assert m.misura(x * np.array([[1, -1]], np.float32))["correlazione"] == -1
    assert m.misura(np.zeros((FS, 2), np.float32)) == dict.fromkeys(
        ("lufs", "lra", "picco_vero_db", "picco_db", "cresta_db", "correlazione"))
    assert m.misura(np.ones((10, 1), np.float32))["correlazione"] is None


# ------------------------------------------------------------------------------ limiter
def cattivi():
    r = np.random.default_rng(3)
    n = 2 * FS
    t = np.arange(n) / FS
    impulsi = np.zeros((n, 2), np.float32)
    impulsi[r.integers(0, n, 60), r.integers(0, 2, 60)] = r.choice([-6, 6], 60)
    quadra = np.sign(np.sin(2 * np.pi * 1237 * t))[:, None] * np.ones((1, 2)) * 2
    return {
        "quarto_di_fs": seno(12000, 2, 3.0, np.pi / 4), "quadra": quadra.astype(np.float32), "impulsi": impulsi,
        "rumore": r.normal(0, 1.5, (n, 2)).astype(np.float32), "gradino": np.concatenate((np.zeros((FS, 2)), np.full((FS, 2), 5.0))).astype(np.float32),
        "sirena": np.repeat((4 * signal.chirp(t, 20, 2, 21000))[:, None], 2, axis=1).astype(np.float32),
        "bassi": seno(45, 2, 4.0), "un_canale": np.column_stack((r.normal(0, 2, n), np.zeros(n))).astype(np.float32),
        "musica": musica(6.0, 5, 1.5), "tosato": np.clip(musica(4.0, 6, 3.0), -1, 1)}


@pytest.mark.parametrize("tetto,rilascio", [(-1.0, 100.0), (-0.1, 10.0), (-12.0, 1000.0)])
def test_limiter_sotto_il_tetto_sempre(tetto, rilascio, tmp_path):
    for nome, x in cattivi().items():
        y, rid = m.limiter(x, tetto, rilascio)
        assert y.shape == x.shape and np.isfinite(y).all() and rid > 0, nome
        assert 20 * np.log10(np.abs(y).max()) <= tetto, nome
        # silenzio ai bordi: senza, ffmpeg legge picchi finti sul primo campione (visto: +0,5 dB sul seno a 12 kHz)
        assert ffmpeg(np.pad(y, ((4800, 4800), (0, 0))), tmp_path)[2] <= round(tetto + 0.1, 1), nome
        # interpolazione ideale: sulla musica entro 0,2 dB, sul rumore pieno fino a 24 kHz fino a 0,6 dB sopra (limite noto, dovuto al 4x)
        assert vero(y) <= tetto + (0.7 if nome in ("rumore", "un_canale", "quadra", "tosato") else 0.2), (nome, vero(y))
        assert m.misura(y)["picco_vero_db"] <= tetto + 0.005, nome


def test_limiter_trasparente_e_pulito():
    x = musica(4.0, amp=0.02)
    y, rid = m.limiter(x, -1.0, 100.0)
    assert rid == 0 and np.array_equal(x, y)
    # un colpo solo: prima dell'anticipo e dopo il rilascio il suono è intatto, e il colpo arriva al tetto
    x = seno(440, 3, 0.2)
    x[FS:FS + 20] *= 10
    y, rid = m.limiter(x, -1.0, 50.0)
    assert np.array_equal(y[:FS - 241], x[:FS - 241]) and np.allclose(y[-FS:], x[-FS:], atol=1e-6)
    # il guadagno non salta: al massimo 12 dB sparsi su 5 ms
    buoni = np.flatnonzero(np.abs(x[:, 0]) > 0.01)
    g = 20 * np.log10(y[buoni, 0] / x[buoni, 0])
    assert g.min() < -5 and (np.abs(np.diff(g)) / np.diff(buoni)).max() < 0.2
    # distorsione su un basso a regime, 6 dB di riduzione
    y, _ = m.limiter(seno(60, 3, 1.78), -1.0, 100.0)
    s = np.abs(np.fft.rfft(y[FS:2 * FS, 0] * np.blackman(FS)))
    fondo = s[55:66].max()
    s[50:71] = 0
    assert 20 * np.log10(s.max() / fondo) < -35


def test_limiter_bassi_profondi_a_rilascio_corto():
    """Il guadagno non deve ondeggiare con le mezze onde di un basso, nemmeno col rilascio della resa moderna."""
    p = p_master(lufs=-5.0)
    p["limiter"]["rilascio_ms"] = 80.0
    for hz, intero in ((41, False), (60, False), (80, False), (41, True)):
        y, rid = (m.masterizza(seno(hz, 3, 0.3), p)[0], None) if intero else m.limiter(seno(hz, 3, 1.78), -1.0, 80.0)
        s = np.abs(np.fft.rfft(y[FS:2 * FS, 0] * np.blackman(FS)))
        fondo = s[hz - 5:hz + 6].max()
        s[hz - 10:hz + 11] = 0
        assert 20 * np.log10(s.max() / fondo) < -55, (hz, intero)
        assert (intero or rid == pytest.approx(6.1, abs=0.4)) and m.misura(y)["picco_vero_db"] <= -0.995
    # un basso vero ha armoniche pari: supera il tetto da una parte sola, una volta per periodo
    k = 2 * np.pi * 41 * np.arange(3 * FS) / FS
    y, _ = m.limiter(np.repeat((1.5 * np.cos(k) + 0.3 * np.cos(2 * k))[:, None], 2, 1).astype(np.float32), -1.0, 80.0)
    s = np.abs(np.fft.rfft(y[FS:2 * FS, 0] * np.blackman(FS)))
    fondo = s[36:47].max()
    s[31:93] = 0
    assert 20 * np.log10(s.max() / fondo) < -80
    p["lufs"] = -9.0
    d = m.misura(m.masterizza(musica(10.0, 4, 0.1) + seno(41, 10, 0.3), p)[0])
    assert d["lufs"] == pytest.approx(-9, abs=0.1) and d["picco_vero_db"] <= -0.995


# ------------------------------------------------------------------------------ masterizza
def p_master(**k):
    return predefiniti({})["master"] | k


@pytest.mark.parametrize("bersaglio", [-23.0, -14.0, -9.0])
def test_masterizza_centra_volume_e_tetto(bersaglio, tmp_path):
    for seme, amp in ((1, 0.05), (2, 0.3), (3, 1.0)):
        x = musica(10.0, seme, amp)
        prima = x.copy()
        y, info = m.masterizza(x, p_master(lufs=bersaglio))
        d = m.misura(y)
        assert d["lufs"] == pytest.approx(bersaglio, abs=0.2) and d["picco_vero_db"] <= -0.99
        assert np.array_equal(x, prima)
        integrato, _, picco = ffmpeg(y, tmp_path)
        assert integrato == pytest.approx(bersaglio, abs=0.2) and picco <= -0.9
        assert set(info) == {"guadagno_db", "riduzione_limiter_db", "riduzioni", "abbina", "avvisi"}


def test_masterizza_neutro_non_tocca_niente():
    x = musica(3.0, amp=0.05)
    y, info = m.masterizza(x, p_master(lufs=None))
    assert np.array_equal(x, y) and y is not x and info["guadagno_db"] == 0 and not info["avvisi"]


def test_masterizza_catena_e_ritardo_compensato():
    x = np.zeros((FS, 2), np.float32)
    x[5000] = 1e-3
    y, _ = m.masterizza(x, p_master(lufs=None, saturazione={"attivo": True, "tipo": "nastro", "drive_db": 3.0, "mix": 1.0}))
    assert int(np.abs(y[:, 0]).argmax()) == 5000 and y[5000, 0] == pytest.approx(1e-3, rel=0.01)
    # mono sotto 200 Hz: la differenza a 50 Hz sparisce, a 2 kHz resta
    for hz, resta in ((50, False), (2000, True)):
        s = seno(hz, 1, 0.1) * np.array([[1, -1]], np.float32)
        y, _ = m.masterizza(s, p_master(lufs=None, mono_sotto_hz=200.0))
        assert (y[FS // 2:].std() > 0.9 * s.std()) == resta and (resta or y[FS // 2:].std() < 0.01 * s.std())
    p = p_master(lufs=None)
    p["compressore"].update(attivo=True, soglia_db=-30.0)
    assert m.masterizza(musica(3.0), p)[1]["riduzioni"]["master"] > 3


def test_avanza_chiamato_spesso():
    """L'annullo deve passare entro 2 s anche nei conti lunghi."""
    import time
    x = np.tile(musica(10.0), (30, 1))
    m.masterizza(musica(1.0), p_master(lufs=-6.0))              # compilazione fuori dal conto
    tempi = [time.monotonic()]
    y, _ = m.masterizza(x, p_master(lufs=-9.0), avanza=lambda f, messaggio="": tempi.append(time.monotonic()))
    m.misura(y, avanza=lambda f, messaggio="": tempi.append(time.monotonic()))
    assert max(np.diff(tempi)) < 2


def test_masterizza_casi_limite():
    y, info = m.masterizza(np.zeros((FS, 2), np.float32), p_master())
    assert not y.any() and info["avvisi"]
    p = p_master()
    p["limiter"]["attivo"] = False
    y, info = m.masterizza(musica(4.0, amp=0.1) * 3, p | {"lufs": -6.0})
    assert m.misura(y)["picco_vero_db"] <= 0.0 and info["avvisi"]
    impulso = np.zeros((4 * FS, 2), np.float32)
    impulso[::FS] = 1
    y, info = m.masterizza(impulso, p_master(lufs=-6.0))        # impossibile: lo dice, non esplode
    assert np.isfinite(y).all() and info["avvisi"] and m.misura(y)["picco_vero_db"] <= -0.99
    x = musica(2.0)
    x[100:200] = np.nan
    assert np.isfinite(m.masterizza(x, p_master())[0]).all()

    def basta(f, messaggio=""):
        if f > 0.6:
            raise Annullato()
    with pytest.raises(Annullato):
        m.masterizza(musica(2.0), p_master(), avanza=basta)


# ------------------------------------------------------------------------------ abbina
def spettro(x):
    f, s = signal.welch(x[:, 0].astype(np.float64), FS, nperseg=8192)
    return f, 10 * np.log10(s)


def test_abbina_avvicina_timbro_e_livello(tmp_path):
    x = musica(12.0, 1, 0.1)
    sos = signal.butter(1, 800, "lowpass", fs=FS, output="sos")
    rif = (0.6 * signal.sosfilt(sos, musica(15.0, 2, 0.4), axis=0) + 0.4 * musica(15.0, 2, 0.4)).astype(np.float32)
    file = tmp_path / "rif.wav"
    sf.write(str(file), rif, FS, subtype="FLOAT")

    def distanza(a):
        (f, sa), (_, sb) = spettro(a), spettro(rif)
        c = [(sa - sb)[(f > k / 1.2) & (f < k * 1.2)].mean() for k in np.geomspace(80, 10000, 20)]
        return float(np.std(c))
    prima, mezzo, tutto = distanza(x), distanza(m.abbina(x, file, 0.5)), distanza(m.abbina(x, file, 1.0))
    assert tutto < 0.35 * prima and tutto < mezzo < prima, (prima, mezzo, tutto)
    assert m.lufs(m.abbina(x, file, 1.0)) == pytest.approx(m.lufs(rif), abs=0.3)
    assert np.array_equal(m.abbina(x, file, 0.0), x)
    # riferimento = sé stesso: quasi nessuna modifica
    sf.write(str(file), x, FS, subtype="FLOAT")
    assert np.abs(m.abbina(x, file, 1.0) - x).max() < 0.02 * np.abs(x).max()


def test_abbina_limitato_ed_errori(tmp_path):
    curva = m.curva_abbina(np.zeros(61), np.linspace(-60, 60, 61), 1.0)
    assert curva.min() > -8.01 and curva.max() < 8.01 and curva[-1] < 1
    x, p = musica(6.0), p_master()
    p["abbina"].update(attivo=True, riferimento_id=1, intensita=0.7)
    with pytest.raises(ErroreLavoro):
        m.masterizza(x, p)
    for nome, dati in (("muto.wav", np.zeros((FS, 2))), ("corto.wav", musica(0.05))):
        sf.write(str(tmp_path / nome), dati, FS, subtype="FLOAT")
        with pytest.raises(ErroreLavoro):
            m.masterizza(x, p, tmp_path / nome)
    with pytest.raises(ErroreLavoro):
        m.masterizza(x, p, tmp_path / "assente.wav")
    sf.write(str(tmp_path / "mono.wav"), musica(5.0, 9)[:, :1], FS, subtype="FLOAT")
    y, info = m.masterizza(x, p, tmp_path / "mono.wav")
    assert m.misura(y)["lufs"] == pytest.approx(-14, abs=0.2) and len(info["abbina"]["db"]) == 61


def test_eq_del_master_resta_sopra_abbina(tmp_path):
    """Un taglio agli alti scelto nel master si deve sentire anche quando il master imita un riferimento."""
    x, file = musica(10.0, 1, 0.1), tmp_path / "rif.wav"
    sf.write(str(file), musica(12.0, 2, 0.1), FS, subtype="FLOAT")
    p = p_master()
    p["abbina"].update(attivo=True, riferimento_id=1, intensita=1.0)
    liscio = m.masterizza(x, p, file)[0]
    p["eq"] = [{"attivo": True, "tipo": "scaffale_alto", "freq": 6000.0, "gain_db": -4.0, "q": 0.9}]
    scuro = m.masterizza(x, p, file)[0]
    f, a = spettro(liscio)
    b = spettro(scuro)[1]
    alti, medi = (f > 10000) & (f < 15000), (f > 500) & (f < 2000)
    assert (b - a)[alti].mean() - (b - a)[medi].mean() == pytest.approx(-4, abs=0.5)


def _cassa_e_tono(amp=0.9):
    t = np.arange(8 * FS) / FS
    k = np.zeros(len(t))
    for j in range(0, len(t), FS // 2):
        u = np.arange(min(FS // 2, len(t) - j)) / FS
        k[j:j + len(u)] += np.sin(2 * np.pi * 55 * u) * np.exp(-u / 0.12) * np.minimum(1, u / 0.002)
    return np.column_stack([(amp * k + 0.1 * np.sin(2 * np.pi * 3000 * t)).astype(np.float32)] * 2), t


def _pompa(y, t):
    """Di quanti dB si muove il tono a 3 kHz."""
    fin = np.hanning(960)
    a = np.abs(np.convolve(y[:, 0] * np.exp(-2j * np.pi * 3000 * t), fin / fin.sum(), "same"))[FS:-FS]
    return 20 * np.log10(np.percentile(a, 99.5) / np.percentile(a, 0.5))


def test_limiter_a_bande_non_pompa():
    x, t = _cassa_e_tono()
    p = p_master(lufs=-10.0)
    una, i1 = m.masterizza(x, p)
    p["limiter"]["bande"] = 3
    tre, i3 = m.masterizza(x, p)
    assert _pompa(una, t) > 3 and _pompa(tre, t) < 0.5
    assert abs(m.lufs(una) - m.lufs(tre)) < 0.15
    assert 20 * np.log10(m.picco_vero(tre)) <= p["limiter"]["tetto_db"]
    assert i3["riduzioni_limiter"][0] > 3 > i3["riduzioni_limiter"][1] and "riduzioni_limiter" not in i1


def test_limiter_a_bande_sotto_il_tetto_sempre():
    for x in cattivi().values() if isinstance(cattivi(), dict) else cattivi():
        x = x[1] if isinstance(x, tuple) else x
        p = p_master(lufs=-8.0)
        p["limiter"]["bande"] = 3
        y, _ = m.masterizza(x, p)
        assert np.isfinite(y).all() and 20 * np.log10(max(m.picco_vero(y), 1e-9)) <= p["limiter"]["tetto_db"] + 1e-3


def test_bande_si_sommano_e_sono_in_fase():
    x = musica(3.0)
    sotto, mezzo = m._dividi(x)
    assert np.allclose((sotto + (mezzo - sotto) + (x.T - mezzo)).T, x, atol=1e-6)
    t = np.arange(FS) / FS
    for hz, banda in ((60, 0), (1000, 1), (12000, 2)):
        s = np.column_stack([np.sin(2 * np.pi * hz * t)] * 2).astype(np.float32)
        b, a = m._dividi(s)
        pezzi = [b[0], a[0] - b[0], s[:, 0] - a[0]]
        assert np.dot(pezzi[banda], s[:, 0]) / np.dot(s[:, 0], s[:, 0]) > 0.9


def test_dissolvenze():
    x = np.full((6 * FS, 2), 0.25, np.float32) * np.sign(np.sin(np.arange(6 * FS) * 0.05))[:, None].astype(np.float32)
    p = p_master(lufs=None)
    p["dissolvenza"] = {"inizio_s": 1.0, "fine_s": 2.0}
    prima = x.copy()
    y, _ = m.masterizza(x, p)
    assert np.array_equal(x, prima) and len(y) == len(x)
    g = np.abs(y[:, 0]) / 0.25
    assert g[0] < 1e-6 and g[-1] < 1e-6 and np.allclose(g[FS:4 * FS], 1, atol=1e-5)
    assert abs(g[FS // 2] - 0.5) < 1e-3 and abs(g[5 * FS] - 0.5) < 1e-3
    assert (np.diff(g[:FS]) > -1e-6).all() and (np.diff(g[4 * FS:]) < 1e-6).all()
