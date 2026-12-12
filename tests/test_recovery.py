"""Failure alerts, shorter backoff, and reading past the first result page."""

import httpx
import pytest

from app.config import Settings
from app.health import HealthReporter, daily_message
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
    monitor = Monitor(store, Settings(**settings), fetcher=fetcher)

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
    assert monitor.waits == [Settings().source_gap] * 2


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


# --- Fix 1: Telegram health alerts ----------------------------------------------------


@pytest.fixture
def telegram(store):
    store.save_telegram_settings(1, "123:test-token", "42")
    return store


def reporter(store, sent, settings=None, fetcher=None):
    monitor = Monitor(store, settings or Settings(daily_report_hour=23), fetcher=fetcher)

    async def capture(user_id, message):
        sent.append(message)
        return True

    monitor.send_to_user = capture
    return monitor, HealthReporter(monitor)


async def failing(client, search, offset=0):
    raise SourceError("Source returned HTTP 503")


async def test_failure_alert_after_threshold_once_then_recovery(telegram, clock):
    store = telegram
    search = store.add_search(config(interval_seconds=60))
    sent = []
    monitor, health = reporter(store, sent, fetcher=failing)
    health.started_at = clock[0]
    await monitor.scan(search)
    assert await health.check() == []  # A single failure is not yet an outage.
    clock[0] += 601
    assert await health.check() == [(1, "failure", "linkedin")]
    assert "LinkedIn checks are failing" in sent[0] and "HTTP 503" in sent[0]
    clock[0] += 600
    await monitor.scan(search)
    assert await health.check() == []  # Not repeated while the outage lasts.

    # Alert state survives a restart, so recovery is still announced.
    path = store.db.execute("PRAGMA database_list").fetchone()[2]
    restarted = Store(path)
    monitor, health = reporter(restarted, sent, fetcher=Board(10))
    await monitor.scan(restarted.search(search["id"]))
    assert await health.check() == [(1, "recovery", "linkedin")]
    assert "LinkedIn has recovered" in sent[-1] and "20 min" in sent[-1]
    assert await health.check() == []
    restarted.close()


async def test_short_failure_sends_nothing(telegram, clock):
    store = telegram
    search = store.add_search(config())
    sent = []
    monitor, health = reporter(store, sent, fetcher=failing)
    await monitor.scan(search)
    clock[0] += 120
    monitor.fetcher = Board(10)
    await monitor.scan(search)
    clock[0] += 600
    assert await health.check() == [] and sent == []


async def test_stalled_checks_are_reported(telegram, clock):
    store = telegram
    store.add_search(config(interval_seconds=60))
    sent = []
    monitor, health = reporter(store, sent)
    health.started_at = clock[0]
    clock[0] += 300
    assert await health.check() == []
    clock[0] += 400  # Overdue for over ten minutes without any recorded error.
    assert await health.check() == [(1, "failure", "linkedin")]
    assert "stalled" in sent[0]


async def test_cooldown_is_not_a_stall(telegram, clock):
    store = telegram
    store.add_search(config(interval_seconds=60))
    sent = []
    monitor, health = reporter(store, sent)
    health.started_at = clock[0]
    store.save_source_pacing("linkedin", 30, 0, clock[0] + 3600)
    store.set_source_ready("linkedin", clock[0] + 3600)
    clock[0] += 1800
    assert await health.check() == []


async def test_paused_searches_and_known_unavailable_sources_are_ignored(telegram, clock):
    store = telegram
    store.add_search(config(enabled=False))
    restricted = store.add_search(config("apec"))
    store.record_failure(restricted["id"], "APEC unavailable", 3600, "apec")
    sent = []
    _, health = reporter(store, sent)
    health.started_at = clock[0]
    clock[0] += 7200
    assert await health.check() == []


async def test_daily_report_once_per_day(telegram, clock):
    store = telegram
    search = store.add_search(config())
    sent = []
    monitor, health = reporter(store, sent, Settings(daily_report_hour=0), Board(10))
    await monitor.scan(search)
    result = await health.check()
    assert result == [(1, "daily", None)]
    assert "all 1 sources OK" in sent[0] and "10 new offers found" in sent[0]
    assert await health.check() == []
    clock[0] += 86400
    assert (1, "daily", None) in await health.check()


async def test_daily_report_lists_problems(telegram, clock):
    store = telegram
    search = store.add_search(config(sources=["linkedin", "hellowork", "apec"]))
    sent = []
    monitor, health = reporter(store, sent, Settings(daily_report_hour=0), failing)
    health.started_at = clock[0]
    await monitor.scan({**search, "source": "linkedin"})
    clock[0] += 3600
    monitor.fetcher = Board(10)
    await monitor.scan({**search, "source": "hellowork"})
    message = daily_message(
        store, monitor, 1, clock[0], 600, health.started_at
    )
    assert "1 of 2 sources need attention" in message
    assert "LinkedIn: failing for 1 h" in message
    assert "Not monitorable right now: APEC" in message


async def test_users_without_telegram_are_skipped(store, clock):
    search = store.add_search(config())
    sent = []
    monitor, health = reporter(store, sent, Settings(daily_report_hour=0), failing)
    await monitor.scan(search)
    clock[0] += 3600
    assert await health.check() == [] and sent == []


async def test_failed_send_is_retried_later(telegram, clock):
    store = telegram
    search = store.add_search(config())
    attempts = []
    monitor = Monitor(store, Settings(daily_report_hour=23), fetcher=failing)

    async def flaky(user_id, message):
        attempts.append(message)
        return len(attempts) > 1

    monitor.send_to_user = flaky
    health = HealthReporter(monitor)
    health.started_at = clock[0]
    await monitor.scan(search)
    clock[0] += 700
    assert await health.check() == []
    assert await health.check() == [(1, "failure", "linkedin")]


async def test_send_to_user_uses_the_accounts_bot(telegram, clock):
    store = telegram
    requests = []

    def handler(request):
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})

    monitor = Monitor(store, Settings())
    monitor.telegram_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    assert await monitor.send_to_user(1, "<b>hello</b>")
    assert "bot123:test-token" in str(requests[0].url)
    assert not await monitor.send_to_user(1, "again")  # Telegram pacing gate.
    await monitor.telegram_client.aclose()
