"""Configuration chargée depuis les variables d'environnement (ou un fichier .env)."""
from __future__ import annotations

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv(path: Path) -> None:
    """Charge un fichier .env très simple (CLE=valeur) sans dépendance externe."""
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key.strip(), value)


_load_dotenv(BASE_DIR / ".env")


def get(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


DB_PATH = Path(get("COMPTA_DB_PATH", str(BASE_DIR / "data" / "compta.db")))
PUBLIC_URL = get("COMPTA_PUBLIC_URL", "http://localhost:8000").rstrip("/")
CURRENCY = get("COMPTA_DEVISE", "EUR")

# --- Enable Banking (gratuit pour un usage personnel sur ses propres comptes) ---
ENABLEBANKING_APP_ID = get("ENABLEBANKING_APP_ID")
ENABLEBANKING_KEY_PATH = get("ENABLEBANKING_KEY_PATH")  # chemin vers la clé privée .pem
ENABLEBANKING_REDIRECT_URL = get("ENABLEBANKING_REDIRECT_URL", f"{PUBLIC_URL}/callback/enablebanking")

# --- GoCardless Bank Account Data (ex-Nordigen) ---
GOCARDLESS_SECRET_ID = get("GOCARDLESS_SECRET_ID")
GOCARDLESS_SECRET_KEY = get("GOCARDLESS_SECRET_KEY")

# --- Conseiller IA (optionnel) ---
ANTHROPIC_MODEL = get("COMPTA_IA_MODELE", "claude-opus-5-5")
