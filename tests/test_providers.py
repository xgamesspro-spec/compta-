"""Tests des connecteurs bancaires avec des réponses d'API simulées (aucun appel réseau)."""
import json

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from app import db, sync
from app.providers import registry
from app.providers.enablebanking import EnableBankingProvider
from app.providers.gocardless import GoCardlessProvider


@pytest.fixture
def pem(tmp_path):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / "eb.pem"
    path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                       serialization.NoEncryption()))
    return path, key.public_key()


def test_enablebanking_full_flow(pem):
    key_path, public_key = pem
    calls = []

    def handler(request: httpx.Request):
        token = request.headers["Authorization"].removeprefix("Bearer ")
        claims = jwt.decode(token, public_key, algorithms=["RS256"], audience="api.enablebanking.com")
        assert claims["iss"] == "enablebanking.com"
        assert jwt.get_unverified_header(token)["kid"] == "app-123"
        calls.append((request.method, request.url.path))
        p = request.url.path
        if p == "/aspsps":
            return httpx.Response(200, json={"aspsps": [{"name": "BNP Paribas", "country": "FR", "logo": "x", "psu_types": ["personal"]}]})
        if p == "/auth":
            body = json.loads(request.content)
            assert body["aspsp"] == {"name": "BNP Paribas", "country": "FR"}
            assert body["psu_type"] == "personal"
            return httpx.Response(200, json={"url": "https://bank.example/auth", "authorization_id": "auth-1"})
        if p == "/sessions":
            assert json.loads(request.content) == {"code": "the-code"}
            return httpx.Response(200, json={"session_id": "sess-1", "accounts": [
                {"uid": "acc-1", "account_id": {"iban": "FR761234"}, "name": "Compte chèque", "currency": "EUR"}]})
        if p == "/accounts/acc-1/balances":
            return httpx.Response(200, json={"balances": [
                {"balance_amount": {"amount": "99.00", "currency": "EUR"}, "balance_type": "ITAV"},
                {"balance_amount": {"amount": "120.50", "currency": "EUR"}, "balance_type": "CLBD"}]})
        if p == "/accounts/acc-1/transactions":
            if "continuation_key" not in request.url.params:
                return httpx.Response(200, json={"continuation_key": "page2", "transactions": [
                    {"entry_reference": "e1", "transaction_amount": {"amount": "17.99", "currency": "EUR"},
                     "credit_debit_indicator": "DBIT", "booking_date": "2026-10-06", "status": "BOOK",
                     "remittance_information": ["PRLV NETFLIX.COM"], "creditor": {"name": "NETFLIX"}}]})
            return httpx.Response(200, json={"transactions": [
                {"entry_reference": "e2", "transaction_amount": {"amount": "2450", "currency": "EUR"},
                 "credit_debit_indicator": "CRDT", "booking_date": "2026-10-01", "status": "BOOK",
                 "remittance_information": ["SALAIRE OCTOBRE"], "debtor": {"name": "ACME"}}]})
        return httpx.Response(404, json={"error": p})

    provider = EnableBankingProvider("app-123", str(key_path), client=httpx.Client(transport=httpx.MockTransport(handler)))
    registry.register(provider)

    assert provider.institutions("fr")[0]["name"] == "BNP Paribas"
    start = sync.start_link("enablebanking", "BNP Paribas", "BNP Paribas", "FR", "http://localhost/cb")
    assert start["url"] == "https://bank.example/auth"
    state = db.one("SELECT external_id FROM connections")["external_id"]
    result = sync.complete_link(state, {"code": "the-code", "state": state})
    assert result["accounts"] == 1 and result["new_transactions"] == 2

    acc = db.one("SELECT * FROM accounts")
    assert acc["balance"] == 120.5 and acc["iban"] == "FR761234"
    txs = {t["label"]: t for t in db.rows("SELECT * FROM transactions")}
    assert txs["PRLV NETFLIX.COM"]["amount"] == -17.99
    assert txs["PRLV NETFLIX.COM"]["category"] == "Abonnements"
    assert txs["ACME SALAIRE OCTOBRE"]["amount"] == 2450.0
    # nouvelle synchro : pas de doublons
    assert sync.sync_connection(acc["connection_id"])["new_transactions"] == 0


def test_enablebanking_callback_error_marks_connection():
    provider = EnableBankingProvider("x", "/nonexistent")
    with pytest.raises(Exception):
        provider.complete_link("s", {}, {"error": "access_denied"})


def test_gocardless_full_flow():
    def handler(request: httpx.Request):
        p = request.url.path.removeprefix("/api/v2")
        if p == "/token/new/":
            return httpx.Response(200, json={"access": "tok", "access_expires": 86400, "refresh": "r"})
        assert request.headers["Authorization"] == "Bearer tok"
        if p == "/institutions/":
            return httpx.Response(200, json=[{"id": "BNP_FR", "name": "BNP", "transaction_total_days": "730"}])
        if p == "/institutions/BNP_FR/":
            return httpx.Response(200, json={"id": "BNP_FR", "transaction_total_days": "730", "max_access_valid_for_days": "180"})
        if p == "/agreements/enduser/":
            body = json.loads(request.content)
            assert body["max_historical_days"] == 730
            return httpx.Response(201, json={"id": "agr-1"})
        if p == "/requisitions/":
            body = json.loads(request.content)
            assert body["agreement"] == "agr-1" and "state=" in body["redirect"]
            return httpx.Response(201, json={"id": "req-1", "link": "https://ob.gocardless.com/x"})
        if p == "/requisitions/req-1/":
            return httpx.Response(200, json={"status": "LN", "accounts": ["a1"]})
        if p == "/accounts/a1/details/":
            return httpx.Response(200, json={"account": {"iban": "FR76999", "currency": "EUR", "name": "Courant"}})
        if p == "/accounts/a1/balances/":
            return httpx.Response(200, json={"balances": [{"balanceAmount": {"amount": "500.00"}, "balanceType": "closingBooked"}]})
        if p == "/accounts/a1/transactions/":
            return httpx.Response(200, json={"transactions": {
                "booked": [{"transactionId": "t1", "bookingDate": "2026-10-03", "transactionAmount": {"amount": "-54.20", "currency": "EUR"},
                            "remittanceInformationUnstructured": "CB CARREFOUR"}],
                "pending": [{"bookingDate": "2026-10-20", "transactionAmount": {"amount": "-9.99", "currency": "EUR"},
                             "remittanceInformationUnstructured": "SPOTIFY"}]}})
        return httpx.Response(404)

    provider = GoCardlessProvider("id", "key", client=httpx.Client(transport=httpx.MockTransport(handler)))
    registry.register(provider)
    start = sync.start_link("gocardless", "BNP_FR", "BNP", "FR", "http://localhost/callback/gocardless")
    assert start["url"].startswith("https://ob.gocardless.com")
    state = db.one("SELECT external_id FROM connections")["external_id"]
    r = sync.complete_link(state, {"state": state})
    assert r["new_transactions"] == 2
    rows = db.rows("SELECT amount, category, pending FROM transactions ORDER BY date")
    assert rows == [{"amount": -54.2, "category": "Courses", "pending": 0},
                    {"amount": -9.99, "category": "Abonnements", "pending": 1}]
    # les opérations en cours sont remplacées, pas dupliquées
    sync.sync_connection(r["connection_id"])
    assert db.one("SELECT COUNT(*) n FROM transactions")["n"] == 2
