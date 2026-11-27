"""Serveur web + API REST de l'application Compta."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import base64
import csv
import html
import io
import os
import threading
import time
from datetime import date
from urllib.parse import parse_qs, quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import advisor, ai_advisor, analytics, banks, config, db, security, sync
from .categorizer import CATEGORIES, categorize
from .importers.files import ImportErreur, _decode, detect_bank, parse_file
from .providers import registry
from .providers.base import ProviderErreur

STATIC = config.BASE_DIR / "static"

def auto_sync():
    """Synchronise les banques toutes les N heures tant que l'appli tourne (COMPTA_SYNCHRO_AUTO_HEURES)."""
    hours = float(os.environ.get("COMPTA_SYNCHRO_AUTO_HEURES", "6") or 0)
    if hours <= 0:
        return

    def loop():
        time.sleep(60)
        while True:
            try:
                sync.sync_all()
            except Exception as e:  # ne jamais arrêter le serveur pour une synchro ratée
                print(f"[synchro auto] {e}")
            time.sleep(hours * 3600)

    threading.Thread(target=loop, daemon=True, name="synchro-auto").start()


@asynccontextmanager
async def lifespan(_app):
    auto_sync()
    yield


app = FastAPI(title="Compta — gestion de budget", version="1.2", lifespan=lifespan,
              # documentation interactive de l'API désactivée par défaut (surface d'attaque en moins)
              docs_url="/docs" if os.environ.get("COMPTA_DOCS_API") == "1" else None, redoc_url=None,
              openapi_url="/openapi.json" if os.environ.get("COMPTA_DOCS_API") == "1" else None)
db.init()
if security.migrate_env_password():
    print("🔐 Mot de passe repris du fichier .env et stocké haché : vous pouvez supprimer COMPTA_MOT_DE_PASSE de .env.")
for _f in security.harden_files():
    print(f"🔐 Permissions restreintes : {_f}")


# --- Sécurité ------------------------------------------------------------------------------------------
# Mot de passe obligatoire (haché scrypt), sessions révocables, double authentification facultative,
# limitation des tentatives, contrôle de l'hôte (anti DNS rebinding), contrôle d'origine (anti CSRF),
# en-têtes de sécurité du navigateur.
SESSION_COOKIE = security.SESSION_COOKIE
PUBLIC_PREFIXES = ("/callback/", "/connexion", "/configuration", "/static/", "/sw.js", "/manifest.webmanifest", "/favicon")
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
MAX_UPLOAD = 10 * 1024 * 1024
CSP = ("default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data: https:; "
       "connect-src 'self'; font-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")


def _security_headers(response: Response, request: Request) -> Response:
    h = response.headers
    h.setdefault("Content-Security-Policy", CSP)
    h["X-Content-Type-Options"] = "nosniff"
    h["X-Frame-Options"] = "DENY"
    # « same-origin » : rien n'est envoyé aux autres sites, mais les formulaires gardent une Origin vérifiable
    h["Referrer-Policy"] = "same-origin"
    h["Permissions-Policy"] = "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
    if security.is_https(request):
        h["Strict-Transport-Security"] = "max-age=31536000"
        h["Cross-Origin-Opener-Policy"] = "same-origin"  # ignoré par les navigateurs en http
    if request.url.path.startswith("/api/") or request.url.path in ("/", "/connexion", "/configuration"):
        h["Cache-Control"] = "no-store"
    return response


def _same_origin(request: Request) -> bool:
    """Refuse les actions déclenchées depuis un autre site (CSRF)."""
    origin = request.headers.get("origin") or request.headers.get("referer")
    if not origin:
        return True  # client hors navigateur (script, curl) : protégé par le cookie / mot de passe
    return urlparse(origin).netloc.lower() == (request.headers.get("host") or "").lower()


def current_session(request: Request) -> dict | None:
    return security.get_session(request.cookies.get(SESSION_COOKIE))


def _basic_auth_ok(request: Request) -> bool:
    """Pour vos scripts : curl -u moi:motdepasse … (refusé si la double authentification est active)."""
    header = request.headers.get("authorization", "")
    if not header.startswith("Basic ") or security.totp_enabled():
        return False
    ip = security.client_ip(request)
    if security.lockout_remaining(ip):
        return False
    try:
        _, _, given = base64.b64decode(header[6:]).decode().partition(":")
    except Exception:
        return False
    if security.check_password(given):
        return True
    security.record_failure(ip)
    security.log_event("echec_api", request, "Mot de passe incorrect (accès API)")
    return False


def _deny(request: Request, status: int, message: str):
    if request.url.path.startswith("/api/"):
        return JSONResponse({"detail": message}, status_code=status)
    return HTMLResponse(_page("Accès refusé", f'<p class="neg">{html.escape(message)}</p>'), status_code=status)


@app.middleware("http")
async def security_layer(request: Request, call_next):
    path = request.url.path
    if not security.allowed_host(request.headers.get("host")):
        return _security_headers(_deny(request, 400, "Adresse non autorisée. Ajoutez-la à COMPTA_HOTES_AUTORISES dans .env."), request)
    if request.method in UNSAFE_METHODS and not _same_origin(request):
        security.log_event("csrf_bloque", request, path)
        return _security_headers(_deny(request, 403, "Requête provenant d'un autre site refusée."), request)
    if not path.startswith(PUBLIC_PREFIXES):
        if not security.password_set():
            if security.is_local_request(request):
                response = (JSONResponse({"detail": "Créez d'abord votre mot de passe", "setup": True}, status_code=401)
                            if path.startswith("/api/") else RedirectResponse("/configuration", status_code=303))
            else:
                response = _deny(request, 403, "Créez d'abord votre mot de passe depuis l'ordinateur où tourne Compta "
                                               "(http://localhost:8000).")
            return _security_headers(response, request)
        session = current_session(request)
        if session is None and not _basic_auth_ok(request):
            response = (JSONResponse({"detail": "Connexion requise"}, status_code=401) if path.startswith("/api/")
                        else RedirectResponse("/connexion", status_code=303))
            return _security_headers(response, request)
        request.state.session = session
    return _security_headers(await call_next(request), request)


def _page(title: str, body: str) -> str:
    return f"""<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Compta"><meta name="theme-color" content="#1a9b5c">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png"><link rel="manifest" href="/manifest.webmanifest">
<title>Compta — {html.escape(title)}</title><link rel="stylesheet" href="/static/style.css"></head>
<body class="login"><div class="card login-card"><img src="/static/icons/icon-192.png" alt="" width="72" height="72">
<h2>{html.escape(title)}</h2>{body}</div></body></html>"""


def _login_form(error: str = "") -> str:
    code = ('<input name="code" inputmode="numeric" autocomplete="one-time-code" pattern="[0-9 ]*" maxlength="7" '
            'placeholder="Code à 6 chiffres" required>') if security.totp_enabled() else ""
    err = f'<p class="neg">{html.escape(error)}</p>' if error else ""
    return _page("Compta", f"""<p class="muted">Entrez votre mot de passe</p>{err}
<form method="post" action="/connexion" class="login-form">
<input type="password" name="password" autocomplete="current-password" autofocus required placeholder="Mot de passe">
{code}<button class="btn primary">Se connecter</button></form>""")


@app.get("/connexion", response_class=HTMLResponse)
def login_page(request: Request):
    if not security.password_set():
        return RedirectResponse("/configuration", status_code=303)
    if current_session(request):
        return RedirectResponse("/", status_code=303)
    return _login_form()


async def _form(request: Request) -> dict:
    body = await request.body()
    if len(body) > 10_000:
        raise HTTPException(413, "Formulaire trop volumineux")
    return {k: v[0] for k, v in parse_qs(body.decode(errors="replace")).items()}


def _login_response(request: Request, target: str = "/?app=1#accueil") -> Response:
    token = security.create_session(security.client_ip(request), request.headers.get("user-agent"))
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie(SESSION_COOKIE, token, max_age=3600 * 24 * security.SESSION_DAYS, httponly=True, samesite="lax",
                    secure=security.is_https(request), path="/")
    return resp


@app.post("/connexion")
async def login(request: Request):
    if not security.password_set():
        return RedirectResponse("/configuration", status_code=303)
    ip = security.client_ip(request)
    wait = security.lockout_remaining(ip)
    if wait:
        security.log_event("bloque", request, f"Tentative pendant un blocage ({wait} s)")
        return HTMLResponse(_login_form(f"Trop d'essais. Réessayez dans {max(1, wait // 60)} min."), status_code=429)
    form = await _form(request)
    ok = security.check_password(form.get("password", ""))
    if ok and security.totp_enabled():
        ok = security.totp_verify(form.get("code", ""))
        if not ok:
            security.record_failure(ip)
            security.log_event("echec_2fa", request, "Code de double authentification incorrect")
            await asyncio.sleep(1)
            return HTMLResponse(_login_form("Code incorrect ou expiré."), status_code=401)
    if not ok:
        security.record_failure(ip)
        security.log_event("echec", request, "Mot de passe incorrect")
        await asyncio.sleep(1)
        return HTMLResponse(_login_form("Mot de passe incorrect."), status_code=401)
    security.clear_failures(ip)
    security.log_event("connexion", request, "Connexion réussie" + (" (2FA)" if security.totp_enabled() else ""))
    return _login_response(request)


SETUP_FORM = """<p class="muted">Première utilisation : choisissez le mot de passe qui protégera vos comptes
(au moins {min} caractères). Il vous sera demandé sur l'iPhone.</p>{err}
<form method="post" action="/configuration" class="login-form">
<input type="password" name="password" autocomplete="new-password" required minlength="{min}" placeholder="Nouveau mot de passe">
<input type="password" name="confirm" autocomplete="new-password" required minlength="{min}" placeholder="Confirmez le mot de passe">
<button class="btn primary">Créer mon mot de passe</button></form>"""


@app.get("/configuration", response_class=HTMLResponse)
def setup_page(request: Request):
    if security.password_set():
        return RedirectResponse("/connexion", status_code=303)
    if not security.is_local_request(request):
        return _deny(request, 403, "Créez le mot de passe depuis l'ordinateur où tourne Compta (http://localhost:8000).")
    return _page("Bienvenue", SETUP_FORM.format(min=security.MIN_PASSWORD_LENGTH, err=""))


@app.post("/configuration")
async def setup(request: Request):
    if security.password_set():
        return RedirectResponse("/connexion", status_code=303)
    if not security.is_local_request(request):
        return _deny(request, 403, "Créez le mot de passe depuis l'ordinateur où tourne Compta.")
    form = await _form(request)
    pw = form.get("password", "")
    problem = "Les deux mots de passe sont différents." if pw != form.get("confirm") else security.password_problem(pw)
    if problem:
        err = f'<p class="neg">{html.escape(problem)}</p>'
        return HTMLResponse(_page("Bienvenue", SETUP_FORM.format(min=security.MIN_PASSWORD_LENGTH, err=err)), status_code=400)
    security.set_password(pw)
    security.log_event("mot_de_passe", request, "Mot de passe créé")
    return _login_response(request)


@app.get("/deconnexion")
def logout(request: Request):
    session = getattr(request.state, "session", None)
    if session:
        security.delete_session(session["id"])
        security.log_event("deconnexion", request, "Déconnexion")
    resp = RedirectResponse("/connexion", status_code=303)
    resp.delete_cookie(SESSION_COOKIE, path="/")
    resp.headers["Clear-Site-Data"] = '"cache", "storage"'  # efface aussi les données gardées hors ligne
    return resp


# --- Écran « Sécurité » --------------------------------------------------------------------------------
@app.get("/api/session")
def session_info(request: Request):
    return {"password_protected": True, "totp": security.totp_enabled()}


@app.get("/api/securite")
def security_status(request: Request):
    current = getattr(request.state, "session", None)
    return {
        "totp_enabled": security.totp_enabled(),
        "password_changed_at": db.get_setting("auth", {}).get("changed_at"),
        "sessions": [{**s, "current": bool(current and s["id"] == current["id"])} for s in security.list_sessions()],
        "events": security.events(40),
        "warnings": security.warnings(request),
    }


def _require_password(request: Request, password: str) -> None:
    ip = security.client_ip(request)
    if security.lockout_remaining(ip):
        raise HTTPException(429, "Trop d'essais, réessayez plus tard.")
    if not security.check_password(password or ""):
        security.record_failure(ip)
        security.log_event("echec", request, "Mot de passe actuel incorrect (écran Sécurité)")
        raise HTTPException(403, "Mot de passe actuel incorrect.")


class PasswordChange(BaseModel):
    current: str
    new: str


@app.post("/api/securite/mot-de-passe")
def change_password(body: PasswordChange, request: Request):
    _require_password(request, body.current)
    try:
        security.set_password(body.new)
    except ValueError as e:
        raise HTTPException(400, str(e))
    current = getattr(request.state, "session", None)
    revoked = security.delete_other_sessions(current["id"] if current else None)
    security.log_event("mot_de_passe", request, f"Mot de passe changé, {revoked} autre(s) appareil(s) déconnecté(s)")
    return {"ok": True, "revoked": revoked}


@app.delete("/api/securite/sessions/{session_id}")
def revoke_session(session_id: int, request: Request):
    security.delete_session(session_id)
    security.log_event("revocation", request, f"Appareil n°{session_id} déconnecté")
    return {"ok": True}


@app.post("/api/securite/sessions/deconnecter-autres")
def revoke_others(request: Request):
    current = getattr(request.state, "session", None)
    n = security.delete_other_sessions(current["id"] if current else None)
    security.log_event("revocation", request, f"{n} autre(s) appareil(s) déconnecté(s)")
    return {"ok": True, "revoked": n}


@app.post("/api/securite/2fa/preparer")
def totp_prepare():
    if security.totp_enabled():
        raise HTTPException(400, "La double authentification est déjà active.")
    return security.totp_prepare()


class CodeIn(BaseModel):
    code: str
    password: str = ""


@app.post("/api/securite/2fa/activer")
def totp_activate(body: CodeIn, request: Request):
    if not security.totp_activate(body.code):
        raise HTTPException(400, "Code incorrect. Vérifiez l'heure de l'iPhone et réessayez.")
    security.log_event("2fa", request, "Double authentification activée")
    return {"ok": True}


@app.post("/api/securite/2fa/desactiver")
def totp_disable(body: CodeIn, request: Request):
    _require_password(request, body.password)
    if not security.totp_verify(body.code):
        raise HTTPException(403, "Code incorrect.")
    security.totp_disable()
    security.log_event("2fa", request, "Double authentification désactivée")
    return {"ok": True}


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def service_worker():
    # servi à la racine pour que le service worker couvre toute l'appli
    return FileResponse(STATIC / "sw.js", media_type="application/javascript", headers={"Cache-Control": "no-cache"})


@app.exception_handler(ProviderErreur)
async def provider_error(_request: Request, exc: ProviderErreur):
    return JSONResponse({"detail": str(exc)}, status_code=502)


# --- Pages -----------------------------------------------------------------------------
@app.get("/", response_class=HTMLResponse)
def index():
    return FileResponse(STATIC / "index.html")


app.mount("/static", StaticFiles(directory=STATIC), name="static")


# --- Banques & connexions -----------------------------------------------------------------
@app.get("/api/providers")
def providers():
    return registry.available()


@app.get("/api/institutions")
def institutions(provider: str, country: str = "FR"):
    return registry.get(provider).institutions(country)


@app.get("/api/banks")
def bank_presets():
    """Connecteurs prêts à l'emploi : Crédit Mutuel, BoursoBank, Revolut."""
    return banks.presets()


@app.get("/api/banks/{bank_id}/institutions")
def bank_institutions(bank_id: str, provider: str = "", country: str = ""):
    if bank_id not in banks.BANKS:
        raise HTTPException(404, "Banque inconnue")
    prov = registry.get(provider) if provider else next(
        (registry.get(p["name"]) for p in registry.available() if p["configured"] and p["name"] != "demo"), None)
    if prov is None or not prov.configured():
        raise HTTPException(400, "Aucun fournisseur Open Banking configuré : renseignez Enable Banking dans le fichier .env "
                                 "(ou importez le fichier CSV de la banque).")
    return {"provider": prov.name, **banks.find_institutions(bank_id, prov, country or None)}


class LinkIn(BaseModel):
    provider: str
    institution_id: str
    institution_name: str = ""
    country: str = "FR"


def _redirect_url(provider: str) -> str:
    if provider == "enablebanking":
        return config.ENABLEBANKING_REDIRECT_URL
    return f"{config.PUBLIC_URL}/callback/{provider}"


@app.post("/api/link")
def link(body: LinkIn):
    return sync.start_link(body.provider, body.institution_id, body.institution_name, body.country,
                           _redirect_url(body.provider))


@app.get("/callback/{provider}")
def callback(provider: str, request: Request):
    params = dict(request.query_params)
    state = params.get("state") or params.get("ref")
    if not state:
        return RedirectResponse("/#comptes?erreur=" + quote("Paramètre state manquant"))
    try:
        r = sync.complete_link(state, params)
    except ProviderErreur as e:
        return RedirectResponse("/#comptes?erreur=" + quote(str(e)[:200]))
    return RedirectResponse(f"/#comptes?ok={r['accounts']}&nouvelles={r['new_transactions']}")


class ManualCallback(BaseModel):
    url: str


@app.post("/api/link/complete")
def link_complete(body: ManualCallback):
    """Si la banque redirige vers une URL que votre navigateur ne peut pas ouvrir, collez-la ici."""
    params = {k: v[0] for k, v in parse_qs(urlparse(body.url).query).items()}
    state = params.get("state") or params.get("ref")
    if not state:
        raise HTTPException(400, "L'URL ne contient pas de paramètre state.")
    return sync.complete_link(state, params)


@app.post("/api/demo")
def demo():
    existing = db.one("SELECT id FROM connections WHERE provider='demo'")
    if existing:
        return sync.sync_connection(existing["id"], days=200)
    start = sync.start_link("demo", "DEMO", "Banque Démo", "FR", "/callback/demo")
    conn = db.one("SELECT external_id FROM connections WHERE id=?", (start["connection_id"],))
    return sync.complete_link(conn["external_id"], {"code": "demo"})


@app.get("/api/connections")
def connections():
    return db.rows("SELECT id, provider, institution, status, created_at, last_sync_at FROM connections ORDER BY id")


@app.post("/api/connections/{conn_id}/sync")
def sync_one(conn_id: int):
    return sync.sync_connection(conn_id)


@app.delete("/api/connections/{conn_id}")
def delete_connection(conn_id: int):
    db.execute("DELETE FROM connections WHERE id=?", (conn_id,))
    return {"ok": True}


@app.post("/api/sync")
def sync_everything():
    return sync.sync_all()


# --- Comptes & imports ----------------------------------------------------------------------
@app.get("/api/accounts")
def accounts():
    return db.rows("""SELECT a.*, c.institution, c.provider, c.status AS connection_status,
                      (SELECT COUNT(*) FROM transactions t WHERE t.account_id = a.id) AS tx_count
                      FROM accounts a LEFT JOIN connections c ON c.id = a.connection_id ORDER BY a.id""")


class AccountIn(BaseModel):
    name: str
    kind: str = "courant"
    balance: float | None = None


@app.post("/api/accounts")
def create_account(body: AccountIn):
    acc_id = db.execute("INSERT INTO accounts(name, kind, balance, balance_date, source) VALUES (?,?,?,?, 'manuel')",
                        (body.name, body.kind, body.balance, date.today().isoformat() if body.balance is not None else None))
    return db.one("SELECT * FROM accounts WHERE id=?", (acc_id,))


class AccountPatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    balance: float | None = None


@app.patch("/api/accounts/{acc_id}")
def update_account(acc_id: int, body: AccountPatch):
    for field in ("name", "kind", "balance"):
        v = getattr(body, field)
        if v is not None:
            db.execute(f"UPDATE accounts SET {field}=? WHERE id=?", (v, acc_id))
    return db.one("SELECT * FROM accounts WHERE id=?", (acc_id,))


@app.delete("/api/accounts/{acc_id}")
def delete_account(acc_id: int):
    db.execute("DELETE FROM accounts WHERE id=?", (acc_id,))
    return {"ok": True}


@app.post("/api/import")
async def import_file(file: UploadFile = File(...), account_id: int | None = Form(None),
                      account_name: str | None = Form(None)):
    data = await file.read(MAX_UPLOAD + 1)
    if len(data) > MAX_UPLOAD:
        raise HTTPException(413, "Fichier trop volumineux (10 Mo maximum).")
    try:
        txs = parse_file(file.filename or "import.csv", data)
    except ImportErreur as e:
        raise HTTPException(400, str(e))
    bank = detect_bank(_decode(data))
    if not account_id:
        name = account_name or (bank and f"{bank} (import)") or (file.filename or "Compte importé").rsplit(".", 1)[0]
        account_id = db.execute("INSERT INTO accounts(name, source) VALUES (?, 'import')", (name,))
    elif not db.one("SELECT id FROM accounts WHERE id=?", (account_id,)):
        raise HTTPException(404, "Compte introuvable")
    added = db.insert_transactions(account_id, txs)
    return {"account_id": account_id, "read": len(txs), "added": added, "duplicates": len(txs) - added, "bank": bank}


# --- Transactions ---------------------------------------------------------------------------
@app.get("/api/transactions")
def transactions(q: str = "", category: str = "", account_id: int | None = None, month: str = "",
                 kind: str = "", limit: int = 200, offset: int = 0):
    sql = "SELECT t.*, a.name AS account_name FROM transactions t JOIN accounts a ON a.id = t.account_id WHERE 1=1"
    params: list = []
    if q:
        sql += " AND (t.label LIKE ? OR t.merchant LIKE ? OR t.note LIKE ?)"
        params += [f"%{q}%"] * 3
    if category:
        sql += " AND t.category = ?"
        params.append(category)
    if account_id:
        sql += " AND t.account_id = ?"
        params.append(account_id)
    if month:
        sql += " AND substr(t.date, 1, 7) = ?"
        params.append(month)
    if kind == "depenses":
        sql += " AND t.amount < 0"
    elif kind == "revenus":
        sql += " AND t.amount > 0"
    count = db.one(sql.replace("SELECT t.*, a.name AS account_name", "SELECT COUNT(*) AS n, COALESCE(SUM(t.amount),0) AS s"), params)
    sql += " ORDER BY t.date DESC, t.id DESC LIMIT ? OFFSET ?"
    return {"total": count["n"], "sum": round(count["s"], 2), "items": db.rows(sql, params + [min(limit, 1000), offset])}


class TxPatch(BaseModel):
    category: str | None = None
    note: str | None = None
    create_rule: bool = False
    rule_pattern: str | None = None


@app.patch("/api/transactions/{tx_id}")
def update_transaction(tx_id: int, body: TxPatch):
    tx = db.one("SELECT * FROM transactions WHERE id=?", (tx_id,))
    if not tx:
        raise HTTPException(404, "Opération introuvable")
    updated = 1
    if body.category:
        db.execute("UPDATE transactions SET category=?, category_locked=1 WHERE id=?", (body.category, tx_id))
        if body.create_rule:
            pattern = (body.rule_pattern or tx["merchant"] or tx["label"]).strip()
            db.execute("INSERT INTO rules(pattern, category) VALUES (?,?)", (pattern, body.category))
            updated += _apply_rules()
    if body.note is not None:
        db.execute("UPDATE transactions SET note=? WHERE id=?", (body.note, tx_id))
    return {"ok": True, "updated": updated}


def _apply_rules() -> int:
    """Recatégorise les opérations non verrouillées selon les règles actuelles."""
    rules = db.rows("SELECT pattern, category FROM rules ORDER BY id DESC")
    changed = 0
    for tx in db.rows("SELECT id, label, amount, category FROM transactions WHERE category_locked = 0"):
        cat = categorize(tx["label"], tx["amount"], rules)
        if cat != tx["category"]:
            db.execute("UPDATE transactions SET category=? WHERE id=?", (cat, tx["id"]))
            changed += 1
    return changed


@app.get("/api/categories")
def categories():
    return CATEGORIES


# --- Règles & budgets -----------------------------------------------------------------------
@app.get("/api/rules")
def rules():
    return db.rows("SELECT * FROM rules ORDER BY id DESC")


class RuleIn(BaseModel):
    pattern: str
    category: str


@app.post("/api/rules")
def add_rule(body: RuleIn):
    db.execute("INSERT INTO rules(pattern, category) VALUES (?,?)", (body.pattern.strip(), body.category))
    return {"ok": True, "updated": _apply_rules()}


@app.delete("/api/rules/{rule_id}")
def delete_rule(rule_id: int):
    db.execute("DELETE FROM rules WHERE id=?", (rule_id,))
    return {"ok": True, "updated": _apply_rules()}


@app.get("/api/budgets")
def budgets():
    cur = date.today().strftime("%Y-%m")
    spent = {c["category"]: c["total"] for c in analytics.by_category(f"{cur}-01")}
    return [{**b, "spent": spent.get(b["category"], 0)} for b in db.rows("SELECT * FROM budgets ORDER BY category")]


class BudgetIn(BaseModel):
    category: str
    monthly_limit: float


@app.put("/api/budgets")
def set_budget(body: BudgetIn):
    if body.monthly_limit <= 0:
        db.execute("DELETE FROM budgets WHERE category=?", (body.category,))
    else:
        db.execute("INSERT INTO budgets(category, monthly_limit) VALUES (?,?) "
                   "ON CONFLICT(category) DO UPDATE SET monthly_limit=excluded.monthly_limit",
                   (body.category, body.monthly_limit))
    return {"ok": True}


@app.post("/api/budgets/suggest")
def suggest_budgets():
    """Propose un budget par catégorie : moyenne des derniers mois complets moins 10 % sur les postes non essentiels."""
    months = analytics.complete_months(3)
    if not months:
        raise HTTPException(400, "Il faut au moins un mois complet de données.")
    cats = analytics.by_category(f"{months[0]}-01", f"{months[-1]}-31")
    out = []
    for c in cats:
        avg = c["total"] / len(months)
        target = avg if c["essential"] else avg * 0.9
        out.append({"category": c["category"], "average": round(avg, 2), "suggested": round(target / 5) * 5 or 5})
    return out


# --- Analyses --------------------------------------------------------------------------------
@app.get("/api/overview")
def overview():
    return analytics.overview()


@app.get("/api/monthly")
def monthly(months: int = 12):
    return analytics.monthly_summary(months)


@app.get("/api/breakdown")
def breakdown(month: str = "", months: int = 0):
    if months:
        ref = analytics.complete_months(months)
        if ref:
            return analytics.by_category(f"{ref[0]}-01", f"{ref[-1]}-31")
    month = month or date.today().strftime("%Y-%m")
    return analytics.by_category(f"{month}-01", f"{month}-31")


@app.get("/api/category-monthly")
def category_monthly(months: int = 6):
    return analytics.category_monthly(months)


@app.get("/api/merchants")
def merchants(months: int = 3):
    ref = analytics.complete_months(months) or [date.today().strftime("%Y-%m")]
    return analytics.top_merchants(f"{ref[0]}-01")


@app.get("/api/recurring")
def recurring():
    return analytics.recurring()


@app.get("/api/insights")
def insights():
    return advisor.insights()


@app.get("/api/savings")
def savings():
    return advisor.savings()


class AdoptIn(BaseModel):
    key: str


@app.post("/api/savings/adopted")
def adopt(body: AdoptIn):
    try:
        return advisor.adopt(body.key)
    except KeyError:
        raise HTTPException(404, "Piste introuvable")


@app.delete("/api/savings/adopted/{key}")
def unadopt(key: str):
    advisor.unadopt(key)
    return {"ok": True}


class AIQuestion(BaseModel):
    question: str | None = None


@app.get("/api/ai/status")
def ai_status():
    return {"enabled": ai_advisor.enabled(), "model": config.ANTHROPIC_MODEL}


@app.post("/api/ai/advice")
def ai_advice(body: AIQuestion):
    return ai_advisor.advise(body.question)


@app.get("/api/export.csv")
def export_csv():
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Date", "Compte", "Libellé", "Commerçant", "Catégorie", "Montant", "Devise", "Note"])
    for t in db.rows("SELECT t.*, a.name AS account_name FROM transactions t JOIN accounts a ON a.id=t.account_id ORDER BY t.date"):
        w.writerow([t["date"], t["account_name"], t["label"], t["merchant"], t["category"],
                    f"{t['amount']:.2f}".replace(".", ","), t["currency"], t["note"] or ""])
    return StreamingResponse(iter(["﻿" + buf.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=compta-export.csv"})
