"""Copie di sicurezza dell'archivio (progetti, versioni, mix, gusto), e a richiesta di tutto l'audio.

  /audio/_copie/studio-AAAA-MM-GG-OOMMSS[-motivo].db    una al giorno, da sola. Sta nella cartella dell'audio apposta: il
                                                         volume con l'archivio vero si può perdere senza perdere anche queste
  /copie/archivio/  /copie/audio/p<progetto>/...         solo con MIXAGGIO_COPIE_HOST (un altro disco): archivio e audio

Ogni copia si fa con lo strumento di SQLite (buona anche mentre si lavora) e si rilegge prima di chiamarla copia.
La password per internet non c'è dentro: dopo un ripristino su un computer nuovo si sceglie di nuovo.

  python -m comune.copie                      elenco
  python -m comune.copie ripristina <nome>    rimette quella copia (prima salva l'archivio di adesso)
"""
import json
import logging
import os
import re
import shutil
import sqlite3
import sys
import time
from contextlib import closing
from pathlib import Path

from . import percorsi
from .errori import Conflitto, ErroreUtente, NonTrovato

registro = logging.getLogger("mixaggio.copie")
NOME = re.compile(r"studio-(\d{4}-\d{2}-\d{2})-(\d{6})(?:-([a-z0-9-]{1,40}))?\.db")
GIORNI, MESI, GIORNI_TOLTI = 14, 12, 30
MARGINE = 2 * 1024 ** 3                       # sul disco delle copie resta sempre questo spazio


def _cartella() -> Path:
    return percorsi.AUDIO / "_copie"


def _altrove() -> Path | None:
    """La cartella della copia intera, se è stata scelta."""
    return Path(os.environ.get("MIXAGGIO_COPIE", "/copie")) if os.environ.get("COPIA_INTERA") == "si" else None


# ------------------------------------------------------------------------------ l'archivio
def _rileggi(file: Path) -> int:
    """La copia si apre ed è sana? Torna la versione dell'archivio."""
    try:
        with closing(sqlite3.connect(f"file:{file.as_posix()}?mode=ro", uri=True)) as c:
            if c.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                raise sqlite3.DatabaseError("quick_check")
            c.execute("SELECT COUNT(*) FROM versioni").fetchone()
            return c.execute("PRAGMA user_version").fetchone()[0]
    except sqlite3.Error as e:
        raise ErroreUtente("la copia è rovinata: non si può usare") from e


def _scrivi(dest: Path) -> None:
    from . import archivio
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f".{os.getpid()}-{dest.name}")
    try:
        with closing(archivio._apri()) as da, closing(sqlite3.connect(tmp)) as a:
            da.backup(a)
            a.execute("PRAGMA journal_mode=DELETE")          # un file solo, senza -wal accanto
        _rileggi(tmp)
        os.replace(tmp, dest)
    finally:
        tmp.unlink(missing_ok=True)


def copia(motivo: str = "") -> dict:
    """Una copia adesso. Se ce n'è una appena fatta (un minuto) si torna quella."""
    fatte = elenco()
    if not motivo and fatte and time.time() - fatte[0]["quando"] < 60:
        return fatte[0]
    dest = _cartella() / f"studio-{time.strftime('%Y-%m-%d-%H%M%S')}{'-' + motivo if motivo else ''}.db"
    _scrivi(dest)
    _sfoltisci()
    return _voce(dest)


def _voce(f: Path) -> dict:
    m = NOME.fullmatch(f.name)
    return {"nome": f.name, "byte": f.stat().st_size, "motivo": m[3] or "",
            "quando": time.mktime(time.strptime(m[1] + m[2], "%Y-%m-%d%H%M%S"))}


def elenco() -> list[dict]:
    """Dalla più recente."""
    d = _cartella()
    return sorted((_voce(f) for f in (d.iterdir() if d.is_dir() else ()) if NOME.fullmatch(f.name) and f.is_file()),
                  key=lambda v: v["nome"], reverse=True)


def _sfoltisci(cartella: Path | None = None) -> None:
    """Restano: tutte quelle di oggi, l'ultima di ognuno dei 14 giorni passati, la prima di ogni mese per un anno.
    Quelle con un motivo (prima di un aggiornamento o di un ripristino) un anno."""
    d, adesso = cartella or _cartella(), time.time()
    oggi, giorni, mesi = time.strftime("%Y-%m-%d"), set(), {}
    tutte = sorted((f for f in d.iterdir() if NOME.fullmatch(f.name)), key=lambda f: f.name, reverse=True)
    for f in tutte:
        if not NOME.fullmatch(f.name)[3]:
            mesi[f.name[7:14]] = f.name                    # scorrendo all'indietro resta la prima del mese
    for f in tutte:
        m = NOME.fullmatch(f.name)
        eta = (adesso - _voce(f)["quando"]) / 86400
        if m[3]:
            tieni = eta < 366
        else:
            tieni = m[1] == oggi or (eta < GIORNI + 1 and m[1] not in giorni) or (eta < 31 * MESI and mesi[f.name[7:14]] == f.name)
            giorni.add(m[1])
        if not tieni:
            f.unlink(missing_ok=True)


# ------------------------------------------------------------------------------ tutto, su un altro disco
def _file_audio(radice: Path) -> dict[str, tuple[int, int]]:
    """{percorso relativo: (byte, tempo)} dei file dei progetti: niente appoggi, cestino e provvisori."""
    fuori = {}
    for p in (radice.iterdir() if radice.is_dir() else ()):
        if re.fullmatch(r"p\d+", p.name) and p.is_dir():
            for su, _, nomi in os.walk(p):
                for n in nomi:
                    if not n.startswith("."):
                        f = Path(su) / n
                        try:
                            s = f.stat()
                        except FileNotFoundError:          # finito nel cestino proprio adesso
                            continue
                        fuori[f.relative_to(radice).as_posix()] = (s.st_size, int(s.st_mtime))
    return fuori


def intera() -> dict:
    """Archivio e audio sull'altro disco. Copia solo quello che manca; ciò che qui non c'è più va in `_tolti` per un mese."""
    dove = _altrove()
    if dove is None:
        raise ErroreUtente("non hai scelto un altro disco per le copie")
    specchio = dove / "audio"
    qui, la = _file_audio(percorsi.AUDIO), _file_audio(specchio)
    if la and not qui:
        raise ErroreUtente("la cartella dell'audio risulta vuota: la copia intera non si tocca")
    # il tempo può perdere un secondo o due su dischi esFAT
    nuovi = [r for r, (b, t) in qui.items() if r not in la or la[r][0] != b or abs(la[r][1] - t) > 2]
    serve = sum(qui[r][0] for r in nuovi)
    dove.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(dove).free < serve + MARGINE:
        raise ErroreUtente(f"sul disco delle copie manca spazio: servono {serve / 1e9:.1f} GB".replace(".", ","))
    copiati = 0
    for r in nuovi:
        da, a = percorsi.AUDIO / r, specchio / r
        a.parent.mkdir(parents=True, exist_ok=True)
        tmp = a.with_name(f".{os.getpid()}-{a.name}")
        try:
            shutil.copyfile(da, tmp)
            if tmp.stat().st_size != qui[r][0]:
                raise OSError("copia incompleta")
            os.utime(tmp, (qui[r][1], qui[r][1]))
            os.replace(tmp, a)
            copiati += 1
        except FileNotFoundError:                          # tolto mentre si copiava
            continue
        finally:
            tmp.unlink(missing_ok=True)
    tolti = dove / "_tolti"
    for r in la.keys() - qui.keys():
        a = tolti / time.strftime("%Y-%m-%d") / r
        a.parent.mkdir(parents=True, exist_ok=True)
        os.replace(specchio / r, a)
    for d in (tolti.iterdir() if tolti.is_dir() else ()):
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}", d.name) and time.time() - time.mktime(time.strptime(d.name, "%Y-%m-%d")) > GIORNI_TOLTI * 86400:
            shutil.rmtree(d)
    # l'archivio per ultimo: parla solo di file già copiati
    _scrivi(dove / "archivio" / f"studio-{time.strftime('%Y-%m-%d-%H%M%S')}.db")
    _sfoltisci(dove / "archivio")
    return {"quando": time.time(), "file": len(qui), "nuovi": copiati, "byte": sum(b for b, _ in qui.values()), "errore": None}


# ------------------------------------------------------------------------------ ogni giorno
def stato() -> dict:
    try:
        s = json.loads((_cartella() / "stato.json").read_text("utf-8"))
    except (OSError, ValueError):
        s = {}
    return {"copie": elenco(), "errore": s.get("errore"), "intera": s.get("intera") if _altrove() else None, "altro_disco": _altrove() is not None}


def _segna(cambi: dict) -> None:
    f = _cartella() / "stato.json"
    try:
        s = json.loads(f.read_text("utf-8"))
    except (OSError, ValueError):
        s = {}
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps({**s, **cambi}), "utf-8")


def _testo(e: Exception) -> str:
    return str(e) if isinstance(e, ErroreUtente) else "il disco non risponde o non si può scrivere"


def giornaliera() -> bool:
    """Da chiamare spesso: fa la copia se oggi non c'è ancora. Un errore resta scritto e si vede nelle Impostazioni."""
    oggi, fatto = time.strftime("%Y-%m-%d"), False
    if not any(v["nome"][7:17] == oggi and not v["motivo"] for v in elenco()):
        try:
            copia()
            _segna({"errore": None})
            fatto = True
        except Exception as e:
            registro.exception("copia dell'archivio non riuscita")
            _segna({"errore": _testo(e)})
    if _altrove():
        ultima = (stato()["intera"] or {})
        if ultima.get("errore") or time.strftime("%Y-%m-%d", time.localtime(ultima.get("quando") or 0)) != oggi:
            try:
                _segna({"intera": intera()})
                fatto = True
            except Exception as e:
                registro.exception("copia intera non riuscita")
                _segna({"intera": {**ultima, "errore": _testo(e)}})
    return fatto


# ------------------------------------------------------------------------------ tornare indietro
def ripristina(nome: str) -> dict:
    """Rimette una copia al posto dell'archivio di adesso, che prima si salva. Lo studio dev'essere spento."""
    from . import archivio
    if not NOME.fullmatch(nome):
        raise NonTrovato("questa copia non c'è")
    altrove = _altrove()
    f = next((x for x in (_cartella() / nome, *([altrove / "archivio" / nome] if altrove else ())) if x.is_file()), None)
    if f is None:
        raise NonTrovato("questa copia non c'è")
    v = _rileggi(f)
    if v > archivio.VERSIONE_DB:
        raise Conflitto("la copia è di un programma più nuovo di questo")
    archivio.prepara()
    eta = archivio.battito_eta("operaio")
    if eta is not None and eta < 60:
        raise Conflitto("lo studio è acceso: prima «docker compose stop», poi aspetta un minuto")
    prima = copia("prima-del-ripristino")
    with closing(sqlite3.connect(f"file:{f.as_posix()}?mode=ro", uri=True)) as da, closing(archivio._apri()) as a:
        da.backup(a)
    archivio.prepara()
    with closing(archivio._apri()) as c:
        file = [r[0] for r in c.execute("SELECT file FROM tracce WHERE cestino_id IS NULL AND file != ''")]
        progetti = c.execute("SELECT COUNT(*) FROM progetti WHERE cestino_id IS NULL").fetchone()[0]
    return {"prima": prima["nome"], "progetti": progetti, "tracce": len(file), "senza_file": sum(not (percorsi.AUDIO / x).is_file() for x in file)}


def main(argomenti: list[str]) -> int:
    try:
        if not argomenti:
            for v in elenco():
                print(f"{v['nome']}  {v['byte'] / 1024:.0f} KB")
        elif len(argomenti) == 2 and argomenti[0] == "ripristina":
            r = ripristina(argomenti[1])
            print(f"Ripristinata. Progetti {r['progetti']}, tracce {r['tracce']}, senza file audio {r['senza_file']}. L'archivio di prima: {r['prima']}")
        else:
            print("uso: python -m comune.copie [ripristina <nome>]")
            return 2
    except ErroreUtente as e:
        print(f"Non fatto: {e}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
