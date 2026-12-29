"""motore/pulizia.py: ogni pulizia toglie il suo difetto, e su un suono sano non fa danni."""
import numpy as np
import pytest
from scipy.signal import butter, resample_poly, sosfilt

from comune import schema
from comune.errori import Annullato, ErroreLavoro
from motore import io_audio as io
from motore import pulizia

from test_separa import strumenti, voce

FS = io.FS


def db(x):
    return 20 * np.log10(np.sqrt(np.mean(np.square(x, dtype=np.float64))) + 1e-12)


def passo_basso(x, hz):
    return sosfilt(butter(4, hz, fs=FS, output="sos"), x, axis=0).astype(np.float32)


# ------------------------------------------------------------------------------ declip
def test_declip_ricostruisce():
    x = np.tanh(1.2 * (strumenti(8) + voce(8)))
    tetto = np.abs(x).max() * 0.4
    tagliato = np.clip(x, -tetto, tetto * 0.9)           # asimmetrico, come un ingresso vero
    y, passo = pulizia.declip(tagliato)
    guasto = (x > tetto * 0.9) | (x < -tetto)
    print(passo, "errore prima", db((tagliato - x)[guasto]), "dopo", db((y - x)[guasto]))
    assert db((y - x)[guasto]) < db((tagliato - x)[guasto]) - 2.5
    assert np.array_equal(y[~guasto & (np.abs(tagliato) < tetto * 0.85)], tagliato[~guasto & (np.abs(tagliato) < tetto * 0.85)])
    assert np.abs(y).max() <= 2 * tetto and passo["valore"] > 10


def test_declip_dopo_ricampionamento():
    """Tagliato a 44,1 kHz e poi portato a 48: le creste non sono più piatte al campione."""
    x = resample_poly(np.tanh(1.2 * (strumenti(8) + voce(8))).astype(np.float64), 147, 160, axis=0)
    t = np.abs(x).max() * 0.4
    tagliato = resample_poly(np.clip(x, -t, t), 160, 147, axis=0).astype(np.float32)
    vero = resample_poly(x, 160, 147, axis=0)
    y, passo = pulizia.declip(tagliato)
    guasto = np.abs(vero) > t
    print(passo, db((tagliato - vero)[guasto]), db((y - vero)[guasto]))
    assert passo["valore"] > 5 and db((y - vero)[guasto]) < db((tagliato - vero)[guasto]) - 1.5


def test_declip_lascia_stare_il_sano():
    for x in (strumenti(8), voce(8), np.tanh(1.5 * strumenti(8)).astype(np.float32)):
        y, passo = pulizia.declip(x)
        assert passo["valore"] == 0 and np.array_equal(x, y), passo


def test_declip_note_tenute_e_annullo():
    x = voce(6)
    t = np.abs(x).max() * 0.7
    y, passo = pulizia.declip(np.clip(x, -t, t))
    guasto = np.abs(x) > t
    print(passo, db((y - x)[guasto]))
    assert db((y - x)[guasto]) < db((np.clip(x, -t, t) - x)[guasto]) - 15

    def basta(f, m=""):
        raise Annullato()
    with pytest.raises(Annullato):
        pulizia.declip(np.clip(x, -t, t), avanza=basta)


# ------------------------------------------------------------------------------ clic
def test_clic():
    x = passo_basso(strumenti(10), 9000)
    caso = np.random.default_rng(5)
    dove = np.sort(caso.choice(np.arange(1, 48), 20, replace=False)) * 10000 + 2500
    sporco = x.copy()
    for i in dove:
        sporco[i:i + caso.integers(1, 12), 0] += 0.5 * caso.choice([-1, 1])
    y, passo = pulizia.togli_clic(sporco)
    attorno = np.concatenate([np.arange(i - 5, i + 20) for i in dove])
    print(passo, db((sporco - x)[attorno, 0]), db((y - x)[attorno, 0]))
    assert passo["valore"] >= 14 and db((y - x)[attorno, 0]) < db((sporco - x)[attorno, 0]) - 8
    assert np.array_equal(y[:, 1], x[:, 1]) or db(y[:, 1] - x[:, 1]) < -60


def test_clic_non_tocca_la_batteria():
    for x in (strumenti(10), passo_basso(strumenti(10, seme=4), 9000), voce(10)):
        y, passo = pulizia.togli_clic(x)
        print(passo, db(y - x) - db(x))
        assert passo["valore"] <= 1 and db(y - x) < db(x) - 40


# ------------------------------------------------------------------------------ ronzio
def ronzio(secondi, hz, livello=0.02):
    t = np.arange(round(secondi * FS)) / FS
    f = 2 * np.pi * np.cumsum(hz + 0.04 * np.sin(2 * np.pi * t / 40)) / FS        # la rete vera oscilla un poco
    return np.repeat(sum(livello / k * np.sin(k * f + k) for k in (1, 2, 3, 5))[:, None], 2, 1).astype(np.float32)


def test_ronzio():
    x, h = strumenti(30) * 0.3, ronzio(30, 50.02)
    y, passo = pulizia.togli_ronzio(x + h, 50, 8)
    dentro = slice(2 * FS, -2 * FS)
    print(passo, "ronzio", db(h[dentro]), "resta", db((y - x)[dentro]), "musica", db(x))
    assert db((y - x)[dentro]) < db(h[dentro]) - 10 and passo["valore"] >= 3
    y, passo = pulizia.togli_ronzio(h, 50, 8)
    print("solo ronzio", db(y[dentro]))
    assert db(y[dentro]) < db(h[dentro]) - 20


def test_ronzio_non_mangia_il_basso():
    """Un giro di basso in Sol (49 Hz) e La: note, non ronzio."""
    t = np.arange(FS * 30) / FS
    nota = np.where((t // 0.5) % 4 < 2, 49.0, np.where((t // 0.5) % 4 < 3, 55.0, 65.4))
    f = 2 * np.pi * np.cumsum(nota) / FS
    x = np.repeat((sum(np.sin(f * k) / k for k in (1, 2, 3)) * 0.2 * np.exp(-(t % 0.5) * 3))[:, None], 2, 1).astype(np.float32)
    y, passo = pulizia.togli_ronzio(x, 50, 8)
    print(passo, db(y - x) - db(x))
    assert db(y - x) < db(x) - 20


# ------------------------------------------------------------------------------ rumore
@pytest.mark.parametrize("profilo", [(None, None), (0.0, 1.0)])
def test_rumore_spettrale(profilo):
    caso = np.random.default_rng(6)
    v = voce(16)
    v[:FS] = 0
    r = (caso.standard_normal(v.shape) * 0.01).astype(np.float32)
    y, passo = pulizia.rumore_spettrale(v + r, 12, *profilo)
    zitto = np.abs(v).max(axis=1) == 0
    zitto = np.convolve(zitto, np.ones(9600), "same") > 9599      # lontano dalla voce
    canta = np.abs(v).max(axis=1) > 0.05
    calo = db(r[zitto]) - db(y[zitto])
    print(passo, "calo nel silenzio", calo, "errore sulla voce", db((y - v)[canta]) - db(v[canta]), "prima", db(r[canta]) - db(v[canta]))
    assert 8 < calo <= 12.2
    assert db((y - v)[canta]) < db(r[canta]) - 1        # anche sotto la voce c'è meno errore di prima
    assert y.shape == v.shape


def test_rumore_spettrale_trasparente():
    """Rumore già bassissimo: la musica resta com'è, e il conto STFT ricompone il segnale."""
    x = strumenti(10)
    y, _ = pulizia.rumore_spettrale(x, 0.0001)
    assert db(y - x) < db(x) - 90
    y, _ = pulizia.rumore_spettrale(x, 8)
    print(db(y - x) - db(x))
    assert db(y - x) < db(x) - 15


def test_rumore_voce(tmp_path):
    caso = np.random.default_rng(7)
    v = voce(6)
    r = (caso.standard_normal(v.shape) * 0.02).astype(np.float32)
    # segnale di riferimento quasi intatto (riduzione minima): dice se il tempo torna al campione
    y, _ = pulizia.rumore_voce(v + r, 1, tmp_path)
    assert y.shape == v.shape
    a, b = (v + r)[:, 0], y[:, 0]
    x = np.fft.irfft(np.fft.rfft(b, 2 * len(a)) * np.conj(np.fft.rfft(a, 2 * len(a))))
    print("ritardo", int(x.argmax()))
    assert x.argmax() == 0
    z, passo = pulizia.rumore_voce(r, 20, tmp_path)
    print(passo, db(r) - db(z))
    assert db(z) < db(r) - 12 and not list(tmp_path.iterdir())


@pytest.mark.parametrize("n", [6 * FS, 6 * FS + 479])
def test_rumore_voce_fine_non_muta(tmp_path, n):
    """Il programma tace 30 ms prima se in coda trova zeri, e butta l'ultimo blocco incompleto di 480: la fine deve arrivare lo stesso."""
    v = voce(7)[:n] + (np.random.default_rng(7).standard_normal((n, 1)) * 0.02).astype(np.float32)
    y, _ = pulizia.rumore_voce(v, 1, tmp_path)
    assert y.shape == v.shape and all(abs(db(y[-k:][:240]) - db(v[-k:][:240])) < 3 for k in range(240, 1921, 240))
    a, b = v[:, 0], y[:, 0]
    x = np.fft.irfft(np.fft.rfft(b, 2 * len(a)) * np.conj(np.fft.rfft(a, 2 * len(a))))
    assert x.argmax() == 0


def test_rumore_voce_prima_di_una_pausa(tmp_path):
    """Anche prima di una pausa in mezzo, o di zeri in coda, la voce arriva fino alla fine; la pausa resta pausa."""
    v = voce(8) + (np.random.default_rng(7).standard_normal((8 * FS, 1)) * 0.02).astype(np.float32)
    v[3 * FS + 77:4 * FS] = 0
    v[7 * FS + 200:] = 0
    y, _ = pulizia.rumore_voce(v, 1, tmp_path)
    for fine in (3 * FS + 77, 7 * FS + 200):
        assert all(abs(db(y[fine - k:fine - k + 240]) - db(v[fine - k:fine - k + 240])) < 3 for k in range(240, 1921, 240))
    assert not y[3 * FS + 960:4 * FS - 960].any() and not y[7 * FS + 960:].any()


# ------------------------------------------------------------------------------ tutto insieme
def test_pulisci_intero(tmp_path):
    p = schema.valida_lavoro("pulisci", {"traccia_id": 1, "declip": True, "clic": True, "ronzio": {"attivo": True}, "rumore": {"attivo": True}})
    io.scrivi(tmp_path / "x.wav", np.clip(strumenti(8) + ronzio(8, 50), -0.5, 0.5))
    prima = (tmp_path / "x.wav").read_bytes()
    passi = []
    r = pulizia.pulisci(tmp_path / "x.wav", tmp_path / "u.wav", p, avanza=lambda f, m="": passi.append(f))
    assert [s["cosa"] for s in r["passi"]] == ["declip", "clic", "ronzio", "rumore"] and all(s["testo"] for s in r["passi"])
    assert len(io.leggi(tmp_path / "u.wav")) == 8 * FS and (tmp_path / "x.wav").read_bytes() == prima
    assert passi == sorted(passi) and passi[-1] == 1.0

    def basta(f, m=""):
        if f > 0.3:
            raise Annullato()
    with pytest.raises(Annullato):
        pulizia.pulisci(tmp_path / "x.wav", tmp_path / "w.wav", p, avanza=basta)
    assert sorted(f.name for f in tmp_path.iterdir()) == ["u.wav", "x.wav"]
    io.scrivi(tmp_path / "z.wav", np.zeros((FS, 1), np.float32))
    with pytest.raises(ErroreLavoro, match="muta"):
        pulizia.pulisci(tmp_path / "z.wav", tmp_path / "w.wav", p)
    p["rumore"]["profilo_da"], p["rumore"]["profilo_a"] = 100.0, 101.0
    with pytest.raises(ErroreLavoro, match="tratto di solo rumore"):
        pulizia.pulisci(tmp_path / "x.wav", tmp_path / "w.wav", p)


# ------------------------------------------------------------------------------ brani lunghi
def test_a_tratti_senza_giunte(monkeypatch):
    """Il brano lungo si pulisce a tratti: dove non c'è niente da togliere esce identico, e un difetto si toglie come da intero."""
    monkeypatch.setattr(pulizia, "_TRATTO", 6 * FS)
    monkeypatch.setattr(pulizia, "_BORDO", 2 * FS)
    x = 0.5 * (strumenti(25) + voce(25))
    y, passo = pulizia._a_tratti(lambda z, a: (z, {"cosa": "x", "testo": "niente", "valore": 0}), x, lambda *_: None)
    assert len(y) == len(x) and np.abs(y - x).max() < 1e-6 and passo["testo"] == "niente"
    visti = []
    y, passo = pulizia._a_tratti(lambda z, a: (z * 0.5, {"cosa": "x", "testo": "tolto", "valore": len(visti) or visti.append(1) or 0}),
                                 x, lambda f, *_: visti.append(f))
    assert np.abs(y - x / 2).max() < 1e-6 and "Brano lungo" in passo["testo"]
    ronzio = (0.02 * np.sin(2 * np.pi * 50 * np.arange(len(x)) / FS)).astype(np.float32)[:, None]
    y, _ = pulizia._a_tratti(lambda z, a: pulizia.togli_ronzio(z, 50, 4, avanza=a), x + ronzio, lambda *_: None)
    assert db((y - x)[2 * FS:-2 * FS]) < db(np.repeat(ronzio, 2, 1)) - 6


def test_profilo_a_pezzi_uguale_a_uno_solo():
    x = (np.random.default_rng(3).standard_normal((FS * 45, 2)) * 0.01).astype(np.float32)
    finestra = np.sqrt(np.hanning(pulizia._FFT + 1)[:-1])
    intero = (np.abs(pulizia._quadri(x[FS:FS * 44], finestra)) ** 2).sum(axis=2).mean(axis=0)
    assert np.allclose(pulizia._profilo(x, finestra, 1.0, 44.0, lambda *a: None), intero, rtol=1e-4)
