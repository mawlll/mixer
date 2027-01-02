"""Parametri di mix: la verità su nomi, limiti e predefiniti. Solo libreria standard.

Una descrizione ad albero (`PARAMETRI`) fa tutto: validazione, predefiniti ed esportazione per l'interfaccia.
Regole della validazione:
  - chiave ignota, tipo sbagliato, NaN, infinito, fuori limite = errore (mai taglio silenzioso);
  - chiave MANCANTE = predefinito (per le tracce: quello del ruolo). Il risultato è sempre completo;
  - un numero intero va bene dove serve un decimale; vero/falso e testo non sono mai numeri;
  - si raccolgono tutti gli errori (fino a TETTO_ERRORI), ognuno col suo campo.
Tutti i processori nascono spenti ma già regolati per il ruolo: un mix appena creato suona come le
registrazioni, e accendere un processore dà subito un punto di partenza sensato.
"""
import copy
import math
from collections.abc import Iterable, Mapping
from typing import Any

from .errori import ErroreSchema

VERSIONE = 1
FREQ_LAVORO = 48000              # Hz: ogni traccia, bus e resa
DURATA_MAX_BRANO_S = 86400.0     # 24 ore: solo un argine ai numeri assurdi, non un limite d'uso
ANTEPRIMA_MAX_S = 120.0
TRACCE_MAX = 64
AUTOMAZIONE_MAX_PUNTI = 2000
TETTO_ERRORI = 50
SPENTO_DB = -60.0                # una mandata o un fader a questo valore = silenzio, non -60 dB

BUS = ("voci", "batteria", "strumenti")
DESTINAZIONI = (*BUS, "master")
STILI = ("naturale", "calda", "moderna")
FORMATI = ("wav16", "wav24", "cd", "flac", "mp3", "tracce_zip")
FORMATI_DISCO = ("cd", "wav16_44", "wav24", "flac", "mp3")
FORMATI_CONVERTI = ("mp3", "m4a", "opus", "ogg", "flac", "wav16", "wav24", "wav32f")


# ------------------------------------------------------------------------------ mattoni della descrizione
def _n(nome: str, minimo: float, massimo: float, pred: float, unita: str = "", passo: float = 0.1,
       scala: str = "lin") -> dict:
    return {"tipo": "numero", "nome": nome, "min": float(minimo), "max": float(massimo), "predefinito": float(pred),
            "unita": unita, "passo": passo, "scala": scala}


def _b(nome: str, pred: bool = False) -> dict:
    return {"tipo": "si_no", "nome": nome, "predefinito": pred}


def _s(nome: str, valori: Iterable, pred) -> dict:
    return {"tipo": "scelta", "nome": nome, "valori": list(valori), "predefinito": pred}


def _id(nome: str) -> dict:
    """Numero di una riga dell'archivio."""
    return {"tipo": "id", "nome": nome, "predefinito": None}


def _o(nome: str, /, **campi: dict) -> dict:
    return {"tipo": "oggetto", "nome": nome, "campi": campi}


def _l(nome: str, massimo: int, elemento: dict, minimo: int = 0) -> dict:
    return {"tipo": "lista", "nome": nome, "min": minimo, "max": massimo, "elemento": elemento, "predefinito": []}


def _nullo(d: dict, pred=None) -> dict:
    return {**d, "nullo": True, "predefinito": pred}


def _obbligo(d: dict) -> dict:
    return {**d, "obbligatorio": True}


# ------------------------------------------------------------------------------ processori
TIPI_EQ = ("campana", "scaffale_basso", "scaffale_alto", "notch")


def _filtro(nome: str, minimo: float, massimo: float, freq: float) -> dict:
    return _o(nome, attivo=_b("Attivo"), freq=_n("Frequenza", minimo, massimo, freq, "Hz", 1, "log"),
              pendenza=_s("Pendenza (dB/ottava)", (12, 24), 12))


def _eq() -> dict:
    return _l("Equalizzatore", 8, _o(
        "Banda", attivo=_b("Attiva", True), tipo=_s("Tipo", TIPI_EQ, "campana"),
        freq=_n("Frequenza", 20, 20000, 1000, "Hz", 1, "log"), gain_db=_n("Guadagno", -18, 18, 0, "dB"),
        q=_n("Q", 0.1, 18, 1, "", 0.01, "log"),
        # dinamica: quando in quella zona il suono passa la soglia, la banda si sposta ancora fino a `din_db`. 0 = ferma
        din_db=_n("Si muove di", -18, 18, 0, "dB"), soglia_db=_n("Soglia", -60, 0, -30, "dB")))


def _compressore(comandato: bool = True) -> dict:
    d = _o("Compressore", attivo=_b("Attivo"), soglia_db=_n("Soglia", -60, 0, -18, "dB"),
              rapporto=_n("Rapporto", 1, 20, 2, ":1"), attacco_ms=_n("Attacco", 0.1, 200, 20, "ms", 0.1, "log"),
              rilascio_ms=_n("Rilascio", 5, 2000, 150, "ms", 1, "log"), ginocchio_db=_n("Ginocchio", 0, 24, 6, "dB"),
              trucco_db=_n("Recupero", -12, 24, 0, "dB"), mix=_n("Miscela", 0, 1, 1, "", 0.01),
              ascolta_da_hz=_n("Ascolta da", 0, 500, 0, "Hz", 1))      # solo il rivelatore; 0 = spento
    if comandato:       # il rivelatore ascolta un'altra traccia, com'è registrata: prima di filtri, volume e muto
        d["campi"]["comando_id"] = _nullo(_id("Comandato da"))
    return d


def _saturazione() -> dict:
    return _o("Saturazione", attivo=_b("Attiva"), tipo=_s("Tipo", ("nastro", "valvola", "morbida"), "nastro"),
              drive_db=_n("Spinta", 0, 24, 3, "dB"), mix=_n("Miscela", 0, 1, 0.5, "", 0.01))


TRACCIA = _o(
    "Traccia",
    gain_db=_n("Volume", SPENTO_DB, 24, 0, "dB"), pan=_n("Posizione", -1, 1, 0, "", 0.01),
    mute=_b("Muto"), solo=_b("Solo"), inverti_fase=_b("Inverti fase"),
    ritardo_ms=_n("Ritardo", -500, 500, 0, "ms", 0.01), larghezza=_n("Larghezza", 0, 2, 1, "", 0.01),
    bus=_s("Bus", DESTINAZIONI, "strumenti"),
    hpf=_filtro("Taglia bassi", 20, 2000, 80), lpf=_filtro("Taglia alti", 500, 20000, 16000), eq=_eq(),
    gate=_o("Gate", attivo=_b("Attivo"), soglia_db=_n("Soglia", -90, 0, -50, "dB"),
            riduzione_db=_n("Riduzione", 0, 80, 12, "dB"), attacco_ms=_n("Attacco", 0.1, 100, 2, "ms", 0.1, "log"),
            tenuta_ms=_n("Tenuta", 0, 1000, 80, "ms", 1), rilascio_ms=_n("Rilascio", 5, 3000, 200, "ms", 1, "log")),
    compressore=_compressore(),
    deesser=_o("De-esser", attivo=_b("Attivo"), freq=_n("Frequenza", 2000, 12000, 6500, "Hz", 10, "log"),
               soglia_db=_n("Soglia", -60, 0, -30, "dB"), max_db=_n("Riduzione massima", 0, 18, 6, "dB")),
    saturazione=_saturazione(),
    mandate=_o("Mandate", riverbero_db=_n("Riverbero", SPENTO_DB, 6, SPENTO_DB, "dB"),
               eco_db=_n("Eco", SPENTO_DB, 6, SPENTO_DB, "dB")),
    automazione=_l("Automazione del volume", AUTOMAZIONE_MAX_PUNTI, _o(
        "Punto", t=_obbligo(_n("Tempo", 0, DURATA_MAX_BRANO_S, 0, "s", 0.01)),
        db=_obbligo(_n("Volume", SPENTO_DB, 12, 0, "dB")))),
)


def _bus(nome: str) -> dict:
    return _o(nome, gain_db=_n("Volume", SPENTO_DB, 12, 0, "dB"), mute=_b("Muto"), solo=_b("Solo"), eq=_eq(), compressore=_compressore(),
              saturazione=_saturazione())


PARAMETRI = _o(
    "Mix",
    v=_s("Versione dello schema", (VERSIONE,), VERSIONE),
    tracce={"tipo": "mappa", "nome": "Tracce", "max": TRACCE_MAX, "elemento": TRACCIA},
    bus=_o("Bus", voci=_bus("Voci"), batteria=_bus("Batteria"), strumenti=_bus("Strumenti")),
    riverbero=_o("Riverbero", attivo=_b("Attivo", True), tipo=_s("Tipo", ("stanza", "sala", "piastra"), "stanza"),
                 decadimento_s=_n("Decadimento", 0.1, 10, 1.2, "s", 0.05, "log"),
                 predelay_ms=_n("Ritardo iniziale", 0, 200, 15, "ms", 1),
                 smorzamento_hz=_n("Smorzamento alti", 1000, 20000, 7000, "Hz", 10, "log"),
                 hpf_hz=_n("Taglia bassi", 20, 1000, 180, "Hz", 1, "log"),
                 livello_db=_n("Livello", SPENTO_DB, 12, 0, "dB")),
    eco=_o("Eco", attivo=_b("Attivo", True), tempo_ms=_n("Tempo", 1, 2000, 350, "ms", 1, "log"),
           ripetizioni=_n("Ripetizioni", 0, 0.95, 0.3, "", 0.01),
           lpf_hz=_n("Taglia alti", 500, 20000, 5000, "Hz", 10, "log"),
           livello_db=_n("Livello", SPENTO_DB, 12, 0, "dB"), pingpong=_b("Destra e sinistra")),
    master=_o("Master", eq=_eq(), compressore=_compressore(False), saturazione=_saturazione(),
              larghezza=_n("Larghezza", 0, 2, 1, "", 0.01),
              mono_sotto_hz=_n("Mono sotto", 0, 300, 0, "Hz", 1),
              abbina=_o("Abbina al riferimento", attivo=_b("Attivo"), riferimento_id=_nullo(_id("Riferimento")),
                        intensita=_n("Intensità", 0, 1, 0.5, "", 0.01)),
              limiter=_o("Limiter", attivo=_b("Attivo", True), tetto_db=_n("Tetto (picco vero)", -12, 0, -1, "dBTP"),
                         rilascio_ms=_n("Rilascio", 10, 1000, 100, "ms", 1, "log"),
                         bande=_s("Bande", (1, 3), 1)),     # 1 = com'erano tutte le versioni fatte prima
              dissolvenza=_o("Dissolvenze", inizio_s=_n("Entrata", 0, 60, 0, "s"), fine_s=_n("Uscita", 0, 60, 0, "s")),
              lufs=_nullo(_n("Volume percepito finale", -30, -6, -14, "LUFS"), -14.0)),
)

# ------------------------------------------------------------------------------ ruoli
# Per ogni ruolo solo ciò che cambia rispetto ai predefiniti generali di TRACCIA.
RUOLI: dict[str, dict[str, Any]] = {
    "cassa": {"nome": "Cassa", "bus": "batteria", "diversi": {
        "hpf": {"freq": 30.0}, "lpf": {"freq": 12000.0},
        "gate": {"soglia_db": -35.0, "riduzione_db": 18.0, "attacco_ms": 0.5, "tenuta_ms": 60.0, "rilascio_ms": 120.0},
        "compressore": {"soglia_db": -16.0, "rapporto": 4.0, "attacco_ms": 20.0, "rilascio_ms": 90.0}}},
    "rullante": {"nome": "Rullante", "bus": "batteria", "diversi": {
        "hpf": {"freq": 90.0},
        "gate": {"soglia_db": -38.0, "riduzione_db": 14.0, "attacco_ms": 0.5, "tenuta_ms": 80.0, "rilascio_ms": 150.0},
        "compressore": {"soglia_db": -16.0, "rapporto": 4.0, "attacco_ms": 12.0, "rilascio_ms": 120.0}}},
    "panoramici": {"nome": "Panoramici", "bus": "batteria", "diversi": {
        "hpf": {"freq": 200.0}, "compressore": {"soglia_db": -20.0, "rapporto": 2.0, "attacco_ms": 30.0, "rilascio_ms": 250.0}}},
    "batteria": {"nome": "Batteria", "bus": "batteria", "diversi": {
        "hpf": {"freq": 30.0}, "compressore": {"soglia_db": -18.0, "rapporto": 2.5, "attacco_ms": 30.0, "rilascio_ms": 120.0}}},
    "basso": {"nome": "Basso", "bus": "strumenti", "diversi": {
        "hpf": {"freq": 35.0}, "lpf": {"freq": 8000.0},
        "compressore": {"soglia_db": -20.0, "rapporto": 4.0, "attacco_ms": 25.0, "rilascio_ms": 180.0}}},
    "chitarra": {"nome": "Chitarra", "bus": "strumenti", "diversi": {
        "hpf": {"freq": 90.0}, "lpf": {"freq": 12000.0},
        "compressore": {"soglia_db": -18.0, "rapporto": 2.5, "attacco_ms": 20.0, "rilascio_ms": 160.0}}},
    "tastiera": {"nome": "Tastiera", "bus": "strumenti", "diversi": {
        "hpf": {"freq": 60.0}, "compressore": {"soglia_db": -20.0, "rapporto": 2.0, "attacco_ms": 25.0, "rilascio_ms": 200.0}}},
    "voce": {"nome": "Voce", "bus": "voci", "diversi": {
        "hpf": {"freq": 90.0}, "gate": {"soglia_db": -52.0, "riduzione_db": 10.0, "tenuta_ms": 200.0, "rilascio_ms": 300.0},
        "compressore": {"soglia_db": -22.0, "rapporto": 3.0, "attacco_ms": 8.0, "rilascio_ms": 120.0},
        "saturazione": {"tipo": "valvola"}}},
    "cori": {"nome": "Cori", "bus": "voci", "diversi": {
        "hpf": {"freq": 130.0}, "compressore": {"soglia_db": -24.0, "rapporto": 3.5, "attacco_ms": 8.0, "rilascio_ms": 150.0}}},
    "ambiente": {"nome": "Ambiente", "bus": "master", "diversi": {
        "hpf": {"freq": 120.0}, "lpf": {"freq": 14000.0}}},
    "mix_stereo": {"nome": "Mix stereo", "bus": "master", "diversi": {
        "hpf": {"freq": 30.0}, "lpf": {"freq": 18000.0},
        "compressore": {"soglia_db": -20.0, "rapporto": 1.5, "attacco_ms": 30.0, "rilascio_ms": 250.0, "ginocchio_db": 12.0}}},
    "altro": {"nome": "Altro", "bus": "strumenti", "diversi": {"hpf": {"freq": 40.0}}},
}
# come si chiamano le parti di Demucs da noi
RUOLO_DA_DEMUCS = {"drums": "batteria", "bass": "basso", "vocals": "voce", "other": "altro", "guitar": "chitarra",
                   "piano": "tastiera"}

# ------------------------------------------------------------------------------ parametri dei lavori
_RITAGLIO = _o("Ritaglio", sorgente_id=_obbligo(_id("Sorgente")), da=_n("Inizio", 0, 86400, 0, "s", 0.01),
               a=_nullo(_n("Fine", 0, 86400, 0, "s", 0.01)), ruolo=_s("Ruolo", RUOLI, "mix_stereo"),
               nome=_nullo({"tipo": "testo", "nome": "Nome", "max": 120}))

SCALETTA = {"titolo": _obbligo({"tipo": "testo", "nome": "Titolo del disco", "max": 120}),
            "artista": {"tipo": "testo", "nome": "Artista", "max": 120, "predefinito": ""},
            "formato": _s("Formato", FORMATI_DISCO, "cd"), "livelli": _s("Livelli fra i brani", ("come_sono", "pari"), "come_sono"),
            "brani": _obbligo(_l("Brani", 99, _o("Brano", versione_id=_obbligo(_id("Versione")), pausa_s=_n("Pausa prima", 0, 30, 2, "s", 0.1),
                                                 guadagno_db=_n("Livello", -12, 0, 0, "dB", 0.1)), 1))}

LAVORI: dict[str, dict] = {
    "analizza_sorgente": _o("Analisi", sorgente_id=_obbligo(_id("Sorgente"))),
    "trova_brani": _o("Trova brani", sorgente_id=_obbligo(_id("Sorgente")),
                      sensibilita=_n("Sensibilità", 0, 1, 0.5, "", 0.05),
                      durata_min_s=_n("Durata minima", 20, 600, 90, "s", 1),
                      durata_max_s=_n("Durata massima", 60, DURATA_MAX_BRANO_S, 900, "s", 1)),
    "crea_brano": _o("Crea brano", brano_id=_obbligo(_id("Brano")), ritagli=_obbligo(_l("Ritagli", TRACCE_MAX, _RITAGLIO, 1)),
                     allinea=_b("Allinea le sorgenti", True)),
    "separa": _o("Separa", traccia_id=_obbligo(_id("Traccia")), parti=_s("Parti", (4, 6), 4),
                 qualita=_s("Qualità", ("normale", "alta"), "normale")),
    "pulisci": _o("Pulisci", traccia_id=_obbligo(_id("Traccia")),
                  declip=_b("Ricostruisci i picchi tagliati"), clic=_b("Togli i clic"),
                  ronzio=_o("Ronzio", attivo=_b("Attivo"), freq=_s("Frequenza di rete", (50, 60), 50),
                            armoniche=_n("Armoniche", 1, 20, 8, "", 1)),
                  rumore=_o("Rumore", attivo=_b("Attivo"), metodo=_s("Metodo", ("spettrale", "voce"), "spettrale"),
                            riduzione_db=_n("Riduzione massima", 1, 40, 8, "dB"),
                            profilo_da=_nullo(_n("Inizio del solo rumore", 0, DURATA_MAX_BRANO_S, 0, "s", 0.01)),
                            profilo_a=_nullo(_n("Fine del solo rumore", 0, DURATA_MAX_BRANO_S, 0, "s", 0.01)))),
    "sottrai": _o("Sottrai", completo_id=_obbligo(_id("Traccia completa")), strumentale_id=_obbligo(_id("Traccia strumentale"))),
    "automix": _o("Mix automatico", brano_id=_obbligo(_id("Brano")),
                  stili=_l("Stili", len(STILI), _s("Stile", STILI, "naturale"), 1) | {"predefinito": list(STILI)},
                  riferimento_id=_nullo(_id("Riferimento")), usa_gusto=_b("Usa il mio gusto", True)),
    "rendi": _o("Rendi", versione_id=_obbligo(_id("Versione"))),
    "dividi_canali": _o("Dividi i canali", sorgente_id=_obbligo(_id("Sorgente")), modo=_s("Come", ("separati", "coppie"), "separati")),
    "dividi_stereo": _o("Dividi sinistra e destra", traccia_id=_obbligo(_id("Traccia"))),
    "converti": _o("Converti", sorgente_id=_obbligo(_id("Sorgente")), formato=_obbligo(_s("Formato", FORMATI_CONVERTI, "mp3")),
                   qualita=_s("Qualità", ("alta", "media", "bassa"), "alta"),
                   canali=_s("Canali", ("come_sono", "stereo", "mono", "separati", "coppie"), "come_sono"),
                   freq=_s("Frequenza", (0, 44100, 48000, 96000), 0), volume=_b("Volume uniforme")),
    "disco": _o("Disco", progetto_id=_obbligo(_id("Progetto")), **SCALETTA),
    "esporta": _o("Esporta", versione_id=_obbligo(_id("Versione")), formato=_obbligo(_s("Formato", FORMATI, "wav24"))),
}


# ------------------------------------------------------------------------------ predefiniti
def _predefinito(d: dict) -> Any:
    if d["tipo"] == "oggetto":
        return {k: _predefinito(c) for k, c in d["campi"].items()}
    if d["tipo"] == "mappa":
        return {}
    return copy.deepcopy(d.get("predefinito"))


def _fondi(base: dict, diversi: Mapping) -> dict:
    for k, v in diversi.items():
        if isinstance(v, Mapping):
            _fondi(base[k], v)
        else:
            base[k] = v
    return base


def predefiniti_traccia(ruolo: str) -> dict:
    """Parametri completi di una traccia nuova con quel ruolo."""
    if ruolo not in RUOLI:
        raise ErroreSchema([{"campo": "ruolo", "errore": "ruolo sconosciuto"}])
    r = RUOLI[ruolo]
    return _fondi(_predefinito(TRACCIA), {"bus": r["bus"], **r["diversi"]})


def predefiniti(ruoli: Mapping[int | str, str]) -> dict:
    """Parametri completi per un brano: {traccia_id: ruolo} -> mix neutro."""
    p = _predefinito(PARAMETRI)
    p["tracce"] = {str(i): predefiniti_traccia(r) for i, r in ruoli.items()}
    return p


# ------------------------------------------------------------------------------ validazione
def _corto(v: Any) -> str:
    try:
        t = repr(v)
    except ValueError:              # interi con migliaia di cifre
        return "numero enorme"
    return t if len(t) <= 40 else t[:37] + "..."


class _Validatore:
    def __init__(self) -> None:
        self.errori: list[dict[str, str]] = []

    def sbaglia(self, campo: str, testo: str) -> None:
        if len(self.errori) < TETTO_ERRORI:
            self.errori.append({"campo": campo, "errore": testo})

    def fine(self) -> None:
        if self.errori:
            raise ErroreSchema(self.errori)

    def valore(self, d: dict, v: Any, campo: str, base: Any = None) -> Any:
        """Il valore controllato. `base` = predefiniti da usare al posto di quelli generali (oggetti)."""
        if v is None:
            if d.get("nullo"):
                return None
            self.sbaglia(campo, "manca il valore")
            return None
        return getattr(self, "_" + d["tipo"])(d, v, campo, base)

    def _numero(self, d, v, campo, base):
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            self.sbaglia(campo, "serve un numero")
            return None
        if isinstance(v, float) and not math.isfinite(v):
            self.sbaglia(campo, "il numero non è valido")
            return None
        if v < d["min"] or v > d["max"]:
            self.sbaglia(campo, f"{_corto(v)} è fuori dai limiti ({d['min']:g}..{d['max']:g})")
            return None
        return float(v) + 0.0       # +0.0: niente «-0.0» nei file

    def _si_no(self, d, v, campo, base):
        if not isinstance(v, bool):
            self.sbaglia(campo, "serve vero o falso")
        return v

    def _scelta(self, d, v, campo, base):
        for buono in d["valori"]:
            if type(v) is type(buono) and v == buono or (
                    isinstance(v, float) and isinstance(buono, int) and v == buono):
                return buono
        self.sbaglia(campo, f"{_corto(v)} non è fra le scelte: " + ", ".join(map(str, d["valori"])))
        return None

    def _id(self, d, v, campo, base):
        if isinstance(v, bool) or not isinstance(v, int) or not 1 <= v < 2 ** 63:
            self.sbaglia(campo, "serve il numero di un elemento")
            return None
        return v

    def _testo(self, d, v, campo, base):
        if not isinstance(v, str):
            self.sbaglia(campo, "serve un testo")
            return None
        if len(v) > d["max"]:
            self.sbaglia(campo, f"testo troppo lungo (massimo {d['max']})")
        return v

    def _oggetto(self, d, v, campo, base):
        if not isinstance(v, Mapping):
            self.sbaglia(campo, "serve un oggetto")
            return None
        prefisso = campo + "." if campo else ""
        for k in v:
            if k not in d["campi"]:
                self.sbaglia(prefisso + str(k)[:60], "campo sconosciuto")
        fuori = {}
        for k, c in d["campi"].items():
            b = base.get(k) if isinstance(base, Mapping) else None
            if k in v:
                fuori[k] = self.valore(c, v[k], prefisso + k, b)
            elif c.get("obbligatorio"):
                self.sbaglia(prefisso + k, "manca il valore")
            else:
                fuori[k] = copy.deepcopy(b) if b is not None else _predefinito(c)
        return fuori

    def _lista(self, d, v, campo, base):
        if not isinstance(v, (list, tuple)):
            self.sbaglia(campo, "serve un elenco")
            return None
        if not d["min"] <= len(v) <= d["max"]:
            self.sbaglia(campo, f"servono da {d['min']} a {d['max']} elementi, ce ne sono {len(v)}")
            return None
        return [self.valore(d["elemento"], x, f"{campo}[{i}]") for i, x in enumerate(v)]


def valida(dati: Any, ruoli: Mapping[int | str, str]) -> dict:
    """Controlla i parametri di un mix e ne restituisce una copia completa.

    `ruoli` = {traccia_id: ruolo} delle tracce vere del brano: una traccia che non c'è è un errore,
    una che manca prende i predefiniti del ruolo. Solleva `ErroreSchema`.
    """
    val = _Validatore()
    if not isinstance(dati, Mapping):
        raise ErroreSchema([{"campo": "", "errore": "i parametri devono essere un oggetto"}])
    noti = {str(i): r for i, r in ruoli.items()}
    tracce = dati.get("tracce", {})
    fuori = val._oggetto(PARAMETRI | {"campi": {k: c for k, c in PARAMETRI["campi"].items() if k != "tracce"}},
                         {k: x for k, x in dati.items() if k != "tracce"}, "", None)
    fatte: dict[str, Any] = {}
    if not isinstance(tracce, Mapping):
        val.sbaglia("tracce", "serve un oggetto")
    else:
        for tid in tracce:
            if not isinstance(tid, str) or tid not in noti:
                val.sbaglia(f"tracce.{str(tid)[:40]}", "questa traccia non è nel brano")
        for tid, ruolo in noti.items():
            base = predefiniti_traccia(ruolo)
            if tid not in tracce:
                fatte[tid] = base
                continue
            t = val.valore(TRACCIA, tracce[tid], f"tracce.{tid}", base)
            fatte[tid] = t
            punti = t.get("automazione") if t else None
            if punti and all(p and p.get("t") is not None for p in punti):
                if any(b["t"] <= a["t"] for a, b in zip(punti, punti[1:])):
                    val.sbaglia(f"tracce.{tid}.automazione", "i punti devono essere in ordine di tempo, senza doppioni")
    for dove, chi, m in [(f"tracce.{i}", i, t) for i, t in fatte.items()] + [(f"bus.{b}", None, x) for b, x in (fuori.get("bus") or {}).items()]:
        da = ((m or {}).get("compressore") or {}).get("comando_id")
        if da is not None and (str(da) not in noti or str(da) == chi):
            val.sbaglia(f"{dove}.compressore.comando_id", "scegli un'altra traccia di questo brano")
    abbina = (fuori.get("master") or {}).get("abbina") or {}
    if abbina.get("attivo") is True and abbina.get("riferimento_id") is None and not val.errori:
        val.sbaglia("master.abbina.riferimento_id", "scegli il riferimento da imitare")
    val.fine()
    return {"v": fuori["v"], "tracce": fatte, **{k: fuori[k] for k in ("bus", "riverbero", "eco", "master")}}


def valida_lavoro(tipo: str, dati: Any) -> dict:
    """Controlla i parametri di un lavoro (vedi LAVORI) e li restituisce completi."""
    if not isinstance(tipo, str) or tipo not in LAVORI:
        raise ErroreSchema([{"campo": "tipo", "errore": "tipo di lavoro sconosciuto"}])
    val = _Validatore()
    p = val.valore(LAVORI[tipo], dati, "")
    val.fine()
    if tipo == "trova_brani" and p["durata_min_s"] >= p["durata_max_s"]:
        val.sbaglia("durata_max_s", "deve essere più lunga della durata minima")
    if tipo == "crea_brano":
        for i, r in enumerate(p["ritagli"]):
            if r["a"] is not None and not 1 <= r["a"] - r["da"] <= DURATA_MAX_BRANO_S:
                val.sbaglia(f"ritagli[{i}].a", "un brano dura da 1 secondo a 24 ore")
    if tipo == "pulisci":
        r = p["rumore"]
        if not (p["declip"] or p["clic"] or p["ronzio"]["attivo"] or r["attivo"]):
            val.sbaglia("", "scegli almeno una pulizia")
        if (r["profilo_da"] is None) != (r["profilo_a"] is None):
            val.sbaglia("rumore.profilo_a", "servono inizio e fine del tratto di solo rumore")
        elif r["profilo_da"] is not None and r["profilo_a"] - r["profilo_da"] < 0.3:
            val.sbaglia("rumore.profilo_a", "il tratto di solo rumore deve durare almeno 0,3 secondi")
    if tipo == "sottrai" and p["completo_id"] == p["strumentale_id"]:
        val.sbaglia("strumentale_id", "servono due tracce diverse")
    if tipo == "automix" and len(set(p["stili"])) != len(p["stili"]):
        val.sbaglia("stili", "ogni stile una volta sola")
    val.fine()
    return p


def valida_scaletta(dati: Any) -> dict:
    val = _Validatore()
    p = val.valore(_o("Scaletta", **SCALETTA), dati, "")
    val.fine()
    return p


def riallinea(parametri: Mapping, ruoli: Mapping[int | str, str]) -> dict:
    """Adatta una versione salvata alle tracce di adesso, poi la convalida.

    Le tracce cancellate si tolgono; quelle nate dopo (parti separate, copie pulite) entrano coi predefiniti
    ma MUTE: altrimenti una versione vecchia raddoppierebbe il suono che c'era già.
    """
    noti = {str(i): r for i, r in ruoli.items()}
    vecchie = parametri.get("tracce", {})
    p = {**parametri, "tracce": {t: v for t, v in vecchie.items() if t in noti}}
    for tid, ruolo in noti.items():
        if tid not in vecchie:
            p["tracce"][tid] = {**predefiniti_traccia(ruolo), "mute": True}
    for gruppo in ("tracce", "bus"):        # chi era comandato da una traccia cancellata torna ad ascoltare sé stesso
        p[gruppo] = {k: ({**m, "compressore": {**m["compressore"], "comando_id": None}}
                         if str((m.get("compressore") or {}).get("comando_id") or "") not in ("", *noti) else m)
                     for k, m in (p.get(gruppo) or {}).items()}
    return valida(p, noti)


# ------------------------------------------------------------------------------ esportazione
def esporta() -> dict:
    """Tutto quello che serve all'interfaccia (GET /api/schema). Solo tipi JSON."""
    vuoto = predefiniti({})
    return copy.deepcopy({
        "v": VERSIONE,
        "parametri": PARAMETRI,
        "ruoli": {k: {"nome": r["nome"], "bus": r["bus"], "predefiniti": predefiniti_traccia(k)} for k, r in RUOLI.items()},
        "predefiniti": {k: vuoto[k] for k in ("bus", "riverbero", "eco", "master")},
        "lavori": LAVORI,
        "limiti": {"freq_lavoro": FREQ_LAVORO, "durata_max_brano_s": DURATA_MAX_BRANO_S, "anteprima_max_s": ANTEPRIMA_MAX_S,
                   "tracce_max": TRACCE_MAX, "spento_db": SPENTO_DB},
        "stili": list(STILI), "formati": list(FORMATI),
    })
