"""Controllo di salute dei container: `python -m comune.salute pannello|operaio`. Esce con 0 se sta bene."""
import sys

BATTITO_MAX_S = 90


def pannello() -> bool:
    import urllib.request
    # il pannello accetta solo il suo indirizzo pubblico come Host
    r = urllib.request.Request("http://127.0.0.1:8000/api/salute", headers={"Host": "127.0.0.1:28484"})
    with urllib.request.urlopen(r, timeout=4) as risposta:
        return risposta.status == 200


def operaio() -> bool:
    from . import archivio
    eta = archivio.battito_eta("operaio")
    return eta is not None and eta < BATTITO_MAX_S


if __name__ == "__main__":
    try:
        bene = {"pannello": pannello, "operaio": operaio}[sys.argv[1]]()
    except Exception as e:      # qualunque guasto = non sta bene, col motivo nel registro di Docker
        print(type(e).__name__, e)
        bene = False
    sys.exit(0 if bene else 1)
