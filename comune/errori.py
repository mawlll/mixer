"""Errori che si possono mostrare all'utente: il testo è già in italiano e senza percorsi interni."""


class ErroreUtente(Exception):
    """Base: `str(e)` si può mostrare. `codice` è lo stato HTTP che il pannello restituisce."""
    codice = 400


class NonTrovato(ErroreUtente):
    codice = 404


class Conflitto(ErroreUtente):
    """Lo stato è cambiato nel frattempo, o l'operazione adesso non si può fare."""
    codice = 409


class ErroreSchema(ErroreUtente, ValueError):
    """Valori non validi. `errori` = elenco di {"campo": "tracce.12.pan", "errore": "testo"}."""
    codice = 422

    def __init__(self, errori: list[dict[str, str]]):
        self.errori = errori
        primo = errori[0]
        altri = f" (e altri {len(errori) - 1})" if len(errori) > 1 else ""
        super().__init__(f"{primo['campo']}: {primo['errore']}{altri}" if primo["campo"] else primo["errore"] + altri)


class ErrorePercorso(ErroreUtente, ValueError):
    codice = 400


class ErroreLavoro(ErroreUtente):
    """Il lavoro non può finire per un motivo spiegabile (file illeggibile, audio troppo corto...)."""


class Annullato(Exception):
    """L'utente ha annullato il lavoro. Non è un errore: si pulisce e si esce."""
