"""Pages must not wait for each other: reads stay small and off the shared event loop."""

import sqlite3
import time

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.health import source_issues, system_issues
from app.main import create_app
from app.models import SearchInput
from app.monitor import Monitor
from app.store import Store

SOURCES = ["linkedin", "hellowork", "wttj", "airbus", "sanofi"]


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "speed.sqlite3"))
    yield database
    database.close()


def search(name="Java", **values):
    return SearchInput(name=name, keywords="java", contract="Stage", sources=SOURCES, **values)


def statements(store, work):
    seen = []
    store.db.set_trace_callback(seen.append)
    try:
        work()
    finally:
        store.db.set_trace_callback(None)
    return len(seen)


def test_reading_searches_does_not_cost_more_with_more_accounts(store):
    first = store.add_search(search())["id"]
    monitor = Monitor(store, Settings())
    reads = {
        "one source": lambda: store.searches_for_source("airbus"),
        "one search": lambda: store.search(first),
        "all of an account": lambda: store.searches(1),
        "website problems": lambda: source_issues(
            store, monitor, 1, time.time(), 600, time.time()
        ),
    }
    before = {name: statements(store, work) for name, work in reads.items()}
    for number in range(4):
        user = store.add_user(f"user{number}", "test-password-only")
        for index in range(3):
            store.add_search(search(f"S{index}"), user["id"])
    after = {name: statements(store, work) for name, work in reads.items()}
    # Only the owners' priority companies are read once per account.
    assert after["one source"] <= before["one source"] + 4
    for name in ("one search", "all of an account", "website problems"):
        assert after[name] == before[name], name


def test_searches_for_source_matches_the_full_searches(store):
    alice = store.add_user("alice", "test-password-only")
    store.add_priority_company("Airbus", alice["id"])
    mine = store.add_search(search())["id"]
    hers = store.add_search(search("Hers", enabled=False), alice["id"])["id"]
    store.record_failure(hers, "Refused", None, "airbus")
    rows = store.searches_for_source("airbus")
    assert [row["id"] for row in rows] == [mine, hers]
    for row in rows:
        full = store.search(row["id"])
        state = next(x for x in full.pop("source_statuses") if x["source"] == "airbus")
        assert row == {**full, **state}
    assert rows[1]["priority_companies"] == ["airbus"]
    assert store.searches_for_source("airbus", alice["id"]) == rows[1:]
    assert store.search(hers, 1) is None


def test_a_late_source_is_still_reported_as_stalled(store):
    store.add_search(search())
    now = time.time()
    issues, _ = system_issues(store, Monitor(store, Settings()), now, 600, now - 7200)
    assert {source: issue["kind"] for source, issue in issues.items()} == dict.fromkeys(
        SOURCES, "stalled"
    )
    issues, _ = system_issues(store, Monitor(store, Settings()), now, 600, now - 60)
    assert issues == {}


def test_reader_sees_new_data_and_cannot_write(store):
    with store.reader() as view:
        assert view.searches() == []
    store.add_search(search())
    with store.reader() as view:
        assert view.db is not store.db
        assert view.checks.db is view.db
        assert [item["name"] for item in view.searches()] == ["Java"]
        with pytest.raises(sqlite3.OperationalError):
            view.set_state("a", 1)


def test_heavy_pages_never_read_on_the_shared_connection(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "pages.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        login = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + login.json()["token"]}
        app.state.store.add_search(search())
        app.state.store.checks.record("wttj", "ok")
        for path, tables in {
            "status": ("search_sources", "source_pacing"),
            "jobs": ("user_job_state",),
            "source-performance": ("user_job_state",),
            "admin/source-checks": ("source_checks",),
            "admin/source-checks/wttj": ("source_checks",),
            "admin/activity": ("user_presence WHERE day",),
        }.items():
            seen = []
            app.state.store.db.set_trace_callback(seen.append)
            response = client.get(f"/api/{path}", headers=headers)
            app.state.store.db.set_trace_callback(None)
            assert response.status_code == 200, path
            assert not [sql for sql in seen if any(table in sql for table in tables)], path


def test_check_summary_reports_pauses_and_errors(store):
    now = 1_800_000_000
    for age, outcome, status, error in (
        (7000, "ok", None, None), (6900, "ok", None, None), (6000, "rate_limited", 429, "slow"),
        (5000, "ok", None, None), (4900, "error", None, "timeout"), (4800, "ok", None, None),
    ):
        store.checks.record(
            "wttj", outcome, status_code=status, error=error, new=1, now=now - age
        )
    (row,) = store.checks.summary(24, now=now)["sources"]
    assert (row["checks"], row["ok"], row["new"]) == (6, 4, 6)
    assert [(o["seconds"], o["ongoing"]) for o in row["outages"]] == [(1900, False), (4800, True)]
    assert (row["down_seconds"], row["max_seconds_without_ok"]) == (6700, 4800)
    assert row["avg_seconds_between_ok"] == 733.3
    assert dict(row["top_errors"]) == {"HTTP 429": 1, "timeout": 1}
    assert row["last_error"] == {
        "at": now - 4900, "outcome": "error", "status_code": None, "error": "timeout",
    }
