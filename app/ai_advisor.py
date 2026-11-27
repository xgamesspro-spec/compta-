"""Conseiller IA optionnel (Claude). Désactivé tant que ANTHROPIC_API_KEY n'est pas défini.

Confidentialité : seules des données AGRÉGÉES sont envoyées (totaux par catégorie, abonnements
détectés, principaux commerçants). Jamais d'IBAN, de nom, ni la liste brute des opérations.
"""
from __future__ import annotations

import json
import os
from datetime import date

from . import advisor, analytics, config

SYSTEM = (
    "Tu es un conseiller en budget personnel bienveillant et concret, pour un particulier en France. "
    "À partir du résumé chiffré de ses dépenses, propose un plan d'action personnalisé pour dépenser moins "
    "sans sacrifier ce qui compte pour lui. Réponds en français, en Markdown, avec : "
    "1) un diagnostic en 3 phrases maximum ; "
    "2) les 5 actions les plus rentables, chacune avec l'économie mensuelle estimée et comment la réaliser concrètement ; "
    "3) un budget mensuel cible par catégorie (tableau) ; "
    "4) une astuce de motivation. "
    "Reste réaliste, cite des chiffres tirés des données, ne donne pas de conseil d'investissement spécifique "
    "(produit nommé) et rappelle que ce ne sont que des pistes."
)


def enabled() -> bool:
    return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))


def build_summary() -> dict:
    months = analytics.complete_months(3) or [date.today().strftime("%Y-%m")]
    rule = advisor.insights()
    cats = analytics.by_category(f"{months[0]}-01", f"{months[-1]}-31")
    n = len(months)
    return {
        "periode": months,
        "revenus_moyens_mensuels": rule["avg_income"],
        "depenses_moyennes_mensuelles": rule["avg_expenses"],
        "depenses_par_categorie_par_mois": {c["category"]: round(c["total"] / n, 2) for c in cats},
        "abonnements_et_prelevements": [
            {"nom": r["merchant"], "categorie": r["category"], "cout_mensuel": r["monthly_cost"], "frequence": r["frequency"]}
            for r in analytics.recurring() if r["active"]
        ][:25],
        "principaux_commercants": [
            {"nom": m["merchant"], "categorie": m["category"], "total_periode": m["total"], "nb_achats": m["count"]}
            for m in analytics.top_merchants(f"{months[0]}-01", limit=15)
        ],
        "pistes_detectees": [i["title"] for i in rule["insights"]],
    }


def advise(question: str | None = None) -> dict:
    if not enabled():
        return {"enabled": False,
                "text": "Conseiller IA désactivé. Ajoutez ANTHROPIC_API_KEY dans le fichier .env pour l'activer."}
    import anthropic

    summary = build_summary()
    user = "Voici le résumé de mes finances :\n```json\n" + json.dumps(summary, ensure_ascii=False, indent=1) + "\n```"
    if question:
        user += f"\n\nMa question : {question}"
    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=config.ANTHROPIC_MODEL,
            max_tokens=16000,
            system=SYSTEM,
            output_config={"effort": "medium"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            messages=[{"role": "user", "content": user}],
        )
    except anthropic.AuthenticationError:
        return {"enabled": True, "error": "Clé API Anthropic invalide."}
    except anthropic.RateLimitError:
        return {"enabled": True, "error": "Trop de requêtes, réessayez dans une minute."}
    except anthropic.APIStatusError as e:
        return {"enabled": True, "error": f"Erreur de l'API ({e.status_code})."}
    except anthropic.APIConnectionError:
        return {"enabled": True, "error": "Impossible de joindre l'API (connexion internet ?)."}

    if response.stop_reason == "refusal":
        return {"enabled": True, "error": "La demande a été refusée par le modèle."}
    text = "".join(b.text for b in response.content if b.type == "text")
    return {"enabled": True, "text": text, "sent_summary": summary}
