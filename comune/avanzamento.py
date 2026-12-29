"""Un solo richiamo per progresso e annullo.

Le funzioni lunghe del motore ricevono `avanza` e lo chiamano almeno ogni 2 secondi con una frazione 0..1.
Se l'utente ha annullato, la chiamata solleva `Annullato`: chi lavora non deve controllare altro, solo
lasciar passare l'eccezione (e togliere i file a metà, cosa che `percorsi.scrittura_atomica` fa da sé).
"""
import time
from collections.abc import Callable

from .errori import Annullato

Avanza = Callable[..., None]        # avanza(frazione: float, messaggio: str = "") -> None


def muto(frazione: float, messaggio: str = "") -> None:
    """Per le prove e per chi non ha un lavoro da aggiornare."""


def fetta(avanza: Avanza, da: float, a: float) -> Avanza:
    """Un `avanza` per una fase che occupa solo il tratto da..a del lavoro intero."""
    def dentro(frazione: float, messaggio: str = "") -> None:
        avanza(da + (a - da) * min(1.0, max(0.0, frazione)), messaggio)
    return dentro


class AvanzaLavoro:
    """`avanza` collegato a un lavoro dell'archivio. Scrive al massimo ogni `passo_s` secondi
    (o subito, se cambia il messaggio) e non torna mai indietro col progresso."""

    def __init__(self, lavoro_id: int, passo_s: float = 0.5):
        self.lavoro_id = lavoro_id
        self.passo_s = passo_s
        self._ultimo = 0.0
        self._frazione = 0.0
        self._messaggio: str | None = None

    def __call__(self, frazione: float, messaggio: str = "") -> None:
        from . import archivio
        self._frazione = max(self._frazione, min(1.0, max(0.0, float(frazione))))
        adesso = time.monotonic()
        nuovo = bool(messaggio) and messaggio != self._messaggio
        if not nuovo and adesso - self._ultimo < self.passo_s:
            return
        self._ultimo = adesso
        if messaggio:
            self._messaggio = messaggio
        if not archivio.lavoro_progresso(self.lavoro_id, self._frazione, messaggio or None):
            raise Annullato()
