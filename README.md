# 💶 Compta — votre budget, vos comptes, vos économies

Application de gestion de budget personnelle qui **relie vos comptes bancaires par API (Open Banking DSP2)**, catégorise automatiquement vos dépenses et vous montre **concrètement où vous pourriez dépenser moins**, avec un montant d'économie estimé pour chaque piste.

Tout tourne sur votre ordinateur : vos données restent dans une base SQLite locale (`data/compta.db`).

## Ce que fait l'application

| | |
|---|---|
| 🏦 **Liaison bancaire** | Connexion sécurisée en lecture seule à la plupart des banques françaises et européennes via **Enable Banking** (gratuit pour vos propres comptes) ou **GoCardless**. Vous vous identifiez sur le site de votre banque ; l'application ne voit jamais vos identifiants. |
| 📄 **Import de relevés** | CSV, OFX, QIF exportés depuis n'importe quelle banque (formats français reconnus : `;`, virgule décimale, colonnes Débit/Crédit…). Les doublons sont ignorés. |
| 🏷️ **Catégorisation auto** | 22 catégories, plusieurs centaines de commerçants français reconnus (Carrefour, Uber Eats, Free, EDF, SNCF…). Vous corrigez une opération → une règle est créée pour les suivantes. |
| 📊 **Analyses** | Revenus/dépenses par mois, taux d'épargne, répartition par catégorie, évolution, principaux commerçants. |
| 🔁 **Abonnements** | Détection automatique des paiements récurrents (mensuels, annuels…), hausses de prix, prélèvements en double. |
| 💡 **Pistes d'économies** | Abonnements inutilisés, plateformes de streaming en double, forfait mobile/box trop cher, frais bancaires, livraison de repas, petites dépenses répétées (« effet latte »), assurances et énergie à renégocier, règle 50/30/20, taux d'épargne… chaque piste avec son économie estimée par mois et par an. |
| 🎯 **Budgets** | Plafonds par catégorie, alerte si vous êtes partis pour les dépasser, budgets suggérés à partir de vos moyennes. |
| 🤖 **Conseiller IA** *(optionnel)* | Plan d'action personnalisé rédigé par Claude. N'envoie qu'un **résumé chiffré** (totaux par catégorie, abonnements) — jamais vos IBAN ni la liste de vos opérations. |

## Démarrage rapide

Prérequis : [Python 3.10+](https://www.python.org/downloads/).

- **Windows** : double-cliquez sur `lancer.bat`
- **macOS / Linux** : `./lancer.sh`

Puis ouvrez <http://localhost:8000>. Cliquez sur **« Essayer avec des données de démo »** pour tout voir sans relier de compte.

<details><summary>Installation manuelle</summary>

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows : .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env               # puis complétez
python -m uvicorn app.main:app --port 8000
```
</details>

## 📱 Installer l'appli sur l'iPhone (écran d'accueil)

L'appli s'installe comme une vraie application : icône sur l'écran d'accueil, plein écran, barre d'onglets en bas, écran **Accueil** dédié à vos économies. Les données restent sur votre ordinateur, l'iPhone vient les consulter.

**Méthode recommandée (chiffrée, marche partout) : Tailscale**

1. Lancez Compta sur l'ordinateur (`lancer.bat` ou `./lancer.sh`), ouvrez <http://localhost:8000> et **créez votre mot de passe** (10 caractères minimum).
2. Installez [Tailscale](https://tailscale.com) (gratuit) sur l'ordinateur **et** sur l'iPhone, connectez-les au même compte.
3. Sur l'ordinateur, dans un terminal : `tailscale serve --bg 8000`. Tailscale affiche une adresse du type `https://mon-pc.xxxx.ts.net`.
4. Sur l'iPhone, ouvrez cette adresse dans **Safari**, connectez-vous, puis **Partager** (carré avec flèche) → **« Sur l'écran d'accueil »** → **Ajouter**.

Avec Tailscale, la connexion est **chiffrée (HTTPS)** et l'appli n'est visible **que de vos appareils**, chez vous comme en 4G. Hors connexion, l'appli affiche les dernières données consultées.

**Méthode simple (Wi-Fi de la maison uniquement, non chiffrée)**

Lancez `lancer-iphone.bat` (Windows) ou `./lancer.sh iphone` (macOS / Linux) : l'adresse à ouvrir dans Safari s'affiche (ex. `http://192.168.1.20:8000`). ⚠️ Sur ce mode, les échanges circulent en clair sur le Wi-Fi : à réserver à un réseau domestique de confiance.

**Bon à savoir**
- L'ordinateur doit être allumé avec l'appli lancée.
- Faites la **liaison des banques depuis l'ordinateur** (le retour de la banque se fait vers `localhost`).
- Les banques sont synchronisées automatiquement toutes les 6 h tant que l'appli tourne (`COMPTA_SYNCHRO_AUTO_HEURES`).

### L'écran Accueil : voir ses économies

- **Dépensé ce mois-ci** comparé à ce que vous dépensez d'habitude **à la même date** (« 👏 45 € de moins que d'habitude au 15 novembre »), et estimation de fin de mois.
- **✅ Économies réalisées** : dans l'onglet Économies, touchez **« C'est fait »** sur une piste que vous appliquez (abonnement résilié, forfait changé…). L'économie est ajoutée à votre suivi avec le **cumul gagné depuis**.
- **💡 Encore possible** : ce qu'il reste à gagner avec les autres pistes.
- **🐷 Mon épargne** : solde des livrets, versements du mois, ce qu'il reste chaque mois.

## Mes banques : Crédit Mutuel, BoursoBank, Revolut

Onglet **Comptes** → **Mes banques** : un bouton par banque.

| Banque | Liaison automatique (API) | Import de fichier (secours) |
|---|---|---|
| **Crédit Mutuel** (et CIC) | Toutes les fédérations régionales sont proposées : choisissez la vôtre | Comptes → Télécharger → CSV : format reconnu |
| **BoursoBank** | Recherchée sous « BoursoBank » / « Boursorama » | Mes comptes → Exporter les opérations → CSV : format reconnu (commerçant fourni par Bourso utilisé) |
| **Revolut** | Recherchée en France puis dans le pays de votre IBAN (LT…) | Appli → Relevé → Excel/CSV : format reconnu (opérations annulées ignorées, frais Revolut comptés, rechargements traités comme virements internes) |

La liaison automatique passe par Enable Banking (voir ci-dessous) : configurez-le une fois, puis un clic suffit pour chaque banque.

## Relier vos comptes bancaires

### Option 1 — Enable Banking (recommandé, gratuit)

Enable Banking permet à un particulier d'accéder gratuitement à **ses propres comptes** (mode « restricted », usage personnel).

1. Créez un compte sur <https://enablebanking.com/cp/> et ajoutez une **application** en environnement *Production*.
2. Choisissez l'option qui génère la clé privée : un fichier `.pem` est téléchargé. Placez-le dans `data/enablebanking.pem`.
3. Dans les **URL de redirection** de l'application, ajoutez : `http://localhost:8000/callback/enablebanking`
   *(si le panneau exige une adresse https, mettez celle que vous voulez, par ex. `https://localhost:8000/callback/enablebanking`, et reportez-la dans `ENABLEBANKING_REDIRECT_URL` ; après la banque, copiez l'adresse de la page affichée et collez-la dans « La banque m'a renvoyé vers une page qui ne s'affiche pas », onglet Comptes).*
4. Pour activer l'application, Enable Banking vous demande de **lier vos comptes** depuis le panneau : faites-le pour chaque banque.
5. Dans `.env` :
   ```
   ENABLEBANKING_APP_ID=<identifiant de l'application>
   ENABLEBANKING_KEY_PATH=data/enablebanking.pem
   ```
6. Relancez l'application → onglet **Comptes** → choisissez votre banque → identifiez-vous.

L'accès est valable 90 jours (règle DSP2), puis il faut renouveler la liaison (même procédure).

### Option 2 — GoCardless Bank Account Data

GoCardless (ex-Nordigen) n'accepte plus de nouvelles inscriptions, mais si vous avez déjà des identifiants, renseignez `GOCARDLESS_SECRET_ID` et `GOCARDLESS_SECRET_KEY` dans `.env`.

### Option 3 — Import de fichiers

Depuis l'espace client de votre banque, exportez vos opérations (CSV, OFX ou QIF) puis importez-les dans l'onglet **Comptes**. Vous pouvez réimporter des périodes qui se chevauchent : les doublons sont ignorés.

## Conseiller IA (optionnel)

Ajoutez une clé API Anthropic dans `.env` :
```
ANTHROPIC_API_KEY=sk-ant-...
```
Un bouton « Obtenir un plan d'action » apparaît dans l'onglet **Économies**. Chaque demande est facturée par Anthropic (quelques centimes).

## 🔐 Sécurité

Onglet **Sécurité** (lien en bas de chaque page) : alertes, double authentification, appareils connectés, changement de mot de passe, journal.

| Protection | Détail |
|---|---|
| **Mot de passe obligatoire** | Créé au premier lancement, **uniquement depuis l'ordinateur** (un iPhone ou un autre appareil du réseau ne peut pas le définir à votre place). Stocké **haché** (scrypt), jamais en clair. 10 caractères minimum, mots de passe trop simples refusés. |
| **Double authentification** | Code à 6 chiffres généré par l'iPhone (app Mots de passe / Trousseau iCloud, Google Authenticator…). Un code déjà utilisé est refusé. Quand elle est active, l'accès par mot de passe seul (scripts) est coupé. |
| **Anti force brute** | 5 essais ratés en 15 min → blocage 15 min ; 10 en 1 h → blocage 1 h ; plafond global contre les attaques venant de nombreuses adresses. |
| **Appareils révocables** | Chaque appareil a sa propre session (jeton aléatoire, seul son hash est stocké), qui expire après 90 jours sans utilisation. iPhone perdu ou volé → **Déconnecter** depuis l'ordinateur. Changer le mot de passe déconnecte tous les autres appareils. La déconnexion efface aussi les données gardées hors connexion sur l'appareil. |
| **Journal de sécurité** | Connexions, échecs, blocages, changements, avec adresse et type d'appareil. |
| **Protection du navigateur** | Contrôle de l'adresse du site (bloque le « DNS rebinding » : un site piégé ne peut pas lire vos données sur `localhost`), refus des actions venant d'un autre site (CSRF), cookie `HttpOnly` + `SameSite` (+ `Secure` en HTTPS), en-têtes CSP, anti-iframe, HSTS en HTTPS. |
| **Fichiers** | Base de données, clé bancaire `.pem` et `.env` rendus lisibles par vous seul (macOS / Linux). Exclus de Git. |
| **Divers** | Liaison bancaire en lecture seule ; lien de retour de la banque à usage unique (1 h) ; import limité à 10 Mo ; documentation `/docs` de l'API désactivée par défaut. |

**À faire de votre côté**
1. Activez la **double authentification** (onglet Sécurité).
2. Utilisez **Tailscale** pour l'iPhone plutôt que le mode Wi-Fi en clair. **N'ouvrez jamais le port 8000 sur votre box Internet.**
3. Activez le **chiffrement du disque** de l'ordinateur (BitLocker sur Windows, FileVault sur Mac) : la base de données n'est pas chiffrée par l'appli elle-même.
4. Sauvegardez le dossier `data/` sur un support chiffré.
5. Mot de passe oublié : arrêtez l'appli, supprimez la clé `auth` de la base (`sqlite3 data/compta.db "DELETE FROM settings WHERE key='auth'; DELETE FROM sessions;"`), relancez et recréez-le depuis l'ordinateur.

Les pistes d'économies sont des estimations indicatives, pas des conseils financiers réglementés.

## API REST

L'interface s'appuie sur une API que vous pouvez utiliser depuis vos propres scripts (documentation interactive sur `/docs` en ajoutant `COMPTA_DOCS_API=1` dans `.env`). Depuis un script : `curl -u moi:motdepasse http://localhost:8000/api/overview` (désactivé si la double authentification est active).

| Méthode | Route | Rôle |
|---|---|---|
| GET | `/api/institutions?provider=enablebanking&country=FR` | Liste des banques |
| POST | `/api/link` | Démarre une liaison bancaire (renvoie l'URL de la banque) |
| POST | `/api/sync` | Synchronise toutes les connexions |
| POST | `/api/import` | Importe un fichier CSV/OFX/QIF |
| GET | `/api/transactions` | Opérations (filtres `q`, `category`, `month`, `account_id`…) |
| PATCH | `/api/transactions/{id}` | Change la catégorie (option : créer une règle) |
| GET | `/api/overview`, `/api/monthly`, `/api/breakdown` | Synthèses |
| GET | `/api/recurring` | Abonnements et prélèvements détectés |
| GET | `/api/insights` | Pistes d'économies chiffrées |
| GET | `/api/savings` | Écran Accueil : mois en cours, économies réalisées et possibles, épargne |
| POST / DELETE | `/api/savings/adopted` | Marquer une piste comme appliquée / l'annuler |
| GET | `/api/banks`, `/api/banks/{id}/institutions` | Connecteurs Crédit Mutuel, BoursoBank, Revolut |
| GET/PUT | `/api/budgets` | Budgets mensuels |
| POST | `/api/ai/advice` | Plan d'action IA |
| GET | `/api/export.csv` | Export de toutes les opérations |

## Structure

```
app/
  main.py            serveur web + API REST
  db.py              base SQLite locale
  categorizer.py     catégorisation des libellés bancaires
  analytics.py       synthèses, détection des abonnements
  advisor.py         moteur de pistes d'économies
  ai_advisor.py      conseiller IA (optionnel)
  security.py        mot de passe, sessions, double authentification, protections
  sync.py            liaison et synchronisation des banques
  banks.py           connecteurs Crédit Mutuel, BoursoBank, Revolut
  providers/         connecteurs : enablebanking, gocardless, demo
  importers/files.py import CSV / OFX / QIF
static/              interface web + appli iPhone (manifeste, icônes, service worker)
tests/               tests automatiques (pytest)
```

Lancer les tests : `python -m pytest`
