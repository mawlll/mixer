"""Il guscio di tutte le risposte: chi può chiamare, e quali intestazioni escono SEMPRE.

È ASGI puro e sta all'esterno di tutto il resto (vedi app.py), così le intestazioni ci sono anche su 403, 404,
413 e 500. Lo studio non ha password: lo difende il fatto che risponde solo a sé stesso.
  - Host diverso dal nostro = 403: un sito che punta il suo nome su 127.0.0.1 (DNS rebinding) non legge nulla;
  - Origin estraneo su una modifica = 403; richieste all'API che il browser dice nate da un'altra pagina = 403.
"""
import json
import logging

from starlette.datastructures import MutableHeaders
from starlette.requests import ClientDisconnect
from starlette.types import ASGIApp, Message, Receive, Scope, Send

registro = logging.getLogger("mixaggio.pannello")

CSP = "; ".join((
    "default-src 'none'",
    "script-src 'self'",                    # anche i moduli AudioWorklet
    "worker-src 'self'",
    "style-src 'self'",
    "style-src-attr 'unsafe-inline'",       # solo l'attributo style (posizioni e misure disegnate), mai <style>
    "img-src 'self' data: blob:",
    "media-src 'self' blob:",
    "font-src 'self'",
    "connect-src 'self'",
    "manifest-src 'self'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-ancestors 'none'",
))
INTESTAZIONI = {
    "content-security-policy": CSP,
    "x-content-type-options": "nosniff",
    "referrer-policy": "same-origin",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=(), bluetooth=(), display-capture=()",
    "cross-origin-resource-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "x-frame-options": "DENY",
}
LETTURE = ("GET", "HEAD", "OPTIONS")


def _tutte(scope: Scope, nome: bytes) -> list[str]:
    return [v.decode("latin-1").strip().lower() for k, v in scope["headers"] if k == nome]


class Sicurezza:
    def __init__(self, app: ASGIApp, ospiti: frozenset[str]):
        self.app = app
        self.ospiti = ospiti

    def rifiuto(self, scope: Scope) -> str | None:
        ospite = _tutte(scope, b"host")
        if len(ospite) != 1 or ospite[0] not in self.ospiti:
            return "indirizzo non ammesso"
        # l'origine deve essere proprio la pagina servita da questo indirizzo, non un'altra porta del PC
        origine = _tutte(scope, b"origin")
        if scope["method"] not in LETTURE and origine and origine != [f"http://{ospite[0]}"]:
            return "richiesta arrivata da un'altra pagina"
        da = _tutte(scope, b"sec-fetch-site")
        if da and da[0] not in ("same-origin", "none") and (scope["method"] not in LETTURE or scope["path"].startswith("/api")):
            return "richiesta arrivata da un'altra pagina"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":         # qui non esistono WebSocket
            await send({"type": "websocket.close", "code": 1008})
            return
        partita = False

        async def manda(m: Message) -> None:
            nonlocal partita
            if m["type"] == "http.response.start":
                partita = True
                h = MutableHeaders(scope=m)
                for k, v in INTESTAZIONI.items():
                    h[k] = v
                h.setdefault("cache-control", "no-store" if scope["path"].startswith("/api") else "no-cache")
            await send(m)

        async def rispondi(codice: int, testo: str) -> None:
            corpo = json.dumps({"errore": testo}).encode()
            await manda({"type": "http.response.start", "status": codice, "headers": [
                (b"content-type", b"application/json"), (b"content-length", str(len(corpo)).encode())]})
            await manda({"type": "http.response.body", "body": b"" if scope["method"] == "HEAD" else corpo})

        if perche := self.rifiuto(scope):
            await rispondi(403, perche)
            return
        try:
            await self.app(scope, receive, manda)
        except ClientDisconnect:
            return                          # chi chiedeva se n'è andato
        except Exception:
            registro.exception("errore imprevisto: %s %s", scope["method"], ascii(scope["path"])[:200])
            if partita:
                raise                       # risposta già a metà: uvicorn chiude la connessione, così si vede che è monca
            await rispondi(500, "qualcosa è andato storto nel pannello: riprova. Il dettaglio è nel registro")
