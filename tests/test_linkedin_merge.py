import asyncio
import json

import pytest

from app.config import Settings
from app.models import Job, SearchInput
from app.monitor import Monitor
from app.sources import (
    LINKEDIN_WINDOW,
    PageJobs,
    SourceError,
    feed_accepts,
    feed_terms,
    linkedin_feed_query,
    merged_keywords,
    search_url,
)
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


def test_feed_spans_every_account_location_and_contract(store):
    alice = store.add_user("alice", "alice-test-password")
    first = add(store, "java")
    second = add(store, "data", user_id=alice["id"])
    third = add(store, "cloud", location="Lyon")
    fourth = add(store, "devops", contract="Stage")
    monitor = Monitor(store, Settings())
    group = monitor.linkedin_group(store.search(first["id"]))
    assert [s["id"] for s in group] == [first["id"], second["id"], third["id"], fourth["id"]]
    assert Monitor(store, Settings(linkedin_merge=False)).linkedin_group(first) == []
    assert len(Monitor(store, Settings(linkedin_merge_max=1)).linkedin_group(first)) == 1


def test_feed_query_keeps_shared_filters_and_moves_different_ones_into_terms():
    same = [
        SearchInput(name="a", source="linkedin", keywords="java", contract="Stage"),
        SearchInput(name="b", source="linkedin", keywords="data", contract="Stage"),
    ]
    query = linkedin_feed_query(same)
    assert query.keywords == "((java) OR (data)) Stage"
    assert (query.contract, query.location, query.experience) == ("any", "France", "any")
    mixed = [
        SearchInput(name="a", source="linkedin", keywords="java", contract="Stage"),
        SearchInput(
            name="b", source="linkedin", keywords="data", location="Lyon", experience="entry"
        ),
    ]
    query = linkedin_feed_query(mixed)
    assert query.keywords == "((java Stage) OR (data))"
    assert (query.location, query.experience) == ("France", "any")
    assert "keywords=%28%28java+Stage%29+OR+%28data%29%29" in search_url(query)


def test_feed_filters_city_and_experience_on_our_side():
    feed = SearchInput(name="feed", source="linkedin", keywords="data")
    lyon = SearchInput(
        name="b", source="linkedin", keywords="data", location="Lyon", experience="entry"
    )
    assert feed_accepts(
        Job("linkedin", "1", "Data analyst", "Acme", "Lyon, Auvergne-Rhône-Alpes", "u"), lyon, feed
    )
    assert not feed_accepts(job(2, "Data analyst"), lyon, feed)  # Paris
    senior = Job("linkedin", "3", "Senior data engineer", "Acme", "Lyon, France", "u")
    assert not feed_accepts(senior, lyon, feed)
    assert feed_accepts(senior, feed, feed)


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


def test_budget_spreads_requests_evenly():
    settings = Settings()
    assert settings.linkedin_budget == 1
    monitor = Monitor(Store(":memory:"), settings)
    assert monitor.min_gap("linkedin") == 3600
    assert Monitor(Store(":memory:"), Settings(linkedin_budget=60)).min_gap("linkedin") == 60


async def test_blocks_in_a_row_wait_longer_each_time(store, clock):
    java = add(store, "java")
    outcome = {"fail": True}

    async def fetcher(client, config, offset=0):
        if outcome["fail"]:
            raise SourceError("Rate limited", None, status_code=429)
        return PageJobs([], [], False, None, [])

    monitor = Monitor(store, Settings(linkedin_budget=60), fetcher=fetcher)
    waits = []
    for _ in range(5):
        await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
        waits.append(round(store.source_ready_at("linkedin") - clock[0]))
        clock[0] = store.source_ready_at("linkedin")
    assert waits == [600, 1200, 1800, 1800, 1800]
    outcome["fail"] = False
    await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
    assert monitor.linkedin_strikes == 0


def _listing_feed(calls, answers):
    """A LinkedIn that answers each request in turn: None refuses, else has_more."""
    async def fetcher(client, config, offset=0):
        calls.append((offset, LINKEDIN_WINDOW.get()))
        more = answers.pop(0)
        if more is None:
            raise SourceError("Rate limited", None, status_code=429)
        listing = job(len(calls), f"Java dev {len(calls)}")
        return PageJobs([], [listing.key], more, offset + 10, [listing])

    return fetcher


async def _rounds(store, clock, java, answers, rounds):
    calls = []
    monitor = Monitor(store, Settings(), fetcher=_listing_feed(calls, answers))
    monitor.sleep = _no_sleep
    monitor.feed_covered = {java["id"]: clock[0] - 1800}
    monitor.last_sweep = {"feed": clock[0]}
    sent = []
    for _ in range(rounds):
        before = len(calls)
        await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
        sent.append(len(calls) - before)
        clock[0] += 1800
    return monitor, calls, sent


async def test_a_round_cut_short_goes_on_from_the_refused_page(store, clock):
    java = add(store, "java")
    # Two pages then a refusal; next time the new offers, then the rest of the first round.
    answers = [True, True, None, False, True, False]
    monitor, calls, _ = await _rounds(store, clock, java, answers, 2)
    assert calls == [
        (0, 1920), (10, 1920), (20, 1920), (0, 1920), (20, 3721), (30, 3721),
    ]
    assert monitor.feed_backlog == []
    assert titles(store, java["id"]) == {f"Java dev {n}" for n in (1, 2, 4, 5, 6)}


async def test_a_refusal_while_catching_up_keeps_the_place(store, clock):
    java = add(store, "java")
    answers = [True, None, False, None, False, False]
    monitor, calls, _ = await _rounds(store, clock, java, answers, 3)
    assert [offset for offset, _ in calls] == [0, 10, 0, 10, 0, 10]
    assert monitor.feed_backlog == []
    # The search itself was read: only the source waits after the refusal.
    assert not store.search(java["id"])["error"]


async def test_catching_up_never_exceeds_the_page_limit(store, clock):
    java = add(store, "java")
    answers = [True, None, False, True, True, True, True]
    monitor, calls, sent = await _rounds(store, clock, java, answers, 2)
    assert sent == [2, Settings().max_pages]
    assert monitor.feed_backlog[0]["offset"] == 50


async def test_an_unanswered_round_only_stretches_the_window(store, clock):
    java = add(store, "java")
    monitor, calls, _ = await _rounds(store, clock, java, [None, False], 2)
    assert calls == [(0, 1920), (0, 3720)]
    assert monitor.feed_backlog == []


async def test_old_or_deleted_leftovers_are_dropped_without_a_request(store, clock):
    java, data = add(store, "java"), add(store, "data")
    calls = []
    monitor = Monitor(store, Settings(), fetcher=_listing_feed(calls, []))
    monitor.sleep = _no_sleep
    rest = {"offset": 10, "feed": None, "pages": 1}
    monitor.feed_backlog = [
        {**rest, "since": clock[0] - 90000, "ids": [java["id"]]},
        {**rest, "since": clock[0] - 60, "ids": [data["id"]]},
    ]
    store.delete_search(data["id"])
    await monitor.read_backlog(4)
    assert calls == [] and monitor.feed_backlog == []


async def test_a_busy_window_does_not_keep_growing(store, clock):
    java = add(store, "java")
    windows = []

    async def always_more(client, config, offset=0):
        windows.append(LINKEDIN_WINDOW.get())
        listing = job(len(windows), "Java dev")
        return PageJobs([], [listing.key], True, offset + 10, [listing])

    monitor = Monitor(store, Settings(), fetcher=always_more)
    monitor.sleep = _no_sleep
    monitor.feed_covered = {java["id"]: clock[0] - 6 * 3600}
    monitor.last_sweep = {"feed": clock[0]}
    for _ in range(3):
        await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
        clock[0] += 1800
    # Five pages a round, then back to the time since the previous round.
    assert windows[::5] == [6 * 3600 + 120, 1920, 1920]


async def test_a_search_left_out_of_a_round_keeps_its_own_window(store, clock):
    java, data = add(store, "java"), add(store, "data")
    windows = []

    async def fetcher(client, config, offset=0):
        windows.append((config.keywords, LINKEDIN_WINDOW.get()))
        return PageJobs([], ["linkedin:1"], False, None, [])

    monitor = Monitor(store, Settings(linkedin_merge_max=1), fetcher=fetcher)
    monitor.feed_covered = {java["id"]: clock[0] - 1800, data["id"]: clock[0] - 1800}
    monitor.last_sweep = {"feed": clock[0]}
    await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
    clock[0] += 1800
    await monitor.scan_group(monitor.linkedin_group(store.search(data["id"])))
    assert windows == [("java", 1920), ("data", 3720)]


def _search(keywords, contract="any"):
    return SearchInput(name="s", source="linkedin", keywords=keywords, contract=contract)


@pytest.mark.parametrize("searches,expected", [
    # A wider search replaces the narrower ones, whichever comes first.
    ([("data engineer", "Stage"), ("Data", "Stage"), ("data analyst", "Stage")], ["Data"]),
    ([("développeur", "any"), ("Developpeur java", "CDI")], ["développeur"]),
    # A narrower contract does not find the offers of a wider one.
    ([("data", "Stage"), ("data engineer", "any")], ["data", "data engineer"]),
    ([("data", "Stage"), ("data", "CDI")], ["data", "data"]),
    # Part of a word, "IT" (a list of its own) and operators are left alone.
    ([("java", "any"), ("javascript", "any")], ["java", "javascript"]),
    ([("IT", "any"), ("it support", "any")], ["IT", "it support"]),
    ([("data", "any"), ("data OR cloud", "any")], ["data", "data OR cloud"]),
])
def test_only_the_widest_searches_go_into_the_query(searches, expected):
    kept = feed_terms([_search(*search) for search in searches])
    assert [config.keywords for config in kept] == expected


def test_a_covered_search_joins_a_full_query(store):
    wide, other = add(store, "data"), add(store, "java")
    narrow = add(store, "data engineer")
    group = Monitor(store, Settings(linkedin_merge_max=1)).linkedin_group(wide)
    assert [s["id"] for s in group] == [wide["id"], narrow["id"]]
    assert other["id"] not in [s["id"] for s in group]


def test_same_keywords_share_one_place_in_the_query(store):
    alice = store.add_user("alice", "alice-test-password")
    first = add(store, "java")
    twin = add(store, "Java", user_id=alice["id"])
    other = add(store, "data")
    monitor = Monitor(store, Settings(linkedin_merge_max=1))
    assert [s["id"] for s in monitor.linkedin_group(first)] == [first["id"], twin["id"]]
    monitor = Monitor(store, Settings(linkedin_merge_max=2))
    assert other["id"] in [s["id"] for s in monitor.linkedin_group(first)]


async def test_sweep_reports_offers_the_feed_missed(store, clock):
    java = add(store, "java")
    events = []
    listings = [job(1, "Java dev")]

    async def fetcher(client, config, offset=0):
        return PageJobs([], [j.key for j in listings], False, None, list(listings))

    monitor = Monitor(store, Settings(), fetcher=fetcher)

    async def publish(event):
        events.append(event)

    monitor.health.publish = publish
    await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))  # baseline
    assert events == []
    listings.append(job(2, "Java backend"))
    clock[0] += Settings().linkedin_sweep
    await monitor.scan_group(monitor.linkedin_group(store.search(java["id"])))
    assert [e["kind"] for e in events] == ["linkedin_sweep_missed"]
    assert events[0]["data"]["keys"] == ["linkedin:2"]


@pytest.mark.parametrize("cooldown", [0, 1200])
async def test_a_check_cut_short_by_a_restart_keeps_its_turn(store, clock, cooldown):
    add(store, "java")
    calls = []

    async def hanging(client, config, offset=0):
        calls.append("cut")
        await asyncio.Event().wait()

    async def answering(client, config, offset=0):
        calls.append("done")
        return PageJobs([job(1, "Développeur Java")], ["linkedin:1"])

    before = Monitor(store, Settings(), hanging)
    before.tasks = [asyncio.create_task(before.source_loop("linkedin"))]
    while not calls:
        await asyncio.sleep(0)
    if cooldown:
        store.save_source_pacing("linkedin", 3600, 0, clock[0] + cooldown)
    await before.stop()

    # Due again shortly, not after the whole 30 minute gap; a cooldown still counts.
    after = Monitor(store, Settings(), answering)
    due = after.source_status("linkedin")["next_request"]
    assert due == clock[0] + (cooldown or Settings().source_gap)
    clock[0] = due
    after.tasks = [asyncio.create_task(after.source_loop("linkedin"))]
    for _ in range(100):
        await asyncio.sleep(0)
    await after.stop()
    assert calls == ["cut", "done"]
    assert store.source_ready_at("linkedin") > clock[0] + 1000
