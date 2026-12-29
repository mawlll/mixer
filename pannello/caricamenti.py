"""Caricare file grandi a pezzi, con ripresa.

Il browser manda il file in una o più richieste con `offset`; quello che è scritto davvero su disco lo dice
sempre `ricevuti`. Ogni 8 MB si mette al sicuro e si segna, quindi un taglio di corrente fa rifare al massimo 8 MB.
"""
import errno
import fcntl
import logging
import os
import shutil
from typing import BinaryIO

from starlette.requests import ClientDisconnect, Request
from starlette.responses import Response

from comune import archivio, percorsi
from comune.errori import Conflitto, ErroreUtente, NonTrovato

from .attrezzi import MB, Json, NonDisponibile, SenzaSpazio, in_filo, intero, scola

registro = logging.getLogger("mixaggio.pannello")

OGNI = 8 * MB           # quanto si scrive prima di segnare
TAMPONE = 1 * MB        # quanto si tiene in memoria prima di scrivere
MARGINE = 512 * MB      # spazio che deve comunque restare libero

_attivi: set[int] = set()       # caricamenti che una richiesta di questo processo sta scrivendo adesso
_blocchi: int | None = None     # un byte per caricamento, contro l'altro pannello (casa e internet sono due processi sullo stesso archivio)


def _occupa(uid: int) -> bool:
    """Falso se lo sta scrivendo l'altro pannello. Se un processo muore il sistema toglie il blocco da solo.
    Il file non si chiude mai: chiuderlo toglierebbe tutti i blocchi del processo."""
    global _blocchi
    if _blocchi is None:
        _blocchi = os.open(percorsi.DATI / "caricamenti.lock", os.O_RDWR | os.O_CREAT, 0o600)
    try:
        fcntl.lockf(_blocchi, fcntl.LOCK_EX | fcntl.LOCK_NB, 1, uid)
        return True
    except (BlockingIOError, PermissionError):
        return False


class DaRiprendere(Conflitto):
    """409 che dice al browser da dove ripartire."""

    def __init__(self, testo: str, car: dict, ricevuti: int | None = None):
        super().__init__(testo)
        self.altro = {"caricamento_id": car["id"], "totale": car["totale"],
                      "ricevuti": car["ricevuti"] if ricevuti is None else ricevuti}


async def carica(request: Request, progetto_id: int) -> Response:
    totale = intero(request, "totale", None, 1, percorsi.BYTE_MAX_SORGENTE)
    offset = intero(request, "offset", 0, 0, percorsi.BYTE_MAX_SORGENTE)
    # `id`: il browser sa già qual è il suo invio. Se è finito ma la risposta si è persa, gli si ridà la sorgente
    if noto := intero(request, "id", 0, 0, 2 ** 53):
        try:
            car = await in_filo(archivio.caricamento, noto)
            if car["stato"] == "finito" and car["progetto_id"] == progetto_id and car["totale"] == totale and car["sorgente_id"]:
                sorgente = await in_filo(archivio.sorgente, car["sorgente_id"])
                await scola(request)
                return _stato(car, sorgente)
        except NonTrovato:
            pass
    car = await in_filo(archivio.caricamento_apri, progetto_id, request.query_params.get("nome", ""), totale,
                        request.query_params.get("impronta", ""))
    flusso = request.stream()
    primo = b""
    async for primo in flusso:
        if primo:
            break
    uid = car["id"]
    if uid in _attivi:
        car = await in_filo(archivio.caricamento, uid)
        if not primo and offset == 0:
            return _stato(car, None)
        raise DaRiprendere("questo file si sta già caricando", car)
    if not _occupa(uid):
        raise DaRiprendere("questo file si sta già caricando", await in_filo(archivio.caricamento, uid))
    _attivi.add(uid)
    try:
        car = await in_filo(archivio.caricamento, uid)      # riletto: aspettando il primo pezzo può essere cambiato
        if car["stato"] != "aperto":
            raise DaRiprendere("questo caricamento è finito o annullato: ricomincia", car, 0)
        if primo:
            if offset != car["ricevuti"]:
                raise DaRiprendere("il pezzo non comincia dove si era arrivati", car)
            await _ricevi(request, flusso, primo, car)
            car = await in_filo(archivio.caricamento, uid)
        elif offset not in (0, car["ricevuti"]):
            raise DaRiprendere("il pezzo non comincia dove si era arrivati", car)
        # anche la sola domanda «a che punto sono?» chiude un file già tutto arrivato
        sorgente = await in_filo(archivio.caricamento_finisci, uid) if car["ricevuti"] == car["totale"] else None
        return _stato(car, sorgente)
    finally:
        _attivi.discard(uid)
        fcntl.lockf(_blocchi, fcntl.LOCK_UN, 1, uid)


def _stato(car: dict, sorgente: dict | None) -> Response:
    return Json({"caricamento_id": car["id"], "ricevuti": car["ricevuti"], "totale": car["totale"], "sorgente": sorgente},
                201 if sorgente else 200)


def _apri(car: dict) -> BinaryIO:
    """Il pezzo già scritto, tagliato a quello che è segnato e pronto a continuare."""
    if shutil.disk_usage(percorsi.AUDIO).free < car["totale"] - car["ricevuti"] + MARGINE:
        raise SenzaSpazio("sul disco non c'è abbastanza spazio per questo file: svuota il cestino o libera spazio")
    p = percorsi.file_caricamento(car["id"])
    p.parent.mkdir(parents=True, exist_ok=True)
    f = os.fdopen(os.open(p, os.O_RDWR | os.O_CREAT | getattr(os, "O_NOFOLLOW", 0), 0o644), "r+b", buffering=0)
    if os.fstat(f.fileno()).st_size < car["ricevuti"]:
        f.close()
        archivio.caricamento_annulla(car["id"])
        raise DaRiprendere("la parte già caricata è andata persa: ricomincia", car, 0)
    f.truncate(car["ricevuti"])
    f.seek(car["ricevuti"])
    return f


class _Scrittore:
    def __init__(self, car: dict, f: BinaryIO):
        self.id, self.f = car["id"], f
        self.scritti = self.segnati = car["ricevuti"]

    def scrivi(self, dati: bytes, segna: bool) -> None:
        try:
            vista = memoryview(dati)
            while vista:
                n = self.f.write(vista)
                self.scritti += n
                vista = vista[n:]
            if self.scritti > self.segnati and (segna or self.scritti - self.segnati >= OGNI):
                os.fsync(self.f.fileno())
                if not archivio.caricamento_avanza(self.id, self.segnati, self.scritti):
                    raise Conflitto("il caricamento è stato annullato")
                self.segnati = self.scritti
        except OSError as e:
            if e.errno in (errno.ENOSPC, errno.EDQUOT):
                raise SenzaSpazio("il disco è pieno: libera spazio e riprendi") from e
            registro.exception("scrittura del caricamento %d non riuscita", self.id)
            raise NonDisponibile("il disco non ha accettato i dati: riprova") from e


async def _ricevi(request: Request, flusso, primo: bytes, car: dict) -> None:
    resta = car["totale"] - car["ricevuti"]
    troppi = ErroreUtente("sono arrivati più byte di quelli dichiarati")
    dichiarati = request.headers.get("content-length", "")
    if dichiarati.isdigit() and int(dichiarati) > resta:
        raise troppi
    f = await in_filo(_apri, car)
    try:
        s = _Scrittore(car, f)
        tampone = bytearray(primo)
        try:
            while True:
                if len(tampone) > car["totale"] - s.scritti:
                    # la dimensione dichiarata era falsa: quello che c'è non è affidabile
                    await in_filo(archivio.caricamento_annulla, car["id"])
                    raise troppi
                if len(tampone) >= TAMPONE:
                    await in_filo(s.scrivi, bytes(tampone), False)
                    tampone.clear()
                tampone += await anext(flusso)
        except StopAsyncIteration:
            await in_filo(s.scrivi, bytes(tampone), True)
        except ClientDisconnect:
            await in_filo(s.scrivi, bytes(tampone), True)       # connessione caduta: quello che è arrivato si tiene
            raise
    finally:
        f.close()
        await in_filo(_togli_se_annullato, car["id"])


def _togli_se_annullato(caricamento_id: int) -> None:
    """Annullato mentre si scriveva: il file può essere rinato dopo la cancellazione."""
    if archivio.caricamento(caricamento_id)["stato"] == "annullato":
        percorsi.file_caricamento(caricamento_id).unlink(missing_ok=True)
