"""Leggere, scrivere e convertire audio. Nel motore l'audio è sempre np.ndarray float32 (campioni, canali) a 48 kHz.

ffmpeg e ffprobe ricevono gli argomenti in elenco, aprono solo file (mai indirizzi di rete) e hanno un tempo
massimo. Ogni file nasce con un nome provvisorio e prende il suo solo quando è completo.
"""
import ctypes
import errno
import json
import math
import os
import selectors
import shutil
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import numpy as np
import soundfile as sf
import soxr

from comune import onda, percorsi
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

FS = 48000
PICCO_MP3_DB = -0.1             # picco vero massimo di un MP3 riascoltato
BIT = {"float32": 32, "pcm24": 24, "pcm16": 16}
STALLO_S = 300                  # ffmpeg fermo da tanto = guasto
DURATA_MAX_FFMPEG_S = 4 * 3600
_PROTOCOLLI = ["-protocol_whitelist", "file,pipe"]
_ILLEGGIBILE = "il file non si legge: è rovinato o in un formato non riconosciuto"
_PIENO = "il disco è pieno: libera spazio e riprova"


# ------------------------------------------------------------------------------ attrezzi
@contextmanager
def provvisorio(uscita: Path) -> Iterator[Path]:
    """Un nome provvisorio accanto a `uscita` (stessa estensione): diventa `uscita` solo se tutto va bene."""
    uscita.parent.mkdir(parents=True, exist_ok=True)
    tmp = uscita.with_name(f".{os.getpid()}-{uscita.name}")
    try:
        yield tmp
        os.replace(tmp, uscita)
    finally:
        tmp.unlink(missing_ok=True)


def spazio_libero(cartella: Path, servono: float) -> None:
    """ErroreLavoro se sul disco di `cartella` non ci sono `servono` byte (più 200 MB di margine)."""
    while not cartella.exists():
        cartella = cartella.parent
    libero = shutil.disk_usage(cartella).free
    if libero < servono + 200e6:
        testo = f"sul disco non c'è abbastanza spazio: servono {servono / 1e9:.1f} GB, liberi {libero / 1e9:.1f}"
        raise ErroreLavoro(testo.replace(".", ","))


def esegui_programma(comando: list[str], passo, *, stallo_s: float = STALLO_S, massimo_s: float = DURATA_MAX_FFMPEG_S) -> str:
    """Lancia un programma. `passo(riga | None)` arriva a ogni riga scritta su stdout e almeno ogni mezzo secondo
    (None): se solleva, il programma viene chiuso. Torna gli ultimi messaggi di errore; esito diverso da 0 = ErroreLavoro."""
    with tempfile.TemporaryFile() as errori:
        p = subprocess.Popen(comando, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errori)
        try:
            inizio = vivo = time.monotonic()
            resto = b""
            with selectors.DefaultSelector() as s:
                s.register(p.stdout, selectors.EVENT_READ)
                aperto = True
                while aperto:
                    if s.select(0.5):
                        dati = os.read(p.stdout.fileno(), 65536)
                        aperto = bool(dati)
                        vivo = time.monotonic()
                        *righe, resto = (resto + dati).split(b"\n")
                        for r in righe:
                            passo(r.decode("utf-8", "replace").strip())
                    else:
                        passo(None)
                    adesso = time.monotonic()
                    if adesso - vivo > stallo_s or adesso - inizio > massimo_s:
                        raise ErroreLavoro("il programma audio si è bloccato: riprova")
            while True:
                try:
                    esito = p.wait(0.5)
                    break
                except subprocess.TimeoutExpired:
                    passo(None)
                    if time.monotonic() - inizio > massimo_s:
                        raise ErroreLavoro("il programma audio si è bloccato: riprova") from None
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()
            p.stdout.close()
        errori.seek(max(0, errori.seek(0, os.SEEK_END) - 4000))
        testo = errori.read().decode("utf-8", "replace")
    if esito != 0:
        if "No space left" in testo:
            raise ErroreLavoro(_PIENO)
        raise ErroreLavoro(_ILLEGGIBILE)
    return testo


def ffmpeg(ingresso: Path, opzioni: list[str], uscita: Path, durata_s: float | None, avanza: Avanza, messaggio: str) -> str:
    fatto = 0.0

    def passo(riga: str | None) -> None:
        nonlocal fatto
        if riga and riga.startswith("out_time_us=") and durata_s and riga[12:].isdigit():
            fatto = min(0.99, int(riga[12:]) / 1e6 / durata_s)
        avanza(fatto, messaggio)

    return esegui_programma(["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-nostats", "-progress", "pipe:1", "-y",
                             *_PROTOCOLLI, "-i", f"file:{ingresso}", *opzioni, f"file:{uscita}"], passo)


# ------------------------------------------------------------------------------ guardare e decodificare
def sonda(percorso: Path) -> dict:
    """{"durata_s": float|None, "canali", "freq", "codec", "formato", "bit": int|None} della prima pista audio.
    `durata_s` è None se il contenitore non la dichiara (la dice allora `decodifica`)."""
    try:
        r = subprocess.run(["ffprobe", "-v", "error", *_PROTOCOLLI, "-select_streams", "a:0", "-show_entries",
                            "stream=codec_name,channels,channel_layout,sample_rate,bits_per_raw_sample,bits_per_sample,duration"
                            ":format=format_name,duration", "-of", "json", f"file:{percorso}"],
                           capture_output=True, timeout=120, stdin=subprocess.DEVNULL)
        dati = json.loads(r.stdout or b"{}") if r.returncode == 0 else None
    except subprocess.TimeoutExpired:
        raise ErroreLavoro("il file non risponde: il disco è lento o il file è rovinato") from None
    except ValueError:
        dati = None
    if dati is None:
        raise ErroreLavoro(_ILLEGGIBILE)
    piste = dati.get("streams") or []
    if not piste or not int(piste[0].get("channels") or 0) or not int(piste[0].get("sample_rate") or 0):
        raise ErroreLavoro("nel file non c'è nessuna pista audio")
    a, f = piste[0], dati.get("format", {})

    def numero(v) -> float | None:
        try:
            n = float(v)
        except (TypeError, ValueError):
            return None
        return n if math.isfinite(n) and n > 0 else None

    bit = numero(a.get("bits_per_raw_sample")) or numero(a.get("bits_per_sample"))
    return {"durata_s": numero(a.get("duration")) or numero(f.get("duration")), "canali": int(a["channels"]),
            "freq": int(a["sample_rate"]), "codec": str(a.get("codec_name", "?")), "formato": str(f.get("format_name", "?")),
            "bit": int(bit) if bit else None, "_disposizione": a.get("channel_layout") or ""}


def _a_stereo(canali: int, disposizione: str) -> list[str]:
    """Più di due canali: con una disposizione dichiarata (5.1...) decide ffmpeg; senza (registratori a più
    ingressi) i canali dispari vanno a sinistra e i pari a destra, in media."""
    if canali <= 2:
        return []
    if disposizione and disposizione != "unknown" and "channels" not in disposizione:
        return ["-ac", "2"]
    lati = [range(0, canali, 2), range(1, canali, 2)]
    return ["-af", "pan=stereo|" + "|".join(
        f"c{i}=" + "+".join(f"{1 / len(lato):.6f}*c{c}" for c in lato) for i, lato in enumerate(lati))]


def decodifica(ingresso: Path, uscita: Path, *, avanza: Avanza = muto) -> float:
    """Qualunque audio o video -> WAV float32 48 kHz mono o stereo (RF64 oltre 4 GB). A flusso: la durata non pesa
    sulla memoria. Torna i secondi scritti."""
    s = sonda(ingresso)
    spazio_libero(uscita.parent, (s["durata_s"] or 0) * FS * 4 * min(2, s["canali"]))
    filtri = _a_stereo(s["canali"], s["_disposizione"])
    ricampiona_ = "aresample=48000:resampler=soxr:precision=28:osf=flt"
    if filtri[:1] == ["-af"]:
        filtri = ["-af", f"{filtri[1]},{ricampiona_}"]
    else:
        filtri = [*filtri, "-af", ricampiona_]
    with provvisorio(uscita) as tmp:
        ffmpeg(ingresso, ["-map", "0:a:0", "-vn", "-sn", "-dn", "-map_metadata", "-1", *filtri, "-ar", str(FS),
                           "-c:a", "pcm_f32le", "-fflags", "+bitexact", "-rf64", "auto", "-f", "wav"],
                tmp, s["durata_s"], avanza, "leggo il file")
        campioni = onda.info_wav(tmp).campioni if tmp.exists() else 0
        if not campioni:
            raise ErroreLavoro("la pista audio è vuota o non si riesce a leggere")
    avanza(1.0)
    return campioni / FS


def troncato(ingresso: Path, info: dict, letti_s: float) -> float | None:
    """Secondi che il file dichiara nell'intestazione e che non ci sono: copia interrotta o registratore spento di colpo.
    None se è intero, o se l'intestazione non dice niente di affidabile."""
    try:
        with open(ingresso, "rb") as f:
            testa = f.read(262144)
        peso = ingresso.stat().st_size
    except OSError:
        return None
    if testa[:4] == b"RIFF" and testa[8:12] == b"WAVE":
        detto = int.from_bytes(testa[4:8], "little") + 8
        if detto >= 2 ** 32 - 4096 or detto <= peso:            # registratori che non chiudono l'intestazione, o file più lungo
            return None
        manca = letti_s * (detto - peso) / max(1, peso)
    elif info["codec"] == "mp3" and b"Xing" not in testa and b"Info" not in testa:
        return None                                             # durata solo stimata dal bitrate: può sbagliare di molto
    else:
        manca = (info["durata_s"] or 0) - letti_s
    return manca if manca > max(0.5, 0.005 * letti_s) else None


# ------------------------------------------------------------------------------ brani lunghi
GRANDE = 400_000_000            # byte: da qui in su (17 minuti stereo) un array sta su disco e non in memoria


def vuoto(forma: tuple[int, ...] | int, tipo=np.float32) -> np.ndarray:
    """Array di zeri. Se è grande sta in un file d'appoggio senza nome accanto ai lavori: il sistema tiene in memoria solo
    i pezzi in uso, così un concerto intero non riempie la memoria. Il file sparisce da sé quando l'array non serve più."""
    forma = (forma,) if isinstance(forma, (int, np.integer)) else tuple(forma)
    byte = math.prod(forma) * np.dtype(tipo).itemsize
    if byte < GRANDE:
        return np.zeros(forma, tipo)
    dove = percorsi.AUDIO / "_lavori"
    dove.mkdir(parents=True, exist_ok=True)
    spazio_libero(dove, byte)
    with tempfile.TemporaryFile(dir=dove) as f:
        _riserva(f.fileno(), byte)
        return np.asarray(np.memmap(f, tipo, "w+", shape=forma))


def _riserva(fd: int, byte: int) -> None:
    """Prende subito lo spazio sul disco: scoprirlo pieno mentre si scrive in un file mappato ucciderebbe il processo.
    Dove non si può (cartelle di Windows) non serve: lì lo spazio si prende da sé quando il file si allunga."""
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.fallocate(fd, 0, ctypes.c_int64(0), ctypes.c_int64(byte)):
        n = ctypes.get_errno()
        if n not in (errno.EOPNOTSUPP, errno.ENOSYS, errno.EINVAL):
            raise OSError(n, os.strerror(n))


def copia(x: np.ndarray) -> np.ndarray:
    y = vuoto(x.shape, x.dtype)
    for i in range(0, len(x), _PEZZO):
        y[i:i + _PEZZO] = x[i:i + _PEZZO]
    return y


def picco(x: np.ndarray) -> float:
    """Massimo assoluto, senza copie grandi come il brano."""
    return max(float(x.max()), -float(x.min())) if x.size else 0.0


def mono(x: np.ndarray) -> np.ndarray:
    y = vuoto(len(x))
    for i in range(0, len(x), _PEZZO):
        y[i:i + _PEZZO] = x[i:i + _PEZZO].mean(axis=1)
    return y


_PEZZO = 30 * FS


# ------------------------------------------------------------------------------ leggere
def _sano(x: np.ndarray) -> np.ndarray:
    """Un file float può contenere NaN o infiniti: rovinerebbero tutto quello che viene dopo."""
    return x if np.isfinite(x.sum(dtype=np.float64)) else np.nan_to_num(x, copy=False, nan=0.0, posinf=0.0, neginf=0.0)


def leggi(percorso: Path, da: float = 0.0, a: float | None = None) -> np.ndarray:
    """Il tratto da..a (secondi) come float32 (campioni, canali) a 48 kHz. Fuori dal file: si ferma ai bordi."""
    try:
        with sf.SoundFile(percorso) as f:
            primo = min(f.frames, max(0, round(da * f.samplerate)))
            ultimo = f.frames if a is None else min(f.frames, max(primo, round(a * f.samplerate)))
            f.seek(primo)
            freq, x = f.samplerate, vuoto((ultimo - primo, f.channels))
            letti = 0
            while letti < len(x) and (n := len(f.read(out=x[letti:letti + _PEZZO]))):
                _sano(x[letti:letti + n])
                letti += n
            x = x[:letti]
    except sf.LibsndfileError as e:
        raise ErroreLavoro("un file audio non si legge") from e
    return x if freq == FS else ricampiona(x, freq, FS)


def blocchi(percorso: Path, secondi: float = 30.0) -> Iterator[np.ndarray]:
    """Il file (già a 48 kHz) a pezzi, senza sovrapposizione: l'ultimo è più corto."""
    try:
        with sf.SoundFile(percorso) as f:
            if f.samplerate != FS:
                raise ValueError("blocchi() vuole file a 48 kHz")
            n = max(1, round(secondi * FS))
            while len(x := f.read(n, dtype="float32", always_2d=True)):
                yield _sano(x)
    except sf.LibsndfileError as e:
        raise ErroreLavoro("un file audio non si legge") from e


# ------------------------------------------------------------------------------ scrivere
class Scrittore:
    """WAV (a 48 kHz se non si dice altro) scritto a pezzi, su nome provvisorio. I PCM hanno il dither TPDF (±1 LSB, seme fisso:
    lo stesso mix dà lo stesso file) e si fermano al fondo scala; il float32 conserva anche ciò che lo supera.

        with Scrittore(percorso, canali, "pcm24") as s: s.scrivi(blocco)
    """

    def __init__(self, percorso: Path, canali: int, formato: str = "float32", attesi: int = 0, freq: int = FS):
        """`attesi` = campioni previsti: serve solo se il file può passare i 4 GB (diventa RF64)."""
        self.bit = BIT[formato]
        self.canali, self.freq = canali, freq
        self.campioni = 0
        self._lungo = attesi * canali * self.bit // 8 + 100 >= 2 ** 32
        self._cm = provvisorio(percorso)
        self._caso = np.random.default_rng(1)

    def __enter__(self) -> "Scrittore":
        self._f = open(self._cm.__enter__(), "wb")
        self._f.write(self._testa())
        return self

    def _testa(self) -> bytes:
        return onda.testata_wav(self.canali, self.freq, self.bit, self.bit == 32, self.campioni * self.canali * self.bit // 8, self._lungo)

    def scrivi(self, x: np.ndarray) -> None:
        if x.ndim != 2 or x.shape[1] != self.canali:
            raise ValueError("forma dell'audio sbagliata")
        if not self._lungo and (self.campioni + len(x)) * self.canali * self.bit // 8 + 100 >= 2 ** 32:
            raise ErroreLavoro("l'audio è troppo lungo per un file WAV")
        for i in range(0, len(x), FS * 10):
            y = x[i:i + FS * 10]
            self._f.write((y.astype("<f4", copy=False) if self.bit == 32 else self._intero(y)).tobytes())
        self.campioni += len(x)

    def zitto(self, campioni: int) -> None:
        """Silenzio digitale, senza dither."""
        self._f.write(bytes(campioni * self.canali * self.bit // 8))
        self.campioni += campioni

    def _intero(self, x: np.ndarray) -> np.ndarray:
        scala = 2.0 ** (self.bit - 1)
        caso = self._caso.random(x.shape) - self._caso.random(x.shape)
        q = np.clip(np.rint(x.astype(np.float64) * scala + caso), -scala, scala - 1).astype("<i4")
        if self.bit == 16:
            return q.astype("<i2")
        return np.ascontiguousarray(q).view(np.uint8).reshape(*q.shape, 4)[..., :3]     # i 3 byte bassi, dal più piccolo

    def __exit__(self, *errore):
        try:
            if errore[0] is None:
                if self.campioni * self.canali * self.bit // 8 % 2:
                    self._f.write(b"\0")            # i pezzi di un WAV hanno lunghezza pari
                self._f.seek(0)
                self._f.write(self._testa())
        finally:
            self._f.close()
        return self._cm.__exit__(*errore)


def scrivi(percorso: Path, audio: np.ndarray, formato: str = "float32", freq: int = FS) -> None:
    """`formato`: "float32" | "pcm24" | "pcm16"; i PCM con dither TPDF."""
    with Scrittore(percorso, audio.shape[1], formato, len(audio), freq) as s:
        s.scrivi(audio)


def codifica(ingresso: Path, uscita: Path, formato: str, titolo: str = "", etichette: dict[str, str] | None = None, *, avanza: Avanza = muto) -> float:
    """WAV a 48 kHz -> "flac" (24 bit) o "mp3" (320 kbit/s). Un ingresso float per il FLAC passa prima dal dither.

    L'MP3 ridisegna i picchi: quello che stava a -1 può uscire sopra lo zero e distorcere nel lettore. Si riascolta il file
    fatto e, se serve, lo si rifà un filo più basso. Torna i dB tolti (0 = nessuno)."""
    if formato not in ("flac", "mp3"):
        raise ValueError("formato sconosciuto")
    info = onda.info_wav(ingresso)
    nome = percorsi.nome_pulito(titolo)
    dati = ["-map", "0:a:0", "-map_metadata", "-1", *(["-metadata", f"title={nome}"] if nome else []),
            *(x for k, v in (etichette or {}).items() if (t := percorsi.nome_pulito(v)) for x in ("-metadata", f"{k}={t}"))]
    if formato == "mp3":
        from .master import picco_vero_pezzi
        prova, meno = uscita.with_name(uscita.stem + ".riascolto.wav"), 0.0
        try:
            with provvisorio(uscita) as tmp:
                for giro in range(4):
                    parte = fetta(avanza, 1 - 0.5 ** giro, 1 - 0.5 ** (giro + 1))
                    ffmpeg(ingresso, [*dati, *(["-af", f"volume={-meno:.2f}dB:precision=double"] if meno else []), "-c:a", "libmp3lame",
                                       "-b:a", "320k", "-id3v2_version", "3", "-f", "mp3"],
                            tmp, info.durata_s, fetta(parte, 0.0, 0.7), "scrivo l'MP3")
                    decodifica(tmp, prova, avanza=fetta(parte, 0.7, 0.9))
                    picco = picco_vero_pezzi(blocchi(prova))
                    oltre = 20 * math.log10(max(picco, 1e-9)) - PICCO_MP3_DB
                    if oltre <= 0:
                        break
                    meno += oltre + 0.05
        finally:
            prova.unlink(missing_ok=True)
        avanza(1.0)
        return round(meno, 2)
    intero = uscita.with_name(uscita.stem + ".24bit.wav") if info.decimale else None
    try:
        if intero:
            with Scrittore(intero, info.canali, "pcm24", info.campioni) as s:
                for x in blocchi(ingresso):
                    avanza(0.4 * s.campioni / info.campioni, "scrivo il FLAC")
                    s.scrivi(x)
        with provvisorio(uscita) as tmp:
            ffmpeg(intero or ingresso, [*dati, "-c:a", "flac", "-compression_level", "8", "-f", "flac"],
                    tmp, info.durata_s, fetta(avanza, 0.4 if intero else 0.0, 1.0), "scrivo il FLAC")
    finally:
        if intero:
            intero.unlink(missing_ok=True)
    return 0.0


# ------------------------------------------------------------------------------ ricampionare e forma d'onda
def ricampiona(audio: np.ndarray, da_fs: int, a_fs: int) -> np.ndarray:
    """soxr VHQ, fase lineare, senza ritardo."""
    if da_fs == a_fs or not len(audio):
        return audio
    lungo = round(len(audio) * a_fs / da_fs)
    if audio.nbytes < GRANDE:
        return soxr.resample(audio.astype(np.float32, copy=False), da_fs, a_fs, quality="VHQ")
    s, y, pos = soxr.ResampleStream(da_fs, a_fs, audio.shape[1], "float32", "VHQ"), vuoto((lungo + 16, audio.shape[1])), 0
    for i in range(0, len(audio), _PEZZO):
        z = s.resample_chunk(np.ascontiguousarray(audio[i:i + _PEZZO], dtype=np.float32), last=i + _PEZZO >= len(audio))[:len(y) - pos]
        y[pos:pos + len(z)] = z
        pos += len(z)
    return y[:min(pos, lungo)]


def picchi(percorso: Path, uscita: Path | None = None, *, avanza: Avanza = muto) -> Path:
    """Scrive la piramide dei minimi e massimi (comune.onda) di un WAV a 48 kHz, accanto al file se `uscita` manca.
    Legge a pezzi: regge ore di audio."""
    info = onda.info_wav(percorso)
    fine, *altri = onda.PASSI_PICCHI
    pezzi, letti = [], 0
    # pezzi lunghi un multiplo esatto del passo: ogni punto cade tutto dentro un pezzo
    for x in blocchi(percorso, fine * 4096 / FS):
        capi = np.arange(0, len(x), fine)
        pezzi.append(np.stack([np.minimum.reduceat(x, capi), np.maximum.reduceat(x, capi)], axis=2))
        letti += len(x)
        avanza(0.95 * letti / max(1, info.campioni), "disegno la forma d'onda")
    if not letti:
        raise ErroreLavoro("il file audio è vuoto")
    livello = np.concatenate(pezzi)                 # [punto][canale][min, max]
    livelli, passo = [], fine
    for prossimo in (*altri, None):
        interi = np.rint(np.clip(livello, -1, 1) * 32767).astype("<i2")
        livelli.append((passo, interi.tobytes()))
        if prossimo:
            capi = np.arange(0, len(livello), prossimo // passo)
            livello = np.stack([np.minimum.reduceat(livello[..., 0], capi), np.maximum.reduceat(livello[..., 1], capi)], axis=2)
            passo = prossimo
    dest = uscita or percorsi.file_picchi(percorso)
    with provvisorio(dest) as tmp:
        onda.scrivi_picchi(tmp, info.freq, info.canali, letti, livelli)
    avanza(1.0)
    return dest


def disco_pieno(e: BaseException) -> bool:
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)
