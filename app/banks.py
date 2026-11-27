"""Connecteurs prêts à l'emploi pour vos banques : Crédit Mutuel, BoursoBank, Revolut.

Chaque banque est reliée par l'API Open Banking (via Enable Banking ou GoCardless) :
on retrouve automatiquement la bonne entrée dans la liste des banques du fournisseur.
En secours, l'import du fichier CSV exporté depuis l'appli de la banque est reconnu automatiquement.
"""
from __future__ import annotations

from .categorizer import normalize

BANKS: dict[str, dict] = {
    "credit_mutuel": {
        "id": "credit_mutuel",
        "name": "Crédit Mutuel",
        "emoji": "🔵",
        "country": "FR",
        # Le Crédit Mutuel est découpé en fédérations régionales : on les propose toutes.
        "patterns": ["credit mutuel", "cic"],
        "exclude": [],
        "csv_help": "Site ou appli Crédit Mutuel → Comptes → sélectionnez le compte → « Télécharger » → format CSV.",
        "note": "Choisissez votre fédération régionale (ex. : Centre Est Europe, Île-de-France, Arkéa pour Bretagne / Sud-Ouest / Massif Central).",
    },
    "boursobank": {
        "id": "boursobank",
        "name": "BoursoBank",
        "emoji": "🟣",
        "country": "FR",
        "patterns": ["boursobank", "boursorama"],
        "exclude": [],
        "csv_help": "Site BoursoBank → Mes comptes → compte courant → « Exporter les opérations » → CSV.",
        "note": "",
    },
    "revolut": {
        "id": "revolut",
        "name": "Revolut",
        "emoji": "⚫",
        "country": "FR",
        "patterns": ["revolut"],
        "exclude": ["business"],
        "csv_help": "Appli Revolut → compte → « … » → Relevé → Excel/CSV → choisissez la période → partager le fichier.",
        "note": "Si Revolut n'apparaît pas en France, essayez le pays de votre IBAN (LT pour un IBAN LT…).",
    },
}

# Pays où chercher en secours si la banque n'est pas trouvée dans le pays choisi.
_FALLBACK_COUNTRIES = {"revolut": ["FR", "LT", "IE", "GB"]}


def presets() -> list[dict]:
    return list(BANKS.values())


def match(bank_id: str, institutions: list[dict]) -> list[dict]:
    bank = BANKS[bank_id]
    out = []
    for inst in institutions:
        n = normalize(inst["name"])
        if any(f" {normalize(p).strip()}" in n for p in bank["patterns"]):
            if any(normalize(e).strip() in n for e in bank["exclude"]):
                continue
            out.append(inst)
    return out


def find_institutions(bank_id: str, provider, country: str | None = None) -> dict:
    """Cherche la banque chez le fournisseur ; renvoie {country, institutions}."""
    if bank_id not in BANKS:
        raise KeyError(bank_id)
    countries = [country or BANKS[bank_id]["country"]]
    countries += [c for c in _FALLBACK_COUNTRIES.get(bank_id, []) if c not in countries]
    for c in countries:
        found = match(bank_id, provider.institutions(c))
        if found:
            return {"country": c, "institutions": found}
    return {"country": countries[0], "institutions": []}
