"""Banque de démonstration : génère des données réalistes pour essayer l'application sans compte réel."""
from __future__ import annotations

import random
from datetime import date, timedelta

from .base import LinkStart, Provider, RemoteAccount


class DemoProvider(Provider):
    name = "demo"
    label = "Banque de démonstration"

    def configured(self) -> bool:
        return True

    def institutions(self, country: str) -> list[dict]:
        return [{"id": "DEMO", "name": "Banque Démo (données fictives)", "logo": None, "max_days": 180}]

    def start_link(self, institution_id: str, redirect_url: str, country: str) -> LinkStart:
        sep = "&" if "?" in redirect_url else "?"
        return LinkStart(url=f"{redirect_url}{sep}state=demo&code=demo", external_id="demo")

    def complete_link(self, external_id, meta, callback_params):
        return [
            RemoteAccount("demo-courant", "Compte courant", "FR7600000000000000000000001"),
            RemoteAccount("demo-livret", "Livret A", "FR7600000000000000000000002", kind="epargne"),
        ], meta

    def balance(self, account_id: str, meta: dict) -> float | None:
        return 1843.27 if account_id == "demo-courant" else 6250.00

    def transactions(self, account_id: str, meta: dict, date_from: str) -> list[dict]:
        if account_id == "demo-livret":
            start = date.fromisoformat(date_from)
            return [{"date": d.isoformat(), "amount": 150.0, "label": "VIR INTERNE DEPUIS COMPTE COURANT",
                     "external_id": f"liv-{d.isoformat()}"}
                    for d in _month_days(start, 5)]
        return generate_demo_transactions(date.fromisoformat(date_from))


def _months(start: date):
    d = date(start.year, start.month, 1)
    while d <= date.today():
        yield d
        d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)


def _month_days(start: date, day: int):
    d = date(start.year, start.month, 1)
    today = date.today()
    while d <= today:
        try:
            x = d.replace(day=day)
        except ValueError:
            x = d
        if start <= x <= today:
            yield x
        d = date(d.year + (d.month // 12), d.month % 12 + 1, 1)


def generate_demo_transactions(start: date, seed: int = 42) -> list[dict]:
    """Données stables : un même jour génère toujours les mêmes opérations (pas de doublons en resynchro)."""
    today = date.today()
    out: list[dict] = []
    per_day: dict[str, int] = {}

    def add(d: date, amount: float, label: str):
        n = per_day.get(d.isoformat(), 0)
        per_day[d.isoformat()] = n + 1
        out.append({"date": d.isoformat(), "amount": round(amount, 2), "label": label,
                    "external_id": f"demo-{d.isoformat()}-{n}"})

    fixed = [
        (1, 2450.00, "VIR SEPA SALAIRE ACME SAS"),
        (3, -780.00, "PRLV SEPA LOYER FONCIA"),
        (5, -150.00, "VIR INTERNE VERS LIVRET A"),
        (6, -17.99, "PRLV NETFLIX.COM"),
        (7, -11.12, "PRLV SPOTIFY P1A2B3"),
        (8, -11.99, "PRLV DISNEY PLUS"),
        (8, -6.99, "PRLV AMAZON PRIME FR"),
        (9, -39.99, "PRLV SFR MOBILE"),
        (9, -42.99, "PRLV BOUYGUES TELECOM BBOX"),
        (10, -79.00, "PRLV EDF CLIENTS PARTICULIERS"),
        (12, -34.50, "PRLV MAIF ASSURANCE HABITATION"),
        (12, -59.90, "PRLV ASSURANCE AUTO DIRECT ASSURANCE"),
        (14, -29.99, "PRLV BASIC FIT FRANCE"),
        (15, -86.40, "PRLV NAVIGO ANNUEL"),
        (20, -2.99, "PRLV APPLE.COM/BILL ICLOUD"),
        (28, -8.90, "COTISATION CARTE VISA PREMIER"),
    ]
    for d in _months(start):
        for day, amount, label in fixed:
            try:
                x = d.replace(day=day)
            except ValueError:
                continue
            if start <= x <= today:
                add(x, amount, label)

    courses = ["CB CARREFOUR MARKET", "CB LIDL", "CB MONOPRIX", "CB PICARD SURGELES", "CB FRANPRIX"]
    resto = ["CB UBER EATS", "CB DELIVEROO", "CB MCDONALDS", "CB STARBUCKS", "CB BOULANGERIE PAUL",
             "CB LE PETIT BISTROT", "CB SUSHI SHOP"]
    shopping = ["CB AMAZON MKTPLACE", "CB ZARA", "CB FNAC", "CB DECATHLON", "CB SEPHORA", "CB SHEIN"]
    loisirs = ["CB UGC CINE CITE", "CB STEAM GAMES", "CB FNAC SPECTACLES"]
    d = start
    while d <= today:
        rnd = random.Random(f"{seed}-{d.isoformat()}")
        wd = d.weekday()
        if rnd.random() < 0.35:
            add(d, -rnd.uniform(18, 95), rnd.choice(courses))
        if rnd.random() < (0.45 if wd >= 4 else 0.25):
            add(d, -rnd.uniform(6, 38), rnd.choice(resto))
        if rnd.random() < 0.55:
            add(d, -rnd.uniform(2.2, 5.5), "CB CAFE COLUMBUS")
        if rnd.random() < 0.12:
            add(d, -rnd.uniform(15, 120), rnd.choice(shopping))
        if rnd.random() < 0.06:
            add(d, -rnd.uniform(9, 45), rnd.choice(loisirs))
        if rnd.random() < 0.07:
            add(d, -rnd.uniform(45, 75), "CB TOTALENERGIES STATION")
        if rnd.random() < 0.05:
            add(d, -rnd.uniform(8, 25), "CB UBER TRIP")
        if rnd.random() < 0.04:
            add(d, -rnd.choice([20, 40, 50]), "RETRAIT DAB BNP")
        if rnd.random() < 0.03:
            add(d, -rnd.uniform(8, 30), "CB PHARMACIE DU CENTRE")
        if rnd.random() < 0.015:
            add(d, -8.00, "COMMISSION D INTERVENTION")
        d += timedelta(days=1)
    return out
