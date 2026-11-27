"""Sécurité : mot de passe haché, sessions révocables, double authentification (TOTP),
limitation des tentatives, journal de sécurité, contrôle de l'hôte et permissions des fichiers."""
from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import os
import secrets
import stat
import struct
import threading
import time
from datetime import datetime, timedelta
from urllib.parse import quote

from . import config, db

SESSION_COOKIE = "compta_session"
SESSION_DAYS = 90          # une session inactive pendant 90 jours expire
MIN_PASSWORD_LENGTH = 10

# --- Mot de passe (scrypt) -------------------------------------------------------------------------
_SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.scrypt(password.encode(), salt=salt, maxmem=128 * 1024 * 1024, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${h.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        _, n, r, p, salt, expected = stored.split("$")
        h = hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p),
                           maxmem=128 * 1024 * 1024, dklen=32)
        return hmac.compare_digest(h.hex(), expected)
    except (ValueError, TypeError):
        return False


def password_problem(password: str) -> str | None:
    if len(password) < MIN_PASSWORD_LENGTH:
        return f"Le mot de passe doit faire au moins {MIN_PASSWORD_LENGTH} caractères."
    if password.lower() in {"motdepasse", "password1", "azertyuiop", "1234567890", "compta1234"} or len(set(password)) < 5:
        return "Ce mot de passe est trop facile à deviner."
    return None


def _auth() -> dict:
    return db.get_setting("auth", {})


def password_set() -> bool:
    return bool(_auth().get("hash"))


def set_password(password: str) -> None:
    problem = password_problem(password)
    if problem:
        raise ValueError(problem)
    auth = _auth()
    auth["hash"] = hash_password(password)
    auth["changed_at"] = datetime.now().isoformat(timespec="seconds")
    db.set_setting("auth", auth)


def check_password(password: str) -> bool:
    stored = _auth().get("hash")
    return bool(stored) and verify_password(password, stored)


def migrate_env_password() -> bool:
    """Ancienne version : mot de passe en clair dans .env → on le stocke haché."""
    pw = os.environ.get("COMPTA_MOT_DE_PASSE")
    if pw and not password_set():
        auth = _auth()
        auth["hash"] = hash_password(pw)  # pas de contrôle de robustesse : c'était celui de l'utilisateur
        auth["changed_at"] = datetime.now().isoformat(timespec="seconds")
        auth["from_env"] = True
        db.set_setting("auth", auth)
        log_event("mot_de_passe", None, "Mot de passe repris du fichier .env et stocké haché")
        return True
    return False


# --- Double authentification (TOTP, RFC 6238) -------------------------------------------------------
def totp_now(secret: str, at: float | None = None, step: int = 30) -> str:
    counter = int((at if at is not None else time.time()) // step)
    return _hotp(secret, counter)


def _hotp(secret: str, counter: int) -> str:
    key = base64.b32decode(secret + "=" * (-len(secret) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1_000_000
    return f"{code:06d}"


def totp_enabled() -> bool:
    return bool(_auth().get("totp_secret"))


def totp_verify(code: str, secret: str | None = None, consume: bool = True) -> bool:
    """Vérifie un code (±30 s). Un code déjà utilisé est refusé (anti-rejeu)."""
    auth = _auth()
    secret = secret or auth.get("totp_secret")
    code = "".join(c for c in (code or "") if c.isdigit())
    if not secret or len(code) != 6:
        return False
    now = int(time.time() // 30)
    for counter in (now - 1, now, now + 1):
        if hmac.compare_digest(_hotp(secret, counter), code):
            if consume:
                if counter <= auth.get("totp_last", -1):
                    return False
                auth["totp_last"] = counter
                db.set_setting("auth", auth)
            return True
    return False


def totp_prepare() -> dict:
    secret = base64.b32encode(secrets.token_bytes(20)).decode().rstrip("=")
    auth = _auth()
    auth["totp_pending"] = secret
    db.set_setting("auth", auth)
    uri = f"otpauth://totp/{quote('Compta')}:{quote('mes-comptes')}?secret={secret}&issuer=Compta&digits=6&period=30"
    qr = None
    try:
        import segno
        qr = segno.make(uri, error="m").svg_data_uri(scale=5, dark="#111", light="#fff")
    except ImportError:
        pass
    return {"secret": " ".join(secret[i:i + 4] for i in range(0, len(secret), 4)), "uri": uri, "qr": qr}


def totp_activate(code: str) -> bool:
    auth = _auth()
    pending = auth.get("totp_pending")
    code = "".join(c for c in (code or "") if c.isdigit())
    if not pending or len(code) != 6:
        return False
    now = int(time.time() // 30)
    used = next((c for c in (now - 1, now, now + 1) if hmac.compare_digest(_hotp(pending, c), code)), None)
    if used is None:
        return False
    auth["totp_secret"] = pending
    auth.pop("totp_pending", None)
    auth["totp_last"] = used  # le code de vérification ne pourra pas resservir pour se connecter
    db.set_setting("auth", auth)
    return True


def totp_disable() -> None:
    auth = _auth()
    for k in ("totp_secret", "totp_pending", "totp_last"):
        auth.pop(k, None)
    db.set_setting("auth", auth)


# --- Sessions ----------------------------------------------------------------------------------------
def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_session(ip: str | None, user_agent: str | None) -> str:
    token = secrets.token_urlsafe(32)
    now = datetime.now()
    db.execute(
        "INSERT INTO sessions(token_hash, created_at, last_seen, expires_at, ip, user_agent) VALUES (?,?,?,?,?,?)",
        (_token_hash(token), now.isoformat(timespec="seconds"), now.isoformat(timespec="seconds"),
         (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds"), ip, (user_agent or "")[:300]),
    )
    return token


def get_session(token: str | None) -> dict | None:
    if not token:
        return None
    s = db.one("SELECT * FROM sessions WHERE token_hash = ?", (_token_hash(token),))
    if not s:
        return None
    now = datetime.now()
    if s["expires_at"] < now.isoformat(timespec="seconds"):
        db.execute("DELETE FROM sessions WHERE id=?", (s["id"],))
        return None
    # expiration glissante, mise à jour au plus toutes les 5 minutes
    if s["last_seen"] < (now - timedelta(minutes=5)).isoformat(timespec="seconds"):
        db.execute("UPDATE sessions SET last_seen=?, expires_at=? WHERE id=?",
                   (now.isoformat(timespec="seconds"), (now + timedelta(days=SESSION_DAYS)).isoformat(timespec="seconds"), s["id"]))
    return s


def delete_session(session_id: int) -> None:
    db.execute("DELETE FROM sessions WHERE id=?", (session_id,))


def delete_other_sessions(keep_id: int | None) -> int:
    with db.connect() as conn:
        return conn.execute("DELETE FROM sessions WHERE id != ?", (keep_id or -1,)).rowcount


def list_sessions() -> list[dict]:
    return db.rows("SELECT id, created_at, last_seen, expires_at, ip, user_agent FROM sessions ORDER BY last_seen DESC")


# --- Limitation des tentatives ---------------------------------------------------------------------
_attempts: dict[str, list[float]] = {}
_lock = threading.Lock()
WINDOW = 15 * 60


def _recent(ip: str) -> list[float]:
    now = time.time()
    lst = [t for t in _attempts.get(ip, []) if now - t < 3600]
    _attempts[ip] = lst
    return lst


def lockout_remaining(ip: str) -> int:
    """Secondes restantes de blocage : 5 échecs en 15 min → 15 min ; 10 en 1 h → 1 h. Plus un plafond global."""
    with _lock:
        now = time.time()
        fails = _recent(ip)
        last15 = [t for t in fails if now - t < WINDOW]
        if len(fails) >= 10:
            return int(3600 - (now - fails[-10]))
        if len(last15) >= 5:
            return int(WINDOW - (now - last15[-5]))
        total = sum(len([t for t in v if now - t < WINDOW]) for v in _attempts.values())
        if total >= 30:  # attaque depuis de nombreuses adresses
            return 60
        return 0


def record_failure(ip: str) -> None:
    with _lock:
        _recent(ip).append(time.time())


def clear_failures(ip: str) -> None:
    with _lock:
        _attempts.pop(ip, None)


def reset_all_failures() -> None:
    with _lock:
        _attempts.clear()


# --- Journal de sécurité ------------------------------------------------------------------------------
def log_event(kind: str, request_or_ip, detail: str = "") -> None:
    ip, ua = None, None
    if request_or_ip is not None and hasattr(request_or_ip, "headers"):
        ip, ua = client_ip(request_or_ip), request_or_ip.headers.get("user-agent", "")[:300]
    elif isinstance(request_or_ip, str):
        ip = request_or_ip
    db.execute("INSERT INTO security_events(at, kind, ip, user_agent, detail) VALUES (?,?,?,?,?)",
               (datetime.now().isoformat(timespec="seconds"), kind, ip, ua, detail[:300]))
    db.execute("DELETE FROM security_events WHERE id NOT IN (SELECT id FROM security_events ORDER BY id DESC LIMIT 500)")


def events(limit: int = 50) -> list[dict]:
    return db.rows("SELECT * FROM security_events ORDER BY id DESC LIMIT ?", (limit,))


# --- Réseau : adresse du client, requêtes locales, hôtes autorisés -----------------------------------
_PROXY_HEADERS = ("x-forwarded-for", "forwarded", "tailscale-user-login", "x-real-ip")


def client_ip(request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    host = request.client.host if request.client else "inconnu"
    # Derrière « tailscale serve » (proxy local), l'adresse réelle est dans X-Forwarded-For
    if fwd and _is_loopback(host):
        return fwd.split(",")[0].strip()
    return host


def _is_loopback(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host == "localhost"


def is_https(request) -> bool:
    if request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https":
        return True
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].lower()
    # « tailscale serve » termine le HTTPS puis transmet en local
    return host.endswith(".ts.net") and request.client is not None and _is_loopback(request.client.host)


def is_local_request(request) -> bool:
    """Vrai seulement pour le navigateur de CET ordinateur (pas un iPhone passant par un proxy)."""
    if not request.client or not _is_loopback(request.client.host):
        return False
    if any(h in request.headers for h in _PROXY_HEADERS):
        return False
    host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
    return host in ("localhost", "127.0.0.1", "::1")


def allowed_host(host_header: str | None) -> bool:
    """Bloque le « DNS rebinding » : un site piégé dont le nom pointe vers votre ordinateur."""
    if not host_header:
        return False
    host = host_header.strip().lower()
    if host.startswith("["):
        host = host[1:host.find("]")]
    else:
        host = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
    if host in ("localhost",):
        return True
    try:
        ipaddress.ip_address(host)
        return True  # accès direct par adresse IP (Wi-Fi local, Tailscale 100.x…)
    except ValueError:
        pass
    if host.endswith(".ts.net"):  # nom HTTPS fourni par Tailscale
        return True
    extra = [h.strip().lower() for h in config.get("COMPTA_HOTES_AUTORISES").split(",") if h.strip()]
    return any(host == h or (h.startswith(".") and host.endswith(h)) for h in extra)


# --- Permissions des fichiers --------------------------------------------------------------------------
def harden_files() -> list[str]:
    """Rend la base, la clé bancaire et le .env lisibles uniquement par vous (macOS / Linux)."""
    if os.name != "posix":
        return []
    fixed = []
    targets = [(config.DB_PATH.parent, 0o700), (config.DB_PATH, 0o600), (config.BASE_DIR / ".env", 0o600)]
    if config.ENABLEBANKING_KEY_PATH:
        targets.append((config.BASE_DIR / config.ENABLEBANKING_KEY_PATH, 0o600))
    for path, mode in targets:
        try:
            if path.exists() and stat.S_IMODE(path.stat().st_mode) & 0o077:
                path.chmod(mode)
                fixed.append(str(path))
        except OSError:
            pass
    return fixed


def warnings(request) -> list[str]:
    out = []
    if os.environ.get("COMPTA_MOT_DE_PASSE"):
        out.append("Le mot de passe est encore écrit en clair dans le fichier .env : il est désormais stocké haché, "
                   "supprimez la ligne COMPTA_MOT_DE_PASSE du fichier .env.")
    if not is_https(request) and not is_local_request(request):
        out.append("Connexion non chiffrée (http) : sur un Wi-Fi partagé, quelqu'un pourrait intercepter vos données. "
                   "Utilisez Tailscale (https) — voir README.")
    if not totp_enabled():
        out.append("La double authentification n'est pas activée.")
    if os.name == "posix":
        for p in (config.DB_PATH, config.BASE_DIR / ".env"):
            try:
                if p.exists() and stat.S_IMODE(p.stat().st_mode) & 0o077:
                    out.append(f"Le fichier {p.name} est lisible par d'autres utilisateurs de l'ordinateur.")
            except OSError:
                pass
    return out
