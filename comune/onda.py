"""WAV e forme d'onda senza numpy: servono al pannello per mandare un tratto di audio e disegnarlo.

`Tratto` legge un pezzo di un WAV (anche RF64 oltre 4 GB) e lo presenta come un WAV intero: si può
servire a richieste parziali senza ricodificare. Il file `.picchi` tiene minimo e massimo a più livelli.
"""
import json
import struct
import sys
from array import array
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from .errori import ErroreUtente


@dataclass(frozen=True)
class InfoWav:
    canali: int
    freq: int
    bit: int
    decimale: bool          # vero = float
    inizio: int             # byte dove cominciano i campioni
    campioni: int           # per canale

    @property
    def passo(self) -> int:
        """Byte di un campione di tutti i canali."""
        return self.canali * self.bit // 8

    @property
    def durata_s(self) -> float:
        return self.campioni / self.freq


def info_wav(percorso: Path) -> InfoWav:
    """Legge le intestazioni di un WAV/RF64 PCM o float."""
    guasto = ErroreUtente("il file WAV non è valido")
    totale = percorso.stat().st_size
    with open(percorso, "rb") as f:
        testa = f.read(12)
        if len(testa) < 12 or testa[:4] not in (b"RIFF", b"RF64") or testa[8:] != b"WAVE":
            raise guasto
        lungo = fmt = None
        for _ in range(200):
            t = f.read(8)
            if len(t) < 8:
                raise guasto
            nome, n = t[:4], struct.unpack("<I", t[4:])[0]
            if nome == b"data":
                if fmt is None:
                    raise guasto
                inizio = f.tell()
                n = lungo if n == 0xFFFFFFFF and lungo is not None else n
                tag, canali, freq, _, blocco, bit = fmt
                if tag not in (1, 3) or not canali or not freq or blocco != canali * bit // 8 or bit not in (16, 24, 32, 64):
                    raise guasto
                return InfoWav(canali, freq, bit, tag == 3, inizio, min(n, totale - inizio) // blocco)
            if nome in (b"fmt ", b"ds64"):
                if n > 4096:
                    raise guasto
                d = f.read(n)
                if len(d) < n:
                    raise guasto
                if nome == b"ds64" and n >= 24:
                    lungo = struct.unpack("<Q", d[8:16])[0]
                elif nome == b"fmt " and n >= 16:
                    fmt = list(struct.unpack("<HHIIHH", d[:16]))
                    if fmt[0] == 0xFFFE and n >= 26:
                        fmt[0] = struct.unpack("<H", d[24:26])[0]
                f.seek(n & 1, 1)
            else:
                f.seek(n + (n & 1), 1)
    raise guasto


def testata_wav(canali: int, freq: int, bit: int, decimale: bool, byte_dati: int, lungo: bool = False) -> bytes:
    """`lungo` = RF64, per i file oltre i 4 GB."""
    blocco = canali * bit // 8
    fmt = struct.pack("<HHIIHH", 3 if decimale else 1, canali, freq, freq * blocco, blocco, bit)
    if lungo:
        n = 0xFFFFFFFF
        return (b"RF64" + struct.pack("<I", n) + b"WAVEds64" + struct.pack("<IQQQI", 28, 72 + byte_dati, byte_dati, byte_dati // blocco, 0)
                + b"fmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", n))
    return b"RIFF" + struct.pack("<I", 36 + byte_dati) + b"WAVEfmt " + struct.pack("<I", 16) + fmt + b"data" + struct.pack("<I", byte_dati)


class Tratto:
    """Il tratto da..a (secondi, None = fino alla fine) di un WAV, visto come un file WAV a sé.

    `totale` = byte del file finto; `leggi(inizio, fine)` = i byte inizio..fine (fine esclusa) a blocchi.
    """

    def __init__(self, percorso: Path, da: float = 0.0, a: float | None = None, max_s: float | None = None):
        self.percorso = percorso
        self.info = i = info_wav(percorso)
        primo = min(i.campioni, max(0, round(da * i.freq)))
        ultimo = i.campioni if a is None else min(i.campioni, max(primo, round(a * i.freq)))
        if ultimo <= primo:
            raise ErroreUtente("il tratto chiesto è vuoto")
        if max_s is not None and ultimo - primo > round(max_s * i.freq):
            raise ErroreUtente(f"il tratto chiesto è troppo lungo (massimo {max_s:g} secondi)")
        self.campioni = ultimo - primo
        self._da = i.inizio + primo * i.passo
        byte = self.campioni * i.passo
        if byte + 36 >= 2 ** 32:
            raise ErroreUtente("il tratto chiesto è troppo lungo")
        self.testa = testata_wav(i.canali, i.freq, i.bit, i.decimale, byte)
        self.totale = len(self.testa) + byte

    def leggi(self, inizio: int = 0, fine: int | None = None, blocco: int = 256 * 1024) -> Iterator[bytes]:
        fine = self.totale if fine is None else min(fine, self.totale)
        n = len(self.testa)
        if inizio < n:
            yield self.testa[inizio:min(n, fine)]
            inizio = n
        if inizio >= fine:
            return
        with open(self.percorso, "rb") as f:
            f.seek(self._da + inizio - n)
            resta = fine - inizio
            while resta > 0:
                b = f.read(min(blocco, resta))
                if not b:
                    return
                resta -= len(b)
                yield b


# ------------------------------------------------------------------------------ forma d'onda
# File: b"PICCHI1\n", uint32 lunghezza, JSON {"canali","freq","campioni","livelli":[{"passo","punti"}]}, poi per
# ogni livello int16 little endian [punto][canale][min, max]. 32767 = 1.0 (fondo scala); oltre, si ferma lì.
_FIRMA = b"PICCHI1\n"
PASSI_PICCHI = (256, 2048, 16384)       # campioni per punto, dal più fine


def scrivi_picchi(percorso: Path, freq: int, canali: int, campioni: int, livelli: list[tuple[int, bytes]]) -> None:
    """`livelli` = [(campioni per punto, dati int16 come sopra)], dal più fine. Li calcola motore.analisi."""
    testa = {"canali": canali, "freq": freq, "campioni": campioni, "livelli": []}
    for passo, dati in livelli:
        punti = -(-campioni // passo)
        if len(dati) != punti * canali * 4:
            raise ValueError("i dati dei picchi non tornano con la durata")
        testa["livelli"].append({"passo": passo, "punti": punti})
    j = json.dumps(testa).encode()
    with open(percorso, "wb") as f:
        f.write(_FIRMA + struct.pack("<I", len(j)) + j)
        for _, dati in livelli:
            f.write(dati)


def leggi_picchi(percorso: Path, da: float = 0.0, a: float | None = None, punti: int = 1000) -> dict:
    """Al massimo `punti` (1..8000) coppie minimo/massimo fra `da` e `a` secondi:
    {"da","a","durata_s","canali","punti","min":[[...] per canale],"max":[[...]]}, interi con 32767 = fondo scala."""
    punti = max(1, min(8000, int(punti)))
    with open(percorso, "rb") as f:
        if f.read(8) != _FIRMA:
            raise ErroreUtente("la forma d'onda non è valida")
        n = struct.unpack("<I", f.read(4))[0]
        t = json.loads(f.read(n))
        freq, canali, tot = t["freq"], t["canali"], t["campioni"]
        primo = min(tot, max(0, int(da * freq)))
        ultimo = tot if a is None else min(tot, max(primo, int(a * freq)))
        if ultimo <= primo:
            raise ErroreUtente("il tratto chiesto è vuoto")
        voluti = (ultimo - primo) / punti
        scelto, base, pos = None, 0, 12 + n
        for liv in t["livelli"]:
            if scelto is None or liv["passo"] <= voluti:
                scelto, base = liv, pos
            pos += liv["punti"] * canali * 4
        p0, p1 = primo // scelto["passo"], min(scelto["punti"], -(-ultimo // scelto["passo"]))
        f.seek(base + p0 * canali * 4)
        dati = array("h")
        dati.frombytes(f.read((p1 - p0) * canali * 4))
    if sys.byteorder == "big":
        dati.byteswap()
    quanti = p1 - p0
    fuori = min(punti, quanti)
    confini = [quanti * k // fuori for k in range(fuori + 1)]
    salto = canali * 2
    mini = [[min(dati[x * salto + c * 2:y * salto:salto]) for x, y in zip(confini, confini[1:])] for c in range(canali)]
    massi = [[max(dati[x * salto + c * 2 + 1:y * salto:salto]) for x, y in zip(confini, confini[1:])] for c in range(canali)]
    return {"da": p0 * scelto["passo"] / freq, "a": min(tot, p1 * scelto["passo"]) / freq, "durata_s": tot / freq,
            "canali": canali, "punti": fuori, "min": mini, "max": massi}
