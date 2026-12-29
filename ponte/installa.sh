#!/bin/sh
# Installa il ponte per le schede audio su Linux e Mac, in questa cartella (.venv), e lo accende. Si spegne con Ctrl+C.
# Scarica da PyPI: sounddevice, cffi e pycparser. Niente permessi di amministratore.
#   sh ponte/installa.sh             installa e accende
#   sh ponte/installa.sh --elenco    installa e mostra le schede trovate
#   sh ponte/installa.sh --togli     toglie (le registrazioni non ancora mandate restano)
set -eu
qui=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd); py="$qui/.venv/bin/python"
if [ "${1:-}" = "--togli" ]; then rm -rf "$qui/.venv"; echo "Ponte tolto."; exit 0; fi
if [ ! -x "$py" ]; then
  base=""
  for p in python3.13 python3.12 python3.14 python3.11 python3; do
    if command -v "$p" >/dev/null 2>&1 && "$p" -c 'import sys, venv; sys.exit(not (3, 11) <= sys.version_info[:2] <= (3, 14))' 2>/dev/null; then base=$p; break; fi
  done
  [ -n "$base" ] || { echo "Serve Python 3.11, 3.12, 3.13 o 3.14." >&2; exit 1; }
  "$base" -m venv "$qui/.venv" || { rm -rf "$qui/.venv"; echo "Ambiente Python non creato: su Debian e Ubuntu manca il pacchetto python3-venv." >&2; exit 1; }
fi
"$py" -m pip install --disable-pip-version-check --quiet --only-binary :all: --require-hashes -r "$qui/requirements.txt"
"$py" -c 'import sounddevice' 2>/dev/null || { echo "Manca PortAudio. Su Debian e Ubuntu: sudo apt install libportaudio2. Su Arch: sudo pacman -S portaudio." >&2; exit 1; }
if [ "${1:-}" = "--elenco" ]; then exec "$py" "$qui/ponte.py" --elenco; fi
echo "Schede trovate:"; "$py" "$qui/ponte.py" --elenco
exec "$py" "$qui/ponte.py" "$@"
