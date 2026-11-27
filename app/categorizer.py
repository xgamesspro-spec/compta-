"""Catégorisation automatique des transactions à partir des libellés bancaires français."""
from __future__ import annotations

import re
import unicodedata

CATEGORIES = [
    "Revenus", "Logement", "Courses", "Restaurants & livraison", "Transport", "Carburant",
    "Abonnements", "Téléphone & internet", "Énergie", "Assurances", "Santé", "Shopping",
    "Loisirs", "Voyages", "Frais bancaires", "Impôts & taxes", "Retraits", "Épargne & virements internes",
    "Enfants & éducation", "Animaux", "Dons", "Autre",
]

# Catégories considérées comme « essentielles » (besoins) dans la règle 50/30/20.
ESSENTIELS = {
    "Logement", "Courses", "Transport", "Carburant", "Téléphone & internet", "Énergie",
    "Assurances", "Santé", "Impôts & taxes", "Enfants & éducation", "Frais bancaires",
}
# Catégories exclues des dépenses (mouvements d'argent, pas de la consommation).
NON_DEPENSES = {"Revenus", "Épargne & virements internes"}

# Ordre important : la première règle qui correspond gagne.
_RULES: list[tuple[str, list[str]]] = [
    ("Frais bancaires", [
        "frais bancaire", "cotisation carte", "cotis carte", "agios", "commission d intervention",
        "commission intervention", "frais de tenue", "frais tenue de compte", "interets debiteurs",
        "frais rejet", "frais incident", "cotisation offre", "cotisation mensuelle", "frais paiement hors zone",
        "commission paiement", "frais retrait", "plan fee", "frais du forfait", "frais de forfait",
    ]),
    ("Épargne & virements internes", [
        "livret a", "ldds", "livret", "pel ", "assurance vie", "virement interne", "vir interne",
        "vers epargne", "epargne", "boursorama vie", "versement", "yomoni", "trade republic",
        "pocket", "coffre", "vault", "to savings", "vers coffre",
    ]),
    ("Impôts & taxes", [
        "dgfip", "impot", "taxe fonciere", "taxe habitation", "tresor public", "amende", "antai", "urssaf",
    ]),
    ("Abonnements", [
        "netflix", "spotify", "deezer", "disney", "amazon prime", "prime video", "canal+", "canal +",
        "apple.com/bill", "apple com bill", "itunes", "google play", "youtube premium", "youtube",
        "icloud", "dropbox", "adobe", "microsoft 365", "office 365", "chatgpt", "openai", "anthropic",
        "claude.ai", "crunchyroll", "paramount", "max.com", "hbo", "dazn", "bein", "molotov", "audible",
        "kindle unlimited", "playstation", "xbox", "nintendo", "twitch", "patreon", "onlyfans",
        "basic fit", "basic-fit", "fitness park", "keep cool", "on air", "salle de sport", "linkedin premium",
        "tinder", "bumble", "meetic",
    ]),
    ("Téléphone & internet", [
        "free mobile", "free telecom", "freebox", "orange", "sosh", "sfr", "red by sfr", "bouygues",
        "b&you", "bouygtel", "la poste mobile", "prixtel", "nrj mobile", "lebara", "lycamobile", "coriolis",
    ]),
    ("Énergie", [
        "edf", "engie", "total energies", "totalenergies electricite", "eni ", "ekwateur", "mint energie",
        "octopus", "vattenfall", "gaz de bordeaux", "veolia", "suez", "eau de paris", "saur",
    ]),
    ("Assurances", [
        "assurance", "axa", "maif", "macif", "matmut", "maaf", "gmf", "mma", "allianz", "groupama",
        "generali", "direct assurance", "luko", "lovys", "alan", "mutuelle", "harmonie", "mgen", "april",
    ]),
    ("Logement", [
        "loyer", "foncia", "nexity", "citya", "syndic", "credit immobilier", "pret immo", "echeance pret",
        "ikea", "leroy merlin", "castorama", "brico", "conforama", "but ", "maisons du monde",
    ]),
    ("Restaurants & livraison", [
        "uber eats", "ubereats", "deliveroo", "just eat", "frichti", "mcdonald", "mc donald", "mcdo",
        "burger king", "kfc", "quick", "subway", "domino", "pizza", "starbucks", "columbus", "paul ",
        "brioche doree", "restaurant", "resto", "brasserie", "bistrot", "bistro", "creperie", "pizzeria", "traiteur", "boulangerie", "cafe", "bar ", "sushi",
        "kebab", "five guys", "o tacos", "otacos", "pret a manger", "big fernand", "class croute",
        "zeste", "lydia restaurant", "too good to go",
    ]),
    ("Courses", [
        "carrefour", "leclerc", "auchan", "intermarche", "inter marche", "lidl", "aldi", "super u",
        "hyper u", "u express", "systeme u", "casino", "monoprix", "franprix", "picard", "netto",
        "match", "cora", "grand frais", "biocoop", "naturalia", "la vie claire", "g20", "spar", "vival",
        "leader price", "colruyt", "drive", "epicerie", "primeur", "marche ",
    ]),
    ("Carburant", [
        "total", "esso", "shell", "bp ", "avia", "station", "carburant", "essence", "dyneff",
    ]),
    ("Transport", [
        "sncf", "ouigo", "ratp", "navigo", "tcl", "rtm", "tisseo", "tbm", "transpole", "uber",
        "bolt", "heetch", "g7", "taxi", "blablacar", "flixbus", "lime", "dott", "velib", "peage",
        "vinci autoroutes", "sanef", "aprr", "asf ", "parking", "indigo", "effia", "saemes",
        "autoroute", "norauto", "feu vert", "midas", "speedy", "controle technique", "getaround",
    ]),
    ("Voyages", [
        "air france", "easyjet", "ryanair", "transavia", "vueling", "volotea", "booking", "airbnb",
        "expedia", "hotel", "ibis", "accor", "abritel", "trainline", "lastminute", "club med",
    ]),
    ("Santé", [
        "pharmacie", "pharma", "docteur", "dr ", "medecin", "doctolib", "dentiste", "kine", "opticien",
        "optique", "laboratoire", "hopital", "clinique", "cpam", "ameli",
    ]),
    ("Enfants & éducation", [
        "creche", "cantine", "ecole", "college", "lycee", "universite", "nounou", "pajemploi", "cours ",
        "toys", "jouet", "king jouet", "la grande recre", "vertbaudet", "cyrillus",
    ]),
    ("Animaux", ["veterinaire", "veto", "animalerie", "maxi zoo", "zooplus", "croquette"]),
    ("Dons", ["don ", "croix rouge", "restos du coeur", "unicef", "msf", "secours", "fondation", "helloasso"]),
    ("Shopping", [
        "amazon", "amzn", "cdiscount", "fnac", "darty", "boulanger", "zalando", "shein", "temu", "aliexpress",
        "vinted", "leboncoin", "decathlon", "zara", "h&m", "h & m", "kiabi", "primark", "uniqlo", "celio",
        "jules", "sephora", "nocibe", "yves rocher", "action", "gifi", "la foir fouille",
        "apple store", "rakuten", "wish", "veepee", "showroomprive", "galeries lafayette", "printemps",
    ]),
    ("Loisirs", [
        "cinema", "ugc", "pathe", "gaumont", "mk2", "fnac spectacle", "ticketmaster", "billetterie",
        "steam", "epic games", "concert", "musee", "parc", "bowling", "escape", "fdj", "pmu", "betclic",
        "winamax", "unibet", "parions sport", "spa ",
    ]),
    ("Retraits", ["retrait", "dab ", "distributeur", "withdrawal", "atm "]),
]

_NOISE = re.compile(
    r"\b(cb|carte|paiement|prlv|prelevement|sepa|vir|virement|achat|facture|fact|du|le|"
    r"\d{2}/\d{2}(/\d{2,4})?|\d{6,}|x+\d{3,}|ref\S*|n[o°]\s*\d+)\b",
    re.IGNORECASE,
)


def normalize(text: str) -> str:
    """Minuscules, sans accents, espaces compactés."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-z0-9&+./ ]", " ", text.lower())
    return " " + " ".join(text.split()) + " "


def clean_merchant(label: str) -> str:
    """Extrait un nom de commerçant lisible depuis un libellé bancaire brut."""
    txt = _NOISE.sub(" ", label)
    txt = re.sub(r"[*_#]+", " ", txt)
    txt = re.sub(r"\s+\d+[.,]\d{2}\s*(eur|€)?", " ", txt, flags=re.IGNORECASE)
    words = [w for w in txt.split() if not w.isdigit()]
    name = " ".join(words[:4]).strip(" -.,")
    return name.title() if name else label.strip()[:40]


def categorize(label: str, amount: float, user_rules: list[dict] | None = None) -> str:
    """Renvoie la catégorie la plus probable pour une transaction."""
    norm = normalize(label)
    for rule in user_rules or []:
        if normalize(rule["pattern"]).strip() in norm:
            return rule["category"]
    if amount > 0:
        for kw in ("livret", "epargne", "virement interne", "vir interne"):
            if kw in norm:
                return "Épargne & virements internes"
        return "Revenus"
    for category, keywords in _RULES:
        for kw in keywords:
            # les mots-clés avec espace final (« bar ») doivent être des mots entiers
            k = normalize(kw)
            if not kw.endswith(" "):
                k = k.rstrip()
            if k in norm:
                return category
    return "Autre"
