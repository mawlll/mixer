# Mixer

**A mixing studio that runs on your own computer, explains every choice it makes, and lets you change all of them.**

Mixer takes raw recordings (rehearsals, live shows, separate tracks), finds the songs, separates the parts when only a stereo file exists, proposes three mixes and hands you a full console to finish them. It runs in Docker, in the browser, with no account and no upload: the container that processes the audio has its network switched off, and the panel only passes files to and from your browser and, if you install it, the audio bridge on the same computer.

Site: https://freemixer.multiutility.space · The interface is in Italian.

## Install

You need Docker with Compose, a 64-bit x86 processor (Intel or AMD) and about ten GB of free space. No graphics card is used. Tested on Windows 11 with Docker Desktop, on Ubuntu 24.04 with Docker, on Ubuntu 26.04 with Podman and on an Intel Mac with Docker, from import to separation and export. The Mac was a GitHub virtual machine, and slow: 50 minutes just to build. Not tested yet: computers with an ARM processor (Apple Silicon included), where Docker has to emulate x86.

```
git clone https://github.com/mawlll/mixer.git
cd mixer
docker compose up -d --build
```

The first build downloads about 1.5 GB (Python packages, separation models checked by SHA-256) and takes a few minutes. Then open <http://127.0.0.1:28484>. The worker uses 4 CPU cores and at most 12 GB of memory. Set `MIXAGGIO_CPU` in `.env` to use more cores, or fewer on a smaller computer: a whole number, never more than Docker can see, or the worker will not start.

On Linux it also runs with Podman 5.7 or newer and `podman-compose`, without administrator rights: `BUILDAH_FORMAT=docker podman-compose up -d --build`.

What changed in each version is in [CHANGELOG.md](CHANGELOG.md).

Folders and optional settings: copy `.env.esempio` to `.env`.

## What it does

| Section | What it does |
|---|---|
| Projects | Import by drag and drop or from a read-only folder. Every file is analysed: loudness, peaks, spectrum, clipping, and whether the file is truncated. |
| Cut | Opens a whole concert or rehearsal and proposes where the songs are. You check start and end by ear. |
| Multitrack | Several recordings become one song, up to 64 tracks. Files from different recorders are aligned, clock drift included, with a confidence figure. |
| Console | Volume, pan, equalizer, compressor, gate, de-esser, saturation, sends to reverb and echo, automation, buses and master, with live preview on a loop that goes through loudness and limiter like the final file. Mono check, correlation and loudness meters. On a phone it shows one part at a time. It also understands phrases such as "voce più avanti". |
| Parts | Separates voice, drums, bass and the rest (Demucs), removes noise, hum and clicks, splits a stereo track into left and right. New tracks are added, the original stays. |
| Automatic mix | Three versions, natural, warm and modern. Every decision comes with the measurement behind it. |
| Compare | Versions side by side at matched loudness, also blind. Switch between original and mix while it plays, or hear only the difference. |
| Record | Records from the computer's audio interfaces, one track per input, while you listen to a mix. Needs the small bridge below. |
| Convert | MP3, M4A, Opus, OGG, FLAC, WAV; one file per channel or per pair; even loudness without squashing the dynamics. |
| Disc | Order, pauses and levels for a whole record. Gives a 44.1 kHz CD image with its CUE sheet, or one numbered file per song. |
| Export | WAV 24 or 16 bit, WAV at 44.1 kHz, FLAC, MP3 320, or the processed tracks in a zip. |

## Audio interfaces

A container cannot see the sound card, and a browser cannot open ASIO. `ponte/` is a small program that does both, on Windows, Linux and Mac, and talks only to the studio on the same computer. It opens no port.

```
powershell -ExecutionPolicy Bypass -File ponte\installa.ps1        # Windows
sh ponte/installa.sh                                               # Linux, Mac
```

It needs Python 3.11, 3.12, 3.13 or 3.14 and downloads `sounddevice` from PyPI, checked by SHA-256, which contains PortAudio (on Linux install `libportaudio2` or `portaudio` from your distribution). On Windows, if the maker of your interface provides an ASIO driver it is used; otherwise the bridge opens the card through WASAPI in exclusive mode, so wrappers such as ASIO4ALL are not needed. Add `-Avvio` to start it with Windows, `-Togli` to remove it. On Linux and Mac it runs until you press Ctrl+C; `--elenco` lists the interfaces, `--togli` removes it. On a Mac allow the microphone for Terminal in System Settings, Privacy & Security, otherwise it records silence; the sample rate is the one set in Audio MIDI Setup.

So far the bridge has recorded from one real built-in input on Windows (WASAPI) and from a virtual loopback device on Intel and Apple Silicon Macs, with correct level and timing. On Linux it has made short recordings from a built-in microphone, with the right length, no gaps and the same level as `arecord`. There the first tenth of a second is silent, because a microphone powering up can give a full-volume burst. No real ASIO interface has been tried yet. Reports are welcome.

## Reaching it from outside

Off by default. Set `COMPOSE_PROFILES=fuori` and `ACCESSO_SITO` in `.env`, and point a Cloudflare Tunnel at `127.0.0.1:10000`. There is no default password: nobody can enter until you choose one in Settings, from the computer itself. Password changes and audio interfaces stay out of reach from the internet.

## Limits worth knowing

- Automatic choices follow measurements and rules, not an ear. Treat them as a starting point.
- Parts taken out of a finished mix keep traces of the others. The program writes how well the separation went.
- Until a render with the same settings exists, the loudness of the preview is an estimate made on the section you play: it can be a decibel or two off. Reference matching is heard only after the first render.
- The daily safety copy holds projects, versions and mixes. Audio is copied only if you set `MIXAGGIO_COPIE_HOST`. How to restore is in `LEGGIMI.md`.
- Imported files up to 4 GB. Songs can last up to 24 hours; long ones work from disk, take longer and need tens of GB free in the audio folder.
- No VST plug-ins.

## Building and tests

```
docker build --target prove -f motore/Dockerfile -t mixaggio_operaio:prove .
docker build --target prove -f pannello/Dockerfile -t mixaggio_pannello:prove .
docker run --rm --network none --tmpfs /tmp:size=4g -v "$PWD":/app:ro mixaggio_operaio:prove python -m pytest -q -p no:cacheprovider tests/test_mixer.py
```

`test_api`, `test_archivio`, `test_copie`, `test_fuori`, `test_ponte`, `test_schema` and `test_sicurezza` run in `mixaggio_pannello:prove`, the others in `mixaggio_operaio:prove`. Browser tests are in `tests/e2e/` and need Playwright. Code, comments and `INTERFACCE.md` (internal interfaces) are in Italian; `motore/FORMULE.md` holds the formulas shared by the engine and the preview.

## License

**Open source, GPL-3.0-or-later** (see `LICENSE`). Copyright (C) 2026 Mixer contributors. No warranty. Third-party software: `THIRD_PARTY.md`.

**Made with Claude**, Anthropic's AI model.

ASIO is a trademark and software of Steinberg Media Technologies GmbH.
