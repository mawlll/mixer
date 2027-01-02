"""Dal mix al disco: 44,1 kHz a 16 bit, e la scaletta intera in uno zip (immagine per CD con il suo CUE, o un file per brano)."""
import math
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import numpy as np

from comune import percorsi
from comune.avanzamento import Avanza, fetta, muto
from comune.errori import ErroreLavoro

from . import io_audio, master

CD = 44100
SETTORE = 588                     # campioni in 1/75 di secondo: sul CD ogni brano comincia all'inizio di un settore
CD_MAX_S, BRANO_MIN_S = 80 * 60, 4
_ESTENSIONE = {"wav16_44": "wav", "wav24": "wav", "flac": "flac", "mp3": "mp3"}


def tetto(parametri: dict) -> float:
    """dBTP da non passare dopo il cambio di frequenza: il massimo scelto nel limiter, o lo zero se è spento."""
    lim = parametri["master"]["limiter"]
    return lim["tetto_db"] if lim["attivo"] else 0.0


def a_44100(audio: np.ndarray, tetto_db: float) -> tuple[np.ndarray, float]:
    """Cambiare frequenza ridisegna i picchi: se uno supera il massimo si abbassa tutto di quel tanto. Torna (audio, dB tolti)."""
    y = io_audio.ricampiona(audio, io_audio.FS, CD)
    oltre = 20 * math.log10(max(master.picco_vero(y), 1e-9)) - tetto_db
    if oltre <= 0.01:
        return y, 0.0
    return y * np.float32(10 ** (-oltre / 20)), round(oltre, 2)


def _virgola(x: float, cifre: int = 1) -> str:
    return f"{x:.{cifre}f}".replace(".", ",")


def _cue_testo(t: str) -> str:
    return percorsi.nome_pulito(t, 80).replace('"', "'")


def _minuti(campioni: int) -> str:
    s = campioni // SETTORE
    return f"{s // 4500:02d}:{s // 75 % 60:02d}:{s % 75:02d}"


def cue(titolo: str, artista: str, voci: list[dict]) -> bytes:
    """`voci` = [{titolo, pausa, inizio}] in campioni a 44,1 kHz; `pausa` = dove comincia il silenzio prima (None = niente)."""
    righe = [f'PERFORMER "{_cue_testo(artista)}"'] * bool(artista) + [f'TITLE "{_cue_testo(titolo)}"', 'FILE "disco.wav" WAVE']
    for i, v in enumerate(voci, 1):
        righe += [f"  TRACK {i:02d} AUDIO", f'    TITLE "{_cue_testo(v["titolo"])}"', *([f'    PERFORMER "{_cue_testo(artista)}"'] if artista else []),
                  *([f"    INDEX 00 {_minuti(v['pausa'])}"] if v["pausa"] is not None else []), f"    INDEX 01 {_minuti(v['inizio'])}"]
    return ("\r\n".join(righe) + "\r\n").encode("latin-1", "replace")        # il CD-Text e i programmi per masterizzare vogliono questo


def _nello_zip(z: zipfile.ZipFile, file: Path, nome: str) -> None:
    voce = zipfile.ZipInfo(nome, time.localtime()[:6])
    with open(file, "rb") as f, z.open(voce, "w", force_zip64=True) as g:
        while pezzo := f.read(8 * 1024 * 1024):
            g.write(pezzo)
    file.unlink()


def disco(voci: list[dict], p: dict, cartella: Path, mix: Callable[[dict, Path, Avanza], tuple[np.ndarray, dict]], *,
          avanza: Avanza = muto) -> tuple[Path, dict]:
    """`voci` = [{versione, titolo, durata_s, pausa_s, guadagno_db}], `p` = {titolo, artista, formato, livelli} (schema.LAVORI["disco"]),
    `mix` = chi rende una versione. Torna (zip, dettagli).

    I livelli si possono solo abbassare: alzare un master già al massimo vorrebbe dire schiacciarlo ancora."""
    formato, n = p["formato"], len(voci)
    io_audio.spazio_libero(cartella, 3 * sum(v["durata_s"] for v in voci) * io_audio.FS * 8)
    fatti = []
    for i, v in enumerate(voci):
        passo = fetta(avanza, 0.7 * i / n, 0.7 * (i + 1) / n)
        passo(0.0, f"rendo il brano {i + 1} di {n}")
        audio, misure = mix(v["versione"], cartella, passo)
        if formato == "cd" and len(audio) < BRANO_MIN_S * io_audio.FS:
            raise ErroreLavoro(f"«{v['titolo']}» dura meno di {BRANO_MIN_S} secondi: su un CD non si può")
        io_audio.scrivi(cartella / f"brano{i}.wav", audio, "float32")
        fatti.append(misure.get("lufs"))
        del audio
    noti = [x for x in fatti if x is not None and math.isfinite(x)]
    avvisi, indice, posto = [], [], 0
    uscita, unico = cartella / "disco.zip", cartella / "disco.wav"
    intero = io_audio.Scrittore(unico, 2, "pcm16", freq=CD) if formato == "cd" else None
    with zipfile.ZipFile(uscita, "w", zipfile.ZIP_STORED) as z:
        if intero:
            intero.__enter__()
        try:
            for i, v in enumerate(voci):
                avanza(0.7 + 0.28 * i / n, f"scrivo il brano {i + 1} di {n}")
                da = cartella / f"brano{i}.wav"
                x, lufs = io_audio.leggi(da), fatti[i]
                da.unlink()
                if x.shape[1] == 1:
                    x = np.repeat(x, 2, axis=1)
                db = v["guadagno_db"] + (min(noti) - lufs if p["livelli"] == "pari" and lufs in noti else 0.0)
                if db:
                    x = x * np.float32(10 ** (db / 20))
                if formato in ("cd", "wav16_44"):
                    x, meno = a_44100(x, tetto(v["versione"]["parametri"]))
                    db -= meno
                voce = {"titolo": v["titolo"], "durata_s": round(len(x) / (CD if formato in ("cd", "wav16_44") else io_audio.FS), 2),
                        "lufs": None if lufs is None else round(lufs + db, 1), "guadagno_db": round(db, 2)}
                if intero:
                    pausa = round(v["pausa_s"] * 75) * SETTORE if i else 0
                    if pausa:
                        intero.zitto(pausa)
                    indice.append({"titolo": v["titolo"], "pausa": posto if pausa else None, "inizio": posto + pausa})
                    intero.scrivi(x)
                    resto = -len(x) % SETTORE
                    if resto:
                        intero.zitto(resto)
                    voce["inizio_s"] = round((posto + pausa) / CD, 2)
                    posto += pausa + len(x) + resto
                else:
                    est = _ESTENSIONE[formato]
                    file = cartella / f"uscita{i}.{est}"
                    if est == "wav":
                        io_audio.scrivi(file, x, "pcm24" if formato == "wav24" else "pcm16", CD if formato == "wav16_44" else io_audio.FS)
                    else:
                        wav = cartella / "passaggio.wav"
                        io_audio.scrivi(wav, x, "float32")
                        meno = io_audio.codifica(wav, file, formato, v["titolo"], {"artist": p["artista"], "album": p["titolo"], "track": f"{i + 1}/{n}"})
                        wav.unlink()
                        if meno:
                            voce["guadagno_db"] = round(voce["guadagno_db"] - meno, 2)
                            voce["lufs"] = None if voce["lufs"] is None else round(voce["lufs"] - meno, 1)
                    _nello_zip(z, file, percorsi.nome_file(f"{i + 1:02d} {v['titolo']}", est))
                del x
                fatti[i] = voce
        except BaseException as e:
            if intero:
                intero.__exit__(type(e), e, e.__traceback__)
            raise
        if intero:
            intero.__exit__(None, None, None)
            avanza(0.98, "chiudo il disco")
            _nello_zip(z, unico, "disco.wav")
            z.writestr(zipfile.ZipInfo("disco.cue", time.localtime()[:6]), cue(p["titolo"], p["artista"], indice))
            if posto / CD > CD_MAX_S:
                avvisi.append({"livello": "attenzione", "testo": f"Il disco dura {_virgola(posto / CD / 60)} minuti: un CD ne tiene 80."})
    suonati = [v["lufs"] for v in fatti if v["lufs"] is not None]
    if len(suonati) > 1 and max(suonati) - min(suonati) > 3:
        avvisi.append({"livello": "info", "testo": f"Fra il brano più forte e il più piano ci sono {_virgola(max(suonati) - min(suonati))} LU: "
                       "ascolta i passaggi, chi sente potrebbe toccare il volume."})
    durata = posto / CD if intero else sum(v["durata_s"] for v in fatti)
    return uscita, {"nome": percorsi.nome_file(p["titolo"], "zip"), "file": n, "durata_s": round(durata, 2), "formato": formato, "brani": fatti, "avvisi": avvisi}
