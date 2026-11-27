"""Connecteur GoCardless Bank Account Data (ex-Nordigen).

Attention : GoCardless a fermé les nouvelles inscriptions à ce service ; ce connecteur
reste utile si vous avez déjà des identifiants (secret_id / secret_key).
"""
from __future__ import annotations

import time
import uuid

import httpx

from .. import config
from .base import LinkStart, Provider, ProviderErreur, RemoteAccount

API = "https://bankaccountdata.gocardless.com/api/v2"


class GoCardlessProvider(Provider):
    name = "gocardless"
    label = "GoCardless Bank Account Data"

    def __init__(self, secret_id: str | None = None, secret_key: str | None = None, client: httpx.Client | None = None):
        self.secret_id = secret_id if secret_id is not None else config.GOCARDLESS_SECRET_ID
        self.secret_key = secret_key if secret_key is not None else config.GOCARDLESS_SECRET_KEY
        self._client = client
        self._access: str | None = None
        self._access_exp = 0.0

    def configured(self) -> bool:
        return bool(self.secret_id and self.secret_key)

    def _http(self) -> httpx.Client:
        if self._client is None:
            self._client = httpx.Client(timeout=30)
        return self._client

    def _token(self) -> str:
        if self._access and time.time() < self._access_exp - 60:
            return self._access
        r = self._http().post(f"{API}/token/new/", json={"secret_id": self.secret_id, "secret_key": self.secret_key})
        if r.status_code >= 400:
            raise ProviderErreur(f"GoCardless : authentification refusée ({r.status_code}) {r.text[:200]}")
        data = r.json()
        self._access = data["access"]
        self._access_exp = time.time() + int(data.get("access_expires", 3600))
        return self._access

    def _request(self, method: str, path: str, **kwargs) -> dict:
        if not self.configured():
            raise ProviderErreur("GoCardless n'est pas configuré (GOCARDLESS_SECRET_ID / GOCARDLESS_SECRET_KEY).")
        try:
            r = self._http().request(method, API + path, headers={"Authorization": f"Bearer {self._token()}"}, **kwargs)
        except httpx.HTTPError as e:
            raise ProviderErreur(f"GoCardless injoignable : {e}") from e
        if r.status_code == 429:
            raise ProviderErreur("GoCardless : limite de requêtes atteinte (4 synchros/jour/compte). Réessayez plus tard.")
        if r.status_code >= 400:
            raise ProviderErreur(f"GoCardless a répondu {r.status_code} : {r.text[:300]}")
        return r.json()

    def institutions(self, country: str) -> list[dict]:
        data = self._request("GET", "/institutions/", params={"country": country.lower()})
        return sorted(
            [{"id": i["id"], "name": i["name"], "logo": i.get("logo"),
              "max_days": int(i.get("transaction_total_days") or 90)} for i in data],
            key=lambda x: x["name"].lower(),
        )

    def start_link(self, institution_id: str, redirect_url: str, country: str) -> LinkStart:
        inst = self._request("GET", f"/institutions/{institution_id}/")
        max_days = int(inst.get("transaction_total_days") or 90)
        agreement = self._request("POST", "/agreements/enduser/", json={
            "institution_id": institution_id,
            "max_historical_days": max_days,
            "access_valid_for_days": int(inst.get("max_access_valid_for_days") or 90),
            "access_scope": ["balances", "details", "transactions"],
        })
        reference = str(uuid.uuid4())
        sep = "&" if "?" in redirect_url else "?"
        req = self._request("POST", "/requisitions/", json={
            "redirect": f"{redirect_url}{sep}state={reference}",
            "institution_id": institution_id,
            "reference": reference,
            "agreement": agreement["id"],
            "user_language": "FR",
        })
        return LinkStart(url=req["link"], external_id=reference, meta={"requisition_id": req["id"]})

    def complete_link(self, external_id: str, meta: dict, callback_params: dict):
        req = self._request("GET", f"/requisitions/{meta['requisition_id']}/")
        if req.get("status") not in ("LN", "GA", "SA"):
            raise ProviderErreur(f"La banque n'a pas validé l'accès (statut {req.get('status')}).")
        accounts = []
        for acc_id in req.get("accounts", []):
            details = self._request("GET", f"/accounts/{acc_id}/details/").get("account", {})
            iban = details.get("iban")
            accounts.append(RemoteAccount(
                external_id=acc_id,
                name=details.get("name") or details.get("product") or (f"Compte {iban[-4:]}" if iban else "Compte"),
                iban=iban,
                currency=details.get("currency") or "EUR",
                kind="epargne" if (details.get("cashAccountType") or "").upper() == "SVGS" else "courant",
            ))
        return accounts, meta

    def balance(self, account_id: str, meta: dict) -> float | None:
        balances = self._request("GET", f"/accounts/{account_id}/balances/").get("balances", [])
        for wanted in ("closingBooked", "interimBooked", "expected", "interimAvailable"):
            for b in balances:
                if b.get("balanceType") == wanted:
                    return float(b["balanceAmount"]["amount"])
        return float(balances[0]["balanceAmount"]["amount"]) if balances else None

    def transactions(self, account_id: str, meta: dict, date_from: str) -> list[dict]:
        data = self._request("GET", f"/accounts/{account_id}/transactions/", params={"date_from": date_from})
        txs = data.get("transactions", {})
        out = [normalize_transaction(t, False) for t in txs.get("booked", [])]
        out += [normalize_transaction(t, True) for t in txs.get("pending", [])]
        return out


def normalize_transaction(t: dict, pending: bool) -> dict:
    amount = float(t["transactionAmount"]["amount"])
    parts = t.get("remittanceInformationUnstructuredArray") or []
    label = (t.get("remittanceInformationUnstructured") or " ".join(parts)
             or t.get("additionalInformation") or "").strip()
    counterpart = t.get("creditorName") if amount < 0 else t.get("debtorName")
    if counterpart and counterpart.lower() not in label.lower():
        label = f"{counterpart} {label}".strip()
    return {
        "date": (t.get("bookingDate") or t.get("valueDate") or t.get("bookingDateTime", ""))[:10],
        "amount": amount,
        "label": " ".join(label.split()) or "Opération",
        "currency": t["transactionAmount"].get("currency", "EUR"),
        "external_id": None if pending else (t.get("transactionId") or t.get("internalTransactionId")),
        "pending": pending,
    }
