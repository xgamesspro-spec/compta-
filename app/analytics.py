"""Analyses : synthèse mensuelle, catégories, commerçants, abonnements récurrents."""
from __future__ import annotations

import statistics
from collections import defaultdict
from datetime import date, timedelta

from . import db
from .categorizer import ESSENTIELS, NON_DEPENSES, normalize


def month_key(d: str) -> str:
    return d[:7]


def _months_back(n: int, include_current: bool = True) -> list[str]:
    today = date.today()
    y, m = today.year, today.month
    if not include_current:
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    out = []
    for _ in range(n):
        out.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            y, m = y - 1, 12
    return list(reversed(out))


def _txs(date_from: str | None = None, date_to: str | None = None, account_id: int | None = None) -> list[dict]:
    sql = "SELECT * FROM transactions WHERE 1=1"
    params: list = []
    if date_from:
        sql += " AND date >= ?"
        params.append(date_from)
    if date_to:
        sql += " AND date <= ?"
        params.append(date_to)
    if account_id:
        sql += " AND account_id = ?"
        params.append(account_id)
    return db.rows(sql + " ORDER BY date", params)


def is_expense(tx: dict) -> bool:
    return tx["category"] not in NON_DEPENSES


def data_range() -> tuple[str | None, str | None]:
    r = db.one("SELECT MIN(date) AS a, MAX(date) AS b FROM transactions")
    return (r["a"], r["b"]) if r else (None, None)


def complete_months(max_months: int = 3) -> list[str]:
    """Derniers mois complets pour lesquels on a des données (le mois en cours est exclu)."""
    first, _ = data_range()
    if not first:
        return []
    months = _months_back(max_months, include_current=False)
    # un mois n'est « complet » que si les données commencent au plus tard le 5 de ce mois
    return [m for m in months if first <= f"{m}-05"]


def monthly_summary(months: int = 12) -> list[dict]:
    keys = _months_back(months)
    agg = {k: {"month": k, "income": 0.0, "expenses": 0.0, "saved": 0.0} for k in keys}
    for tx in _txs(f"{keys[0]}-01"):
        k = month_key(tx["date"])
        if k not in agg:
            continue
        if tx["category"] == "Revenus":
            agg[k]["income"] += tx["amount"]
        elif tx["category"] == "Épargne & virements internes":
            agg[k]["saved"] -= tx["amount"] if tx["amount"] < 0 else 0
        else:
            agg[k]["expenses"] -= tx["amount"]
    out = []
    for k in keys:
        a = agg[k]
        a["income"] = round(a["income"], 2)
        a["expenses"] = round(a["expenses"], 2)
        a["saved"] = round(a["saved"], 2)
        a["net"] = round(a["income"] - a["expenses"], 2)
        a["savings_rate"] = round(100 * a["net"] / a["income"], 1) if a["income"] > 0 else None
        out.append(a)
    # on retire les mois de tête sans aucune donnée
    while out and not (out[0]["income"] or out[0]["expenses"]):
        out.pop(0)
    return out


def by_category(date_from: str, date_to: str | None = None) -> list[dict]:
    totals: dict[str, float] = defaultdict(float)
    counts: dict[str, int] = defaultdict(int)
    for tx in _txs(date_from, date_to):
        if not is_expense(tx):
            continue
        totals[tx["category"]] -= tx["amount"]
        counts[tx["category"]] += 1
    total = sum(v for v in totals.values() if v > 0) or 1
    return sorted(
        [{"category": c, "total": round(v, 2), "count": counts[c], "share": round(100 * v / total, 1),
          "essential": c in ESSENTIELS}
         for c, v in totals.items() if v > 0.005],
        key=lambda x: -x["total"],
    )


def category_monthly(months: int = 6) -> dict:
    keys = _months_back(months)
    data: dict[str, dict[str, float]] = defaultdict(lambda: {k: 0.0 for k in keys})
    for tx in _txs(f"{keys[0]}-01"):
        if not is_expense(tx):
            continue
        data[tx["category"]][month_key(tx["date"])] -= tx["amount"]
    return {"months": keys,
            "series": {c: [round(v[k], 2) for k in keys] for c, v in data.items()}}


def top_merchants(date_from: str, limit: int = 15) -> list[dict]:
    agg: dict[str, dict] = {}
    for tx in _txs(date_from):
        if not is_expense(tx) or tx["amount"] >= 0:
            continue
        key = tx["merchant"] or tx["label"]
        a = agg.setdefault(key, {"merchant": key, "total": 0.0, "count": 0, "category": tx["category"]})
        a["total"] -= tx["amount"]
        a["count"] += 1
    out = sorted(agg.values(), key=lambda x: -x["total"])[:limit]
    for a in out:
        a["total"] = round(a["total"], 2)
        a["average"] = round(a["total"] / a["count"], 2)
    return out


def _merchant_key(tx: dict) -> str:
    return normalize(tx["merchant"] or tx["label"]).strip()


def recurring(min_occurrences: int = 3) -> list[dict]:
    """Détecte les paiements récurrents (abonnements, prélèvements) : même commerçant,
    montant stable, intervalle régulier (hebdo, mensuel, trimestriel, annuel)."""
    since = (date.today() - timedelta(days=400)).isoformat()
    groups: dict[str, list[dict]] = defaultdict(list)
    for tx in _txs(since):
        if tx["amount"] < 0 and tx["category"] not in NON_DEPENSES and tx["category"] != "Retraits":
            groups[_merchant_key(tx)].append(tx)

    out = []
    for key, txs in groups.items():
        if len(txs) < min_occurrences:
            continue
        txs.sort(key=lambda t: t["date"])
        amounts = [-t["amount"] for t in txs]
        mean = statistics.mean(amounts)
        if mean <= 0:
            continue
        cv = statistics.pstdev(amounts) / mean
        dates = [date.fromisoformat(t["date"]) for t in txs]
        gaps = [(b - a).days for a, b in zip(dates, dates[1:])]
        if not gaps:
            continue
        med_gap = statistics.median(gaps)
        if 5 <= med_gap <= 9:
            freq, per_month = "hebdomadaire", 52 / 12
        elif 25 <= med_gap <= 35:
            freq, per_month = "mensuel", 1
        elif 80 <= med_gap <= 100:
            freq, per_month = "trimestriel", 1 / 3
        elif 340 <= med_gap <= 390:
            freq, per_month = "annuel", 1 / 12
        else:
            continue
        # régularité des intervalles : la plupart proches de la médiane
        regular = sum(1 for g in gaps if abs(g - med_gap) <= max(4, med_gap * 0.2)) / len(gaps)
        if cv > 0.25 or regular < 0.6:
            continue
        last = txs[-1]
        # abonnement arrêté ? (pas de paiement depuis 2 périodes)
        active = (date.today() - dates[-1]).days <= med_gap * 2 + 5
        out.append({
            "merchant": last["merchant"] or last["label"],
            "label": last["label"],
            "category": last["category"],
            "frequency": freq,
            "amount": round(amounts[-1], 2),
            "monthly_cost": round(amounts[-1] * per_month, 2),
            "yearly_cost": round(amounts[-1] * per_month * 12, 2),
            "occurrences": len(txs),
            "last_date": last["date"],
            "active": active,
            "price_change": round(amounts[-1] - amounts[0], 2) if abs(amounts[-1] - amounts[0]) >= 0.5 else 0,
        })
    return sorted(out, key=lambda x: (-x["active"], -x["monthly_cost"]))


def overview() -> dict:
    accounts = db.rows("SELECT * FROM accounts ORDER BY kind, name")
    months = complete_months(3)
    cur = date.today().strftime("%Y-%m")
    current = by_category(f"{cur}-01")
    avg_exp = None
    avg_income = None
    if months:
        summ = {m["month"]: m for m in monthly_summary(12)}
        exp = [summ[m]["expenses"] for m in months if m in summ]
        inc = [summ[m]["income"] for m in months if m in summ]
        avg_exp = round(statistics.mean(exp), 2) if exp else None
        avg_income = round(statistics.mean(inc), 2) if inc else None
    first, last = data_range()
    return {
        "accounts": accounts,
        "total_balance": round(sum(a["balance"] or 0 for a in accounts), 2),
        "current_month": cur,
        "current_month_expenses": round(sum(c["total"] for c in current), 2),
        "avg_monthly_expenses": avg_exp,
        "avg_monthly_income": avg_income,
        "reference_months": months,
        "data_from": first,
        "data_to": last,
        "transaction_count": (db.one("SELECT COUNT(*) AS n FROM transactions") or {"n": 0})["n"],
    }
