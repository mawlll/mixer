"""Trovare i brani in un concerto finto di cui si conosce la scaletta, e ritagliarli da due registrazioni."""
import numpy as np
import pytest

pytest.importorskip("numba")
from scipy.signal import butter, sosfilt  # noqa: E402

from comune import onda, percorsi  # noqa: E402
from comune.errori import ErroreLavoro  # noqa: E402
from motore import allinea, brani, io_audio  # noqa: E402

FS = 48000
R = np.random.default_rng(0)


def gruppo(secondi, seme=0, amp=0.15):
    """Cassa, rullante, basso, chitarra: a tempo, con una sospensione di due secondi a metà."""
    r = np.random.default_rng(seme)
    x = np.zeros(int(secondi * FS) + FS, np.float32)
    battuta = r.uniform(0.42, 0.6)
    k = np.arange(int(battuta * FS)) / FS
    for i in range(int(secondi / battuta)):
        j = int(i * battuta * FS)
        if secondi > 60 and abs(i * battuta - secondi / 2) < 1:
            continue
        nota = 41.2 * 2 ** (r.integers(0, 12) / 12)
        y = sum(np.sin(2 * np.pi * nota * a * k) / a for a in (1, 2, 3)) * np.exp(-2 * k)
        y += 0.4 * sum(np.sin(2 * np.pi * nota * 4 * a * k + a) / a for a in range(1, 14))
        y += (1.5 * np.sin(2 * np.pi * 55 * k) if i % 2 == 0 else 1.2 * r.standard_normal(len(k))) * np.exp(-18 * k)
        x[j:j + len(k)] += (amp * y).astype(np.float32)
    return x[:int(secondi * FS)]


def parlato(secondi, seme=0, amp=0.05):
    r = np.random.default_rng(seme)
    x = np.zeros(int(secondi * FS), np.float32)
    t = 0.2
    while t < secondi - 0.5:
        n = int(r.uniform(0.09, 0.2) * FS)
        k = np.arange(n) / FS
        f = r.uniform(120, 190)
        i = int(t * FS)
        x[i:i + n] += (amp * sum(np.sin(2 * np.pi * f * a * k) / a ** 0.8 for a in range(1, 18)) * np.hanning(n)).astype(np.float32)
        t += n / FS + r.choice([0.02, 0.06, 0.5], p=[0.5, 0.3, 0.2])
    return x


def applausi(secondi, seme=0, amp=0.06):
    r = np.random.default_rng(seme)
    return (amp * sosfilt(butter(2, [700, 9000], "bandpass", fs=FS, output="sos"), r.standard_normal(int(secondi * FS)))
            * np.hanning(int(secondi * FS)) ** 0.3).astype(np.float32)


def arpeggio(secondi, seme=0, amp=0.012):
    """Chitarra sola e piano: niente cassa né basso, note che si legano."""
    r = np.random.default_rng(seme)
    x = np.zeros(int((secondi + 3) * FS), np.float32)
    k = np.arange(int(2.5 * FS)) / FS
    for i in range(int(secondi / 0.3)):
        f = 196 * 2 ** (r.choice([0, 3, 7, 10, 12]) / 12)
        j = int(i * 0.3 * FS)
        x[j:j + len(k)] += (amp * sum(np.sin(2 * np.pi * f * a * k) / a ** 1.5 for a in range(1, 6)) * np.exp(-1.6 * k) * np.minimum(1, k / 0.004)).astype(np.float32)
    return x[:int(secondi * FS)]


def zitto(secondi):
    return np.zeros(int(secondi * FS), np.float32)


def concerto(tmp_path, scaletta):
    """[(cosa, secondi)] -> file e inizi veri."""
    pezzi, tempi, t = [], [], 0.0
    for i, (cosa, s) in enumerate(scaletta):
        x = {"gruppo": lambda: gruppo(s, i), "piano": lambda: gruppo(s, i, 0.045), "parlato": lambda: parlato(s, i),
             "applausi": lambda: applausi(s, i), "zitto": lambda: zitto(s)}[cosa]()
        pezzi.append(x)
        if cosa in ("gruppo", "piano"):
            tempi.append((t, t + s))
        t += s
    x = np.concatenate(pezzi)
    x += (0.0015 * R.standard_normal(len(x))).astype(np.float32)
    io_audio.scrivi(tmp_path / "live.wav", x[:, None])
    return tmp_path / "live.wav", tempi


def test_scaletta(tmp_path):
    f, veri = concerto(tmp_path, [("zitto", 15), ("gruppo", 120), ("applausi", 9), ("parlato", 30), ("piano", 100), ("applausi", 8),
                                  ("gruppo", 130), ("applausi", 7), ("gruppo", 30), ("parlato", 25), ("gruppo", 95), ("applausi", 12)])
    passi = []
    r = brani.trova(f, avanza=lambda q, m="": passi.append(q))
    assert passi == sorted(passi) and passi[-1] == 1.0
    p = r["proposte"]
    for a, b in zip(p, p[1:]):
        assert a["a"] <= b["da"] + 1e-6
    musica = [q for q in p if q["tipo"] != "parlato"]
    assert [q["tipo"] for q in musica] == ["brano", "brano", "brano", "spezzone", "brano"]
    for q, (a, b) in zip(musica, veri):
        assert -4 < q["da"] - a < 0.3 and -0.3 < q["a"] - b < 6
        assert 0.4 < q["fiducia"] <= 1 and q["perche"] and q["lufs"] < 0
        assert q["durata_s"] == pytest.approx(q["a"] - q["da"], abs=0.02)
    assert [q for q in p if q["tipo"] == "parlato"]
    secondi = sum(b - a for a, b in [(0, onda.info_wav(f).durata_s)])
    assert r["curva"]["passo_s"] == 1.0 and abs(len(r["curva"]["db"]) - secondi) <= 1


@pytest.mark.parametrize("prima", ["applausi", "parlato", "zitto"])
def test_introduzione_piano(tmp_path, prima):
    """Il brano comincia da una chitarra sola, 20 dB sotto: non va tagliata, e quello che c'era prima resta fuori."""
    s = {"applausi": applausi(12), "parlato": parlato(25), "zitto": zitto(12)}[prima]
    x = np.concatenate([gruppo(100, 5), s, zitto(2), arpeggio(22), gruppo(110, 6), arpeggio(12, 3), zitto(10)])
    x += (0.0008 * R.standard_normal(len(x))).astype(np.float32)
    io_audio.scrivi(tmp_path / "live.wav", x[:, None])
    due = [q for q in brani.trova(tmp_path / "live.wav")["proposte"] if q["tipo"] == "brano"]
    vero = 102 + len(s) / FS
    assert len(due) == 2 and due[0]["a"] < 108
    assert -4 < due[1]["da"] - vero < 0.3 and -0.3 < due[1]["a"] - (vero + 144) < 6


def test_sensibilita_e_troppo_lungo(tmp_path):
    """Due brani con 4 secondi di pausa in mezzo: insieme se si vuole prudenza, divisi se si chiede; oltre il massimo
    si divide comunque, nel punto più vuoto."""
    f, _ = concerto(tmp_path, [("gruppo", 70), ("zitto", 4), ("gruppo", 60)])
    quanti = lambda **k: [q for q in brani.trova(f, **k)["proposte"] if q["tipo"] != "parlato"]     # noqa: E731
    assert len(quanti(sensibilita=0.1)) == 1
    assert len(quanti(sensibilita=1.0)) == 2
    divisi = quanti(sensibilita=0.1, durata_min_s=30, durata_max_s=100)
    assert len(divisi) == 2 and 66 < divisi[1]["da"] < 76


def test_senza_musica(tmp_path):
    for i, x in enumerate((zitto(40), 0.01 * R.standard_normal(40 * FS).astype(np.float32), applausi(60, amp=0.2), zitto(0.4))):
        io_audio.scrivi(tmp_path / f"{i}.wav", x[:, None])
        assert not [q for q in brani.trova(tmp_path / f"{i}.wav")["proposte"] if q["tipo"] == "brano"]


# ------------------------------------------------------------------------------ ritaglio
@pytest.fixture
def live(tmp_path):
    """Mixer (stereo) e registratore (mono, riverberato, 31,5 s dopo, orologio diverso), più un file che non c'entra."""
    import soxr
    x = np.concatenate([gruppo(80, 1), zitto(2), gruppo(60, 2)])
    r = np.random.default_rng(3)
    x += (r.standard_normal(len(x)) * 0.05 * (np.sin(np.arange(len(x)) / FS * 9.7 + np.sin(np.arange(len(x)) / FS * 2.3) * 4) > 0.6)).astype(np.float32)
    io_audio.scrivi(tmp_path / "mixer.wav", np.stack([x, 0.8 * x], 1))
    sala = soxr.resample(sosfilt(butter(2, [150, 6000], "bandpass", fs=FS, output="sos"), x).astype(np.float32), 1e6, 1e6 + 55, quality="VHQ")
    reg = np.concatenate([zitto(31.5), 0.2 * sala])
    io_audio.scrivi(tmp_path / "sala.wav", (reg + 0.002 * r.standard_normal(len(reg)).astype(np.float32))[:, None])
    io_audio.scrivi(tmp_path / "altro.wav", gruppo(90, 77)[:, None])
    (tmp_path / "uscita").mkdir()
    return tmp_path, {1: {"percorso": tmp_path / "mixer.wav", "nome": "mixer.wav"}, 2: {"percorso": tmp_path / "sala.wav", "nome": "sala.mp3"},
                      3: {"percorso": tmp_path / "altro.wav", "nome": "altro.wav"}}


def test_ritaglia_e_allinea(live):
    cartella, sorgenti = live
    passi = []
    nuove, durata, al = brani.ritaglia([{"sorgente_id": 1, "da": 20.0, "a": 75.0, "ruolo": "mix_stereo"},
                                        {"sorgente_id": 2, "da": 20.0, "a": 70.0, "ruolo": "ambiente", "nome": "Sala"},
                                        {"sorgente_id": 3, "da": 5.0, "a": 60.0, "ruolo": "altro"}],
                                       sorgenti, cartella / "uscita", avanza=lambda f, m="": passi.append(f))
    assert durata == 55.0 and passi == sorted(passi) and passi[-1] == 1.0
    assert [t["nome"] for t in nuove] == ["mixer", "Sala", "altro"] and [t["sorgente_id"] for t in nuove] == [1, 2, 3]
    for t in nuove:
        i = onda.info_wav(t["file"])
        assert (i.campioni, i.freq, i.decimale) == (55 * FS, FS, True) and percorsi.file_picchi(t["file"]).exists()
        assert t["dettagli"]["lufs"] < 0 and t["origine"] == "ritaglio"
    assert al["riferimento_id"] == 1
    sala, altro = al["voci"]
    assert sala["applicato"] and abs(sala["scarto_s"] + 47 * sala["deriva_ppm"] * 1e-6 - 31.5 - 47 * 55e-6) < 0.0005
    assert "31,5" in sala["testo"]
    assert not altro["applicato"] and altro["fiducia"] < allinea.SOGLIA_FIDUCIA and "non sono sicuro" in altro["testo"]
    # la prova che conta: le due tracce adesso battono insieme
    z = allinea.trova_scarto(io_audio.leggi(nuove[0]["file"]), io_audio.leggi(nuove[1]["file"]), 1.0)
    assert z["fiducia"] >= 0.8 and abs(z["scarto_s"]) < 0.0003


@pytest.mark.parametrize("segno", [-1, 1])
def test_ritaglia_avvisa_onda_rovesciata(live, segno):
    """Stesso suono col segno opposto: si avvisa e basta, l'audio resta com'è."""
    cartella, sorgenti = live
    x = io_audio.leggi(sorgenti[1]["percorso"])[:, :1]
    for s, f in ((3, np.concatenate([zitto(4)[:, None], segno * 0.3 * x])), (2, segno * io_audio.leggi(sorgenti[2]["percorso"]))):
        io_audio.scrivi(sorgenti[s]["percorso"], f)
    nuove, _, al = brani.ritaglia([{"sorgente_id": i, "da": 20.0, "a": 60.0, "ruolo": "altro"} for i in (1, 3, 2)], sorgenti, cartella / "uscita")
    for v in al["voci"]:
        assert v["applicato"] and v["polarita"] == segno and ("Inverti fase" in v["testo"]) == (segno < 0), v
    a, b = (io_audio.leggi(t["file"])[FS:-FS, 0] for t in nuove[:2])
    assert np.sign(np.dot(a, b)) == segno


def test_ritaglia_senza_allineare(live):
    """Multitraccia dello stesso registratore: tempi com'erano, le più corte finiscono in silenzio."""
    cartella, sorgenti = live
    nuove, durata, al = brani.ritaglia([{"sorgente_id": 1, "da": 10.0, "a": 20.0, "ruolo": "voce"},
                                        {"sorgente_id": 2, "da": 40.0, "a": 60.0, "ruolo": "basso"}], sorgenti, cartella / "uscita", False)
    assert durata == 20.0 and al is None
    a, b = (io_audio.leggi(t["file"]) for t in nuove)
    assert len(a) == len(b) == 20 * FS and not a[10 * FS:].any()
    assert np.array_equal(a[1000:9 * FS], io_audio.leggi(sorgenti[1]["percorso"], 10, 19)[1000:])


def test_ritagli_sbagliati(live):
    cartella, sorgenti = live
    for da, a in ((500.0, None), (10.0, 10.5)):
        with pytest.raises(ErroreLavoro):
            brani.ritaglia([{"sorgente_id": 1, "da": da, "a": a, "ruolo": "voce"}], sorgenti, cartella / "uscita")
