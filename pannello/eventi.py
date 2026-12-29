"""GET /api/eventi: l'avanzamento dei lavori in diretta (Server-Sent Events).

Il browser si riconnette da solo e manda `Last-Event-ID` = ultimo `rev` visto: si riparte da lì, senza buchi.
A ogni apertura arrivano anche tutti i lavori aperti, SENZA id: così il segnalibro del browser va solo avanti.
"""
import json
import logging
import re
import time
from collections.abc import AsyncIterator

import anyio
from starlette.requests import Request
from starlette.responses import Response, StreamingResponse

from comune import archivio
from comune.salute import BATTITO_MAX_S

from .attrezzi import NonDisponibile, in_filo

registro = logging.getLogger("mixaggio.pannello")

PASSO_S = 0.5
VIVO_S = 15
FLUSSI_MAX = 20
_aperti = 0


def operaio_vivo() -> bool:
    eta = archivio.battito_eta("operaio")
    return eta is not None and eta < BATTITO_MAX_S


def _evento(tipo: str, dati: dict, rev: int | None = None) -> str:
    segno = "" if rev is None else f"id: {rev}\n"
    return f"event: {tipo}\n{segno}data: {json.dumps(dati, separators=(',', ':'))}\n\n"


def _apertura(ultimo: int) -> tuple[int, bool, list[dict]]:
    adesso, _ = archivio.lavori_dopo(-1)
    da = ultimo if 0 <= ultimo <= adesso else adesso        # un numero più avanti di noi = archivio rifatto: si riparte
    return da, operaio_vivo(), archivio.lavori(aperti=True, limite=500)


async def _flusso(ultimo: int) -> AsyncIterator[str]:
    global _aperti
    _aperti += 1
    try:
        rev, vivo, aperti = await in_filo(_apertura, ultimo)
        yield "retry: 2000\n\n" + _evento("stato", {"rev": rev, "operaio_vivo": vivo}, rev)
        for lavoro in reversed(aperti):
            yield _evento("lavoro", lavoro)
        detto = time.monotonic()
        while True:
            rev, cambiati = await in_filo(archivio.lavori_dopo, rev)
            for lavoro in cambiati:
                yield _evento("lavoro", lavoro, lavoro["rev"])
            if (ora := await in_filo(operaio_vivo)) != vivo:
                vivo = ora
                yield _evento("stato", {"rev": rev, "operaio_vivo": vivo})
            if cambiati:
                detto = time.monotonic()
            elif time.monotonic() - detto >= VIVO_S:
                detto = time.monotonic()
                yield ": vivo\n\n"
            await anyio.sleep(PASSO_S)
    except Exception:
        # si chiude il flusso: il browser si riconnette e riprende da dove era
        registro.exception("flusso degli eventi interrotto")
    finally:
        _aperti -= 1


async def eventi(request: Request) -> Response:
    if _aperti >= FLUSSI_MAX:
        raise NonDisponibile("troppe finestre aperte sullo studio: chiudine qualcuna")
    visto = request.headers.get("last-event-id", "")
    ultimo = int(visto) if re.fullmatch(r"[0-9]{1,18}", visto) else -1
    return StreamingResponse(_flusso(ultimo), media_type="text/event-stream", headers={"x-accel-buffering": "no"})
