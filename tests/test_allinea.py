"""Allineamento con verità nota: scarto, deriva, timbro, riverbero e volume imposti da qui."""
import numpy as np
import pytest

pytest.importorskip("numba")
import soxr  # noqa: E402
from scipy.signal import butter, fftconvolve, sosfilt  # noqa: E402

from motore import allinea, io_audio  # noqa: E402

FS = 48000


def suonata(secondi: float, seme: int, scala_tempo: float = 1.0, seme_mano: int = 0) -> dict[str, np.ndarray]:
    """Un gruppo finto: batteria, basso, voce su un tempo irregolare. Stesso `seme` = stesso brano; `seme_mano`
    cambia i colpi come li cambierebbe un'altra esecuzione."""
    r, mano = np.random.default_rng(seme), np.random.default_rng(seme_mano + 1000)
    n = int(secondi * FS)
    parti = {k: np.zeros(n + FS, np.float32) for k in ("batteria", "basso", "voce")}
    t, colpo = 0.0, 0
    nota = 55.0
    while t < secondi - 0.6:
        i = int((t * scala_tempo + mano.normal(0, 0.004)) * FS) if scala_tempo * t < secondi - 0.6 else 0
        i = max(0, i)
        k = np.arange(int(0.25 * FS)) / FS
        if colpo % 4 == 0:
            parti["batteria"][i:i + len(k)] += (0.8 * np.sin(2 * np.pi * (50 * k + 6 * (1 - np.exp(-k * 40)))) * np.exp(-k * 14)).astype(np.float32)
        elif colpo % 4 == 2:
            parti["batteria"][i:i + len(k)] += (0.4 * mano.standard_normal(len(k)) * np.exp(-k * 25)).astype(np.float32)
        parti["batteria"][i:i + 2400] += (0.12 * mano.standard_normal(2400) * np.exp(-np.arange(2400) / 500)).astype(np.float32)
        if colpo % 2 == 0:
            nota = 55.0 * 2 ** (r.integers(0, 12) / 12)
            k = np.arange(int(0.4 * FS)) / FS
            fase = mano.uniform(0, 6)
            parti["basso"][i:i + len(k)] += (0.3 * sum(np.sin(2 * np.pi * nota * a * k + fase * a) / a for a in (1, 2, 3)) * np.exp(-k * 4)).astype(np.float32)
        if r.random() < 0.45:
            k = np.arange(int(r.uniform(0.15, 0.5) * FS)) / FS
            f = nota * 4 * (1 + 0.01 * np.sin(2 * np.pi * 5 * k))
            v = sum(np.sin(2 * np.pi * np.cumsum(f * a) / FS + mano.uniform(0, 6)) / a ** 1.2 for a in range(1, 9))
            parti["voce"][i:i + len(k)] += (0.25 * v * np.hanning(len(k))).astype(np.float32)
        t += r.uniform(0.17, 0.27)
        colpo += 1
    return {k: v[:n] for k, v in parti.items()}


def sala(x: np.ndarray, seme: int = 5) -> np.ndarray:
    """Suono diretto più due secondi di coda, più forte del diretto."""
    r = np.random.default_rng(seme)
    n = int(1.5 * FS)
    h = r.standard_normal(n) * np.exp(-np.arange(n) / (0.35 * FS)) * 0.03
    h[:300] = 0
    h[0] = 1.0
    return fftconvolve(x, h.astype(np.float32))[:len(x)].astype(np.float32)


def due_registrazioni(secondi: float, scarto: float, ppm: float, prima: float, dopo: float, seme: int = 1):
    """(mixer, registratore): il mixer ha soprattutto voce e basso, la sala soprattutto batteria, riverbero e brusio.
    `scarto` in campioni interi del registratore, `ppm` = quanto il suo orologio corre di più."""
    p = suonata(secondi, seme)
    mixer = p["voce"] + 0.7 * p["basso"] + 0.12 * p["batteria"]
    aria = 0.25 * p["voce"] + 0.25 * p["basso"] + p["batteria"]
    aria = sosfilt(butter(2, [90, 6500], "bandpass", fs=FS, output="sos"), aria).astype(np.float32)
    aria = sala(aria)
    aria = soxr.resample(aria, 1e6, 1e6 + ppm, quality="VHQ")
    r = np.random.default_rng(seme + 50)
    n = int((prima + secondi + dopo) * FS)
    reg = (0.004 * r.standard_normal(n)).astype(np.float32)
    i = round(scarto * FS)
    a, b = max(0, i), min(n, i + len(aria))
    reg[a:b] += aria[a - i:b - i]
    return mixer[:, None].astype(np.float32), 0.05 * np.tanh(2.5 * reg)[:, None]


@pytest.mark.parametrize("scarto,ppm", [(7.3125, 0.0), (41.25, 63.0), (-12.5, -48.0)])
def test_mixer_e_sala(scarto, ppm):
    mixer, reg = due_registrazioni(150, scarto, ppm, max(0, scarto), 10)
    r = allinea.trova_scarto(mixer, reg)
    assert r["fiducia"] >= allinea.SOGLIA_FIDUCIA
    assert abs(r["deriva_ppm"] - ppm) < 3
    for t in (15, 75, 135):         # conta l'errore lungo tutto il brano, non solo all'inizio
        vero, detto = scarto + t * ppm * 1e-6, r["scarto_s"] + t * r["deriva_ppm"] * 1e-6
        assert abs(vero - detto) < 0.0005


def test_file_lunghi_a_blocchi(tmp_path):
    """Sorgenti su disco, lo stesso concerto con scarto grande: si cerca un tratto in tutto l'altro file."""
    mixer, reg = due_registrazioni(400, 310.0, 71.0, 310, 60)
    io_audio.scrivi(tmp_path / "m.wav", mixer)
    io_audio.scrivi(tmp_path / "r.wav", reg)
    passi = []
    r = allinea.trova_scarto_file(tmp_path / "m.wav", tmp_path / "r.wav", 120, 300, avanza=lambda f, m="": passi.append(f))
    assert r["fiducia"] >= 0.8 and abs(r["deriva_ppm"] - 71) < 3
    assert abs(r["scarto_s"] + 210 * r["deriva_ppm"] * 1e-6 - 310 - 210 * 71e-6) < 0.0005
    assert len(passi) > 10 and passi == sorted(passi) and passi[-1] == 1.0
    # l'utente ha indicato bene la zona: stesso risultato; l'ha indicata male: si trova lo stesso
    for zona in (425.0, 5.0):
        z = allinea.trova_scarto_file(tmp_path / "m.wav", tmp_path / "r.wav", 120, 180, vicino_a=zona, raggio_s=20)
        assert z["fiducia"] >= 0.8
        assert abs(z["scarto_s"] + 150 * z["deriva_ppm"] * 1e-6 - 310 - 150 * 71e-6) < 0.0005


def test_solo_in_parte_in_comune():
    """Il registratore si è fermato a metà: conta solo quello che c'è."""
    mixer, reg = due_registrazioni(160, 4.0, 30.0, 4, 0)
    r = allinea.trova_scarto(mixer, reg[:80 * FS])
    assert r["fiducia"] >= allinea.SOGLIA_FIDUCIA and abs(r["scarto_s"] - 4.0) < 0.002


@pytest.mark.parametrize("chi", ["riferimento", "altro"])
def test_registratore_in_pausa(tmp_path, chi):
    """Uno dei due si è fermato 5,46 s a metà: due tratti, tutti e due a tempo."""
    mixer, reg = due_registrazioni(200, 20.0, 40.0, 20, 5)
    taglio, buco = 90.0, 5.46
    i, n = round(taglio * FS), round(buco * FS)
    if chi == "riferimento":
        io_audio.scrivi(tmp_path / "m.wav", np.concatenate([mixer[:i], mixer[i + n:]]))
        io_audio.scrivi(tmp_path / "r.wav", reg)
        attesi = (20.0, 20.0 + buco)
    else:
        j = i + 20 * FS
        io_audio.scrivi(tmp_path / "m.wav", mixer)
        io_audio.scrivi(tmp_path / "r.wav", np.concatenate([reg[:j], reg[j + n:]]))
        attesi = (20.0, 20.0 - buco)
    r = allinea.trova_scarto_file(tmp_path / "m.wav", tmp_path / "r.wav")
    assert r["fiducia"] >= allinea.SOGLIA_FIDUCIA and len(r["tratti"]) == 2
    a, b = r["tratti"]
    assert abs(a["scarto_s"] - attesi[0]) < 0.001 and abs(b["scarto_s"] + 90 * 40e-6 - attesi[1] - 90 * 40e-6) < 0.001
    if chi == "riferimento":
        assert a["a"] == b["da"] and abs(a["a"] - taglio) < 1.0
    else:
        assert abs(a["a"] - taglio) < 1.0 and abs(b["da"] - taglio - buco) < 1.0
    # rimesso in pari: il controllo dell'onda dà zero prima e dopo il salto
    m = io_audio.leggi(tmp_path / "m.wav")
    y = allinea.riporta(tmp_path / "r.wav", r["tratti"], 0.0, len(m))
    assert len(y) == len(m)
    for s in (30, 120):
        z = allinea.trova_scarto(m[s * FS:(s + 50) * FS], y[s * FS:(s + 50) * FS], 1.0)
        assert z["fiducia"] >= 0.8 and abs(z["scarto_s"]) < 0.0003 and abs(z["deriva_ppm"]) < 6


def test_pezzo_corto_fra_due_pause(tmp_path, monkeypatch):
    """Il registratore si è fermato due volte a poca distanza: anche il pezzo in mezzo va ritrovato, non lasciato muto."""
    mixer, reg = due_registrazioni(600, 20.0, 40.0, 20, 5)
    a, b, n = (290 + 20) * FS, (330 + 20) * FS, 8 * FS              # manca 290-298 e 330-338: in mezzo 32 secondi buoni
    io_audio.scrivi(tmp_path / "m.wav", mixer)
    io_audio.scrivi(tmp_path / "r.wav", np.concatenate([reg[:a], reg[a + n:b], reg[b + n:]]))
    dentro = lambda r: [t for t in r["tratti"] if t["da"] < 314 < t["a"]]     # noqa: E731
    r = allinea.trova_scarto_file(tmp_path / "m.wav", tmp_path / "r.wav")
    assert r["fiducia"] >= allinea.SOGLIA_FIDUCIA and len(r["tratti"]) == 3 and len(dentro(r)) == 1
    t = dentro(r)[0]
    assert abs(t["da"] - 298) < 1 and abs(t["a"] - 330) < 1 and abs(t["scarto_s"] + 314 * t["deriva_ppm"] * 1e-6 - 12.0 - 314 * 40e-6) < 0.002


def test_non_finge():
    """Cose diverse, la stessa canzone rifatta, rumore, silenzio: la fiducia resta sotto la soglia."""
    a = suonata(90, 1)
    b = suonata(90, 2)
    c = suonata(90, 1, scala_tempo=1.0, seme_mano=9)        # stesse note, altra esecuzione
    d = suonata(90, 1, scala_tempo=1.01, seme_mano=9)
    somma = lambda p: (p["voce"] + p["basso"] + p["batteria"])[:, None]     # noqa: E731
    rumore = np.random.default_rng(3).standard_normal((60 * FS, 1)).astype(np.float32) * 0.1
    for altro in (somma(b), somma(c), somma(d), rumore, np.zeros((60 * FS, 2), np.float32)):
        assert allinea.trova_scarto(somma(a), altro)["fiducia"] < allinea.SOGLIA_FIDUCIA


def test_stesso_file_e_polarita():
    p = suonata(40, 4)
    x = (p["voce"] + p["basso"] + p["batteria"])[:, None]
    y = np.concatenate([np.zeros((12345, 1), np.float32), -0.3 * x])
    r = allinea.trova_scarto(x, y)
    assert r["fiducia"] > 0.9 and r["polarita"] == -1 and r["quota_segno"] == 1 and r["deriva_ppm"] == 0
    assert abs(r["scarto_s"] * FS - 12345) < 0.05
    # oltre il massimo chiesto non si trova niente di buono
    assert allinea.trova_scarto(x, y, massimo_s=0.1)["fiducia"] < allinea.SOGLIA_FIDUCIA


def test_canale_in_controfase():
    p = suonata(40, 4)
    x = p["voce"] + p["batteria"]
    r = allinea.trova_scarto(np.stack([x, -x], 1), x[:, None])
    assert r["fiducia"] > 0.9 and abs(r["scarto_s"]) < 1e-5


def test_troppo_corti():
    assert allinea.trova_scarto(np.ones((FS, 1), np.float32), np.ones((FS, 1), np.float32))["fiducia"] == 0


def test_applica_annulla_scarto_e_deriva():
    t = np.arange(20 * FS) / FS
    x = sum(np.sin(2 * np.pi * f * t + f) for f in (97.0, 1000.0, 5003.0, 12000.0)).astype(np.float32) * 0.2
    ppm, scarto = 85.0, 0.50003
    lungo = np.concatenate([np.zeros(FS, np.float32), x])
    storto = sum(np.sin(2 * np.pi * f * (np.arange(21 * FS) / FS - scarto) / (1 + ppm * 1e-6) + f) for f in (97.0, 1000.0, 5003.0, 12000.0)) * 0.2
    y = allinea.applica(storto.astype(np.float32)[:, None], scarto, ppm, len(x))
    assert y.shape == (len(x), 1) and y.dtype == np.float32 and len(lungo)
    errore = (y[:, 0] - x)[200:-200]
    assert 20 * np.log10(errore.std() / x.std()) < -80
    # spostamento di campioni interi: copia identica, silenzio dove non c'è niente
    z = allinea.applica(x[:, None], -10 / FS, 0.0, 100)
    assert (z[:10] == 0).all() and (z[10:, 0] == x[:90]).all()
    assert (allinea.applica(x[:, None], 500.0, 3.0, 100) == 0).all()


def test_ricordo_delle_impronte_non_riempie_il_disco(tmp_path, monkeypatch):
    monkeypatch.setattr(allinea.tempfile, "gettempdir", lambda: str(tmp_path))
    monkeypatch.setattr(allinea, "_calcola_impronta", lambda *a: np.ones((1000, 20), np.float32))
    monkeypatch.setattr(allinea, "RICORDI_BYTE", 100_000)
    fonte = lambda n: allinea._Fonte(1.0, (n,), None, None)
    cartella = tmp_path / "mixaggio_impronte"
    for n in range(8):
        allinea._impronta(fonte(n), 0, 1.0, lambda *a: None)
        assert sum(f.stat().st_size for f in cartella.iterdir()) <= 100_200
    assert len(list(cartella.iterdir())) == 2

    def pieno(f, x):
        f.write_bytes(b"meta'")
        raise OSError(28, "pieno")
    monkeypatch.setattr(allinea.np, "save", pieno)
    allinea._impronta(fonte(99), 0, 1.0, lambda *a: None)
    assert not [f for f in cartella.iterdir() if f.read_bytes() == b"meta'"]
