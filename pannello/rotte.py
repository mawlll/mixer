"""Le rotte di /api. Ogni funzione prende la richiesta, gli id già controllati e, se serve, il corpo JSON.

Le funzioni normali girano in un filo a parte (toccano disco e archivio); le `async` leggono o mandano a flusso.
Tornano un valore (200), una coppia (codice, valore) o una Response.
"""
import inspect
import logging
import os
import shutil
from collections.abc import Callable
from typing import Any

from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response
from starlette.routing import Route

from comune import VERSIONE_PROGRAMMA, archivio, copie, gusto, onda, percorsi, schema
from comune.errori import ErroreSchema, ErroreUtente, NonTrovato

from . import accesso, caricamenti, eventi, ponte
from .attrezzi import (FileIntero, Json, NonDisponibile, SenzaSpazio, acceso, campi, corpo_json, in_filo, intero, numero,
                       scola, servi, impronta)

registro = logging.getLogger("mixaggio.pannello")
_tabella: dict[str, dict[str, tuple[Callable, bool]]] = {}


def rotta(metodo: str, percorso: str, corpo: bool = False):
    def segna(f: Callable) -> Callable:
        _tabella.setdefault(percorso, {})[metodo] = (f, corpo)
        return f
    return segna


def _punto(metodi: dict[str, tuple[Callable, bool]]) -> Callable:
    async def punto(request: Request) -> Response:
        voce = metodi.get("GET" if request.method == "HEAD" else request.method)
        try:
            if voce is None:
                ammessi = [*metodi, *(["HEAD"] if "GET" in metodi else [])]
                raise HTTPException(405, "metodo non ammesso qui", {"allow": ", ".join(ammessi)})
            funzione, vuole_corpo = voce
            argomenti: list[Any] = [request, *(archivio.id_valido(v) for v in request.path_params.values())]
            if vuole_corpo:
                argomenti.append(await corpo_json(request))
            if inspect.iscoroutinefunction(funzione):
                fuori = await funzione(*argomenti)
            else:
                fuori = await in_filo(funzione, *argomenti)
        except ClientDisconnect:
            raise
        except Exception:
            await scola(request)
            raise
        if isinstance(fuori, Response):
            return fuori
        codice, dati = fuori if isinstance(fuori, tuple) else (200, fuori)
        return Json(dati, codice)
    return punto


# ------------------------------------------------------------------------------ progetti
@rotta("GET", "/progetti")
def progetti(r):
    return archivio.progetti()


@rotta("POST", "/progetti", corpo=True)
def progetto_nuovo(r, corpo):
    c = campi(corpo, ("nome",), ("nota",))
    return 201, archivio.progetto_crea(c["nome"], c.get("nota", ""))


@rotta("GET", "/progetti/{id}")
def progetto(r, pid):
    """Con `sorgenti` e `brani`: quello che serve alla pagina del progetto in una richiesta sola."""
    return {**archivio.progetto(pid), "sorgenti": archivio.sorgenti(pid), "brani": archivio.brani(pid)}


@rotta("PATCH", "/progetti/{id}", corpo=True)
def progetto_cambia(r, pid, corpo):
    return archivio.progetto_modifica(pid, _oggetto(corpo))


@rotta("PUT", "/progetti/{id}/scaletta", corpo=True)
def progetto_scaletta(r, pid, corpo):
    return archivio.scaletta_scrivi(archivio.id_valido(pid), _oggetto(corpo))


@rotta("DELETE", "/progetti/{id}")
def progetto_via(r, pid):
    return archivio.cestina("progetto", pid)


def _oggetto(corpo: Any) -> dict:
    """Per le modifiche: quali campi sono ammessi lo decide l'archivio."""
    if not isinstance(corpo, dict):
        raise ErroreSchema([{"campo": "", "errore": "serve un oggetto"}])
    return corpo


# ------------------------------------------------------------------------------ sorgenti
@rotta("GET", "/sorgenti-disco")
def sorgenti_disco(r):
    try:
        return percorsi.sfoglia(r.query_params.get("dir", ""))
    except OSError as e:
        raise _disco_muto(e) from e


def _disco_muto(e: OSError) -> NonDisponibile:
    registro.warning("il disco delle sorgenti non risponde: %s", type(e).__name__)
    return NonDisponibile("il disco delle sorgenti non risponde: controlla che sia collegato")


@rotta("POST", "/progetti/{id}/importa", corpo=True)
def importa(r, pid, corpo):
    scelti = campi(corpo, ("percorsi",))["percorsi"]
    if not isinstance(scelti, list) or not 1 <= len(scelti) <= 200 or not all(isinstance(x, str) for x in scelti):
        raise ErroreSchema([{"campo": "percorsi", "errore": "serve un elenco di file, da 1 a 200"}])
    scelti = list(dict.fromkeys(scelti))
    archivio.progetto(pid)
    try:
        # prima si guardano tutti (il disco è lento), poi si registra: l'archivio resta bloccato il meno possibile
        serve = sum(percorsi.sorgente_disco(x).stat().st_size for x in scelti)
        if shutil.disk_usage(percorsi.AUDIO).free < serve + caricamenti.MARGINE:
            raise SenzaSpazio("sul disco non c'è abbastanza spazio per copiare questi file")
        with archivio.transazione():
            return 201, [archivio.sorgente_da_disco(pid, x) for x in scelti]
    except OSError as e:
        raise _disco_muto(e) from e


@rotta("POST", "/progetti/{id}/carica")
async def carica(r, pid):
    return await caricamenti.carica(r, pid)


@rotta("GET", "/caricamenti")
def caricamenti_aperti(r):
    return archivio.caricamenti_aperti()


@rotta("DELETE", "/caricamenti/{id}")
def carica_annulla(r, uid):
    archivio.caricamento(uid)
    return {"annullato": archivio.caricamento_annulla(uid)}


@rotta("GET", "/progetti/{id}/sorgenti")
def sorgenti(r, pid):
    return archivio.sorgenti(pid)


@rotta("GET", "/sorgenti/{id}")
def sorgente(r, sid):
    return {**archivio.sorgente(sid), "proposte": archivio.proposte(sid)}


@rotta("PATCH", "/sorgenti/{id}", corpo=True)
def sorgente_cambia(r, sid, corpo):
    return archivio.sorgente_modifica(sid, _oggetto(corpo))


@rotta("DELETE", "/sorgenti/{id}")
def sorgente_via(r, sid):
    return archivio.cestina("sorgente", sid)


def _picchi(r: Request, wav) -> dict:
    da, a, punti = numero(r, "da", 0.0), numero(r, "a", None), intero(r, "punti", 1000, 1, 8000)
    try:
        return onda.leggi_picchi(percorsi.file_picchi(wav), da, a, punti)
    except FileNotFoundError as e:
        raise NonTrovato("la forma d'onda non c'è") from e


def _tratto(r: Request, wav, max_s: float | None) -> Response:
    da, a = numero(r, "da", 0.0), numero(r, "a", None)
    return servi(r, onda.Tratto(wav, da, a, max_s), "audio/wav", impronta(wav, da, a))


@rotta("GET", "/sorgenti/{id}/picchi")
def sorgente_picchi(r, sid):
    return _picchi(r, archivio.sorgente_file(sid))


@rotta("GET", "/sorgenti/{id}/audio")
def sorgente_audio(r, sid):
    return _tratto(r, archivio.sorgente_file(sid), None)


# ------------------------------------------------------------------------------ brani e tracce
@rotta("GET", "/progetti/{id}/brani")
def brani(r, pid):
    return archivio.brani(pid)


@rotta("POST", "/progetti/{id}/brani", corpo=True)
def brano_nuovo(r, pid, corpo):
    c = campi(corpo, ("nome",), ("ritagli", "multitraccia", "allinea"))
    if ("ritagli" in c) == ("multitraccia" in c):
        raise ErroreSchema([{"campo": "ritagli", "errore": "servono i ritagli oppure le tracce separate, una cosa sola"}])
    if "ritagli" in c:
        ritagli = c["ritagli"]
    else:
        voci = c["multitraccia"]
        if not isinstance(voci, list):
            raise ErroreSchema([{"campo": "multitraccia", "errore": "serve un elenco"}])
        ritagli = [{**campi(v, ("sorgente_id",), ("ruolo", "nome")), "da": 0, "a": None} for v in voci]
    return 201, archivio.brano_crea(pid, c["nome"], ritagli, c.get("allinea", "ritagli" in c))


@rotta("GET", "/brani/{id}")
def brano(r, bid):
    return archivio.brano(bid)


@rotta("PATCH", "/brani/{id}", corpo=True)
def brano_cambia(r, bid, corpo):
    return archivio.brano_modifica(bid, _oggetto(corpo))


@rotta("DELETE", "/brani/{id}")
def brano_via(r, bid):
    return archivio.cestina("brano", bid)


@rotta("PATCH", "/tracce/{id}", corpo=True)
def traccia_cambia(r, tid, corpo):
    return archivio.traccia_modifica(tid, _oggetto(corpo))


@rotta("DELETE", "/tracce/{id}")
def traccia_via(r, tid):
    return archivio.cestina("traccia", tid)


@rotta("GET", "/tracce/{id}/picchi")
def traccia_picchi(r, tid):
    return _picchi(r, archivio.traccia_file(tid))


@rotta("GET", "/tracce/{id}/audio")
def traccia_audio(r, tid):
    return _tratto(r, archivio.traccia_file(tid), schema.ANTEPRIMA_MAX_S)


# ------------------------------------------------------------------------------ versioni e rese
@rotta("GET", "/brani/{id}/versioni")
def versioni(r, bid):
    return archivio.versioni(bid)


@rotta("POST", "/brani/{id}/versioni", corpo=True)
def versione_nuova(r, bid, corpo):
    c = campi(corpo, ("nome", "parametri"), ("origine", "padre_id", "nota"))
    origine, padre = c.get("origine", "manuale"), c.get("padre_id")
    if origine not in ("manuale", "copia"):
        raise ErroreSchema([{"campo": "origine", "errore": "può essere solo manuale o copia"}])
    if padre is not None and (isinstance(padre, bool) or not isinstance(padre, int)):
        raise ErroreSchema([{"campo": "padre_id", "errore": "serve il numero di una versione"}])
    v = archivio.versione_crea(bid, c["parametri"], c["nome"], origine, padre, nota=c.get("nota", ""))
    _impara(gusto.dopo_salvataggio, v["id"])
    return 201, v


def _impara(funzione: Callable[[int], bool], versione_id: int) -> None:
    """La versione è già salvata: se il gusto inciampa si annota, ma il salvataggio resta riuscito."""
    try:
        funzione(versione_id)
    except Exception:
        registro.exception("il gusto non si è aggiornato con la versione %d", versione_id)


@rotta("GET", "/versioni/{id}")
def versione(r, vid):
    return archivio.versione(vid)


@rotta("PATCH", "/versioni/{id}", corpo=True)
def versione_cambia(r, vid, corpo):
    v = archivio.versione_modifica(vid, _oggetto(corpo))
    if corpo.get("preferita") is True:
        _impara(gusto.dopo_preferita, vid)
    return v


@rotta("DELETE", "/versioni/{id}")
def versione_via(r, vid):
    return archivio.cestina("versione", vid)


_TIPI = {"wav": "audio/wav", "flac": "audio/flac", "mp3": "audio/mpeg", "m4a": "audio/mp4", "ogg": "audio/ogg", "opus": "audio/ogg", "zip": "application/zip"}


@rotta("GET", "/rese/{id}/audio")
def resa_audio(r, rid):
    file, _ = archivio.resa_file(rid)
    if file.suffix == ".zip":
        raise ErroreUtente("questa resa è un archivio di tracce: si scarica, non si ascolta")
    return servi(r, FileIntero(file), _TIPI[file.suffix[1:]], impronta(file))


@rotta("GET", "/rese/{id}/scarica")
def resa_scarica(r, rid):
    file, nome = archivio.resa_file(rid)
    return servi(r, FileIntero(file), _TIPI[file.suffix[1:]], impronta(file), nome)


@rotta("DELETE", "/rese/{id}")
def resa_via(r, rid):
    return archivio.cestina("resa", rid)


# ------------------------------------------------------------------------------ lavori
@rotta("GET", "/lavori")
def lavori(r):
    def uno(nome: str) -> int | None:
        v = r.query_params.get(nome)
        return archivio.id_valido(v) if v else None
    return archivio.lavori(uno("progetto"), uno("brano"), acceso(r, "aperti"), intero(r, "limite", 100, 1, archivio.LAVORI_TENUTI), r.query_params.get("tipo"))


@rotta("POST", "/lavori", corpo=True)
def lavoro_nuovo(r, corpo):
    dati = dict(_oggetto(corpo))
    tipo = dati.pop("tipo", None)
    if tipo == "crea_brano":
        raise ErroreSchema([{"campo": "tipo", "errore": "un brano si crea dal progetto, non da qui"}])
    return 201, archivio.lavoro_accoda(tipo, dati)


@rotta("GET", "/lavori/{id}")
def lavoro(r, lid):
    return archivio.lavoro(lid)


@rotta("GET", "/lavori/{id}/scarica")
def lavoro_scarica(r, lid):
    file, nome = archivio.convertito_file(lid)
    return servi(r, FileIntero(file), _TIPI.get(file.suffix[1:], "application/octet-stream"), impronta(file), nome)


@rotta("POST", "/lavori/{id}/annulla")
def lavoro_annulla(r, lid):
    return archivio.lavoro_annulla(lid)


@rotta("POST", "/lavori/{id}/parti")
def lavoro_parti(r, lid):
    return archivio.lavoro_parti(lid)


@rotta("GET", "/eventi")
async def flusso_eventi(r):
    return await eventi.eventi(r)


# ------------------------------------------------------------------------------ cestino
def _confermato(r: Request) -> None:
    if r.query_params.get("conferma") != "si":
        raise ErroreUtente("svuotare il cestino cancella per sempre: serve la conferma")


@rotta("GET", "/cestino")
def cestino(r):
    return archivio.cestino()


@rotta("DELETE", "/cestino")
def cestino_svuota(r):
    _confermato(r)
    return {"byte": archivio.cestino_svuota()}


@rotta("DELETE", "/cestino/{id}")
def cestino_togli(r, cid):
    _confermato(r)
    return {"byte": archivio.cestino_svuota(cid)}


@rotta("POST", "/cestino/{id}/ripristina")
def cestino_ripristina(r, cid):
    return archivio.ripristina(cid)


# ------------------------------------------------------------------------------ studio
@rotta("GET", "/schema")
def schema_mix(r):
    return schema.esporta()


@rotta("GET", "/gusto")
def gusto_leggi(r):
    return gusto.leggi()


@rotta("DELETE", "/gusto")
def gusto_azzera(r):
    return {"tolti": gusto.azzera()}


@rotta("GET", "/accesso")
def accesso_stato(r):
    a = accesso.leggi()
    return {"sito": os.environ.get("ACCESSO_SITO", ""), "nome": a[0] if a else None}


@rotta("POST", "/accesso", corpo=True)
def accesso_imposta(r, corpo):
    """Solo dal pannello di casa: il cancello di internet non fa passare questa rotta."""
    dati = _oggetto(corpo)
    if set(dati) != {"nome", "password"}:
        raise ErroreSchema([{"campo": "", "errore": "servono nome e password"}])
    accesso.imposta(dati["nome"], dati["password"])
    return accesso_stato(r)


@rotta("DELETE", "/accesso")
def accesso_togli(r):
    accesso.togli()
    return accesso_stato(r)


@rotta("GET", "/ponte")
def ponte_stato(r):
    return ponte.leggi()


@rotta("POST", "/ponte", corpo=True)
def ponte_comanda(r, corpo):
    return 202, ponte.comanda(corpo)


@rotta("POST", "/ponte/battito", corpo=True)
def ponte_battito(r, corpo):
    return ponte.battito(corpo)


@rotta("GET", "/copie")
def copie_elenco(r):
    return copie.stato()


@rotta("POST", "/copie")
def copie_adesso(r):
    return 201, copie.copia()


@rotta("GET", "/spazio")
def spazio(r):
    return {**percorsi.spazio(), "versione": VERSIONE_PROGRAMMA}


@rotta("GET", "/salute")
def salute(r):
    return {"ok": True, "operaio_vivo": eventi.operaio_vivo()}


async def _niente(request: Request) -> Response:
    await scola(request)
    raise HTTPException(404, "questo indirizzo non esiste")


METODI = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]       # HEAD lo aggiunge Starlette


def rotte() -> list[Route]:
    """Una sola Route per indirizzo: i metodi li smista `_punto`, così il 405 elenca quelli veri."""
    return [Route(p, _punto(m), methods=METODI) for p, m in _tabella.items()] + [Route("/{resto:path}", _niente, methods=METODI)]
