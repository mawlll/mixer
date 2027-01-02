# Mixer

Studio di mixaggio, tutto sul tuo computer: niente abbonamenti, niente file mandati fuori. Entrano registrazioni (concerti, prove, tracce separate), escono mix finiti. Può decidere da solo, spiegando ogni scelta, oppure lasciarti toccare ogni parametro.

## Avvio
Dalla cartella del programma:
```
docker compose up -d            accende (riparte da solo insieme a Docker)
docker compose stop             spegne: il lavoro in corso riprende alla prossima accensione
docker compose up -d --build    ricostruisce dopo una modifica al codice
docker compose logs operaio     il registro, se un lavoro va in errore
```
Pagina: <http://127.0.0.1:28484>, solo da questo computer. Serve un processore a 64 bit x86 (Intel o AMD) e una decina di GB liberi; la prima volta scarica circa 1,5 GB. Gli stessi comandi valgono su Windows, Linux e Mac. Su Linux va anche Podman 5.7 o più recente: `BUILDAH_FORMAT=docker podman-compose up -d --build`.

La versione installata è in fondo a Impostazioni; le novità sono in `CHANGELOG.md`.

Il motore usa 4 processori. Per cambiare: `MIXAGGIO_CPU`, numero intero, nel file `.env` (copia di `.env.esempio`), mai oltre quelli che Docker vede, altrimenti non parte.

## Come si usa
1. **Progetti**: uno per gruppo o disco. Dentro si importano le registrazioni: «Sfoglia il disco», oppure trascinando i file. L'analisi parte da sola.
2. **Riferimento**: dal menu di una registrazione segna un master in studio. Il mix automatico si avvicina a quel suono.
3. **Taglia**: apre un concerto o una prova intera e propone dove stanno i brani. Controlla inizio e fine a orecchio: un attacco piano può mancare di una ventina di secondi.
4. **Brano da più registrazioni** (mixer più registratore in sala): scegli le registrazioni e un tratto. Il programma le mette in pari da solo e dice quanto è sicuro; se non ci riesce lo scrive.
5. **Banco**: volume, pan, equalizzatore, compressore, gate, de-esser, saturazione, riverbero, eco, automazione, bus e master. L'anteprima suona subito, su un tratto in ciclo, e passa da volume finale e limiter come il file: «Finale» li spegne. Ogni gruppo ha muto e solo, il compressore può farsi comandare da un'altra traccia, una banda dell'equalizzatore può muoversi da sola («Si muove»), il master ha le dissolvenze. Ascolto in mono, correlazione e volume percepito sul master. Su telefono mostra una parte per volta. «A parole» capisce frasi come «voce più avanti» o «meno bassi». Se il browser si chiude con cambi non salvati, alla riapertura della stessa versione il Banco chiede se riprenderli o buttarli.
6. **Lavorazioni** su una traccia: separa le parti (voce, batteria, basso, altro), pulisci (rumore, ronzio, clic, picchi tagliati), ricava la voce per sottrazione. Nascono tracce nuove, quella di partenza resta.
7. **Mix automatico**: tre versioni, naturale, calda e moderna, ognuna coi suoi perché.
8. **Rendi** produce il file vero. **Confronto** fa ascoltare le versioni a volume pari, anche alla cieca, accanto all'originale. Mentre suona, i bottoni «Originale» e «Mix» passano dall'uno all'altro all'istante, senza fermare (tasti O e M); «Mix» è l'ultima versione scelta nell'elenco. «Differenza» fa sentire solo quello che il mix scelto ha cambiato (mix meno originale): se è piano, il mix ha cambiato poco.
9. **Esporta**: WAV 24 o 16 bit, WAV a 44,1 kHz per CD, FLAC, MP3 320, oppure le tracce trattate in uno zip.
10. **Disco**: dal progetto, «Prepara il disco». Ordine, pause, livelli. Esce uno zip con `disco.wav` e `disco.cue` da aprire col programma per masterizzare, oppure un file per brano. I livelli si possono solo abbassare; con «Tutti come il più piano» i brani vanno al volume del più piano. Lo zip resta una settimana.
11. **Registra**: dalle schede audio del computer, una traccia per ingresso, anche ascoltando un mix in cuffia. Serve il ponte (sotto).
12. **Converti**: file in MP3, M4A, Opus, OGG, FLAC o WAV, anche un file per canale. I file pronti restano una settimana. Con «Volume uniforme» un file mono che resta mono misura -19 LUFS invece di -16: suona da due casse, quindi si sente come gli altri.

Una registrazione a più canali si divide dal suo menu, «Dividi i canali»; una traccia stereo dal menu nel Banco, «Dividi sinistra e destra».

Ogni salvataggio è una versione nuova: si torna sempre indietro. Quello che cancelli va nel cestino, in Impostazioni.

## Schede audio
Docker e il browser non possono aprire una scheda audio. Lo fa il ponte, un piccolo programma da installare una volta. Su Windows:
```
powershell -ExecutionPolicy Bypass -File ponte\installa.ps1            installa e accende
powershell -ExecutionPolicy Bypass -File ponte\installa.ps1 -Avvio     lo accende anche insieme a Windows
powershell -ExecutionPolicy Bypass -File ponte\installa.ps1 -Togli     lo toglie
```
Su Linux e Mac:
```
sh ponte/installa.sh             installa e accende; si spegne con Ctrl+C
sh ponte/installa.sh --elenco    mostra le schede trovate
sh ponte/installa.sh --togli     lo toglie
```
Serve Python 3.11, 3.12, 3.13 o 3.14; su Linux anche PortAudio (`libportaudio2` su Debian e Ubuntu, `portaudio` su Arch). Su Windows, se il produttore della scheda dà un driver ASIO, usa quello; altrimenti WASAPI in esclusiva: ASIO4ALL e simili non servono. Una registrazione resta sul disco finché lo studio non l'ha ricevuta tutta. Il ritardo tolto quando si suona sopra un mix è quello dichiarato dal driver: controllalo a orecchio la prima volta.

Su Mac dai il permesso del microfono al Terminale (Impostazioni di Sistema, Privacy e sicurezza), altrimenti registra silenzio; la frequenza è quella scelta in Configurazione MIDI Audio.

Su Linux il primo decimo di secondo è silenzio: un microfono che si accende può dare un colpo a tutto volume.

Provato finora: un ingresso integrato vero su Windows, una scheda virtuale su Mac Intel e Apple Silicon, registrazioni brevi da un microfono integrato su Linux, col livello uguale a quello di `arecord`. Nessuna scheda ASIO vera.

La pagina Registra dice quanto si può ancora registrare: il minore fra spazio del computer, spazio dello studio e 4 GB per file (8 ingressi a 48 kHz: 62 minuti). Oltre i 4 GB la registrazione continua ma resta sul computer. Con meno di 200 MB liberi si ferma e si salva da sola. Se il segnale ha avuto buchi, a fine presa c'è scritto dove. Dopo un aggiornamento del programma il ponte va riavviato.

## Da internet
Spento di serie. In `.env`: `COMPOSE_PROFILES=fuori` e `ACCESSO_SITO`, più un tunnel Cloudflare verso `127.0.0.1:10000`. Nome e password si scelgono in Impostazioni, solo dal computer dello studio: finché mancano non entra nessuno. Da internet non si cambiano password e non si accendono i microfoni.

## Dove stanno le cose
| Cosa | Dove |
|---|---|
| Registrazioni originali | cartella `registrazioni`, o quella scelta in `.env`; montata in sola lettura |
| Copie di lavoro, tracce, mix | volume Docker `mixaggio_audio`, o la cartella scelta in `.env` |
| Progetti, versioni, parametri | volume Docker `mixaggio_dati` |

Per altre cartelle: copia `.env.esempio` in `.env` e cambia i percorsi.
Mai `docker compose down -v`: cancella progetti e versioni.

## Copie di sicurezza
Ogni giorno, a programma acceso, si copia l'archivio: progetti, versioni, mix, gusto. Sta in `_copie` dentro la cartella dell'audio (o il volume `mixaggio_audio`). Restano le copie di 14 giorni e una al mese per un anno. Una copia in più si fa da Impostazioni; prima di ogni aggiornamento dell'archivio si fa da sola.

**L'audio non è copiato**, finché in `.env` non metti `MIXAGGIO_COPIE_HOST`, meglio su un altro disco: lì vanno ogni giorno archivio e audio, solo i file nuovi. Quello che togli dallo studio ci resta un mese, in `_tolti`. Serve tanto spazio quanto ne usa lo studio.

Per tornare a una copia:
```
docker compose stop
docker compose run --rm --no-deps pannello python -m comune.copie                       elenco
docker compose run --rm --no-deps pannello python -m comune.copie ripristina <nome>     un minuto dopo lo stop
docker compose up -d
```
L'archivio di prima si salva da solo. Se è andato perso anche l'audio: ricopia `audio/p1`, `audio/p2`... dall'altro disco nella cartella dell'audio, e i file di `archivio/` in `_copie`, poi ripristina. La password per internet non è nelle copie: si sceglie di nuovo.

## Tempi e spazio, misurati con `MIXAGGIO_CPU=12`, senza scheda grafica (con 4 ci vuole di più)
- Analisi: 10 s per una canzone, 3-4 minuti per un concerto di due ore.
- Canzone di quasi 4 minuti: separazione in 4 parti 7 minuti, tre mix automatici 36 s, una resa 15-30 s.
- Spazio: circa 8 GB per un concerto registrato da due apparecchi e tagliato in dieci canzoni.

## Limiti da conoscere
- Le scelte automatiche seguono misure e regole, non un orecchio. Sono un buon punto di partenza da ascoltare e correggere.
- Le parti ricavate da una registrazione già mescolata hanno residui delle altre. Accanto alla traccia c'è scritto quanto la separazione è riuscita.
- Quello che non è stato registrato, o è molto distorto, non si ricostruisce.
- Nell'anteprima il volume finale è una stima sul tratto che suona, finché non c'è una resa con gli stessi parametri: può scostarsi di un decibel o due, e ci mette qualche secondo ad assestarsi. La somiglianza al riferimento si sente solo dopo la prima resa.
- La versione «moderna» può schiacciare un brano molto dinamico: in quel caso compare un avviso.
- La separazione aspetta se al computer manca memoria. Dalla pagina Lavori si può premere «Parti comunque».
- Un file interrotto a metà viene accettato con la durata che ha, con un avviso.
- File importati fino a 4 GB. I brani arrivano a 24 ore: quelli lunghi lavorano su disco, più lenti, e chiedono decine di GB liberi nella cartella audio.
- Niente plugin VST.

## Per chi tocca il codice
**A ogni rilascio**: numero nuovo in `comune/__init__.py`, voce nuova in cima a `CHANGELOG.md` (una prova controlla che combacino), `python sito/genera.py`, poi etichetta `v<numero>` e rilascio su GitHub con la stessa voce.

`INTERFACCE.md` ha le firme, `motore/FORMULE.md` le formule comuni a motore e anteprima (se cambia una, cambiano tutti e due e si rilanciano `tests/vettori/genera.py` e `genera_motore.py`).
```
docker build --target prove -f motore/Dockerfile -t mixaggio_operaio:prove .
docker build --target prove -f pannello/Dockerfile -t mixaggio_pannello:prove .
docker run --rm --name mixaggio_prova_x --network none --memory 6g --tmpfs /tmp:size=3g -v "$PWD":/app:ro mixaggio_operaio:prove python -m pytest -q -p no:cacheprovider tests/test_mixer.py
```
`test_api.py`, `test_sicurezza.py`, `test_schema.py`, `test_fuori.py`, `test_ponte.py`, `test_copie.py` e `test_archivio.py` girano con `mixaggio_pannello:prove`. Prove col browser in `tests/e2e/`: serve Playwright, indicato con la variabile `PLAYWRIGHT` (il progetto non ne ha uno suo).
