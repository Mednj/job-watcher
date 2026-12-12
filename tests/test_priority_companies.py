import json

import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.store import Store
from app.telegram import Telegram, format_message


def job(number, company):
    return Job("linkedin", number, "Cloud engineer", company, "Paris",
               f"https://www.linkedin.com/jobs/view/{number}")


def test_priority_companies_jump_the_alert_queue_and_are_flagged(tmp_path):
    store = Store(str(tmp_path / "p.sqlite3"))
    saved = store.add_search(SearchInput(name="Cloud", source="linkedin", keywords="cloud"))
    config = SearchInput.model_validate(saved).for_source("linkedin")
    store.record_scan(saved["id"], config, [job("1", "Orange"), job("2", "Société Générale")], 1)
    assert store.next_delivery()["key"] == "linkedin:1"
    store.add_priority_company("  societe generale ")
    assert [c["name"] for c in store.priority_companies()] == ["societe generale"]
    first = store.next_delivery()
    assert first["key"] == "linkedin:2" and first["priority"] is True
    flags = {j["key"]: j["priority"] for j in store.jobs()}
    assert flags == {"linkedin:1": False, "linkedin:2": True}
    assert format_message(first).startswith("<b>⭐ PRIORITY · ")
    other = next(j for j in store.jobs() if j["key"] == "linkedin:1")
    assert not format_message(other).startswith("<b>⭐")
    alice = store.add_user("alice", "test-password-only")
    assert store.priority_companies(alice["id"]) == []
    assert store.remove_priority_company("SOCIÉTÉ GÉNÉRALE")
    assert not store.remove_priority_company("Société Générale")
    store.close()


async def test_pin_is_best_effort():
    calls = []

    def handler(request):
        calls.append((request.url.path.rsplit("/", 1)[-1], json.loads(request.content)))
        return httpx.Response(200, json={"ok": True, "result": True})

    settings = Settings(telegram_token="secret", telegram_chat_id="42")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await Telegram(settings, client).pin(7) is True
        assert await Telegram(settings, client).pin(None) is False
    assert calls == [("pinChatMessage", {"chat_id": "42", "message_id": 7})]

    def failing(request):
        raise httpx.ConnectError("down")

    async with httpx.AsyncClient(transport=httpx.MockTransport(failing)) as client:
        assert await Telegram(settings, client).pin(7) is False


def test_priority_company_api_is_private_and_validated(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        assert client.get("/api/priority-companies", headers=headers).json() == []
        added = client.post("/api/priority-companies", json={"name": "Datadog"}, headers=headers)
        assert [c["name"] for c in added.json()] == ["Datadog"]
        bad = client.post("/api/priority-companies", json={"name": "Not listed"}, headers=headers)
        assert bad.status_code == 422
        assert client.delete("/api/priority-companies/datadog", headers=headers).json() == {
            "ok": True
        }
        assert client.delete("/api/priority-companies/datadog", headers=headers).status_code == 404
