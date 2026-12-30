import asyncio
import os
import time

import pytest

from app import freezes
from app.models import SearchInput
from app.store import Store


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "freeze.sqlite3"))
    yield database
    database.close()


@pytest.mark.asyncio
async def test_a_freeze_is_reported_with_the_code_that_caused_it(monkeypatch):
    monkeypatch.setattr(freezes, "FREEZE_SECONDS", 0.2)
    monkeypatch.setattr(freezes, "BEAT_SECONDS", 0.02)
    events = []

    async def publish(event):
        events.append(event)

    def slow_step():
        time.sleep(0.5)

    task = asyncio.create_task(freezes.FreezeWatch(publish).run())
    await asyncio.sleep(0.2)
    assert events == []
    slow_step()
    await asyncio.sleep(0.2)
    slow_step()
    await asyncio.sleep(0.2)
    task.cancel()
    (event,) = events  # The second one waits for the next report.
    assert 0.3 < event["data"]["seconds"] < 2
    assert "slow_step" in event["detail"]


def test_the_log_is_copied_by_its_own_connection(store):
    store.checkpoint_elsewhere()
    size = os.path.getsize(store.path)
    with store.db:
        store.db.execute("INSERT INTO app_state VALUES ('big',?)", ("x" * 8_000_000,))
    assert os.path.getsize(store.path) == size  # More than 1,000 pages: not copied yet.
    store.checkpoint()
    assert os.path.getsize(store.path) > size + 7_000_000
    log = os.path.getsize(store.path + "-wal")
    store.set_state("after", 1)
    assert os.path.getsize(store.path + "-wal") == log  # The log starts over, it cannot grow.
    assert store.get_state("after") == "1"


def test_seen_offers_are_saved_again_once_a_day_only(store):
    search = store.add_search(SearchInput(name="A", keywords="a", sources=["wttj"]))["id"]
    store.mark_seen(search, "wttj", ["wttj:1", "wttj:2"])

    def seen():
        return dict(store.db.execute("SELECT job_key,seen_at FROM search_seen").fetchall())

    first = seen()
    store.mark_seen(search, "wttj", ["wttj:1", "wttj:2"])
    assert seen() == first
    with store.db:
        store.db.execute(
            "UPDATE search_seen SET seen_at=seen_at-90000 WHERE job_key='wttj:1'"
        )
    store.mark_seen(search, "wttj", ["wttj:1", "wttj:2"])
    assert seen()["wttj:1"] >= first["wttj:1"]
    assert seen()["wttj:2"] == first["wttj:2"]
