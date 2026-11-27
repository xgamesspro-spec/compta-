"""Base de données SQLite locale : tout reste sur votre machine."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS connections (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    provider      TEXT NOT NULL,           -- enablebanking | gocardless | demo
    institution   TEXT NOT NULL,           -- nom de la banque
    external_id   TEXT,                    -- session / requisition côté fournisseur
    status        TEXT NOT NULL DEFAULT 'pending',  -- pending | active | expired | error
    meta          TEXT NOT NULL DEFAULT '{}',
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    last_sync_at  TEXT
);

CREATE TABLE IF NOT EXISTS accounts (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    connection_id INTEGER REFERENCES connections(id) ON DELETE CASCADE,
    external_id   TEXT,                    -- identifiant du compte chez le fournisseur
    name          TEXT NOT NULL,
    iban          TEXT,
    currency      TEXT NOT NULL DEFAULT 'EUR',
    kind          TEXT NOT NULL DEFAULT 'courant',  -- courant | epargne | carte | autre
    balance       REAL,
    balance_date  TEXT,
    source        TEXT NOT NULL DEFAULT 'manuel',   -- api | import | manuel | demo
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(connection_id, external_id)
);

CREATE TABLE IF NOT EXISTS transactions (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    account_id    INTEGER NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    fingerprint   TEXT NOT NULL,           -- empêche les doublons lors des synchros/imports
    date          TEXT NOT NULL,           -- YYYY-MM-DD
    amount        REAL NOT NULL,           -- négatif = dépense, positif = revenu
    currency      TEXT NOT NULL DEFAULT 'EUR',
    label         TEXT NOT NULL,           -- libellé brut de la banque
    merchant      TEXT,                    -- nom de commerçant nettoyé
    category      TEXT NOT NULL DEFAULT 'Autre',
    category_locked INTEGER NOT NULL DEFAULT 0,  -- 1 = catégorie choisie à la main
    pending       INTEGER NOT NULL DEFAULT 0,
    note          TEXT,
    created_at    TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(account_id, fingerprint)
);
CREATE INDEX IF NOT EXISTS idx_tx_date ON transactions(date);
CREATE INDEX IF NOT EXISTS idx_tx_category ON transactions(category);

CREATE TABLE IF NOT EXISTS rules (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    pattern    TEXT NOT NULL,              -- texte recherché dans le libellé (insensible à la casse)
    category   TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS budgets (
    category      TEXT PRIMARY KEY,
    monthly_limit REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash  TEXT NOT NULL UNIQUE,      -- seul le hash du jeton est stocké
    created_at  TEXT NOT NULL,
    last_seen   TEXT NOT NULL,
    expires_at  TEXT NOT NULL,
    ip          TEXT,
    user_agent  TEXT
);

CREATE TABLE IF NOT EXISTS security_events (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    at         TEXT NOT NULL,
    kind       TEXT NOT NULL,
    ip         TEXT,
    user_agent TEXT,
    detail     TEXT
);

CREATE TABLE IF NOT EXISTS settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
"""


def _connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


_db_path: Path = config.DB_PATH


def set_db_path(path: Path | str) -> None:
    """Utilisé par les tests pour pointer vers une base temporaire."""
    global _db_path
    _db_path = Path(path)
    init()


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    conn = _connect(_db_path)
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init() -> None:
    with connect() as conn:
        conn.executescript(SCHEMA)


def rows(sql: str, params: Iterable[Any] = ()) -> list[dict]:
    with connect() as conn:
        return [dict(r) for r in conn.execute(sql, tuple(params)).fetchall()]


def one(sql: str, params: Iterable[Any] = ()) -> dict | None:
    with connect() as conn:
        r = conn.execute(sql, tuple(params)).fetchone()
        return dict(r) if r else None


def execute(sql: str, params: Iterable[Any] = ()) -> int:
    """Exécute une requête et renvoie lastrowid."""
    with connect() as conn:
        cur = conn.execute(sql, tuple(params))
        return cur.lastrowid


def fingerprint(date: str, amount: float, label: str, external_id: str | None = None) -> str:
    """Empreinte stable d'une transaction pour dédoublonner."""
    if external_id:
        base = f"id:{external_id}"
    else:
        base = f"{date}|{amount:.2f}|{' '.join(label.lower().split())}"
    return hashlib.sha256(base.encode("utf-8")).hexdigest()[:32]


def insert_transactions(account_id: int, txs: list[dict]) -> int:
    """Insère des transactions normalisées. Renvoie le nombre de nouvelles lignes.

    Chaque dict : date, amount, label, [currency, external_id, pending, merchant, category].
    Les transactions identiques au sein d'un même lot (ex. deux cafés le même jour)
    reçoivent un suffixe pour ne pas être fusionnées à tort.
    """
    from .categorizer import categorize, clean_merchant

    user_rules = rows("SELECT pattern, category FROM rules ORDER BY id DESC")
    inserted = 0
    seen: dict[str, int] = {}
    with connect() as conn:
        for tx in txs:
            fp = fingerprint(tx["date"], tx["amount"], tx["label"], tx.get("external_id"))
            n = seen.get(fp, 0)
            seen[fp] = n + 1
            if n:
                fp = f"{fp}-{n}"
            merchant = tx.get("merchant") or clean_merchant(tx["label"])
            category = tx.get("category") or categorize(tx["label"], tx["amount"], user_rules)
            cur = conn.execute(
                """INSERT OR IGNORE INTO transactions
                   (account_id, fingerprint, date, amount, currency, label, merchant, category, pending)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (
                    account_id, fp, tx["date"], round(float(tx["amount"]), 2),
                    tx.get("currency", "EUR"), tx["label"], merchant, category,
                    1 if tx.get("pending") else 0,
                ),
            )
            inserted += cur.rowcount
    return inserted


def get_setting(key: str, default: Any = None) -> Any:
    r = one("SELECT value FROM settings WHERE key = ?", (key,))
    return json.loads(r["value"]) if r else default


def set_setting(key: str, value: Any) -> None:
    execute(
        "INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, json.dumps(value)),
    )
