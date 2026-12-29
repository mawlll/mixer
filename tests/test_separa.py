"""motore/separa.py: Demucs a blocchi (modelli veri, segnali corti) e completo meno strumentale."""
import sys
import types

import numpy as np
import pytest
from scipy.signal import butter, sosfilt

from comune.errori import Annullato, ErroreLavoro
from motore import io_audio as io
from motore import separa

FS = io.FS


def strumenti(secondi, seme=1):
    """Batteria, basso e accordi finti: attacchi, bassi e medi, stereo."""
    caso = np.random.default_rng(seme)
    n = round(secondi * FS)
    t = np.arange(n) / FS
    x = np.zeros((n, 2))
    for b in range(int(secondi * 2)):
        i = b * FS // 2 + int(caso.integers(0, 1500))        # un gruppo vero non è un metronomo
        m = min(n - i, FS // 3)
        u = np.arange(m) / FS
        attacco = np.clip(u / 0.002, 0, 1) * np.clip((m - np.arange(m)) / 480, 0, 1)
        x[i:i + m] += (attacco * caso.uniform(0.4, 0.65) * np.exp(-u * 18) * np.sin(2 * np.pi * 60 * u + 4 * np.exp(-u * 40)))[:, None]
        if b % 2:
            x[i:i + m] += 0.35 * caso.standard_normal((m, 2)) * np.exp(-u * 25)[:, None]
        nota = 41.2 * 2 ** (caso.integers(0, 12) / 12)
        for a in range(1, 6):
            x[i:i + m] += (attacco * 0.15 / a * np.sin(2 * np.pi * nota * a * u))[:, None]
            x[i:i + m, a % 2] += attacco * 0.08 / a * np.sin(2 * np.pi * nota * 6 * a * u) * np.exp(-u * 3)
    x += sosfilt(butter(2, 8000, fs=FS, output="sos"), caso.standard_normal((n, 2)), axis=0) * 0.01
    x = sosfilt(butter(8, 17000, fs=FS, output="sos"), x, axis=0)      # come un disco: niente fra 20 e 24 kHz
    return (x * (0.8 + 0.2 * np.sin(2 * np.pi * 0.2 * t))[:, None]).astype(np.float32)


def voce(secondi, seme=2):
    """Frasi: due secondi di canto (armoniche con vibrato), uno di silenzio."""
    t = np.arange(round(secondi * FS)) / FS
    fase = 2 * np.pi * np.cumsum(220 * (1 + 0.02 * np.sin(2 * np.pi * 5.5 * t))) / FS
    v = sum(np.sin(fase * k) / k for k in range(1, 12)) * 0.15 * np.clip(3 * np.sin(2 * np.pi * t / 3) + 1.5, 0, 1)
    return np.repeat(v[:, None], 2, 1).astype(np.float32)


# ------------------------------------------------------------------------------ Demucs
@pytest.mark.parametrize("parti,canali", [(4, 2), (6, 1)])
def test_separa(tmp_path, monkeypatch, parti, canali):
    """Blocchi corti apposta, così le giunture ci sono anche in un segnale di pochi secondi."""
    monkeypatch.setattr(separa, "BLOCCO_S", 6.0)
    monkeypatch.setattr(separa, "MARGINE_S", 1.0)
    x = strumenti(11)[:, :canali]
    io.scrivi(tmp_path / "x.wav", x)
    passi = []
    fatte = separa.separa(tmp_path / "x.wav", tmp_path / "u", parti, avanza=lambda f, m="": passi.append(f))
    assert len(fatte) == parti and {p["ruolo"] for p in fatte} >= {"batteria", "basso", "voce", "altro"}
    y = {p["ruolo"]: io.leggi(p["file"]) for p in fatte}
    assert all(v.shape == x.shape and np.isfinite(v).all() for v in y.values())
    residuo = fatte[0]["dettagli"]["separazione"]["residuo_db"]
    vero = 20 * np.log10(np.sqrt(np.mean((x - sum(y.values())) ** 2)) / np.sqrt(np.mean(x ** 2)))
    assert abs(residuo - vero) < 0.2 and residuo < -8
    energia = {r: float(np.mean(v ** 2)) for r, v in y.items()}
    assert energia["batteria"] > 10 * energia["voce"]
    assert passi == sorted(passi) and passi[-1] == 1.0 and len(passi) > 10
    assert sorted(p.name for p in (tmp_path / "u").iterdir()) == sorted(p["file"].name for p in fatte)


def test_giunture(tmp_path, monkeypatch):
    """Con un modello finto che restituisce l'ingresso, i blocchi ricomposti sono l'ingresso: nessun buco, nessun doppio."""
    import torch
    import demucs.apply
    import demucs.pretrained

    class Finto:
        sources = ["drums", "bass", "other", "vocals"]
        max_allowed_segment = 7.8

        def eval(self):
            pass
    monkeypatch.setattr(demucs.pretrained, "get_model", lambda *a, **k: Finto())
    monkeypatch.setattr(demucs.apply, "apply_model", lambda m, mix, **k: torch.stack([mix[0] * p for p in (0.5, 0.25, 0.125, 0.125)])[None])
    x = strumenti(130) + 0.01
    io.scrivi(tmp_path / "x.wav", x)
    fatte = separa.separa(tmp_path / "x.wav", tmp_path / "u", 4)
    assert fatte[0]["dettagli"]["separazione"]["residuo_db"] < -40        # resta l'andata e ritorno a 44,1 kHz


def test_separa_annullo_e_muto(tmp_path):
    io.scrivi(tmp_path / "z.wav", np.zeros((FS, 2), np.float32))
    with pytest.raises(ErroreLavoro, match="muta"):
        separa.separa(tmp_path / "z.wav", tmp_path / "u", 6)
    io.scrivi(tmp_path / "x.wav", strumenti(10))

    def avanza(f, m=""):
        if f > 0.05:
            raise Annullato()
    with pytest.raises(Annullato):
        separa.separa(tmp_path / "x.wav", tmp_path / "u", 6, avanza=avanza)
    assert not list((tmp_path / "u").iterdir())


# ------------------------------------------------------------------------------ sottrazione
@pytest.fixture
def scarto_grezzo(monkeypatch):
    """Lo scarto grezzo spetta a motore.allinea: qui gli si fa dire un valore impreciso di proposito."""
    def fai(scarto_s, deriva_ppm=0.0):
        finto = types.ModuleType("motore.allinea")
        finto.trova_scarto = lambda a, b, massimo_s=120.0: {"scarto_s": scarto_s, "deriva_ppm": deriva_ppm, "fiducia": 0.9}
        monkeypatch.setitem(sys.modules, "motore.allinea", finto)
        import motore
        monkeypatch.setattr(motore, "allinea", finto, raising=False)
    return fai


def ritarda(x, campioni, pendenza=0.0):
    """Lo stesso suono `campioni` più tardi, con l'orologio che va diverso."""
    y = np.empty_like(x)
    separa._sposta(x, y, 0, -campioni, -pendenza, separa._tavola())
    return y


@pytest.mark.parametrize("campioni,ppm,guadagno,grezzo", [
    (0, 0, 1.0, 0.0), (1234, 0, 0.5, 1230 / FS), (-700.37, 0, 1.6, -690 / FS), (300.5, 12, 0.8, 310 / FS), (90, 0, -0.7, 95 / FS)])
def test_sottrai_ritrova_la_voce(tmp_path, scarto_grezzo, campioni, ppm, guadagno, grezzo):
    s, v = strumenti(24), voce(24)
    io.scrivi(tmp_path / "c.wav", s * guadagno + v)
    io.scrivi(tmp_path / "s.wav", ritarda(s, campioni, ppm * 1e-6))
    scarto_grezzo(grezzo)
    r = separa.sottrai(tmp_path / "c.wav", tmp_path / "s.wav", tmp_path / "v.wav")
    print(r)
    y = io.leggi(tmp_path / "v.wav")
    tratto = slice(FS, -FS)
    errore = 20 * np.log10(np.sqrt(np.mean((y - v)[tratto] ** 2)) / np.sqrt(np.mean((s * guadagno)[tratto] ** 2)))
    assert r["credibile"] and r["fiducia"] > 0.7 and errore < -28
    assert abs(r["scarto_s"] * FS - campioni) < 0.3 and abs(r["deriva_ppm"] - ppm) < 0.5
    assert abs(r["guadagno_db"] - 20 * np.log10(abs(guadagno))) < 0.2


def test_sottrai_non_finge(tmp_path, scarto_grezzo):
    """Un'altra esecuzione non si cancella: lo deve dire. Con un compressore sul master: solo in parte."""
    s, v = strumenti(24), voce(24)
    scarto_grezzo(0.0)
    io.scrivi(tmp_path / "c.wav", s + v)
    io.scrivi(tmp_path / "s.wav", strumenti(24, seme=9))
    r = separa.sottrai(tmp_path / "c.wav", tmp_path / "s.wav", tmp_path / "v.wav")
    print(r)
    assert not r["credibile"] and r["fiducia"] < 0.35 and "non" in r["testo"]
    io.scrivi(tmp_path / "s.wav", np.tanh(3 * s) / 3)
    r2 = separa.sottrai(tmp_path / "c.wav", tmp_path / "s.wav", tmp_path / "v.wav")
    print(r2)
    assert r2["fiducia"] < 0.7 and r2["residuo_db"] > -25


def test_sottrai_canali_e_lunghezze_diverse(tmp_path, scarto_grezzo):
    s = strumenti(12).mean(axis=1, keepdims=True)
    scarto_grezzo(0.0)
    io.scrivi(tmp_path / "c.wav", np.repeat(s, 2, 1) + voce(12))
    io.scrivi(tmp_path / "s.wav", s[:9 * FS])
    r = separa.sottrai(tmp_path / "c.wav", tmp_path / "s.wav", tmp_path / "v.wav")
    y = io.leggi(tmp_path / "v.wav")
    assert r["credibile"] and y.shape == (12 * FS, 2)
    io.scrivi(tmp_path / "z.wav", np.zeros((3 * FS, 1), np.float32))
    with pytest.raises(ErroreLavoro, match="muta"):
        separa.sottrai(tmp_path / "c.wav", tmp_path / "z.wav", tmp_path / "v.wav")
