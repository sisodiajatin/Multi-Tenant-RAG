"""Login works and every query is audited. Run: python -m tests.test_login_audit"""
import os

import jwt
from fastapi.testclient import TestClient

from app.main import app
from app.setup import DEMO_PASSWORD, seed_demo
from tests import TEST_DB
from tests.test_ingestion import token


def main():
    assert seed_demo(TEST_DB) is True
    assert seed_demo(TEST_DB) is False  # re-running changes nothing
    client = TestClient(app)

    def login(company, email, password=DEMO_PASSWORD):
        return client.post("/login", json={"company": company, "email": email, "password": password})

    def hdr(company, email):
        r = login(company, email)
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['token']}"}

    erin, hana, ada = (hdr("Acme", f"{n}@acme.test") for n in ("erin", "hana", "ada"))
    gina = hdr("Globex", "gina@globex.test")

    # Every kind of bad login gets the same answer, so it doesn't reveal which accounts exist.
    bad = [login("Acme", "erin@acme.test", "wrong"), login("Acme", "nobody@acme.test"),
           login("Nope", "erin@acme.test"), login("Globex", "erin@acme.test")]
    assert {(r.status_code, r.text) for r in bad} == {(401, bad[0].text)}

    # Same question, different people.
    def titles(who):
        return {h["title"] for h in client.post("/search", json={"query": "salary bands"}, headers=who).json()["results"]}
    assert "Salary bands" not in titles(erin)
    assert "Salary bands" in titles(hana)
    hits = client.post("/search", json={"query": "salary bands"}, headers=gina).json()["results"]
    assert hits and all("Acme" not in h["content"] for h in hits)

    # Each query is logged with who, what, and exactly the passages returned.
    entries = client.get("/audit", headers=ada).json()["entries"]
    assert [(e["user"], e["action"], e["query"]) for e in entries] == [
        ("hana@acme.test", "search", "salary bands"), ("erin@acme.test", "search", "salary bands")]
    returned = client.post("/search", json={"query": "vacation"}, headers=hana).json()["results"]
    assert client.get("/audit?limit=1", headers=ada).json()["entries"][0]["chunk_ids"] == [h["chunk_id"] for h in returned]
    assert {e["user"] for e in client.get("/audit", headers=gina).json()["entries"]} == {"gina@globex.test"}

    # The question is logged even when the model is down.
    os.environ.update(LLM_PROVIDER="ollama", OLLAMA_URL="http://127.0.0.1:1")
    assert client.post("/ask", json={"question": "is this logged?"}, headers=erin).status_code == 502
    top = client.get("/audit", headers=ada).json()["entries"][0]
    assert (top["user"], top["action"], top["query"]) == ("erin@acme.test", "ask", "is this logged?")

    # Non-admins can't read the log; a valid token for a user who isn't in that company gets nothing.
    assert client.get("/audit", headers=erin).status_code == 403
    tid = jwt.decode(gina["Authorization"][7:], options={"verify_signature": False})["tenant_id"]
    ghost = {"Authorization": f"Bearer {token(tid, '00000000-0000-0000-0000-000000000000', ['hr'])}"}
    assert client.post("/search", json={"query": "salary"}, headers=ghost).status_code == 401

    assert client.get("/").status_code == 200
    print("login and audit checks passed")


if __name__ == "__main__":
    main()
