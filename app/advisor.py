"""Conseiller : repère où vous pourriez dépenser moins, avec une estimation chiffrée.

Toutes les estimations sont prudentes et basées sur vos propres moyennes mensuelles
(derniers mois complets). Ce sont des pistes, pas des conseils financiers réglementés.
"""
from __future__ import annotations

import calendar
import re
import statistics
from collections import defaultdict
from datetime import date

from . import analytics, db
from .categorizer import ESSENTIELS, NON_DEPENSES, normalize

STREAMING = ["netflix", "disney", "prime video", "amazon prime", "canal", "paramount", "max.com", "hbo",
             "crunchyroll", "dazn", "bein", "molotov", "apple tv", "youtube premium"]
MUSIQUE = ["spotify", "deezer", "apple music", "youtube music", "qobuz", "tidal", "amazon music"]
LIVRAISON = ["uber eats", "ubereats", "deliveroo", "just eat", "frichti"]


def _fmt(x: float) -> str:
    return f"{x:,.0f} €".replace(",", " ") if abs(x) >= 100 else f"{x:,.2f} €".replace(",", " ").replace(".", ",")


MOIS = ["janvier", "février", "mars", "avril", "mai", "juin", "juillet", "août", "septembre", "octobre", "novembre", "décembre"]


def _mois(key: str) -> str:
    y, m = key.split("-")
    return f"{MOIS[int(m) - 1]} {y}"


def _insight(kind: str, title: str, detail: str, saving: float = 0.0, priority: int = 2,
             category: str | None = None, actions: list[str] | None = None) -> dict:
    return {
        "type": kind,
        "title": title,
        "detail": detail,
        "monthly_saving": round(max(saving, 0), 2),
        "yearly_saving": round(max(saving, 0) * 12, 2),
        "priority": priority,  # 1 = fort impact, 3 = information
        "category": category,
        "actions": actions or [],
    }


def insight_key(i: dict) -> str:
    """Identifiant stable d'une piste (indépendant des montants qui varient d'un mois à l'autre)."""
    title = re.sub(r"[^a-z ]", " ", normalize(i["title"]))
    return i["type"] + ":" + "-".join(title.split())


def _has(text: str, words: list[str]) -> bool:
    n = normalize(text)
    return any(normalize(w).rstrip() in n for w in words)


def _period_txs(months: list[str]) -> list[dict]:
    if not months:
        return []
    return [t for t in analytics._txs(f"{months[0]}-01", f"{months[-1]}-31")]


def insights() -> dict:
    months = analytics.complete_months(3)
    nb = len(months)
    out: list[dict] = []
    if nb == 0:
        months_partial = [date.today().strftime("%Y-%m")]
        txs = _period_txs(months_partial)
        nb_eff = 1
    else:
        txs = _period_txs(months)
        nb_eff = nb

    def monthly(pred) -> float:
        return sum(-t["amount"] for t in txs if t["amount"] < 0 and pred(t)) / nb_eff

    cat_avg: dict[str, float] = defaultdict(float)
    for t in txs:
        if t["category"] not in NON_DEPENSES:
            cat_avg[t["category"]] -= t["amount"] / nb_eff
    income = sum(t["amount"] for t in txs if t["category"] == "Revenus") / nb_eff
    expenses = sum(v for v in cat_avg.values())

    # 1. Abonnements -----------------------------------------------------------
    rec = [r for r in analytics.recurring() if r["active"]]
    subs = [r for r in rec if r["category"] == "Abonnements"]
    if subs:
        total = sum(s["monthly_cost"] for s in subs)
        liste = ", ".join(f"{s['merchant']} ({_fmt(s['monthly_cost'])}/mois)" for s in subs[:8])
        subs_idx = len(out)
        out.append(_insight(
            "abonnements", f"{len(subs)} abonnements actifs : {_fmt(total)}/mois ({_fmt(total * 12)}/an)",
            f"Détectés : {liste}. Faites le tri : lequel avez-vous vraiment utilisé ce mois-ci ? "
            "Résilier un seul abonnement inutile est souvent l'économie la plus facile.",
            saving=total * 0.25, priority=1, category="Abonnements",
            actions=["Lister ceux utilisés moins d'une fois par semaine et les résilier",
                     "Passer en formule avec publicité ou partager un abonnement familial",
                     "Mettre un rappel avant chaque renouvellement annuel"]))
        streams = [s for s in subs if _has(s["label"] + " " + s["merchant"], STREAMING)]
        if len(streams) >= 2:
            cost = sum(s["monthly_cost"] for s in streams)
            keep = max(s["monthly_cost"] for s in streams)
            out.append(_insight(
                "streaming", f"{len(streams)} plateformes vidéo en même temps ({_fmt(cost)}/mois)",
                "Gardez-en une seule à la fois et alternez selon les séries que vous regardez : "
                "on peut se réabonner en un clic quand une nouvelle saison sort.",
                saving=cost - keep, priority=1, category="Abonnements",
                actions=["Conserver la plateforme la plus utilisée", "Résilier les autres, les reprendre un mois au besoin"]))
        music = [s for s in subs if _has(s["label"] + " " + s["merchant"], MUSIQUE)]
        if len(music) >= 2:
            cost = sum(s["monthly_cost"] for s in music)
            out.append(_insight(
                "musique", f"{len(music)} services de musique en double",
                "Un seul service de streaming musical suffit.", saving=cost - max(s["monthly_cost"] for s in music),
                priority=1, category="Abonnements"))
        # éviter de compter deux fois les économies déjà chiffrées sur la vidéo / musique
        already = sum(i["monthly_saving"] for i in out[subs_idx + 1:])
        general = max(total - already, 0) * 0.25
        out[subs_idx]["monthly_saving"] = round(general, 2)
        out[subs_idx]["yearly_saving"] = round(general * 12, 2)
        hikes = [s for s in subs if s["price_change"] > 0]
        for s in hikes[:3]:
            out.append(_insight(
                "hausse_prix", f"{s['merchant']} a augmenté de {_fmt(s['price_change'])}",
                f"Le prélèvement est passé à {_fmt(s['amount'])}. Vérifiez s'il existe une formule moins chère "
                "ou si l'abonnement vaut encore son prix.", priority=2, category="Abonnements"))

    # 2. Téléphone & internet -------------------------------------------------------
    telecom = [r for r in rec if r["category"] == "Téléphone & internet"]
    for t in telecom:
        n = normalize(t["label"] + " " + t["merchant"])
        is_box = any(k in n for k in ("box", "bbox", "freebox", "fibre", "internet", "livebox"))
        target = 25.0 if is_box else 10.0
        if t["monthly_cost"] > target + 8:
            out.append(_insight(
                "telecom", f"{'Box internet' if is_box else 'Forfait mobile'} {t['merchant']} : {_fmt(t['monthly_cost'])}/mois",
                (f"Des offres {'fibre' if is_box else 'mobile 100 Go+'} sans engagement existent autour de "
                 f"{_fmt(target)}/mois. Appelez le service résiliation de votre opérateur : il propose souvent une "
                 "remise pour vous garder, sinon changez (la portabilité du numéro est gratuite)."),
                saving=t["monthly_cost"] - target, priority=1, category="Téléphone & internet",
                actions=["Comparer les offres sans engagement", "Demander une baisse au service fidélisation"]))

    # 3. Frais bancaires -------------------------------------------------------------
    fees = monthly(lambda t: t["category"] == "Frais bancaires")
    if fees > 0.5:
        incidents = [t for t in txs if t["category"] == "Frais bancaires"
                     and _has(t["label"], ["commission d intervention", "agios", "interets debiteurs", "rejet", "incident"])]
        detail = (f"Vous payez en moyenne {_fmt(fees)}/mois de frais bancaires ({_fmt(fees * 12)}/an). "
                  "Les banques en ligne proposent compte et carte gratuits sous conditions, et le changement de banque "
                  "est pris en charge gratuitement par la nouvelle banque (mobilité bancaire).")
        if incidents:
            detail += (f" Dont {len(incidents)} frais d'incident/découvert sur la période : une petite réserve sur le compte "
                       "ou une alerte de solde bas les éviterait. Ces frais sont plafonnés par la loi et souvent "
                       "remboursés sur simple demande à votre conseiller.")
        out.append(_insight("frais_bancaires", f"Frais bancaires : {_fmt(fees * 12)}/an", detail,
                            saving=fees * 0.8, priority=1, category="Frais bancaires",
                            actions=["Demander le remboursement des commissions d'intervention",
                                     "Comparer avec une banque en ligne gratuite",
                                     "Activer une alerte SMS de solde bas"]))

    # 4. Livraison de repas & restaurants ---------------------------------------
    delivery = monthly(lambda t: _has(t["label"] + " " + (t["merchant"] or ""), LIVRAISON))
    if delivery > 30:
        out.append(_insight(
            "livraison", f"Livraison de repas : {_fmt(delivery)}/mois",
            "Un repas livré coûte en général 2 à 3 fois plus cher qu'à la maison (frais de livraison, de service, "
            "prix majorés). Diviser les commandes par deux et cuisiner en avance (batch cooking) le dimanche "
            "réduit fortement ce poste.", saving=delivery * 0.5, priority=1, category="Restaurants & livraison",
            actions=["Se fixer un nombre de commandes par mois", "Préparer 3-4 repas d'avance le week-end",
                     "Supprimer l'application du téléphone d'accueil"]))
    resto = cat_avg.get("Restaurants & livraison", 0) - delivery
    courses = cat_avg.get("Courses", 0)
    if resto > 150 and resto > 0.6 * max(courses, 1):
        out.append(_insight(
            "restaurants", f"Restaurants / cafés : {_fmt(resto)}/mois",
            f"C'est {round(100 * resto / max(courses, 1))} % de votre budget courses. Emporter son déjeuner 2 jours "
            "par semaine permet souvent d'économiser 60 à 100 € par mois.",
            saving=resto * 0.3, priority=2, category="Restaurants & livraison"))

    # 5. Petites dépenses répétées (« effet latte ») -----------------------------------
    small: dict[str, list[float]] = defaultdict(list)
    for t in txs:
        if t["amount"] < 0 and -t["amount"] <= 12 and t["category"] not in NON_DEPENSES | {"Abonnements", "Frais bancaires"}:
            small[t["merchant"] or t["label"]].append(-t["amount"])
    for merchant, amounts in sorted(small.items(), key=lambda kv: -sum(kv[1])):
        per_month = len(amounts) / nb_eff
        total = sum(amounts) / nb_eff
        if per_month >= 8 and total >= 25:
            out.append(_insight(
                "petites_depenses", f"{merchant} : {round(per_month)} achats/mois pour {_fmt(total)}",
                f"Panier moyen de {_fmt(statistics.mean(amounts))}, mais répété souvent cela fait {_fmt(total * 12)} par an. "
                "Réduire de moitié ces petits achats passe presque inaperçu au quotidien.",
                saving=total * 0.5, priority=2, category=None))
        if len([i for i in out if i["type"] == "petites_depenses"]) >= 3:
            break

    # 6. Catégories en hausse ---------------------------------------------------------
    if nb >= 2:
        last_m = months[-1]
        prev = months[:-1]
        per_cat: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
        for t in txs:
            if t["category"] not in NON_DEPENSES:
                per_cat[t["category"]][t["date"][:7]] -= t["amount"]
        for cat, vals in per_cat.items():
            last_v = vals.get(last_m, 0)
            prev_avg = sum(vals.get(m, 0) for m in prev) / len(prev)
            if prev_avg > 0 and last_v > prev_avg * 1.3 and last_v - prev_avg > 50:
                out.append(_insight(
                    "hausse", f"{cat} en hausse : +{_fmt(last_v - prev_avg)} le mois dernier",
                    f"{_fmt(last_v)} en {_mois(last_m)} contre {_fmt(prev_avg)} en moyenne avant. Dépense ponctuelle ou nouvelle habitude ?",
                    priority=2, category=cat))

    # 7. Budgets dépassés (mois en cours) -----------------------------------------------
    cur = date.today().strftime("%Y-%m")
    cur_spend = {c["category"]: c["total"] for c in analytics.by_category(f"{cur}-01")}
    day = date.today().day
    days_in = calendar.monthrange(date.today().year, date.today().month)[1]
    for b in db.rows("SELECT * FROM budgets"):
        spent = cur_spend.get(b["category"], 0)
        projected = spent / day * days_in if day > 3 else spent
        if spent > b["monthly_limit"]:
            out.append(_insight("budget", f"Budget {b['category']} dépassé",
                                f"{_fmt(spent)} dépensés pour un budget de {_fmt(b['monthly_limit'])}.",
                                priority=1, category=b["category"]))
        elif projected > b["monthly_limit"] * 1.05:
            out.append(_insight("budget", f"Budget {b['category']} : dépassement probable",
                                f"{_fmt(spent)} dépensés au {day} du mois ; à ce rythme : {_fmt(projected)} "
                                f"pour un budget de {_fmt(b['monthly_limit'])}.", priority=2, category=b["category"]))

    # 8. Règle 50/30/20 et taux d'épargne -------------------------------------------------
    if income > 0:
        needs = sum(v for c, v in cat_avg.items() if c in ESSENTIELS)
        wants = expenses - needs
        rate = 100 * (income - expenses) / income
        if wants > 0.30 * income:
            out.append(_insight(
                "50_30_20", f"Envies : {round(100 * wants / income)} % de vos revenus (repère : 30 %)",
                f"Règle 50/30/20 : 50 % besoins, 30 % envies, 20 % épargne. Vos dépenses non essentielles "
                f"représentent {_fmt(wants)}/mois. Revenir à 30 % libérerait {_fmt(wants - 0.3 * income)}/mois "
                "(objectif global, qui recoupe les pistes ci-dessus).",
                saving=0, priority=2))
        if rate < 10:
            out.append(_insight(
                "epargne", f"Taux d'épargne : {rate:.0f} %",
                "Programmez un virement automatique vers un livret le lendemain du salaire, même de 50 € : "
                "ce qui n'est pas sur le compte courant n'est pas dépensé. Visez 3 mois de dépenses en épargne de précaution.",
                priority=1 if rate < 0 else 2,
                actions=["Créer un virement permanent vers le Livret A / LDDS", "Commencer petit puis augmenter"]))
        elif rate >= 20:
            out.append(_insight("epargne_ok", f"Bravo : vous épargnez {rate:.0f} % de vos revenus",
                                "Au-delà de l'épargne de précaution, pensez à placer le surplus (assurance-vie, PEA…).",
                                priority=3))

    # 9. Énergie et assurances (renégociables) ----------------------------------------
    energy = cat_avg.get("Énergie", 0)
    if energy > 100:
        out.append(_insight(
            "energie", f"Énergie : {_fmt(energy)}/mois",
            "Comparez votre offre sur le comparateur officiel du médiateur de l'énergie (energie-info.fr) ; "
            "changer de fournisseur est gratuit et sans coupure. Baisser le chauffage de 1 °C réduit la facture d'environ 7 %.",
            saving=energy * 0.1, priority=2, category="Énergie"))
    insurance = cat_avg.get("Assurances", 0)
    if insurance > 60:
        out.append(_insight(
            "assurances", f"Assurances : {_fmt(insurance)}/mois",
            "Après un an de contrat, vous pouvez résilier à tout moment votre assurance auto, habitation et "
            "complémentaire santé (loi Hamon / résiliation infra-annuelle) : faites jouer la concurrence, "
            "le nouvel assureur s'occupe de la résiliation.", saving=insurance * 0.15, priority=2, category="Assurances"))

    # 10. Retraits d'espèces ------------------------------------------------------------
    cash = cat_avg.get("Retraits", 0)
    if cash > 150:
        out.append(_insight(
            "especes", f"Retraits d'espèces : {_fmt(cash)}/mois non suivis",
            "Les dépenses en liquide échappent à l'analyse. Payer par carte (ou noter ces dépenses) aide à voir où part l'argent.",
            priority=3, category="Retraits"))

    # 11. Doublons ---------------------------------------------------------------------
    seen: dict[tuple, int] = defaultdict(int)
    for t in txs:
        if t["amount"] < -5 and t["category"] == "Abonnements":
            seen[(t["merchant"], t["date"][:7], t["amount"])] += 1
    for (merchant, month, amount), n in seen.items():
        if n >= 2:
            out.append(_insight("doublon", f"Prélèvement en double ? {merchant} ({_mois(month)})",
                                f"{n} prélèvements de {_fmt(-amount)} le même mois. Vérifiez et demandez un remboursement si besoin.",
                                saving=0, priority=1, category="Abonnements"))

    adopted = db.get_setting("adopted", {})
    for i in out:
        i["key"] = insight_key(i)
        i["adopted"] = i["key"] in adopted
    out.sort(key=lambda i: (i["adopted"], i["priority"], -i["monthly_saving"]))
    total_saving = sum(i["monthly_saving"] for i in out if not i["adopted"])
    return {
        "reference_months": months,
        "avg_income": round(income, 2),
        "avg_expenses": round(expenses, 2),
        "potential_monthly_saving": round(total_saving, 2),
        "potential_yearly_saving": round(total_saving * 12, 2),
        "insights": out,
        "note": None if nb else "Moins d'un mois complet de données : les estimations porteront sur le mois en cours.",
    }


# --- Suivi des économies réalisées ------------------------------------------------------------
def adopt(key: str) -> dict:
    """Marque une piste comme « faite » : son économie mensuelle est comptée à partir d'aujourd'hui."""
    found = next((i for i in insights()["insights"] if i["key"] == key), None)
    if not found:
        raise KeyError(key)
    adopted = db.get_setting("adopted", {})
    adopted[key] = {"title": found["title"], "monthly_saving": found["monthly_saving"],
                    "since": date.today().isoformat(), "type": found["type"]}
    db.set_setting("adopted", adopted)
    return adopted[key]


def unadopt(key: str) -> None:
    adopted = db.get_setting("adopted", {})
    adopted.pop(key, None)
    db.set_setting("adopted", adopted)


def _months_between(since: str, today: date) -> float:
    d = date.fromisoformat(since)
    return max((today - d).days, 0) / 30.44


def savings() -> dict:
    """Tout ce qu'il faut pour l'écran « Mes économies » (pensé pour le téléphone)."""
    today = date.today()
    ins = insights()
    avg = ins["avg_expenses"] or None
    days_in = calendar.monthrange(today.year, today.month)[1]
    cur = today.strftime("%Y-%m")

    month_txs = analytics._txs(f"{cur}-01")
    spent = sum(-t["amount"] for t in month_txs if t["category"] not in NON_DEPENSES)
    income = sum(t["amount"] for t in month_txs if t["category"] == "Revenus")
    to_savings = sum(-t["amount"] for t in month_txs
                     if t["category"] == "Épargne & virements internes" and t["amount"] < 0)
    # Dépensé à la même date les mois précédents (le loyer du début de mois est ainsi bien pris en compte)
    expected = None
    ref = ins["reference_months"]
    if ref:
        totals = []
        for m in ref:
            y, mo = int(m[:4]), int(m[5:])
            last_day = min(today.day, calendar.monthrange(y, mo)[1])
            txs = analytics._txs(f"{m}-01", f"{m}-{last_day:02d}")
            totals.append(sum(-t["amount"] for t in txs if t["category"] not in NON_DEPENSES))
        expected = sum(totals) / len(totals)
    projected = (spent + (avg - expected)) if (avg is not None and expected is not None) else None

    adopted = db.get_setting("adopted", {})
    adopted_list = []
    for key, a in adopted.items():
        months = _months_between(a["since"], today)
        adopted_list.append({**a, "key": key, "months": round(months, 1),
                             "cumulated": round(a["monthly_saving"] * months, 2)})
    adopted_list.sort(key=lambda a: -a["monthly_saving"])

    history = analytics.monthly_summary(7)
    savings_accounts = db.rows("SELECT name, balance FROM accounts WHERE kind = 'epargne'")
    return {
        "today": today.isoformat(),
        "month": {
            "key": cur,
            "day": today.day,
            "days": days_in,
            "spent": round(spent, 2),
            "income": round(income, 2),
            "to_savings": round(to_savings, 2),
            "average": avg,
            "expected_by_today": round(expected, 2) if expected is not None else None,
            # > 0 : vous dépensez moins que d'habitude à cette date du mois
            "ahead": round(expected - spent, 2) if expected is not None else None,
            "projected": round(projected, 2) if projected is not None else None,
        },
        "potential_monthly": ins["potential_monthly_saving"],
        "potential_yearly": ins["potential_yearly_saving"],
        "adopted": adopted_list,
        "adopted_monthly": round(sum(a["monthly_saving"] for a in adopted_list), 2),
        "adopted_cumulated": round(sum(a["cumulated"] for a in adopted_list), 2),
        "savings_balance": round(sum(a["balance"] or 0 for a in savings_accounts), 2),
        "savings_accounts": savings_accounts,
        "history": [{"month": h["month"], "net": h["net"], "saved": h["saved"], "savings_rate": h["savings_rate"]}
                    for h in history],
        "insights": ins["insights"],
    }
