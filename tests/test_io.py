"""motore/io_audio.py: decodifica, tratti, scrittura con dither, codifica, forma d'onda."""
import subprocess

import numpy as np
import pytest
import soundfile as sf

from comune import onda
from comune.errori import Annullato, ErroreLavoro
from motore import io_audio as io

FS = io.FS


def seno(secondi=2.0, hz=1000.0, ampiezza=0.5, canali=2, fs=FS):
    t = np.arange(round(secondi * fs)) / fs
    return np.repeat((ampiezza * np.sin(2 * np.pi * hz * t))[:, None], canali, 1).astype(np.float32)


def ff(*argomenti):
    subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", *map(str, argomenti)], check=True, timeout=60)


@pytest.mark.parametrize("nome,opzioni", [
    ("a.mp3", ["-b:a", "192k"]), ("a.wma", ["-c:a", "wmav2"]), ("a.flac", []), ("a.m4a", ["-c:a", "aac"]),
    ("a.ogg", ["-c:a", "libvorbis"]), ("a.aif", []), ("a.wav", ["-c:a", "pcm_u8"])])
def test_decodifica_formati(tmp_path, nome, opzioni):
    sf.write(tmp_path / "x.wav", seno(3, fs=44100), 44100, subtype="PCM_16")
    ff("-i", tmp_path / "x.wav", *opzioni, tmp_path / nome)
    s = io.sonda(tmp_path / nome)
    assert s["freq"] == 44100 and s["canali"] == 2 and abs(s["durata_s"] - 3) < 0.15
    fatti = []
    durata = io.decodifica(tmp_path / nome, tmp_path / "u.wav", avanza=lambda f, m="": fatti.append(f))
    i = onda.info_wav(tmp_path / "u.wav")
    assert (i.freq, i.bit, i.decimale, i.canali) == (48000, 32, True, 2)
    assert durata == i.durata_s and abs(durata - 3) < 0.15 and fatti[-1] == 1.0
    x = io.leggi(tmp_path / "u.wav", 1, 2)
    assert x.dtype == np.float32 and x.shape == (FS, 2)
    spettro = np.abs(np.fft.rfft(x[:, 0] * np.hanning(FS)))
    assert abs(int(spettro.argmax()) - 1000) <= 1 and abs(np.sqrt(np.mean(x ** 2)) - 0.3536) < 0.02


def test_decodifica_video_e_nome_strano(tmp_path):
    f = tmp_path / "-strano: 'live' à %d.mp4"
    ff("-f", "lavfi", "-i", "testsrc=size=64x64:rate=5", "-f", "lavfi", "-i", "sine=frequency=500", "-t", "2",
       "-c:v", "mpeg4", "-c:a", "aac", f"file:{f}")
    assert io.sonda(f)["canali"] == 1
    assert abs(io.decodifica(f, tmp_path / "u.wav") - 2) < 0.1


def test_molti_canali_senza_disposizione(tmp_path):
    x = np.zeros((FS, 4), np.float32)
    x[:, 0], x[:, 1], x[:, 2] = 0.4, 0.2, 0.2
    sf.write(tmp_path / "q.wav", x, FS, subtype="FLOAT")
    disposizione = io.sonda(tmp_path / "q.wav")["_disposizione"]
    io.decodifica(tmp_path / "q.wav", tmp_path / "u.wav")
    y = io.leggi(tmp_path / "u.wav")
    assert y.shape[1] == 2
    if not disposizione or "channels" in disposizione:
        assert np.allclose(y[1000], [0.3, 0.1], atol=1e-4)


def test_file_cattivi(tmp_path):
    (tmp_path / "a.mp3").write_bytes(b"non sono audio" * 500)
    with pytest.raises(ErroreLavoro, match="non si legge"):
        io.decodifica(tmp_path / "a.mp3", tmp_path / "u.wav")
    ff("-f", "lavfi", "-i", "testsrc=size=64x64:rate=5", "-t", "1", "-c:v", "mpeg4", tmp_path / "muto.mp4")
    with pytest.raises(ErroreLavoro, match="nessuna pista audio"):
        io.sonda(tmp_path / "muto.mp4")
    # una lista che rimanda alla rete non deve far uscire nessuno
    (tmp_path / "l.wav").write_text("#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\nhttp://192.0.2.1/a.ts\n#EXT-X-ENDLIST\n")
    with pytest.raises(ErroreLavoro):
        io.decodifica(tmp_path / "l.wav", tmp_path / "u.wav")
    assert not list(tmp_path.glob("*u.wav"))


def test_annullo_uccide_e_pulisce(tmp_path):
    sf.write(tmp_path / "x.wav", seno(60), FS, subtype="PCM_16")

    def avanza(f, m=""):
        raise Annullato()
    with pytest.raises(Annullato):
        io.decodifica(tmp_path / "x.wav", tmp_path / "u.wav", avanza=avanza)
    assert [p.name for p in tmp_path.iterdir()] == ["x.wav"]
    with pytest.raises(ErroreLavoro, match="bloccato"):
        io.esegui_programma(["sleep", "30"], lambda r: None, stallo_s=1)


def test_leggi_tratti_e_blocchi(tmp_path):
    x = np.arange(FS * 2, dtype=np.float32)[:, None] / (FS * 2)
    io.scrivi(tmp_path / "a.wav", x)
    assert np.array_equal(io.leggi(tmp_path / "a.wav"), x)
    assert np.array_equal(io.leggi(tmp_path / "a.wav", 0.5, 1.25), x[FS // 2:FS * 5 // 4])
    assert len(io.leggi(tmp_path / "a.wav", 1.5, 99)) == FS // 2 and len(io.leggi(tmp_path / "a.wav", 9)) == 0
    pezzi = list(io.blocchi(tmp_path / "a.wav", 0.7))
    assert [len(p) for p in pezzi] == [33600, 33600, 28800] and np.array_equal(np.concatenate(pezzi), x)
    x[5] = np.nan
    io.scrivi(tmp_path / "n.wav", x)
    assert io.leggi(tmp_path / "n.wav")[5, 0] == 0


def test_rf64_grande_senza_scriverlo_tutto(tmp_path):
    """Oltre 4 GB la decodifica produce RF64: qui un RF64 vero di ffmpeg, corto, letto da tutti e due i lettori."""
    sf.write(tmp_path / "x.wav", seno(1), FS, subtype="PCM_16")
    ff("-i", tmp_path / "x.wav", "-c:a", "pcm_f32le", "-rf64", "always", tmp_path / "r.wav")
    assert (tmp_path / "r.wav").read_bytes()[:4] == b"RF64"
    assert onda.info_wav(tmp_path / "r.wav").campioni == FS == len(io.leggi(tmp_path / "r.wav"))


def test_scrivi_float_oltre_fondo_scala(tmp_path):
    x = seno(0.5, ampiezza=3.0)
    io.scrivi(tmp_path / "a.wav", x)
    assert np.array_equal(sf.read(tmp_path / "a.wav", dtype="float32")[0], x)


@pytest.mark.parametrize("formato,bit", [("pcm16", 16), ("pcm24", 24)])
def test_dither_tpdf(tmp_path, formato, bit):
    lsb = 2.0 ** (1 - bit)
    # un segnale sotto mezzo LSB: senza dither sparirebbe, col dither la media resta giusta
    x = np.full((FS * 4, 1), 0.3 * lsb, np.float32)
    io.scrivi(tmp_path / "a.wav", x, formato)
    y, _ = sf.read(tmp_path / "a.wav", dtype="float64", always_2d=True)
    assert sf.info(tmp_path / "a.wav").subtype == f"PCM_{bit}"
    assert abs(y.mean() / lsb - 0.3) < 0.01
    # rumore totale del TPDF: 1/4 LSB², indipendente dal segnale
    assert abs(((y - x) / lsb).var() - 0.25) < 0.01
    io.scrivi(tmp_path / "b.wav", x, formato)
    assert (tmp_path / "a.wav").read_bytes() == (tmp_path / "b.wav").read_bytes()
    io.scrivi(tmp_path / "c.wav", seno(0.2, ampiezza=2.0), formato)
    z, _ = sf.read(tmp_path / "c.wav", dtype="float64")
    assert z.max() <= 1 - lsb / 2 and z.min() == -1       # si ferma, non gira


def test_wav24_dispari(tmp_path):
    io.scrivi(tmp_path / "a.wav", np.zeros((3, 1), np.float32), "pcm24")
    assert (tmp_path / "a.wav").stat().st_size == 44 + 10 and sf.info(tmp_path / "a.wav").frames == 3


def test_codifica(tmp_path):
    x = seno(2)
    io.scrivi(tmp_path / "f.wav", x)
    io.codifica(tmp_path / "f.wav", tmp_path / "a.flac", "flac", "Canzone — «prova»")
    s = io.sonda(tmp_path / "a.flac")
    assert (s["codec"], s["bit"], s["freq"]) == ("flac", 24, 48000)
    y, _ = sf.read(tmp_path / "a.flac", dtype="float32")
    assert y.shape == x.shape and np.abs(y - x).max() < 3 * 2.0 ** -23
    io.scrivi(tmp_path / "i.wav", x, "pcm24")
    io.codifica(tmp_path / "i.wav", tmp_path / "b.flac", "flac")
    assert np.array_equal(sf.read(tmp_path / "i.wav", dtype="int32")[0], sf.read(tmp_path / "b.flac", dtype="int32")[0])
    io.codifica(tmp_path / "f.wav", tmp_path / "a.mp3", "mp3", "Canzone")
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=bit_rate:format_tags=title", "-of", "csv=p=0",
                        tmp_path / "a.mp3"], capture_output=True, text=True).stdout
    assert "320000" in r and "Canzone" in r
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.flac", "a.mp3", "b.flac", "f.wav", "i.wav"]


def test_ricampiona_andata_ritorno():
    x = seno(1, 5000)
    y = io.ricampiona(io.ricampiona(x, 48000, 44100), 44100, 48000)
    assert y.shape == x.shape and np.abs(y - x)[2000:-2000].max() < 1e-5


def test_picchi(tmp_path):
    caso = np.random.default_rng(3)
    x = (caso.random((FS * 25 + 77, 2), dtype=np.float32) * 1.6 - 0.8)
    x[123456, 1] = 1.5
    io.scrivi(tmp_path / "a.wav", x)
    assert io.picchi(tmp_path / "a.wav") == tmp_path / "a.picchi"
    tutto = onda.leggi_picchi(tmp_path / "a.picchi", punti=8000)
    assert tutto["canali"] == 2 and max(tutto["max"][1]) == 32767 and max(tutto["max"][0]) < 27000
    for punti in (8000, 1000, 50):
        p = onda.leggi_picchi(tmp_path / "a.picchi", 2.0, 5.0, punti)
        da, a = round(p["da"] * FS), round(p["a"] * FS)
        assert abs(min(p["min"][0]) - x[da:a, 0].min() * 32767) <= 1 and abs(max(p["max"][0]) - x[da:a, 0].max() * 32767) <= 1


def test_spazio():
    from pathlib import Path
    io.spazio_libero(Path("/tmp/non/esiste"), 0)
    with pytest.raises(ErroreLavoro, match="spazio"):
        io.spazio_libero(Path("/tmp"), 1e15)


def test_mp3_non_supera_il_massimo(tmp_path):
    """Un mix schiacciato contro il tetto: dopo l'MP3 i picchi ricrescono, il file finito deve restare sotto lo zero."""
    from motore.master import picco_vero
    r = np.random.default_rng(4)
    x = np.clip(r.standard_normal((6 * io.FS, 2)) * 0.8, -0.89, 0.89).astype(np.float32)
    io.scrivi(tmp_path / "f.wav", x)
    meno = io.codifica(tmp_path / "f.wav", tmp_path / "a.mp3", "mp3")
    io.decodifica(tmp_path / "a.mp3", tmp_path / "b.wav")
    assert meno > 0 and picco_vero(io.leggi(tmp_path / "b.wav")) <= 1.0


def test_mp3_picco_vero_a_pezzi(tmp_path):
    """Un basso al massimo proprio dove il file si taglia (30 s): niente picchi finti, quindi volume intatto."""
    from motore import master
    t = np.arange(61 * FS) / FS
    x = (10 ** (-0.5 / 20) * np.cos(2 * np.pi * 100 * t) * np.minimum(1, np.minimum(t, 61 - t) * 10))[:, None].astype(np.float32)
    io.scrivi(tmp_path / "a.wav", x)
    assert io.codifica(tmp_path / "a.wav", tmp_path / "a.mp3", "mp3") == 0
    vero = master.picco_vero(x)
    assert abs(20 * np.log10(vero) + 0.5) < 0.02
    for secondi in (30.0, 7.123):
        assert abs(20 * np.log10(master.picco_vero_pezzi(io.blocchi(tmp_path / "a.wav", secondi)) / vero)) < 0.02
    colpo = np.zeros((3 * FS, 1), np.float32)       # un picco vero a cavallo del taglio si vede
    colpo[FS - 1:FS + 1] = 0.8
    assert master.picco_vero_pezzi([colpo[:FS], colpo[FS:2 * FS], colpo[2 * FS:]]) == master.picco_vero(colpo) > 0.9
    assert master.picco_vero_pezzi([]) == 0 and master.picco_vero_pezzi([colpo]) == master.picco_vero(colpo)
    io.scrivi(tmp_path / "f.wav", x * 0.3)
    assert io.codifica(tmp_path / "f.wav", tmp_path / "a.mp3", "mp3") == 0
    assert not list(tmp_path.glob("*riascolto*"))


@pytest.mark.parametrize("nome", ["a.wav", "a.flac", "a.mp3"])
def test_troncato(tmp_path, nome):
    ff("-f", "lavfi", "-i", "sine=440:d=12", tmp_path / nome)
    for quota, manca in ((1.0, None), (0.5, 6)):
        f = tmp_path / f"t{quota}{nome[1:]}"
        dati = (tmp_path / nome).read_bytes()
        f.write_bytes(dati[:int(len(dati) * quota)])
        letti = io.decodifica(f, tmp_path / "u.wav")
        esito = io.troncato(f, io.sonda(f), letti)
        assert esito is None if manca is None else abs(esito - manca) < 0.7


# ------------------------------------------------------------------------------ brani lunghi
def test_vuoto_su_disco(tmp_path, monkeypatch):
    monkeypatch.setattr(io.percorsi, "AUDIO", tmp_path)
    monkeypatch.setattr(io, "GRANDE", 1000)
    x = io.vuoto((5000, 2))
    assert type(x) is np.ndarray and isinstance(x.base, np.memmap) and x.flags.writeable and not x.any()
    x[7] = -2
    y = io.copia(x)
    y[8] = 1
    assert (y[7] == -2).all() and not x[8].any() and io.picco(x) == 2 and io.mono(x)[7] == -2
    assert not list((tmp_path / "_lavori").iterdir())                       # nessun file da ripulire, neanche dopo un crollo
    monkeypatch.setattr(io.shutil, "disk_usage", lambda _: type("D", (), {"free": 10})())
    with pytest.raises(ErroreLavoro, match="spazio"):
        io.vuoto((5000, 2))


def test_ricampiona_a_pezzi_uguale(tmp_path, monkeypatch):
    x = np.random.default_rng(3).normal(0, 0.1, (75 * FS + 137, 2)).astype(np.float32)
    for da, a in ((FS, 44100), (44100, FS)):
        intero = io.ricampiona(x, da, a)
        with monkeypatch.context() as m:
            m.setattr(io.percorsi, "AUDIO", tmp_path)
            m.setattr(io, "GRANDE", 1000)
            pezzi = io.ricampiona(x, da, a)
        assert abs(len(intero) - len(pezzi)) <= 1
        n = min(len(intero), len(pezzi))
        assert np.abs(intero[:n] - pezzi[:n]).max() < 1e-5


def test_oltre_4_gb_rf64(tmp_path):
    """`attesi` enorme: la testata è quella dei file oltre i 4 GB, e la leggono noi, libsndfile e ffmpeg."""
    x = seno(1.5)
    with io.Scrittore(tmp_path / "l.wav", 2, "float32", 2 ** 30) as s:
        s.scrivi(x)
    assert (tmp_path / "l.wav").read_bytes()[:4] == b"RF64"
    i = onda.info_wav(tmp_path / "l.wav")
    assert (i.campioni, i.canali, i.bit) == (len(x), 2, 32)
    assert np.array_equal(io.leggi(tmp_path / "l.wav"), x) and np.array_equal(sf.read(tmp_path / "l.wav", dtype="float32")[0], x)
    ff("-i", tmp_path / "l.wav", "-c:a", "pcm_f32le", tmp_path / "c.wav")
    assert np.array_equal(io.leggi(tmp_path / "c.wav"), x)
