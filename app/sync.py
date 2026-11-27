"""Liaison des banques et synchronisation des comptes."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta

from . import db
from .providers import registry
from .providers.base import ProviderErreur


def start_link(provider_name: str, institution_id: str, institution_name: str, country: str, redirect_url: str) -> dict:
    provider = registry.get(provider_name)
    link = provider.start_link(institution_id, redirect_url, country)
    conn_id = db.execute(
        "INSERT INTO connections(provider, institution, external_id, status, meta) VALUES (?,?,?,?,?)",
        (provider_name, institution_name or institution_id, link.external_id, "pending", json.dumps(link.meta)),
    )
    return {"connection_id": conn_id, "url": link.url}


def complete_link(state: str, params: dict) -> dict:
    # Le « state » n'est utilisable qu'une fois, et seulement pour une liaison en attente (moins d'1 heure).
    conn = db.one("""SELECT * FROM connections WHERE external_id = ? AND status = 'pending'
                     AND created_at >= datetime('now', '-1 hour') ORDER BY id DESC""", (state,))
    if not conn:
        raise ProviderErreur("Demande de liaison introuvable ou expirée : relancez la liaison depuis l'onglet Comptes.")
    provider = registry.get(conn["provider"])
    try:
        accounts, meta = provider.complete_link(conn["external_id"], json.loads(conn["meta"]), params)
    except ProviderErreur:
        db.execute("UPDATE connections SET status='error' WHERE id=?", (conn["id"],))
        raise
    db.execute("UPDATE connections SET status='active', meta=? WHERE id=?", (json.dumps(meta), conn["id"]))
    for acc in accounts:
        db.execute(
            """INSERT INTO accounts(connection_id, external_id, name, iban, currency, kind, source)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(connection_id, external_id) DO UPDATE SET name=excluded.name, iban=excluded.iban""",
            (conn["id"], acc.external_id, acc.name, acc.iban, acc.currency, acc.kind,
             "demo" if conn["provider"] == "demo" else "api"),
        )
    result = sync_connection(conn["id"])
    return {"connection_id": conn["id"], "accounts": len(accounts), **result}


def sync_connection(connection_id: int, days: int = 730) -> dict:
    conn = db.one("SELECT * FROM connections WHERE id = ?", (connection_id,))
    if not conn:
        raise ProviderErreur("Connexion introuvable")
    provider = registry.get(conn["provider"])
    meta = json.loads(conn["meta"])
    new_tx, errors = 0, []
    for acc in db.rows("SELECT * FROM accounts WHERE connection_id = ?", (connection_id,)):
        last = db.one("SELECT MAX(date) AS d FROM transactions WHERE account_id=? AND pending=0", (acc["id"],))
        if last and last["d"]:
            date_from = (date.fromisoformat(last["d"]) - timedelta(days=10)).isoformat()
        else:
            date_from = (date.today() - timedelta(days=days)).isoformat()
        try:
            txs = provider.transactions(acc["external_id"], meta, date_from)
            balance = provider.balance(acc["external_id"], meta)
        except ProviderErreur as e:
            errors.append(f"{acc['name']} : {e}")
            continue
        # Les opérations « en cours » sont remplacées à chaque synchro (elles deviennent définitives ensuite).
        db.execute("DELETE FROM transactions WHERE account_id=? AND pending=1", (acc["id"],))
        new_tx += db.insert_transactions(acc["id"], txs)
        if balance is not None:
            db.execute("UPDATE accounts SET balance=?, balance_date=? WHERE id=?",
                       (balance, date.today().isoformat(), acc["id"]))
    status = "active" if not errors else ("expired" if any("401" in e or "403" in e or "expired" in e.lower() for e in errors) else "error")
    db.execute("UPDATE connections SET last_sync_at=?, status=? WHERE id=?",
               (datetime.now().isoformat(timespec="seconds"), status, connection_id))
    return {"new_transactions": new_tx, "errors": errors}


def sync_all() -> dict:
    total, errors = 0, []
    for c in db.rows("SELECT id FROM connections WHERE status IN ('active','error','expired')"):
        try:
            r = sync_connection(c["id"])
            total += r["new_transactions"]
            errors += r["errors"]
        except ProviderErreur as e:
            errors.append(str(e))
    return {"new_transactions": total, "errors": errors}
