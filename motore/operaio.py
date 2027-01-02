"""L'operaio: prende i lavori dalla coda, uno per volta, e li esegue.

    python -m motore.operaio                il ciclo (quello del container)
    python -m motore.operaio --lavoro 12    un lavoro solo: lo lancia il ciclo, non le persone

Ogni lavoro gira in un processo a parte: finito, la memoria torna tutta al PC; se il sistema lo uccide perché la
memoria è finita, o una libreria cade, il ciclo resta in piedi e l'utente legge perché. I moduli pesanti si
caricano solo nel lavoro che li usa. Progresso, annullo e spegnimento passano tutti da `avanza`.
"""
import contextlib
import functools
import logging
import os
import signal
import subprocess
import sys
import threading
import time
import zipfile
from collections.abc import Callable, Iterator
from pathlib import Path

from comune import archivio, gusto, percorsi, schema
from comune.avanzamento import Avanza, AvanzaLavoro, fetta
from comune.errori import Annullato, ErroreLavoro, ErroreUtente

registro = logging.getLogger("operaio")
NOME = "operaio"
BATTITO_S = 15
ATTESA_CODA_S = 1.0
ATTESA_SEMAFORO_S = 3.0
PAZIENZA_ANNULLO_S = 45         # un passo che non risponde all'annullo per tanto viene chiuso di forza
PAZIENZA_SPEGNIMENTO_S = 22     # docker ne concede 30 in tutto
SEMAFORO = os.environ.get("SEMAFORO_GPU", "")      # facoltativo: cartella col semaforo.py condiviso fra più programmi pesanti

_ferma = threading.Event()
Registra = Callable[[], dict]   # l'ultimo passo: scrive nell'archivio e torna il risultato


class Spegnimento(BaseException):
    """Il container si spegne: si lascia tutto e il lavoro torna in coda. Non è una Exception, così nessun
    `except Exception` delle librerie la trattiene."""


def _avanza_di(lavoro_id: int) -> Avanza:
    vero = AvanzaLavoro(lavoro_id)

    def avanza(frazione: float, messaggio: str = "") -> None:
        if _ferma.is_set():
            raise Spegnimento()
        vero(frazione, messaggio)
    return avanza


# ------------------------------------------------------------------------------ i lavori
def _analizza_sorgente(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import analisi, io_audio
    s = archivio.sorgente(lavoro["parametri"]["sorgente_id"])
    dopo = avanza
    if s["stato"] == "da_copiare":
        _copia_da_disco(s, fetta(avanza, 0.0, 0.35))
        dopo = fetta(avanza, 0.35, 1.0)
    originale = archivio.sorgente_file(s["id"], lavoro=False)
    info = io_audio.sonda(originale)
    wav = cartella / "lavoro.wav"
    info["durata_s"] = io_audio.decodifica(originale, wav, avanza=fetta(dopo, 0.0, 0.45))
    disegno = analisi.picchi(wav, avanza=fetta(dopo, 0.45, 0.55))
    misure = analisi.analizza(wav, avanza=fetta(dopo, 0.55, 1.0))
    if info["canali"] > 2:
        misure["avvisi"] = [*misure.get("avvisi", []), {"livello": "info", "testo": f"La registrazione ha {info['canali']} canali: qui si "
                            "ascolta il loro miscuglio in stereo. Per lavorarli uno per uno usa «Dividi i canali»."}]
    manca = io_audio.troncato(originale, info, info["durata_s"])
    if manca:
        quanto = f"{manca / 60:.0f} minuti" if manca >= 90 else f"{manca:.0f} secondi" if manca >= 1.5 else "un secondo"
        misure["avvisi"] = [{"livello": "grave", "testo": f"Il file è troncato: mancano circa {quanto} in fondo. Se hai "
                             "l'originale intero, copialo di nuovo."}, *misure.get("avvisi", [])]

    def registra() -> dict:
        dest = percorsi.file_lavoro(s["progetto_id"], s["id"])
        os.replace(disegno, percorsi.file_picchi(dest))
        os.replace(wav, dest)
        if not archivio.sorgente_analizzata(s["id"], info, misure):
            raise ErroreLavoro("la sorgente è cambiata nel frattempo: riprova l'analisi")
        return {"sorgente_id": s["id"]}
    return registra


def _copia_da_disco(s: dict, avanza: Avanza) -> None:
    """Copia l'originale in /audio, che da lì in poi è l'unico che si legge. /sorgenti è in sola lettura."""
    from . import io_audio
    if not percorsi.SORGENTI.is_dir() or not any(percorsi.SORGENTI.iterdir()):
        raise ErroreLavoro("il disco delle registrazioni non è collegato")
    da = percorsi.sorgente_disco(s["percorso_origine"])
    dest = percorsi.file_originale(s["progetto_id"], s["id"], da.name)
    for avanzo in dest.parent.glob(".*-originale.*"):       # copie rimaste a metà per un'interruzione brusca
        avanzo.unlink()
    totale = da.stat().st_size
    if not totale:
        raise ErroreLavoro("il file è vuoto")
    io_audio.spazio_libero(dest.parent, totale)
    copiati = 0
    try:
        with percorsi.scrittura_atomica(dest) as tmp:
            with open(da, "rb") as f, open(tmp, "wb") as g:
                while pezzo := f.read(4 * 1024 * 1024):
                    g.write(pezzo)
                    copiati += len(pezzo)
                    avanza(copiati / totale, "copio il file")
                g.flush()
                os.fsync(g.fileno())
            if copiati != totale:
                raise ErroreLavoro("il file è cambiato durante la copia: riprova")
    except OSError as e:
        if io_audio.disco_pieno(e):
            raise
        raise ErroreLavoro("il disco delle registrazioni non risponde: riprova") from e
    archivio.sorgente_copiata(s["id"], copiati)


def _trova_brani(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import brani
    p = lavoro["parametri"]
    r = brani.trova(archivio.sorgente_file(p["sorgente_id"]), p["sensibilita"], p["durata_min_s"], p["durata_max_s"], avanza=avanza)
    return lambda: r


def _crea_brano(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import brani
    p = lavoro["parametri"]
    sorgenti = {i: {"percorso": archivio.sorgente_file(i), "nome": archivio.sorgente(i)["nome"]}
                for i in {r["sorgente_id"] for r in p["ritagli"]}}
    nuove, durata_s, allineamento = brani.ritaglia(p["ritagli"], sorgenti, cartella, p["allinea"], avanza=avanza)

    def registra() -> dict:
        fatte = archivio.brano_pronto(p["brano_id"], nuove, durata_s, allineamento)
        return {"brano_id": p["brano_id"], "tracce": [t["id"] for t in fatte]}
    return registra


def _traccia_nuova(file: Path, nome: str, ruolo: str, origine: str, madre: dict, dettagli: dict, avanza: Avanza) -> dict:
    """Completa una traccia appena scritta: forma d'onda e misure."""
    from . import analisi, io_audio
    analisi.picchi(file, avanza=fetta(avanza, 0.0, 0.4))
    misure = analisi.misura_traccia(io_audio.leggi(file))
    avanza(1.0)
    return {"file": file, "nome": percorsi.nome_pulito(nome), "ruolo": ruolo, "origine": origine, "madre_id": madre["id"],
            "sorgente_id": madre["sorgente_id"], "dettagli": {**misure, **dettagli}}


def _registra_tracce(brano_id: int, nuove: list[dict]) -> Registra:
    def registra() -> dict:
        return {"brano_id": brano_id, "tracce": [t["id"] for t in archivio.tracce_aggiungi(brano_id, nuove)]}
    return registra


def _separa(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    p = lavoro["parametri"]
    madre = archivio.traccia(p["traccia_id"])
    file = archivio.traccia_file(madre["id"])
    with _posto_in_memoria(lavoro["id"], avanza):
        from . import separa
        parti = separa.separa(file, cartella, p["parti"], p["qualita"], avanza=fetta(avanza, 0.0, 0.93))
    n = len(parti)
    nuove = [_traccia_nuova(v["file"], f"{v['nome']} (da {madre['nome']})", v["ruolo"], "separazione", madre, v["dettagli"],
                            fetta(avanza, 0.93 + 0.07 * i / n, 0.93 + 0.07 * (i + 1) / n)) for i, v in enumerate(parti)]
    return _registra_tracce(madre["brano_id"], nuove)


def _pulisci(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import pulizia
    p = lavoro["parametri"]
    madre = archivio.traccia(p["traccia_id"])
    uscita = cartella / "pulita.wav"
    fatto = pulizia.pulisci(archivio.traccia_file(madre["id"]), uscita, p, avanza=fetta(avanza, 0.0, 0.92))
    nuova = _traccia_nuova(uscita, f"{madre['nome']} (pulita)", madre["ruolo"], "pulizia", madre, {"pulizia": fatto}, fetta(avanza, 0.92, 1.0))
    return _registra_tracce(madre["brano_id"], [nuova])


def _sottrai(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import separa
    p = lavoro["parametri"]
    completo, strumentale = archivio.traccia(p["completo_id"]), archivio.traccia(p["strumentale_id"])
    uscita = cartella / "voce.wav"
    r = separa.sottrai(archivio.traccia_file(completo["id"]), archivio.traccia_file(strumentale["id"]), uscita, avanza=fetta(avanza, 0.0, 0.92))
    nome = f"Voce ({completo['nome']} meno {strumentale['nome']})" if r["credibile"] else f"Differenza non riuscita ({completo['nome']})"
    # solo una sottrazione riuscita prende il posto della traccia completa nei mix (figlia della madre)
    nuova = _traccia_nuova(uscita, nome, "voce" if r["credibile"] else "altro", "sottrazione", completo, {"sottrazione": r}, fetta(avanza, 0.92, 1.0))
    if not r["credibile"]:
        nuova["madre_id"] = None
    return _registra_tracce(completo["brano_id"], [nuova])


def _dividi_canali(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import converti
    p = lavoro["parametri"]
    parti = converti.dividi(archivio.sorgente_file(p["sorgente_id"], lavoro=False), cartella, p["modo"], avanza=avanza)
    return lambda: {"sorgente_id": p["sorgente_id"], "sorgenti": [s["id"] for s in archivio.sorgenti_dai_canali(p["sorgente_id"], parti)]}


def _dividi_stereo(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import io_audio
    madre = archivio.traccia(lavoro["parametri"]["traccia_id"])
    x = io_audio.leggi(archivio.traccia_file(madre["id"]))
    if x.shape[1] != 2:
        raise ErroreLavoro("la traccia è mono: non c'è niente da dividere")
    nuove = []
    for i, lato in enumerate(("sinistra", "destra")):
        f = cartella / f"{lato}.wav"
        io_audio.scrivi(f, x[:, i:i + 1])
        nuove.append(_traccia_nuova(f, f"{madre['nome']}, {lato}", madre["ruolo"], "separazione", madre, {"lato": lato},
                                    fetta(avanza, i / 2, (i + 1) / 2)))
    return _registra_tracce(madre["brano_id"], nuove)


def _converti(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import converti
    p = lavoro["parametri"]
    s = archivio.sorgente(p["sorgente_id"])
    nome = s["nome"].rsplit(".", 1)[0] or s["nome"]
    file, dettagli = converti.converti(archivio.sorgente_file(s["id"], lavoro=False), cartella, nome, p, s["analisi"], avanza=avanza)
    byte = file.stat().st_size

    def registra() -> dict:
        archivio.convertito(lavoro["id"], file)
        return {"sorgente_id": s["id"], "byte": byte, **dettagli}
    return registra


def _automix(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import automatico
    p = lavoro["parametri"]
    tracce = [{**t, "percorso": archivio.traccia_file(t["id"])} for t in archivio.tracce(p["brano_id"])]
    if not tracce:
        raise ErroreLavoro("il brano non ha tracce")
    rif = p["riferimento_id"]
    fatte = automatico.automix(tracce, p["stili"], None if rif is None else archivio.sorgente_file(rif), rif,
                               gusto.leggi() if p["usa_gusto"] else None, avanza=avanza)

    def registra() -> dict:
        return {"brano_id": p["brano_id"], "versioni": [
            archivio.versione_crea(p["brano_id"], v["parametri"], v["nome"], origine="auto", motivi=v["motivi"], stile=v["stile"],
                                   lavoro_id=lavoro["id"])["id"] for v in fatte]}
    return registra


def _file_tracce(versione: dict) -> dict[int, Path]:
    from . import mixer
    file = {t["id"]: archivio.traccia_file(t["id"]) for t in archivio.tracce(versione["brano_id"])}
    if not file:
        raise ErroreLavoro("il brano non ha tracce")
    if not mixer.suonano(versione["parametri"]):
        raise ErroreLavoro("in questa versione tutte le tracce sono mute: non c'è niente da rendere")
    return file


def _mix_finito(versione: dict, cartella: Path, avanza: Avanza):
    """(audio, misure) di una versione: mix, master, misure (INTERFACCE.md §4)."""
    from . import io_audio, master, mixer
    parametri = versione["parametri"]
    file = _file_tracce(versione)
    rif = None
    if parametri["master"]["abbina"]["attivo"]:
        try:
            rif = archivio.sorgente_file(parametri["master"]["abbina"]["riferimento_id"])
        except ErroreUtente:
            raise ErroreLavoro("il riferimento da imitare non c'è più: spegni «abbina» nel master o scegline un altro") from None
    peso = archivio.brano(versione["brano_id"])["durata_s"] * io_audio.FS * 8
    io_audio.spazio_libero(cartella, (7 if peso >= io_audio.GRANDE else 3) * peso)      # brano lungo: anche gli array stanno su disco
    dal_mixer: dict = {}
    mix = mixer.mixa(file, parametri, info=dal_mixer, avanza=fetta(avanza, 0.0, 0.6))
    audio, dal_master = master.masterizza(mix, parametri["master"], rif, avanza=fetta(avanza, 0.6, 0.95))
    del mix
    avanza(0.95, "misuro il risultato")
    misure = master.misura(audio, avanza=fetta(avanza, 0.95, 1.0))
    misure |= {"guadagno_db": dal_master["guadagno_db"], "riduzione_limiter_db": dal_master["riduzione_limiter_db"],
               "riduzioni": {**dal_mixer.get("riduzioni", {}), **dal_master.get("riduzioni", {})},
               "riduzioni_limiter": dal_master.get("riduzioni_limiter"), "abbina": dal_master.get("abbina"),
               "avvisi": [*misure.get("avvisi", []), *dal_master.get("avvisi", [])]}
    avanza(1.0)
    return audio, misure


def _rendi(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import io_audio
    v = archivio.versione(lavoro["parametri"]["versione_id"])
    audio, misure = _mix_finito(v, cartella, fetta(avanza, 0.0, 0.95))
    avanza(0.95, "scrivo il file")
    file = cartella / "resa.wav"
    io_audio.scrivi(file, audio, "pcm24")
    durata = len(audio) / io_audio.FS
    return lambda: {"resa_id": archivio.resa_aggiungi(v["id"], file, "wav24", durata, misure, ascolto=True)["id"]}


def _esporta(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import io_audio
    v, formato = archivio.versione(lavoro["parametri"]["versione_id"]), lavoro["parametri"]["formato"]
    if formato == "tracce_zip":
        file, durata, misure = _tracce_trattate(v, cartella, avanza)
    else:
        audio, misure = _mix_finito(v, cartella, fetta(avanza, 0.0, 0.85))
        durata = len(audio) / io_audio.FS
        avanza(0.85, "scrivo il file")
        if formato == "cd":
            from . import disco
            file = cartella / "resa.wav"
            audio, meno = disco.a_44100(audio, disco.tetto(v["parametri"]))
            io_audio.scrivi(file, audio, "pcm16", disco.CD)
            if meno:
                misure["avvisi"] = [*misure["avvisi"], {"livello": "info", "testo": f"Abbassato di {meno:.2f} dB: il passaggio a 44,1 kHz "
                                    "alzava un picco oltre il massimo.".replace(".", ",", 1)}]
        elif formato in ("wav16", "wav24"):
            file = cartella / "resa.wav"
            io_audio.scrivi(file, audio, "pcm" + formato[3:])
        else:
            wav, file = cartella / "mix.wav", cartella / f"resa.{formato}"
            io_audio.scrivi(wav, audio, "float32")
            del audio
            meno = io_audio.codifica(wav, file, formato, archivio.brano(v["brano_id"])["nome"], avanza=fetta(avanza, 0.88, 1.0))
            if meno:
                misure["avvisi"] = [*misure["avvisi"], {"livello": "info", "testo": f"MP3 abbassato di {meno:.1f} dB: la "
                                    "compressione alzava i picchi oltre il massimo e avrebbe distorto.".replace(".", ",", 1)}]
    return lambda: {"resa_id": archivio.resa_aggiungi(v["id"], file, formato, durata, misure, ascolto=False)["id"]}


def _disco(lavoro: dict, cartella: Path, avanza: Avanza) -> Registra:
    from . import disco
    p = lavoro["parametri"]
    voci = []
    for x in p["brani"]:
        v = archivio.versione(x["versione_id"])
        b = archivio.brano(v["brano_id"])
        voci.append({"versione": v, "titolo": b["nome"], "durata_s": b["durata_s"], "pausa_s": x["pausa_s"], "guadagno_db": x["guadagno_db"]})
    file, dettagli = disco.disco(voci, p, cartella, _mix_finito, avanza=avanza)
    byte = file.stat().st_size

    def registra() -> dict:
        archivio.convertito(lavoro["id"], file)
        return {"progetto_id": p["progetto_id"], "byte": byte, **dettagli}
    return registra


def _tracce_trattate(v: dict, cartella: Path, avanza: Avanza) -> tuple[Path, float, dict]:
    """Uno zip con le tracce che suonano, ognuna dopo la sua catena, fader e pan compresi: sommate danno il mix
    prima di bus, riverbero, eco e master. WAV float: un picco oltre il massimo non si taglia."""
    from . import effetti, io_audio, mixer
    parametri, file = v["parametri"], _file_tracce(v)
    suonano = [t for t in archivio.tracce(v["brano_id"]) if str(t["id"]) in set(mixer.suonano(parametri))]
    io_audio.spazio_libero(cartella, (len(suonano) + 1) * max(t["durata_s"] for t in suonano) * io_audio.FS * 8)
    uscita, wav = cartella / "tracce.zip", cartella / "traccia.wav"
    with zipfile.ZipFile(uscita, "w", zipfile.ZIP_STORED) as z:
        for i, t in enumerate(suonano):
            passo = fetta(avanza, i / len(suonano), (i + 1) / len(suonano))
            passo(0.0, f"preparo la traccia {i + 1} di {len(suonano)}")
            p = parametri["tracce"][str(t["id"])]
            capo = effetti.comandato(p)
            x = mixer.tratta_traccia(io_audio.leggi(file[t["id"]]), p,
                                     comando=None if capo is None else (file[capo], parametri["tracce"][str(capo)]),
                                     avanza=fetta(passo, 0.05, 0.6))
            passo(0.6)
            io_audio.scrivi(wav, x, "float32")
            del x
            voce = zipfile.ZipInfo(percorsi.nome_file(f"{i + 1:02d} {t['nome']}", "wav"), time.localtime()[:6])
            peso, scritti = wav.stat().st_size, 0
            with open(wav, "rb") as f, z.open(voce, "w", force_zip64=True) as g:
                while pezzo := f.read(8 * 1024 * 1024):
                    g.write(pezzo)
                    scritti += len(pezzo)
                    passo(0.7 + 0.3 * scritti / peso)
            wav.unlink()
    testo = "Tracce dopo la loro catena, con volume e pan: senza bus, riverbero, eco e master. WAV a 32 bit float."
    return uscita, max(t["durata_s"] for t in suonano), {"avvisi": [{"livello": "info", "testo": testo}]}


LAVORI: dict[str, Callable[[dict, Path, Avanza], Registra]] = {
    "analizza_sorgente": _analizza_sorgente, "trova_brani": _trova_brani, "crea_brano": _crea_brano, "separa": _separa,
    "pulisci": _pulisci, "sottrai": _sottrai, "automix": _automix, "rendi": _rendi, "esporta": _esporta,
    "dividi_canali": _dividi_canali, "dividi_stereo": _dividi_stereo, "converti": _converti, "disco": _disco}
assert set(LAVORI) == set(schema.LAVORI)


# ------------------------------------------------------------------------------ il semaforo del PC
@contextlib.contextmanager
def _posto_in_memoria(lavoro_id: int, avanza: Avanza) -> Iterator[None]:
    """Aspetta che il semaforo del PC dia il via, a passi: fra un tentativo e l'altro si può annullare o premere
    «parti comunque». Se il semaforo non si raggiunge si aspetta lo stesso: decide l'utente."""
    from .separa import RAM_MB
    semaforo = _semaforo()
    aspettato, libera = False, lambda: None
    while True:
        if archivio.lavoro(lavoro_id)["forza"]:
            registro.info("lavoro %d: parte senza aspettare la memoria, chiesto dall'utente", lavoro_id)
            libera = semaforo.Segno("uso", "mixaggio").togli if semaforo else lambda: None
            break
        perche = "il controllo della memoria del PC non risponde"
        if not SEMAFORO:
            manca = _memoria_che_manca(RAM_MB)
            if not manca:
                break
            perche = manca
        elif semaforo:
            try:
                posto = semaforo.gpu("mixaggio", 0, attesa_max=0, ram_mb=RAM_MB, dice=lambda _t: None)
                posto.__enter__()
                libera = functools.partial(posto.__exit__, None, None, None)
                break
            except TimeoutError:
                perche = _perche_aspetto(semaforo, RAM_MB)
            except OSError as e:
                registro.warning("semaforo: %s", type(e).__name__)
        if not aspettato:
            archivio.lavoro_aspetta(lavoro_id, perche)
            registro.info("lavoro %d: %s", lavoro_id, perche)
            aspettato = True
        avanza(0.0, perche)
        if _ferma.wait(ATTESA_SEMAFORO_S):
            raise Spegnimento()
    try:
        if aspettato:
            archivio.lavoro_riparte(lavoro_id)
        yield
    finally:
        libera()


def _memoria_che_manca(ram_mb: int) -> str:
    """Vuoto se c'è posto (o non si sa): separare con la memoria piena bloccherebbe tutto il computer."""
    try:
        righe = dict(r.split(":", 1) for r in Path("/proc/meminfo").read_text().splitlines())
        libera = int(righe["MemAvailable"].split()[0]) / 1024
    except (OSError, KeyError, ValueError):
        return ""
    return "" if libera >= ram_mb else f"aspetto memoria libera: servono {ram_mb / 1024:.1f} GB, liberi {libera / 1024:.1f}".replace(".", ",")


def _semaforo():
    if not SEMAFORO:
        return None
    if SEMAFORO not in sys.path:
        sys.path.append(SEMAFORO)
    try:
        import semaforo
        return semaforo
    except ImportError:
        registro.warning("semaforo del PC non trovato")
        return None


def _perche_aspetto(semaforo, ram_mb: int) -> str:
    libera = semaforo.ram_libera_mb()
    if libera is not None and libera - ram_mb < semaforo.RISERVA_RAM_MB:
        testo = f"aspetto memoria libera: servono {ram_mb / 1000:.0f} GB più {semaforo.RISERVA_RAM_MB / 1024:.0f} di riserva, liberi {libera / 1024:.1f}"
        return testo.replace(".", ",")
    return "aspetto: un altro programma sta usando il PC"


# ------------------------------------------------------------------------------ un lavoro
def esegui(lavoro: dict) -> dict:
    """Esegue un lavoro già preso e lo chiude come «fatto». Torna il risultato (INTERFACCE.md §4).

    Gli oggetti nuovi e la chiusura stanno nella stessa transazione: un riavvio nel mezzo non raddoppia niente."""
    avanza = _avanza_di(lavoro["id"])
    cartella = percorsi.cartella_lavoro(lavoro["id"])
    percorsi.togli_cartella(cartella)
    cartella.mkdir(parents=True)
    try:
        registra = LAVORI[lavoro["tipo"]](lavoro, cartella, avanza)
        with archivio.transazione():
            if archivio.lavoro(lavoro["id"])["annulla"]:
                raise Annullato()
            risultato = registra()
            if not archivio.lavoro_chiudi(lavoro["id"], "fatto", risultato):
                raise Annullato()
        return risultato
    finally:
        percorsi.togli_cartella(cartella)


GENERICO = "qualcosa è andato storto durante il lavoro: il dettaglio è nel registro dell'operaio"
DISCO_PIENO = "il disco è pieno: libera spazio (anche svuotando il cestino) e riprova"
SENZA_MEMORIA = "la memoria non è bastata: chiudi qualche programma e riprova, o lavora su un tratto più corto"


def _svolgi(lavoro: dict) -> None:
    """`esegui`, con ogni esito scritto nell'archivio. Solleva solo Spegnimento (col lavoro già rimesso in coda)."""
    lid, inizio = lavoro["id"], time.monotonic()
    registro.info("lavoro %d %s: comincio", lid, lavoro["tipo"])
    try:
        esegui(lavoro)
        esito = "fatto"
    except Annullato:
        archivio.lavoro_chiudi(lid, "annullato")
        esito = "annullato"
    except Spegnimento:
        _rimetti_in_coda(lid)
        registro.info("lavoro %d: interrotto dallo spegnimento, torna in coda", lid)
        raise
    except ErroreUtente as e:
        archivio.lavoro_chiudi(lid, "errore", errore=str(e))
        esito = f"errore: {e}"
    except Exception as e:      # un difetto: la traccia nel registro, all'utente una frase che si capisce
        testo = _spiega(e)
        registro.log(logging.WARNING if testo != GENERICO else logging.ERROR, "lavoro %d %s: %s", lid, lavoro["tipo"], type(e).__name__, exc_info=e)
        archivio.lavoro_chiudi(lid, "errore", errore=testo)
        esito = "errore"
    registro.info("lavoro %d %s: %s in %.1f s", lid, lavoro["tipo"], esito, time.monotonic() - inizio)


def _spiega(e: BaseException) -> str:
    import errno
    visti: set[int] = set()
    while e is not None and id(e) not in visti:
        visti.add(id(e))
        if isinstance(e, MemoryError) or "allocate memory" in str(e):       # torch solleva RuntimeError
            return SENZA_MEMORIA
        if isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT):
            return DISCO_PIENO
        e = e.__cause__ or e.__context__
    return GENERICO


def _rimetti_in_coda(lavoro_id: int) -> None:
    """Spegnimento ordinato: non è colpa del lavoro, il tentativo non si conta."""
    with archivio.transazione() as c:
        c.execute("UPDATE lavori SET stato='in_coda', progresso=0, forza=0, tentativi=MAX(0, tentativi-1), messaggio='ripreso dopo un riavvio'"
                  " WHERE id=? AND stato IN ('in_corso','in_attesa') AND annulla=0", (lavoro_id,))


# ------------------------------------------------------------------------------ il ciclo
def _in_un_processo(lavoro: dict) -> None:
    """Lancia il lavoro in un processo suo e ne aspetta la fine. Se cade, il motivo finisce nell'archivio."""
    lid = lavoro["id"]
    p = subprocess.Popen([sys.executable, "-m", "motore.operaio", "--lavoro", str(lid)], cwd=Path(__file__).resolve().parent.parent)
    annullato_da = None
    try:
        while True:
            try:
                p.wait(1.0)
                break
            except subprocess.TimeoutExpired:
                pass
            if _ferma.is_set():
                p.terminate()
                with contextlib.suppress(subprocess.TimeoutExpired):
                    p.wait(PAZIENZA_SPEGNIMENTO_S)
                break
            if archivio.lavoro(lid)["annulla"]:
                annullato_da = annullato_da or time.monotonic()
                if time.monotonic() - annullato_da > PAZIENZA_ANNULLO_S:
                    registro.warning("lavoro %d: non risponde all'annullo, lo chiudo", lid)
                    break
    finally:
        if p.poll() is None:
            p.kill()
            p.wait()
    if archivio.lavoro(lid)["stato"] not in ("in_corso", "in_attesa"):
        return
    # il processo non ha chiuso da sé il lavoro
    percorsi.togli_cartella(percorsi.cartella_lavoro(lid))
    if annullato_da or archivio.lavoro(lid)["annulla"]:
        archivio.lavoro_chiudi(lid, "annullato")
    elif _ferma.is_set():
        _rimetti_in_coda(lid)
    else:
        registro.error("lavoro %d %s: il processo è caduto (codice %s)", lid, lavoro["tipo"], p.returncode)
        archivio.lavoro_chiudi(lid, "errore", errore={-signal.SIGKILL: SENZA_MEMORIA, -signal.SIGBUS: DISCO_PIENO}.get(p.returncode, GENERICO))


def _batti() -> None:
    while True:
        try:
            archivio.battito(NOME)
        except Exception as e:      # archivio occupato: si riprova al prossimo giro
            registro.warning("battito: %s", type(e).__name__)
        if _ferma.wait(BATTITO_S):
            return


def _segnali() -> None:
    for s in (signal.SIGTERM, signal.SIGINT):
        signal.signal(s, lambda *_: _ferma.set())


def main() -> None:
    logging.basicConfig(stream=sys.stdout, level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    _segnali()
    if sys.argv[1:2] == ["--lavoro"]:
        lavoro = archivio.lavoro(int(sys.argv[2]))
        if lavoro["stato"] == "in_corso":
            with contextlib.suppress(Spegnimento):
                _svolgi(lavoro)
        return
    archivio.prepara()
    conti = archivio.lavori_recupera()
    registro.info("operaio pronto; lavori ripresi: %(in_coda)d, chiusi in errore: %(errore)d, annullati: %(annullato)d", conti)
    battito = threading.Thread(target=_batti, daemon=True)
    battito.start()
    while not _ferma.is_set():
        lavoro = None
        try:
            lavoro = archivio.lavoro_prendi()
            if lavoro:
                _in_un_processo(lavoro)
                continue
        except Exception:           # archivio occupato, processo che non parte: il ciclo non muore e il lavoro non resta appeso
            registro.exception("ciclo")
            _ferma.wait(5)
            if lavoro:
                with contextlib.suppress(Exception):
                    archivio.lavoro_chiudi(lavoro["id"], "errore", errore=GENERICO)
        _ferma.wait(ATTESA_CODA_S)
    battito.join(5)
    registro.info("operaio spento")


if __name__ == "__main__":
    main()
