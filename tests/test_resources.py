"""The app shares a small server: these guard the queries that ran it hot."""

import json
import time

from app.models import Job, SearchInput
from app.store import Store


def make_store(tmp_path):
    store = Store(str(tmp_path / "jobs.sqlite3"))
    search = store.add_search(
        SearchInput(name="Stage cloud", source="hellowork", keywords="cloud", contract="Stage"), 1
    )
    return store, search


def offer(number, title="Stage ingénieur cloud"):
    return Job("hellowork", str(number), title, "Acme", "Lyon", f"https://example.com/{number}")


def test_feed_never_reads_a_whole_table_per_offer(tmp_path):
    store, _ = make_store(tmp_path)
    where, params = store._jobs_filter(None, None, None, 1, False, False)
    plan = [
        row[3]
        for row in store.db.execute(
            "EXPLAIN QUERY PLAN SELECT jobs.key FROM jobs "
            "JOIN user_job_state state ON state.job_key=jobs.key" + where,
            params,
        )
    ]
    assert not [step for step in plan if step.startswith("SCAN sj")], plan


def test_match_cache_follows_every_change(tmp_path):
    store, search = make_store(tmp_path)
    config = SearchInput.model_validate(store.search(search["id"])).for_source("hellowork")
    store.record_scan(search["id"], config, [offer(1)], 1)
    assert [job["key"] for job in store.jobs()] == ["hellowork:1"]
    assert [job["key"] for job in store.jobs()] == ["hellowork:1"]
    assert store.match_cache
    # The same offer, republished as a permanent job, no longer belongs in the feed.
    payload = json.dumps(offer(1, "CDI ingénieur cloud").to_dict())
    with store.db:
        store.db.execute("UPDATE jobs SET payload=? WHERE key='hellowork:1'", (payload,))
    assert store.jobs() == []


def test_match_cache_is_bounded(tmp_path):
    store, _ = make_store(tmp_path)
    store.MATCH_CACHE_SIZE = 3
    config = SearchInput(name="Any", source="hellowork", keywords="cloud").model_dump_json()
    for number in range(10):
        store._matches_internship_search(json.dumps(offer(number).to_dict()), config)
    assert len(store.match_cache) <= 3


def test_source_due_ignores_waiting_and_paused_searches(tmp_path):
    store, search = make_store(tmp_path)
    now = time.time()
    assert store.source_due("hellowork", now)
    assert not store.source_due("linkedin", now)
    with store.db:
        store.db.execute("UPDATE search_sources SET next_check=?", (now + 60,))
    assert not store.source_due("hellowork", now)
    assert store.source_due("hellowork", now + 61)
    config = SearchInput.model_validate(store.search(search["id"]))
    store.update_search(search["id"], config.model_copy(update={"enabled": False}), 1)
    assert not store.source_due("hellowork", now + 1000)


def test_commits_do_not_wait_for_the_disk(tmp_path):
    store, _ = make_store(tmp_path)
    assert store.db.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    assert store.db.execute("PRAGMA synchronous").fetchone()[0] == 1
