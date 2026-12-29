"""Colloquio col ponte delle schede audio (ponte/ponte.py, gira fuori dai contenitori). Tutto in memoria: il pannello è un processo solo.

Il ponte chiede ogni frazione di secondo e porta il suo stato; la pagina Registra lascia un comando alla volta.
Dal cancello di internet non passa niente: accendere un microfono da lontano non deve essere possibile."""
import shutil
import threading
import time

from comune import archivio, percorsi
from comune.errori import Conflitto, ErroreSchema, ErroreUtente

from . import accesso, caricamenti

VIVO_S = 6
VECCHIO_S = 30          # un comando che nessuno ha preso per tanto così non apre più un microfono
SOLA_S = 90             # la prova dei livelli senza nessuno che guarda si chiude: una pagina nascosta chiede ancora ogni minuto
_serratura = threading.Lock()
_stato: dict | None = None
_visto = 0.0
_chiesto = 0.0                             # quando è arrivato il comando in attesa
_letto = time.monotonic()                  # ultima volta che la pagina Registra ha chiesto
_comando: dict | None = None
_numero = int(time.time() * 1000)          # mai uguale a quelli di prima di un riavvio


def _solo_casa() -> None:
    if accesso.DA_INTERNET:
        raise Conflitto("le schede audio si usano solo dal computer dello studio")


def _vivo() -> bool:
    return _stato is not None and time.monotonic() - _visto < VIVO_S


def battito(dati: dict) -> dict:
    global _stato, _visto, _comando, _numero
    _solo_casa()
    if not isinstance(dati, dict) or not isinstance(dati.get("schede"), list) or len(dati["schede"]) > 200:
        raise ErroreSchema([{"campo": "schede", "errore": "stato del ponte non valido"}])
    with _serratura:
        vecchio = not _vivo() and time.monotonic() - _chiesto > VECCHIO_S
        _stato, _visto = dati, time.monotonic()
        # tornato dopo essere stato spento: un microfono non si accende per un comando di allora
        if _comando and (dati.get("fatto") == _comando["id"] or (vecchio and _comando["azione"] in ("prova", "registra"))):
            _comando = None
        presa = dati.get("presa")
        if not _comando and isinstance(presa, dict) and not presa.get("registra") and time.monotonic() - _letto > SOLA_S:
            _numero += 1
            _comando = {"id": _numero, "azione": "ferma"}
        return {"comando": _comando}


def leggi() -> dict:
    global _letto
    if accesso.DA_INTERNET:
        return {"casa": False, "vivo": False}
    _letto = time.monotonic()
    try:
        libero = max(0, shutil.disk_usage(percorsi.AUDIO).free - caricamenti.MARGINE)      # quanto può ancora ricevere
    except OSError:
        libero = None
    with _serratura:
        return {"casa": True, "vivo": _vivo(), "libero_studio": libero, "in_attesa": _comando and _comando["azione"], **({"stato": _stato} if _vivo() else {})}


def _intero(v, nome: str, da: int, a: int) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not da <= v <= a:
        raise ErroreSchema([{"campo": nome, "errore": f"intero fra {da} e {a}"}])
    return v


def comanda(d: dict) -> dict:
    global _comando, _numero, _chiesto
    _solo_casa()
    ammessi = {"azione", "scheda", "uscita", "canali", "freq", "progetto_id", "nome", "resa_id"}
    if not isinstance(d, dict) or set(d) - ammessi or d.get("azione") not in ("prova", "registra", "ferma", "aggiorna", "rimanda"):
        raise ErroreSchema([{"campo": "azione", "errore": "comando non valido"}])
    c = {"azione": d["azione"]}
    if c["azione"] in ("prova", "registra"):
        c["scheda"], c["freq"] = _intero(d.get("scheda"), "scheda", 0, 9999), _intero(d.get("freq"), "freq", 8000, 384000)
        canali = d.get("canali")
        if not isinstance(canali, list) or not 1 <= len(canali) <= 64 or len({str(x) for x in canali}) != len(canali):
            raise ErroreSchema([{"campo": "canali", "errore": "scegli da 1 a 64 ingressi"}])
        c["canali"] = [_intero(x, "canali", 1, 64) for x in canali]
    if c["azione"] == "registra":
        c["progetto_id"] = archivio.progetto(archivio.id_valido(d.get("progetto_id")))["id"]
        nome = d.get("nome")
        if not isinstance(nome, str) or not nome.strip() or len(nome) > 110 or any(ord(x) < 32 or x in '\\/:*?"<>|' for x in nome):
            raise ErroreSchema([{"campo": "nome", "errore": "scrivi un nome, senza barre né simboli dei percorsi"}])
        c["nome"] = nome.strip()
        if d.get("resa_id") is not None:
            file, _ = archivio.resa_file(archivio.id_valido(d["resa_id"]))
            if file.suffix != ".wav":
                raise ErroreUtente("mentre registri si può ascoltare solo un mix in WAV")
            c["resa_id"], c["uscita"] = d["resa_id"], _intero(d.get("uscita", c["scheda"]), "uscita", 0, 9999)
    with _serratura:
        if not _vivo():
            raise Conflitto("il ponte delle schede audio è spento")
        if _comando and c["azione"] != "ferma":
            raise Conflitto("il ponte sta ancora eseguendo il comando di prima")
        _numero += 1
        _comando, _chiesto = {"id": _numero, **c}, time.monotonic()
        return {"id": _numero}
