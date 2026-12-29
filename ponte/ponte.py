"""Ponte fra le schede audio di questo computer e lo studio.

I contenitori non vedono le schede: questo programma gira fuori, apre la scheda (Windows: ASIO se il produttore
dà il driver, altrimenti WASAPI in esclusiva; Mac: Core Audio; Linux: ALSA) e si collega al pannello. Non apre porte: è lui che chiede ogni volta se c'è qualcosa da fare.
Registra tutti gli ingressi scelti in un WAV a 24 bit solo, mentre può far sentire un mix già reso.
La registrazione resta in `registrazioni/` finché il pannello non dice di averla tutta.

    python ponte.py [--studio http://127.0.0.1:28484] [--elenco]
"""
import argparse
import http.client
import json
import os
import queue
import re
import shutil
import struct
import sys
import threading
import time
from array import array
from collections import deque
from pathlib import Path
from urllib.parse import quote, urlsplit

os.environ.setdefault("SD_ENABLE_ASIO", "1")        # va detto prima di importare: sceglie la PortAudio con ASIO dentro
import sounddevice as sd  # noqa: E402

VERSIONE = 1
QUI = Path(__file__).resolve().parent
REGISTRAZIONI = Path(os.environ.get("PONTE_REGISTRAZIONI", QUI / "registrazioni"))
PEZZO = 8 * 1024 * 1024
MUTA_S = 5                          # senza un blocco per tanto così, la scheda è staccata
SICURO_S, SPAZIO_S = 5, 10          # ogni quanto audio si riscrive la testata del WAV; ogni quanto si guarda il disco
RISERVA = 200 * 1024 * 1024         # sotto, la registrazione si ferma e si salva
FREQUENZE = (44100, 48000, 88200, 96000, 192000)
MUTI_S = {"WASAPI": 0.02, "ALSA": 0.1}
MODI = {"ASIO": 0, "Windows WASAPI": 1, "Windows WDM-KS": 2}      # MME e DirectSound ricampionano di nascosto: restano fuori
if sys.platform != "win32":
    MODI = {"ASIO": 0, "ALSA": 1, "Core Audio": 1}


class Guasto(Exception):
    """Errore da mostrare così com'è."""


def wasapi_esclusiva():
    """In esclusiva si legge a sondaggio, non a eventi: con gli eventi certi driver (visto su un ingresso integrato) ridanno pacchetti
    già dati, e la registrazione esce lunga una volta e mezza. sounddevice non ha l'opzione: si accende il bit di PortAudio."""
    s = sd.WasapiSettings(exclusive=True)
    s._streaminfo.flags |= 1 << 3           # paWinWasapiPolling
    return s


# ------------------------------------------------------------------------------------------- pannello
class Studio:
    def __init__(self, indirizzo: str):
        u = urlsplit(indirizzo)
        if u.scheme != "http" or u.hostname not in ("127.0.0.1", "localhost"):
            raise SystemExit("il ponte parla solo con lo studio su questo computer")
        self.dove = (u.hostname, u.port or 80)

    def chiedi(self, metodo: str, via: str, corpo=None, tipo="application/json", attesa=15):
        c = http.client.HTTPConnection(*self.dove, timeout=attesa)
        try:
            dati = json.dumps(corpo).encode() if tipo == "application/json" and corpo is not None else corpo
            c.request(metodo, "/api" + via, dati, {"Content-Type": tipo} if dati is not None else {})
            r = c.getresponse()
            testo = r.read()
        finally:
            c.close()
        d = json.loads(testo)
        if r.status >= 400 and r.status != 409:
            raise Guasto(d.get("errore", f"risposta {r.status}"))
        return r.status, d

    def scarica(self, via: str, dove: Path):
        c = http.client.HTTPConnection(*self.dove, timeout=60)
        try:
            c.request("GET", "/api" + via)
            r = c.getresponse()
            if r.status != 200:
                raise Guasto("il mix da ascoltare non si trova")
            with open(dove, "wb") as f:
                while b := r.read(1 << 20):
                    f.write(b)
        finally:
            c.close()

    def manda(self, f: Path, progetto: int, nome: str, avanza) -> None:
        """A pezzi; se cade la linea si riparte da quello che il pannello ha davvero."""
        totale, offset, uid = f.stat().st_size, 0, 0
        with open(f, "rb") as x:
            for _ in range(200_000):
                x.seek(offset)
                via = f"/progetti/{progetto}/carica?nome={quote(nome)}&totale={totale}&offset={offset}" + (f"&id={uid}" if uid else "")
                _, d = self.chiedi("POST", via, x.read(PEZZO), "application/octet-stream", 120)
                if d.get("sorgente"):
                    return
                if "ricevuti" not in d:
                    raise Guasto(d.get("errore", "invio non riuscito"))
                offset, uid = d["ricevuti"], d.get("caricamento_id", uid)
                avanza(offset / totale)
        raise Guasto("invio non riuscito")


# ------------------------------------------------------------------------------------------- schede
def _freq_buone(i: int, d: dict, modo: str) -> list[int]:
    buone = []
    for f in FREQUENZE:
        try:
            extra = wasapi_esclusiva() if modo == "Windows WASAPI" else None
            if d["max_input_channels"]:
                sd.check_input_settings(i, d["max_input_channels"], "int24", extra, f)
            else:
                sd.check_output_settings(i, d["max_output_channels"], "int24", extra, f)
            buone.append(f)
        except Exception:
            pass
    return buone


def schede() -> list[dict]:
    """Riletto da capo: PortAudio vede solo le schede che c'erano all'avvio."""
    sd._terminate()
    sd._initialize()
    fuori, modi = [], [x["name"] for x in sd.query_hostapis()]
    for i, d in enumerate(sd.query_devices()):
        modo = modi[d["hostapi"]]
        if modo not in MODI or modo == "Windows WDM-KS" or not (d["max_input_channels"] or d["max_output_channels"]):
            continue
        if modo == "ALSA" and "(hw:" not in d["name"]:
            continue            # default, pulse, pipewire e jack non sono schede: ricampionano di nascosto e dichiarano ingressi che non ci sono
        # sondare un ASIO lo apre: non si fa. Core Audio dice sempre di sì e poi ricampiona di nascosto: vale solo la frequenza a cui sta la scheda
        freq = [int(d["default_samplerate"])] if modo in ("ASIO", "Core Audio") else _freq_buone(i, d, modo)
        fuori.append({"id": i, "nome": str(d["name"])[:120], "modo": "WASAPI" if modo == "Windows WASAPI" else modo, "ingressi": min(64, d["max_input_channels"]),
                      "uscite": min(64, d["max_output_channels"]), "freq": sorted({*freq, *(FREQUENZE if modo == "ASIO" else ())}), "freq_propria": int(d["default_samplerate"])})
    return sorted(fuori, key=lambda s: (s["modo"] != "ASIO", s["nome"].lower()))


# ------------------------------------------------------------------------------------------- WAV
def libero() -> int | None:
    """Byte che si possono ancora registrare, tolta la riserva. None = non si sa."""
    try:
        return max(0, shutil.disk_usage(REGISTRAZIONI).free - RISERVA)
    except OSError:
        return None


def testata24(canali: int, freq: int, byte: int) -> bytes:
    """Sempre 80 byte."""
    blocco, grande, g = canali * 3, byte + 72 >= 2 ** 32, (1 << 32) - 1
    return ((b"RF64" if grande else b"RIFF") + struct.pack("<I", g if grande else byte + 72) + b"WAVE"
            + (b"ds64" + struct.pack("<IQQQI", 28, byte + 72, byte, byte // blocco, 0) if grande else b"JUNK" + struct.pack("<I", 28) + bytes(28))
            + b"fmt " + struct.pack("<IHHIIHH", 16, 1, canali, freq, freq * blocco, blocco, 24) + b"data" + struct.pack("<I", g if grande else byte))


def ripara(f: Path) -> bool:
    """Dopo una caduta la testata dichiara meno audio di quello che c'è, e chi legge il file taglia la coda."""
    with open(f, "r+b") as x:
        t = x.read(80)
        if len(t) < 80 or t[48:52] != b"fmt " or t[72:76] != b"data":
            return False
        canali, freq = struct.unpack("<HI", t[58:64])
        detti = struct.unpack("<Q", t[28:36])[0] if t[:4] == b"RF64" else struct.unpack("<I", t[76:])[0]
        veri = (f.stat().st_size - 80) // (canali * 3) * canali * 3 if canali else 0
        if veri <= detti:
            return False
        x.seek(0)
        x.write(testata24(canali, freq, veri))
    return True


class Wav24:
    """WAV a 24 bit che diventa RF64 da solo se supera i 4 GB. L'intestazione è giusta anche se salta la corrente."""

    def __init__(self, f: Path, canali: int, freq: int):
        self.f, self.canali, self.freq, self.byte, self.segnati = open(f, "wb"), canali, freq, 0, 0
        self.testata()

    def testata(self):
        self.f.seek(0)
        self.f.write(testata24(self.canali, self.freq, self.byte))
        self.f.seek(0, 2)

    def scrivi(self, dati):
        self.f.write(dati)
        self.byte += len(dati)
        if self.byte - self.segnati >= SICURO_S * self.freq * self.canali * 3:
            self.metti_al_sicuro()

    def metti_al_sicuro(self):
        self.testata()
        self.f.flush()
        os.fsync(self.f.fileno())
        self.segnati = self.byte

    def chiudi(self):
        try:
            if self.byte % 2:
                self.f.write(b"\0")
            self.metti_al_sicuro()
        finally:
            self.f.close()


class Base:
    """Il mix da ascoltare mentre si registra: WAV 16, 24 o 32 float, mono o stereo."""

    def __init__(self, f: Path):
        self.f = open(f, "rb")
        try:
            self._apri()
        except (struct.error, Guasto):
            self.f.close()
            raise Guasto("questo mix non è un WAV che il ponte sa suonare")

    def _apri(self):
        testa = self.f.read(12)
        if testa[:4] not in (b"RIFF", b"RF64") or testa[8:] != b"WAVE":
            raise Guasto("")
        while True:
            nome, n = struct.unpack("<4sI", self.f.read(8))
            if nome == b"data":
                break
            d = self.f.read(n + n % 2)
            if nome == b"fmt ":
                tag, self.canali, self.freq, _, self.passo, bit = struct.unpack("<HHIIHH", d[:16])
                if tag == 0xFFFE:
                    tag = struct.unpack("<H", d[24:26])[0]
                self.tipo = {(1, 16): "int16", (1, 24): "int24", (3, 32): "float32"}.get((tag, bit))
        if not self.tipo or self.canali not in (1, 2):
            raise Guasto("")

    def leggi(self, campioni: int) -> bytes:
        return self.f.read(campioni * self.passo)

    def chiudi(self):
        self.f.close()


def solo(dati: bytes, canali: int, quali: list[int]) -> bytes:
    """Dai canali intrecciati a 24 bit tiene solo quelli chiesti (da 0), nell'ordine chiesto."""
    if quali == list(range(canali)):
        return bytes(dati)
    campioni, dentro, m = len(dati) // (canali * 3), canali * 3, len(quali) * 3
    fuori = bytearray(campioni * m)
    for j, c in enumerate(quali):
        for b in range(3):
            fuori[j * 3 + b::m] = dati[c * 3 + b::dentro]
    return bytes(fuori)


def picchi(dati: bytes, canali: int) -> list[float]:
    fuori, passo = [], canali * 3
    for c in range(canali):
        x = bytearray(len(dati) // passo * 2)
        x[0::2], x[1::2] = dati[c * 3 + 1::passo], dati[c * 3 + 2::passo]
        a = array("h", bytes(x))
        if sys.byteorder == "big":
            a.byteswap()
        fuori.append(max(max(a), -min(a)) / 32768 if a else 0.0)
    return fuori


# ------------------------------------------------------------------------------------------- presa
class Presa:
    """Una registrazione, o il solo ascolto dei livelli (`prova`: non scrive niente)."""

    def __init__(self, c: dict, elenco: list[dict], base: Base | None, dove: Path | None):
        s = next((x for x in elenco if x["id"] == c["scheda"]), None)
        if not s:
            raise Guasto("questa scheda non c'è più: aggiorna l'elenco")
        self.quali = [x - 1 for x in c["canali"]]
        if not self.quali or min(self.quali) < 0 or max(self.quali) >= s["ingressi"]:
            raise Guasto("ingressi non validi per questa scheda")
        self.freq, self.base, self.c, self.dove = base.freq if base else c["freq"], base, c, dove
        if s["modo"] == "Core Audio" and self.freq not in s["freq"]:
            raise Guasto(f"la scheda sta a {s['freq_propria']} Hz e qui servono {self.freq}: cambiala in Configurazione MIDI Audio, poi premi «Aggiorna»")
        self.visto, self.sentito = time.monotonic(), False      # ultimo blocco arrivato dalla scheda; almeno un campione diverso da zero
        self.livelli, self.persi, self.campioni, self.guasto, self.inizio = [0.0] * len(self.quali), 0, 0, None, time.time()
        self.fila, self.fine_base = queue.Queue(maxsize=4000), False
        self.pronta, self.resto, self.debito, self.buchi_mix = queue.Queue(maxsize=64), b"", 0, 0
        self.buchi, self.mancano, self.guardato = [], 0, time.monotonic()       # secondi dei buchi; campioni buttati ancora da rimettere come zeri
        self.arrivati, self.contati, self.orologio, self.sbagliata = 0, 0, deque(maxlen=8), False
        asio, wasapi = s["modo"] == "ASIO", s["modo"] == "WASAPI"
        # appena aperta la scheda può dare un colpo a tutto volume (WASAPI 10 ms, un microfono ALSA che si accende 33): silenzio, senza spostare il resto
        self.sporchi = round(self.freq * MUTI_S.get(s["modo"], 0))
        extra = None
        if asio:
            extra = sd.AsioSettings(channel_selectors=self.quali)
            self.aperti, self.tieni = len(self.quali), list(range(len(self.quali)))
        else:
            # in esclusiva molte schede accettano solo il numero di canali che hanno
            self.aperti, self.tieni = s["ingressi"], self.quali
            extra = wasapi_esclusiva() if wasapi else None
        # il ritardo si toglie comunque: fuori da Windows, dove non è servito, si preferisce il margine contro i vuoti
        opzioni = {"samplerate": self.freq, "latency": "low" if sys.platform == "win32" else "high", "callback": self._giro}
        try:
            if base:
                u = next((x for x in elenco if x["id"] == c.get("uscita", s["id"])), None)
                if not u or u["uscite"] < base.canali or u["modo"] != s["modo"] or (asio and u["id"] != s["id"]):
                    raise Guasto("per ascoltare il mix serve un'uscita dello stesso tipo (con ASIO, della stessa scheda)")
                esce = sd.AsioSettings(channel_selectors=list(range(base.canali))) if asio else extra
                self.flusso = sd.RawStream(device=(s["id"], u["id"]), channels=(self.aperti, base.canali), dtype=("int24", base.tipo), extra_settings=(extra, esce), **opzioni)
                self.salta = round(sum(self.flusso.latency) * self.freq)       # quanto dichiara il driver: si toglie dall'inizio
            else:
                self.flusso = sd.RawInputStream(device=s["id"], channels=self.aperti, dtype="int24", extra_settings=extra, **opzioni)
                self.salta = 0
        except sd.PortAudioError as e:
            raise Guasto(spiega(e, self.freq))
        self.ritardo = self.salta
        self.wav = Wav24(dove, len(self.quali), self.freq) if dove else None
        self.va = True
        self.fili = [threading.Thread(target=self._scrivi)]
        if base:
            self._riempi(32)
            self.fili.append(threading.Thread(target=self._leggi_base))
        for f in self.fili:
            f.start()
        try:
            self.flusso.start()
            self.visto = time.monotonic()          # aprirla può metterci secondi
        except BaseException as e:              # anche Ctrl+C: la scheda non resta aperta, né un file vuoto sul disco
            self.ferma()
            if dove:
                dove.unlink(missing_ok=True)
            if isinstance(e, sd.PortAudioError):
                raise Guasto(spiega(e, self.freq)) from e
            raise

    # nel filo della scheda: niente disco, niente attese
    def _giro(self, *a):
        dentro, stato = a[0], a[-1]
        self.visto = time.monotonic()
        ora = time.perf_counter()               # qui e non mentre si scrive: un disco lento non deve sembrare una scheda veloce
        if not self.orologio or ora - self.orologio[-1][0] >= 1:
            self.orologio.append((ora, self.contati))
        qui = max(0, self.contati - self.ritardo) / self.freq
        self.contati += a[-3]
        self.blocco = a[-3]
        if len(a) == 5:
            self._suona(a[1])
        if self.contati > self.freq // 2 and stato.output_underflow:        # all'avvio i driver lo dicono sempre
            self.buchi_mix += 1
        if stato.input_overflow or (stato.input_underflow and self.contati > self.freq // 2):
            self._buco(qui)                     # quanto manca lo sa solo il driver: si segna dove, non si allunga
        try:
            self.fila.put_nowait((self.mancano, bytes(dentro)))
            self.mancano = 0
        except queue.Full:
            if not self.mancano:
                self._buco(qui)
            self.mancano += a[-3]

    def _buco(self, secondo):
        self.persi += 1
        if len(self.buchi) < 50:
            self.buchi.append(round(secondo, 2))

    def _suona(self, esce):
        n, i = len(esce), 0
        while i < n:
            if not self.resto:
                try:
                    self.resto = self.pronta.get_nowait()
                except queue.Empty:
                    esce[i:n] = bytes(n - i)
                    if not self.fine_base:
                        self.buchi_mix += not self.debito
                        self.debito += n - i
                    return
            if self.debito:                     # il mix taciuto si salta: quello dopo resta in pari con la presa
                m = min(self.debito, len(self.resto))
                self.resto, self.debito = self.resto[m:], self.debito - m
                continue
            m = min(n - i, len(self.resto))
            esce[i:i + m] = self.resto[:m]
            self.resto = self.resto[m:]
            i += m

    def _riempi(self, quanti):
        for _ in range(quanti):
            d = self.base.leggi(4096)
            if not d:
                self.fine_base = True
                return
            self.pronta.put(d)

    def _leggi_base(self):
        while self.va and not self.fine_base:
            if self.pronta.qsize() < 48:
                self._riempi(1)
            else:
                time.sleep(0.02)

    def _scrivi(self):
        while (voce := self.fila.get()) is not None:
            manca, d = voce
            while manca and not self.guasto:
                n = min(manca, 4800)
                self._tratta(bytes(n * self.aperti * 3))
                manca -= n
            self._tratta(d)

    def _tratta(self, d: bytes):
        if self.guasto:
            return
        try:
            if self.sporchi and self.arrivati < self.sporchi:
                n = min(len(d), (self.sporchi - self.arrivati) * self.aperti * 3)
                d = bytes(n) + d[n:]
            self.arrivati += len(d) // (self.aperti * 3)
            if self.troppo_veloce():
                self.sbagliata = True
                self.guasto = "la scheda manda l'audio a velocità sbagliata, la registrazione non è buona: prova un altro ingresso" + (" o il driver ASIO del produttore" if sys.platform == "win32" else "")
                return
            d = solo(d, self.aperti, self.tieni)
            for i, p in enumerate(picchi(d, len(self.quali))):
                self.livelli[i] = max(self.livelli[i], p)
                self.sentito = self.sentito or p > 0
            passo = len(self.quali) * 3
            if self.salta:
                n = min(self.salta, len(d) // passo)
                self.salta -= n
                d = d[n * passo:]
            if self.wav:
                self.wav.scrivi(d)
            self.campioni += len(d) // passo
            if self.wav and time.monotonic() - self.guardato >= SPAZIO_S:
                self.guardato = time.monotonic()
                if libero() == 0:
                    self.guasto = "disco quasi pieno: registrazione fermata e salvata. Libera spazio prima della prossima"
                    self.wav.metti_al_sicuro()          # qui, non solo alla chiusura: lo studio potrebbe non rispondere
        except OSError as e:
            self.guasto = f"il disco non scrive: {e.strerror}"

    def troppo_veloce(self) -> bool:
        """Più audio del tempo passato: il driver ripete pezzi. Un intoppo del computer può solo dare il contrario."""
        if len(self.orologio) < 3:
            return False
        (t0, n0), (t1, n1) = self.orologio[0], self.orologio[-1]        # gli ultimi secondi: vale anche se comincia dopo un'ora
        return (n1 - n0 - 2 * self.blocco) / self.freq > (t1 - t0) * 1.05 + 0.2

    def prendi_livelli(self) -> list[float]:
        fuori, self.livelli = self.livelli, [0.0] * len(self.quali)
        return [round(x, 5) for x in fuori]

    def ferma(self):
        self.va = False
        try:
            self.flusso.stop()
            self.flusso.close()
        except sd.PortAudioError as e:
            self.guasto = self.guasto or spiega(e, self.freq)
        self.fila.put((self.mancano, b""))
        self.fila.put(None)
        for f in self.fili:
            f.join()
        if self.base:
            self.base.chiudi()
        if self.wav:
            try:
                self.wav.chiudi()
            except OSError as e:            # quello scritto resta; la testata la rifà `ripara` prima dell'invio
                self.guasto = self.guasto or f"il disco non scrive: {e.strerror}"


def spiega(e: Exception, freq: int) -> str:
    t = str(e)
    if "nvalid sample rate" in t or "AUDCLNT_E_UNSUPPORTED_FORMAT" in t:
        return f"la scheda non accetta {freq} Hz con questi ingressi: prova un'altra frequenza"
    if "Device unavailable" in t or "DEVICE_IN_USE" in t:
        return "la scheda è occupata da un altro programma: chiudilo e riprova"
    if sys.platform == "win32" and "Unanticipated host error" in t and "denied" in t.lower():
        return "Windows non lascia usare il microfono: Impostazioni, Privacy, Microfono, app desktop"
    return "la scheda non si apre: " + re.sub(r"[^\x20-\x7e]", " ", t)[:160]


# ------------------------------------------------------------------------------------------- giro
class Ponte:
    def __init__(self, studio: Studio):
        self.studio, self.schede, self.presa, self.nota, self.errore = studio, schede(), None, "", None
        self.invio: dict | None = None
        self.serratura, self.ancora = threading.Lock(), False       # `ancora`: una presa finita mentre se ne mandava un'altra
        self.fatto = 0          # ultimo comando eseguito
        self.ultima: dict | None = None         # ultima presa, solo se ha buchi
        REGISTRAZIONI.mkdir(parents=True, exist_ok=True)

    def stato(self) -> dict:
        p = self.presa
        s = {"versione": VERSIONE, "schede": self.schede, "fatto": self.fatto, "errore": self.errore, "invio": self.invio, "presa": None, "libero": libero(), "ultima": self.ultima,
             "ferme": sorted(x.name for x in REGISTRAZIONI.glob("*.json"))[:50]}
        if p:
            s["presa"] = {"registra": p.wav is not None, "secondi": round(p.campioni / p.freq, 2), "freq": p.freq, "canali": [x + 1 for x in p.quali], "livelli": p.prendi_livelli(),
                          "persi": p.persi, "buchi_mix": p.buchi_mix, "ritardo_ms": round(p.ritardo / p.freq * 1000, 1), "base_finita": p.fine_base, "guasto": p.guasto}
        return s

    def giro(self) -> float:
        """Un colloquio col pannello. Torna quanto aspettare prima del prossimo."""
        _, d = self.studio.chiedi("POST", "/ponte/battito", self.stato())
        c = d.get("comando")
        if c and c["id"] != self.fatto:
            self.errore = None
            try:
                self.esegui(c)
            except Guasto as e:
                self.errore = str(e)
            except Exception as e:                      # un comando rotto non spegne il ponte
                self.errore = f"non riuscito: {type(e).__name__}"
                print(f"errore: {type(e).__name__}: {e}", file=sys.stderr)
            self.fatto = c["id"]
            return 0
        if self.presa and not self.presa.guasto and time.monotonic() - self.presa.visto > MUTA_S:
            self.presa.guasto = "la scheda non manda più audio: staccata o spenta? La registrazione fatta fin lì è salva"
        if self.presa and sys.platform == "darwin" and not self.presa.sentito and self.presa.campioni > 3 * self.presa.freq:
            self.errore = "arriva solo silenzio: se la scheda suona, dai il permesso in Impostazioni di Sistema, Privacy e sicurezza, Microfono, Terminale"
        if self.presa and self.presa.guasto:
            self.errore = self.presa.guasto
            if self.presa.sbagliata and self.presa.dove:        # arriva nel progetto, ma si riconosce
                self._segna(self.presa.dove, nome=self.presa.c["nome"] + " (velocità sbagliata)")
            self.ferma()
        return 0.1 if self.presa else 0.5

    def esegui(self, c: dict):
        a = c["azione"]
        if a == "ferma":
            self.ferma()
        elif a == "aggiorna":
            if self.presa:
                raise Guasto("prima ferma la registrazione")
            self.schede = schede()
        elif a in ("prova", "registra"):
            self.ferma()
            base = dove = None
            nome = time.strftime("%Y%m%d_%H%M%S")
            if a == "registra":
                if libero() == 0:
                    raise Guasto("disco quasi pieno: libera spazio prima di registrare")
                self.ultima = None
                dove = REGISTRAZIONI / f"{nome}.wav"
                if c.get("resa_id"):
                    f = REGISTRAZIONI / "ascolto.tmp"
                    self.studio.scarica(f"/rese/{int(c['resa_id'])}/audio", f)
                    base = Base(f)
            try:
                self.presa = Presa(c, self.schede, base, dove)
            except BaseException:
                if base:
                    base.chiudi()
                raise
            if dove:
                self._scheda(dove, c)
        elif a == "rimanda":
            self.manda_ferme()
        else:
            raise Guasto("comando sconosciuto: aggiorna il ponte")

    @staticmethod
    def _scheda(dove: Path, c: dict):
        # accanto al WAV: a chi va mandato, anche se il ponte si spegne prima
        dove.with_suffix(".json").write_text(json.dumps({"progetto_id": int(c["progetto_id"]), "nome": c["nome"]}), "utf-8")

    @staticmethod
    def _segna(dove: Path, **altro):
        j = dove.with_suffix(".json")
        t = j.with_suffix(".tmp")               # a metà non deve restare mai: senza, la presa non sa a chi andare
        t.write_text(json.dumps({**json.loads(j.read_text("utf-8")), **altro}), "utf-8")
        os.replace(t, j)

    def ferma(self, manda=True):
        p = self.presa
        if not p:
            return
        try:
            p.ferma()
        finally:
            self.presa = None                   # solo adesso: finché è aperta, `_manda` non la deve toccare
        if not p.wav:
            return
        self.errore = self.errore or p.guasto
        if p.persi or p.buchi_mix:
            self.ultima = {"nome": p.c["nome"], "persi": p.persi, "buchi": p.buchi, "buchi_mix": p.buchi_mix}
            try:
                self._segna(p.dove, persi=p.persi, buchi=p.buchi, buchi_mix=p.buchi_mix)
            except (OSError, ValueError) as e:
                print(f"buchi non segnati: {type(e).__name__}", file=sys.stderr)
        if manda:
            self.manda_ferme()

    def manda_ferme(self):
        with self.serratura:
            if self.invio and self.invio["frazione"] < 1:
                self.ancora = True
                return
            self.invio = {"nome": "", "frazione": 0.0}
        threading.Thread(target=self._manda, daemon=True).start()

    def _manda(self):
        rifiutate = set()
        while True:
            try:
                self._manda_tutte(rifiutate)
            except Exception as e:              # senza questo l'invio resterebbe «in corso» per sempre
                self.errore = f"invio non riuscito, la registrazione resta sul computer: {type(e).__name__}"
            with self.serratura:
                if not self.ancora:
                    self.invio = {"nome": self.invio["nome"], "frazione": 1.0}
                    return
                self.ancora = False

    def _manda_tutte(self, rifiutate: set):
        try:
            for j in sorted(REGISTRAZIONI.glob("*.json")):
                f = j.with_suffix(".wav")
                if j in rifiutate or (self.presa and self.presa.dove == f):
                    continue
                d = json.loads(j.read_text("utf-8"))
                if not f.is_file() or f.stat().st_size <= 80:
                    j.unlink()
                    f.unlink(missing_ok=True)
                    continue
                self.invio = {"nome": d["nome"], "frazione": 0.0}
                ripara(f)
                try:
                    self.studio.manda(f, d["progetto_id"], d["nome"] + ".wav", lambda x: self.invio.update(frazione=min(x, 0.999)))
                except Guasto as e:     # questa no (per esempio oltre 4 GB): le altre partono lo stesso
                    self.errore = (self.errore + ". " if self.errore else "") + f"«{d['nome']}» non inviata, resta sul computer: {e}"
                    rifiutate.add(j)
                    continue
                j.unlink()          # solo adesso: il pannello ha detto di avere tutto il file
                f.unlink()
        except (Guasto, OSError, ValueError, http.client.HTTPException) as e:
            self.errore = (self.errore + ". " if self.errore else "") + f"invio non riuscito, la registrazione resta sul computer: {e}"


def una_copia_sola():
    """Due ponti si ruberebbero i comandi."""
    REGISTRAZIONI.mkdir(parents=True, exist_ok=True)
    f = open(REGISTRAZIONI / "ponte.lock", "a+")
    try:
        if sys.platform == "win32":
            import msvcrt
            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        raise SystemExit("il ponte è già acceso")
    return f


def main():
    a = argparse.ArgumentParser(description="Collega le schede audio di questo computer allo studio.")
    a.add_argument("--studio", default="http://127.0.0.1:28484")
    a.add_argument("--elenco", action="store_true", help="mostra le schede e finisce")
    o = a.parse_args()
    if o.elenco:
        for s in schede():
            print(f"{s['modo']:7} {s['nome']}: {s['ingressi']} ingressi, {s['uscite']} uscite, {', '.join(map(str, s['freq'])) or 'nessuna frequenza (occupata?)'}")
        return
    blocco = una_copia_sola()
    p, perso = Ponte(Studio(o.studio)), False
    print(f"Ponte acceso: {len(p.schede)} schede. Si chiude con Ctrl+C.", flush=True)
    try:
        while True:
            try:
                attesa, perso = p.giro(), False
            except (OSError, ValueError, http.client.HTTPException, Guasto) as e:
                if not perso:
                    print(f"studio non raggiungibile, riprovo: {type(e).__name__}", flush=True)
                attesa, perso = 1, True                 # la registrazione in corso va avanti lo stesso
            time.sleep(attesa)
    except KeyboardInterrupt:
        pass
    finally:
        p.ferma(manda=False)            # il file resta in registrazioni/ e parte con «Rimanda»
        blocco.close()


if __name__ == "__main__":
    main()
