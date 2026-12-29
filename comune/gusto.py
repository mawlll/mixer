"""Il gusto dell'utente: di quanto ritocca, in media, quello che fa il mix automatico.

Si registra in due momenti (li chiama il pannello, senza lavori né attese):
  - `dopo_salvataggio(id)`: una versione manuale che discende da una automatica -> differenza dall'automatica;
  - `dopo_preferita(id)`: scelta una automatica fra quelle nate insieme -> metà della differenza dalla media delle
    altre (scegliere dice meno di correggere); scelta una manuale -> come il salvataggio.
Lo stato si legge con `leggi()`, l'automix applica `leggi()[ruolo][parametro]["valore"]`.
"""
import statistics

from . import archivio, schema
from .filtri import risposta_eq_db

# parametro -> (unità, tetto dello scarto applicato)
PARAMETRI = {"volume_db": ("dB", 4.0), "bassi_db": ("dB", 4.0), "medi_db": ("dB", 4.0), "alti_db": ("dB", 4.0),
             "riverbero_db": ("dB", 6.0), "eco_db": ("dB", 6.0), "larghezza": ("", 0.4)}
FREQ_TONO = {"bassi_db": 100.0, "medi_db": 1000.0, "alti_db": 8000.0}
PRUDENZA = 3                    # con n osservazioni il peso è n/(n+PRUDENZA): una sola conta un quarto
SCARTO_MIN = {"larghezza": 0.02}   # sotto non è una scelta; per i dB vale 0,2


def _tratti(canale: dict) -> dict[str, float]:
    """Quello che si confronta di una traccia o del master."""
    t = {k: risposta_eq_db(canale["eq"], f) for k, f in FREQ_TONO.items()}
    t["larghezza"] = canale["larghezza"]
    for k in ("riverbero_db", "eco_db"):
        if "mandate" in canale and canale["mandate"][k] > schema.SPENTO_DB:
            t[k] = canale["mandate"][k]
    if "gain_db" in canale and not canale["mute"] and canale["gain_db"] > schema.SPENTO_DB:
        t["volume_db"] = canale["gain_db"]
    return t


def scarti(base: dict, scelta: dict, ruoli: dict[int, str]) -> dict[tuple[str, str], float]:
    """Differenze per ruolo fra due serie di parametri completi (più tracce dello stesso ruolo: media).
    Il volume è relativo: alzare tutto insieme non è un gusto. Ruolo «master» = canale master."""
    grezzi: dict[tuple[str, str], list[float]] = {}
    volumi: dict[str, tuple[str, float]] = {}
    for tid, ruolo in {str(i): r for i, r in ruoli.items()}.items():
        if tid not in base["tracce"] or tid not in scelta["tracce"]:
            continue
        a, b = _tratti(base["tracce"][tid]), _tratti(scelta["tracce"][tid])
        for k in a.keys() & b.keys():
            if k == "volume_db":
                volumi[tid] = (ruolo, b[k] - a[k])
            else:
                grezzi.setdefault((ruolo, k), []).append(b[k] - a[k])
    if len(volumi) > 1:
        comune = statistics.median(v for _, v in volumi.values())
        for ruolo, v in volumi.values():
            grezzi.setdefault((ruolo, "volume_db"), []).append(v - comune)
    a, b = _tratti(base["master"]), _tratti(scelta["master"])
    for k in a.keys() & b.keys():
        grezzi[("master", k)] = [b[k] - a[k]]
    medie = {k: statistics.fmean(v) for k, v in grezzi.items()}
    return {k: v for k, v in medie.items() if abs(v) >= SCARTO_MIN.get(k[1], 0.2)}


def dopo_salvataggio(versione_id: int) -> bool:
    """Vero se ha imparato qualcosa."""
    with archivio.transazione():
        v = archivio.versione(versione_id)
        if v["origine"] == "auto":
            return False
        padre, visti = v["padre_id"], set()
        while padre is not None and padre not in visti:
            visti.add(padre)
            try:
                p = archivio.versione(padre)
            except archivio.NonTrovato:
                return False
            if p["origine"] == "auto":
                # una catena di ritocchi conta una volta sola: vale l'ultimo, non tutti i passaggi
                for intermedia in visti - {padre}:
                    archivio.gusto_scrivi(intermedia, {})
                s = scarti(p["parametri"], v["parametri"], archivio.ruoli(v["brano_id"]))
                archivio.gusto_scrivi(versione_id, s)
                return bool(s)
            padre = p["padre_id"]
        return False


def dopo_preferita(versione_id: int) -> bool:
    with archivio.transazione():
        v = archivio.versione(versione_id)
        if v["origine"] != "auto":
            return dopo_salvataggio(versione_id)
        sorelle = [archivio.versione(x["id"]) for x in archivio.versioni(v["brano_id"])
                   if x["origine"] == "auto" and x["lavoro_id"] == v["lavoro_id"] and x["lavoro_id"] is not None and x["id"] != versione_id]
        if not sorelle:
            return False
        ruoli = archivio.ruoli(v["brano_id"])
        somma: dict[tuple[str, str], float] = {}
        for s in sorelle:
            archivio.gusto_scrivi(s["id"], {})       # se prima preferiva un'altra delle tre, non vale più
            for k, x in scarti(s["parametri"], v["parametri"], ruoli).items():
                somma[k] = somma.get(k, 0.0) + x / len(sorelle) / 2
        archivio.gusto_scrivi(versione_id, somma)
        return bool(somma)


def leggi() -> dict[str, dict[str, dict]]:
    """{ruolo: {parametro: {"valore": da applicare, "mediana": grezza, "osservazioni": n, "unita": "dB"}}}."""
    gruppi: dict[tuple[str, str], list[float]] = {}
    for ruolo, parametro, x in archivio.gusto_righe():
        if parametro in PARAMETRI:
            gruppi.setdefault((ruolo, parametro), []).append(x)
    fuori: dict[str, dict[str, dict]] = {}
    for (ruolo, parametro), v in sorted(gruppi.items()):
        unita, tetto = PARAMETRI[parametro]
        m = statistics.median(v)
        valore = max(-tetto, min(tetto, m * len(v) / (len(v) + PRUDENZA)))
        fuori.setdefault(ruolo, {})[parametro] = {"valore": round(valore, 2), "mediana": round(m, 2), "osservazioni": len(v), "unita": unita}
    return fuori


def azzera() -> int:
    return archivio.gusto_azzera()
