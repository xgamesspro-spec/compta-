"""Serveur web + API REST de l'application Compta."""
from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
import base64
import csv
import hashlib
import hmac
import io
import os
import secrets
import threading
import time
from datetime import date
from urllib.parse import parse_qs, quote, urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import advisor, ai_advisor, analytics, banks, config, db, sync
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


app = FastAPI(title="Compta — gestion de budget", version="1.1", lifespan=lifespan)
db.init()


# --- Mot de passe (COMPTA_MOT_DE_PASSE) -----------------------------------------------------------
# Obligatoire dès que l'appli est ouverte au réseau (iPhone). La session est gardée dans un cookie
# car une appli ajoutée à l'écran d'accueil de l'iPhone ne sait pas afficher la fenêtre « Basic ».
SESSION_COOKIE = "compta_session"
PUBLIC_PREFIXES = ("/callback/", "/connexion", "/static/", "/sw.js", "/manifest.webmanifest", "/favicon")


def _session_token(password: str) -> str:
    return hmac.new(password.encode(), b"compta-session-v1", hashlib.sha256).hexdigest()


def _authorized(request: Request, password: str) -> bool:
    cookie = request.cookies.get(SESSION_COOKIE, "")
    if cookie and secrets.compare_digest(cookie, _session_token(password)):
        return True
    header = request.headers.get("authorization", "")
    if header.startswith("Basic "):  # pour vos scripts : curl -u moi:motdepasse …
        try:
            _, _, given = base64.b64decode(header[6:]).decode().partition(":")
            return secrets.compare_digest(given, password)
        except Exception:
            return False
    return False


@app.middleware("http")
async def require_password(request: Request, call_next):
    password = os.environ.get("COMPTA_MOT_DE_PASSE")
    path = request.url.path
    if password and not path.startswith(PUBLIC_PREFIXES) and not _authorized(request, password):
        if path.startswith("/api/"):
            return JSONResponse({"detail": "Connexion requise"}, status_code=401)
        return RedirectResponse("/connexion", status_code=303)
    return await call_next(request)


LOGIN_PAGE = """<!doctype html><html lang="fr"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="apple-mobile-web-app-capable" content="yes"><meta name="mobile-web-app-capable" content="yes">
<meta name="apple-mobile-web-app-title" content="Compta"><meta name="theme-color" content="#1a9b5c">
<link rel="apple-touch-icon" href="/static/icons/apple-touch-icon.png"><link rel="manifest" href="/manifest.webmanifest">
<title>Compta — connexion</title><link rel="stylesheet" href="/static/style.css"></head>
<body class="login"><form method="post" action="/connexion" class="card login-card">
<img src="/static/icons/icon-192.png" alt="" width="72" height="72"><h2>Compta</h2>
<p class="muted">Entrez votre mot de passe</p>{error}
<input type="password" name="password" autocomplete="current-password" autofocus required placeholder="Mot de passe">
<button class="btn primary">Se connecter</button></form></body></html>"""


@app.get("/connexion", response_class=HTMLResponse)
def login_page():
    return LOGIN_PAGE.replace("{error}", "")


@app.post("/connexion")
async def login(request: Request):
    password = os.environ.get("COMPTA_MOT_DE_PASSE")
    form = parse_qs((await request.body()).decode())
    given = (form.get("password") or [""])[0]
    if not password:
        return RedirectResponse("/", status_code=303)
    if not secrets.compare_digest(given, password):
        await asyncio.sleep(1)  # ralentit les essais au hasard
        return HTMLResponse(LOGIN_PAGE.replace("{error}", '<p class="neg">Mot de passe incorrect</p>'), status_code=401)
    resp = RedirectResponse("/?app=1#accueil", status_code=303)
    resp.set_cookie(SESSION_COOKIE, _session_token(password), max_age=3600 * 24 * 365, httponly=True,
                    samesite="lax", secure=request.url.scheme == "https")
    return resp


@app.get("/deconnexion")
def logout():
    resp = RedirectResponse("/connexion", status_code=303)
    resp.delete_cookie(SESSION_COOKIE)
    return resp


@app.get("/api/session")
def session():
    return {"password_protected": bool(os.environ.get("COMPTA_MOT_DE_PASSE"))}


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
    data = await file.read()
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
