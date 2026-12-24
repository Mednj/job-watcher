import json
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient

from app import activity, insights
from app.config import Settings
from app.main import create_app
from app.store import Store

NOW = datetime(2026, 12, 24, 14, 10, 30, tzinfo=ZoneInfo("Europe/Paris")).timestamp()


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "insights.sqlite3"))
    yield database
    database.close()


@pytest.mark.parametrize("hours", insights.WINDOWS)
def test_timeline_puts_each_check_in_its_slice(store, hours):
    size = insights.WINDOWS[hours][0]
    store.checks.record("hellowork", "ok", fetched=9, new=2, duration_ms=500, now=NOW - 5)
    store.checks.record("hellowork", "blocked", status_code=403, duration_ms=100, now=NOW - 4)
    store.checks.record("hellowork", "ok", new=7, now=NOW - hours * 3600 - 3 * size)
    data = insights.checks_timeline(store.db, hours, now=NOW)
    assert data["since"] % size == 0
    assert data["since"] + data["count"] * size > NOW
    (source,) = data["sources"]
    assert len(source["ok"]) == data["count"]
    assert (source["ok"][-1], source["blocked"][-1], source["new"][-1]) == (1, 1, 2)
    assert sum(source["ok"]) == 1
    assert (source["duration_ms"][-1], source["timed"][-1]) == (600, 2)
    assert source["last"]["outcome"] == "blocked"
    assert data["previous"]["hellowork"]["new"] == 7


def test_log_returns_the_checks_behind_a_slice(store):
    for second in range(10):
        store.checks.record("wttj", "ok", now=NOW + second)
    store.checks.record("apec", "error", error="Parser changed", now=NOW + 3)
    log = insights.checks_log(store.db, "wttj", NOW + 2, NOW + 8, limit=4)
    assert log["total"] == 6
    assert [check["at"] - NOW for check in log["checks"]] == [7, 6, 5, 4]
    assert insights.checks_log(store.db)["total"] == 11


def test_activity_report_counts_days_hours_features_and_funnel(store):
    db = store.db
    activity.touch(db, 1, "Europe/Paris", NOW - 30)
    activity.record(db, 1, "opened", {"title": "Dev"}, now=NOW)
    activity.record(db, 1, "feed_query", {"query": "java"}, now=NOW - 86400)
    activity.record(db, 1, "opened", now=NOW - 20 * 86400)
    activity.mcp_call(db, 1, "/api/jobs", "Europe/Paris", now=NOW)
    for key, opened, applied in (("a", NOW, 1), ("b", NOW, 0), ("c", None, 0)):
        db.execute(
            "INSERT INTO jobs(key,source,payload,first_seen,last_seen,status) "
            "VALUES (?,'wttj',?,?,?,'sent')", (key, json.dumps({}), NOW, NOW),
        )
        db.execute(
            "INSERT INTO user_job_state(user_id,job_key,status,sent_at,opened_at,applied) "
            "VALUES (1,?,'sent',?,?,?)", (key, NOW - 60, opened, applied),
        )
    db.commit()
    report = insights.activity_report(db, 7, now=NOW)
    assert len(report["days"]) == 7
    assert report["days"][-1] == {
        "day": "2026-12-24", "active": 1, "minutes": 1, "logins": 0, "opened": 1, "applied": 0,
    }
    assert report["week"][3][14] == 2  # Thursday, 2 pm: the offer and the first MCP use.
    assert {item["name"]: item["count"] for item in report["features"]} == {
        "Opening offers": 1, "Searching the feed": 1, "AI assistant requests": 1,
    }
    assert report["funnel"] == {"sent": 3, "opened": 2, "applied": 1}
    assert [user["id"] for user in report["online"]] == [1]
    assert insights.activity_report(db, 7, now=NOW + 600)["online"] == []
    assert insights.activity_feed(db)[0]["username"] == "admin"


def test_reports_are_for_administrators_and_cannot_write(tmp_path):
    path = str(tmp_path / "api.sqlite3")
    with TestClient(create_app(Settings(database=path), run_monitor=False)) as client:
        login = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        admin = {"Authorization": "Bearer " + login.json()["token"]}
        assert client.post(
            "/api/users", headers=admin,
            json={"username": "bob", "password": "secret-pass-1", "role": "user"},
        ).status_code in (200, 201)
        login = client.post(
            "/api/auth/login", json={"username": "bob", "password": "secret-pass-1"}
        )
        bob = {"Authorization": "Bearer " + login.json()["token"]}
        for url in ("checks-timeline?hours=24", "checks-log", "activity-report?days=30"):
            assert client.get(f"/api/admin/{url}", headers=admin).status_code == 200, url
            assert client.get(f"/api/admin/{url}", headers=bob).status_code == 403, url
        assert client.get("/api/admin/checks-timeline?hours=5", headers=admin).status_code == 422
        assert client.get("/api/admin/activity-report?days=8", headers=admin).status_code == 422
    with insights.connect(path) as db, pytest.raises(Exception, match="readonly"):
        db.execute("INSERT INTO user_presence VALUES (1,'2026-01-01',1,?,?)", (time.time(),) * 2)
