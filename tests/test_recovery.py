"""Failure alerts, shorter backoff, and reading past the first result page."""

import httpx
import pytest

from app.config import Settings
from app.health import HealthReporter, daily_event
from app.models import Job, SearchInput
from app.monitor import Monitor
from app.providers import fetch_extended
from app.sources import PageJobs, SourceError, fetch_jobs, search_url
from app.store import FAILURE_BACKOFF_CAP_SECONDS, Store


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "recovery.sqlite3"))
    yield database
    database.close()


def config(source="linkedin", **kwargs):
    return SearchInput(name="Cloud", source=source, keywords="cloud", **kwargs)


def job(number, source="linkedin"):
    return Job(
        source, str(number), "Cloud engineer", "Example", "Paris", f"https://x.test/{number}"
    )


def page(numbers, offset, size=10):
    jobs = [job(n) for n in numbers]
    return PageJobs(jobs, [j.key for j in jobs], len(jobs) >= size, offset + len(jobs))


class Board:
    """A newest-first listing; `publish` adds offers to the top."""

    def __init__(self, count):
        self.ids = list(range(count, 0, -1))
        self.requests = []

    def publish(self, count):
        top = self.ids[0]
        self.ids = list(range(top + count, top, -1)) + self.ids

    async def __call__(self, client, search, offset=0):
        self.requests.append(offset)
        return page(self.ids[offset : offset + 10], offset)


def monitor_for(store, fetcher, **settings):
    monitor = Monitor(store, Settings(**{"linkedin_budget": 180, **settings}), fetcher=fetcher)

    async def no_wait(seconds):
        monitor.waits.append(seconds)

    monitor.waits = []
    monitor.sleep = no_wait
    return monitor


# --- Fix 2: retry backoff -------------------------------------------------------------


def test_ordinary_failures_retry_within_ten_minutes(store, clock):
    search = store.add_search(config(interval_seconds=300))
    delays = [store.record_failure(search["id"], "HTTP 500") for _ in range(8)]
    assert FAILURE_BACKOFF_CAP_SECONDS == 600
    assert max(delays) == 600
    assert delays[0] == 600  # 300 s interval doubled is already at the cap.


def test_explicit_retry_after_still_waits_as_long_as_requested(store, clock):
    search = store.add_search(config())
    assert store.record_failure(search["id"], "HTTP 429", retry_after=3600) == 3600


# --- Fix 3: pagination and catch-up ---------------------------------------------------


async def test_first_scan_reads_one_page_and_steady_state_stays_on_one_page(store, clock):
    board = Board(60)
    search = store.add_search(config())
    monitor = monitor_for(store, board)
    await monitor.scan(search)
    assert board.requests == [0]
    board.publish(3)
    await monitor.scan(search)
    assert board.requests == [0, 0]
    assert monitor.waits == []


async def test_catch_up_reads_pages_until_already_seen_offers(store, clock):
    board = Board(60)
    search = store.add_search(config())
    monitor = monitor_for(store, board)
    await monitor.scan(search)
    board.publish(25)  # e.g. after downtime: the whole first page is unseen.
    await monitor.scan(search)
    assert board.requests == [0, 0, 10, 20]
    # 25 new offers plus the 10 baseline offers are now known; nothing was missed.
    keys = {row["key"] for row in store.jobs(limit=500)}
    assert {f"linkedin:{n}" for n in range(61, 86)} <= keys
    # Extra pages wait for the normal source gap.
    assert monitor.waits == [Settings(linkedin_budget=180).linkedin_gap] * 2


async def test_catch_up_is_capped(store, clock):
    board = Board(10)
    search = store.add_search(config())
    monitor = monitor_for(store, board, max_pages=3)
    await monitor.scan(search)
    board.publish(200)
    await monitor.scan(search)
    assert board.requests == [0, 0, 10, 20]


async def test_error_on_extra_page_keeps_first_page_and_honors_restriction(store, clock):
    board = Board(30)
    search = store.add_search(config())

    async def fetch(client, search, offset=0):
        if offset:
            raise SourceError("Rate limited", 900, status_code=429)
        return await board(client, search, offset)

    monitor = monitor_for(store, fetch)
    await monitor.scan(search)
    board.publish(15)
    await monitor.scan(search)
    current = store.search(search["id"])
    assert current["error"] is None and current["failures"] == 0
    assert "linkedin:45" in {row["key"] for row in store.jobs(limit=500)}
    assert monitor.source_status("linkedin")["cooldown_until"] >= clock[0] + 900


async def test_source_ignoring_offset_does_not_loop(store, clock):
    calls = []

    async def same_page(client, search, offset=0):
        calls.append(offset)
        start = 100 * len(calls) if len(calls) <= 2 else 200
        return page(range(start, start + 10), offset)

    search = store.add_search(config())
    monitor = monitor_for(store, same_page)
    await monitor.scan(search)
    await monitor.scan(search)
    assert len(calls) == 3


async def test_plain_list_fetchers_are_single_page(store, clock):
    calls = []

    async def fetch(client, search):
        calls.append(1)
        return [job(len(calls))]

    search = store.add_search(config())
    monitor = monitor_for(store, fetch)
    await monitor.scan(search)
    await monitor.scan(search)
    assert len(calls) == 2


def test_changed_keywords_reset_the_catch_up_boundary(store):
    search = store.add_search(config())
    store.mark_seen(search["id"], "linkedin", ["linkedin:1"])
    store.update_search(search["id"], SearchInput(name="Cloud", keywords="data"))
    assert not store.has_seen(search["id"], "linkedin")


def test_page_urls():
    assert "start=20" in search_url(config(), 20)
    assert "p=3" in search_url(config("hellowork"), 2)
    assert "p=" not in search_url(config("hellowork"))


async def test_france_travail_requests_the_next_range():
    seen = []

    def handler(request):
        seen.append(request.url.params["range"])
        return httpx.Response(200, text='<ul class="result-list"></ul>')

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        result = await fetch_extended(client, config("francetravail"), 20)
    assert seen == ["20-39"]
    assert result == [] and not result.has_more


async def test_past_the_last_page_is_empty_not_an_error():
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(404))
    ) as client:
        assert await fetch_jobs(client, config("hellowork"), 3) == []
        with pytest.raises(SourceError):
            await fetch_jobs(client, config("hellowork"))


# --- Fix 1: health monitoring (events for admins, never users' Telegram) -------------


@pytest.fixture
def telegram(store):
    store.save_telegram_settings(1, "123:test-token", "42")
    return store


def reporter(store, settings=None, fetcher=None):
    monitor = Monitor(store, settings or Settings(daily_report_hour=23), fetcher=fetcher)
    return monitor, HealthReporter(monitor)


def kinds(events):
    return [(event["kind"], event["source"]) for event in events]


async def failing(client, search, offset=0):
    raise SourceError("Source returned HTTP 503")


async def test_health_never_messages_user_telegram(telegram, clock):
    store = telegram
    search = store.add_search(config(interval_seconds=60))
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    monitor, health = reporter(store, Settings(daily_report_hour=0), failing)
    monitor.telegram_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    health.started_at = clock[0]
    await monitor.scan(search)
    clock[0] += 3600
    published = await health.check()
    assert {kind for kind, _ in kinds(published)} == {"source_failing", "daily_summary"}
    assert requests == []
    assert not hasattr(monitor, "send_to_user")
    await monitor.telegram_client.aclose()


async def test_failure_event_after_threshold_once_then_recovery(telegram, clock):
    store = telegram
    search = store.add_search(config(interval_seconds=60))
    monitor, health = reporter(store, fetcher=failing)
    health.started_at = clock[0]
    await monitor.scan(search)
    assert await health.check() == []  # A single failure is not yet an outage.
    clock[0] += 601
    published = await health.check()
    assert kinds(published) == [("source_failing", "linkedin")]
    assert published[0]["severity"] == "critical"
    assert "LinkedIn checks are failing" == published[0]["title"]
    assert "HTTP 503" in published[0]["detail"]
    clock[0] += 600
    await monitor.scan(search)
    assert await health.check() == []  # Not repeated while the outage lasts.

    # Incident state survives a restart, so the recovery is still recorded.
    path = store.db.execute("PRAGMA database_list").fetchone()[2]
    restarted = Store(path)
    monitor, health = reporter(restarted, fetcher=Board(10))
    await monitor.scan(restarted.search(search["id"]))
    published = await health.check()
    assert kinds(published) == [("source_recovered", "linkedin")]
    assert "20 min" in published[0]["detail"]
    assert await health.check() == []
    stream = restarted.monitor_events()
    assert [e["kind"] for e in stream] == ["source_recovered", "source_failing"]
    assert [e["kind"] for e in restarted.monitor_events(after=stream[1]["id"])] == [
        "source_recovered"
    ]
    restarted.close()


async def test_issues_are_merged_across_accounts(store, clock):
    alice = store.add_user("alice", "alice-test-password")
    first = store.add_search(config())
    second = store.add_search(config(), alice["id"])
    monitor, health = reporter(store, fetcher=failing)
    health.started_at = clock[0]
    await monitor.scan(first)
    await monitor.scan(second)
    clock[0] += 700
    published = await health.check()
    assert kinds(published) == [("source_failing", "linkedin")]
    assert "all searches" in published[0]["detail"]


async def test_short_failure_records_nothing(store, clock):
    search = store.add_search(config())
    monitor, health = reporter(store, fetcher=failing)
    await monitor.scan(search)
    clock[0] += 120
    monitor.fetcher = Board(10)
    await monitor.scan(search)
    clock[0] += 600
    assert await health.check() == []


async def test_stalled_checks_are_reported(store, clock):
    store.add_search(config(interval_seconds=60))
    monitor, health = reporter(store)
    health.started_at = clock[0]
    clock[0] += 300
    assert await health.check() == []
    # Overdue for two LinkedIn rounds (2 x 30 min) without any recorded error.
    clock[0] += 3400
    published = await health.check()
    assert kinds(published) == [("source_stalled", "linkedin")]


async def test_cooldown_is_not_a_stall(store, clock):
    store.add_search(config(interval_seconds=60))
    _, health = reporter(store)
    health.started_at = clock[0]
    store.save_source_pacing("linkedin", 30, 0, clock[0] + 3600)
    store.set_source_ready("linkedin", clock[0] + 3600)
    clock[0] += 1800
    assert await health.check() == []


async def test_paused_searches_and_known_unavailable_sources_are_ignored(store, clock):
    store.add_search(config(enabled=False))
    restricted = store.add_search(config("apec"))
    store.record_failure(restricted["id"], "APEC unavailable", 3600, "apec")
    _, health = reporter(store)
    health.started_at = clock[0]
    clock[0] += 7200
    assert await health.check() == []


async def test_daily_summary_once_per_day(store, clock):
    search = store.add_search(config())
    monitor, health = reporter(store, Settings(daily_report_hour=0), Board(10))
    await monitor.scan(search)
    published = await health.check()
    assert kinds(published) == [("daily_summary", None)]
    assert published[0]["title"] == "Daily check: all 1 sources OK"
    assert "10 new offers found" in published[0]["detail"]
    assert await health.check() == []
    clock[0] += 86400
    assert ("daily_summary", None) in kinds(await health.check())


async def test_daily_summary_lists_problems(store, clock):
    search = store.add_search(config(sources=["linkedin", "hellowork", "apec"]))
    monitor, health = reporter(store, Settings(daily_report_hour=0), failing)
    health.started_at = clock[0]
    await monitor.scan({**search, "source": "linkedin"})
    clock[0] += 3600
    monitor.fetcher = Board(10)
    await monitor.scan({**search, "source": "hellowork"})
    event = daily_event(store, monitor, clock[0], 600, health.started_at)
    assert event["title"] == "Daily check: 1 of 2 sources need attention"
    assert "LinkedIn (failing for 1 h)" in event["detail"]
    assert event["severity"] == "warning"


async def test_sinks_receive_events_and_a_failing_sink_is_contained(store, clock):
    search = store.add_search(config())
    monitor, health = reporter(store, fetcher=failing)
    health.started_at = clock[0]
    received = []

    async def broken(event):
        raise RuntimeError("bot offline")

    async def collect(event):
        received.append(event)

    health.sinks = [broken, collect]
    await monitor.scan(search)
    clock[0] += 700
    published = await health.check()
    assert received == published and received[0]["id"] > 0


def test_monitoring_api_is_admin_only(tmp_path):
    from fastapi.testclient import TestClient

    from app.main import create_app

    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post(
            "/api/auth/login", json={"username": "admin", "password": "admin@"}
        ).json()["token"]
        admin = {"Authorization": f"Bearer {token}"}
        store = app.state.store
        first = store.append_event(
            {"kind": "source_failing", "severity": "critical", "source": "linkedin",
             "title": "LinkedIn checks are failing", "detail": "x"}
        )
        store.open_incident("linkedin", "failing", 1.0)
        second = store.append_event(
            {"kind": "daily_summary", "severity": "info", "title": "Daily check", "data": {"a": 1}}
        )
        latest = client.get("/api/monitoring/events", headers=admin).json()
        assert [e["id"] for e in latest["events"]] == [second, first]
        assert latest["events"][0]["data"] == {"a": 1}
        assert latest["open_incidents"][0]["source"] == "linkedin"
        newer = client.get(f"/api/monitoring/events?after={first}", headers=admin).json()
        assert [e["id"] for e in newer["events"]] == [second] and newer["last_id"] == second

        client.post("/api/users", json={"username": "bob", "password": "bob-password-1"},
                    headers=admin)
        bob = client.post(
            "/api/auth/login", json={"username": "bob", "password": "bob-password-1"}
        ).json()["token"]
        response = client.get(
            "/api/monitoring/events", headers={"Authorization": f"Bearer {bob}"}
        )
        assert response.status_code == 403
