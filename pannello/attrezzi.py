"""Leggere le richieste con i loro limiti e mandare risposte, file grandi compresi."""
import json
import math
import re
from collections.abc import AsyncIterator, Iterator
from contextlib import closing
from pathlib import Path
from typing import Any, Protocol
from urllib.parse import quote

import anyio
from starlette.concurrency import iterate_in_threadpool
from starlette.exceptions import HTTPException
from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response, StreamingResponse

from comune.errori import ErroreSchema, ErroreUtente

MB = 1024 ** 2
CORPO_MAX = 2 * MB
SCOLO_MAX = 64 * MB


class SenzaSpazio(ErroreUtente):
    codice = 507


class NonDisponibile(ErroreUtente):
    codice = 503


class TroppoGrande(ErroreUtente):
    codice = 413


# ------------------------------------------------------------------------------ leggere
async def corpo_json(request: Request) -> Any:
    """Il JSON della richiesta: al massimo 2 MB, UTF-8, senza NaN né testo impossibile da salvare."""
    grezzo = bytearray()
    async for pezzo in request.stream():
        grezzo += pezzo
        if len(grezzo) > CORPO_MAX:
            raise TroppoGrande("la richiesta è troppo grande (massimo 2 MB)")
    try:
        dati = json.loads(grezzo.decode("utf-8"), parse_constant=_costante)
        if re.search(rb"\\u[dD][89a-fA-F]", grezzo):       # mezzo carattere (surrogato spaiato): SQLite non lo salva
            json.dumps(dati, ensure_ascii=False).encode("utf-8")
    except (ValueError, RecursionError) as e:       # ValueError copre JSON, UTF-8 e numeri con troppe cifre
        raise ErroreUtente("la richiesta non è JSON valido") from e
    return dati


def _costante(nome: str) -> None:
    raise ValueError(nome)


async def scola(request: Request) -> None:
    """Dopo un errore: si legge e si butta quello che il browser sta ancora mandando. Senza, la connessione si
    chiuderebbe sotto i suoi piedi e invece del motivo vedrebbe «errore di rete»."""
    visti = 0
    try:
        async for pezzo in request.stream():
            visti += len(pezzo)
            if visti > SCOLO_MAX:
                return
    except (ClientDisconnect, RuntimeError):        # RuntimeError: già letto tutto
        pass


def campi(dati: Any, obbligatori: tuple[str, ...], facoltativi: tuple[str, ...] = ()) -> dict:
    """Modello chiuso: un oggetto con quei campi e nessun altro."""
    if not isinstance(dati, dict):
        raise ErroreSchema([{"campo": "", "errore": "serve un oggetto"}])
    errori = [{"campo": k[:60], "errore": "campo sconosciuto"} for k in dati if k not in obbligatori + facoltativi][:20]
    errori += [{"campo": k, "errore": "manca il valore"} for k in obbligatori if k not in dati]
    if errori:
        raise ErroreSchema(errori)
    return dati


def numero(request: Request, nome: str, pred: float | None) -> float | None:
    """Secondi dall'indirizzo (?da=12.5)."""
    v = request.query_params.get(nome)
    if v is None or v == "":
        return pred
    try:
        n = float(v) if len(v) <= 40 else math.nan
    except ValueError:
        n = math.nan
    if not 0 <= n <= 1e6:       # falso anche per NaN
        raise ErroreUtente(f"«{nome}» deve essere un numero di secondi")
    return n


def intero(request: Request, nome: str, pred: int | None, minimo: int, massimo: int) -> int:
    v = request.query_params.get(nome)
    if (v is None or v == "") and pred is not None:
        return pred
    if v is None or not re.fullmatch(r"[0-9]{1,18}", v) or not minimo <= int(v) <= massimo:
        raise ErroreUtente(f"«{nome}» deve essere un numero intero fra {minimo} e {massimo}")
    return int(v)


def acceso(request: Request, nome: str) -> bool:
    v = request.query_params.get(nome, "").lower()
    if v in ("1", "si", "sì", "true"):
        return True
    if v in ("", "0", "no", "false"):
        return False
    raise ErroreUtente(f"«{nome}» deve essere si o no")


# ------------------------------------------------------------------------------ rispondere
class Json(Response):
    media_type = "application/json"

    def render(self, content: Any) -> bytes:
        # ASCII con \u....: un nome di file storto su disco non può rompere la risposta
        return json.dumps(content, allow_nan=False, separators=(",", ":")).encode("ascii")


class Fonte(Protocol):
    """Byte da mandare: `onda.Tratto` o un file intero."""
    totale: int

    def leggi(self, inizio: int = 0, fine: int | None = None) -> Iterator[bytes]: ...


class FileIntero:
    def __init__(self, percorso: Path):
        self.percorso = percorso
        self.totale = percorso.stat().st_size

    def leggi(self, inizio: int = 0, fine: int | None = None) -> Iterator[bytes]:
        resta = (self.totale if fine is None else fine) - inizio
        with open(self.percorso, "rb") as f:
            f.seek(inizio)
            while resta > 0 and (b := f.read(min(256 * 1024, resta))):
                resta -= len(b)
                yield b


def impronta(percorso: Path, *altro: Any) -> str:
    s = percorso.stat()
    return '"' + "-".join([f"{s.st_mtime_ns:x}", f"{s.st_size:x}", *(re.sub(r"[^0-9A-Za-z.]", "_", str(x)) for x in altro)]) + '"'


def _intervallo(testo: str, totale: int) -> tuple[int, int] | None:
    """«bytes=a-b» -> (inizio, fine esclusa). None = da ignorare (malfatto o più pezzi): si manda tutto.
    Fuori dal file = 416."""
    m = re.fullmatch(r"\s*bytes\s*=\s*([0-9]{0,18})\s*-\s*([0-9]{0,18})\s*", testo, re.IGNORECASE)
    if m is None or not (m[1] or m[2]):
        return None
    if not m[1]:                                    # gli ultimi N byte
        inizio, fine = max(0, totale - int(m[2])), totale
    else:
        inizio, fine = int(m[1]), min(totale, int(m[2]) + 1) if m[2] else totale
        if m[2] and int(m[2]) < inizio:
            return None
    if inizio >= totale or inizio >= fine:
        raise HTTPException(416, "il tratto chiesto è fuori dal file", {"content-range": f"bytes */{totale}"})
    return inizio, fine


def servi(request: Request, fonte: Fonte, tipo: str, etag: str, scarica: str | None = None) -> Response:
    """Manda la fonte a blocchi, anche solo un pezzo (Range), senza mai tenerla in memoria."""
    testate = {"accept-ranges": "bytes", "etag": etag, "cache-control": "private, no-cache"}
    noti = [x.strip().removeprefix("W/") for x in request.headers.get("if-none-match", "").split(",")]
    if etag in noti or noti == ["*"]:
        return Response(status_code=304, headers=testate)
    if scarica is not None:
        piano = re.sub(r'[^ -~]|["\\%]', "_", scarica)
        testate["content-disposition"] = f"attachment; filename=\"{piano}\"; filename*=UTF-8''{quote(scarica, safe='')}"
    inizio, fine, codice = 0, fonte.totale, 200
    chiesto = request.headers.get("range")
    if chiesto and request.headers.get("if-range", etag) == etag and (tratto := _intervallo(chiesto, fonte.totale)):
        inizio, fine = tratto
        codice = 206
        testate["content-range"] = f"bytes {inizio}-{fine - 1}/{fonte.totale}"
    testate["content-length"] = str(fine - inizio)
    if request.method == "HEAD":
        return Response(status_code=codice, headers=testate, media_type=tipo)
    return StreamingResponse(_blocchi(fonte, inizio, fine), codice, testate, tipo)


async def _blocchi(fonte: Fonte, inizio: int, fine: int) -> AsyncIterator[bytes]:
    with closing(fonte.leggi(inizio, fine)) as giro:       # il file si chiude anche se il browser smette a metà
        async for b in iterate_in_threadpool(giro):
            yield b


async def in_filo(funzione, *argomenti):
    """Disco e archivio bloccano: sempre fuori dal ciclo asincrono."""
    return await anyio.to_thread.run_sync(funzione, *argomenti)
