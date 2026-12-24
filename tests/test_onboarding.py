import asyncio
import json
import time

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.telegram import DeliveryError, detect_chats


def _client(tmp_path):
    settings = Settings(database=str(tmp_path / "jobs.sqlite3"), access_token="admin-password-123")
    return TestClient(create_app(settings, run_monitor=False))


def _admin(client):
    token = client.post(
        "/api/auth/login", json={"username": "admin", "password": "admin-password-123"}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def test_sign_up_with_email_then_sign_in_with_it(tmp_path):
    with _client(tmp_path) as client:
        created = client.post(
            "/api/auth/register",
            json={"email": " Mo.Person@Example.COM ", "password": "a-long-password",
                  "privacy_accepted": True},
        )
        assert created.status_code == 201, created.text
        assert created.json()["user"] == {
            "id": 2, "username": "mo.person@example.com", "role": "user"
        }
        again = client.post(
            "/api/auth/register",
            json={"email": "mo.person@example.com", "password": "another-password",
                  "privacy_accepted": True},
        )
        assert again.status_code == 409
        assert "already uses that email" in again.json()["detail"]
        refused = client.post(
            "/api/auth/register", json={"email": "new@example.com", "password": "a-long-password"}
        )
        assert refused.status_code == 422 and "privacy notice" in refused.text
        accepted = client.app.state.store.db.execute(
            "SELECT username, privacy_accepted_at IS NOT NULL FROM users ORDER BY id"
        ).fetchall()
        assert [tuple(row) for row in accepted] == [("admin", 0), ("mo.person@example.com", 1)]
        assert client.post(
            "/api/auth/register", json={"email": "not-an-email", "password": "a-long-password"}
        ).status_code == 422
        assert client.post(
            "/api/auth/register", json={"password": "a-long-password"}
        ).status_code == 422
        login = client.post(
            "/api/auth/login",
            json={"username": "MO.PERSON@example.com", "password": "a-long-password"},
        )
        assert login.status_code == 200
        users = client.get("/api/users", headers=_admin(client)).json()
        assert users[1]["email"] == "mo.person@example.com"


def test_company_suggestions_rank_catalog_and_seen_companies(tmp_path):
    with _client(tmp_path) as client:
        headers = _admin(client)
        store = client.app.state.store
        now = time.time()
        companies = ["Worldwide Data", "Worldwide Data", "Acme Worlds", "", None]
        for index, company in enumerate(companies):
            store.db.execute(
                "INSERT INTO jobs(key,source,payload,first_seen,last_seen,status) "
                "VALUES (?,?,?,?,?,?)",
                (f"linkedin:{index}", "linkedin",
                 json.dumps({"title": "Dev", "company": company}), now, now, "sent"),
            )
        store.db.commit()
        names = client.get("/api/company-suggestions?q=worl", headers=headers).json()
        # Catalog employers first, then companies seen in offers; then word matches.
        assert names[:2] == ["Worldline", "Worldwide Data"]
        assert "Acme Worlds" in names
        assert client.get("/api/company-suggestions?q=AMAZ", headers=headers).json() == ["Amazon"]
        assert client.get("/api/company-suggestions?q=", headers=headers).json()
        assert client.get("/api/company-suggestions?q=x").status_code == 401


def test_mcp_requests_are_counted_per_account_and_shown_to_admins(tmp_path):
    with _client(tmp_path) as client:
        admin = _admin(client)
        user = client.post(
            "/api/auth/register",
            json={"email": "u@example.com", "password": "a-long-password",
                  "privacy_accepted": True},
        ).json()
        mcp = {"Authorization": "Bearer " + user["token"], "User-Agent": "job-watcher-mcp"}
        assert client.get("/api/jobs?sort=discovered_desc", headers=mcp).status_code == 200
        assert client.get("/api/status", headers=mcp).status_code == 200
        assert client.get("/api/status", headers=mcp).status_code == 200
        # Browser requests are not MCP usage.
        client.get("/api/status", headers={"Authorization": mcp["Authorization"]})

        mine = client.get("/api/mcp", headers={"Authorization": mcp["Authorization"]}).json()
        assert mine["url"].endswith("/mcp")
        assert mine["me"]["calls_total"] == 3
        assert mine["me"]["endpoints_30d"] == {"Searches and health": 2, "Offers": 1}
        assert "users" not in mine

        overview = client.get("/api/mcp", headers=admin).json()
        assert overview["me"] is None
        assert overview["totals"] == {"users": 1, "active_7d": 1, "calls_7d": 3}
        assert overview["users"][0]["username"] == "u@example.com"
        assert overview["daily"][-1]["calls"] == 3
        timeline = client.get(f"/api/admin/activity/{user['user']['id']}", headers=admin).json()
        assert [e["kind"] for e in timeline["events"]].count("mcp_first_use") == 1


def _transport(updates):
    def handler(request):
        if request.url.path.endswith("/getMe"):
            return httpx.Response(200, json={"ok": True, "result": {"username": "my_bot"}})
        assert json.loads(request.content)["allowed_updates"] == ["message"]
        return httpx.Response(200, json={"ok": True, "result": updates})

    return httpx.MockTransport(handler)


def test_detect_chats_reads_recent_messages_without_sending():
    updates = [
        {"update_id": 1, "message": {"chat": {"id": 42, "first_name": "Mo", "type": "private"}}},
        {"update_id": 2, "callback_query": {}},
    ]

    async def run():
        async with httpx.AsyncClient(transport=_transport(updates)) as client:
            return await detect_chats("123456789:AAH-test-token-abcdefghij", client)

    assert asyncio.run(run()) == {
        "bot": "my_bot", "chats": [{"id": "42", "name": "Mo", "type": "private"}]
    }


def test_detect_chats_rejects_malformed_tokens_before_any_request():
    async def run():
        async with httpx.AsyncClient(transport=_transport([])) as client:
            await detect_chats("https://evil.example/", client)

    with pytest.raises(DeliveryError, match="doesn't look like a bot token"):
        asyncio.run(run())
