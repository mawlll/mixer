"""Dove stanno i file, e il solo modo sicuro di arrivarci.

Tre radici: DATI (archivio), AUDIO (nostra, si scrive), SORGENTI (materiale originale, SOLA LETTURA: qui
non esiste nessuna funzione che ci scriva). Nell'archivio i percorsi sono relativi alla radice, con «/».
I nomi su disco li decidiamo noi (numeri): quello che scrive l'utente resta solo nell'archivio.

/audio/p<progetto>/sorgenti/s<sorgente>/  originale.<est>  lavoro.wav  lavoro.picchi
/audio/p<progetto>/b<brano>/tracce/       t<traccia>.wav   t<traccia>.picchi
/audio/p<progetto>/b<brano>/rese/         r<resa>.<est>
/audio/_caricamenti/u<id>.parte   /audio/_lavori/l<lavoro>/   /audio/_cestino/c<voce>/   /audio/_convertiti/l<lavoro>/
/audio/_copie/studio-<quando>.db          copie di sicurezza dell'archivio (comune/copie.py)
"""
import os
import re
import shutil
import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from .errori import ErrorePercorso, NonTrovato

DATI = Path(os.environ.get("MIXAGGIO_DATI", "/dati"))
AUDIO = Path(os.environ.get("MIXAGGIO_AUDIO", "/audio"))
SORGENTI = Path(os.environ.get("MIXAGGIO_SORGENTI", "/sorgenti"))
MODELLI = Path(os.environ.get("MIXAGGIO_MODELLI", "/modelli"))

ESTENSIONI_AUDIO = frozenset("wav w64 rf64 bwf aif aiff aifc flac alac ape wv mp3 mp2 m4a m4b aac ogg oga opus wma caf amr ac3 mka".split())
ESTENSIONI_VIDEO = frozenset("mp4 m4v mov mkv webm avi mpg mpeg mts m2ts wmv 3gp flv vob".split())
BYTE_MAX_SORGENTE = 4 * 1024 ** 3
TETTO_ELENCO = 5000


# ------------------------------------------------------------------------------ controllo dei percorsi
def dentro(radice: Path, relativo: str) -> Path:
    """Il percorso vero di `relativo` dentro `radice`. Niente assoluti, «..», barre rovesce, caratteri di
    controllo, collegamenti simbolici (in nessun pezzo). Non controlla che esista."""
    if not isinstance(relativo, str) or len(relativo) > 2000:
        raise ErrorePercorso("percorso non valido")
    if "\\" in relativo or relativo.startswith("/") or any(ord(c) < 32 or ord(c) == 127 for c in relativo):
        raise ErrorePercorso("percorso non valido")
    pezzi = [p for p in relativo.split("/") if p not in ("", ".")]
    if any(p == ".." or len(p.encode("utf-8", "surrogatepass")) > 255 for p in pezzi):
        raise ErrorePercorso("percorso non valido")
    base = radice.resolve()
    qui = base
    for p in pezzi:
        qui = qui / p
        if qui.is_symlink():
            raise ErrorePercorso("i collegamenti non sono ammessi")
    if not qui.resolve().is_relative_to(base):
        raise ErrorePercorso("percorso fuori dalla cartella")
    return qui


def relativo(percorso: Path) -> str:
    """Il contrario, per /audio: quello che si scrive nell'archivio."""
    return percorso.relative_to(AUDIO).as_posix()


def audio(rel: str) -> Path:
    """File di /audio che deve esistere."""
    p = dentro(AUDIO, rel)
    if not p.is_file():
        raise NonTrovato("il file audio non c'è più")
    return p


def sorgente_disco(rel: str) -> Path:
    """File audio o video di /sorgenti che deve esistere, nei limiti di dimensione."""
    p = dentro(SORGENTI, rel)
    if not p.is_file():
        raise NonTrovato("il file non c'è")
    if tipo_file(p.name) is None:
        raise ErrorePercorso("non è un file audio o video conosciuto")
    if p.stat().st_size > BYTE_MAX_SORGENTE:
        raise ErrorePercorso("il file supera 4 GB")
    return p


def estensione(nome: str) -> str:
    return nome.rsplit(".", 1)[-1].lower() if "." in nome else ""


def tipo_file(nome: str) -> str | None:
    e = estensione(nome)
    return "audio" if e in ESTENSIONI_AUDIO else "video" if e in ESTENSIONI_VIDEO else None


def sfoglia(rel: str = "") -> dict:
    """Una cartella di /sorgenti: {"dir", "sopra": str|None, "cartelle": [{nome, percorso}],
    "file": [{nome, percorso, byte, tipo, modificato}], "troncato": bool}. Solo audio e video."""
    qui = dentro(SORGENTI, rel)
    if not qui.is_dir():
        raise NonTrovato("la cartella non c'è, o il disco delle sorgenti non è collegato")
    pulito = "" if qui == SORGENTI.resolve() else qui.relative_to(SORGENTI.resolve()).as_posix()
    cartelle, file, visti = [], [], 0
    try:
        with os.scandir(qui) as voci:
            for v in voci:
                visti += 1
                if visti > TETTO_ELENCO:
                    break
                if v.name.startswith((".", "$")) or "\\" in v.name or v.is_symlink():
                    continue
                percorso = f"{pulito}/{v.name}" if pulito else v.name
                if v.is_dir(follow_symlinks=False):
                    cartelle.append({"nome": v.name, "percorso": percorso})
                elif (tipo := tipo_file(v.name)) and v.is_file(follow_symlinks=False):
                    s = v.stat(follow_symlinks=False)
                    file.append({"nome": v.name, "percorso": percorso, "byte": s.st_size, "tipo": tipo, "modificato": s.st_mtime})
    except OSError as e:
        raise ErrorePercorso("la cartella non si legge") from e
    chiave = lambda x: x["nome"].casefold()       # noqa: E731
    sopra = None if not pulito else pulito.rpartition("/")[0]
    return {"dir": pulito, "sopra": sopra, "cartelle": sorted(cartelle, key=chiave), "file": sorted(file, key=chiave),
            "troncato": visti > TETTO_ELENCO}


# ------------------------------------------------------------------------------ dove va ogni cosa
def _num(n: int) -> int:
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise ErrorePercorso("numero non valido")
    return n


def cartella_progetto(progetto_id: int) -> Path:
    return AUDIO / f"p{_num(progetto_id)}"


def cartella_sorgente(progetto_id: int, sorgente_id: int) -> Path:
    return cartella_progetto(progetto_id) / "sorgenti" / f"s{_num(sorgente_id)}"


def file_originale(progetto_id: int, sorgente_id: int, nome: str) -> Path:
    """La copia intatta del file importato. Del nome dell'utente resta solo l'estensione, se è conosciuta."""
    if tipo_file(nome) is None:
        raise ErrorePercorso("non è un file audio o video conosciuto")
    return cartella_sorgente(progetto_id, sorgente_id) / f"originale.{estensione(nome)}"


def file_lavoro(progetto_id: int, sorgente_id: int) -> Path:
    """La sorgente decodificata: WAV (o RF64) float32 48 kHz."""
    return cartella_sorgente(progetto_id, sorgente_id) / "lavoro.wav"


def cartella_brano(progetto_id: int, brano_id: int) -> Path:
    return cartella_progetto(progetto_id) / f"b{_num(brano_id)}"


def file_traccia(progetto_id: int, brano_id: int, traccia_id: int) -> Path:
    return cartella_brano(progetto_id, brano_id) / "tracce" / f"t{_num(traccia_id)}.wav"


def file_picchi(file_audio: Path) -> Path:
    """La forma d'onda accanto al suo WAV."""
    return file_audio.with_suffix(".picchi")


def file_resa(progetto_id: int, brano_id: int, resa_id: int, est: str) -> Path:
    if est not in ("wav", "flac", "mp3", "zip"):
        raise ErrorePercorso("formato non valido")
    return cartella_brano(progetto_id, brano_id) / "rese" / f"r{_num(resa_id)}.{est}"


def file_caricamento(caricamento_id: int) -> Path:
    return AUDIO / "_caricamenti" / f"u{_num(caricamento_id)}.parte"


def cartella_lavoro(lavoro_id: int) -> Path:
    """Appoggio di un lavoro in corso: sullo stesso disco delle tracce, così spostare è istantaneo."""
    return AUDIO / "_lavori" / f"l{_num(lavoro_id)}"


def cartella_convertiti(lavoro_id: int) -> Path:
    """Il file prodotto da una conversione: resta qualche giorno, poi si toglie da sé."""
    return AUDIO / "_convertiti" / f"l{_num(lavoro_id)}"


def cartella_cestino(cestino_id: int) -> Path:
    return AUDIO / "_cestino" / f"c{_num(cestino_id)}"


# ------------------------------------------------------------------------------ scrivere e togliere
@contextmanager
def scrittura_atomica(destinazione: Path) -> Iterator[Path]:
    """Dà un file provvisorio (stessa estensione) e lo mette al suo posto solo se tutto va bene."""
    destinazione.relative_to(AUDIO)       # mai fuori da /audio
    destinazione.parent.mkdir(parents=True, exist_ok=True)
    tmp = destinazione.with_name(f".{os.getpid()}-{destinazione.name}")
    try:
        yield tmp
        os.replace(tmp, destinazione)
    finally:
        tmp.unlink(missing_ok=True)


def togli_cartella(cartella: Path) -> int:
    """Cancella davvero una cartella di /audio/_cestino o /audio/_lavori (mai altro). Torna i byte liberati."""
    rel = cartella.relative_to(AUDIO).parts
    if len(rel) != 2 or not re.fullmatch(r"c\d+" if rel[0] == "_cestino" else r"l\d+", rel[1]) or rel[0] not in ("_cestino", "_lavori", "_convertiti"):
        raise ErrorePercorso("questa cartella non si cancella")
    if cartella.is_symlink() or not cartella.exists():
        return 0
    byte = peso(cartella)
    shutil.rmtree(cartella)
    return byte


def peso(p: Path) -> int:
    if p.is_file():
        return p.stat().st_size
    tot = 0
    for su, _, nomi in os.walk(p):
        for n in nomi:
            try:
                tot += os.lstat(os.path.join(su, n)).st_size
            except OSError:
                pass
    return tot


def spazio() -> dict:
    """{"disco": {totale, libero}, "progetti": {id: byte}, "cestino", "caricamenti", "lavori", "convertiti", "copie"} in byte."""
    d = shutil.disk_usage(AUDIO)
    progetti = {int(p.name[1:]): peso(p) for p in AUDIO.iterdir() if re.fullmatch(r"p\d+", p.name) and p.is_dir()}
    return {"disco": {"totale": d.total, "libero": d.free}, "progetti": progetti,
            **{n: peso(AUDIO / f"_{n}") for n in ("cestino", "caricamenti", "lavori", "convertiti", "copie")}}


# ------------------------------------------------------------------------------ nomi per le persone
def nome_pulito(testo: str, massimo: int = 120) -> str:
    """Un nome da mostrare: niente a capo, caratteri di controllo o invisibili (che girano il testo)."""
    t = "".join(" " if c in "\t\r\n" else c for c in str(testo) if c in "\t\r\n" or unicodedata.category(c)[0] != "C")
    return re.sub(r"\s+", " ", t).strip()[:massimo].strip()


def nome_file(testo: str, est: str) -> str:
    """Un nome buono per Windows, per chi scarica."""
    t = re.sub(r'[<>:"/\\|?*]', "_", nome_pulito(testo, 100)).strip(" .") or "senza nome"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com\d|lpt\d)", t.split(".")[0].strip()):
        t = "_" + t
    return f"{t}.{est}"
