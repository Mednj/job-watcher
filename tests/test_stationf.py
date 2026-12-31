import time

import httpx
import pytest

from app import stationf
from app.config import Settings
from app.models import SearchInput
from app.monitor import Monitor
from app.sources import SourceError, fetch_jobs
from app.stationf import contract_label, parse_key, parse_stationf
from app.store import Store

PAGE = '<input type="hidden" name="algolia_api_key" id="algolia_api_key" value="visitor-key">'


def row(number=1, name="Stage DevOps", kind="INTERNSHIP", offices=(("Paris", "FR"),), **extra):
    return {
        "slug": f"offer-{number}_paris", "name": name, "reference": f"REF_{number}",
        "published_at": "2026-12-30T13:00:00.000+01:00", "contract_type": kind,
        "offices": [{"city": city, "country_code": code} for city, code in offices],
        "organization": {"name": "Daisy", "slug": "x", "website_organization": {"slug": "daisy"}},
        "website": {"reference": "station-f-job-board"}, **extra,
    }


def payload(*rows):
    return {"nbHits": len(rows), "hits": list(rows)}


def search(**kwargs):
    return SearchInput(**{"name": "S", "source": "stationf", "keywords": "devops", **kwargs})


@pytest.fixture(autouse=True)
def forget_key():
    stationf.KEY.update(value="", expires=0.0)


def site(rows, calls, refuse=()):
    """The search page and its index; `refuse` lists the index calls answered 403."""
    def handler(request):
        if request.url.host == "jobs.stationf.co":
            calls.append("page")
            return httpx.Response(200, text=PAGE)
        calls.append("index")
        assert request.headers["x-algolia-api-key"] == "visitor-key"
        assert request.url.params["filters"] == "offices.country_code:FR"
        if calls.count("index") in refuse:
            return httpx.Response(403, json={"message": "Invalid API key"})
        return httpx.Response(200, json=payload(*rows))
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_offer_fields_and_french_offices_only():
    offices = (("Paris", "FR"), ("Tours", "FR"), ("Paris", "FR"), ("Berlin", "DE"))
    jobs = parse_stationf(payload(row(offices=offices), row(2, offices=(("Madrid", "ES"),))))
    assert len(jobs) == 1
    job = jobs[0]
    assert (job.key, job.company, job.contract) == ("stationf:REF_1", "Daisy", "Stage")
    assert job.location == "Paris, Tours, France"
    assert job.url == "https://jobs.stationf.co/companies/daisy/jobs/offer-1_paris"
    assert job.published_at == "2026-12-30T13:00:00.000+01:00"


@pytest.mark.parametrize("kind,title,expected", [
    ("FULL_TIME", "STAGE 6 MOIS - Data Analyst", "Stage"),
    ("FULL_TIME", "6-MONTH INTERNSHIP - Sourcing", "Stage"),
    ("FULL_TIME", "Alternance 2 ans en maintenance", "Alternance"),
    ("FULL_TIME", "Analytics Engineer", "CDI"),
    ("APPRENTICESHIP", "BDR - Alternance / Stage long", "Alternance"),
    ("TEMPORARY", "Office manager", "CDD"),
    ("OTHER", "Mentor", "Not listed"),
])
def test_internships_filed_as_permanent_jobs_are_recognized(kind, title, expected):
    assert contract_label(kind, title) == expected


@pytest.mark.parametrize("bad", [
    [], {}, {"nbHits": 3, "hits": [row()]}, payload(row(reference="")),
    payload(row(organization={"name": "Daisy"})), payload(row(slug="../evil")),
    payload(row(website={"reference": "another-board"})),
])
def test_unknown_or_incomplete_answers_are_errors(bad):
    with pytest.raises(SourceError):
        parse_stationf(bad)


def test_page_without_a_search_key_is_an_error():
    with pytest.raises(SourceError, match="access challenge"):
        parse_key("<h1>Verify you are human</h1>")


async def test_reads_the_page_once_and_filters_locally():
    calls = []
    rows = [row(), row(2, "Stage Marketing"), row(3, "DevOps engineer", "FULL_TIME")]
    async with site(rows, calls) as client:
        assert [j.key for j in await fetch_jobs(client, search(contract="Stage"))] == [
            "stationf:REF_1"]
        assert [j.key for j in await fetch_jobs(client, search(contract="CDI"))] == [
            "stationf:REF_3"]
        assert await fetch_jobs(client, search(location="Lyon")) == []
        assert calls == ["page", "index", "index", "index"]
        with pytest.raises(SourceError, match="experience"):
            await fetch_jobs(client, search(experience="entry"))


async def test_a_refused_old_key_is_read_again_but_a_fresh_one_is_not():
    calls = []
    async with site([row()], calls, refuse=(2,)) as client:
        await fetch_jobs(client, search())
        assert len(await fetch_jobs(client, search())) == 1
        assert calls == ["page", "index", "index", "page", "index"]
    stationf.KEY["expires"] = 0.0
    calls = []
    async with site([row()], calls, refuse=(1,)) as client:
        with pytest.raises(SourceError, match="403") as error:
            await fetch_jobs(client, search())
    assert calls == ["page", "index"] and error.value.status_code == 403


async def test_one_request_serves_every_search_whatever_its_contract(tmp_path):
    store = Store(str(tmp_path / "f.sqlite3"))
    try:
        ids = [
            store.add_search(SearchInput(
                name=word, sources=["stationf"], keywords=word, contract=contract))["id"]
            for word, contract in (("devops", "Stage"), ("marketing", "CDI"))
        ]
        calls = []
        monitor = Monitor(store, Settings())
        monitor.client = site([row(), row(2, "Marketing manager", "FULL_TIME")], calls)
        searches = store.searches_for_source("stationf")
        group = monitor.shared_group(searches[0])
        assert len(group) == 2 and monitor.rounds("stationf") == 1
        await monitor.scan_board(group)
        await monitor.client.aclose()
        assert calls == ["page", "index"]
        assert sorted(job["title"] for job in store.jobs()) == ["Marketing manager", "Stage DevOps"]
        assert all(store.search(i)["last_success"] for i in ids)
        assert 55 < monitor.store.source_ready_at("stationf") - time.time() <= 60
    finally:
        store.close()
