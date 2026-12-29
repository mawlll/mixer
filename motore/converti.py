"""Convertire un file audio (o l'audio di un video) e dividere una registrazione a più canali.

Si parte sempre dall'originale, non dalla copia di lavoro: frequenza, canali, tag e copertina restano quelli, se non si
chiede altro. Le tabelle di qualità sono quelle del convertitore di Master Organizer (GPL-3.0, stesso autore).
"""
import zipfile
from pathlib import Path

from comune import percorsi
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

from . import io_audio

ESTENSIONE = {"mp3": "mp3", "m4a": "m4a", "opus": "opus", "ogg": "ogg", "flac": "flac", "wav16": "wav", "wav24": "wav", "wav32f": "wav"}
_QUALITA = {"alta": 0, "media": 1, "bassa": 2}
_PERDITA = {"mp3": ("libmp3lame", "-q:a", ("0", "2", "5")), "m4a": ("aac", "-b:a", ("256k", "192k", "128k")),
            "opus": ("libopus", "-b:a", ("192k", "128k", "96k")), "ogg": ("libvorbis", "-q:a", ("8", "5", "3"))}
_FREQ_MAX = {"mp3": 48000, "opus": 48000}
_CON_COPERTINA = ("mp3", "m4a", "flac")
VOLUME_LUFS, VOLUME_PICCO_DB = -16.0, -1.5
CANALI_MAX = 64


def gruppi(canali: int, modo: str) -> list[tuple[int, ...]]:
    """Quali canali (da 0) finiscono in ogni file."""
    if modo == "separati":
        return [(i,) for i in range(canali)]
    return [tuple(range(i, min(i + 2, canali))) for i in range(0, canali, 2)]


def nome_gruppo(g: tuple[int, ...], canali: int) -> str:
    if canali == 2 and len(g) == 1:
        return ("sinistra", "destra")[g[0]]
    return f"canale {g[0] + 1}" if len(g) == 1 else f"canali {g[0] + 1} e {g[1] + 1}"


def _prendi(g: tuple[int, ...]) -> str:
    return f"pan={'mono' if len(g) == 1 else 'stereo'}|" + "|".join(f"c{i}=c{c}" for i, c in enumerate(g))


def volume_pari(analisi: dict | None, canali: int) -> float:
    """dB da dare perché il file stia a -16 LUFS, tutto insieme: la dinamica non si tocca e il picco vero resta sotto -1,5.

    -16 è come si sente da due casse: un file mono suona da tutte e due, cioè 3 dB più forte di quello che dice la misura."""
    a = analisi or {}
    if a.get("lufs") is None or a.get("picco_vero_db") is None:
        return 0.0
    return round(min(VOLUME_LUFS - a["lufs"] - (3.01 if canali == 1 else 0.0), VOLUME_PICCO_DB - a["picco_vero_db"]), 2)


def _argomenti(info: dict, p: dict, gruppo: tuple[int, ...] | None, guadagno_db: float, copertina: bool) -> list[str]:
    formato, canali = p["formato"], info["canali"]
    filtri = []
    if gruppo is not None:
        filtri.append(_prendi(gruppo))
    elif p["canali"] == "mono" and canali > 1:
        filtri.append("pan=mono|c0=" + "+".join(f"{1 / canali:.6f}*c{c}" for c in range(canali)))
    elif p["canali"] == "stereo" or (canali > 2 and formato in _PERDITA):
        if canali == 1:
            filtri.append("pan=stereo|c0=c0|c1=c0")
        elif canali > 2:
            filtri.append("pan=stereo|" + "|".join(f"c{i}=" + "+".join(f"{1 / len(lato):.6f}*c{c}" for c in lato) for i, lato in
                                                   enumerate((range(0, canali, 2), range(1, canali, 2)))))
    if guadagno_db:
        filtri.append(f"volume={guadagno_db:.2f}dB:precision=double")
    freq = 48000 if formato == "opus" else min(p["freq"] or info["freq"], _FREQ_MAX.get(formato, 192000))
    if formato == "mp3" and freq not in (32000, 44100, 48000):
        freq = 48000 if freq > 44100 else 44100
    # 16 bit da qualcosa di più fine: dither, se no il silenzio gracchia
    fini = info["bit"] is None or info["bit"] > 16 or bool(filtri) or freq != info["freq"]
    ricampiona = f"aresample={freq}:resampler=soxr:precision=28"
    if formato == "wav16" and fini:
        ricampiona += ":osf=s16:dither_method=triangular"
    if freq != info["freq"] or (formato == "wav16" and fini):
        filtri.append(ricampiona)
    a = ["-map", "0:a:0", "-map_metadata", "0"]
    a += ["-map", "0:v:0?", "-c:v", "copy", "-disposition:v:0", "attached_pic"] if copertina and formato in _CON_COPERTINA else ["-vn"]
    a += ["-sn", "-dn"]
    if filtri:
        a += ["-af", ",".join(filtri)]
    a += ["-ar", str(freq)]
    if formato in _PERDITA:
        codec, chiave, valori = _PERDITA[formato]
        a += ["-c:a", codec, chiave, valori[_QUALITA[p["qualita"]]]]
        if formato == "mp3":
            a += ["-id3v2_version", "3"]        # i tag li legge anche Esplora file di Windows
    elif formato == "flac":
        a += ["-c:a", "flac", "-compression_level", "8", "-sample_fmt", "s32" if fini else "s16"]
        a += ["-bits_per_raw_sample", "24"] if fini else []
    else:
        a += ["-c:a", {"wav16": "pcm_s16le", "wav24": "pcm_s24le", "wav32f": "pcm_f32le"}[formato], "-rf64", "auto"]
    return a


def converti(ingresso: Path, cartella: Path, nome: str, p: dict, analisi: dict | None = None, *, avanza: Avanza = muto) -> tuple[Path, dict]:
    """`p` = {formato, qualita, canali, freq, volume} (schema.LAVORI["converti"]). Torna (file, dettagli): un file solo, o uno
    zip se i canali escono separati."""
    info = io_audio.sonda(ingresso)
    canali, formato = info["canali"], p["formato"]
    if canali > CANALI_MAX:
        raise ErroreLavoro(f"il file ha {canali} canali: se ne gestiscono al massimo {CANALI_MAX}")
    divisi = p["canali"] in ("separati", "coppie") and canali > 1
    if formato == "flac" and canali > 8 and p["canali"] == "come_sono":
        raise ErroreLavoro("un FLAC tiene al massimo 8 canali: scegli WAV, oppure un file per canale")
    guadagno = volume_pari(analisi, canali) if p["volume"] else 0.0
    larghezza = (info["bit"] or 24) / 8 if formato != "wav32f" else 4
    io_audio.spazio_libero(cartella, (info["durata_s"] or 0) * max(p["freq"] or 0, info["freq"]) * canali * max(larghezza, 3) * (2 if divisi else 1))
    est = ESTENSIONE[formato]
    copertina = percorsi.tipo_file(ingresso.name) == "audio" and not divisi
    parti = gruppi(canali, p["canali"]) if divisi else [None]
    file = []
    for i, g in enumerate(parti):
        f = cartella / f"uscita_{i + 1}.{est}"
        passo = fetta(avanza, 0.9 * i / len(parti), 0.9 * (i + 1) / len(parti))
        voce = "converto" if g is None else f"scrivo {nome_gruppo(g, canali)}"
        try:
            io_audio.ffmpeg(ingresso, _argomenti(info, p, g, guadagno, copertina), f, info["durata_s"], passo, voce)
        except ErroreLavoro:
            if not copertina:
                raise
            io_audio.ffmpeg(ingresso, _argomenti(info, p, g, guadagno, False), f, info["durata_s"], passo, voce)    # copertina in un formato che non entra
        if not f.exists() or not f.stat().st_size:
            raise ErroreLavoro("la pista audio è vuota o non si riesce a leggere")
        file.append(f)
    dettagli = {"formato": formato, "canali_ingresso": canali, "file": len(file), "guadagno_db": guadagno}
    if not divisi:
        avanza(1.0)
        return file[0], {**dettagli, "nome": percorsi.nome_file(nome, est)}
    zip_ = cartella / "canali.zip"
    with zipfile.ZipFile(zip_, "w", zipfile.ZIP_STORED) as z:
        for i, (f, g) in enumerate(zip(file, parti)):
            with open(f, "rb") as da, z.open(percorsi.nome_file(f"{nome}, {nome_gruppo(g, canali)}", est), "w", force_zip64=True) as a:
                while pezzo := da.read(8 * 1024 * 1024):
                    a.write(pezzo)
                    avanza(0.9 + 0.1 * i / len(file), "metto insieme i file")
            f.unlink()
    avanza(1.0)
    return zip_, {**dettagli, "nome": percorsi.nome_file(f"{nome}, canali", "zip")}


def dividi(ingresso: Path, cartella: Path, modo: str, *, avanza: Avanza = muto) -> list[tuple[Path, str]]:
    """Un WAV per canale (o per coppia), stessa frequenza e nessuna perdita: [(file, "canale 3")]."""
    info = io_audio.sonda(ingresso)
    canali = info["canali"]
    if canali < 2:
        raise ErroreLavoro("la registrazione è mono: non c'è niente da dividere")
    if modo == "coppie" and canali == 2:
        raise ErroreLavoro("la registrazione è già una coppia stereo: dividila in canali separati")
    if canali > CANALI_MAX:
        raise ErroreLavoro(f"il file ha {canali} canali: se ne gestiscono al massimo {CANALI_MAX}")
    io_audio.spazio_libero(cartella, (info["durata_s"] or 0) * info["freq"] * canali * 4)
    codec = "pcm_s16le" if info["bit"] == 16 else "pcm_s24le" if info["bit"] and info["bit"] <= 24 and "f" not in info["codec"][4:5] else "pcm_f32le"
    fuori, parti = [], gruppi(canali, modo)
    for i, g in enumerate(parti):
        f = cartella / f"canale_{i + 1}.wav"
        io_audio.ffmpeg(ingresso, ["-map", "0:a:0", "-vn", "-map_metadata", "-1", "-af", _prendi(g), "-c:a", codec, "-rf64", "auto"], f,
                        info["durata_s"], fetta(avanza, i / len(parti), (i + 1) / len(parti)), f"scrivo {nome_gruppo(g, canali)}")
        fuori.append((f, nome_gruppo(g, canali)))
    return fuori
