"""Connecteurs Crédit Mutuel / BoursoBank / Revolut, appli iPhone et suivi des économies."""
from app import banks
from app.importers.files import detect_bank, parse_file
from app.providers.base import Provider


BOURSO_CSV = (
    "dateOp;dateVal;label;category;categoryParent;supplierFound;amount;comment;accountNum;accountLabel;accountbalance\n"
    '2026-10-02;2026-10-02;"CARTE 01/10/26 UBER EATS CB*1234";"Restauration rapide";"Restaurants";"uber eats";"-23,90";"";'
    '"00012345";"BoursoBank";"1 234,56"\n'
    '2026-10-01;2026-10-01;"VIR SEPA SALAIRE ACME";"Salaires";"Revenus";"";"2 450,00";"";"00012345";"BoursoBank";"1 258,46"\n'
).encode("utf-8")

REVOLUT_CSV = (
    "Type,Product,Started Date,Completed Date,Description,Amount,Fee,Currency,State,Balance\n"
    "CARD_PAYMENT,Current,2026-10-03 12:01:02,2026-10-04 09:00:00,Netflix,-13.49,0.00,EUR,COMPLETED,100.00\n"
    "TOPUP,Current,2026-10-02 08:00:00,2026-10-02 08:00:01,Top-Up by *1234,200.00,0.00,EUR,COMPLETED,113.49\n"
    "CARD_PAYMENT,Current,2026-10-05 10:00:00,,Amazon,-30.00,0.00,EUR,REVERTED,113.49\n"
    "ATM,Current,2026-10-06 10:00:00,2026-10-06 10:00:00,Cash at ATM,-50.00,-1.00,EUR,COMPLETED,62.49\n"
    "CARD_PAYMENT,Current,2026-10-07 10:00:00,,Carrefour,-20.00,0.00,EUR,PENDING,42.49\n"
).encode("utf-8")

CM_CSV = (
    "Date;Date de valeur;Débit;Crédit;Libellé;Solde\n"
    "02/10/2026;02/10/2026;-54,20;;PAIEMENT CB 0110 CARREFOUR MARKET;1200,00\n"
    "01/10/2026;01/10/2026;;2450,00;VIR SALAIRE ACME;1254,20\n"
).encode("cp1252")


def test_boursobank_csv():
    assert detect_bank(BOURSO_CSV.decode()) == "BoursoBank"
    txs = parse_file("export.csv", BOURSO_CSV)
    assert [(t["date"], t["amount"]) for t in txs] == [("2026-10-02", -23.9), ("2026-10-01", 2450.0)]
    assert txs[0]["merchant"] == "Uber Eats"


def test_revolut_csv():
    assert detect_bank(REVOLUT_CSV.decode()) == "Revolut"
    txs = parse_file("account-statement.csv", REVOLUT_CSV)
    by_label = {t["label"]: t for t in txs}
    assert "Amazon" not in by_label  # opération annulée ignorée
    assert by_label["Netflix"]["amount"] == -13.49 and by_label["Netflix"]["date"] == "2026-10-04"
    assert by_label["Cash at ATM"]["amount"] == -51.0  # frais Revolut inclus
    assert by_label["Carrefour"]["pending"] is True
    assert by_label["VIR INTERNE Top-Up by *1234"]["amount"] == 200.0


def test_credit_mutuel_csv():
    assert detect_bank(CM_CSV.decode("cp1252")) == "Crédit Mutuel"
    txs = parse_file("CM.csv", CM_CSV)
    assert [(t["date"], t["amount"]) for t in txs] == [("2026-10-02", -54.2), ("2026-10-01", 2450.0)]


def test_import_names_account_after_bank(client):
    r = client.post("/api/import", files={"file": ("account-statement.csv", REVOLUT_CSV, "text/csv")}).json()
    assert r["bank"] == "Revolut" and r["added"] == 4
    assert client.get("/api/accounts").json()[0]["name"] == "Revolut (import)"
    from app import db
    cats = {t["label"]: t["category"] for t in db.rows("SELECT label, category FROM transactions")}
    assert cats["VIR INTERNE Top-Up by *1234"] == "Épargne & virements internes"
    assert cats["Netflix"] == "Abonnements"


class FakeProvider(Provider):
    name = "fake"

    def configured(self):
        return True

    def institutions(self, country):
        lists = {
            "FR": ["BNP Paribas", "Crédit Mutuel Centre Est Europe", "Crédit Mutuel Île-de-France", "CIC",
                   "Crédit Agricole", "BoursoBank", "Revolut Business"],
            "LT": ["Revolut", "Swedbank"],
        }
        return [{"id": n, "name": n, "logo": None} for n in lists.get(country, [])]


def test_bank_presets_find_institutions():
    p = FakeProvider()
    cm = banks.find_institutions("credit_mutuel", p)
    assert [i["name"] for i in cm["institutions"]] == ["Crédit Mutuel Centre Est Europe", "Crédit Mutuel Île-de-France", "CIC"]
    assert [i["name"] for i in banks.find_institutions("boursobank", p)["institutions"]] == ["BoursoBank"]
    rev = banks.find_institutions("revolut", p)  # pas en FR (hors Business) → trouvé en LT
    assert rev["country"] == "LT" and [i["name"] for i in rev["institutions"]] == ["Revolut"]


def test_bank_preset_endpoint_without_provider(client):
    assert {b["id"] for b in client.get("/api/banks").json()} == {"credit_mutuel", "boursobank", "revolut"}
    r = client.get("/api/banks/boursobank/institutions")
    assert r.status_code == 400 and "Enable Banking" in r.json()["detail"]


def test_savings_tracking(client):
    client.post("/api/demo")
    s = client.get("/api/savings").json()
    assert s["potential_monthly"] > 0 and s["savings_balance"] == 6250.0
    assert s["month"]["average"] and s["month"]["expected_by_today"] is not None
    first = next(i for i in s["insights"] if i["monthly_saving"] > 0)
    assert client.post("/api/savings/adopted", json={"key": first["key"]}).status_code == 200
    s2 = client.get("/api/savings").json()
    assert s2["adopted_monthly"] == first["monthly_saving"]
    assert round(s2["potential_monthly"] + first["monthly_saving"], 2) == round(s["potential_monthly"], 2)
    assert next(i for i in s2["insights"] if i["key"] == first["key"])["adopted"] is True
    client.delete(f"/api/savings/adopted/{first['key']}")
    assert client.get("/api/savings").json()["adopted"] == []
    assert client.post("/api/savings/adopted", json={"key": "inconnu"}).status_code == 404


def test_iphone_login_flow(client, monkeypatch):
    monkeypatch.setenv("COMPTA_MOT_DE_PASSE", "secret")
    # les fichiers de l'appli (icône, manifeste) restent accessibles pour l'écran d'accueil
    assert client.get("/manifest.webmanifest").json()["display"] == "standalone"
    assert client.get("/sw.js").status_code == 200
    assert client.get("/static/icons/apple-touch-icon.png").status_code == 200
    # les données non
    assert client.get("/api/overview").status_code == 401
    r = client.get("/", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/connexion"
    assert client.post("/connexion", data={"password": "faux"}, follow_redirects=False).status_code == 401
    r = client.post("/connexion", data={"password": "secret"}, follow_redirects=False)
    assert r.status_code == 303 and "compta_session" in r.cookies
    assert client.get("/api/overview").status_code == 200  # le cookie est gardé par le client
    client.get("/deconnexion")
    client.cookies.clear()
    assert client.get("/api/overview").status_code == 401
