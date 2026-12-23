"""Turning Telegram alerts on or off for one saved search."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.store import Store
from tests.test_api import login_headers


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "alerts.sqlite3"))
    yield database
    database.close()


def add(store, name, keywords="devops"):
    return store.add_search(SearchInput(name=name, source="linkedin", keywords=keywords))["id"]


def scan(store, search_id, *numbers, title="Ingénieur DevOps"):
    config = SearchInput.model_validate(store.search(search_id)).for_source("linkedin")
    jobs = [
        Job("linkedin", n, title, f"Company {n}", "Paris", f"https://x.test/{n}") for n in numbers
    ]
    return store.record_scan(search_id, config, jobs, 1)


def statuses(store):
    return {job["key"].split(":")[1]: job["status"] for job in store.jobs()}


def test_search_with_alerts_off_keeps_finding_offers_without_sending(store):
    search = add(store, "quiet")
    assert store.search(search)["telegram_alerts"] is True
    assert store.set_search_alerts(search, False)["telegram_alerts"] is False
    assert scan(store, search, "1") == 0
    assert statuses(store) == {"1": "muted"}
    assert store.next_delivery() is None
    assert store.summary()["found_24h"] == 1


def test_turning_alerts_back_on_sends_only_new_offers(store):
    search = add(store, "quiet")
    store.set_search_alerts(search, False)
    scan(store, search, "1")
    store.set_search_alerts(search, True)
    assert scan(store, search, "1", "2") == 1
    assert statuses(store) == {"1": "muted", "2": "pending"}


@pytest.mark.parametrize("quiet_first", [True, False])
def test_offer_is_sent_when_another_search_with_alerts_on_finds_it(store, quiet_first):
    quiet, loud = add(store, "quiet"), add(store, "loud")
    store.set_search_alerts(quiet, False)
    for search in (quiet, loud) if quiet_first else (loud, quiet):
        scan(store, search, "1")
    assert statuses(store) == {"1": "pending"}


def test_near_miss_of_a_loud_search_is_still_sent_after_it_widens(store):
    quiet, loud = add(store, "quiet", "platform"), add(store, "loud", "devops kubernetes")
    store.set_search_alerts(quiet, False)
    title = "Platform Engineer"
    scan(store, loud, "1", title=title)
    store.db.execute("UPDATE user_job_state SET status='near_miss'")
    store.db.commit()
    scan(store, quiet, "1", title=title)
    assert statuses(store) == {"1": "muted"}
    store.add_synonyms(loud, ["platform"], 1)
    assert scan(store, loud, "1", title=title) == 1
    assert statuses(store) == {"1": "pending"}


def test_turning_alerts_off_drops_its_queue_but_not_shared_offers(store):
    quiet, loud = add(store, "quiet"), add(store, "loud")
    scan(store, quiet, "1", "2", "3")
    scan(store, loud, "2")
    store.delivery_sent(1, "linkedin:3", 5)
    store.set_search_alerts(quiet, False)
    assert statuses(store) == {"1": "muted", "2": "pending", "3": "sent"}
    # A send that was already running and failed must not requeue the offer.
    store.delivery_failed(1, "linkedin:1", "timeout", 0)
    store.set_search_alerts(quiet, True)
    scan(store, quiet, "1")
    assert statuses(store)["1"] == "muted"


def test_setting_survives_edits_and_leaves_the_schedule_alone(store):
    search = add(store, "quiet")
    scan(store, search, "1")
    before = store.search(search)["next_check"]
    store.set_search_alerts(search, False)
    assert store.search(search)["next_check"] == before
    store.update_search(
        search, SearchInput(name="renamed", source="linkedin", keywords="cloud")
    )
    assert store.search(search)["telegram_alerts"] is False


def test_api_changes_only_your_own_search(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        headers = login_headers(client, password="admin@")
        config = {"name": "Cloud", "source": "hellowork", "keywords": "cloud"}
        search = client.post("/api/searches", json=config, headers=headers).json()
        path = f"/api/searches/{search['id']}/telegram"
        response = client.put(path, json={"enabled": False}, headers=headers)
        assert response.status_code == 200 and response.json()["telegram_alerts"] is False
        listed = client.get("/api/status", headers=headers).json()["searches"][0]
        assert listed["telegram_alerts"] is False
        app.state.store.add_user("other", "a-long-password")
        other = login_headers(client, "other", "a-long-password")
        assert client.put(path, json={"enabled": True}, headers=other).status_code == 404
