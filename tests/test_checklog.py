import pytest
from fastapi.testclient import TestClient

from app.checklog import OUTAGE_SECONDS, classify
from app.config import Settings
from app.main import create_app
from app.models import SearchInput
from app.monitor import Monitor
from app.sources import SourceError
from app.store import Store


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "checks.sqlite3"))
    yield database
    database.close()


def test_classify():
    assert classify(429) == "rate_limited"
    assert classify(403) == "blocked"
    assert classify(None, "JobTeaser security challenge: complete it manually") == "blocked"
    assert classify(None, "Parser changed") == "error"


def test_summary_counts_outcomes_gaps_and_outages(store):
    log = store.checks
    t0 = 1_800_000_000.0
    log.record("linkedin", "ok", fetched=10, new=2, now=t0)
    log.record("linkedin", "ok", fetched=10, new=0, now=t0 + 60)
    for i in range(5):
        log.record("linkedin", "rate_limited", status_code=429, error="429", now=t0 + 120 + i)
    log.record("linkedin", "ok", fetched=10, new=1, now=t0 + 60 + OUTAGE_SECONDS + 300)
    report = log.summary(hours=24, now=t0 + 60 + OUTAGE_SECONDS + 400)
    row = report["sources"][0]
    assert row["source"] == "linkedin"
    assert (row["checks"], row["ok"], row["rate_limited"]) == (8, 3, 5)
    assert row["new"] == 3
    assert row["success_rate"] == pytest.approx(3 / 8, abs=0.001)
    assert row["max_seconds_without_ok"] == OUTAGE_SECONDS + 300
    assert row["down_seconds"] == OUTAGE_SECONDS + 300
    assert len(row["outages"]) == 1 and not row["outages"][0]["ongoing"]
    assert row["top_errors"][0] == ("HTTP 429", 5)
    hourly = log.hourly("linkedin", 24, now=t0 + 4000)
    assert sum(h["ok"] for h in hourly) == 3
    assert sum(h["rate_limited"] for h in hourly) == 5


def test_ongoing_outage_is_reported(store):
    t0 = 1_800_000_000.0
    store.checks.record("jobteaser", "ok", now=t0)
    store.checks.record("jobteaser", "error", error="timeout", now=t0 + 30)
    row = store.checks.summary(hours=24, now=t0 + 3600)["sources"][0]
    assert row["outages"][-1]["ongoing"] is True
    assert row["down_seconds"] == 3600


async def test_monitor_records_each_check(store):
    search = store.add_search(
        SearchInput(name="Cloud", source="hellowork", keywords="cloud", interval_seconds=30), 1
    )

    async def fails(client, config):
        raise SourceError("Source access restricted (HTTP 429)", 60, status_code=429)

    monitor = Monitor(store, Settings(), fetcher=fails)
    await monitor.scan(search)

    async def works(client, config):
        return []

    monitor.fetcher = works
    await monitor.scan(search)
    checks = store.checks.recent("hellowork")
    assert [c["outcome"] for c in checks] == ["ok", "rate_limited"]
    assert checks[1]["status_code"] == 429
    assert checks[0]["fetched"] == 0 and checks[0]["duration_ms"] is not None


def _login(client, username, password):
    response = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    )
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_check_history_api_is_admin_only(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        app.state.store.checks.record("linkedin", "ok", fetched=3, new=1)
        app.state.store.checks.record("linkedin", "rate_limited", status_code=429)
        admin = _login(client, "admin", "admin@")
        summary = client.get("/api/admin/source-checks?hours=24", headers=admin).json()
        row = summary["sources"][0]
        assert (row["source"], row["ok"], row["rate_limited"]) == ("linkedin", 1, 1)
        detail = client.get("/api/admin/source-checks/linkedin", headers=admin).json()
        assert [c["outcome"] for c in detail["checks"]] == ["rate_limited", "ok"]
        assert detail["hourly"] and detail["summary"]["checks"] == 2
        assert client.get("/api/admin/source-checks/nope", headers=admin).status_code == 404
        client.post("/api/users", json={"username": "bob", "password": "bob-password-1"},
                    headers=admin)
        bob = _login(client, "bob", "bob-password-1")
        assert client.get("/api/admin/source-checks", headers=bob).status_code == 403
