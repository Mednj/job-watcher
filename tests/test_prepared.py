"""The Monitoring page opens with reports that are already made."""

import asyncio

import pytest
from fastapi.testclient import TestClient

from app import freezes, insights, prepared
from app.config import Settings
from app.main import create_app
from app.store import Store


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "prepared.sqlite3"))
    yield database
    database.close()


def test_opening_reports_are_served_without_reading_the_database(store, monkeypatch):
    store.checks.record("wttj", "ok", new=1)
    reports = prepared.Prepared(store)
    spent, pause = reports.prepare()
    assert pause >= prepared.EVERY_SECONDS
    monkeypatch.setattr(insights, "connect", None)  # Any read would now fail.
    assert reports.summary(24, ready=True)["sources"][0]["checks"] == 1
    assert [row["source"] for row in reports.timeline(24, ready=True)["sources"]] == ["wttj"]
    with pytest.raises(TypeError):
        reports.summary(24)


def test_current_reports_never_come_from_the_prepared_copy(store):
    reports = prepared.Prepared(store)
    store.checks.record("wttj", "ok")
    reports.prepare()
    assert reports.summary(24)["sources"][0]["checks"] == 1
    store.checks.record("wttj", "ok")
    assert reports.summary(24)["sources"][0]["checks"] == 2


def test_an_old_report_is_read_again(store):
    reports = prepared.Prepared(store)
    store.checks.record("wttj", "ok")
    reports.prepare()
    store.checks.record("wttj", "ok")
    assert reports.summary(24, ready=True)["sources"][0]["checks"] == 1
    when, seconds, report = reports.reports["summary", 24]
    reports.reports["summary", 24] = (when - 3600, seconds, report)
    assert reports.summary(24, ready=True)["sources"][0]["checks"] == 2


@pytest.mark.asyncio
async def test_slow_answers_are_reported(monkeypatch):
    events = []

    async def publish(event):
        events.append(event)

    watch = freezes.FreezeWatch(publish)
    watch.answered("/api/jobs", 0.3)
    await watch._report_slow()
    assert events == []
    watch.answered("/api/status", 2.5)
    watch.answered("/api/status", 4)
    await watch._report_slow()
    watch.answered("/api/status", 9)
    await watch._report_slow()  # Waits for the next report.
    (event,) = events
    assert "/api/status: 4.0 s (2×)" in event["detail"]
    await asyncio.sleep(0)


def test_slow_requests_are_noted_by_route(tmp_path, monkeypatch):
    monkeypatch.setattr(freezes, "SLOW_ANSWER_SECONDS", 0)
    app = create_app(Settings(database=str(tmp_path / "slow.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = app.state.store.create_session(1)
        headers = {"authorization": "Bearer " + token}
        client.get("/api/admin/source-checks/wttj", headers=headers)
        assert list(app.state.monitor.freezes.slow) == ["/api/admin/source-checks/{source}"]


def test_one_websites_details_reuse_the_report_already_shown(tmp_path, monkeypatch):
    app = create_app(Settings(database=str(tmp_path / "one.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        store = app.state.store
        headers = {"authorization": "Bearer " + store.create_session(1)}
        store.checks.record("wttj", "ok")
        store.checks.record("hellowork", "error", error="Timed out")
        url = "/api/admin/source-checks/wttj"
        current = client.get(url + "?hours=24", headers=headers).json()
        app.state.monitor.prepared.prepare()

        def no_reading(*_args, **_kwargs):
            raise AssertionError("read the checks again")

        monkeypatch.setattr(type(store.checks), "summary", no_reading)
        detail = client.get(url + "?hours=96&report=24", headers=headers).json()
        assert detail["summary"]["source"] == "wttj"
        assert detail["summary"]["checks"] == current["summary"]["checks"] == 1
        assert len(detail["checks"]) == 1 and detail["hourly"]
        none = client.get("/api/admin/source-checks/linkedin?report=24", headers=headers).json()
        assert none["summary"] is None and none["checks"] == []
