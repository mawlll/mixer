"""Misure su segnali di cui si conosce la risposta."""
import numpy as np
import pytest

pytest.importorskip("numba")
import pyloudnorm  # noqa: E402
import soundfile as sf  # noqa: E402
import soxr  # noqa: E402
from scipy.signal import butter, sosfilt  # noqa: E402

from motore import analisi, io_audio  # noqa: E402

FS = 48000


def seno(hz, secondi, amp=0.5, fase=0.0):
    return (amp * np.sin(2 * np.pi * hz * np.arange(int(secondi * FS)) / FS + fase)).astype(np.float32)


def musica(secondi, seme=0, amp=0.2):
    """Note che cambiano ogni quarto di secondo, più colpi: niente di fermo."""
    r = np.random.default_rng(seme)
    x = np.zeros(int(secondi * FS), np.float32)
    for i in range(0, len(x) - FS, FS // 4):
        k = np.arange(FS // 2) / FS
        f = 41.2 * 2 ** (r.integers(0, 40) / 12)
        x[i:i + FS // 2] += (sum(np.sin(2 * np.pi * f * a * k + r.uniform(0, 6)) / a for a in range(1, 12)) * np.exp(-6 * k) * amp).astype(np.float32)
        x[i:i + 3000] += (amp * r.standard_normal(3000) * np.exp(-np.arange(3000) / 500)).astype(np.float32)
    return x


def misura(tmp_path, x, nome="x.wav"):
    if x.ndim == 1:
        x = x[:, None]
    io_audio.scrivi(tmp_path / nome, x)
    return analisi.analizza(tmp_path / nome)


def test_seno_di_norma(tmp_path):
    """997 Hz a -23 dBFS su due canali = -23 LUFS (EBU 3341, caso 1)."""
    x = seno(997, 20, 10 ** (-23 / 20))
    a = misura(tmp_path, np.stack([x, x], 1))
    assert a["lufs"] == pytest.approx(-23.0, abs=0.1)
    assert a["picco_db"] == pytest.approx(-23.0, abs=0.1) and a["rms_db"] == pytest.approx(-26.0, abs=0.1)
    assert a["cresta_db"] == pytest.approx(3.0, abs=0.1) and a["correlazione"] == 1.0
    assert a["lra"] == pytest.approx(0.0, abs=0.1) and a["clipping"]["gravita"] == "nessuno"


def test_escursione_di_norma(tmp_path):
    """EBU 3342, caso 1: 20 s a -20 e 20 s a -30 LUFS = 10 LU."""
    x = np.concatenate([seno(1000, 20, 10 ** (-20 / 20)), seno(1000, 20, 10 ** (-30 / 20))])
    assert misura(tmp_path, np.stack([x, x], 1))["lra"] == pytest.approx(10, abs=1)


def test_lufs_come_pyloudnorm():
    r = np.random.default_rng(1)
    for x in (np.stack([musica(25, 1), musica(25, 2)], 1), 0.1 * r.standard_normal((FS * 12, 1)).astype(np.float32)):
        x[5 * FS:8 * FS] *= 0.01
        assert analisi.misura_traccia(x)["lufs"] == pytest.approx(pyloudnorm.Meter(FS).integrated_loudness(x), abs=0.15)


def test_picco_vero(tmp_path):
    """Un seno a un quarto della frequenza, campionato a 45°: i campioni dicono -3 dB, la cima vera è 0."""
    a = misura(tmp_path, seno(FS / 4, 3, 1.0, np.pi / 4))
    assert a["picco_db"] == pytest.approx(-3.0, abs=0.05) and a["picco_vero_db"] == pytest.approx(0.0, abs=0.2)


def test_picco_vero_senza_squilli_ai_bordi(tmp_path):
    """Una nota grave al massimo non ha picchi nascosti: i tagli fra un pezzo e l'altro non devono inventarne."""
    a = misura(tmp_path, seno(60, 35, 0.999))
    assert a["picco_vero_db"] == pytest.approx(0.0, abs=0.05)


def test_a_pezzi_come_intero():
    x = np.stack([musica(40, 3), musica(40, 4)], 1)
    m = analisi.Misuratore(2)
    r, i = np.random.default_rng(0), 0
    while i < len(x):
        n = int(r.integers(1, 200000))
        m.dai(x[i:i + n])
        i += n
    b = analisi.misura_traccia(x)
    d = m.base()
    assert {k: v for k, v in d.items() if k != "spettro"} == {k: v for k, v in b.items() if k != "spettro"}
    assert np.allclose(d["spettro"]["db"], b["spettro"]["db"], atol=0.11)


def test_spettro_a_terzi():
    s = analisi.spettro(seno(1000, 5, 1.0)[:, None])
    assert len(s["freq"]) == len(s["db"]) == 31
    assert s["db"][s["freq"].index(1000)] == pytest.approx(-3.0, abs=0.2)
    assert max(v for f, v in zip(s["freq"], s["db"]) if f != 1000) < -40
    r = np.random.default_rng(0).standard_normal((FS * 20, 1)).astype(np.float32) * 0.1        # bianco: +1 dB a terzo
    d = analisi.spettro(r)["db"]
    assert np.allclose(np.diff(d[12:30]), 1.0, atol=0.5)
    assert 10 * np.log10(sum(10 ** (v / 10) for v in d)) == pytest.approx(-20 + 10 * np.log10(22387 / 24000), abs=0.3)


@pytest.mark.parametrize("bit", [16, 24, None])
def test_tagli(tmp_path, bit):
    """Tagliata a 0,8 e poi abbassata: si vede lo stesso. Le stesse note non tagliate non danno falsi allarmi."""
    def salva(x, nome):
        if bit:
            sf.write(tmp_path / "p.wav", x, FS, subtype=f"PCM_{bit}")
            x = sf.read(tmp_path / "p.wav", dtype="float32")[0]
        return misura(tmp_path, x, nome)
    x = musica(30, 7, 0.5)
    sano = salva(x / np.abs(x).max() * 0.95, "a.wav")
    assert sano["clipping"]["gravita"] == "nessuno" and sano["clipping"]["tratti"] < 3
    tagliata = salva(np.clip(x, -0.8, 0.8) * 0.6, "b.wav")
    assert tagliata["clipping"]["gravita"] != "nessuno" and tagliata["clipping"]["tratti"] >= 10
    assert len(tagliata["clipping"]["secondi"]) <= 50 and tagliata["avvisi"]
    # tagliata a 44,1 kHz e portata a 48: la cima non è più piatta, il taglio c'è lo stesso
    basso = soxr.resample(sosfilt(butter(4, 5000, fs=FS, output="sos"), x).astype(np.float32), 48000, 44100)     # come da un microfono
    for y, atteso in ((basso / np.abs(basso).max(), False), (np.clip(basso, -0.3, 0.3), True)):
        c = salva(soxr.resample(y, 44100, 48000) * 0.9, "d.wav")["clipping"]
        assert (c["gravita"] != "nessuno") == atteso, c
    # un basso puro ha cime larghe e piatte a 16 bit: non è un taglio
    assert salva(seno(41, 10, 0.9), "c.wav")["clipping"]["tratti"] == 0


def test_ronzio(tmp_path):
    x = musica(60, 5)
    x[15 * FS:24 * FS] = 0
    x[40 * FS:49 * FS] = 0              # le pause fra un brano e l'altro
    x += 0.0002 * np.random.default_rng(1).standard_normal(len(x)).astype(np.float32)
    senza = misura(tmp_path, x)
    assert not senza["ronzio"]["presente"]
    ronza = x + sum(seno(50.03 * h, 60, 0.004 / h) for h in (1, 2, 3, 4, 5))
    a = misura(tmp_path, ronza)
    assert a["ronzio"]["presente"] and a["ronzio"]["freq"] == 50 and a["ronzio"]["sporgenza_db"] > 10
    assert {50, 100, 150} & {h["freq"] for h in a["ronzio"]["armoniche"]}
    assert any("Ronzio" in v["testo"] for v in a["avvisi"])
    b = misura(tmp_path, x + sum(seno(60 * h, 60, 0.004 / h) for h in (1, 2, 3, 4, 5)))
    assert b["ronzio"]["presente"] and b["ronzio"]["freq"] == 60
    # forte, sotto musica che non smette mai
    c = misura(tmp_path, musica(60, 5) + sum(seno(50 * h, 60, 0.05 / h) for h in (1, 2, 3, 4, 5)))
    assert c["ronzio"]["presente"]


def test_basso_in_sol_non_e_ronzio(tmp_path):
    """Il sol a 49 Hz tenuto a lungo, con pause: musica, non corrente."""
    x = musica(60, 6, 0.05)
    for i in range(0, 58, 4):
        x[i * FS:(i + 3) * FS] += seno(49.0, 3, 0.3) * np.hanning(3 * FS).astype(np.float32)
    assert not misura(tmp_path, x)["ronzio"]["presente"]


def test_rumore_di_fondo(tmp_path):
    r = np.random.default_rng(2)
    x = musica(40, 8)
    x[10 * FS:14 * FS] = 0
    x += (10 ** (-55 / 20) * r.standard_normal(len(x))).astype(np.float32)
    a = misura(tmp_path, x)
    assert a["rumore"]["fondo_db"] == pytest.approx(-55, abs=1) and a["rumore"]["certo"]
    fitto = (0.1 * r.standard_normal(20 * FS)).astype(np.float32)
    assert not misura(tmp_path, fitto)["rumore"]["certo"]


def test_risonanza():
    """Una scatola che risuona a 420 Hz su tutto il materiale; senza, niente a quella frequenza."""
    r = np.random.default_rng(4)
    x = sosfilt(butter(1, 800, fs=FS, output="sos"), r.standard_normal(30 * FS)).astype(np.float32) * 0.2
    y = x + 6 * sosfilt(butter(1, [412, 428], "bandpass", fs=FS, output="sos"), x).astype(np.float32)
    for z, attesa in ((x, False), (y, True)):
        m = analisi.Misuratore(1, tutto=False)
        m.dai(z[:, None])
        assert any(abs(q["freq"] - 420) < 25 and q["sporgenza_db"] >= 5 for q in m.risonanze()) == attesa
    m = analisi.Misuratore(1, tutto=False)
    m.dai(musica(40, 11)[:, None])
    assert not m.risonanze()                # note che vanno e vengono


def test_casi_vuoti(tmp_path):
    a = misura(tmp_path, np.zeros((5 * FS, 2), np.float32))
    assert a["lufs"] is None and a["correlazione"] is None and a["avvisi"][0]["livello"] == "grave"
    assert misura(tmp_path, seno(440, 0.05))["v"] == 1         # cinque centesimi di secondo
    x = seno(440, 5)
    c = misura(tmp_path, np.stack([x, -x], 1))
    assert c["correlazione"] == -1.0 and any("controfase" in v["testo"] for v in c["avvisi"])


def test_sbilancio(tmp_path):
    """Un canale più basso o muto si dice; due canali uguali di forma ma non di volume non sono «una registrazione mono»."""
    x = musica(8, 12)
    for g, livello, testo in ((1.0, "info", "è una registrazione mono"), (0.5, "attenzione", "destro è 6,0 dB più basso"),
                              (2.0, "attenzione", "sinistro è 6,0 dB più basso"), (0.0, "grave", "destro è muto")):
        a = misura(tmp_path, np.stack([x, g * x], 1))
        v = [q for q in a["avvisi"] if "canal" in q["testo"]]
        assert len(v) == 1 and v[0]["livello"] == livello and testo in v[0]["testo"], (g, v)
        assert a["sbilancio_db"] == pytest.approx(-20 * np.log10(g), abs=0.1) if g else a["sbilancio_db"] > 30
    assert misura(tmp_path, x)["sbilancio_db"] is None
    assert misura(tmp_path, np.zeros((FS, 2), np.float32))["sbilancio_db"] is None
    del a["sbilancio_db"]                   # analisi fatte prima che il campo ci fosse
    assert isinstance(analisi.avvisi(a), list)


def test_avanza_e_json(tmp_path):
    import json
    io_audio.scrivi(tmp_path / "x.wav", musica(65)[:, None])
    passi = []
    a = analisi.analizza(tmp_path / "x.wav", avanza=lambda f, m="": passi.append(f))
    assert json.loads(json.dumps(a, allow_nan=False)) == a
    assert passi == sorted(passi) and passi[-1] == 1.0 and len(passi) >= 4
