#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"

supported() { "$1" -c 'import sys; raise SystemExit(sys.version_info < (3, 11))' 2>/dev/null; }

# Prefer the newest installed Python 3.11+; the default python3 may be older.
PYTHON=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
  if command -v "$candidate" >/dev/null 2>&1 && supported "$candidate"; then
    PYTHON="$candidate"
    break
  fi
done
if [ -z "$PYTHON" ]; then
  echo "FIT Studio needs Python 3.11 or later. Install it from https://www.python.org/downloads/ and open this file again."
  read -r -p "Press Enter to close. "
  exit 1
fi

# A virtual environment from an older FIT Studio may use an unsupported Python: rebuild it.
if [ -x .venv/bin/python ] && ! supported .venv/bin/python; then
  echo "Rebuilding the local Python environment for a newer Python."
  rm -rf .venv
fi
if [ ! -x .venv/bin/python ]; then
  "$PYTHON" -m venv .venv
fi
# Reinstall only when requirements.txt changed, so later launches work offline.
STAMP=.venv/.requirements.sha256
WANTED="$(shasum -a 256 requirements.txt | cut -d' ' -f1)"
if [ ! -f "$STAMP" ] || [ "$(cat "$STAMP")" != "$WANTED" ]; then
  echo "Setting up FIT Studio: downloading dependencies (first launch or after an update)."
  .venv/bin/python -m pip install -q --disable-pip-version-check -r requirements.txt
  echo "$WANTED" > "$STAMP"
fi
exec .venv/bin/python run.py "$@"
