import json

import pytest

from app.config import Settings
from app.models import Job, SearchInput
from app.monitor import Monitor
from app.sources import LINKEDIN_WINDOW, PageJobs, SourceError, merged_keywords, search_url
from app.store import Store


@pytest.fixture
def clock(monkeypatch):
    now = [1_800_000_000.0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "merge.sqlite3"))
    yield database
    database.close()


def add(store, keywords, user_id=1, **extra):
    return store.add_search(
        SearchInput(name=keywords, source="linkedin", keywords=keywords, **extra), user_id
    )


def job(number, title):
    return Job("linkedin", str(number), title, "Acme", "Paris, France", f"https://x.test/{number}")


def test_merged_keywords_dedupes_and_expands_it():
    configs = [
        SearchInput(name="a", source="linkedin", keywords="java"),
        SearchInput(name="b", source="linkedin", keywords="Java"),
        SearchInput(name="c", source="linkedin", keywords="devops"),
    ]
    assert merged_keywords(configs) == "((java) OR (devops))"
    assert merged_keywords(configs[:2]) == "java"
    it = SearchInput(name="it", source="linkedin", keywords="IT")
    assert "informatique OR IT" in merged_keywords([configs[0], it])


def test_group_spans_accounts_but_not_locations_or_contracts(store):
    alice = store.add_user("alice", "alice-test-password")
    first = add(store, "java")
    second = add(store, "data", user_id=alice["id"])
    add(store, "cloud", location="Lyon")
    add(store, "devops", contract="Stage")
    monitor = Monitor(store, Settings())
    group = monitor.linkedin_group(store.search(first["id"]))
    assert [s["id"] for s in group] == [first["id"], second["id"]]
    assert Monitor(store, Settings(linkedin_merge=False)).linkedin_group(first) == []
    assert len(Monitor(store, Settings(linkedin_merge_max=1)).linkedin_group(first)) == 1


async def test_one_request_serves_every_search_with_its_own_matches(store, clock):
    java = add(store, "java")
    data = add(store, "data")
    calls = []

    async def fetcher(client, config, offset=0):
        calls.append((config.keywords, LINKEDIN_WINDOW.get()))
        listings = [job(1, "Développeur Java"), job(2, "Data engineer"), job(3, "Comptable")]
        return PageJobs([], [j.key for j in listings], False, None, listings)

    monitor = Monitor(store, Settings(), fetcher=fetcher)
    members = monitor.linkedin_group(store.search(java["id"]))
    await monitor.scan_group(members)
    assert calls == [("((java) OR (data))", 86400)]
    java_jobs = titles(store, java["id"])
    data_jobs = titles(store, data["id"])
    assert java_jobs == {"Développeur Java"}
    assert data_jobs == {"Data engineer"}
    assert store.search(java["id"])["last_success"] == clock[0]
    assert store.search(data["id"])["last_success"] == clock[0]


async def test_short_window_reads_every_page_even_if_seen(store, clock):
    java = add(store, "java")
    add(store, "data")
    offsets = []

    async def fetcher(client, config, offset=0):
        offsets.append(offset)
        listing = job(offset + 1, "Java dev")
        return PageJobs([], [listing.key], offset < 2, offset + 1, [listing])

    monitor = Monitor(store, Settings(), fetcher=fetcher)
    monitor.sleep = _no_sleep
    members = monitor.linkedin_group(store.search(java["id"]))
    for member in members:
        store.db.execute(
            "UPDATE search_sources SET last_success=? WHERE search_id=?",
            (clock[0] - 30, member["id"]),
        )
        store.mark_seen(member["id"], "linkedin", ["linkedin:1", "linkedin:2", "linkedin:3"])
    store.db.commit()
    members = [store.search(m["id"]) for m in members]
    monitor.last_sweep = {m["id"]: clock[0] for m in members}
    await monitor.scan_group(members)
    assert offsets == [0, 1, 2]


async def test_failure_marks_every_member(store, clock):
    java = add(store, "java")
    data = add(store, "data")

    async def limited(client, config, offset=0):
        raise SourceError("Rate limited", 60, status_code=429)

    monitor = Monitor(store, Settings(), fetcher=limited)
    await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
    assert store.search(java["id"])["error"]
    assert store.search(data["id"])["error"]
    assert monitor.source_status("linkedin")["next_request"] > clock[0]


def titles(store, search_id):
    rows = store.db.execute(
        "SELECT jobs.payload FROM search_jobs sj JOIN jobs ON jobs.key=sj.job_key "
        "WHERE sj.search_id=?",
        (search_id,),
    ).fetchall()
    return {json.loads(row[0])["title"] for row in rows}


async def _no_sleep(seconds):
    return None


def test_single_search_url_still_uses_window():
    search = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
    token = LINKEDIN_WINDOW.set(900)
    try:
        assert "f_TPR=r900" in search_url(search)
    finally:
        LINKEDIN_WINDOW.reset(token)
