from app import db
from app.categorizer import categorize, clean_merchant
from app.importers.files import parse_amount, parse_file


def test_categorize_common_french_labels():
    assert categorize("PRLV SEPA NETFLIX.COM", -17.99) == "Abonnements"
    assert categorize("CB CARREFOUR MARKET 12/03", -54.2) == "Courses"
    assert categorize("CB UBER EATS PARIS", -23) == "Restaurants & livraison"
    assert categorize("CB UBER TRIP", -12) == "Transport"
    assert categorize("COMMISSION D'INTERVENTION", -8) == "Frais bancaires"
    assert categorize("PRLV FREE MOBILE", -19.99) == "Téléphone & internet"
    assert categorize("VIR SEPA SALAIRE ACME", 2400) == "Revenus"
    assert categorize("VIR INTERNE VERS LIVRET A", -150) == "Épargne & virements internes"
    assert categorize("CB TOTALENERGIES STATION", -60) == "Carburant"
    assert categorize("CB SPAR CITY", -12) == "Courses"
    assert categorize("TRUC INCONNU", -5) == "Autre"


def test_user_rules_take_priority():
    rules = [{"pattern": "boulangerie martin", "category": "Courses"}]
    assert categorize("CB BOULANGERIE MARTIN 01/02", -3.2, rules) == "Courses"


def test_clean_merchant():
    assert clean_merchant("CB CARREFOUR MARKET 12/03 CARTE X1234") == "Carrefour Market"
    assert clean_merchant("PRLV SEPA NETFLIX.COM") == "Netflix.Com"


def test_parse_amount_formats():
    assert parse_amount("-1 234,56") == -1234.56
    assert parse_amount("1.234,56") == 1234.56
    assert parse_amount("1,234.56") == 1234.56
    assert parse_amount("(12.00)") == -12.0
    assert parse_amount("12,50 €") == 12.5
    assert parse_amount("") is None


def test_parse_csv_french_bank_with_preamble_and_debit_credit():
    csv_data = (
        "Compte courant n° 123456;;;\n"
        "Solde au 31/10/2026;1 234,00;;\n"
        "\n"
        "Date opération;Libellé;Débit euros;Crédit euros\n"
        "02/10/2026;CB CARREFOUR MARKET;54,20;\n"
        "03/10/2026;VIR SEPA SALAIRE;;2 450,00\n"
        "05/10/2026;PRLV NETFLIX.COM;17,99;\n"
    ).encode("cp1252")
    txs = parse_file("releve.csv", csv_data)
    assert [(t["date"], t["amount"]) for t in txs] == [
        ("2026-10-02", -54.2), ("2026-10-03", 2450.0), ("2026-10-05", -17.99)]
    assert txs[1]["label"] == "VIR SEPA SALAIRE"


def test_parse_csv_single_amount_column_comma_separated():
    data = b"Date,Description,Amount\n2026-10-01,Coffee shop,-3.50\n2026-10-02,Refund,10.00\n"
    txs = parse_file("x.csv", data)
    assert [t["amount"] for t in txs] == [-3.5, 10.0]


def test_parse_ofx():
    ofx = b"""OFXHEADER:100
<OFX><BANKMSGSRSV1><STMTTRNRS><STMTRS><BANKTRANLIST>
<STMTTRN><TRNTYPE>DEBIT<DTPOSTED>20261012<TRNAMT>-42.50<FITID>A1<NAME>CB LIDL<MEMO>LIDL 1234
<STMTTRN><TRNTYPE>CREDIT<DTPOSTED>20261015120000<TRNAMT>100,00<FITID>A2<NAME>VIR RECU
</BANKTRANLIST></STMTRS></STMTTRNRS></BANKMSGSRSV1></OFX>"""
    txs = parse_file("x.ofx", ofx)
    assert len(txs) == 2
    assert txs[0]["amount"] == -42.5 and txs[0]["date"] == "2026-10-12" and txs[0]["external_id"] == "A1"
    assert txs[1]["amount"] == 100.0


def test_parse_qif():
    qif = b"!Type:Bank\nD10/01/2026\nT-12.30\nPCB FNAC\n^\nD11/01/2026\nT500\nPVIR\n^\n"
    txs = parse_file("x.qif", qif)
    assert [(t["date"], t["amount"]) for t in txs] == [("2026-01-10", -12.3), ("2026-01-11", 500.0)]


def test_insert_deduplicates_but_keeps_identical_same_day_purchases():
    acc = db.execute("INSERT INTO accounts(name) VALUES ('Test')")
    txs = [{"date": "2026-10-01", "amount": -3.0, "label": "CB CAFE"},
           {"date": "2026-10-01", "amount": -3.0, "label": "CB CAFE"}]
    assert db.insert_transactions(acc, txs) == 2
    # Ré-import du même relevé : aucun doublon
    assert db.insert_transactions(acc, txs) == 0
    assert db.one("SELECT COUNT(*) n FROM transactions")["n"] == 2
