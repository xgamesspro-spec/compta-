from __future__ import annotations

from .base import Provider, ProviderErreur
from .demo import DemoProvider
from .enablebanking import EnableBankingProvider
from .gocardless import GoCardlessProvider

_PROVIDERS: dict[str, Provider] = {}


def get(name: str) -> Provider:
    if name not in _PROVIDERS:
        cls = {"enablebanking": EnableBankingProvider, "gocardless": GoCardlessProvider, "demo": DemoProvider}.get(name)
        if cls is None:
            raise ProviderErreur(f"Fournisseur inconnu : {name}")
        _PROVIDERS[name] = cls()
    return _PROVIDERS[name]


def register(provider: Provider) -> None:
    """Permet de remplacer un fournisseur (tests)."""
    _PROVIDERS[provider.name] = provider


def available() -> list[dict]:
    return [{"name": n, "label": get(n).label, "configured": get(n).configured()}
            for n in ("enablebanking", "gocardless", "demo")]
