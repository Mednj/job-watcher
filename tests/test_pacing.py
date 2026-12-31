import asyncio
import sqlite3
from datetime import UTC, datetime
from email.utils import format_datetime

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import SearchInput
from app.monitor import Monitor
from app.sources import SourceError, fetch_jobs
from app.store import Store


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "pacing.sqlite3"))
    yield database
    database.close()


def add_search(store, source="linkedin", user_id=1):
    return store.add_search(
        SearchInput(name="Pacing", source=source, keywords="cloud", interval_seconds=30), user_id
    )


async def test_rate_limit_is_shared_persistent_and_manual_check_cannot_bypass(store, clock):
    alice = store.add_user("alice", "alice-test-password")
    first = add_search(store)
    second = add_search(store, user_id=alice["id"])
    other = add_search(store, "hellowork")

    async def rate_limited(client, config):
        raise SourceError("Rate limited", 600, status_code=429)

    monitor = Monitor(store, Settings(linkedin_budget=180), fetcher=rate_limited)
    await monitor.scan(first)
    assert monitor.source_status("linkedin")["gap_seconds"] == 40
    assert monitor.source_status("linkedin")["cooldown_until"] == clock[0] + 600
    assert monitor.source_status("linkedin")["pacing_status"] == "cooling_down"
    assert monitor.source_status("hellowork")["gap_seconds"] == 15
    assert store.search(other["id"])["error"] is None
    store.request_check(second["id"], alice["id"])

    # A restarted monitor and connection keep both the cooldown and pacing.
    path = store.db.execute("PRAGMA database_list").fetchone()[2]
    restarted_store = Store(path)
    restarted = Monitor(restarted_store, Settings(linkedin_budget=180), fetcher=rate_limited)
    assert restarted.source_status("linkedin") == monitor.source_status("linkedin")

    calls = []

    async def must_not_run(client, config):
        calls.append(config)

    restarted.fetcher = must_not_run
    task = asyncio.create_task(restarted.source_loop("linkedin"))
    await asyncio.sleep(0)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert calls == []
    restarted_store.close()


async def test_repeated_limits_cap_gap_and_recovery_requires_consecutive_successes(store, clock):
    search = add_search(store)

    async def rate_limited(client, config):
        raise SourceError("Rate limited", 300, status_code=429)

    monitor = Monitor(store, Settings(linkedin_budget=180), fetcher=rate_limited)
    for expected in (40, 80, 120, 120):
        await monitor.scan(search)
        assert monitor.source_status("linkedin")["gap_seconds"] == expected
        clock[0] = monitor.source_status("linkedin")["next_request"]

    async def success(client, config):
        return []

    monitor.fetcher = success
    for _ in range(7):
        await monitor.scan(search)
        assert monitor.source_status("linkedin")["gap_seconds"] == 120
        clock[0] = monitor.source_status("linkedin")["next_request"]

    async def broken(client, config):
        raise SourceError("Unrecognized page")

    monitor.fetcher = broken
    await monitor.scan(search)
    monitor.fetcher = success
    for _ in range(7):
        await monitor.scan(search)
        assert monitor.source_status("linkedin")["gap_seconds"] == 120
        clock[0] = monitor.source_status("linkedin")["next_request"]
    await monitor.scan(search)
    assert monitor.source_status("linkedin")["gap_seconds"] == 90
    assert monitor.source_status("linkedin")["pacing_status"] == "recovering"
    for _ in range(80):
        clock[0] = monitor.source_status("linkedin")["next_request"]
        await monitor.scan(search)
    assert monitor.source_status("linkedin")["gap_seconds"] == 20
    assert monitor.source_status("linkedin")["pacing_status"] == "normal"


async def test_fair_scheduling_uses_shared_gap_after_cooldown(store, clock, monkeypatch):
    first = add_search(store)
    second = add_search(store)
    store.save_source_pacing("linkedin", 60, 0, clock[0] + 300)
    store.set_source_ready("linkedin", clock[0] + 300)
    calls = []

    async def success(client, config):
        calls.append(clock[0])
        return []

    monitor = Monitor(store, Settings(linkedin_budget=180, linkedin_merge=False), fetcher=success)
    ticks = iter((299, 1, 59, 1))

    async def tick(seconds):
        try:
            clock[0] += next(ticks)
        except StopIteration:
            raise asyncio.CancelledError

    monkeypatch.setattr("app.monitor.asyncio.sleep", tick)
    start = clock[0]
    with pytest.raises(asyncio.CancelledError):
        await monitor.source_loop("linkedin")
    assert calls == [start + 300, start + 360]
    assert store.search(first["id"])["last_success"] == calls[0]
    assert store.search(second["id"])["last_success"] == calls[1]


async def test_existing_longer_cooldown_and_custom_minimum_are_preserved(store, clock):
    search = add_search(store)
    store.set_source_ready("linkedin", clock[0] + 900)

    async def limited(client, config):
        raise SourceError("Rate limited", 60, status_code=429)

    monitor = Monitor(store, Settings(linkedin_budget=180, source_gap=180), fetcher=limited)
    await monitor.scan(search)
    assert monitor.source_status("linkedin")["gap_seconds"] == 180
    assert monitor.source_status("linkedin")["next_request"] == clock[0] + 900


@pytest.mark.parametrize("header,expected", [("600", 600), ("0", 1), ("invalid", 300), ("", 300)])
async def test_retry_after_formats_and_status(header, expected, clock):
    config = SearchInput(name="Retry", source="linkedin", keywords="cloud")
    async with httpx.AsyncClient(transport=httpx.MockTransport(
        lambda request: httpx.Response(429, headers={"Retry-After": header})
    )) as client:
        with pytest.raises(SourceError) as exc:
            await fetch_jobs(client, config)
    assert exc.value.retry_after == expected
    assert exc.value.status_code == 429


async def test_retry_after_http_date_is_not_replaced_with_shorter_fallback(clock):
    future = format_datetime(datetime.fromtimestamp(clock[0] + 1800, UTC), usegmt=True)
    await test_retry_after_formats_and_status(future, 1800, clock)


def test_additive_migration_keeps_existing_source_cooldown(tmp_path):
    path = str(tmp_path / "legacy.sqlite3")
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE source_state (source TEXT PRIMARY KEY, next_request REAL)")
        db.execute("INSERT INTO source_state VALUES ('linkedin', 12345)")
    store = Store(path)
    assert store.source_ready_at("linkedin") == 12345
    assert store.source_pacing("linkedin", 15)["gap_seconds"] == 15
    store.close()


def test_status_exposes_pacing_without_other_accounts_searches(tmp_path, clock):
    settings = Settings(
        linkedin_budget=180,
        database=str(tmp_path / "api.sqlite3"),
        access_token="pacing-test-only",
    )
    app = create_app(settings, run_monitor=False)
    with TestClient(app) as client:
        store = app.state.store
        other = store.add_user("other", "other-test-password")
        add_search(store, user_id=other["id"])
        store.save_source_pacing("linkedin", 60, 0, clock[0] + 900)
        token = client.post("/api/auth/login", json={
            "username": "admin", "password": "pacing-test-only"
        }).json()["token"]
        status = client.get("/api/status", headers={"Authorization": f"Bearer {token}"}).json()
        assert status["searches"] == []
        pacing = next(x for x in status["sources"] if x["source"] == "linkedin")
        assert pacing["pacing_status"] == "cooling_down"
        assert pacing["next_request"] == clock[0] + 900
        assert pacing["gap_seconds"] == 60


async def test_career_sites_slow_down_after_429_and_recover(store, clock):
    search = add_search(store, "alstom")
    other = add_search(store, "amazon")

    async def rate_limited(client, config):
        raise SourceError("Alstom access restricted (HTTP 429)", 300, status_code=429)

    monitor = Monitor(store, Settings(linkedin_budget=180), fetcher=rate_limited)
    # One request serves every search of a company site, so its rounds are 5 minutes apart.
    assert monitor.source_status("pwc")["gap_seconds"] == 300
    assert monitor.source_status("amazon")["gap_seconds"] == 15
    await monitor.scan(search)
    assert monitor.source_status("alstom")["gap_seconds"] == 30
    assert monitor.source_status("alstom")["pacing_status"] == "cooling_down"
    assert monitor.source_status("amazon")["gap_seconds"] == 15

    async def success(client, config):
        return []

    monitor.fetcher = success
    clock[0] = monitor.source_status("alstom")["next_request"]
    for _ in range(8):
        await monitor.scan(search)
        clock[0] = monitor.source_status("alstom")["next_request"]
    assert monitor.source_status("alstom")["gap_seconds"] == 22.5
    for _ in range(40):
        await monitor.scan(search)
        clock[0] = monitor.source_status("alstom")["next_request"]
    assert monitor.source_status("alstom")["gap_seconds"] == 15
    assert monitor.source_status("alstom")["pacing_status"] == "normal"
    await monitor.scan(other)
    # A healthy source never gets a pacing row.
    assert store.db.execute(
        "SELECT COUNT(*) FROM source_pacing WHERE source='amazon'"
    ).fetchone()[0] == 0


async def test_refusal_slows_a_source_down_like_a_rate_limit(store, clock):
    search = add_search(store, "hellowork")

    async def refused(client, config):
        raise SourceError("Refused", 300, status_code=403)

    monitor = Monitor(store, Settings(), fetcher=refused)
    await monitor.scan(search)
    status = monitor.source_status("hellowork")
    assert status["gap_seconds"] == 30 and status["pacing_status"] == "cooling_down"

    async def success(client, config):
        return []

    monitor.fetcher = success
    clock[0] = status["next_request"]
    for _ in range(8):
        await monitor.scan(search)
        clock[0] += 60
    assert monitor.source_status("hellowork")["gap_seconds"] == 22.5  # Speeds up again.


async def test_restart_spreads_workday_boards_and_keeps_their_filters(store, clock, monkeypatch):
    """After a restart every Workday board is due at once: no burst, no extra request."""
    monkeypatch.setattr("app.monitor.WORKDAY_FACETS", facets := {})
    expires, filters = clock[0] + 3600, {"france": {"country": ["fr"]}, "intern": {}}

    async def fetch(client, config):
        facets["https://airbus/jobs"] = (filters, expires)
        return []

    search = add_search(store, "airbus")
    before = Monitor(store, Settings(), fetcher=fetch)
    await before.scan_board([{**search, "source": "airbus"}])
    store.set_source_ready("sanofi", clock[0] + 9000)
    # Filters saved by an older version, which could not read most boards, are ignored.
    store.set_state("workday_facets:airbus", '[{}, 9e12]')

    facets.clear()
    restarted = Monitor(store, Settings(), fetcher=fetch)
    restarted.load_workday_facets()
    restarted.stagger_workday_boards()
    assert facets == {"https://airbus/jobs": (filters, expires)}
    boards = restarted.workday_sources()
    ready = [store.source_ready_at(source) for source in boards]
    # Airbus keeps its own pause, which may share one other board's slot; never a burst.
    assert len(boards) > 5 and all(ready.count(moment) <= 2 for moment in ready)
    assert store.source_ready_at("sanofi") == clock[0] + 9000  # Its cooldown still counts.
    assert store.source_ready_at("hellowork") == 0  # Other sites start right away.

    facets.clear()
    clock[0] = expires + 1
    restarted.load_workday_facets()
    assert facets == {}


@pytest.mark.parametrize("source,asked", [("lilly", False), ("schneider", False), ("hp", True)])
async def test_paused_career_sites_receive_no_request(store, clock, source, asked):
    store.add_search(SearchInput(name="Paused", source=source, keywords="cloud"))
    calls = []

    async def fetcher(client, config, *args):
        calls.append(config.source)
        raise SourceError("Refused", 300, status_code=429)

    monitor = Monitor(store, Settings(), fetcher=fetcher)
    task = asyncio.create_task(monitor.source_loop(source))
    for _ in range(50):
        await asyncio.sleep(0)
    assert not task.done()  # A finished worker would be paged as dead.
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert bool(calls) is asked
