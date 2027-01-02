# Interfacce fra i pezzi (firme esatte)

Il codice in `comune/` è già scritto e provato: qui c'è come usarlo, più le firme che il motore deve offrire e i formati dei dati.

## 0. Regole per tutti
- Audio nel motore: `np.ndarray` **float32, forma `(campioni, canali)`**, 48000 Hz, canali 1 o 2. Dentro gli effetti si può usare float64. Nessun clipping interno: i valori possono superare 1.0.
- Tempi in secondi (float), livelli in dB, id interi. Nei parametri di mix le tracce sono chiavi **testo** (`"12"`), altrove l'id è un intero.
- `SPENTO_DB = -60`: fader, mandata, livello o punto di automazione a −60 (o meno, come somma) = **silenzio vero**.
- Progresso e annullo sono la stessa cosa: `avanza(frazione, messaggio="")` (`comune.avanzamento`), da chiamare **almeno ogni 2 s**. Se l'utente ha annullato solleva `Annullato`: non catturarla (attenzione agli `except Exception`: `Annullato` è una `Exception`). Con sottoprocessi: ciclo `poll()` + `avanza`, e `kill()` in `finally`.
- Errore spiegabile all'utente: `ErroreLavoro("testo in italiano, senza percorsi")`. Ogni altra eccezione è un difetto: l'operaio la registra e all'utente dice una frase generica.
- **Memoria**: 20 minuti stereo float32 = 460 MB, un'ora 1,4 GB. Gli array lunghi quanto il brano si chiedono a `io_audio.vuoto`: oltre 400 MB stanno su disco. Mai copie intere (`np.abs(x)`, `x.copy()`, `astype`): a blocchi, o `io_audio.copia/picco/mono`. Il mixer tiene una traccia per volta e somma nei bus; chi analizza file interi legge a blocchi.
- `/sorgenti` è in sola lettura e nessuno ci scrive. Le scritture finali in `/audio` le fa `archivio` (sposta dalla cartella d'appoggio).
- Variabili: `MIXAGGIO_DATI`, `MIXAGGIO_AUDIO`, `MIXAGGIO_SORGENTI`, `MIXAGGIO_MODELLI=/modelli`, `DEEP_FILTER=/usr/local/bin/deep-filter`, `SEMAFORO_GPU` (facoltativa, vuota di serie).

## 1. `comune/` (fatto, solo libreria standard)

### errori.py
`ErroreUtente(codice=400)` ← `NonTrovato(404)`, `Conflitto(409)`, `ErroreSchema(422, .errori=[{"campo","errore"}])`, `ErrorePercorso(400)`, `ErroreLavoro(400)`. `str(e)` si mostra. `Annullato` non è un ErroreUtente. Il pannello: `ErroreUtente` -> stato `e.codice`, corpo `{"errore": str(e)}` più `"errori"` se `ErroreSchema`.

### avanzamento.py
```python
Avanza = Callable[..., None]
muto(frazione, messaggio="")                      # predefinito di ogni funzione del motore
fetta(avanza, da: float, a: float) -> Avanza      # fase che occupa da..a del lavoro
AvanzaLavoro(lavoro_id, passo_s=0.5)              # quello vero, lo crea operaio.py
```

### schema.py
```python
FREQ_LAVORO=48000  DURATA_MAX_BRANO_S=86400  ANTEPRIMA_MAX_S=120  TRACCE_MAX=64  SPENTO_DB=-60.0
BUS=("voci","batteria","strumenti")  DESTINAZIONI=BUS+("master",)  STILI=("naturale","calda","moderna")
FORMATI=("wav16","wav24","flac","mp3","tracce_zip")   RUOLI: dict   RUOLO_DA_DEMUCS: dict   LAVORI: dict
predefiniti_traccia(ruolo) -> dict
predefiniti(ruoli: {traccia_id: ruolo}) -> dict           # mix neutro completo
valida(dati, ruoli) -> dict                               # copia completa; ErroreSchema
valida_lavoro(tipo, dati) -> dict
riallinea(parametri, ruoli) -> dict                       # tracce sparite tolte, tracce nuove MUTE
esporta() -> dict                                         # GET /api/schema
```
Ruoli: cassa rullante panoramici batteria basso chitarra tastiera voce cori ambiente mix_stereo altro.
Predefiniti: tutti i processori di traccia **spenti** ma già regolati per il ruolo; mandate a −60; riverbero ed eco accesi (muti finché nessuno manda); master: limiter −1 dBTP acceso, −14 LUFS. Chiave mancante = predefinito; chiave ignota = errore.
`esporta()`: `{v, parametri, ruoli:{r:{nome,bus,predefiniti}}, predefiniti:{bus,riverbero,eco,master}, lavori, limiti:{freq_lavoro,durata_max_brano_s,anteprima_max_s,tracce_max,spento_db}, stili, formati}`. Nodi di `parametri`: `{"tipo","nome",...}` con tipo
`oggetto {campi}` · `mappa {max, elemento}` · `lista {min, max, elemento}` · `numero {min,max,predefinito,unita,passo,scala:"lin"|"log"}` · `si_no` · `scelta {valori}` · `id` · `testo {max}`; `nullo:true` = ammette `null`; `obbligatorio:true` = va dato.

### filtri.py (unica fonte dei coefficienti; il JS usa BiquadFilterNode)
```python
biquad(tipo, freq, gain_db=0, q=1, fs=48000) -> (b0,b1,b2,a1,a2)   # campana scaffale_basso scaffale_alto notch passa_alto passa_basso
biquad_filtro("passa_alto"|"passa_basso", freq, pendenza, fs=48000) -> [biquad]    # hpf/lpf dello schema: 1 o 2 in fila
risposta_db(biquad, freq, fs=48000) -> float
risposta_eq_db(bande, freq, fs=48000) -> float
```
**Trappole Web Audio**: gli scaffali ignorano Q (come qui); in `lowpass`/`highpass` il campo Q è in **dB**: `Q_nodo = 20*log10(q)`. Quindi 12 dB/ott: −3.0103; 24 dB/ott: due nodi, −5.3329 e +2.3226. Tipi: campana=peaking, scaffale_basso=lowshelf, scaffale_alto=highshelf, notch=notch. `AudioContext({sampleRate: 48000})`.

### percorsi.py
```python
DATI AUDIO SORGENTI MODELLI: Path        BYTE_MAX_SORGENTE = 4 GiB
dentro(radice, relativo) -> Path         # ErrorePercorso se esce, assoluto, "\", controlli, collegamenti
audio(rel) -> Path                       # file di /audio che esiste
sorgente_disco(rel) -> Path              # file di /sorgenti ammesso
sfoglia(rel="") -> {"dir","sopra","cartelle":[{nome,percorso}],"file":[{nome,percorso,byte,tipo,modificato}],"troncato"}
tipo_file(nome) -> "audio"|"video"|None   estensione(nome)   relativo(Path) -> str
cartella_progetto(p) cartella_sorgente(p,s) file_originale(p,s,nome) file_lavoro(p,s) cartella_brano(p,b)
file_traccia(p,b,t) file_picchi(file_wav) file_resa(p,b,r,est) file_caricamento(u) cartella_lavoro(l) cartella_cestino(c)
with scrittura_atomica(dest) as tmp:      # stessa estensione; a posto solo se tutto va bene
togli_cartella(Path) -> int               # solo _lavori/l* e _cestino/c*
peso(Path) -> int     spazio() -> {"disco":{totale,libero},"progetti":{id:byte},"cestino","caricamenti","lavori","convertiti","copie"}
nome_pulito(testo, massimo=120) -> str    nome_file(testo, est) -> str
```

### onda.py (WAV e picchi senza numpy)
```python
info_wav(Path) -> InfoWav(canali,freq,bit,decimale,inizio,campioni; .passo .durata_s)
testata_wav(canali, freq, bit, decimale, byte_dati, lungo=False) -> bytes     # lungo = lascia il posto per RF64
Tratto(Path, da=0.0, a=None, max_s=None)  # .totale (byte) .campioni .info .leggi(inizio=0, fine=None) -> Iterator[bytes]
PASSI_PICCHI = (256, 2048, 16384)
scrivi_picchi(Path, freq, canali, campioni, livelli: [(passo, bytes int16 LE [punto][canale][min,max])])
leggi_picchi(Path, da=0.0, a=None, punti=1000) -> {"da","a","durata_s","canali","punti","min":[[..]per canale],"max":[[..]]}
```
Interi, 32767 = fondo scala. Punti di un livello = ceil(campioni/passo). `Tratto` serve a `/audio?da=&a=` con Range: `Content-Length` e `Content-Range` si calcolano su `.totale`.

### archivio.py
Tutte le letture ignorano ciò che è nel cestino; tornano dict pronti per il JSON (mai percorsi).
```python
prepara()                                             # all'avvio, tutti e due i processi
with transazione():                                   # più chiamate, tutto o niente (file compresi); breve
id_valido(v) -> int                                   # per gli id nell'URL (NonTrovato se assurdi)

progetto_crea(nome, nota="")  progetti()  progetto(id)  progetto_modifica(id, {nome?,nota?})
sorgente_da_disco(progetto_id, percorso)              # + accoda analizza_sorgente, che prima COPIA
sorgenti(progetto_id)  sorgente(id)  sorgente_modifica(id, {nome?,riferimento?})  proposte(sorgente_id) -> dict|None
sorgente_file(id, lavoro=True) -> Path                # lavoro.wav, o l'originale copiato con lavoro=False
sorgente_copiata(id, byte) -> bool   sorgente_analizzata(id, info, analisi) -> bool

caricamento_apri(progetto_id, nome, totale)           # {id,ricevuti,totale,stato,...}: ritrova quello interrotto
caricamento(id)  caricamento_avanza(id, da, a) -> bool  caricamento_finisci(id) -> sorgente
caricamento_annulla(id) -> bool   caricamenti_scaduti(ore=72) -> int

brano_crea(progetto_id, nome, ritagli, allinea=True)  # + accoda crea_brano
brano_pronto(brano_id, tracce_nuove, durata_s, allineamento=None) -> [traccia]   # + versione «Così com'è»
brani(progetto_id)  brano(id) (con "tracce")  brano_modifica(id, {nome?,nota?})
tracce_aggiungi(brano_id, [TracciaNuova]) -> [traccia]
tracce(brano_id)  traccia(id)  traccia_file(id) -> Path  ruoli(brano_id) -> {id: ruolo}
traccia_modifica(id, {nome?,ruolo?,ordine?})

versione_crea(brano_id, parametri, nome, origine="manuale", padre_id=None, motivi=None, stile=None, lavoro_id=None, nota="")
versioni(brano_id)          # senza parametri e motivi, con n_motivi e rese
versione(id)                # completa, parametri già riallineati
versione_modifica(id, {nome?,nota?,preferita?})       # preferita: una sola per brano
resa_aggiungi(versione_id, file: Path, formato, durata_s, misure, ascolto: bool)
rese(versione_id)  resa(id)  resa_file(id) -> (Path, nome_per_scaricare)

lavoro_accoda(tipo, parametri)  lavoro(id)  lavori(progetto_id=None, brano_id=None, aperti=False, limite=100)
lavori_dopo(rev) -> (rev, [lavoro])                   # rev=-1: solo punto d'inizio
lavoro_annulla(id)  lavoro_parti(id)
# operaio:
lavoro_prendi(tipi=None) -> dict|None   lavoro_progresso(id, frazione, messaggio=None) -> bool
lavoro_aspetta(id, messaggio) -> bool   lavoro_riparte(id) -> bool
lavoro_chiudi(id, "fatto"|"errore"|"annullato", risultato=None, errore=None) -> bool
lavori_recupera() -> dict   battito(nome)   battito_eta(nome) -> float|None

cestina(tipo, id) -> voce   cestino() -> [voce]   ripristina(voce_id) -> {"tipo","id"}
cestino_svuota(voce_id=None) -> byte                  # DEFINITIVO
```
`TracciaNuova = {"file": Path, "nome", "ruolo", "origine": ritaglio|separazione|pulizia|sottrazione, "madre_id"?, "sorgente_id"?, "dettagli"?}`: WAV **float a 48 kHz** in `cartella_lavoro(id)`, con **accanto il `.picchi`** (`percorsi.file_picchi`).

Forme:
- progetto `{id,nome,nota,creato,aggiornato}` (elenco: + `n_sorgenti,n_brani`)
- sorgente `{id,progetto_id,nome,tipo,origine:disco|caricata,percorso_origine,byte,stato:da_copiare|da_analizzare|pronta|errore,errore,durata_s,canali,freq,codec,riferimento,analisi,creato,aggiornato}`. Copia fallita: resta `da_copiare` con `errore`; si ritenta con un nuovo `analizza_sorgente`.
- brano `{id,progetto_id,nome,nota,stato:in_preparazione|pronto|errore,errore,durata_s,ritagli,allineamento,creato,aggiornato,tracce}` (elenco: `n_tracce,n_versioni` invece di `tracce`)
- traccia `{id,brano_id,nome,ruolo,ordine,origine,madre_id,sorgente_id,durata_s,canali,dettagli,creato}`
- versione `{id,brano_id,padre_id,nome,nota,origine,stile,parametri,motivi,preferita,lavoro_id,creato,rese}`
- resa `{id,versione_id,brano_id,formato,ascolto,byte,durata_s,misure,creato}`
- lavoro `{id,tipo,parametri,stato,progresso,messaggio,errore,risultato,progetto_id,brano_id,sorgente_id,annulla,forza,tentativi,creato,iniziato,finito,rev}`
- voce del cestino `{id,tipo:progetto|sorgente|brano|traccia|versione|resa,oggetto_id,progetto_id,nome,byte,creato}`

### gusto.py (lo chiama il pannello; l'operaio legge)
`dopo_salvataggio(versione_id) -> bool` dopo ogni POST di versione · `dopo_preferita(versione_id) -> bool` dopo PATCH `preferita:true` · `azzera() -> int` ·
`leggi() -> {ruolo|"master": {volume_db|bassi_db|medi_db|alti_db|riverbero_db|eco_db|larghezza: {"valore","mediana","osservazioni","unita"}}}`. L'automix somma `valore`; `bassi/medi/alti` = guadagno dell'eq a 100, 1000, 8000 Hz.

## 2. Catena del suono (motore e anteprima usano le STESSE formule)
Coefficiente `c(ms) = exp(-1/(ms*0.001*fs))`. dB di un'ampiezza: `20*log10(max(a,1e-8))`. «Collegato» = un solo rivelatore per tutti i canali: `max(|x_ch|)`.

**Traccia** (ordine fisso): fase · ritardo `round(ms*48)` campioni (negativo = anticipo) · larghezza · hpf · lpf · gate · eq · compressore · deesser · saturazione · gain+automazione · pan · bus; mandate dopo pan.
- **Larghezza** (solo stereo): `M=(L+R)/2, S=(L-R)/2*w, L=M+S, R=M-S`.
- **Gate**: `inv = max(a, inv*c(10))` con `a` ampiezza collegata. Aperto se `dB(inv) > soglia`; si chiude sotto `soglia-3` dopo `tenuta_ms`. Obiettivo 0 o `-riduzione_db`; `g = ob + (g-ob)*c(attacco se ob>g, altrimenti rilascio)`. Stato iniziale: chiuso.
- **Compressore**: `L=dB(a)`, `o=L-soglia`, `k=ginocchio`, `s=1-1/rapporto`. `r = 0` se `2o<=-k`; `r = s*(o+k/2)²/(2k)` se `|2o|<k`; altrimenti `r = s*o`. `R = r+(R-r)*c(attacco se r>R, altrimenti rilascio)`. `g = 10^((trucco-R)/20)`; `y = x*(mix*g + 1-mix)`. Con `ascolta_da_hz` > 0 il rivelatore sente `x` dopo un passa alto a 12 dB/ott; il guadagno va sul segnale intero. 0 = spento.
- **De-esser**: `alta = passa_alto 12 dB/ott a freq`; `o = max(0, dB(collegato alta)-soglia)`, `r = min(max_db, 0.75*o)`, smussato come il compressore con attacco 1 ms e rilascio 60 ms; `y = (x-h) + h*10^(-R/20)`, `h` = passa alto del PRIMO ordine a `freq` (basso e alto sommati ridanno il segnale; con `alta` al suo posto lo sfasamento alzava le frequenze sotto il taglio).
- **Saturazione**, `g=10^(drive/20)`, guadagno 1 ai segnali piccoli: nastro `tanh(gx)/g`; valvola `(tanh(gx+0.2)-tanh(0.2))/(g*(1-tanh(0.2)²))` poi passa alto 10 Hz; morbida `x/(1+|gx|)`. `y = mix*s+(1-mix)*x`. Motore e anteprima: 4x a fase lineare.
- **Automazione**: `db` interpolati in linea retta nel tempo del brano, prima e dopo i punti estremi il valore resta fermo; si **somma** a `gain_db`. Elenco vuoto = 0.
- **Pan** = `StereoPannerNode`: mono `x=(p+1)/2`, `L=cos(xπ/2)`, `R=sin(xπ/2)` (−3 dB al centro); stereo `p<=0`: `x=p+1`, `L=L+R*cos(xπ/2)`, `R=R*sin(xπ/2)`; `p>0`: `x=p`, `L=L*cos(xπ/2)`, `R=R+L*sin(xπ/2)`. Dopo il pan tutto è stereo.
- **Solo/muto**: se almeno una traccia ha `solo`, suonano solo quelle con `solo` e senza `mute`. Traccia muta = mute anche le mandate. I gruppi uguale: un gruppo muto zittisce le sue tracce, con un gruppo in solo suonano solo quelle dei gruppi in solo (`mixer.suonano`).
- **Comando** (`compressore.comando_id`): il rivelatore sente quella traccia com'è registrata, al suo posto nel tempo ma senza trattamento, anche se è muta.

**Bus**: eq · compressore · saturazione · gain_db -> master.
**Riverbero** (ingresso = somma delle mandate; uscita dritta al master): convoluzione L con hL, R con hR, impulso deterministico identico in Python e JS:
1. rumore uniforme −1..1 con mulberry32, seme 1 per L e 2 per R, `n=ceil(min(10, 1.2*decadimento)*48000)` valori: `u=mulberry32()` in [0,1), `r=2u-1`;
2. `basso = passa_basso(q=0.7071) a smorzamento_hz`, `alto = r-basso`; `h[t] = basso*10^(-3t/decadimento) + alto*10^(-3t/(0.35*decadimento))`;
3. attacco: sala `h*=min(1,t/0.03)`; piastra niente; stanza: si aggiungono i colpi L `(0.0079,0.0131,0.0193,0.0277,0.0389)` s e R `(0.0097,0.0151,0.0223,0.0311,0.0431)` s (al campione `round(t*48000)`), ampiezze `(1.5,-1.2,1.0,-0.8,0.6)`;
4. passa alto 12 dB/ott a `hpf_hz`; ogni canale diviso per `sqrt(sum(h²))`; davanti `round(predelay*48)` zeri. `ConvolverNode.normalize=false`. Uscita per `livello_db`.
```
mulberry32(a): a=(a+0x6D2B79F5)|0; t=imul(a^a>>>15,1|a); t=t+imul(t^t>>>7,61|t)^t; return ((t^t>>>14)>>>0)/4294967296
```
**Eco** (`D=round(tempo_ms*48)`, `f` = passa basso 12 dB/ott a `lpf_hz`): `e[n]=f(w[n-D])`, `w = ingresso + ripetizioni*e`, uscita `e*livello`. Ping-pong: ingresso `(L+R)/2` solo in `wL`; `wR = ` `eL` (senza attenuazione), `wL = ingresso + ripetizioni*eR`. (Nel browser un anello non scende sotto 128 campioni.)
**Master**: eq · compressore · saturazione · larghezza · mono_sotto_hz (0 = spento; passa alto 24 dB/ott sul solo S) · abbina (curva misurata sul mix PRIMA dell'eq del master, così il carattere resta) · dissolvenze (sin²) · volume verso `lufs` · limiter (1 o 3 bande). Anteprima (`audio/finale.js`, `audio/volume.js`): stesso limiter; volume stimato sul tratto, o quello della resa se i parametri sono gli stessi; abbina solo con la curva di una resa. Il limiter ha due strade: i picchi rilasciano col tempo scelto; i gravi (sotto 500 Hz circa) sono tenuti 1000 campioni (21 ms), così il guadagno non ondeggia con le onde di un basso.
Durata della resa: brano + coda (massimo 3 s, finché supera −60 dBFS).

## 3. `motore/` (firme)
`avanza: Avanza = muto` sempre ultimo e per nome.

```python
# io_audio.py
FS = 48000
sonda(percorso: Path) -> dict                      # {"durata_s","canali","freq","codec","formato","bit":int|None}; ErroreLavoro se non c'è audio
decodifica(ingresso: Path, uscita: Path, *, avanza=muto) -> float      # ffmpeg -> WAV float32 48 kHz (RF64 oltre 4 GB), >2 canali -> stereo; torna i secondi
leggi(percorso: Path, da: float = 0.0, a: float | None = None) -> np.ndarray
blocchi(percorso: Path, secondi: float = 30.0) -> Iterator[np.ndarray]
scrivi(percorso: Path, audio: np.ndarray, formato: str = "float32", freq: int = FS) -> None     # "float32"|"pcm24"|"pcm16"; i PCM con dither TPDF
Scrittore(percorso, canali, formato="float32", attesi=0, freq=FS)      # WAV a pezzi; oltre 4 GB `attesi` (campioni previsti) è obbligatorio: esce RF64
vuoto(forma, tipo=float32) · copia(x) · picco(x) · mono(x)     # per array lunghi quanto il brano; spazio_libero(cartella, byte) -> ErroreLavoro se manca
codifica(ingresso: Path, uscita: Path, formato: str, titolo: str = "", etichette: dict | None = None, *, avanza=muto) -> float      # "flac" (24 bit) | "mp3" (320k)   -> dB tolti
ricampiona(audio: np.ndarray, da_fs: int, a_fs: int) -> np.ndarray      # soxr VHQ

# effetti.py: funzioni pure, stessa forma in uscita; p = blocco dello schema; attivo=False -> x invariato
fase_ritardo(x, inverti: bool, ritardo_ms: float) ; larghezza(x, w: float) ; filtro(x, p, tipo: "passa_alto"|"passa_basso") ; eq(x, bande: list)
gate(x, p) ; deesser(x, p) ; saturazione(x, p)
compressore(x, p) -> tuple[np.ndarray, float]      # (audio, riduzione massima in dB)
volume(x, gain_db: float, automazione: list) ; pan(x, p: float) -> (n,2)
impulso_riverbero(p) -> np.ndarray (n,2) ; riverbero(x, p) ; eco(x, p)          # x e uscita (n,2), solo suono trattato, con coda

# mixer.py
tratta_traccia(audio, p: dict) -> np.ndarray       # tutta la catena fino al pan, (n,2)
mixa(file: dict[int, Path], parametri: dict, da: float = 0.0, a: float | None = None, *, avanza=muto) -> np.ndarray     # (n,2) prima del master

# master.py
masterizza(mix: np.ndarray, p: dict, riferimento: Path | None = None, *, avanza=muto) -> tuple[np.ndarray, dict]   # p = parametri["master"]; dict = info
abbina(audio, riferimento: Path, intensita: float) -> np.ndarray
limiter(x, tetto_db: float, rilascio_ms: float) -> tuple[np.ndarray, float]     # picco vero 4x; (audio, riduzione massima dB)
misura(audio: np.ndarray) -> dict                  # misure della resa, §4
picco_vero_pezzi(pezzi: Iterable[np.ndarray]) -> float     # come picco_vero, ma di un file letto a pezzi: pezzi (tranne l'ultimo) di almeno 98 campioni

# disco.py
a_44100(audio, tetto_db) -> (audio, dB tolti)      disco(voci, p, cartella, mix, *, avanza=muto) -> (zip, dettagli)      cue(titolo, artista, voci) -> bytes

# analisi.py
analizza(percorso: Path, *, avanza=muto) -> dict   # §4, a blocchi: regge 3 ore
picchi(percorso: Path, uscita: Path | None = None, *, avanza=muto) -> Path      # scrive il .picchi (accanto al WAV se uscita=None)
misura_traccia(audio: np.ndarray) -> dict          # §4 «dettagli», per tracce e automix
spettro(audio: np.ndarray) -> dict                 # {"freq":[...31 terzi d'ottava, 20..20000],"db":[...]}

# automatico.py
automix(tracce: list[dict], stili: list[str], riferimento: Path | None = None, riferimento_id: int | None = None,
        gusto: dict | None = None, *, avanza=muto) -> list[dict]
    # tracce = righe di archivio.tracce + "percorso": Path. Torna [{"stile","nome","parametri","motivi"}]; parametri passa schema.valida.
    # tracce con figlie (madre_id) : suonano le figlie, la madre resta muta. Mai le due insieme. Lo si scrive nei motivi.

# allinea.py
trova_scarto(riferimento: np.ndarray, altro: np.ndarray, massimo_s: float = 120.0) -> dict
    # {"scarto_s","deriva_ppm","fiducia":0..1}; scarto positivo = in «altro» lo stesso suono arriva DOPO
applica(audio: np.ndarray, scarto_s: float, deriva_ppm: float, campioni: int) -> np.ndarray      # lungo esattamente `campioni`
SOGLIA_FIDUCIA: float                              # sotto: non si applica, lo si dice

# separa.py
separa(ingresso: Path, cartella: Path, parti: int = 4, qualita: str = "normale", *, avanza=muto) -> list[dict]     # [{"file","nome","ruolo","dettagli"}]
sottrai(completo: Path, strumentale: Path, uscita: Path, *, avanza=muto) -> dict                 # §4 «sottrazione»; allinea da sé

# pulizia.py
pulisci(ingresso: Path, uscita: Path, p: dict, *, avanza=muto) -> dict     # p = parametri di «pulisci»; ordine: declip, clic, ronzio, rumore

# brani.py
trova(percorso: Path, sensibilita: float = 0.5, durata_min_s: float = 90, durata_max_s: float = 900, *, avanza=muto) -> dict       # §4
ritaglia(ritagli: list[dict], sorgenti: dict[int, dict], cartella: Path, allinea: bool = True, *, avanza=muto) -> tuple[list[TracciaNuova], float, dict | None]
    # sorgenti = {id: {"percorso": Path, "nome": str}}; torna (tracce, durata_s, allineamento). Scrive WAV e .picchi. Tracce tutte lunghe uguali.

# operaio.py
main() -> None                                     # python -m motore.operaio ; importarlo non fa partire niente
esegui(lavoro: dict) -> dict                       # un lavoro, torna il risultato (§4)
```
**Demucs (provato in questa immagine, rete spenta)**: `demucs.pretrained.get_model("htdemucs_ft"|"htdemucs_6s", repo=MODELLI/"demucs")`, `demucs.apply.apply_model(modello, mix[1,2,n], shifts=, overlap=0.25, device="cpu", callback=f)`. 44100 Hz: ricampionare avanti e indietro. `callback(d)` a inizio e fine di ogni pezzo (`d["model_idx_in_bag"]`, `d["models"]`, `d["segment_offset"]`, `d["state"]`): un'eccezione da lì ferma tutto, quindi ci si chiama `avanza`. Senza `repo=` cerca la rete e fallisce. `sphn`, `lameenc`, `huggingface_hub` non ci sono: non usare `demucs.api`, `demucs.separate`, `demucs.audio`.
**DeepFilterNet** (`rumore.metodo="voce"`): `deep-filter -D -a <riduzione_db> -o <cartella> <file.wav>`. Esce **PCM 16 bit** e con `-D` **1440 campioni più corto**: portare il picco a −1 dBFS prima e ripristinarlo dopo, allungare la coda **allo specchio** (non zeri: tace 30 ms prima di ogni pausa) di 1440 campioni più quelli per arrivare a un multiplo di 480. Per lo stesso motivo i blocchi sotto −70 dB entrano con un soffio a −65 dBFS ed escono com'erano, abbassati di `riduzione_db`. Vuole 48 kHz.

### Giro dell'operaio
1. `archivio.prepara()`, `lavori_recupera()`, filo a parte con `battito("operaio")` ogni 15 s, SIGTERM = finisce il passo, esce (il lavoro lo riprende il riavvio).
2. `lavoro_prendi()` ogni secondo; `cartella_lavoro(id)` creata e tolta in `finally`.
3. `esegui` -> `lavoro_chiudi(id,"fatto",risultato)`; `Annullato` -> `"annullato"`; `ErroreUtente` -> `"errore"` con `str(e)`; altro -> traccia nel registro e `"errore"` generico. Registrazione degli oggetti e `lavoro_chiudi` nella stessa `transazione()`: così un riavvio non raddoppia le tracce.
4. `analizza_sorgente`: se `stato=="da_copiare"` copia da `sorgente_disco(percorso_origine)` a `file_originale` (`scrittura_atomica`, a blocchi, con `avanza`; prima controlla lo spazio libero) e `sorgente_copiata`; poi `decodifica` in `file_lavoro`, `picchi`, `analizza`, `sorgente_analizzata`.
5. **Semaforo, solo `separa`** (`sys.path` + `/semaforo`): `gpu()` da solo non si può interrompere, quindi si prova a passi:
```python
while True:
    if archivio.lavoro(id)["forza"]:  cm = contextlib.nullcontext(); segno = semaforo.Segno("uso", "mixaggio"); break   # togli() in finally
    cm = semaforo.gpu("mixaggio", 0, attesa_max=0, ram_mb=RAM_SEPARA_MB, dice=registro)
    try: cm.__enter__(); break
    except TimeoutError: lavoro_aspetta(...) la prima volta; avanza(0) (solleva Annullato); sleep(3)
lavoro_riparte(id)
```
   La riserva del semaforo è 8 GB oltre a `ram_mb`: con poca memoria libera l'attesa è la norma, «parti comunque» deve funzionare.

## 4. Formati dei dati
**analisi della sorgente** (`sorgente.analisi`)
```json
{"v":1,"lufs":-18.2,"lra":7.1,"picco_db":-0.1,"picco_vero_db":0.3,"rms_db":-20.4,"cresta_db":20.3,"correlazione":0.72,"sbilancio_db":0.4,
 "clipping":{"campioni":812,"tratti":95,"gravita":"nessuno|lieve|forte","secondi":[12.3]},
 "ronzio":{"presente":true,"freq":50,"sporgenza_db":14.2},
 "rumore":{"fondo_db":-61.0,"rapporto_db":42.0},
 "spettro":{"freq":[20,25],"db":[-60.1,-55.0]},
 "avvisi":[{"livello":"info|attenzione|grave","testo":"..."}]}
```
`lufs`, `lra`, `correlazione`, `sbilancio_db` possono essere `null` (silenzio, mono). `sbilancio_db` = quanto il sinistro è più forte del destro (energia media, dB); solo file a 2 canali, manca nelle analisi vecchie. Oltre 3 dB avviso «attenzione», oltre 30 «grave» (canale muto): soglie non tarate su registrazioni vere, e niente viene corretto. `secondi`: al massimo 50.
**dettagli di traccia**: `{"lufs","picco_db","rms_db","cresta_db","correlazione","spettro"}` più, secondo l'origine:
`"separazione":{"modello","residuo_db"}` · `"pulizia":{"passi":[{"cosa","testo","valore"}]}` · `"sottrazione":{"credibile":bool,"fiducia":0..1,"scarto_s","deriva_ppm","guadagno_db","residuo_db","testo"}`.
**allineamento del brano** (o `null`): `{"riferimento_id": sorgente, "voci":[{"sorgente_id","scarto_s","deriva_ppm","fiducia","applicato":bool,"polarita":1|-1,"testo"}]}`. `polarita` -1 = l'onda sembra rovesciata rispetto al riferimento (almeno 3 punti netti, 80% d'accordo): solo un avviso nel `testo`, l'audio non si tocca. Nei brani creati prima il campo manca.
**proposte di brani** (`risultato` di `trova_brani`, `archivio.proposte`): `{"proposte":[{"da","a","durata_s","tipo":"brano|spezzone|parlato","fiducia":0..1,"lufs","perche"}],"curva":{"passo_s":1.0,"db":[...]}}`, in ordine di tempo, senza sovrapposizioni.
**motivi**: `[{"traccia":12|"voci"|"batteria"|"strumenti"|"riverbero"|"eco"|"master","cosa":"Taglia bassi","campo":"tracce.12.hpf.freq","valore":95.0,"unita":"Hz","perche":"frase intera in italiano","misura":{"nome":"energia sotto 80 Hz","valore":-18.3,"unita":"dB"}|null}]`.
**misure della resa**: `{"lufs","lra","picco_vero_db","picco_db","cresta_db","correlazione","guadagno_db","riduzione_limiter_db","riduzioni":{"12":4.2,"voci":1.0,"master":2.1},"avvisi":[{"livello","testo"}]}`.
**risultato dei lavori**: analizza_sorgente `{"sorgente_id"}` · trova_brani come sopra · crea_brano `{"brano_id","tracce":[id]}` · separa, pulisci, sottrai `{"brano_id","tracce":[id]}` · automix `{"brano_id","versioni":[id]}` · rendi, esporta `{"resa_id"}`.
Dopo separa/pulisci/sottrai le versioni vecchie non cambiano (tracce nuove mute): è l'interfaccia che propone di usare le nuove al posto della madre.

## 5. API: precisazioni
- Creazioni 201 con l'oggetto; elenchi = array; cancellazioni = voce del cestino (200). Corpo JSON massimo 2 MB.
- `POST /progetti/{id}/importa {percorsi:[...]}` (1..200) -> `[sorgente]`.
- `GET /caricamenti`: invii a metà. `carica` accetta anche `impronta` (64 cifre esadecimali: due file diversi con lo stesso nome non si cuciono) e `id` (ultimo pezzo ripetuto = stessa sorgente, mai doppia).
- `POST /progetti/{id}/carica?nome=&totale=&offset=&impronta=&id=`: corpo grezzo. `caricamento_apri`; se `offset != ricevuti` -> **409** `{"errore","ricevuti"}`; scrive a flusso da `offset` in `file_caricamento` (fsync, poi `caricamento_avanza` ogni ~8 MB, così un taglio non perde tutto); fuori `{"caricamento_id","ricevuti","totale","sorgente":null|{...}}`. Corpo vuoto con `offset=0` = «a che punto sono?». `DELETE /caricamenti/{id}` annulla.
- `POST /progetti/{id}/brani`: `ritagli` -> così; `multitraccia` -> ritagli con `da:0, a:null`. Campo `allinea` facoltativo: predefinito vero coi ritagli, falso con multitraccia (stesso registratore).
- `GET /sorgenti/{id}` ha in più `"proposte"`. `GET /sorgenti/{id}/audio` senza `da/a`: tutto, con Range; WAV oltre 4 GB: chiedere un tratto. `GET /tracce/{id}/audio`: `Tratto(..., max_s=120)`.
- `POST /brani/{id}/versioni {nome, parametri, origine?, padre_id?, nota?}`; `origine` da fuori solo manuale|copia. Poi `gusto.dopo_salvataggio`.
- `POST /lavori {"tipo": "...", ...parametri}`; da fuori mai `crea_brano`.
- `GET /cestino` · `POST /cestino/{id}/ripristina` · `DELETE /cestino/{id}?conferma=si` · `DELETE /cestino?conferma=si` -> `{"byte"}`; senza conferma 400.
- `GET /api/salute` -> 200 `{"ok":true}`: la chiama il controllo del container con `Host: 127.0.0.1:28484`. In più `"operaio_vivo"` (battito < 90 s).
- **SSE** `GET /eventi`: si apre con `event: stato` / `data: {"rev","operaio_vivo"}` e i lavori aperti; poi `event: lavoro` / `id: <rev>` / `data: {lavoro}` a ogni cambio (ogni 500 ms `lavori_dopo(rev)`), `event: stato` se cambia `operaio_vivo`, commento `: vivo` ogni 15 s. `Last-Event-ID` = da dove riprendere. Letture dell'archivio fuori dal ciclo asincrono (`anyio.to_thread`).

- **Convertire**: lavoro `converti {sorgente_id, formato, qualita, canali, freq, volume}` (`canali`: come_sono|stereo|mono|separati|coppie; `freq` 0 = com'è). Finito: `GET /lavori/{id}/scarica`; l'elenco è `GET /lavori?tipo=converti`. `volume` porta a -16 LUFS sentiti da due casse: un file mono che resta mono misura -19 (`converti.volume_pari`); se il picco vero supererebbe -1,5 dBTP comanda il picco.
- **Disco**: `PUT /progetti/{id}/scaletta {titolo, artista, formato, livelli, brani:[{versione_id, pausa_s, guadagno_db}]}` la salva (campo `scaletta` del progetto, `null` se non c'è). Lavoro `disco {progetto_id, ...scaletta}`, poi `GET /lavori/{id}/scarica` per una settimana. Finché è aperto, brani e versioni del progetto non si cestinano.
- **Copie** (`comune/copie.py`): `GET /copie` -> `{"copie":[{nome,byte,motivo,quando}],"errore","altro_disco","intera"}`; `POST /copie` ne fa una. Si ripristina solo da riga di comando.
- **Dividere**: `dividi_canali {sorgente_id, modo: separati|coppie}` lavora su una sorgente a più canali; `dividi_stereo {traccia_id}` su una traccia di un brano.
- **Accesso da internet**: `GET /accesso` -> `{"sito","nome":null|"..."}`, mai la password; `POST /accesso {nome, password}` (almeno 12 caratteri, 5 diversi); `DELETE /accesso`. Nell'archivio dati resta solo l'impronta scrypt (`accesso.json`). Senza nome e password non entra nessuno. Cambiarli chiude le sessioni aperte.
- **Ponte delle schede audio** (`ponte/ponte.py`, gira fuori dai container, su Windows, Linux e Mac): chiama lui `POST /ponte/battito {schede:[...], fatto?, ...}` -> `{"comando":null|{id, azione, ...}}`, quindi non apre porte. `GET /ponte` -> `{"casa","vivo","in_attesa","stato"?}`, vivo se il battito ha meno di 6 s. `POST /ponte {azione: prova|registra|ferma|aggiorna|rimanda, ...}` -> 202 `{"id"}`; un comando per volta, `ferma` passa sempre. Nel battito: `libero` (byte ancora registrabili, già tolta la riserva di 200 MB; null = non si sa), `presa.persi`, `presa.buchi_mix`, `ultima` = null | `{nome, persi, buchi:[secondi, max 50], buchi_mix}` dell'ultima presa con buchi; gli stessi campi stanno nel JSON accanto al WAV. `GET /ponte` aggiunge `libero_studio`. Sotto la riserva il ponte ferma e salva. La testata del WAV si riscrive ogni 5 s di audio e `ripara` la rifà prima di ogni invio. Blocchi buttati = zeri al loro posto; `input_overflow` = solo il secondo, durata ignota. Buco nel mix in cuffia: la parte taciuta si salta, il resto rimane in pari. Su Linux si elencano solo i dispositivi ALSA `hw:`.
- **Ciclo senza schiocco** (`audio/confronto.js`: `stacca`, `cuci`): anteprima e confronto chiedono 10 ms prima dell'inizio e li mischiano negli ultimi 10 ms del tratto, durata invariata. Se il tratto comincia prima di 0,01 s, o nell'anteprima supera 119,99 s, rampa di 3 ms ai due capi. Solo ascolto, la resa non cambia.
- **Differenza** (`audio/confronto.js`: `sottrai`): voce `{chiave, meno:[mix, originale]}`, dopo le due da cui nasce. Mix portato ai LUFS dell'originale, poi sottratto campione per campione; non si pareggia, segue il guadagno dell'originale. Fuori dall'ascolto alla cieca. Solo se il brano ha un originale intero.
- **Bozze** (`stato.js`: `bozze`): `localStorage["bozza.<versione_id>"] = {quando, v, radice}`, scritta 2 s dopo l'ultimo cambio non salvato, ultime 5. Si ignora se `v` dello schema è diverso.
- Dal cancello di internet (`pannello/fuori.py`) le modifiche su `/accesso` e `/ponte` sono rifiutate con 403; `GET /ponte` risponde `{"casa":false,"vivo":false}`.

## 6. Immagini e prove
- `docker compose build` -> `mixaggio_pannello`, `mixaggio_operaio`. Il pannello parte con `python -m uvicorn pannello.app:app`, l'operaio con `python -m motore.operaio`. Se `app.py` o `operaio.py` non si importano, la costruzione si ferma.
- Prove, anche senza ricostruire dopo un cambio al codice (la cartella si monta sopra `/app`):
```
docker build --target prove -f motore/Dockerfile -t mixaggio_operaio:prove .
docker run --rm --name mixaggio_prova_x --network none --memory 6g --tmpfs /tmp:size=2g -v "$PWD":/app:ro mixaggio_operaio:prove python -m pytest -q -p no:cacheprovider tests/test_mixer.py
```
- `tests/conftest.py`: `studio` (archivio provvisorio), `fai_wav(percorso, secondi, canali, hz)`, `brano_pronto(tracce, secondi)`. Pacchetti nuovi: riga con sha256 in `requirements-*.txt` (si installa con `--no-deps`).
- Nel container `/tmp` è 1 GB: file grandi solo in `cartella_lavoro`.
