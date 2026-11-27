import pytest

from app import db, security

PASSWORD = "un-Mot-de-passe-solide"


@pytest.fixture(autouse=True)
def fresh_db(tmp_path, monkeypatch):
    db.set_db_path(tmp_path / "test.db")
    monkeypatch.setenv("COMPTA_HOTES_AUTORISES", "testserver")
    monkeypatch.delenv("COMPTA_MOT_DE_PASSE", raising=False)
    security.reset_all_failures()
    yield


@pytest.fixture
def anon():
    """Client non connecté (comme un navigateur inconnu)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app)


@pytest.fixture
def local():
    """Navigateur de l'ordinateur où tourne Compta (http://localhost:8000)."""
    from fastapi.testclient import TestClient
    from app.main import app
    return TestClient(app, base_url="http://localhost:8000", client=("127.0.0.1", 50000))


@pytest.fixture
def client(anon):
    """Client connecté avec le mot de passe."""
    security.set_password(PASSWORD)
    r = anon.post("/connexion", data={"password": PASSWORD}, follow_redirects=False)
    assert r.status_code == 303
    return anon
