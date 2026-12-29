"""Attrezzi comuni alle prove. Tutto in cartelle provvisorie: mai /dati, /audio o /sorgenti veri.

  docker build --target prove -f pannello/Dockerfile -t mixaggio_pannello:prove .
  docker run --rm -v "$PWD":/app:ro mixaggio_pannello:prove python -m pytest -q -p no:cacheprovider tests/test_schema.py
"""
import math
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from comune import archivio, onda, percorsi  # noqa: E402


@pytest.fixture
def studio(tmp_path, monkeypatch):
    """Archivio vuoto e pronto, con le tre radici in una cartella provvisoria (che restituisce)."""
    for nome in ("dati", "audio", "sorgenti"):
        (tmp_path / nome).mkdir()
        monkeypatch.setattr(percorsi, nome.upper(), tmp_path / nome)
    archivio.prepara()
    return tmp_path


@pytest.fixture
def fai_wav():
    """fai_wav(percorso, secondi=2, canali=2, hz=440) -> percorso. Seno WAV float32 48 kHz con il suo .picchi, senza numpy."""
    def fai(percorso: Path, secondi: float = 2.0, canali: int = 2, hz: float = 440.0) -> Path:
        n = round(secondi * 48000)
        campioni = [0.5 * math.sin(2 * math.pi * hz * i / 48000) for i in range(n)]
        dati = b"".join(struct.pack("<f", x) * canali for x in campioni)
        percorso.parent.mkdir(parents=True, exist_ok=True)
        percorso.write_bytes(onda.testata_wav(canali, 48000, 32, True, len(dati)) + dati)
        livelli = []
        for passo in onda.PASSI_PICCHI:
            b = b""
            for i in range(0, n, passo):
                pezzo = campioni[i:i + passo]
                b += struct.pack("<hh", round(min(pezzo) * 32767), round(max(pezzo) * 32767)) * canali
            livelli.append((passo, b))
        onda.scrivi_picchi(percorsi.file_picchi(percorso), 48000, canali, n, livelli)
        return percorso
    return fai


@pytest.fixture
def brano_pronto(studio, fai_wav):
    """Funzione: crea progetto, sorgente e brano finito con quelle tracce [(nome, ruolo)]. Torna il brano."""
    def fai(tracce=(("Voce", "voce"), ("Basso", "basso")), secondi: float = 2.0) -> dict:
        p = archivio.progetto_crea("Prova")
        fai_wav(percorsi.SORGENTI / "live.wav", secondi)
        s = archivio.sorgente_da_disco(p["id"], "live.wav")
        lav = archivio.lavoro_prendi()
        fai_wav(percorsi.file_lavoro(p["id"], s["id"]), secondi)
        archivio.sorgente_copiata(s["id"], 100)
        archivio.sorgente_analizzata(s["id"], {"durata_s": secondi, "canali": 2, "freq": 48000, "codec": "pcm"}, {"v": 1})
        archivio.lavoro_chiudi(lav["id"], "fatto")
        b = archivio.brano_crea(p["id"], "Canzone", [{"sorgente_id": s["id"], "ruolo": "mix_stereo"}])
        lav = archivio.lavoro_prendi()
        appoggio = percorsi.cartella_lavoro(lav["id"])
        nuove = [{"file": fai_wav(appoggio / f"{i}.wav", secondi), "nome": n, "ruolo": r, "origine": "ritaglio", "sorgente_id": s["id"]}
                 for i, (n, r) in enumerate(tracce)]
        archivio.brano_pronto(b["id"], nuove, secondi)
        archivio.lavoro_chiudi(lav["id"], "fatto")
        return archivio.brano(b["id"])
    return fai
