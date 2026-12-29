"""motore/converti.py: formati, canali separati, volume uniforme, tag; e i lavori dell'archivio che ci stanno sopra."""
import zipfile

import numpy as np
import pytest
import soundfile as sf

from comune import archivio, percorsi
from comune.errori import Conflitto, ErroreLavoro, NonTrovato
from motore import analisi, master
from motore import converti as C
from motore import io_audio as io

from test_io import ff
from test_operaio import brano, fai

FS = io.FS
BASE = {"formato": "mp3", "qualita": "alta", "canali": "come_sono", "freq": 0, "volume": False}


def toni(canali, secondi=2.0, fs=FS, ampiezza=0.3):
    """Ogni canale la sua nota: 300 Hz per il primo, 500 per il secondo..."""
    t = np.arange(round(secondi * fs)) / fs
    return np.stack([ampiezza * np.sin(2 * np.pi * (300 + 200 * c) * t) for c in range(canali)], 1)


def nota(x, fs=FS):
    x = x if x.ndim == 1 else x[:, 0]
    return round(np.abs(np.fft.rfft(x * np.hanning(len(x)))).argmax() * fs / len(x) / 10) * 10


@pytest.mark.parametrize("formato", C.ESTENSIONE)
def test_formati(tmp_path, formato):
    sf.write(tmp_path / "x.wav", toni(2, fs=44100), 44100, subtype="PCM_24")
    ff("-i", tmp_path / "x.wav", "-metadata", "title=Prova", tmp_path / "a.flac")
    f, d = C.converti(tmp_path / "a.flac", tmp_path, "Il mio: brano", {**BASE, "formato": formato})
    s = io.sonda(f)
    assert d["nome"] == f"Il mio_ brano.{C.ESTENSIONE[formato]}" and s["canali"] == 2 and abs(s["durata_s"] - 2) < 0.1
    assert s["freq"] == (48000 if formato == "opus" else 44100)
    io.decodifica(f, tmp_path / "u.wav")
    x = io.leggi(tmp_path / "u.wav")
    assert nota(x[:, 0]) == 300 and nota(x[:, 1]) == 500 and abs(np.abs(x[FS // 2:FS]).max() - 0.3) < 0.03
    if formato in ("flac", "wav24", "wav32f"):
        a, b = sf.read(tmp_path / "x.wav")[0], sf.read(f)[0]
        assert np.abs(a - b).max() < 1e-6          # senza perdita


def test_copertina_e_tag(tmp_path):
    import json
    import subprocess
    sf.write(tmp_path / "x.wav", toni(2), FS)
    ff("-f", "lavfi", "-i", "color=red:s=64x64:d=1", "-frames:v", "1", tmp_path / "c.png")
    ff("-i", tmp_path / "x.wav", "-i", tmp_path / "c.png", "-map", "0", "-map", "1", "-c:v", "copy", "-disposition:v", "attached_pic", "-metadata", "title=Prova", tmp_path / "a.flac")
    for formato in ("mp3", "m4a", "flac", "ogg"):
        f, _ = C.converti(tmp_path / "a.flac", tmp_path, "a", {**BASE, "formato": formato})
        d = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", f], capture_output=True, check=True).stdout)
        tag = {k.lower(): v for q in (d["format"], *d["streams"]) for k, v in q.get("tags", {}).items()}
        assert tag["title"] == "Prova" and any(s["codec_type"] == "video" for s in d["streams"]) == (formato != "ogg")


@pytest.mark.parametrize("canali,modo,attesi", [(2, "separati", [(300,), (500,)]), (5, "coppie", [(300, 500), (700, 900), (1100,)]), (16, "separati", None)])
def test_canali_separati(tmp_path, canali, modo, attesi):
    sf.write(tmp_path / "x.wav", toni(canali), FS, subtype="PCM_24")
    attesi = attesi or [(300 + 200 * c,) for c in range(canali)]
    f, d = C.converti(tmp_path / "x.wav", tmp_path, "Sala", {**BASE, "formato": "wav24", "canali": modo})
    with zipfile.ZipFile(f) as z:
        assert d["file"] == len(attesi) == len(z.namelist()) and d["nome"].endswith(".zip")
        z.extractall(tmp_path / "z")
        letti = [sf.read(tmp_path / "z" / n, always_2d=True)[0] for n in z.namelist()]
    assert [tuple(nota(x[:, c]) for c in range(x.shape[1])) for x in letti] == attesi
    parti = C.dividi(tmp_path / "x.wav", tmp_path, modo)
    assert np.array_equal(np.concatenate([sf.read(p, always_2d=True)[0] for p, _ in parti], 1), sf.read(tmp_path / "x.wav")[0])


def test_mono_stereo_e_limiti(tmp_path):
    sf.write(tmp_path / "m.wav", toni(1), FS)
    sf.write(tmp_path / "n.wav", toni(10), FS)
    assert io.sonda(C.converti(tmp_path / "m.wav", tmp_path, "a", {**BASE, "canali": "stereo"})[0])["canali"] == 2
    assert io.sonda(C.converti(tmp_path / "m.wav", tmp_path, "a", {**BASE, "canali": "separati"})[0])["canali"] == 1
    assert io.sonda(C.converti(tmp_path / "n.wav", tmp_path, "a", {**BASE, "canali": "mono", "formato": "wav16"})[0])["canali"] == 1
    assert io.sonda(C.converti(tmp_path / "n.wav", tmp_path, "a", BASE)[0])["canali"] == 2
    assert io.sonda(C.converti(tmp_path / "n.wav", tmp_path, "a", {**BASE, "formato": "wav24", "freq": 96000})[0])["freq"] == 96000
    with pytest.raises(ErroreLavoro):
        C.converti(tmp_path / "n.wav", tmp_path, "a", {**BASE, "formato": "flac"})
    with pytest.raises(ErroreLavoro):
        C.dividi(tmp_path / "m.wav", tmp_path, "separati")


def test_volume_uniforme(tmp_path):
    assert C.volume_pari({"lufs": -23.0, "picco_vero_db": -12.0}, 2) == 7.0
    assert C.volume_pari({"lufs": -23.0, "picco_vero_db": -3.0}, 2) == 1.5       # il picco comanda
    assert C.volume_pari({"lufs": -8.0, "picco_vero_db": 0.0}, 2) == -8.0 and C.volume_pari({"lufs": None}, 1) == 0.0
    assert C.volume_pari({"lufs": -23.0, "picco_vero_db": -12.0}, 1) == 3.99      # un canale si sente da due casse
    # misurato sul file finito: mono verso stereo a -16, rimasto mono a -19 su un canale
    io.scrivi(tmp_path / "m.wav", toni(1, 8, ampiezza=0.1).astype(np.float32))
    a = analisi.analizza(tmp_path / "m.wav")
    for canali, atteso in (("stereo", -16), ("come_sono", -19.01)):
        f, _ = C.converti(tmp_path / "m.wav", tmp_path, "a", {**BASE, "formato": "wav24", "canali": canali, "volume": True}, a)
        assert master.lufs(sf.read(f, always_2d=True)[0]) == pytest.approx(atteso, abs=0.1)


def test_dall_archivio(studio):
    """Registratore a 6 canali: si divide, i canali nuovi si analizzano, si converte e il file si scarica; poi scade."""
    p = archivio.progetto_crea("Prova")["id"]
    sf.write(percorsi.SORGENTI / "sala.wav", toni(6, 3), FS, subtype="PCM_24")
    s = archivio.sorgente_da_disco(p, "sala.wav")["id"]
    assert fai("analizza_sorgente")["stato"] == "fatto"
    m = archivio.sorgente(s)
    assert m["canali"] == 6 and any("6 canali" in a["testo"] for a in m["analisi"]["avvisi"])
    r = fai("dividi_canali", {"sorgente_id": s, "modo": "separati"})
    assert r["stato"] == "fatto", r["errore"]
    for _ in range(6):
        assert fai("analizza_sorgente")["stato"] == "fatto"
    nuove = [archivio.sorgente(i) for i in r["risultato"]["sorgenti"]]
    assert [x["nome"] for x in nuove] == [f"sala, canale {i}.wav" for i in range(1, 7)] and all(x["stato"] == "pronta" and x["canali"] == 1 for x in nuove)
    assert nota(io.leggi(archivio.sorgente_file(nuove[4]["id"]))) == 1100
    c = fai("converti", {"sorgente_id": s, "formato": "mp3", "volume": True})
    assert c["stato"] == "fatto", c["errore"]
    f, nome = archivio.convertito_file(c["id"])
    assert nome == "sala.mp3" and f.stat().st_size == c["risultato"]["byte"] > 1000
    assert percorsi.spazio()["convertiti"] == f.stat().st_size and archivio.convertiti_scaduti() == 0
    assert archivio.convertiti_scaduti(-1) == 1
    with pytest.raises(NonTrovato):
        archivio.convertito_file(c["id"])


def test_dividi_una_traccia(studio):
    b = brano({"Tutto": ("mix_stereo", toni(2, 12).astype(np.float32))})
    t = b["tracce"][0]
    r = fai("dividi_stereo", {"traccia_id": t["id"]})
    assert r["stato"] == "fatto", r["errore"]
    due = [archivio.traccia(i) for i in r["risultato"]["tracce"]]
    assert [x["nome"] for x in due] == ["Tutto, sinistra", "Tutto, destra"] and all(x["canali"] == 1 and x["madre_id"] == t["id"] for x in due)
    insieme = np.concatenate([io.leggi(archivio.traccia_file(x["id"])) for x in due], 1)
    assert np.array_equal(insieme, io.leggi(archivio.traccia_file(t["id"])))
    with pytest.raises(Conflitto):
        archivio.lavoro_accoda("dividi_stereo", {"traccia_id": due[0]["id"]})
