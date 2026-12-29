"""Nome e parola per entrare da internet. Si mettono solo dal pannello di casa (127.0.0.1): mai una parola di partenza
uguale per tutti, perché su un indirizzo pubblico la cambierebbe il primo che passa. Nel volume resta solo l'impronta."""
import hashlib
import json
import os
import re
import secrets

from comune import percorsi
from comune.errori import ErroreSchema


DA_INTERNET = False      # vero solo nel processo del cancello: lì non si cambia niente


def _file():
    return percorsi.DATI / "accesso.json"


def impronta(parola: str, sale: bytes) -> bytes:
    return hashlib.scrypt(parola.encode(), salt=sale, n=2 ** 15, r=8, p=1, maxmem=64 * 2 ** 20)


def versione() -> int:
    """Cambia a ogni modifica; 0 = nessuno può entrare."""
    try:
        return _file().stat().st_mtime_ns
    except OSError:
        return 0


def leggi() -> tuple[str, bytes, bytes] | None:
    """(nome, sale, impronta), o None se manca o è rovinato: allora non entra nessuno."""
    try:
        d = json.loads(_file().read_text("utf-8"))
        nome, sale, atteso = d["nome"], bytes.fromhex(d["sale"]), bytes.fromhex(d["impronta"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return (nome, sale, atteso) if isinstance(nome, str) and nome and len(sale) >= 16 and len(atteso) == 64 else None


def _solo_casa():
    if DA_INTERNET:
        raise ErroreSchema([{"campo": "", "errore": "nome e password si cambiano solo dal computer dello studio"}])


def imposta(nome, parola) -> None:
    _solo_casa()
    errori = []
    if not isinstance(nome, str) or not re.fullmatch(r"[A-Za-z0-9._-]{3,60}", nome):
        errori.append({"campo": "nome", "errore": "da 3 a 60 fra lettere, numeri, punto e trattino"})
    if not isinstance(parola, str) or not 12 <= len(parola) <= 200:
        errori.append({"campo": "password", "errore": "servono almeno 12 caratteri"})
    elif len(set(parola)) < 5 or (isinstance(nome, str) and parola.lower() == nome.lower()):
        errori.append({"campo": "password", "errore": "troppo facile da indovinare"})
    if errori:
        raise ErroreSchema(errori)
    sale = secrets.token_bytes(16)
    tmp = _file().with_name(f".accesso-{secrets.token_hex(4)}")
    try:
        with open(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump({"nome": nome, "sale": sale.hex(), "impronta": impronta(parola, sale).hex()}, f)
        os.replace(tmp, _file())
    finally:
        tmp.unlink(missing_ok=True)


def togli() -> None:
    _solo_casa()
    _file().unlink(missing_ok=True)
