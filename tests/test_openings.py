"""The first screen of an account is answered from memory."""

import time

import pytest
from fastapi.testclient import TestClient

from app import activity, prepared
from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.store import Store

FIRST = "/api/jobs?limit=50&offset=0&sort=discovered_desc"


@pytest.fixture
def site(tmp_path):
    settings = Settings(database=str(tmp_path / "open.sqlite3"), access_token="test")
    app = create_app(settings, run_monitor=False)
    with TestClient(app) as client:
        store = app.state.store
        config = SearchInput(name="Java", keywords="java", sources=["wttj"])
        search = store.add_search(config)["id"]
        jobs = [
            Job("wttj", str(n), f"Java {n}", "X", "Paris", f"https://x.test/{n}")
            for n in range(60)
        ]
        store.record_scan(search, config.for_source("wttj"), jobs, 1)
        activity.touch(store.db, 1, "Europe/Paris")
        yield app, client, {"authorization": "Bearer " + store.create_session(1)}


def test_the_prepared_screen_is_the_current_one_without_reading(site, monkeypatch):
    app, client, headers = site
    now = client.get(FIRST, headers=headers)
    status = client.get("/api/status", headers=headers).json()
    app.state.openings.prepare()

    def no_reading(*_args, **_kwargs):
        raise AssertionError("read the database")

    # Only the session is looked up.
    for work in ("jobs", "searches", "summary"):
        monkeypatch.setattr(Store, work, no_reading)
    ready = client.get(FIRST + "&ready=1", headers=headers)
    assert ready.json() == now.json() and len(ready.json()) == 50
    assert ready.headers["X-Total-Count"] == now.headers["X-Total-Count"] == "60"
    ready_status = client.get("/api/status?ready=1", headers=headers).json()
    assert ready_status["searches"] == status["searches"]
    assert ready_status["user"] == status["user"]


def test_other_views_ignore_the_prepared_screen(site):
    app, client, headers = site
    app.state.openings.screens[1] = (time.monotonic(), {"status": {}, "jobs": [], "total": 0})
    assert client.get(FIRST + "&ready=1", headers=headers).json() == []
    for url in (FIRST, FIRST + "&ready=1&q=Java", FIRST + "&ready=1&source=wttj",
                "/api/jobs?limit=20&ready=1", "/api/jobs?limit=50&offset=5&ready=1"):
        assert client.get(url, headers=headers).json(), url


def test_a_change_by_the_account_drops_its_copy_only(site):
    app, client, headers = site
    openings = app.state.openings
    other = app.state.store.add_user("other", "test-password-only")
    activity.touch(app.state.store.db, other["id"], "Europe/Paris")
    openings.prepare()
    assert set(openings.screens) == {1, other["id"]}
    assert openings.get(other["id"])["jobs"] == []  # Never someone else's offers.
    assert client.post("/api/jobs/wttj:1/opened", headers=headers).status_code < 300
    assert openings.get(1) is None and openings.get(other["id"])


def test_a_screen_built_during_a_change_is_not_kept(site):
    app, _client, _headers = site

    def build(_store, user):
        openings.changed(user["id"])
        return {"jobs": ["old"]}

    openings = prepared.Openings(app.state.store, build)
    openings.prepare()
    assert openings.get(1) is None


def test_old_copies_and_absent_accounts_are_not_served(site):
    app, _client, _headers = site
    openings = app.state.openings
    openings.prepare()
    when, screen = openings.screens[1]
    openings.screens[1] = (when - 3600, screen)
    assert openings.get(1) is None
    with app.state.store.db:
        app.state.store.db.execute("UPDATE user_presence SET last_at=last_at-8*86400")
    openings.prepare()
    assert openings.screens == {}
