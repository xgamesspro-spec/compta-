"""Connecteur Enable Banking (https://enablebanking.com) — Open Banking DSP2.

Gratuit pour un particulier qui relie SES PROPRES comptes (mode « restricted »).
Couvre la quasi-totalité des banques françaises et européennes.

Mise en place :
 1. Créez un compte sur https://enablebanking.com/cp/ et une application « Production ».
 2. Le panneau génère une clé privée (.pem) : enregistrez-la, par ex. dans data/enablebanking.pem.
 3. Déclarez l'URL de redirection : valeur de ENABLEBANKING_REDIRECT_URL.
 4. Renseignez ENABLEBANKING_APP_ID et ENABLEBANKING_KEY_PATH dans le fichier .env.
"""
from __future__ import annotations

import time
import uuid
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx

from .. import config
from .base import LinkStart, Provider, ProviderErreur, RemoteAccount

API = "https://api.enablebanking.com"


class EnableBankingProvider(Provider):
    name = "enablebanking"
    label = "Enable Banking (gratuit, usage personnel)"

    def __init__(self, app_id: str | None = None, key_path: str | None = None, client: httpx.Client | None = None):
        self.app_id = app_id if app_id is not None else config.ENABLEBANKING_APP_ID
        self.key_path = key_path if key_path is not None else config.ENABLEBANKING_KEY_PATH
        self._client = client

    def configured(self) -> bool:
        return bool(self.app_id and self.key_path and Path(self.key_path).exists())

    # --- HTTP ---------------------------------------------------------------
    def _token(self) -> str:
        import jwt  # PyJWT

        now = int(time.time())
        key = Path(self.key_path).read_bytes()
        return jwt.encode(
            {"iss": "enablebanking.com", "aud": "api.enablebanking.com", "iat": now, "exp": now + 3600},
            key,
            algorithm="RS256",
            headers={"kid": self.app_id},
        )

    def _request(self, method: str, path: str, **kwargs) -> dict:
        if not self.configured():
            raise ProviderErreur("Enable Banking n'est pas configuré (ENABLEBANKING_APP_ID / ENABLEBANKING_KEY_PATH).")
        headers = {"Authorization": f"Bearer {self._token()}"}
        client = self._client or httpx.Client(timeout=30)
        try:
            r = client.request(method, API + path, headers=headers, **kwargs)
        except httpx.HTTPError as e:
            raise ProviderErreur(f"Enable Banking injoignable : {e}") from e
        finally:
            if self._client is None:
                client.close()
        if r.status_code >= 400:
            raise ProviderErreur(f"Enable Banking a répondu {r.status_code} : {r.text[:300]}")
        return r.json()

    # --- Interface ------------------------------------------------------------
    def institutions(self, country: str) -> list[dict]:
        data = self._request("GET", "/aspsps", params={"country": country.upper()})
        out = []
        for a in data.get("aspsps", []):
            if "personal" not in (a.get("psu_types") or ["personal"]):
                continue
            out.append({
                "id": a["name"],
                "name": a["name"],
                "logo": a.get("logo"),
                "max_days": (a.get("maximum_consent_validity") or 0) // 86400 or None,
            })
        return sorted(out, key=lambda x: x["name"].lower())

    def start_link(self, institution_id: str, redirect_url: str, country: str) -> LinkStart:
        state = str(uuid.uuid4())
        valid_until = datetime.now(timezone.utc) + timedelta(days=90)
        body = {
            "access": {"valid_until": valid_until.isoformat()},
            "aspsp": {"name": institution_id, "country": country.upper()},
            "state": state,
            "redirect_url": redirect_url,
            "psu_type": "personal",
        }
        data = self._request("POST", "/auth", json=body)
        return LinkStart(url=data["url"], external_id=state,
                         meta={"authorization_id": data.get("authorization_id"), "country": country.upper(),
                               "valid_until": valid_until.date().isoformat()})

    def complete_link(self, external_id: str, meta: dict, callback_params: dict):
        code = callback_params.get("code")
        if not code:
            raise ProviderErreur(callback_params.get("error_description") or callback_params.get("error")
                                 or "Aucun code d'autorisation reçu de la banque.")
        session = self._request("POST", "/sessions", json={"code": code})
        meta = {**meta, "session_id": session.get("session_id")}
        accounts = []
        for acc in session.get("accounts", []):
            if isinstance(acc, str):  # anciennes versions de l'API : liste d'uid
                acc = {"uid": acc, **self._request("GET", f"/accounts/{acc}/details")}
            iban = (acc.get("account_id") or {}).get("iban")
            cash_type = (acc.get("cash_account_type") or "").upper()
            kind = {"SVGS": "epargne", "CARD": "carte"}.get(cash_type, "courant")
            accounts.append(RemoteAccount(
                external_id=acc["uid"],
                name=acc.get("name") or acc.get("product") or (f"Compte {iban[-4:]}" if iban else "Compte"),
                iban=iban,
                currency=acc.get("currency") or "EUR",
                kind=kind,
            ))
        return accounts, meta

    def balance(self, account_id: str, meta: dict) -> float | None:
        data = self._request("GET", f"/accounts/{account_id}/balances")
        balances = data.get("balances", [])
        # On préfère le solde comptable clôturé, puis le disponible
        for wanted in ("CLBD", "ITBD", "XPCD", "ITAV", "CLAV"):
            for b in balances:
                if b.get("balance_type") == wanted:
                    return float(b["balance_amount"]["amount"])
        if balances:
            return float(balances[0]["balance_amount"]["amount"])
        return None

    def transactions(self, account_id: str, meta: dict, date_from: str) -> list[dict]:
        out, key = [], None
        for _ in range(50):  # pagination (garde-fou)
            params = {"date_from": date_from}
            if key:
                params["continuation_key"] = key
            data = self._request("GET", f"/accounts/{account_id}/transactions", params=params)
            for t in data.get("transactions", []):
                out.append(normalize_transaction(t))
            key = data.get("continuation_key")
            if not key:
                break
        return out


def normalize_transaction(t: dict) -> dict:
    amount = float(t["transaction_amount"]["amount"])
    amount = abs(amount)
    if t.get("credit_debit_indicator") == "DBIT":
        amount = -amount
    info = t.get("remittance_information") or []
    if isinstance(info, str):
        info = [info]
    counterpart = (t.get("creditor") if amount < 0 else t.get("debtor")) or {}
    label = " ".join(info).strip() or counterpart.get("name") or t.get("bank_transaction_code", {}).get("description") or "Opération"
    if counterpart.get("name") and counterpart["name"].lower() not in label.lower():
        label = f"{counterpart['name']} {label}"
    d = t.get("booking_date") or t.get("value_date") or t.get("transaction_date") or date.today().isoformat()
    return {
        "date": d[:10],
        "amount": amount,
        "label": " ".join(label.split()),
        "currency": t["transaction_amount"].get("currency", "EUR"),
        "external_id": t.get("entry_reference") or t.get("transaction_id"),
        "pending": t.get("status") in ("PDNG", "pending"),
    }
