import pytest

from app.config import Settings
from app.models import SearchInput
from app.monitor import Monitor
from app.sources import LINKEDIN_WINDOW, PageJobs, search_url
from app.store import Store


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "window.sqlite3"))
    yield database
    database.close()


def test_url_uses_the_window_from_the_scan():
    search = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
    assert "f_TPR=r86400" in search_url(search)
    token = LINKEDIN_WINDOW.set(900)
    try:
        assert "f_TPR=r900" in search_url(search)
    finally:
        LINKEDIN_WINDOW.reset(token)


def test_window_is_short_normally_longer_after_outage_and_sweeps(store, clock):
    monitor = Monitor(store, Settings())
    search = {"id": 1, "last_success": None}
    assert monitor.linkedin_window(search) == 86400  # never scanned: full day
    search["last_success"] = clock[0] - 30
    assert monitor.linkedin_window(search) == 900
    search["last_success"] = clock[0] - 3600  # an hour without success
    assert monitor.linkedin_window(search) == 3900
    search["last_success"] = clock[0] - 30
    clock[0] += Settings().linkedin_sweep
    search["last_success"] = clock[0] - 30
    assert monitor.linkedin_window(search) == 86400  # periodic safety sweep
    assert monitor.linkedin_window(search) == 900


async def test_short_window_is_read_to_the_last_page(store, clock):
    config = SearchInput(name="Cloud", source="linkedin", keywords="cloud", interval_seconds=30)
    search = store.add_search(config, 1)
    seen_job = "linkedin:1"
    pages = {
        0: ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"],
        10: ["11", "12"],
    }
    calls, windows = [], []

    async def fetch(client, cfg, offset=0):
        calls.append(offset)
        windows.append(LINKEDIN_WINDOW.get())
        ids = pages.get(offset, [])
        return PageJobs([], [f"linkedin:{i}" for i in ids], len(ids) >= 10, offset + len(ids))

    monitor = Monitor(store, Settings(), fetcher=fetch)

    async def no_wait(_):
        pass

    monitor.sleep = no_wait
    await monitor.scan(search)  # first scan: 24 h baseline
    store.mark_seen(search["id"], "linkedin", [seen_job])
    calls.clear()
    windows.clear()
    clock[0] += 30
    current = next(s for s in store.searches_for_source("linkedin") if s["id"] == search["id"])
    await monitor.scan(current)
    # Page 1 already holds a seen offer, yet the short window is read to its end.
    assert calls == [0, 10]
    assert windows == [900, 900]
