#!/bin/sh
# FIT Studio for Linux (and macOS from a terminal): sh start.sh
set -eu
cd "$(dirname "$0")"

supported() { "$1" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' 2>/dev/null; }

PYTHON=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && supported "$candidate"; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "FIT Studio needs Python 3.11 or later: https://www.python.org/downloads/"
  exit 1
fi

if [ -x .venv/bin/python ] && ! supported .venv/bin/python; then
  echo "Rebuilding the local Python environment for a newer Python."
  rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -m venv .venv || { echo "Could not create a virtual environment. On Debian/Ubuntu: sudo apt install python3-venv"; exit 1; }
fi
STAMP=.venv/.requirements.sha256
WANTED="$("$PYTHON" -c 'import hashlib,sys; print(hashlib.sha256(open("requirements.txt","rb").read()).hexdigest())')"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$WANTED" ]; then
  echo "Setting up FIT Studio: downloading dependencies (first launch or after an update)."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  echo "$WANTED" > "$STAMP"
fi
exec .venv/bin/python run.py "$@"
