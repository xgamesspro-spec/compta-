"""Tests de sécurité : chaque test simule une attaque et vérifie qu'elle est bloquée."""
import time

from app import db, security
from tests.conftest import PASSWORD


# --- Mot de passe ------------------------------------------------------------------------------------
def test_password_is_hashed_never_stored_in_clear():
    security.set_password(PASSWORD)
    stored = db.get_setting("auth")["hash"]
    assert PASSWORD not in stored and stored.startswith("scrypt$")
    assert security.check_password(PASSWORD) and not security.check_password(PASSWORD + "x")
    # deux hachages du même mot de passe sont différents (sel aléatoire)
    assert security.hash_password(PASSWORD) != security.hash_password(PASSWORD)


def test_weak_passwords_rejected():
    for weak in ("court", "1234567890", "aaaaaaaaaaaa"):
        assert security.password_problem(weak)
    assert security.password_problem("Velo-Rouge-2026!") is None


def test_first_run_setup_only_from_this_computer(anon, local):
    # personne d'autre (iPhone, réseau) ne peut créer le mot de passe à votre place
    r = anon.get("/", follow_redirects=False)
    assert r.status_code == 403
    assert anon.post("/configuration", data={"password": PASSWORD, "confirm": PASSWORD}).status_code == 403
    assert anon.get("/api/overview").status_code == 403
    # depuis l'ordinateur : redirection vers la création du mot de passe
    assert local.get("/", follow_redirects=False).headers["location"] == "/configuration"
    assert local.post("/configuration", data={"password": "court", "confirm": "court"}).status_code == 400
    r = local.post("/configuration", data={"password": PASSWORD, "confirm": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303 and security.password_set()
    assert local.get("/api/overview").status_code == 200
    # impossible de le redéfinir ensuite par ce formulaire
    local.post("/configuration", data={"password": "autre-Mot-de-passe-9", "confirm": "autre-Mot-de-passe-9"})
    assert security.check_password(PASSWORD)


def test_proxied_requests_are_not_treated_as_local(local):
    # derrière « tailscale serve », la requête arrive de 127.0.0.1 mais vient d'un autre appareil
    r = local.get("/configuration", headers={"X-Forwarded-For": "100.64.0.7"})
    assert r.status_code == 403


def test_env_password_migrated_to_hash(monkeypatch):
    monkeypatch.setenv("COMPTA_MOT_DE_PASSE", "ancien-mot-de-passe")
    assert security.migrate_env_password()
    assert security.check_password("ancien-mot-de-passe")
    assert "ancien-mot-de-passe" not in str(db.get_setting("auth"))


# --- Accès sans connexion -------------------------------------------------------------------------------
def test_all_data_requires_login(anon):
    security.set_password(PASSWORD)
    for path in ("/api/overview", "/api/transactions", "/api/accounts", "/api/savings", "/api/export.csv",
                 "/api/securite", "/api/insights"):
        assert anon.get(path).status_code == 401, path
    assert anon.post("/api/demo").status_code == 401
    assert anon.get("/", follow_redirects=False).headers["location"] == "/connexion"
    # un faux cookie ne passe pas
    anon.cookies.set("compta_session", "jeton-invente")
    assert anon.get("/api/overview").status_code == 401


def test_session_token_stored_only_as_hash(client):
    token = client.cookies.get("compta_session")
    assert token and len(token) >= 40
    assert not db.one("SELECT 1 AS x FROM sessions WHERE token_hash = ?", (token,))


def test_cookie_flags(anon):
    security.set_password(PASSWORD)
    r = anon.post("/connexion", data={"password": PASSWORD}, follow_redirects=False)
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "samesite=lax" in cookie
    r = anon.post("/connexion", data={"password": PASSWORD}, follow_redirects=False,
                  headers={"X-Forwarded-Proto": "https"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_expired_session_rejected(client):
    db.execute("UPDATE sessions SET expires_at = '2000-01-01T00:00:00'")
    assert client.get("/api/overview").status_code == 401


# --- Attaques par force brute ---------------------------------------------------------------------------
def test_bruteforce_lockout(anon, monkeypatch):
    security.set_password(PASSWORD)
    monkeypatch.setattr("app.main.asyncio.sleep", _no_sleep)
    for _ in range(5):
        assert anon.post("/connexion", data={"password": "mauvais"}).status_code == 401
    # même le bon mot de passe est refusé pendant le blocage
    r = anon.post("/connexion", data={"password": PASSWORD})
    assert r.status_code == 429 and "Trop d" in r.text
    kinds = [e["kind"] for e in security.events()]
    assert kinds.count("echec") == 5 and "bloque" in kinds


async def _no_sleep(_):
    return None


def test_basic_auth_also_rate_limited(anon):
    security.set_password(PASSWORD)
    assert anon.get("/api/overview", auth=("moi", PASSWORD)).status_code == 200
    for _ in range(5):
        anon.get("/api/overview", auth=("moi", "faux"))
    assert anon.get("/api/overview", auth=("moi", PASSWORD)).status_code == 401


# --- Double authentification --------------------------------------------------------------------------
def test_totp_rfc6238_vector():
    # vecteur de test officiel RFC 6238 (SHA1, clé « 12345678901234567890 », t=59 s → 94287082)
    import base64
    secret = base64.b32encode(b"12345678901234567890").decode()
    assert security.totp_now(secret, at=59) == "287082"


def test_two_factor_flow(client, anon, monkeypatch):
    monkeypatch.setattr("app.main.asyncio.sleep", _no_sleep)
    setup = client.post("/api/securite/2fa/preparer").json()
    assert setup["uri"].startswith("otpauth://totp/") and setup["qr"].startswith("data:image/svg+xml")
    secret = setup["secret"].replace(" ", "")
    assert client.post("/api/securite/2fa/activer", json={"code": "000000"}).status_code == 400
    assert client.post("/api/securite/2fa/activer", json={"code": security.totp_now(secret)}).status_code == 200
    assert security.totp_enabled()

    anon.cookies.clear()
    # mot de passe seul : refusé
    assert anon.post("/connexion", data={"password": PASSWORD}).status_code == 401
    # accès API par mot de passe (Basic) désactivé quand la 2FA est active
    assert anon.get("/api/overview", auth=("moi", PASSWORD)).status_code == 401
    # mot de passe + code de la période suivante (acceptée à ±30 s) : accepté
    code = security.totp_now(secret, at=time.time() + 30)
    r = anon.post("/connexion", data={"password": PASSWORD, "code": code}, follow_redirects=False)
    assert r.status_code == 303
    # le même code ne peut pas être réutilisé (rejeu)
    anon.cookies.clear()
    assert anon.post("/connexion", data={"password": PASSWORD, "code": code}).status_code == 401


# --- Navigateur : DNS rebinding, CSRF, en-têtes --------------------------------------------------------
def test_dns_rebinding_blocked(client):
    r = client.get("/api/overview", headers={"Host": "evil.example.com"})
    assert r.status_code == 400
    assert security.allowed_host("192.168.1.20:8000")
    assert security.allowed_host("mon-pc.tailnet-abc.ts.net")
    assert security.allowed_host("localhost:8000")
    assert not security.allowed_host("attaquant.com")


def test_csrf_from_other_site_blocked(client):
    r = client.post("/api/demo", headers={"Origin": "https://site-pirate.com"})
    assert r.status_code == 403
    assert client.post("/api/demo", headers={"Origin": "http://testserver"}).status_code == 200
    assert "csrf_bloque" in [e["kind"] for e in security.events()]


def test_security_headers(client):
    h = client.get("/api/overview").headers
    assert "script-src 'self'" in h["content-security-policy"]
    assert "frame-ancestors 'none'" in h["content-security-policy"]
    assert h["x-frame-options"] == "DENY" and h["x-content-type-options"] == "nosniff"
    assert h["referrer-policy"] == "same-origin" and h["cache-control"] == "no-store"
    assert client.get("/api/overview", headers={"X-Forwarded-Proto": "https"}).headers["strict-transport-security"]


def test_api_docs_disabled_by_default(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_upload_size_limit(client):
    big = b"Date;Libelle;Montant\n" + b"01/10/2026;X;-1,00\n" * 600_000
    assert client.post("/api/import", files={"file": ("gros.csv", big, "text/csv")}).status_code == 413


# --- Gestion des appareils et du mot de passe ----------------------------------------------------------
def test_revoke_devices_and_change_password(client, anon):
    from fastapi.testclient import TestClient
    from app.main import app
    phone = TestClient(app, headers={"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"})
    phone.post("/connexion", data={"password": PASSWORD})
    assert phone.get("/api/overview").status_code == 200

    sessions = client.get("/api/securite").json()["sessions"]
    assert len(sessions) == 2 and sum(s["current"] for s in sessions) == 1
    other = next(s for s in sessions if not s["current"])
    client.delete(f"/api/securite/sessions/{other['id']}")
    assert phone.get("/api/overview").status_code == 401  # iPhone perdu : déconnecté

    phone.post("/connexion", data={"password": PASSWORD})
    assert client.post("/api/securite/mot-de-passe", json={"current": "faux", "new": "Nouveau-Secret-42"}).status_code == 403
    assert client.post("/api/securite/mot-de-passe", json={"current": PASSWORD, "new": "court"}).status_code == 400
    r = client.post("/api/securite/mot-de-passe", json={"current": PASSWORD, "new": "Nouveau-Secret-42"}).json()
    assert r["revoked"] == 1
    assert phone.get("/api/overview").status_code == 401
    assert client.get("/api/overview").status_code == 200  # l'appareil qui a changé le mot de passe reste connecté


def test_logout_revokes_session(client):
    token = client.cookies.get("compta_session")
    r = client.get("/deconnexion", follow_redirects=False)
    assert r.status_code == 303 and "storage" in r.headers["clear-site-data"]
    client.cookies.set("compta_session", token)  # rejouer l'ancien cookie ne marche plus
    assert client.get("/api/overview").status_code == 401


def test_bank_callback_state_single_use(client):
    from app import sync
    client.post("/api/demo")
    state = db.one("SELECT external_id FROM connections")["external_id"]
    r = client.get(f"/callback/demo?state={state}&code=demo", follow_redirects=False)
    assert "erreur" in r.headers["location"]  # déjà utilisé
    import pytest
    from app.providers.base import ProviderErreur
    with pytest.raises(ProviderErreur):
        sync.complete_link("state-invente", {"code": "x"})


def test_file_permissions_hardened(tmp_path, monkeypatch):
    import os
    from app import config
    d = tmp_path / "data"
    d.mkdir()
    f = d / "compta.db"
    f.write_text("x")
    os.chmod(d, 0o755)
    os.chmod(f, 0o644)
    monkeypatch.setattr(config, "DB_PATH", f)
    fixed = security.harden_files()
    assert str(f) in fixed and oct(f.stat().st_mode & 0o777) == "0o600"
    assert oct(d.stat().st_mode & 0o777) == "0o700"


def test_activation_code_cannot_be_replayed_to_log_in(client, anon, monkeypatch):
    monkeypatch.setattr("app.main.asyncio.sleep", _no_sleep)
    secret = client.post("/api/securite/2fa/preparer").json()["secret"].replace(" ", "")
    code = security.totp_now(secret)
    assert client.post("/api/securite/2fa/activer", json={"code": code}).status_code == 200
    anon.cookies.clear()
    assert anon.post("/connexion", data={"password": PASSWORD, "code": code}).status_code == 401


def test_null_origin_is_rejected(client):
    # « Origin: null » (iframe sandboxée, page locale…) n'est pas une origine de confiance
    assert client.post("/api/demo", headers={"Origin": "null"}).status_code == 403


def test_tailscale_serve_is_https_and_not_local(client):
    from fastapi.testclient import TestClient
    from app.main import app
    ts = TestClient(app, base_url="http://mon-pc.tail1234.ts.net", client=("127.0.0.1", 50000),
                    headers={"X-Forwarded-For": "100.101.102.103", "Tailscale-User-Login": "moi@example.com"})
    r = ts.post("/connexion", data={"password": PASSWORD}, follow_redirects=False)
    assert "secure" in r.headers["set-cookie"].lower()
    assert "strict-transport-security" in ts.get("/api/overview").headers
    assert ts.get("/configuration", follow_redirects=False).status_code in (303, 403)
    ev = security.events(1)[0]
    assert ev["kind"] == "connexion" and ev["ip"] == "100.101.102.103"
