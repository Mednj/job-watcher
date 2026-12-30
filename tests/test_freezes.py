import asyncio
import os
import time

import pytest

from app import freezes
from app.models import Job, SearchInput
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


def test_an_unchanged_offer_is_not_saved_again_at_each_check(store):
    config = SearchInput(name="A", keywords="java", sources=["wttj"])
    mine = store.add_search(config)["id"]
    alice = store.add_user("alice", "test-password-only")["id"]
    hers = store.add_search(config, alice)["id"]
    config = config.for_source("wttj")

    def scan(search, label="il y a 5 minutes"):
        job = Job(
            "wttj", "1", "Développeur Java", "Acme", "Paris", "https://x.fr/1",
            published_label=label,
        )
        changes = store.db.total_changes
        store.record_scan(search, config, [job], 1)
        return store.db.total_changes - changes

    def seen(user):
        return store.db.execute(
            "SELECT s.last_seen,j.last_seen,j.payload FROM user_job_state s "
            "JOIN jobs j ON j.key=s.job_key WHERE s.user_id=?", (user,)
        ).fetchone()

    scan(mine), scan(hers)
    before = tuple(seen(1))
    assert scan(mine) == 1  # Only the time of the check itself.
    assert tuple(seen(1)) == before
    scan(mine, "il y a 10 minutes")
    assert seen(1)[0] == seen(1)[1] > before[0]
    assert "10 minutes" in seen(1)[2]
    assert seen(alice)[0] < seen(alice)[1]
    scan(hers, "il y a 10 minutes")
    assert seen(alice)[0] >= seen(alice)[1]
    with store.db:
        store.db.execute("UPDATE jobs SET last_seen=last_seen-601")
        store.db.execute("UPDATE user_job_state SET last_seen=last_seen-601")
    scan(mine, "il y a 10 minutes")
    assert time.time() - seen(1)[0] < 5 and time.time() - seen(1)[1] < 5
