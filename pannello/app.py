"""Il pannello intero: `python -m uvicorn pannello.app:app`. Un processo solo (vedi caricamenti.py).

  /                pagina (statici/index.html)
  /statici/...     css, js e moduli
  /api/...         rotte.py
  /__salute        controllo di salute, come /api/salute
"""
import asyncio
import logging
import mimetypes
import os
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import FileResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from comune import archivio, copie
from comune.errori import ErroreSchema, ErroreUtente

from . import rotte
from .attrezzi import Json, NonDisponibile, SenzaSpazio, in_filo
from .sicurezza import Sicurezza

STATICI = Path(__file__).resolve().parent / "statici"
# altri indirizzi solo per le copie di prova su un'altra porta, separati da virgole
OSPITI = frozenset(x.strip().lower() for x in
                   os.environ.get("MIXAGGIO_OSPITI", "127.0.0.1:28484,localhost:28484").split(",") if x.strip())
mimetypes.add_type("font/woff2", ".woff2")

registro = logging.getLogger("mixaggio.pannello")
_TESTI = {404: "questo indirizzo non esiste", 405: "metodo non ammesso qui"}


@asynccontextmanager
async def _vita(app: Starlette):
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    await in_filo(archivio.prepara)
    # il contenitore per internet usa lo stesso archivio: la pulizia la fa uno solo
    pulizia = [asyncio.create_task(_pulisci())] if os.environ.get("MIXAGGIO_PULIZIA", "si") == "si" else []
    yield
    for p in pulizia:
        p.cancel()
    await asyncio.gather(*pulizia, return_exceptions=True)


async def _pulisci() -> None:
    while True:
        try:
            if n := await in_filo(archivio.caricamenti_scaduti):
                registro.info("caricamenti abbandonati tolti: %d", n)
            await in_filo(copie.giornaliera)
            if n := await in_filo(archivio.convertiti_scaduti):
                registro.info("file convertiti vecchi tolti: %d", n)
        except Exception:
            registro.exception("pulizia o copia non riuscita")
        await asyncio.sleep(3600)


async def _errore_utente(request: Request, e: ErroreUtente) -> Response:
    corpo = {"errore": str(e), **getattr(e, "altro", {})}
    if isinstance(e, ErroreSchema):
        corpo["errori"] = e.errori
    return Json(corpo, e.codice)


async def _errore_http(request: Request, e: HTTPException) -> Response:
    # i testi di Starlette sono in inglese: i nostri si riconoscono perché non sono quelli standard
    testo = _TESTI.get(e.status_code) or (e.detail if e.status_code == 416 else "richiesta non accettata")
    return Json({"errore": testo}, e.status_code, e.headers)


async def _errore_archivio(request: Request, e: sqlite3.OperationalError) -> Response:
    codice = getattr(e, "sqlite_errorcode", 0) & 0xFF
    if codice in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED):
        return await _errore_utente(request, NonDisponibile("l'archivio è occupato: riprova fra poco"))
    if codice == sqlite3.SQLITE_FULL:
        return await _errore_utente(request, SenzaSpazio("il disco dell'archivio è pieno"))
    raise e


async def pagina(request: Request) -> Response:
    if not STATICI.joinpath("index.html").is_file():
        raise HTTPException(404)
    return FileResponse(STATICI / "index.html", media_type="text/html; charset=utf-8")


async def salute(request: Request) -> Response:
    return Json(await in_filo(rotte.salute, request))


_file = StaticFiles(directory=STATICI, check_dir=False)
app = Starlette(
    routes=[
        Route("/", pagina),
        Route("/__salute", salute),
        Mount("/api", routes=rotte.rotte()),
        Mount("/statici", _file),
    ],
    middleware=[Middleware(Sicurezza, ospiti=OSPITI)],
    exception_handlers={ErroreUtente: _errore_utente, HTTPException: _errore_http, sqlite3.OperationalError: _errore_archivio},
    lifespan=_vita,
)
app.router.redirect_slashes = False       # un indirizzo sbagliato è un 404, non un rimando
