#!/bin/sh
# Installa il ponte per le schede audio su Linux e Mac, in questa cartella (.venv), e lo accende. Si spegne con Ctrl+C.
# Scarica da PyPI: sounddevice, cffi e pycparser. Niente permessi di amministratore.
#   sh ponte/installa.sh             installa e accende
#   sh ponte/installa.sh --elenco    installa e mostra le schede trovate
#   sh ponte/installa.sh --togli     toglie (le registrazioni non ancora mandate restano)
set -eu
qui=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd); py="$qui/.venv/bin/python"
if [ "${1:-}" = "--togli" ]; then
  if [ -f "$qui/registrazioni/ponte.lock" ] && [ -x "$py" ] && ! "$py" -c 'import fcntl, sys; fcntl.flock(open(sys.argv[1], "a"), fcntl.LOCK_EX | fcntl.LOCK_NB)' "$qui/registrazioni/ponte.lock" 2>/dev/null; then
    echo "Il ponte è acceso: prima spegnilo con Ctrl+C nella sua finestra." >&2; exit 1
  fi
  rm -rf "$qui/.venv"; echo "Ponte tolto."; exit 0
fi
# un ambiente a metà (interrotto, o col Python di prima ormai tolto) si rifà da capo
if ! "$py" -m pip --version >/dev/null 2>&1; then
  rm -rf "$qui/.venv"
  base=""
  for p in python3.13 python3.12 python3.14 python3.11 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))' 2>/dev/null; then base=$p; break; fi
  done
  [ -n "$base" ] || { echo "Serve Python 3.11, 3.12, 3.13 o 3.14." >&2; exit 1; }
  "$base" -c 'import ensurepip, venv' 2>/dev/null || { echo "A $base manca il modulo venv: su Debian e Ubuntu installa il pacchetto python3-venv." >&2; exit 1; }
  "$base" -m venv "$qui/.venv"
fi
"$py" -m pip install --disable-pip-version-check --quiet --only-binary :all: --require-hashes -r "$qui/requirements.txt"
if ! errore=$("$py" -c 'import sounddevice' 2>&1); then
  case $errore in
    *"PortAudio library not found"*) echo "Manca PortAudio. Debian e Ubuntu: sudo apt install libportaudio2. Fedora: sudo dnf install portaudio. Arch: sudo pacman -S portaudio." >&2;;
    *) echo "$errore" >&2;;
  esac
  exit 1
fi
if [ "${1:-}" = "--elenco" ]; then exec "$py" "$qui/ponte.py" --elenco; fi
echo "Schede trovate:"; "$py" "$qui/ponte.py" --elenco
[ "$(uname)" != Darwin ] || echo "Se registra solo silenzio: Impostazioni di Sistema, Privacy e sicurezza, Microfono, e accendi il Terminale."
exec "$py" "$qui/ponte.py" "$@"
