#!/usr/bin/env bash
# Starts the HDR Pano Converter (Linux / macOS). Creates .venv and installs the requirements on the first run
# and whenever requirements.txt changed.   Use another Python:  PYTHON=python3.12 ./start-converter.sh
set -e
cd "$(dirname "$0")"
PY="${PYTHON:-python3}"
if ! "$PY" -c "import tkinter" 2>/dev/null; then
  echo "Python's tkinter is missing."
  echo "  Debian/Ubuntu: sudo apt install python3-tk      Fedora: sudo dnf install python3-tkinter"
  echo "  macOS: brew install python-tk   (or use the installer from python.org)"
  exit 1
fi
[ -d .venv ] || "$PY" -m venv .venv
if command -v shasum >/dev/null 2>&1; then NOW="$(shasum requirements.txt)"; else NOW="$(sha1sum requirements.txt)"; fi
if [ ! -f .venv/.requirements.sha ] || [ "$NOW" != "$(cat .venv/.requirements.sha)" ]; then
  .venv/bin/python -m pip install --upgrade pip
  .venv/bin/python -m pip install -r requirements.txt
  echo "$NOW" > .venv/.requirements.sha
fi
exec .venv/bin/python portable/converter_gui.py "$@"
