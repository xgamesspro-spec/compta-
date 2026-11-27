#!/usr/bin/env bash
# Lance Compta.
#   ./lancer.sh          → sur cet ordinateur uniquement (http://localhost:8000)
#   ./lancer.sh iphone   → accessible depuis votre iPhone sur le même Wi-Fi
#   Recommandé pour l'iPhone : ./lancer.sh  puis  tailscale serve --bg 8000  (connexion chiffrée https)
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  python3 -m venv .venv
  .venv/bin/pip install -q -r requirements.txt
fi
[ -f .env ] || cp .env.example .env

HOST=127.0.0.1
if [ "$1" = "iphone" ] || [ "$1" = "reseau" ]; then
  HOST=0.0.0.0
  echo "🔐 Le mot de passe se crée sur CET ordinateur à la première ouverture de http://localhost:8000"
  echo "⚠️  En Wi-Fi (http), les échanges ne sont pas chiffrés : préférez Tailscale (voir README)."
  IP=$( (ipconfig getifaddr en0 || ipconfig getifaddr en1 || hostname -I | awk '{print $1}') 2>/dev/null | head -1)
  echo "📱 Sur votre iPhone (même Wi-Fi), ouvrez Safari à l'adresse : http://${IP:-<adresse-de-cet-ordinateur>}:8000"
  echo "   puis Partager → « Sur l'écran d'accueil »."
fi
echo "Compta démarre (Ctrl+C pour arrêter)"
exec .venv/bin/python -m uvicorn app.main:app --host "$HOST" --port 8000
