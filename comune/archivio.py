"""Archivio SQLite (WAL) condiviso da pannello e operaio: progetti, audio, versioni, coda dei lavori.

Regole:
  - ogni cambio di stato è condizionato allo stato atteso (`WHERE stato=...` + rowcount);
  - le funzioni restituiscono dizionari pronti per il JSON (id interi, tempi in secondi Unix, vero/falso);
  - quello che non va solleva un `ErroreUtente` col testo da mostrare (NonTrovato 404, Conflitto 409, ErroreSchema 422);
  - ciò che è nel cestino, per tutte le funzioni tranne quelle del cestino, non esiste;
  - mai aprire il file dall'host: solo dai container.
Più operazioni insieme: `with transazione(): ...` (tutto o niente, spostamenti di file compresi).
"""
import json
import os
import re
import sqlite3
import time
from collections.abc import Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, NotRequired, TypedDict

from . import percorsi, schema
from .errori import Conflitto, ErroreSchema, ErroreUtente, NonTrovato

VERSIONE_DB = 3
TETTO_CODA = 200
TENTATIVI_MAX = 2                # un lavoro interrotto riparte una volta sola: se butta giù l'operaio, non lo fa per sempre
LAVORI_TENUTI = 500
APERTI = ("in_coda", "in_corso", "in_attesa")
CHIUSI = ("fatto", "errore", "annullato")
ORIGINI_TRACCIA = ("ritaglio", "separazione", "pulizia", "sottrazione")
ORIGINI_VERSIONE = ("auto", "manuale", "copia")

_SCHEMA = """
CREATE TABLE cestino (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL, oggetto_id INTEGER NOT NULL, progetto_id INTEGER NOT NULL,
  nome TEXT NOT NULL, spostati TEXT NOT NULL DEFAULT '[]', byte INTEGER NOT NULL DEFAULT 0, creato REAL NOT NULL);
CREATE TABLE progetti (
  id INTEGER PRIMARY KEY AUTOINCREMENT, nome TEXT NOT NULL, nota TEXT NOT NULL DEFAULT '',
  creato REAL NOT NULL, aggiornato REAL NOT NULL, cestino_id INTEGER, scaletta TEXT);
CREATE TABLE sorgenti (
  id INTEGER PRIMARY KEY AUTOINCREMENT, progetto_id INTEGER NOT NULL REFERENCES progetti(id) ON DELETE CASCADE,
  nome TEXT NOT NULL, tipo TEXT NOT NULL CHECK (tipo IN ('audio','video')),
  origine TEXT NOT NULL CHECK (origine IN ('disco','caricata')), percorso_origine TEXT,
  file TEXT NOT NULL DEFAULT '', byte INTEGER NOT NULL DEFAULT 0,
  stato TEXT NOT NULL CHECK (stato IN ('da_copiare','da_analizzare','pronta','errore')), errore TEXT,
  durata_s REAL, canali INTEGER, freq INTEGER, codec TEXT, riferimento INTEGER NOT NULL DEFAULT 0,
  analisi TEXT, creato REAL NOT NULL, aggiornato REAL NOT NULL, cestino_id INTEGER);
CREATE INDEX sorgenti_progetto ON sorgenti (progetto_id);
CREATE TABLE brani (
  id INTEGER PRIMARY KEY AUTOINCREMENT, progetto_id INTEGER NOT NULL REFERENCES progetti(id) ON DELETE CASCADE,
  nome TEXT NOT NULL, nota TEXT NOT NULL DEFAULT '',
  stato TEXT NOT NULL CHECK (stato IN ('in_preparazione','pronto','errore')), errore TEXT,
  durata_s REAL, ritagli TEXT NOT NULL DEFAULT '[]', allineamento TEXT,
  creato REAL NOT NULL, aggiornato REAL NOT NULL, cestino_id INTEGER);
CREATE INDEX brani_progetto ON brani (progetto_id);
CREATE TABLE tracce (
  id INTEGER PRIMARY KEY AUTOINCREMENT, brano_id INTEGER NOT NULL REFERENCES brani(id) ON DELETE CASCADE,
  nome TEXT NOT NULL, ruolo TEXT NOT NULL, ordine INTEGER NOT NULL, file TEXT NOT NULL DEFAULT '',
  origine TEXT NOT NULL CHECK (origine IN ('ritaglio','separazione','pulizia','sottrazione')),
  madre_id INTEGER REFERENCES tracce(id) ON DELETE SET NULL, sorgente_id INTEGER REFERENCES sorgenti(id) ON DELETE SET NULL,
  durata_s REAL NOT NULL, canali INTEGER NOT NULL, dettagli TEXT, creato REAL NOT NULL, cestino_id INTEGER);
CREATE INDEX tracce_brano ON tracce (brano_id);
CREATE TABLE versioni (
  id INTEGER PRIMARY KEY AUTOINCREMENT, brano_id INTEGER NOT NULL REFERENCES brani(id) ON DELETE CASCADE,
  padre_id INTEGER REFERENCES versioni(id) ON DELETE SET NULL, nome TEXT NOT NULL, nota TEXT NOT NULL DEFAULT '',
  origine TEXT NOT NULL CHECK (origine IN ('auto','manuale','copia')), stile TEXT, parametri TEXT NOT NULL,
  motivi TEXT NOT NULL DEFAULT '[]', preferita INTEGER NOT NULL DEFAULT 0, lavoro_id INTEGER,
  creato REAL NOT NULL, cestino_id INTEGER);
CREATE INDEX versioni_brano ON versioni (brano_id);
CREATE TABLE rese (
  id INTEGER PRIMARY KEY AUTOINCREMENT, versione_id INTEGER NOT NULL REFERENCES versioni(id) ON DELETE CASCADE,
  brano_id INTEGER NOT NULL REFERENCES brani(id) ON DELETE CASCADE, formato TEXT NOT NULL,
  ascolto INTEGER NOT NULL, file TEXT NOT NULL DEFAULT '', byte INTEGER NOT NULL DEFAULT 0, durata_s REAL NOT NULL,
  misure TEXT NOT NULL DEFAULT '{}', creato REAL NOT NULL, cestino_id INTEGER);
CREATE INDEX rese_versione ON rese (versione_id);
CREATE TABLE lavori (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tipo TEXT NOT NULL, parametri TEXT NOT NULL,
  stato TEXT NOT NULL DEFAULT 'in_coda' CHECK (stato IN ('in_coda','in_corso','in_attesa','fatto','errore','annullato')),
  progresso REAL NOT NULL DEFAULT 0, messaggio TEXT NOT NULL DEFAULT '', errore TEXT, risultato TEXT,
  progetto_id INTEGER, brano_id INTEGER, sorgente_id INTEGER,
  annulla INTEGER NOT NULL DEFAULT 0, forza INTEGER NOT NULL DEFAULT 0, tentativi INTEGER NOT NULL DEFAULT 0,
  creato REAL NOT NULL, iniziato REAL, finito REAL, rev INTEGER NOT NULL DEFAULT 0);
CREATE INDEX lavori_stato ON lavori (stato, id);
CREATE INDEX lavori_rev ON lavori (rev);
CREATE TABLE gusto (
  versione_id INTEGER NOT NULL, ruolo TEXT NOT NULL, parametro TEXT NOT NULL, scarto REAL NOT NULL, creato REAL NOT NULL,
  PRIMARY KEY (versione_id, ruolo, parametro));
CREATE TABLE caricamenti (
  id INTEGER PRIMARY KEY AUTOINCREMENT, progetto_id INTEGER NOT NULL REFERENCES progetti(id) ON DELETE CASCADE,
  nome TEXT NOT NULL, totale INTEGER NOT NULL, ricevuti INTEGER NOT NULL DEFAULT 0,
  stato TEXT NOT NULL DEFAULT 'aperto' CHECK (stato IN ('aperto','finito','annullato')), sorgente_id INTEGER,
  impronta TEXT NOT NULL DEFAULT '',
  creato REAL NOT NULL, aggiornato REAL NOT NULL);
CREATE TABLE stato (chiave TEXT PRIMARY KEY, valore REAL NOT NULL);
INSERT INTO stato VALUES ('rev', 0);
CREATE TRIGGER lavori_nuovo AFTER INSERT ON lavori BEGIN
  UPDATE stato SET valore = valore + 1 WHERE chiave = 'rev';
  UPDATE lavori SET rev = (SELECT valore FROM stato WHERE chiave = 'rev') WHERE id = NEW.id;
END;
CREATE TRIGGER lavori_cambiato AFTER UPDATE OF stato, progresso, messaggio, annulla, forza ON lavori BEGIN
  UPDATE stato SET valore = valore + 1 WHERE chiave = 'rev';
  UPDATE lavori SET rev = (SELECT valore FROM stato WHERE chiave = 'rev') WHERE id = NEW.id;
END;
"""


class TracciaNuova(TypedDict):
    """Quello che il motore consegna: un WAV float32 48 kHz già scritto in `percorsi.cartella_lavoro`,
    con accanto il suo `.picchi`. L'archivio lo sposta al suo posto."""
    file: Path
    nome: str
    ruolo: str
    origine: str                            # ORIGINI_TRACCIA
    madre_id: NotRequired[int | None]       # la traccia da cui nasce
    sorgente_id: NotRequired[int | None]
    dettagli: NotRequired[dict | None]      # misure: vedi INTERFACCE.md


# ------------------------------------------------------------------------------ connessione e transazioni
class _Lavoro:
    def __init__(self, c: sqlite3.Connection):
        self.c = c
        self.indietro: list[tuple[Path, Path]] = []      # (dov'è adesso, dov'era)


_corrente: ContextVar[_Lavoro | None] = ContextVar("transazione", default=None)


GIORNI_CONVERTITI = 7


def _file_db() -> Path:
    return percorsi.DATI / "mixaggio.db"


def _apri() -> sqlite3.Connection:
    c = sqlite3.connect(_file_db(), timeout=20, isolation_level=None)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA busy_timeout=20000")
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA synchronous=NORMAL")
    return c


@contextmanager
def transazione() -> Iterator[sqlite3.Connection]:
    """Tutto o niente. Le funzioni dell'archivio chiamate dentro ne fanno parte. Se qualcosa solleva,
    l'archivio torna com'era e i file spostati tornano al loro posto. Tenerla breve: blocca chi scrive."""
    dentro = _corrente.get()
    if dentro is not None:
        yield dentro.c
        return
    c = _apri()
    lavoro = _Lavoro(c)
    segno = _corrente.set(lavoro)
    try:
        c.execute("BEGIN IMMEDIATE")
        try:
            yield c
            c.execute("COMMIT")
        except BaseException:
            if c.in_transaction:
                c.execute("ROLLBACK")
            for adesso, prima in reversed(lavoro.indietro):
                try:
                    os.replace(adesso, prima)
                except OSError:
                    pass
            raise
    finally:
        _corrente.reset(segno)
        c.close()


@contextmanager
def _leggi() -> Iterator[sqlite3.Connection]:
    dentro = _corrente.get()
    if dentro is not None:
        yield dentro.c
        return
    c = _apri()
    try:
        yield c
    finally:
        c.close()


def _sposta(da: Path, a: Path) -> None:
    """Dentro una transazione: se poi fallisce, il file torna indietro."""
    a.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.replace(da, a)
    except OSError as e:
        raise Conflitto("un file è in uso o non si può spostare, riprova fra poco") from e
    _corrente.get().indietro.append((a, da))


def prepara() -> None:
    """All'avvio di pannello e operaio: crea cartelle e tabelle. Un archivio più nuovo del programma si rifiuta."""
    percorsi.DATI.mkdir(parents=True, exist_ok=True)
    for n in ("_caricamenti", "_lavori", "_cestino"):
        (percorsi.AUDIO / n).mkdir(parents=True, exist_ok=True)
    c = _apri()
    try:
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("BEGIN IMMEDIATE")
        v = c.execute("PRAGMA user_version").fetchone()[0]
        if v == 0:
            for pezzo in _istruzioni(_SCHEMA):
                c.execute(pezzo)
            c.execute(f"PRAGMA user_version={VERSIONE_DB}")
        elif v in (1, 2):
            from . import copie
            copie.copia(f"prima-della-versione-{VERSIONE_DB}")       # se non riesce non si aggiorna niente
            if v == 1:
                c.execute("ALTER TABLE caricamenti ADD COLUMN impronta TEXT NOT NULL DEFAULT ''")
            c.execute("ALTER TABLE progetti ADD COLUMN scaletta TEXT")
            c.execute(f"PRAGMA user_version={VERSIONE_DB}")
        elif v != VERSIONE_DB:
            c.execute("ROLLBACK")
            raise RuntimeError(f"archivio alla versione {v}, il programma conosce la {VERSIONE_DB}")
        c.execute("COMMIT")
    finally:
        c.close()


def _istruzioni(testo: str) -> Iterator[str]:
    """executescript chiuderebbe la transazione: le istruzioni si danno una per volta."""
    pezzo = ""
    for riga in testo.splitlines(keepends=True):
        pezzo += riga
        if sqlite3.complete_statement(pezzo):
            yield pezzo
            pezzo = ""


# ------------------------------------------------------------------------------ attrezzi
_JSON = {"analisi", "ritagli", "allineamento", "dettagli", "parametri", "motivi", "misure", "risultato", "spostati", "scaletta"}
_VERO_FALSO = {"riferimento", "preferita", "annulla", "forza", "ascolto"}
_NASCOSTI = {"cestino_id", "file", "spostati"}


def _riga(r: sqlite3.Row, file: bool = False) -> dict:
    d = {}
    for k in r.keys():
        if k in _NASCOSTI and not (file and k == "file"):
            continue
        v = r[k]
        d[k] = json.loads(v) if k in _JSON and v is not None else bool(v) if k in _VERO_FALSO else v
    return d


def _j(v: Any) -> str:
    return json.dumps(v, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def id_valido(v: Any) -> int:
    """Un id arrivato da fuori (testo o numero) -> intero che SQLite regge. Altrimenti NonTrovato."""
    if isinstance(v, str) and v.isascii() and v.isdigit() and len(v) <= 18:
        v = int(v)
    if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v < 2 ** 63:
        raise NonTrovato("non esiste")
    return v


_NOMI = {"progetti": "il progetto", "sorgenti": "la sorgente", "brani": "il brano", "tracce": "la traccia",
         "versioni": "la versione", "rese": "la resa"}


def _viva(c: sqlite3.Connection, tabella: str, oid: int) -> sqlite3.Row:
    r = c.execute(f"SELECT * FROM {tabella} WHERE id=? AND cestino_id IS NULL", (id_valido(oid),)).fetchone()
    if r is None:
        raise NonTrovato(f"{_NOMI[tabella]} non c'è")
    return r


def _nome(v: Any, che: str = "nome") -> str:
    if not isinstance(v, str):
        raise ErroreSchema([{"campo": che, "errore": "serve un testo"}])
    n = percorsi.nome_pulito(v)
    if not n:
        raise ErroreSchema([{"campo": che, "errore": "non può essere vuoto"}])
    return n


def _cambia(tabella: str, oid: int, cambi: Mapping[str, Any], regole: Mapping[str, Any], tocca: bool = True) -> None:
    """PATCH: solo i campi in `regole` (campo -> funzione che controlla e converte)."""
    ignoti = [k for k in cambi if k not in regole]
    if ignoti or not cambi:
        raise ErroreSchema([{"campo": str(k)[:40], "errore": "questo campo non si può cambiare"} for k in ignoti]
                           or [{"campo": "", "errore": "niente da cambiare"}])
    valori = {k: regole[k](v) for k, v in cambi.items()}
    if tocca:
        valori["aggiornato"] = time.time()
    with transazione() as c:
        _viva(c, tabella, oid)
        c.execute(f"UPDATE {tabella} SET {', '.join(k + '=?' for k in valori)} WHERE id=?", (*valori.values(), oid))


def _nota(v: Any) -> str:
    if not isinstance(v, str) or len(v) > 5000:
        raise ErroreSchema([{"campo": "nota", "errore": "serve un testo di al massimo 5000 caratteri"}])
    return v


def _si_no(campo: str):
    def f(v: Any) -> int:
        if not isinstance(v, bool):
            raise ErroreSchema([{"campo": campo, "errore": "serve vero o falso"}])
        return int(v)
    return f


def _ruolo(v: Any) -> str:
    if not isinstance(v, str) or v not in schema.RUOLI:
        raise ErroreSchema([{"campo": "ruolo", "errore": "ruolo sconosciuto"}])
    return v


# ------------------------------------------------------------------------------ progetti
def progetto_crea(nome: str, nota: str = "") -> dict:
    adesso = time.time()
    with transazione() as c:
        pid = c.execute("INSERT INTO progetti (nome, nota, creato, aggiornato) VALUES (?,?,?,?)",
                        (_nome(nome), _nota(nota), adesso, adesso)).lastrowid
        return progetto(pid)


def progetti() -> list[dict]:
    """Con `n_sorgenti` e `n_brani`, dal più recente."""
    with _leggi() as c:
        return [_riga(r) for r in c.execute(
            "SELECT p.*, (SELECT COUNT(*) FROM sorgenti s WHERE s.progetto_id=p.id AND s.cestino_id IS NULL) AS n_sorgenti,"
            " (SELECT COUNT(*) FROM brani b WHERE b.progetto_id=p.id AND b.cestino_id IS NULL) AS n_brani"
            " FROM progetti p WHERE p.cestino_id IS NULL ORDER BY p.aggiornato DESC, p.id DESC")]


def progetto(progetto_id: int) -> dict:
    with _leggi() as c:
        return _riga(_viva(c, "progetti", progetto_id))


def progetto_modifica(progetto_id: int, cambi: Mapping[str, Any]) -> dict:
    """Campi: nome, nota."""
    _cambia("progetti", progetto_id, cambi, {"nome": _nome, "nota": _nota})
    return progetto(progetto_id)


def scaletta_scrivi(progetto_id: int, dati: Any) -> dict:
    """L'ordine del disco, le pause e i livelli. Le versioni devono essere di questo progetto."""
    p = schema.valida_scaletta(dati)
    with transazione() as c:
        _viva(c, "progetti", progetto_id)
        _del_progetto(c, progetto_id, p["brani"])
        c.execute("UPDATE progetti SET scaletta=?, aggiornato=? WHERE id=?", (_j(p), time.time(), progetto_id))
        return progetto(progetto_id)


def _del_progetto(c: sqlite3.Connection, progetto_id: int, voci: list[dict]) -> None:
    for i, v in enumerate(voci):
        b = _viva(c, "brani", _viva(c, "versioni", v["versione_id"])["brano_id"])
        if b["progetto_id"] != progetto_id:
            raise ErroreSchema([{"campo": f"brani[{i}].versione_id", "errore": "la versione è di un altro progetto"}])


# ------------------------------------------------------------------------------ sorgenti
def sorgente_da_disco(progetto_id: int, percorso: str) -> dict:
    """Registra un file di /sorgenti e mette in coda `analizza_sorgente`, che prima lo copia."""
    p = percorsi.sorgente_disco(percorso)
    adesso = time.time()
    with transazione() as c:
        _viva(c, "progetti", progetto_id)
        sid = c.execute(
            "INSERT INTO sorgenti (progetto_id, nome, tipo, origine, percorso_origine, byte, stato, creato, aggiornato)"
            " VALUES (?,?,?,'disco',?,?,'da_copiare',?,?)",
            (progetto_id, percorsi.nome_pulito(p.name) or "senza nome", percorsi.tipo_file(p.name), percorso, p.stat().st_size,
             adesso, adesso)).lastrowid
        c.execute("UPDATE sorgenti SET file=? WHERE id=?",
                  (percorsi.relativo(percorsi.file_originale(progetto_id, sid, p.name)), sid))
        lavoro_accoda("analizza_sorgente", {"sorgente_id": sid})
        return sorgente(sid)


def sorgente_copiata(sorgente_id: int, byte: int) -> bool:
    """L'operaio ha finito la copia da /sorgenti."""
    with transazione() as c:
        return c.execute("UPDATE sorgenti SET stato='da_analizzare', byte=?, aggiornato=? WHERE id=? AND stato='da_copiare'",
                         (byte, time.time(), sorgente_id)).rowcount == 1


def sorgente_analizzata(sorgente_id: int, info: Mapping[str, Any], analisi: Mapping[str, Any]) -> bool:
    """`info`: durata_s, canali, freq, codec (del file originale). `analisi`: vedi INTERFACCE.md."""
    with transazione() as c:
        return c.execute(
            "UPDATE sorgenti SET stato='pronta', errore=NULL, durata_s=?, canali=?, freq=?, codec=?, analisi=?, aggiornato=?"
            " WHERE id=? AND stato!='da_copiare'",
            (info["durata_s"], info["canali"], info["freq"], info["codec"], _j(analisi), time.time(), sorgente_id)).rowcount == 1


def sorgenti(progetto_id: int) -> list[dict]:
    with _leggi() as c:
        _viva(c, "progetti", progetto_id)
        return [_riga(r) for r in c.execute("SELECT * FROM sorgenti WHERE progetto_id=? AND cestino_id IS NULL ORDER BY id",
                                            (progetto_id,))]


def sorgente(sorgente_id: int) -> dict:
    with _leggi() as c:
        return _riga(_viva(c, "sorgenti", sorgente_id))


def proposte(sorgente_id: int) -> dict | None:
    """Il risultato dell'ultimo `trova_brani` riuscito su questa sorgente (formato in INTERFACCE.md)."""
    with _leggi() as c:
        _viva(c, "sorgenti", sorgente_id)
        r = c.execute("SELECT risultato FROM lavori WHERE tipo='trova_brani' AND sorgente_id=? AND stato='fatto' ORDER BY id DESC LIMIT 1",
                      (sorgente_id,)).fetchone()
    return None if r is None or r[0] is None else json.loads(r[0])


def sorgente_file(sorgente_id: int, lavoro: bool = True) -> Path:
    """Il WAV di lavoro (o l'originale copiato), se c'è. Il percorso non esce mai dalle API."""
    with _leggi() as c:
        r = _viva(c, "sorgenti", sorgente_id)
    if lavoro and r["stato"] != "pronta":
        raise Conflitto("la sorgente non è ancora pronta")
    rel = percorsi.relativo(percorsi.file_lavoro(r["progetto_id"], r["id"])) if lavoro else r["file"]
    return percorsi.audio(rel)


def sorgenti_dai_canali(sorgente_id: int, file: Iterable[tuple[Path, str]]) -> list[dict]:
    """I canali di una registrazione diventano registrazioni nuove dello stesso progetto, ognuna con la sua analisi in coda."""
    adesso, nuove = time.time(), []
    with transazione() as c:
        m = _viva(c, "sorgenti", sorgente_id)
        base = m["nome"].rsplit(".", 1)[0] or m["nome"]
        for f, canale in file:
            nome = percorsi.nome_pulito(f"{base[:90]}, {canale}.wav")
            sid = c.execute(
                "INSERT INTO sorgenti (progetto_id, nome, tipo, origine, byte, stato, creato, aggiornato) VALUES (?,?,'audio','caricata',?,'da_analizzare',?,?)",
                (m["progetto_id"], nome, f.stat().st_size, adesso, adesso)).lastrowid
            dest = percorsi.file_originale(m["progetto_id"], sid, "canale.wav")
            c.execute("UPDATE sorgenti SET file=? WHERE id=?", (percorsi.relativo(dest), sid))
            _sposta(f, dest)
            lavoro_accoda("analizza_sorgente", {"sorgente_id": sid})
            nuove.append(sorgente(sid))
    return nuove


def convertito(lavoro_id: int, file: Path) -> None:
    """Mette al suo posto il file di una conversione o di un disco."""
    with transazione():
        _sposta(file, percorsi.cartella_convertiti(lavoro_id) / file.name)


def convertito_file(lavoro_id: int) -> tuple[Path, str]:
    """(file, nome per chi scarica)."""
    r = lavoro(lavoro_id)
    if r["tipo"] not in ("converti", "disco") or r["stato"] != "fatto":
        raise NonTrovato("questo file non c'è")
    trovati = [f for f in percorsi.cartella_convertiti(lavoro_id).glob("*") if f.is_file()]
    if not trovati:
        raise NonTrovato(f"il file non c'è più: i file pronti si tengono {GIORNI_CONVERTITI} giorni")
    return trovati[0], r["risultato"]["nome"]


def convertiti_scaduti(giorni: float | None = None) -> int:
    """Toglie i file convertiti vecchi: si rifanno quando si vuole. Torna quanti."""
    radice, limite, n = percorsi.AUDIO / "_convertiti", time.time() - (GIORNI_CONVERTITI if giorni is None else giorni) * 86400, 0
    for d in radice.iterdir() if radice.is_dir() else ():
        if d.name[1:].isdigit() and d.stat().st_mtime < limite:
            percorsi.togli_cartella(d)
            n += 1
    return n


def sorgente_modifica(sorgente_id: int, cambi: Mapping[str, Any]) -> dict:
    """Campi: nome, riferimento."""
    _cambia("sorgenti", sorgente_id, cambi, {"nome": _nome, "riferimento": _si_no("riferimento")})
    return sorgente(sorgente_id)


# ------------------------------------------------------------------------------ caricamenti a pezzi
def caricamento_apri(progetto_id: int, nome: str, totale: int, impronta: str = "") -> dict:
    """Apre un caricamento, o ritrova quello interrotto dello STESSO file: `ricevuti` dice da dove riprendere.
    Nome e dimensione non bastano (una traccia riesportata li ha uguali): decide l'impronta calcolata dal browser."""
    if not isinstance(impronta, str) or not re.fullmatch(r"(?:[0-9a-f]{64})?", impronta):
        raise ErroreUtente("l'impronta del file non è valida")
    pulito = _nome(nome)
    if percorsi.tipo_file(pulito) is None:
        raise ErroreUtente("non è un file audio o video conosciuto")
    if isinstance(totale, bool) or not isinstance(totale, int) or not 1 <= totale <= percorsi.BYTE_MAX_SORGENTE:
        raise ErroreUtente("il file deve essere fra 1 byte e 4 GB")
    adesso = time.time()
    with transazione() as c:
        _viva(c, "progetti", progetto_id)
        r = c.execute("SELECT * FROM caricamenti WHERE progetto_id=? AND nome=? AND totale=? AND impronta=? AND stato='aperto' ORDER BY id DESC",
                      (progetto_id, pulito, totale, impronta)).fetchone()
        if r is None:
            uid = c.execute("INSERT INTO caricamenti (progetto_id, nome, totale, impronta, creato, aggiornato) VALUES (?,?,?,?,?,?)",
                            (progetto_id, pulito, totale, impronta, adesso, adesso)).lastrowid
            r = c.execute("SELECT * FROM caricamenti WHERE id=?", (uid,)).fetchone()
        return _riga(r)


def caricamento(caricamento_id: int) -> dict:
    with _leggi() as c:
        r = c.execute("SELECT * FROM caricamenti WHERE id=?", (id_valido(caricamento_id),)).fetchone()
    if r is None:
        raise NonTrovato("il caricamento non c'è")
    return _riga(r)


def caricamento_avanza(caricamento_id: int, da: int, a: int) -> bool:
    """I byte da..a sono scritti e su disco. Falso se intanto lo stato è cambiato (due invii insieme)."""
    with transazione() as c:
        return c.execute("UPDATE caricamenti SET ricevuti=?, aggiornato=? WHERE id=? AND stato='aperto' AND ricevuti=? AND ?>? AND ?<=totale",
                         (a, time.time(), caricamento_id, da, a, da, a)).rowcount == 1


def caricamento_finisci(caricamento_id: int) -> dict:
    """Tutti i byte ci sono: nasce la sorgente (il file si sposta) e parte la sua analisi. Torna la sorgente."""
    adesso = time.time()
    with transazione() as c:
        r = c.execute("SELECT * FROM caricamenti WHERE id=?", (id_valido(caricamento_id),)).fetchone()
        if r is None:
            raise NonTrovato("il caricamento non c'è")
        parte = percorsi.file_caricamento(r["id"])
        if r["stato"] != "aperto" or r["ricevuti"] != r["totale"] or not parte.is_file() or parte.stat().st_size != r["totale"]:
            raise Conflitto("il caricamento non è completo")
        _viva(c, "progetti", r["progetto_id"])
        sid = c.execute(
            "INSERT INTO sorgenti (progetto_id, nome, tipo, origine, byte, stato, creato, aggiornato) VALUES (?,?,?,'caricata',?,'da_analizzare',?,?)",
            (r["progetto_id"], r["nome"], percorsi.tipo_file(r["nome"]), r["totale"], adesso, adesso)).lastrowid
        dest = percorsi.file_originale(r["progetto_id"], sid, r["nome"])
        c.execute("UPDATE sorgenti SET file=? WHERE id=?", (percorsi.relativo(dest), sid))
        c.execute("UPDATE caricamenti SET stato='finito', sorgente_id=?, aggiornato=? WHERE id=?", (sid, adesso, r["id"]))
        lavoro_accoda("analizza_sorgente", {"sorgente_id": sid})
        _sposta(parte, dest)
        return sorgente(sid)


def caricamento_annulla(caricamento_id: int) -> bool:
    with transazione() as c:
        fatto = c.execute("UPDATE caricamenti SET stato='annullato', aggiornato=? WHERE id=? AND stato='aperto'",
                          (time.time(), id_valido(caricamento_id))).rowcount == 1
    if fatto:
        percorsi.file_caricamento(caricamento_id).unlink(missing_ok=True)
    return fatto


def caricamenti_scaduti(ore: float = 72) -> int:
    """Pulizia, all'avvio del pannello e ogni tanto: gli invii fermi da troppo si annullano, e i pezzi di file che non
    appartengono più a nessun invio aperto si tolgono. Torna quanti."""
    # prima i file, poi l'archivio: un pezzo appena nato ha già la sua riga
    pezzi = {int(f.stem[1:]): f for f in (percorsi.AUDIO / "_caricamenti").glob("u*.parte") if f.stem[1:].isdigit()}
    with _leggi() as c:
        vecchi = [r["id"] for r in c.execute("SELECT id FROM caricamenti WHERE stato='aperto' AND aggiornato<?", (time.time() - ore * 3600,))]
        aperti = {r["id"] for r in c.execute("SELECT id FROM caricamenti WHERE stato='aperto'")}
    orfani = [f for i, f in pezzi.items() if i not in aperti]
    for f in orfani:
        f.unlink(missing_ok=True)
    return len(orfani) + sum(caricamento_annulla(i) for i in vecchi)


def caricamenti_aperti() -> list[dict]:
    """Gli invii a metà dei progetti vivi, dal più recente."""
    with _leggi() as c:
        return [_riga(r) for r in c.execute(
            "SELECT u.*, p.nome AS progetto FROM caricamenti u JOIN progetti p ON p.id=u.progetto_id"
            " WHERE u.stato='aperto' AND p.cestino_id IS NULL ORDER BY u.id DESC")]


# ------------------------------------------------------------------------------ brani
def brano_crea(progetto_id: int, nome: str, ritagli: list[dict], allinea: bool = True) -> dict:
    """Crea il brano «in preparazione» e mette in coda `crea_brano`. `ritagli`: vedi schema.LAVORI."""
    pulito, adesso = _nome(nome), time.time()
    with transazione() as c:
        _viva(c, "progetti", progetto_id)
        bid = c.execute("INSERT INTO brani (progetto_id, nome, stato, creato, aggiornato) VALUES (?,?,'in_preparazione',?,?)",
                        (progetto_id, pulito, adesso, adesso)).lastrowid
        lav = lavoro_accoda("crea_brano", {"brano_id": bid, "ritagli": ritagli, "allinea": allinea})
        c.execute("UPDATE brani SET ritagli=? WHERE id=?", (_j(lav["parametri"]["ritagli"]), bid))
        return brano(bid)


def brano_pronto(brano_id: int, tracce_nuove: Iterable[TracciaNuova], durata_s: float, allineamento: dict | None = None) -> list[dict]:
    """Fine di `crea_brano`: registra le tracce, segna il brano pronto e crea la versione di partenza
    «Così com'è» (tutto spento). Tutto o niente. Torna le tracce."""
    with transazione() as c:
        if c.execute("UPDATE brani SET stato='pronto', errore=NULL, durata_s=?, allineamento=?, aggiornato=? WHERE id=? AND stato='in_preparazione'",
                     (durata_s, None if allineamento is None else _j(allineamento), time.time(), brano_id)).rowcount != 1:
            raise Conflitto("il brano non è in preparazione")
        fatte = tracce_aggiungi(brano_id, tracce_nuove)
        versione_crea(brano_id, schema.predefiniti({t["id"]: t["ruolo"] for t in fatte}), "Così com'è")
        return fatte


def brani(progetto_id: int) -> list[dict]:
    with _leggi() as c:
        _viva(c, "progetti", progetto_id)
        return [_riga(r) for r in c.execute(
            "SELECT b.*, (SELECT COUNT(*) FROM tracce t WHERE t.brano_id=b.id AND t.cestino_id IS NULL) AS n_tracce,"
            " (SELECT COUNT(*) FROM versioni v WHERE v.brano_id=b.id AND v.cestino_id IS NULL) AS n_versioni"
            " FROM brani b WHERE b.progetto_id=? AND b.cestino_id IS NULL ORDER BY b.id", (progetto_id,))]


def brano(brano_id: int) -> dict:
    """Con `tracce` in ordine."""
    with _leggi() as c:
        b = _riga(_viva(c, "brani", brano_id))
        b["tracce"] = tracce(brano_id)
        return b


def brano_modifica(brano_id: int, cambi: Mapping[str, Any]) -> dict:
    """Campi: nome, nota."""
    _cambia("brani", brano_id, cambi, {"nome": _nome, "nota": _nota})
    return brano(brano_id)


# ------------------------------------------------------------------------------ tracce
def tracce_aggiungi(brano_id: int, nuove: Iterable[TracciaNuova]) -> list[dict]:
    """Registra tracce già scritte e sposta i file (WAV e .picchi) al loro posto. Tutto o niente."""
    from .onda import info_wav
    fatte = []
    with transazione() as c:
        b = _viva(c, "brani", brano_id)
        ci_sono, ordine = c.execute("SELECT COUNT(*), COALESCE(MAX(ordine), 0) FROM tracce WHERE brano_id=? AND cestino_id IS NULL",
                                    (brano_id,)).fetchone()
        for n in nuove:
            ci_sono, ordine = ci_sono + 1, ordine + 1
            if ci_sono > schema.TRACCE_MAX:
                raise Conflitto(f"un brano può avere al massimo {schema.TRACCE_MAX} tracce")
            if n["origine"] not in ORIGINI_TRACCIA:
                raise ValueError("origine della traccia sconosciuta")
            i = info_wav(n["file"])
            if i.freq != schema.FREQ_LAVORO or not i.decimale or i.canali not in (1, 2):
                raise ValueError("la traccia deve essere WAV float a 48 kHz, mono o stereo")
            tid = c.execute(
                "INSERT INTO tracce (brano_id, nome, ruolo, ordine, origine, madre_id, sorgente_id, durata_s, canali, dettagli, creato)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (brano_id, _nome(n["nome"]), _ruolo(n["ruolo"]), ordine, n["origine"], n.get("madre_id"), n.get("sorgente_id"),
                 i.durata_s, i.canali, None if n.get("dettagli") is None else _j(n["dettagli"]), time.time())).lastrowid
            dest = percorsi.file_traccia(b["progetto_id"], brano_id, tid)
            _sposta(percorsi.file_picchi(n["file"]), percorsi.file_picchi(dest))
            _sposta(n["file"], dest)
            c.execute("UPDATE tracce SET file=? WHERE id=?", (percorsi.relativo(dest), tid))
            fatte.append(traccia(tid))
    return fatte


def tracce(brano_id: int) -> list[dict]:
    with _leggi() as c:
        return [_riga(r) for r in c.execute("SELECT * FROM tracce WHERE brano_id=? AND cestino_id IS NULL ORDER BY ordine, id",
                                            (id_valido(brano_id),))]


def ruoli(brano_id: int) -> dict[int, str]:
    """{traccia_id: ruolo}: quello che chiedono le funzioni di `schema`."""
    return {t["id"]: t["ruolo"] for t in tracce(brano_id)}


def traccia(traccia_id: int) -> dict:
    with _leggi() as c:
        return _riga(_viva(c, "tracce", traccia_id))


def traccia_file(traccia_id: int) -> Path:
    with _leggi() as c:
        r = _viva(c, "tracce", traccia_id)
    return percorsi.audio(r["file"])


def traccia_modifica(traccia_id: int, cambi: Mapping[str, Any]) -> dict:
    """Campi: nome, ruolo, ordine."""
    def ordine(v: Any) -> int:
        if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10000:
            raise ErroreSchema([{"campo": "ordine", "errore": "serve un numero intero fra 0 e 10000"}])
        return v
    _cambia("tracce", traccia_id, cambi, {"nome": _nome, "ruolo": _ruolo, "ordine": ordine}, tocca=False)
    return traccia(traccia_id)


# ------------------------------------------------------------------------------ versioni
def versione_crea(brano_id: int, parametri: Mapping[str, Any], nome: str, origine: str = "manuale", padre_id: int | None = None,
                  motivi: list[dict] | None = None, stile: str | None = None, lavoro_id: int | None = None, nota: str = "") -> dict:
    """Convalida i parametri contro le tracce del brano e salva una versione nuova. Le vecchie non cambiano mai."""
    if origine not in ORIGINI_VERSIONE:
        raise ErroreSchema([{"campo": "origine", "errore": "origine sconosciuta"}])
    with transazione() as c:
        if _viva(c, "brani", brano_id)["stato"] != "pronto":
            raise Conflitto("il brano non è ancora pronto")
        if padre_id is not None and _viva(c, "versioni", padre_id)["brano_id"] != brano_id:
            raise ErroreSchema([{"campo": "padre_id", "errore": "la versione di partenza è di un altro brano"}])
        noti = ruoli(brano_id)
        if padre_id is not None and isinstance(parametri, Mapping) and isinstance(parametri.get("tracce"), Mapping):
            # chi salva una modifica può non sapere di tracce appena nate: entrano mute, o raddoppierebbero il suono
            nate = {str(t): {**schema.predefiniti_traccia(r), "mute": True} for t, r in noti.items() if str(t) not in {str(k) for k in parametri["tracce"]}}
            parametri = {**parametri, "tracce": {**parametri["tracce"], **nate}}
        puliti = schema.valida(parametri, noti)
        rif = puliti["master"]["abbina"]
        if rif["attivo"]:
            _riferimento(c, rif["riferimento_id"], "master.abbina.riferimento_id")
        vid = c.execute(
            "INSERT INTO versioni (brano_id, padre_id, nome, nota, origine, stile, parametri, motivi, lavoro_id, creato) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (brano_id, padre_id, _nome(nome), _nota(nota), origine, stile, _j(puliti), _j(motivi or []), lavoro_id, time.time())).lastrowid
        c.execute("UPDATE brani SET aggiornato=? WHERE id=?", (time.time(), brano_id))
        return versione(vid)


def _riferimento(c: sqlite3.Connection, sorgente_id: int, campo: str) -> None:
    r = c.execute("SELECT 1 FROM sorgenti WHERE id=? AND cestino_id IS NULL AND riferimento=1 AND stato='pronta'", (sorgente_id,)).fetchone()
    if r is None:
        raise ErroreSchema([{"campo": campo, "errore": "il riferimento non c'è più o non è pronto"}])


def versioni(brano_id: int) -> list[dict]:
    """Dalla più vecchia, SENZA parametri e motivi (pesano): `n_motivi` e `rese` sì."""
    with _leggi() as c:
        _viva(c, "brani", brano_id)
        fuori = [_riga(r) for r in c.execute(
            "SELECT id, brano_id, padre_id, nome, nota, origine, stile, preferita, lavoro_id, creato, json_array_length(motivi) AS n_motivi"
            " FROM versioni WHERE brano_id=? AND cestino_id IS NULL ORDER BY id", (brano_id,))]
        for v in fuori:
            v["rese"] = rese(v["id"])
        return fuori


def versione(versione_id: int) -> dict:
    """Completa. `parametri` è già adattato alle tracce di adesso (schema.riallinea): le tracce nate dopo sono mute."""
    with _leggi() as c:
        v = _riga(_viva(c, "versioni", versione_id))
        v["parametri"] = schema.riallinea(v["parametri"], ruoli(v["brano_id"]))
        v["rese"] = rese(versione_id)
        return v


def versione_modifica(versione_id: int, cambi: Mapping[str, Any]) -> dict:
    """Campi: nome, nota, preferita. La preferita è una sola per brano."""
    with transazione() as c:
        _cambia("versioni", versione_id, cambi, {"nome": _nome, "nota": _nota, "preferita": _si_no("preferita")}, tocca=False)
        if cambi.get("preferita") is True:
            c.execute("UPDATE versioni SET preferita=0 WHERE id!=? AND brano_id=(SELECT brano_id FROM versioni WHERE id=?)",
                      (versione_id, versione_id))
        return versione(versione_id)


# ------------------------------------------------------------------------------ rese
def resa_aggiungi(versione_id: int, file: Path, formato: str, durata_s: float, misure: Mapping[str, Any], ascolto: bool) -> dict:
    """Registra un file prodotto e lo sposta al suo posto. `ascolto` = nasce da «rendi» (si ascolta nel Confronto);
    falso = esportazione da scaricare. Una resa da ascoltare sostituisce la precedente della stessa versione
    (che va nel cestino)."""
    if formato not in schema.FORMATI:
        raise ValueError("formato sconosciuto")
    est = {"wav16": "wav", "wav24": "wav", "cd": "wav", "flac": "flac", "mp3": "mp3", "tracce_zip": "zip"}[formato]
    with transazione() as c:
        v = _viva(c, "versioni", versione_id)
        b = _viva(c, "brani", v["brano_id"])
        if ascolto:
            for r in c.execute("SELECT id FROM rese WHERE versione_id=? AND ascolto=1 AND cestino_id IS NULL", (versione_id,)).fetchall():
                cestina("resa", r["id"], _dal_lavoro=True)
        rid = c.execute("INSERT INTO rese (versione_id, brano_id, formato, ascolto, byte, durata_s, misure, creato) VALUES (?,?,?,?,?,?,?,?)",
                        (versione_id, b["id"], formato, int(ascolto), file.stat().st_size, durata_s, _j(misure), time.time())).lastrowid
        dest = percorsi.file_resa(b["progetto_id"], b["id"], rid, est)
        c.execute("UPDATE rese SET file=? WHERE id=?", (percorsi.relativo(dest), rid))
        _sposta(file, dest)
        return resa(rid)


def rese(versione_id: int) -> list[dict]:
    with _leggi() as c:
        return [_riga(r) for r in c.execute("SELECT * FROM rese WHERE versione_id=? AND cestino_id IS NULL ORDER BY id DESC", (versione_id,))]


def resa(resa_id: int) -> dict:
    with _leggi() as c:
        return _riga(_viva(c, "rese", resa_id))


def resa_file(resa_id: int) -> tuple[Path, str]:
    """(file, nome per chi scarica: «Brano - Versione.wav»)."""
    with _leggi() as c:
        r = _viva(c, "rese", resa_id)
        n = c.execute("SELECT b.nome AS b, v.nome AS v FROM versioni v JOIN brani b ON b.id=v.brano_id WHERE v.id=?", (r["versione_id"],)).fetchone()
    return percorsi.audio(r["file"]), percorsi.nome_file(f"{n['b']} - {n['v']}", percorsi.estensione(r["file"]))


# ------------------------------------------------------------------------------ lavori: chi chiede
def lavoro_accoda(tipo: str, parametri: Mapping[str, Any]) -> dict:
    """Convalida, controlla che gli oggetti ci siano e mette in coda. Lo stesso lavoro già aperto non si raddoppia."""
    p = schema.valida_lavoro(tipo, parametri)
    with transazione() as c:
        dove = _contesto(c, tipo, p)
        testo = json.dumps(p, sort_keys=True, ensure_ascii=False)
        r = c.execute("SELECT id FROM lavori WHERE tipo=? AND parametri=? AND annulla=0 AND stato IN ('in_coda','in_corso','in_attesa')",
                      (tipo, testo)).fetchone()
        if r:
            return lavoro(r["id"])
        if c.execute("SELECT COUNT(*) FROM lavori WHERE stato IN ('in_coda','in_corso','in_attesa')").fetchone()[0] >= TETTO_CODA:
            raise Conflitto("la coda dei lavori è piena")
        lid = c.execute("INSERT INTO lavori (tipo, parametri, progetto_id, brano_id, sorgente_id, creato) VALUES (?,?,?,?,?,?)",
                        (tipo, testo, dove.get("progetto_id"), dove.get("brano_id"), dove.get("sorgente_id"), time.time())).lastrowid
        return lavoro(lid)


def _contesto(c: sqlite3.Connection, tipo: str, p: dict) -> dict[str, int]:
    """Esistono gli oggetti del lavoro? A quale progetto e brano appartiene?"""
    def pronto(brano_id: int) -> dict[str, int]:
        b = _viva(c, "brani", brano_id)
        if b["stato"] != "pronto":
            raise Conflitto("il brano non è ancora pronto")
        return {"progetto_id": b["progetto_id"], "brano_id": b["id"]}

    if tipo in ("analizza_sorgente", "trova_brani", "dividi_canali", "converti"):
        s = _viva(c, "sorgenti", p["sorgente_id"])
        if tipo != "analizza_sorgente" and s["stato"] != "pronta":
            raise Conflitto("la sorgente non è ancora pronta")
        return {"progetto_id": s["progetto_id"], "sorgente_id": s["id"]}
    if tipo == "crea_brano":
        b = _viva(c, "brani", p["brano_id"])
        if b["stato"] != "in_preparazione":
            raise Conflitto("il brano è già stato creato")
        for i, r in enumerate(p["ritagli"]):
            s = _viva(c, "sorgenti", r["sorgente_id"])
            if s["progetto_id"] != b["progetto_id"]:
                raise ErroreSchema([{"campo": f"ritagli[{i}].sorgente_id", "errore": "la sorgente è di un altro progetto"}])
            if s["stato"] != "pronta":
                raise Conflitto(f"la sorgente «{s['nome']}» non è ancora pronta")
            fine = s["durata_s"] if r["a"] is None else min(r["a"], s["durata_s"])
            if r["da"] >= s["durata_s"]:
                raise ErroreSchema([{"campo": "", "errore": f"l'inizio scelto è oltre la fine di «{s['nome']}»"}])
            if fine - r["da"] < 1:
                raise ErroreSchema([{"campo": "", "errore": f"il tratto di «{s['nome']}» dura meno di un secondo: troppo corto per farne un brano"}])
            if fine - r["da"] > schema.DURATA_MAX_BRANO_S:
                raise ErroreSchema([{"campo": f"ritagli[{i}].a", "errore": "un brano dura al massimo 24 ore: scegli un tratto"}])
        return {"progetto_id": b["progetto_id"], "brano_id": b["id"]}
    if tipo == "dividi_stereo" and _viva(c, "tracce", p["traccia_id"])["canali"] != 2:
        raise Conflitto("la traccia è mono: non c'è niente da dividere")
    if tipo in ("separa", "pulisci", "dividi_stereo"):
        return pronto(_viva(c, "tracce", p["traccia_id"])["brano_id"])
    if tipo == "sottrai":
        uno, due = (_viva(c, "tracce", p[k])["brano_id"] for k in ("completo_id", "strumentale_id"))
        if uno != due:
            raise ErroreSchema([{"campo": "strumentale_id", "errore": "le due tracce devono essere dello stesso brano"}])
        return pronto(uno)
    if tipo == "automix":
        if p["riferimento_id"] is not None:
            _riferimento(c, p["riferimento_id"], "riferimento_id")
        dove = pronto(p["brano_id"])
        if not ruoli(p["brano_id"]):
            raise Conflitto("il brano non ha tracce")
        return dove
    if tipo == "disco":
        _viva(c, "progetti", p["progetto_id"])
        _del_progetto(c, p["progetto_id"], p["brani"])
        return {"progetto_id": p["progetto_id"]}
    return pronto(_viva(c, "versioni", p["versione_id"])["brano_id"])


def lavoro(lavoro_id: int) -> dict:
    with _leggi() as c:
        r = c.execute("SELECT * FROM lavori WHERE id=?", (id_valido(lavoro_id),)).fetchone()
    if r is None:
        raise NonTrovato("il lavoro non c'è")
    return _riga(r)


def lavori(progetto_id: int | None = None, brano_id: int | None = None, aperti: bool = False, limite: int = 100, tipo: str | None = None) -> list[dict]:
    """Dal più recente."""
    dove, valori = ["1=1"], []
    if tipo is not None:
        dove.append("tipo=?")
        valori.append(tipo)
    for campo, v in (("progetto_id", progetto_id), ("brano_id", brano_id)):
        if v is not None:
            dove.append(f"{campo}=?")
            valori.append(id_valido(v))
    if aperti:
        dove.append("stato IN ('in_coda','in_corso','in_attesa')")
    with _leggi() as c:
        return [_riga(r) for r in c.execute(f"SELECT * FROM lavori WHERE {' AND '.join(dove)} ORDER BY id DESC LIMIT ?",
                                            (*valori, max(1, min(LAVORI_TENUTI, int(limite)))))]


def lavori_dopo(rev: int) -> tuple[int, list[dict]]:
    """Per il flusso degli eventi: i lavori cambiati dopo `rev`, e il `rev` nuovo da ricordare. rev=-1: solo il punto d'inizio."""
    with _leggi() as c:
        if rev < 0:
            return int(c.execute("SELECT valore FROM stato WHERE chiave='rev'").fetchone()[0]), []
        righe = [_riga(r) for r in c.execute("SELECT * FROM lavori WHERE rev>? ORDER BY rev LIMIT 200", (rev,))]
    return (righe[-1]["rev"] if righe else rev), righe


def lavoro_annulla(lavoro_id: int) -> dict:
    """In coda: annullato subito. In corso o in attesa: si chiede all'operaio (campo `annulla`), che si ferma al prossimo passo."""
    with transazione() as c:
        lav = lavoro(lavoro_id)
        if c.execute("UPDATE lavori SET stato='annullato', messaggio='annullato', finito=? WHERE id=? AND stato='in_coda'",
                     (time.time(), lavoro_id)).rowcount == 1:
            _dopo_fine(c, lav, "annullato", "annullato")
        elif c.execute("UPDATE lavori SET annulla=1 WHERE id=? AND stato IN ('in_corso','in_attesa')", (lavoro_id,)).rowcount != 1:
            raise Conflitto("il lavoro è già finito")
        return lavoro(lavoro_id)


def lavoro_parti(lavoro_id: int) -> dict:
    """«Parti comunque»: chi aspetta memoria libera smette di aspettare."""
    with transazione() as c:
        lavoro(lavoro_id)
        if c.execute("UPDATE lavori SET forza=1 WHERE id=? AND stato='in_attesa'", (lavoro_id,)).rowcount != 1:
            raise Conflitto("il lavoro non sta aspettando")
        return lavoro(lavoro_id)


# ------------------------------------------------------------------------------ lavori: l'operaio
def lavoro_prendi(tipi: tuple[str, ...] | None = None) -> dict | None:
    """Il più vecchio in coda, preso in modo atomico: due operai non prendono mai lo stesso."""
    filtro = "" if tipi is None else f" AND tipo IN ({','.join('?' * len(tipi))})"
    with _leggi() as c:        # quasi sempre la coda è vuota: non si blocca chi scrive per guardare
        if c.execute(f"SELECT 1 FROM lavori WHERE stato='in_coda'{filtro} LIMIT 1", tipi or ()).fetchone() is None:
            return None
    with transazione() as c:
        r = c.execute(f"SELECT id FROM lavori WHERE stato='in_coda'{filtro} ORDER BY id LIMIT 1", tipi or ()).fetchone()
        if r is None or c.execute(
                "UPDATE lavori SET stato='in_corso', iniziato=?, tentativi=tentativi+1, progresso=0, messaggio='' WHERE id=? AND stato='in_coda'",
                (time.time(), r["id"])).rowcount != 1:
            return None
        return lavoro(r["id"])


def lavoro_progresso(lavoro_id: int, progresso: float, messaggio: str | None = None) -> bool:
    """Falso = fermarsi (annullato dall'utente, o non è più nostro)."""
    with transazione() as c:
        return c.execute("UPDATE lavori SET progresso=?, messaggio=COALESCE(?, messaggio) WHERE id=? AND stato IN ('in_corso','in_attesa') AND annulla=0",
                         (min(1.0, max(0.0, progresso)), None if messaggio is None else messaggio[:300], lavoro_id)).rowcount == 1


def lavoro_aspetta(lavoro_id: int, messaggio: str) -> bool:
    """in_corso -> in_attesa («aspetto memoria libera: ...»)."""
    with transazione() as c:
        return c.execute("UPDATE lavori SET stato='in_attesa', messaggio=? WHERE id=? AND stato='in_corso'", (messaggio[:300], lavoro_id)).rowcount == 1


def lavoro_riparte(lavoro_id: int) -> bool:
    """in_attesa -> in_corso."""
    with transazione() as c:
        return c.execute("UPDATE lavori SET stato='in_corso', messaggio='' WHERE id=? AND stato='in_attesa'", (lavoro_id,)).rowcount == 1


def lavoro_chiudi(lavoro_id: int, stato: str, risultato: Mapping[str, Any] | None = None, errore: str | None = None) -> bool:
    """Stato finale: fatto (con `risultato`), errore (col testo per l'utente), annullato. Falso se era già chiuso."""
    if stato not in CHIUSI:
        raise ValueError("stato finale sconosciuto")
    with transazione() as c:
        if c.execute("UPDATE lavori SET stato=?, risultato=?, errore=?, finito=?, progresso=CASE WHEN ?='fatto' THEN 1 ELSE progresso END,"
                     " messaggio=CASE WHEN ?='annullato' THEN 'annullato' ELSE messaggio END WHERE id=? AND stato IN ('in_corso','in_attesa')",
                     (stato, None if risultato is None else _j(risultato), None if errore is None else errore[:500], time.time(),
                      stato, stato, lavoro_id)).rowcount != 1:
            return False
        _dopo_fine(c, lavoro(lavoro_id), stato, errore or "")
        return True


def _dopo_fine(c: sqlite3.Connection, lav: dict, stato: str, errore: str) -> None:
    """Un lavoro finito male non lascia appesi il brano o la sorgente che lo aspettavano."""
    if stato == "fatto":
        return
    testo = "preparazione annullata" if stato == "annullato" else errore or "qualcosa è andato storto"
    if lav["tipo"] == "crea_brano":
        c.execute("UPDATE brani SET stato='errore', errore=?, aggiornato=? WHERE id=? AND stato='in_preparazione'",
                  (testo[:500], time.time(), lav["brano_id"]))
    elif lav["tipo"] == "analizza_sorgente":
        c.execute("UPDATE sorgenti SET errore=?, stato=CASE WHEN stato='da_analizzare' THEN 'errore' ELSE stato END, aggiornato=?"
                  " WHERE id=? AND stato!='pronta'", (testo[:500], time.time(), lav["sorgente_id"]))


def lavori_recupera() -> dict[str, int]:
    """All'avvio dell'operaio (uno solo): i lavori rimasti a metà tornano in coda, o in errore se era già la
    seconda volta. Toglie le cartelle d'appoggio e i lavori finiti più vecchi."""
    conti = {"in_coda": 0, "errore": 0, "annullato": 0}
    with transazione() as c:
        for r in c.execute("SELECT id, annulla, tentativi FROM lavori WHERE stato IN ('in_corso','in_attesa')").fetchall():
            if r["annulla"]:
                lavoro_chiudi(r["id"], "annullato")
                conti["annullato"] += 1
            elif r["tentativi"] >= TENTATIVI_MAX:
                lavoro_chiudi(r["id"], "errore", errore="si è interrotto due volte (memoria finita o programma riavviato)")
                conti["errore"] += 1
            else:
                c.execute("UPDATE lavori SET stato='in_coda', progresso=0, forza=0, messaggio='ripreso dopo un riavvio' WHERE id=? AND stato IN ('in_corso','in_attesa')",
                          (r["id"],))
                conti["in_coda"] += 1
        # restano anche le proposte di taglio di ogni registrazione e i file convertiti ancora da scaricare: vivono solo qui
        c.execute("DELETE FROM lavori WHERE stato IN ('fatto','errore','annullato') AND id NOT IN (SELECT id FROM lavori ORDER BY id DESC LIMIT ?)"
                  " AND id NOT IN (SELECT MAX(id) FROM lavori WHERE tipo='trova_brani' AND stato='fatto' AND sorgente_id IN (SELECT id FROM sorgenti) GROUP BY sorgente_id)"
                  " AND NOT (tipo IN ('converti','disco') AND stato='fatto' AND COALESCE(finito, 0) > ?)", (LAVORI_TENUTI, time.time() - GIORNI_CONVERTITI * 86400))
    appoggio = percorsi.AUDIO / "_lavori"
    for p in appoggio.iterdir() if appoggio.is_dir() else ():
        if p.is_dir() and p.name[:1] == "l" and p.name[1:].isdigit():
            percorsi.togli_cartella(p)
    return conti


def battito(nome: str) -> None:
    """Da chiamare ogni ~15 s da un filo a parte: dice che il processo è vivo anche durante un lavoro lungo."""
    with transazione() as c:
        c.execute("INSERT INTO stato VALUES (?,?) ON CONFLICT(chiave) DO UPDATE SET valore=excluded.valore", (f"battito_{nome}", time.time()))


def battito_eta(nome: str) -> float | None:
    """Secondi dall'ultimo battito, None se mai."""
    with _leggi() as c:
        r = c.execute("SELECT valore FROM stato WHERE chiave=?", (f"battito_{nome}",)).fetchone()
    return None if r is None else max(0.0, time.time() - r[0])


# ------------------------------------------------------------------------------ gusto (i calcoli stanno in comune/gusto.py)
def gusto_scrivi(versione_id: int, scarti: Mapping[tuple[str, str], float]) -> None:
    """Gli scarti {(ruolo, parametro): valore} di una versione: rifarlo li sostituisce, non li somma."""
    with transazione() as c:
        c.execute("DELETE FROM gusto WHERE versione_id=?", (versione_id,))
        c.executemany("INSERT INTO gusto VALUES (?,?,?,?,?)", [(versione_id, r, p, float(v), time.time()) for (r, p), v in scarti.items()])


def gusto_righe() -> list[tuple[str, str, float]]:
    with _leggi() as c:
        return [(r["ruolo"], r["parametro"], r["scarto"]) for r in c.execute("SELECT * FROM gusto ORDER BY creato, versione_id")]


def gusto_azzera() -> int:
    with transazione() as c:
        return c.execute("DELETE FROM gusto").rowcount


# ------------------------------------------------------------------------------ cestino
_TABELLE = {"progetto": "progetti", "sorgente": "sorgenti", "brano": "brani", "traccia": "tracce", "versione": "versioni", "resa": "rese"}


def _discendenza(c: sqlite3.Connection, tipo: str, oid: int) -> dict[str, list[int]]:
    """L'oggetto e tutto quello che contiene, per tabella (anche ciò che è già nel cestino)."""
    d: dict[str, list[int]] = {t: [] for t in _TABELLE.values()}
    d[_TABELLE[tipo]] = [oid]

    def figli(tabella: str, colonna: str, padri: list[int]) -> list[int]:
        return [r[0] for p in padri for r in c.execute(f"SELECT id FROM {tabella} WHERE {colonna}=?", (p,))]
    if tipo == "progetto":
        d["sorgenti"], d["brani"] = figli("sorgenti", "progetto_id", [oid]), figli("brani", "progetto_id", [oid])
    if tipo in ("progetto", "brano"):
        d["tracce"], d["versioni"] = figli("tracce", "brano_id", d["brani"]), figli("versioni", "brano_id", d["brani"])
    if tipo in ("progetto", "brano", "versione"):
        d["rese"] = figli("rese", "versione_id", d["versioni"])
    return d


def _progetto_di(c: sqlite3.Connection, tipo: str, r: sqlite3.Row) -> int:
    if tipo == "progetto":
        return r["id"]
    if tipo in ("sorgente", "brano"):
        return r["progetto_id"]
    return c.execute("SELECT progetto_id FROM brani WHERE id=?", (r["brano_id"],)).fetchone()[0]


def cestina(tipo: str, oggetto_id: int, _dal_lavoro: bool = False) -> dict:
    """Mette nel cestino un progetto, sorgente, brano, traccia, versione o resa, con tutto quello che contiene.
    I lavori in coda che lo riguardano si annullano; con un lavoro in corso si rifiuta (Conflitto)."""
    if tipo not in _TABELLE:
        raise NonTrovato("non esiste")
    with transazione() as c:
        r = _viva(c, _TABELLE[tipo], oggetto_id)
        pid = _progetto_di(c, tipo, r)
        if not _dal_lavoro:
            campo, valore = {"progetto": ("progetto_id", r["id"]), "sorgente": ("sorgente_id", r["id"]),
                             "brano": ("brano_id", r["id"])}.get(tipo, ("brano_id", r["brano_id"] if "brano_id" in r.keys() else None))
            aperti = c.execute(f"SELECT id, stato FROM lavori WHERE {campo}=? AND stato IN ('in_coda','in_corso','in_attesa')", (valore,)).fetchall()
            if any(x["stato"] != "in_coda" for x in aperti):
                raise Conflitto("c'è un lavoro in corso qui: aspetta che finisca o annullalo")
            if aperti and tipo in ("traccia", "versione", "resa"):
                raise Conflitto("ci sono lavori in coda per questo brano: aspetta o annullali")
            for x in aperti:
                lavoro_annulla(x["id"])
        if tipo in ("sorgente", "brano", "traccia", "versione") and not _dal_lavoro and c.execute(
                "SELECT 1 FROM lavori WHERE tipo='disco' AND progetto_id=? AND stato IN ('in_coda','in_corso','in_attesa')", (pid,)).fetchone():
            raise Conflitto("si sta preparando il disco di questo progetto: aspetta che finisca o annullalo")
        if tipo == "sorgente" and not _dal_lavoro and c.execute(
                "SELECT 1 FROM lavori l, json_each(l.parametri, '$.ritagli') j WHERE l.tipo='crea_brano'"
                " AND l.stato IN ('in_coda','in_corso','in_attesa') AND json_extract(j.value, '$.sorgente_id')=?", (r["id"],)).fetchone():
            raise Conflitto("un brano si sta creando da questa sorgente: aspetta che finisca")
        if tipo == "sorgente" and not _dal_lavoro and c.execute(
                "SELECT 1 FROM lavori l LEFT JOIN versioni v ON l.tipo IN ('rendi','esporta') AND v.id=json_extract(l.parametri, '$.versione_id')"
                " WHERE l.stato IN ('in_coda','in_corso','in_attesa') AND ((l.tipo='automix' AND json_extract(l.parametri, '$.riferimento_id')=?)"
                " OR (json_extract(v.parametri, '$.master.abbina.attivo')=1 AND json_extract(v.parametri, '$.master.abbina.riferimento_id')=?))",
                (r["id"], r["id"])).fetchone():
            raise Conflitto(f"«{r['nome']}» fa da riferimento a un lavoro aperto: aspetta che finisca o annullalo")
        nome = r["nome"] if "nome" in r.keys() else f"Resa {r['formato']}"
        cid = c.execute("INSERT INTO cestino (tipo, oggetto_id, progetto_id, nome, creato) VALUES (?,?,?,?,?)",
                        (tipo, r["id"], pid, nome, time.time())).lastrowid
        d = _discendenza(c, tipo, r["id"])
        vecchi_file = [x["file"] for i in d["rese"] for x in c.execute("SELECT file FROM rese WHERE id=? AND cestino_id IS NULL", (i,))]
        for tabella, ids in d.items():
            c.executemany(f"UPDATE {tabella} SET cestino_id=? WHERE id=? AND cestino_id IS NULL", [(cid, i) for i in ids])
        if tipo == "progetto":
            da = [percorsi.cartella_progetto(r["id"])]
        elif tipo == "sorgente":
            da = [percorsi.cartella_sorgente(pid, r["id"])]
        elif tipo == "brano":
            da = [percorsi.cartella_brano(pid, r["id"])]
        elif tipo == "traccia":
            f = percorsi.dentro(percorsi.AUDIO, r["file"])
            da = [f, percorsi.file_picchi(f)]
        else:
            da = [percorsi.dentro(percorsi.AUDIO, x) for x in vecchi_file]
        spostati, byte = [], 0
        for i, p in enumerate(da):
            if p.exists():
                byte += percorsi.peso(p)
                a = percorsi.cartella_cestino(cid) / f"{i}-{p.name}"
                _sposta(p, a)
                spostati.append([percorsi.relativo(p), percorsi.relativo(a)])
        c.execute("UPDATE cestino SET spostati=?, byte=? WHERE id=?", (_j(spostati), byte, cid))
        return cestino_voce(cid)


def cestino_voce(cestino_id: int) -> dict:
    with _leggi() as c:
        r = c.execute("SELECT * FROM cestino WHERE id=?", (id_valido(cestino_id),)).fetchone()
    if r is None:
        raise NonTrovato("non è nel cestino")
    return _riga(r)


def cestino() -> list[dict]:
    """[{id, tipo, oggetto_id, progetto_id, nome, byte, creato}] dal più recente."""
    with _leggi() as c:
        return [_riga(r) for r in c.execute("SELECT * FROM cestino ORDER BY id DESC")]


def ripristina(cestino_id: int) -> dict:
    """Rimette tutto dov'era: {"tipo", "id"}."""
    with transazione() as c:
        cestino_voce(cestino_id)
        v = c.execute("SELECT * FROM cestino WHERE id=?", (cestino_id,)).fetchone()
        r = c.execute(f"SELECT * FROM {_TABELLE[v['tipo']]} WHERE id=?", (v["oggetto_id"],)).fetchone()
        for chiave, tabella in (("progetto_id", "progetti"), ("brano_id", "brani"), ("versione_id", "versioni")):
            if chiave in r.keys() and c.execute(f"SELECT cestino_id FROM {tabella} WHERE id=?", (r[chiave],)).fetchone()[0] is not None:
                raise Conflitto(f"prima ripristina {_NOMI[tabella]} che lo contiene")
        for era, adesso in json.loads(v["spostati"]):
            dest = percorsi.dentro(percorsi.AUDIO, era)
            if dest.exists():
                raise Conflitto("al suo posto c'è già un altro file")
            _sposta(percorsi.dentro(percorsi.AUDIO, adesso), dest)
        if v["tipo"] == "versione":       # la preferita resta una sola
            c.execute("UPDATE versioni SET preferita=0 WHERE id=? AND EXISTS (SELECT 1 FROM versioni WHERE brano_id=? AND preferita=1 AND cestino_id IS NULL)",
                      (r["id"], r["brano_id"]))
        for tabella in _TABELLE.values():
            c.execute(f"UPDATE {tabella} SET cestino_id=NULL WHERE cestino_id=?", (cestino_id,))
        c.execute("DELETE FROM cestino WHERE id=?", (cestino_id,))
        fuori = {"tipo": v["tipo"], "id": v["oggetto_id"]}
    try:
        percorsi.cartella_cestino(cestino_id).rmdir()
    except OSError:
        pass
    return fuori


def cestino_svuota(cestino_id: int | None = None) -> int:
    """DEFINITIVO: una voce, o tutto il cestino. Torna i byte liberati. Il pannello chiede conferma prima."""
    voci = [cestino_voce(cestino_id)["id"]] if cestino_id is not None else [v["id"] for v in cestino()]
    via: list[int] = []
    invii: list[int] = []
    with transazione() as c:
        for cid in voci:
            v = c.execute("SELECT * FROM cestino WHERE id=?", (cid,)).fetchone()
            if v is None:
                continue        # già tolta con il suo contenitore
            d = _discendenza(c, v["tipo"], v["oggetto_id"])
            for tipo, tabella in _TABELLE.items():
                for i in d[tabella]:
                    for x in c.execute("SELECT id FROM cestino WHERE tipo=? AND oggetto_id=?", (tipo, i)).fetchall():
                        via.append(x["id"])
                        c.execute("DELETE FROM cestino WHERE id=?", (x["id"],))
            if v["tipo"] == "progetto":
                invii += [x["id"] for x in c.execute("SELECT id FROM caricamenti WHERE progetto_id=?", (v["oggetto_id"],))]
            c.execute(f"DELETE FROM {_TABELLE[v['tipo']]} WHERE id=?", (v["oggetto_id"],))
    # i file dopo: se qui si ferma, restano solo cartelle orfane nel cestino, mai voci senza file
    byte = 0
    for f in map(percorsi.file_caricamento, invii):
        if f.is_file():
            byte += f.stat().st_size
            f.unlink(missing_ok=True)
    return byte + sum(percorsi.togli_cartella(percorsi.cartella_cestino(i)) for i in via)
