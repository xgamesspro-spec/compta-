from datetime import date, timedelta

from app import analytics, db


def _add_monthly(acc, label, amount, months=6, day=5):
    today = date.today()
    txs = []
    for i in range(months):
        y, m = today.year, today.month - i
        while m <= 0:
            y, m = y - 1, m + 12
        d = date(y, m, day)
        if d <= today:
            txs.append({"date": d.isoformat(), "amount": amount, "label": label})
    db.insert_transactions(acc, txs)


def test_recurring_detection():
    acc = db.execute("INSERT INTO accounts(name) VALUES ('A')")
    _add_monthly(acc, "PRLV NETFLIX.COM", -17.99)
    _add_monthly(acc, "PRLV DISNEY PLUS", -11.99, day=8)
    # dépenses irrégulières : ne doivent pas être détectées
    db.insert_transactions(acc, [{"date": (date.today() - timedelta(days=d)).isoformat(), "amount": -float(10 + d),
                                  "label": "CB FNAC"} for d in (3, 17, 60, 61, 130)])
    rec = analytics.recurring()
    names = {r["merchant"] for r in rec}
    assert {"Netflix.Com", "Disney Plus"} <= names
    assert "Fnac" not in names
    netflix = next(r for r in rec if r["merchant"] == "Netflix.Com")
    assert netflix["frequency"] == "mensuel" and netflix["yearly_cost"] == round(17.99 * 12, 2)


def test_demo_end_to_end(client):
    r = client.post("/api/demo").json()
    assert r["accounts"] == 2 and r["new_transactions"] > 500
    # second clic = resynchro sans doublons
    assert client.post("/api/demo").json()["new_transactions"] == 0

    ov = client.get("/api/overview").json()
    assert ov["avg_monthly_income"] == 2450.0
    assert len(ov["reference_months"]) == 3

    ins = client.get("/api/insights").json()
    types = {i["type"] for i in ins["insights"]}
    assert {"abonnements", "streaming", "telecom", "frais_bancaires", "livraison"} <= types
    assert ins["potential_monthly_saving"] > 50

    monthly = client.get("/api/monthly?months=3").json()
    assert all(m["income"] == 2450.0 for m in monthly)

    tx = client.get("/api/transactions?q=UBER%20EATS&limit=1").json()
    assert tx["total"] > 0
    tx_id = tx["items"][0]["id"]
    res = client.patch(f"/api/transactions/{tx_id}", json={"category": "Loisirs", "create_rule": True}).json()
    assert res["updated"] > 1
    assert client.get("/api/transactions?q=UBER%20EATS&category=Loisirs").json()["total"] == tx["total"]

    sugg = client.post("/api/budgets/suggest").json()
    assert sugg and all(s["suggested"] > 0 for s in sugg)
    client.put("/api/budgets", json={"category": "Courses", "monthly_limit": 300})
    assert client.get("/api/budgets").json()[0]["category"] == "Courses"

    csv = client.get("/api/export.csv")
    assert csv.status_code == 200 and "Date;Compte" in csv.text


def test_import_endpoint(client):
    data = "Date;Libellé;Montant\n01/10/2026;CB LIDL;-23,40\n02/10/2026;CB LIDL;-12,00\n"
    r = client.post("/api/import", files={"file": ("releve.csv", data.encode(), "text/csv")},
                    data={"account_name": "Mon compte"}).json()
    assert r["added"] == 2
    r2 = client.post("/api/import", files={"file": ("releve.csv", data.encode(), "text/csv")},
                     data={"account_id": str(r["account_id"])}).json()
    assert r2["added"] == 0 and r2["duplicates"] == 2
    bad = client.post("/api/import", files={"file": ("x.csv", b"hello world", "text/csv")})
    assert bad.status_code == 400


def test_ai_disabled_without_key(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    assert client.get("/api/ai/status").json()["enabled"] is False
    assert client.post("/api/ai/advice", json={}).json()["enabled"] is False


def test_ai_summary_has_no_personal_identifiers(client):
    client.post("/api/demo")
    from app.ai_advisor import build_summary
    text = str(build_summary())
    assert "FR76" not in text  # aucun IBAN envoyé


def test_password_protection(client, monkeypatch):
    monkeypatch.setenv("COMPTA_MOT_DE_PASSE", "secret")
    assert client.get("/api/overview").status_code == 401
    assert client.get("/api/overview", auth=("moi", "secret")).status_code == 200


def test_ai_advice_request_shape(client, monkeypatch):
    """Vérifie la requête envoyée à l'API Claude, avec une réponse simulée (aucun appel réseau)."""
    import json

    import anthropic
    import httpx2 as httpx  # le SDK anthropic 1.x+ utilise httpx2

    sent = {}

    def handler(request: httpx.Request):
        sent["body"] = json.loads(request.content)
        sent["beta"] = request.headers.get("anthropic-beta")
        return httpx.Response(200, json={
            "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
            "content": [{"type": "text", "text": "## Plan\n- Résilier Disney+"}],
            "stop_reason": "end_turn", "stop_sequence": None,
            "usage": {"input_tokens": 10, "output_tokens": 5}})

    real = anthropic.Anthropic
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(anthropic, "Anthropic",
                        lambda **kw: real(api_key="test", http_client=httpx.Client(transport=httpx.MockTransport(handler))))
    client.post("/api/demo")
    r = client.post("/api/ai/advice", json={"question": "Vacances ?"}).json()
    assert r["text"].startswith("## Plan")
    assert sent["body"]["model"] == "claude-opus-5-5"
    assert sent["body"]["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in sent["beta"]
    assert "Vacances ?" in sent["body"]["messages"][0]["content"]
    assert "FR76" not in sent["body"]["messages"][0]["content"]
