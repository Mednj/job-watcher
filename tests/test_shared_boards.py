"""Company sites read once for every internship search (Workday, Kyndryl's feed)."""

import json

import httpx
import pytest

from app import employers
from app.config import Settings
from app.models import SearchInput
from app.monitor import Monitor
from app.sources import PageJobs, SourceError, fetch_jobs
from app.store import Store

FRANCE = {"descriptor": "France", "id": "fr"}
INTERN = {
    "facetParameter": "workerSubType", "descriptor": "Job Type",
    "values": [{"descriptor": "Regular", "id": "cdi"},
               {"descriptor": "Trainee / Student (Fixed Term)", "id": "intern"}],
}
# Layouts seen on the live boards on 2026-12-26.
NESTED = {"facetParameter": "locationMainGroup", "values": [
    {"facetParameter": "locationCountry", "descriptor": "Country", "values": [FRANCE]}]}
IQVIA = {"facetParameter": "Location_Country", "descriptor": "Location Country",
         "values": [FRANCE]}
OFFICES = {"facetParameter": "locationMainGroup", "values": [
    {"facetParameter": "locations", "descriptor": "Locations", "values": [
        {"descriptor": "Lyon", "id": "lyon"}, {"descriptor": "Lyons Falls", "id": "us"},
        {"descriptor": "Paris - Crystal Park", "id": "paris"},
        {"descriptor": "Nicosia", "id": "cy"}]}]}


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    async def no_wait(_):
        pass

    monkeypatch.setattr("app.employers.asyncio.sleep", no_wait)
    employers.WORKDAY_FACETS.clear()
    yield
    employers.WORKDAY_FACETS.clear()


def posting(number, title="STAGE 2027 - Métriques Cloud (h/f)", place="Paris Area"):
    return {"title": title, "locationsText": place, "postedOn": "Posted Today",
            "externalPath": f"/job/x/Offer_{number}"}


def search(source="airbus", keywords="cloud", **extra):
    return SearchInput(
        name=keywords, sources=[source], keywords=keywords, contract="Stage", **extra
    ).for_source(source)


async def ask(handler, config, offset=0):
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        return await fetch_jobs(client, config, offset)


@pytest.mark.parametrize("source,facet,country", [
    ("airbus", NESTED, {"locationCountry": ["fr"]}),
    ("iqvia", IQVIA, {"Location_Country": ["fr"]}),
    ("pwc", OFFICES, {"locations": ["lyon", "paris"]}),
])
async def test_french_offers_without_the_word_france_are_kept(source, facet, country):
    bodies = []

    def handler(request):
        bodies.append(json.loads(request.content))
        return httpx.Response(200, json={
            "total": 3, "facets": [facet, INTERN],
            "jobPostings": [
                posting(1), posting(2, "Data analyst Cloud - Janvier 2027", "2 Locations"),
                {"bulletFields": ["JR1"]},
            ],
        })

    jobs = await ask(handler, search(source))
    assert [job.location for job in jobs] == ["Paris Area, France", "2 Locations, France"]
    # The board's own job type proves the contract when the title does not.
    assert {job.contract for job in jobs} == {"Stage"}
    assert bodies[-1]["appliedFacets"] == {**country, "workerSubType": ["intern"]}
    assert bodies[-1]["searchText"] == ""
    if source == "pwc":
        assert "/Global_Campus_Careers/job/" in jobs[0].url


async def test_a_board_without_a_france_filter_never_guesses_the_country():
    def handler(request):
        return httpx.Response(200, json={
            "total": 2, "facets": [INTERN],
            "jobPostings": [posting(1, place="Paris"), posting(2, place="Paris, France")],
        })

    assert [job.key for job in await ask(handler, search("stryker"))] == ["stryker:Offer_2"]


async def test_filters_refused_by_a_board_are_looked_up_again():
    config = search()
    employers.WORKDAY_FACETS[employers.EMPLOYERS["airbus"]["url"]] = (
        {"france": {"old": ["x"]}, "intern": {}}, 9e12)
    with pytest.raises(SourceError):
        await ask(lambda request: httpx.Response(422), config)
    assert employers.WORKDAY_FACETS == {}


async def test_later_pages_of_a_board_carry_no_total():
    def handler(request):
        offset = json.loads(request.content)["offset"]
        size = 20 if offset == 0 else 5
        return httpx.Response(200, json={
            "total": 25 if offset == 0 else 0, "facets": [NESTED, INTERN],
            "jobPostings": [posting(offset + n) for n in range(size)],
        })

    first = await ask(handler, search())
    assert first.has_more and first.next_offset == 20 and len(first.raw_keys) == 20
    second = await ask(handler, search(), first.next_offset)
    assert len(second) == 5 and not second.has_more


def kyndryl_feed(place):
    return (
        "<rss><channel><title>jobs</title><item><title>Stage architecte cloud</title>"
        f"<description>{place} - R-74</description><pubDate>Wed, 16 Dec 2026 00:00:00 +0000"
        "</pubDate><link>https://kyndryl.avature.net/careersmarketplace/JobDetail/S/16704</link>"
        "</item></channel></rss>"
    )


async def test_kyndryl_feed_is_limited_to_french_early_careers():
    urls = []

    def handler(request):
        urls.append(request.url)
        return httpx.Response(200, text=kyndryl_feed(""))

    jobs = await ask(handler, search("kyndryl"))
    assert [(job.key, job.location) for job in jobs] == [("kyndryl:16704", "France")]
    assert urls[0].path.endswith("/SearchJobs/feed/")
    assert urls[0].params["12093"] == "[38193]" and urls[0].params["12716"] == "[141954]"
    with pytest.raises(SourceError, match="no longer limited to France"):
        await ask(lambda request: httpx.Response(200, text=kyndryl_feed("Spain")),
                  search("kyndryl"))


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "shared.sqlite3"))
    yield database
    database.close()


def saved(store, keywords, user_id=1, **extra):
    config = {"contract": "Stage", **extra}
    return store.add_search(SearchInput(
        name=keywords, sources=["airbus"], keywords=keywords, **config), user_id)


def board(pages, calls, fail_at=None):
    """A fake board: `pages` are lists of offer numbers, newest first."""
    async def fetch(client, config, offset=0):
        calls.append(offset)
        if offset == fail_at:
            raise SourceError("Airbus access restricted (HTTP 429)", 60, status_code=429)
        numbers = pages[offset]
        jobs = [
            employers.make_job(
                "airbus", f"o{n}", f"Stage {'Cloud' if n % 2 else 'Java'} {n}", "Paris",
                f"https://ag.wd3.myworkdayjobs.com/en-US/Airbus/job/x/o{n}", scoped=True)
            for n in numbers
        ]
        return PageJobs([], [j.key for j in jobs], offset + 1 < len(pages), offset + 1, jobs)
    return fetch


def monitor_for(store, fetcher):
    monitor = Monitor(store, Settings(), fetcher=fetcher)

    async def no_wait(_):
        pass

    monitor.sleep = no_wait
    return monitor


def titles(store, user_id=1):
    return sorted(job["title"] for job in store.jobs(user_id=user_id))


async def test_one_request_serves_every_internship_search(store):
    other = store.add_user("other", "other-test-password")
    cloud, java = saved(store, "cloud"), saved(store, "java")
    saved(store, "cloud", other["id"])
    cdi = saved(store, "cloud", contract="CDI")
    calls = []
    monitor = monitor_for(store, board([[1, 2]], calls))
    everyone = store.searches_for_source("airbus")
    chosen = next(s for s in everyone if s["id"] == cloud["id"])
    group = monitor.shared_group(chosen)
    assert len(group) == 3 and cdi["id"] not in [s["id"] for s in group]
    assert monitor.shared_group(next(s for s in everyone if s["id"] == cdi["id"]))[0][
        "id"] == cdi["id"]
    assert monitor.rounds("airbus") == 2
    await monitor.scan_board(group)
    assert calls == [0]
    assert titles(store) == ["Stage Cloud 1", "Stage Java 2"]
    assert titles(store, other["id"]) == ["Stage Cloud 1"]
    for search_id in (cloud["id"], java["id"]):
        assert store.search(search_id)["last_success"]


async def test_reads_back_only_to_known_offers_and_resumes_after_a_failure(store):
    saved(store, "cloud")
    calls = []
    monitor = monitor_for(store, board([[9, 7], [5, 3], [1]], calls, fail_at=2))
    member = store.searches_for_source("airbus")
    await monitor.scan_board(member)
    assert calls == [0, 1, 2] and len(titles(store)) == 4
    assert monitor.source_status("airbus")["pacing_status"] == "cooling_down"

    # The page that failed is read next time, then page 1 is enough.
    calls.clear()
    monitor.fetcher = board([[9, 7], [5, 3], [1]], calls)
    await monitor.scan_board(member)
    assert calls == [0, 1, 2] and len(titles(store)) == 5
    calls.clear()
    await monitor.scan_board(member)
    assert calls == [0]


async def test_a_refusal_fails_every_search_once(store):
    saved(store, "cloud"), saved(store, "java")
    monitor = monitor_for(store, board([[1]], [], fail_at=0))
    await monitor.scan_board(store.searches_for_source("airbus"))
    rows = store.searches_for_source("airbus")
    assert [row["failures"] for row in rows] == [1, 1]
    assert all("429" in row["error"] for row in rows)
