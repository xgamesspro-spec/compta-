"""Interface commune à tous les connecteurs bancaires."""
from __future__ import annotations

from dataclasses import dataclass, field


class ProviderErreur(RuntimeError):
    pass


@dataclass
class LinkStart:
    """Résultat du démarrage d'une liaison : l'URL où l'utilisateur s'authentifie auprès de sa banque."""
    url: str
    external_id: str           # identifiant de la demande (state / requisition id)
    meta: dict = field(default_factory=dict)


@dataclass
class RemoteAccount:
    external_id: str
    name: str
    iban: str | None = None
    currency: str = "EUR"
    kind: str = "courant"


class Provider:
    name: str = "base"
    label: str = "Base"

    def configured(self) -> bool:
        raise NotImplementedError

    def institutions(self, country: str) -> list[dict]:
        """Liste des banques : [{id, name, logo}]"""
        raise NotImplementedError

    def start_link(self, institution_id: str, redirect_url: str, country: str) -> LinkStart:
        raise NotImplementedError

    def complete_link(self, external_id: str, meta: dict, callback_params: dict) -> tuple[list[RemoteAccount], dict]:
        """Finalise après retour de la banque. Renvoie (comptes, meta mise à jour)."""
        raise NotImplementedError

    def balance(self, account_id: str, meta: dict) -> float | None:
        raise NotImplementedError

    def transactions(self, account_id: str, meta: dict, date_from: str) -> list[dict]:
        """Transactions normalisées : {date, amount (signé), label, currency, external_id, pending}"""
        raise NotImplementedError
