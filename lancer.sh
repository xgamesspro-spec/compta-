#!/usr/bin/env bash
# Lance Compta sur http://localhost:8000 (macOS / Linux)
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
echo "Compta démarre sur http://localhost:8000  (Ctrl+C pour arrêter)"
exec .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
