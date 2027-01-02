"""motore/disco.py: 44,1 kHz, immagine per CD col suo CUE, file separati, livelli."""
import io as _io
import re
import zipfile

import numpy as np
import pytest
import soundfile as sf

from comune import archivio, schema
from comune.errori import Conflitto, ErroreSchema
from motore import disco, master
from motore import io_audio as io

from test_operaio import brano, fai
from test_separa import strumenti, voce

FS = io.FS


def _tono(s, hz=997.0, livello=0.5):
    t = np.arange(round(s * FS)) / FS
    return np.repeat((livello * np.sin(2 * np.pi * hz * t))[:, None], 2, axis=1).astype(np.float32)


def test_a_44100_intonato_e_sotto_il_tetto():
    y, meno = disco.a_44100(_tono(3), -1.0)
    assert len(y) == 3 * 44100 and meno == 0
    spettro = np.abs(np.fft.rfft(y[:, 0] * np.hanning(len(y))))
    assert abs(np.argmax(spettro) / 3 - 997) < 0.4
    caso = np.random.default_rng(1).uniform(-1, 1, (FS * 2, 2)).astype(np.float32) * 0.9
    y, meno = disco.a_44100(caso, -1.0)
    assert meno > 0 and 20 * np.log10(master.picco_vero(y)) <= -0.98


def test_cue():
    t = disco.cue('Dal "vivo"', "Città", [{"titolo": "Uno", "pausa": None, "inizio": 0}, {"titolo": "Due", "pausa": 588 * 75 * 61, "inizio": 588 * (75 * 63 + 7)}]).decode("latin-1")
    assert "TITLE \"Dal 'vivo'\"" in t and 'PERFORMER "Città"' in t
    assert re.findall(r"INDEX (\d\d) (\S+)", t) == [("01", "00:00:00"), ("00", "01:01:00"), ("01", "01:03:07")]


def _due_versioni(studio, secondi=(12, 9), livelli=(-14, -14)):
    b = brano({"Base": ("mix_stereo", strumenti(secondi[0]))})
    fuori = []
    for k, lufs in enumerate(livelli):
        p = schema.predefiniti({t["id"]: t["ruolo"] for t in b["tracce"]})
        p["master"]["lufs"] = lufs
        fuori.append(archivio.versione_crea(b["id"], p, f"V{k}")["id"])
    return b, fuori


def test_cd_intero(studio):
    b, (uno, due) = _due_versioni(studio)
    p = {"progetto_id": b["progetto_id"], "titolo": "Dal vivo", "artista": "Noi", "formato": "cd", "livelli": "come_sono",
         "brani": [{"versione_id": uno, "pausa_s": 5}, {"versione_id": due, "pausa_s": 1.5, "guadagno_db": -3}, {"versione_id": uno, "pausa_s": 0}]}
    lav = fai("disco", p)
    assert lav["stato"] == "fatto", lav["errore"]
    r = lav["risultato"]
    print(r)
    f, nome = archivio.convertito_file(lav["id"])
    assert nome == "Dal vivo.zip" and r["file"] == 3
    with zipfile.ZipFile(f) as z:
        assert z.testzip() is None and z.namelist() == ["disco.wav", "disco.cue"]
        x, fs = sf.read(_io.BytesIO(z.read("disco.wav")))
        testo = z.read("disco.cue").decode("latin-1")
        with z.open("disco.wav") as g:
            assert sf.info(g).subtype == "PCM_16"
    assert fs == 44100 and len(x) % 588 == 0 and abs(len(x) / fs - r["durata_s"]) < 0.01
    segni = re.findall(r"INDEX (\d\d) (\d\d):(\d\d):(\d\d)", testo)
    posti = [((int(m) * 60 + int(s)) * 75 + int(q)) * 588 for _, m, s, q in segni]
    assert [i for i, *_ in segni] == ["01", "00", "01", "01"] and posti[0] == 0          # il primo non ha pausa, il terzo è attaccato
    assert posti[2] - posti[1] == round(1.5 * 75) * 588 and not x[posti[1]:posti[2]].any()   # silenzio vero
    assert x[posti[2]:posti[2] + 44100].any() and 20 * np.log10(np.abs(x).max()) <= -0.9
    forza = [master.misura(io.ricampiona(x[a:z].astype(np.float32), fs, FS))["lufs"] for a, z in ((posti[0], posti[1]), (posti[2], posti[3]))]
    assert abs(forza[0] - forza[1] - 3) < 0.2                                            # i 3 dB chiesti ci sono


def test_file_separati_e_livelli_pari(studio):
    b, (uno, due) = _due_versioni(studio, livelli=(-12, -18))
    for formato, est in (("wav16_44", "wav"), ("mp3", "mp3"), ("flac", "flac"), ("wav24", "wav")):
        lav = fai("disco", {"progetto_id": b["progetto_id"], "titolo": "Disco", "artista": "Noi", "formato": formato, "livelli": "pari",
                            "brani": [{"versione_id": uno}, {"versione_id": due}]})
        assert lav["stato"] == "fatto", lav["errore"]
        forza = []
        with zipfile.ZipFile(archivio.convertito_file(lav["id"])[0]) as z:
            assert z.namelist() == [f"01 Canzone.{est}", f"02 Canzone.{est}"]
            for n in z.namelist():
                (studio / n).write_bytes(z.read(n))
                s = io.sonda(studio / n)
                assert s["freq"] == (44100 if formato == "wav16_44" else 48000)
                io.decodifica(studio / n, studio / "x.wav")
                forza.append(master.misura(io.leggi(studio / "x.wav"))["lufs"])
        assert abs(forza[0] - forza[1]) < 0.3, (formato, forza)
        assert not lav["risultato"]["avvisi"]


def test_esporta_per_cd(studio):
    b, (uno, _) = _due_versioni(studio)
    lav = fai("esporta", {"versione_id": uno, "formato": "cd"})
    assert lav["stato"] == "fatto", lav["errore"]
    i = sf.info(archivio.resa_file(lav["risultato"]["resa_id"])[0])
    assert i.samplerate == 44100 and i.subtype == "PCM_16" and abs(i.duration - 12) < 0.01


def test_scaletta_e_difese(studio):
    b, (uno, due) = _due_versioni(studio)
    altro = archivio.progetto_crea("Altro")["id"]
    s = {"titolo": "D", "brani": [{"versione_id": uno}]}
    p = archivio.scaletta_scrivi(b["progetto_id"], s)
    assert p["scaletta"]["brani"] == [{"versione_id": uno, "pausa_s": 2, "guadagno_db": 0}] and p["scaletta"]["formato"] == "cd"
    with pytest.raises(ErroreSchema):
        archivio.scaletta_scrivi(altro, s)
    with pytest.raises(ErroreSchema):
        archivio.lavoro_accoda("disco", {**s, "progetto_id": altro})
    with pytest.raises(ErroreSchema):
        archivio.scaletta_scrivi(b["progetto_id"], {**s, "brani": [{"versione_id": uno, "guadagno_db": 3}]})
    lid = archivio.lavoro_accoda("disco", {**s, "progetto_id": b["progetto_id"]})["id"]
    for tipo, oid in (("versione", due), ("brano", b["id"])):
        with pytest.raises(Conflitto):
            archivio.cestina(tipo, oid)
    archivio.lavoro_annulla(lid)
    assert archivio.cestina("versione", due)
