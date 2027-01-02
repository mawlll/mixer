"""Scrive le pagine del sito in pubblico/: italiano alla radice, inglese in /en/. Solo libreria standard.

    python sito/genera.py https://indirizzo-del-sito https://github.com/utente/repository
"""
import hashlib
import html
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from comune import VERSIONE_PROGRAMMA  # noqa: E402

QUI = Path(__file__).resolve().parent / "pubblico"
SITO, CODICE = (sys.argv[1:3] + ["https://freemixer.multiutility.space", "https://github.com/mawlll/mixer"][len(sys.argv[1:3]):])
INSTALLA = f"git clone {CODICE}.git\ncd {CODICE.rsplit('/', 1)[1]}\ndocker compose up -d --build"
PODMAN = f"git clone {CODICE}.git\ncd {CODICE.rsplit('/', 1)[1]}\nBUILDAH_FORMAT=docker podman-compose up -d --build"
PONTE_SH = "sh ponte/installa.sh"
PONTE = "powershell -ExecutionPolicy Bypass -File ponte\\installa.ps1"

T = {
"it": {
 "menu": "Pagine", "luce": "Cambia luce", "altra": ("English", "en"), "salta": "Vai al contenuto",
 "titolo": "Mixer: studio di mixaggio sul tuo computer",
 "h1": "Dalla sala prove al mix finito, <em>sul tuo computer</em>",
 "sotto": "Mixer trova i brani in una registrazione dal vivo, separa le parti, propone tre mix e ti dice perché. Poi il banco è tuo, manopola per manopola.",
 "azione": "Installa Mixer", "nota": "Gratuito e open source. Gira in Docker, niente account e niente file mandati fuori.",
 "banco": "Il Banco di Mixer: forma d'onda, equalizzatore della chitarra e dieci canali con i loro livelli",
 "piede": "open source (GPL-3.0) · fatto con Claude, di Anthropic", "garanzia": "Software gratuito fornito «così com'è», senza garanzie. ASIO è un marchio di Steinberg Media Technologies GmbH; gli altri marchi sono dei rispettivi titolari.",
 "404": ("Questa pagina non esiste", "Torna all'inizio"),
 "pagine": [
  ("funzioni", "Funzioni", "Cosa fa ogni sezione, dal taglio all'esportazione.", [
    ("Taglia", "Apre un concerto o una prova intera e propone dove stanno i brani. Inizio e fine li controlli tu, a orecchio."),
    ("Multitraccia", "Più registrazioni diventano un brano, fino a 64 tracce. Quelle fatte con registratori diversi si mettono in pari da sole, e il programma dice quanto è sicuro."),
    ("Banco", "Volume, pan, equalizzatore, compressore, gate, de-esser, saturazione, riverbero, eco, automazione, bus e master. L'anteprima suona subito, in ciclo. Ascolto in mono, correlazione e volume percepito. Funziona anche da telefono. «A parole» capisce frasi come «voce più avanti»."),
    ("Lavorazioni", "Separa voce, batteria, basso e altro da un file stereo. Toglie rumore, ronzio e clic. Divide uno stereo in sinistra e destra. La traccia di partenza resta."),
    ("Mix automatico", "Tre versioni: naturale, calda, moderna. Accanto a ogni scelta c'è la misura che l'ha decisa."),
    ("Confronto", "Le versioni una accanto all'altra a volume pari, anche alla cieca. Mentre suona passi dall'originale al mix all'istante, oppure senti solo la differenza."),
    ("Registra", "Dalle schede audio del computer, una traccia per ingresso, anche mentre ascolti un mix in cuffia."),
    ("Converti", "MP3, M4A, Opus, OGG, FLAC, WAV. Un file per canale o ogni due canali, volume uniforme senza schiacciare la dinamica."),
    ("Disco", "Ordine, pause e livelli dei brani. Esce un'immagine per CD a 44,1 kHz col suo CUE, oppure un file per brano."),
    ("Esporta", "WAV a 24 o 16 bit, WAV a 44,1 kHz, FLAC, MP3 320, oppure le tracce trattate in uno zip.")]),
  ("schermate", "La finestra vera", "Banco, confronto, registrazione e convertitore.", None),
  ("installazione", "Installazione", "Tre comandi, poi si apre nel browser.", [
    ("Cosa serve", "Docker con Compose, processore a 64 bit x86 (Intel o AMD) e una decina di GB liberi. La scheda grafica non viene usata."),
    ("Comandi", ("codice", INSTALLA, "Gli stessi su Windows, Linux e Mac. La prima volta scarica circa 1,5 GB e ci mette qualche minuto. Poi apri http://127.0.0.1:28484")),
    ("Linux con Podman", ("codice", PODMAN, "Serve Podman 5.7 o più recente, con podman-compose; il 4.9 di Ubuntu 24.04 è troppo vecchio. Va anche senza permessi di amministratore. Per spegnere: podman-compose stop.")),
    ("Dove è stato provato", "Windows 11 con Docker Desktop, Ubuntu 24.04 con Docker, Ubuntu 26.04 con Podman, macOS su Intel con Docker: dall'importazione alla separazione e all'esportazione. Il Mac era una macchina virtuale di GitHub, lenta: 50 minuti solo per costruirlo. Non ancora provati i computer con processore ARM (Apple Silicon compresi), dove Docker deve emulare x86."),
    ("Computer meno potente", "Di serie il motore usa 4 processori e al massimo 12 GB di memoria. Con MIXAGGIO_CPU nel file .env si cambia (2 su un computer piccolo), mai oltre i processori che Docker vede."),
    ("Se non parte", "«docker compose logs operaio» dice perché. Il motore si ferma se MIXAGGIO_CPU supera i processori che Docker vede. La porta 28484 dev'essere libera."),
    ("Aggiornare", ("codice", "git pull\ndocker compose up -d --build", "Progetti e file restano. Se usi il ponte, riavvialo. Mai «docker compose down -v»: cancella tutto."))]),
  ("schede-audio", "Schede audio", "ASIO, WASAPI, Core Audio e ALSA, una traccia per ingresso.", [
    ("Come funziona", "Docker e il browser non possono aprire una scheda audio. Lo fa il ponte, un piccolo programma compreso nel progetto, per Windows, Linux e Mac. Parla solo con lo studio sullo stesso computer e non apre porte."),
    ("Su Windows", ("codice", PONTE, "Serve Python 3.11, 3.12, 3.13 o 3.14. Aggiungi -Avvio per accenderlo insieme a Windows, -Togli per toglierlo.")),
    ("Su Linux e Mac", ("codice", PONTE_SH, "Stesse versioni di Python. Resta acceso finché non premi Ctrl+C; --elenco mostra le schede, --togli lo toglie. Su Linux serve anche PortAudio: libportaudio2 su Debian e Ubuntu, portaudio su Arch e Fedora; il primo decimo di secondo è silenzio, perché un microfono che si accende può dare un colpo a tutto volume. Su Mac dai il permesso del microfono al Terminale, altrimenti registra silenzio.")),
    ("Quale driver", "Su Windows, se il produttore della scheda dà un driver ASIO, usa quello. Altrimenti WASAPI in esclusiva: ASIO4ALL e simili non servono. Su Mac usa Core Audio, su Linux la scheda ALSA diretta."),
    ("Se qualcosa va storto", "La registrazione resta sul disco finché lo studio non l'ha ricevuta tutta. Il ritardo tolto quando suoni sopra un mix è quello dichiarato dal driver: la prima volta controllalo a orecchio."),
    ("Cosa è stato provato", "Windows: un ingresso integrato vero, in WASAPI. Mac Intel e Apple Silicon: una scheda virtuale che si riascolta, livello e tempo giusti. Linux: registrazioni brevi da un microfono integrato, durata giusta, niente buchi, livello uguale a quello di arecord. Nessuna scheda ASIO vera, finora: se la tua fa i capricci, segnalalo su GitHub.")]),
  ("dati", "Dove vanno i file", "Restano sul tuo computer.", [
    ("Rete spenta", "Il motore che lavora l'audio gira in un contenitore senza rete. Il pannello passa i file solo al tuo browser e, se lo installi, al ponte sullo stesso computer."),
    ("Originali al sicuro", "La cartella delle registrazioni è montata in sola lettura. Si lavora su copie, e ogni salvataggio è una versione nuova."),
    ("Cestino", "Quello che togli va nel cestino e si può rimettere a posto."),
    ("Da fuori casa", "Spento di serie. Se lo accendi serve una password scelta dal computer dello studio: non ne esiste una di partenza. Da internet non si accendono i microfoni."),
    ("Copia di sicurezza", "Ogni giorno si copia da solo l'archivio: progetti, versioni, mix. L'audio si copia solo se scegli un altro disco in .env.")]),
  ("limiti", "Limiti", "Quello che non fa, detto prima.", [
    ("Non ha orecchie", "Il mix automatico segue misure e regole. È un punto di partenza da ascoltare e correggere."),
    ("Parti separate", "Quelle ricavate da un file già mescolato hanno residui delle altre. Accanto alla traccia c'è scritto quanto la separazione è riuscita."),
    ("Anteprima", "Passa da limiter e volume finale come il file. Finché non c'è una resa, il volume è una stima sul tratto che suona: può scostarsi di un decibel o due. La somiglianza al riferimento si sente dopo la prima resa."),
    ("File", "Fino a 4 GB l'uno. I brani arrivano a 24 ore: quelli molto lunghi chiedono più tempo e spazio su disco."), ("Plugin", "Niente VST."), ("Lingua", "L'interfaccia è in italiano.")]),
  ("codice", "Open source", "Codice pubblico, licenza GPL-3.0.", [
    ("Il codice", ("link", CODICE, "È su GitHub, con le prove automatiche e le formule di ogni effetto.")),
    ("La licenza", "GPL-3.0 o successiva: puoi usarlo, studiarlo, cambiarlo e ridistribuirlo con la stessa licenza."),
    ("Su cosa poggia", "FFmpeg, Demucs, DeepFilterNet, PyTorch, NumPy, SciPy, Numba, PortAudio. L'elenco completo è in THIRD_PARTY.md."),
    ("Chi l'ha scritto", "È fatto con Claude, il modello di Anthropic.")]),
  ("privacy", "Privacy e note legali", "Questo sito non raccoglie dati.", [
    ("Questo sito", "Pagine ferme: niente cookie, niente statistiche, niente moduli. Il server non registra le visite. La scelta della luce resta nel tuo browser."),
    ("Chi sta in mezzo", "Il sito passa da Cloudflare, che per consegnare le pagine e fermare gli attacchi tratta l'indirizzo IP di chi visita."),
    ("Il programma", "Mixer non manda dati a nessuno. La costruzione iniziale scarica i pacchetti dai loro siti."),
    ("Garanzia", "Software gratuito fornito «così com'è», senza garanzie. Fai una copia delle registrazioni prima di usarlo.")]),
 ],
 "foto": [("banco", "Il Banco", "Canali, gruppi e master, con l'equalizzatore della traccia scelta."), ("confronto", "Il Confronto", "Tutte le versioni allo stesso volume, così non vince la più forte."), ("registra", "Registra", "Ingressi scelti, livelli e tempo. Qui la scheda è simulata."), ("converti", "Converti", "Registrazioni scelte, formato e canali."), ("progetto", "Il progetto", "Registrazioni e brani dello stesso gruppo.")],
 "avviso_foto": "Le schermate mostrano un progetto di prova, con suoni generati.",
},
"en": {
 "menu": "Pages", "luce": "Switch light", "altra": ("Italiano", "it"), "salta": "Skip to content",
 "titolo": "Mixer: a mixing studio on your computer",
 "h1": "From the rehearsal room to a finished mix, <em>on your computer</em>",
 "sotto": "Mixer finds the songs in a live recording, separates the parts, proposes three mixes and tells you why. Then the console is yours, knob by knob.",
 "azione": "Install Mixer", "nota": "Free and open source. Runs in Docker, no account, no files sent out. The interface is in Italian.",
 "banco": "The Mixer console: waveform, guitar equalizer and ten channels with their meters",
 "piede": "open source (GPL-3.0) · made with Claude, by Anthropic", "garanzia": "Free software provided “as is”, without warranty. ASIO is a trademark of Steinberg Media Technologies GmbH; other trademarks belong to their owners.",
 "404": ("This page does not exist", "Back to the start"),
 "pagine": [
  ("features", "Features", "What each section does, from cutting to export.", [
    ("Cut", "Opens a whole concert or rehearsal and proposes where the songs are. You check start and end by ear."),
    ("Multitrack", "Several recordings become one song, up to 64 tracks. Files from different recorders are aligned automatically, with a confidence figure."),
    ("Console", "Volume, pan, equalizer, compressor, gate, de-esser, saturation, reverb, echo, automation, buses and master. The preview plays at once, on a loop. Mono check, correlation and loudness meters. It works on a phone too."),
    ("Processing", "Separates voice, drums, bass and the rest from a stereo file. Removes noise, hum and clicks. Splits a stereo track into left and right. The original track stays."),
    ("Automatic mix", "Three versions: natural, warm, modern. Next to each choice is the measurement behind it."),
    ("Compare", "Versions side by side at matched loudness, also blind. Switch between original and mix while it plays, or hear only the difference."),
    ("Record", "From the computer's audio interfaces, one track per input, also while you listen to a mix on headphones."),
    ("Convert", "MP3, M4A, Opus, OGG, FLAC, WAV. One file per channel or per pair, even loudness without squashing the dynamics."),
    ("Disc", "Order, pauses and levels of the songs. Gives a 44.1 kHz CD image with its CUE sheet, or one file per song."),
    ("Export", "24 or 16 bit WAV, WAV at 44.1 kHz, FLAC, MP3 320, or the processed tracks in a zip.")]),
  ("screenshots", "The real window", "Console, comparison, recording and converter.", None),
  ("install", "Install", "Three commands, then it opens in the browser.", [
    ("What you need", "Docker with Compose, a 64-bit x86 processor (Intel or AMD) and about ten GB of free space. The graphics card is not used."),
    ("Commands", ("codice", INSTALLA, "The same on Windows, Linux and Mac. The first run downloads about 1.5 GB and takes a few minutes. Then open http://127.0.0.1:28484")),
    ("Linux with Podman", ("codice", PODMAN, "Needs Podman 5.7 or newer, with podman-compose; version 4.9 in Ubuntu 24.04 is too old. It also runs without administrator rights. To stop it: podman-compose stop.")),
    ("Where it has been tested", "Tested on Windows 11 with Docker Desktop, on Ubuntu 24.04 with Docker, on Ubuntu 26.04 with Podman and on an Intel Mac with Docker, from import to separation and export. The Mac was a GitHub virtual machine, and slow: 50 minutes just to build. Not tested yet: computers with an ARM processor (Apple Silicon included), where Docker has to emulate x86."),
    ("Smaller computers", "By default the engine uses 4 CPU cores and at most 12 GB of memory. Change it with MIXAGGIO_CPU in the .env file (2 on a small computer), never above the cores Docker can see."),
    ("If it does not start", "“docker compose logs operaio” says why. The engine stops if MIXAGGIO_CPU is higher than the cores Docker can see. Port 28484 must be free."),
    ("Updating", ("codice", "git pull\ndocker compose up -d --build", "Projects and files stay. If you use the bridge, restart it. Never run “docker compose down -v”: it deletes everything."))]),
  ("audio-interfaces", "Audio interfaces", "ASIO, WASAPI, Core Audio and ALSA, one track per input.", [
    ("How it works", "Docker and the browser cannot open an audio interface. The bridge does, a small program included in the project, for Windows, Linux and Mac. It talks only to the studio on the same computer and opens no port."),
    ("On Windows", ("codice", PONTE, "Needs Python 3.11, 3.12, 3.13 or 3.14. Add -Avvio to start it with Windows, -Togli to remove it.")),
    ("On Linux and Mac", ("codice", PONTE_SH, "Same Python versions. It stays on until you press Ctrl+C; --elenco lists the interfaces, --togli removes it. Linux also needs PortAudio: libportaudio2 on Debian and Ubuntu, portaudio on Arch and Fedora; the first tenth of a second is silent, because a microphone powering up can give a full-volume burst. On a Mac allow the microphone for Terminal, otherwise it records silence.")),
    ("Which driver", "On Windows, if the maker of your interface provides an ASIO driver, that is used. Otherwise WASAPI in exclusive mode, so ASIO4ALL and the like are not needed. Mac uses Core Audio, Linux the ALSA device itself."),
    ("When something goes wrong", "The recording stays on disk until the studio has received all of it. The delay removed when you play over a mix is the one declared by the driver: check it by ear the first time."),
    ("What has been tested", "Windows: one real built-in input, through WASAPI. Intel and Apple Silicon Macs: a virtual loopback device, level and timing correct. Linux: short recordings from a built-in microphone, right length, no gaps, same level as arecord. No real ASIO interface so far: if yours misbehaves, report it on GitHub.")]),
  ("data", "Where files go", "They stay on your computer.", [
    ("Network off", "The engine that processes the audio runs in a container without a network. The panel only passes files to your browser and, if you install it, the bridge on the same computer."),
    ("Originals are safe", "The recordings folder is mounted read-only. Work happens on copies, and every save is a new version."),
    ("Trash", "What you remove goes to the trash and can be put back."),
    ("From outside", "Off by default. If you turn it on you need a password chosen from the studio computer: there is no default one. Microphones cannot be opened from the internet."),
    ("Backup", "The archive (projects, versions, mixes) is copied every day by itself. Audio is copied only if you choose another disk in .env.")]),
  ("limits", "Limits", "What it does not do, said up front.", [
    ("It has no ears", "The automatic mix follows measurements and rules. It is a starting point to listen to and correct."),
    ("Separated parts", "Parts taken out of a finished mix keep traces of the others. Next to the track you read how well the separation went."),
    ("Preview", "It goes through limiter and final loudness like the file. Until a render exists, loudness is an estimate on the section you play: it can be a decibel or two off. Reference matching is heard after the first render."),
    ("Files", "Up to 4 GB each. Songs can last up to 24 hours; very long ones need more time and disk space."), ("Plug-ins", "No VST."), ("Language", "The interface is in Italian.")]),
  ("source", "Open source", "Public code, GPL-3.0 license.", [
    ("The code", ("link", CODICE, "It is on GitHub, with the automated tests and the formulas of every effect.")),
    ("The license", "GPL-3.0 or later: you may use, study, change and redistribute it under the same license."),
    ("What it builds on", "FFmpeg, Demucs, DeepFilterNet, PyTorch, NumPy, SciPy, Numba, PortAudio. The full list is in THIRD_PARTY.md."),
    ("Who wrote it", "It is made with Claude, Anthropic's model.")]),
  ("privacy", "Privacy and legal", "This site collects no data.", [
    ("This site", "Static pages: no cookies, no analytics, no forms. The server does not log visits. The light setting stays in your browser."),
    ("Who is in between", "The site goes through Cloudflare, which handles visitors' IP addresses to deliver pages and stop attacks."),
    ("The program", "Mixer sends no data to anyone. The first build downloads packages from their own sites."),
    ("Warranty", "Free software provided “as is”, without warranty. Back up your recordings before using it.")]),
 ],
 "foto": [("banco", "The console", "Channels, groups and master, with the equalizer of the selected track."), ("confronto", "Compare", "Every version at the same loudness, so the loudest does not win."), ("registra", "Record", "Chosen inputs, levels and time. The interface here is simulated."), ("converti", "Convert", "Chosen recordings, format and channels."), ("progetto", "The project", "Recordings and songs of the same band.")],
 "avviso_foto": "The screenshots show a test project with generated sounds.",
}}
MISURE = (1800, 1125)
e = html.escape


def via(lingua, nome=""):
    return ("/en/" if lingua == "en" else "/") + (nome + ".html" if nome else "")


def blocco(titolo, x):
    if isinstance(x, str):
        corpo = f"<p>{e(x)}</p>"
    elif x[0] == "codice":
        corpo = f"<pre tabindex=\"0\"><code>{e(x[1])}</code></pre><p>{e(x[2])}</p>"
    else:
        corpo = f"<p>{e(x[2])}</p><p><a href=\"{e(x[1])}\">{e(x[1].removeprefix('https://'))}</a></p>"
    return f"<section><h2>{e(titolo)}</h2><div>{corpo}</div></section>"


def figura(nome, alt, pigra=True):
    return f'<img src="/img/{nome}.webp" alt="{e(alt)}" width="{MISURE[0]}" height="{MISURE[1]}"{" loading=\"lazy\"" if pigra else " fetchpriority=\"high\""}>'


def pagina(lingua, i, versione):
    t, altra = T[lingua], T["en" if lingua == "it" else "it"]
    nome, titolo, sunto, blocchi = t["pagine"][i] if i is not None else ("", None, t["sotto"], None)
    gemella = via(t["altra"][1], altra["pagine"][i][0] if i is not None else "")
    voci = "".join(f'<li><a href="{via(lingua, p[0])}"{" aria-current=\"page\"" if j == i else ""}>{e(p[1])}</a></li>' for j, p in enumerate(t["pagine"]))
    if i is None:
        corpo = (f'<div class="apertura"><div class="detto"><h1>{t["h1"]}</h1><p>{e(t["sotto"])}</p><a class="bottone" href="{via(lingua, t["pagine"][2][0])}">{e(t["azione"])}</a><p class="nota">{e(t["nota"])}</p></div>'
                 f'<a class="finestra" href="{via(lingua, t["pagine"][1][0])}">{figura("banco", t["banco"], False)}</a></div>'
                 f'<ul class="riquadri">' + "".join(f'<li><a href="{via(lingua, p[0])}"><strong>{e(p[1])}</strong><span>{e(p[2])}</span></a></li>' for p in t["pagine"]) + "</ul>")
    elif blocchi is None:
        corpo = f'<h1>{e(titolo)}</h1><p class="sunto">{e(t["avviso_foto"])}</p>' + "".join(f'<figure>{figura(n, a)}<figcaption><strong>{e(a)}</strong> {e(d)}</figcaption></figure>' for n, a, d in t["foto"])
    else:
        corpo = f'<h1>{e(titolo)}</h1><p class="sunto">{e(sunto)}</p><div class="blocchi">' + "".join(blocco(*b) for b in blocchi) + "</div>"
    qui = SITO + via(lingua, nome)
    it, en = (qui, SITO + gemella) if lingua == "it" else (SITO + gemella, qui)
    return f'''<!DOCTYPE html>
<html lang="{lingua}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{e(f"{titolo} · Mixer" if titolo else t["titolo"])}</title>
<meta name="description" content="{e(sunto)}">
<meta name="theme-color" content="#0e120f">
<link rel="stylesheet" href="/stile.css?v={versione}">
<script src="/luce.js?v={versione}"></script>
<link rel="icon" href="/icona.svg" type="image/svg+xml">
<link rel="canonical" href="{qui}">
<link rel="alternate" hreflang="it" href="{it}">
<link rel="alternate" hreflang="en" href="{en}">
</head>
<body>
<a class="salta" href="#contenuto">{e(t["salta"])}</a>
<header><div class="giro">
<details class="menu"><summary aria-label="{e(t["menu"])}"><svg viewBox="0 0 18 18" aria-hidden="true"><path d="M3 5h12M3 9h12M3 13h12"/></svg></summary><nav aria-label="{e(t["menu"])}"><ul>{voci}</ul></nav></details>
<a class="marca" href="{via(lingua)}"><img src="/icona.svg" alt="" width="24" height="24">Mixer</a>
<a class="lingua" href="{gemella}" hreflang="{t["altra"][1]}" lang="{t["altra"][1]}">{t["altra"][0]}</a>
<button class="luce" type="button" hidden aria-label="{e(t["luce"])}" title="{e(t["luce"])}"><svg viewBox="0 0 18 18" aria-hidden="true"><circle cx="9" cy="9" r="3"/><path d="M9 1.5v2M9 14.5v2M1.5 9h2M14.5 9h2M3.7 3.7l1.4 1.4M12.9 12.9l1.4 1.4M3.7 14.3l1.4-1.4M12.9 5.1l1.4-1.4"/></svg></button>
</div></header>
<main id="contenuto" class="giro{"" if i is None else " interna"}">{corpo}</main>
<footer><div class="giro"><p>Mixer <a href="{CODICE}/blob/main/CHANGELOG.md">{VERSIONE_PROGRAMMA}</a> · {e(t["piede"])}</p><p>{e(t["garanzia"])}</p><p><a href="{via(lingua, "privacy")}">{e(t["pagine"][-1][1])}</a> · <a href="{CODICE}">GitHub</a></p></div></footer>
</body>
</html>
'''


def main():
    versione = hashlib.sha256((QUI / "stile.css").read_bytes() + (QUI / "luce.js").read_bytes()).hexdigest()[:8]
    (QUI / "en").mkdir(exist_ok=True)
    indirizzi = []
    for lingua in T:
        for i in (None, *range(len(T[lingua]["pagine"]))):
            v = via(lingua, T[lingua]["pagine"][i][0] if i is not None else "")
            (QUI / (v[1:] + "index.html" if v.endswith("/") else v[1:])).write_text(pagina(lingua, i, versione), "utf-8", newline="\n")
            indirizzi.append(SITO + v)
    t = T["it"]["404"], T["en"]["404"]
    (QUI / "404.html").write_text(f'<!DOCTYPE html>\n<html lang="it"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>Mixer</title><link rel="stylesheet" href="/stile.css?v={versione}"><script src="/luce.js?v={versione}"></script></head>'
                                   f'<body><main class="giro interna"><h1>{e(t[0][0])}</h1><p><a href="/">{e(t[0][1])}</a></p><p lang="en">{e(t[1][0])}. <a href="/en/">{e(t[1][1])}</a></p></main></body></html>\n', "utf-8", newline="\n")
    (QUI / "robots.txt").write_text(f"User-agent: *\nAllow: /\nSitemap: {SITO}/sitemap.xml\n", "utf-8", newline="\n")
    (QUI / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">' + "".join(f"<url><loc>{x}</loc></url>" for x in indirizzi) + "</urlset>\n", "utf-8", newline="\n")
    print(len(indirizzi), "pagine")


main()
