import json
from typing import get_args

import httpx
import pytest

from app.employer_catalog import EMPLOYERS
from app.employers import contract_label, parse_html_board, parse_json_board
from app.models import SOURCES, SearchInput, Source
from app.sources import SourceError, fetch_jobs


@pytest.fixture(autouse=True)
def clear_workday_facets():
    from app.employers import WORKDAY_FACETS

    WORKDAY_FACETS.clear()
    yield
    WORKDAY_FACETS.clear()


def fixture(source, title="Stage Cloud", place="Paris, France"):
    board = EMPLOYERS[source]
    kind, host = board["kind"], board["host"]
    row = {"id": "123", "title": title, "location": place}
    if kind == "amazon":
        return {
            "error": None,
            "hits": 1,
            "jobs": [
                {
                    **row,
                    "id_icims": "123",
                    "job_path": "/en/jobs/123/stage-cloud",
                    "posted_date": "December 7, 2026",
                }
            ],
        }
    if kind == "smart":
        return {
            "totalFound": 1,
            "content": [{"id": "123", "name": title, "location": {"city": place, "country": "fr"}}],
        }
    if kind == "ashby":
        return {"jobs": [{**row, "isListed": True, "jobUrl": f"https://{host}/{source}/123"}]}
    if kind == "greenhouse":
        return {
            "jobs": [
                {**row, "location": {"name": place}, "absolute_url": f"https://{host}/detail/123/"}
            ]
        }
    if kind == "jibe":
        return {
            "jobs": [
                {
                    "data": {
                        "req_id": "123",
                        "slug": "123",
                        "title": title,
                        "city": place,
                        "country": "FR",
                    }
                }
            ]
        }
    if kind == "workday":
        return {
            "total": 1,
            "jobPostings": [
                {
                    "title": title,
                    "locationsText": place,
                    "externalPath": "/job/Paris/Stage-Cloud_REQ123",
                }
            ],
        }
    if kind == "avature_rss":
        return (
            f"<rss><channel><title>jobs</title><item><title>{title}</title>"
            f"<description>France - R-1</description>"
            f"<link>https://{host}/careersmarketplace/JobDetail/France/123</link></item>"
            "</channel></rss>"
        )
    if kind == "eightfold":
        return {
            "status": 200,
            "data": {"positions": [{"id": 123, "name": title, "locations": [place]}]},
        }
    if kind == "rss":
        return (
            f"<rss><channel><title>Worldline</title><item><title>{title} ({place})</title>"
            f"<link>https://{host}/job/stage/123/</link></item></channel></rss>"
        )
    if kind == "successfactors":
        return (
            f'<table><tr class="data-row"><td><a class="jobTitle-link" href="/job/Cloud/123/">'
            f'{title}</a></td><td class="colLocation"><span class="jobLocation">'
            f"{place}</span></td></tr></table>"
        )
    if kind == "teamtailor":
        return (
            f'<ul><li><a href="https://{host}/jobs/123-cloud">{title}</a>'
            '<div class="text-md">Product &amp; Tech · Deezer Paris</div></li></ul>'
        )
    if kind == "siemens":
        return (
            f'<article class="article--result"><h3><a href="https://{host}/JobDetail/123">'
            f'{title}</a></h3><span class="list-item-location">{place}</span></article>'
        )
    if kind == "apple":
        return (
            f'<li class="rc-accordion-item"><h3><a href="/en-us/details/123/cloud">'
            f'{title}</a></h3><div class="job-title-location">Location{place}</div></li>'
        )
    if kind == "google":
        row = ["123", title] + [None] * 7 + [[[place, [], "Paris", None, None, "FR"]]]
        return (
            "<script>AF_initDataCallback({key: 'ds:1', data:" + json.dumps([[row]]) + "});</script>"
        )
    return '"eagerLoadRefineSearch":' + json.dumps(
        {"status": 200, "data": {"jobs": [{"jobId": "123", "title": title, "location": place}]}}
    )


def response(source, payload):
    return httpx.Response(
        200, **({"json": payload} if isinstance(payload, dict) else {"text": payload})
    )


def test_catalog_is_complete_and_registered():
    assert len(EMPLOYERS) == 28
    assert set(EMPLOYERS) <= set(SOURCES) == set(get_args(Source))


@pytest.mark.parametrize("source", EMPLOYERS)
async def test_each_employer_dispatches_to_its_own_board_and_keeps_stage_matches(source):
    calls = []

    def handle(request):
        calls.append(request)
        board = EMPLOYERS[source]
        assert str(request.url).startswith(board.get("stage_url", board["url"]))
        return response(source, fixture(source))

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        jobs = await fetch_jobs(
            client,
            SearchInput(
                name="Careers", sources=[source], keywords="cloud", contract="Stage"
            ).for_source(source),
        )
    assert len(calls) == 1
    assert len(jobs) == 1
    assert jobs[0].source == source
    assert jobs[0].contract == "Stage"
    assert jobs[0].company == EMPLOYERS[source]["name"]
    assert jobs[0].url.startswith("https://" + EMPLOYERS[source]["host"] + "/")


@pytest.mark.parametrize("source", EMPLOYERS)
async def test_restrictions_keep_retry_after_and_never_look_like_empty_success(source):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(429, headers={"Retry-After": "123"}))
    ) as client:
        with pytest.raises(SourceError) as error:
            await fetch_jobs(
                client,
                SearchInput(name="Careers", sources=[source], keywords="cloud").for_source(source),
            )
    assert error.value.retry_after == 123
    assert error.value.status_code == 429


@pytest.mark.parametrize("source", EMPLOYERS)
async def test_challenges_and_changed_schema_are_errors(source):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda r: httpx.Response(200, text="<html><h1>Security challenge</h1></html>")
        )
    ) as client:
        with pytest.raises(SourceError):
            await fetch_jobs(
                client,
                SearchInput(name="Careers", sources=[source], keywords="cloud").for_source(source),
            )


@pytest.mark.parametrize(
    "title,label,expected",
    [
        ("Cloud Engineer", "FullTime", "Not listed"),
        ("Cloud Apprentice", "Intern", "Alternance"),
        ("Cloud CDI", "Intern", "CDI"),
        ("Stage Cloud", "", "Stage"),
        ("Cloud Engineer", "Intern", "Stage"),
    ],
)
def test_contract_classification_does_not_invent_cdi_or_override_explicit_title(
    title, label, expected
):
    assert contract_label(title, label) == expected


@pytest.mark.parametrize(
    "title,place,kwargs",
    [
        ("Senior Cloud Intern", "Paris, France", {}),
        ("Cloud Engineer CDI", "Paris, France", {}),
        ("Stage Cloud", "Berlin, Germany", {}),
        ("Stage Cloud", "Paris, Texas, USA", {}),
        ("Stage Cloud", "Paris, France", {"exclude_keywords": ["cloud"]}),
        ("Stage Cloud", "Lyon, France", {"location": "Paris"}),
    ],
)
async def test_employer_results_keep_existing_contract_location_and_exclusion_filters(
    title, place, kwargs
):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: response("amazon", fixture("amazon", title, place)))
    ) as client:
        assert (
            await fetch_jobs(
                client,
                SearchInput(
                    name="Cloud", source="amazon", keywords="cloud", contract="Stage", **kwargs
                ),
            )
            == []
        )


def test_mixed_ashby_locations_keep_france_secondary_location():
    payload = fixture("qonto", place="Berlin, Germany")
    payload["jobs"][0]["secondaryLocations"] = [
        {"location": "Paris", "address": {"postalAddress": {"addressCountry": "France"}}}
    ]
    assert parse_json_board("qonto", payload)[0].location == "Paris, France"


def test_untrusted_job_urls_and_partial_windows_fail():
    payload = fixture("datadog")
    payload["jobs"][0]["absolute_url"] = "https://careers.datadoghq.com.evil.example/123"
    with pytest.raises(SourceError):
        parse_json_board("datadog", payload)
    with pytest.raises(SourceError):
        parse_json_board("amazon", {"hits": 2, "jobs": []})
    assert parse_json_board("amazon", {"hits": 0, "jobs": []}) == []


def test_explicit_error_inside_http_success_is_not_an_empty_success():
    payload = {"status": 200, "error": {"message": "", "body": ""}, "data": {"positions": []}}
    assert parse_json_board("slb", payload) == []
    payload["error"]["message"] = "Search unavailable"
    with pytest.raises(SourceError):
        parse_json_board("slb", payload)


async def test_workday_discovers_tenant_specific_country_facet_and_rechecks_errors(monkeypatch):
    async def no_wait(_):
        pass

    monkeypatch.setattr("app.employers.asyncio.sleep", no_wait)
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        payload = fixture("salesforce")
        if len(calls) == 1:
            payload["facets"] = [
                {
                    "descriptor": "Country",
                    "facetParameter": "customCountry",
                    "values": [{"descriptor": "France", "id": "fr-id"}],
                }
            ]
            return httpx.Response(200, json=payload)
        assert calls[-1]["appliedFacets"] == {"customCountry": ["fr-id"]}
        return httpx.Response(429, headers={"Retry-After": "90"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(SourceError) as error:
            await fetch_jobs(
                client, SearchInput(name="Cloud", source="salesforce", keywords="cloud")
            )
    assert len(calls) == 2
    assert error.value.retry_after == 90


def test_google_reads_hidden_french_location_and_rejects_unknown_markup():
    assert parse_html_board("google", fixture("google"))[0].location == "Paris, France"
    with pytest.raises(SourceError):
        parse_html_board("google", "<h1>Blocked</h1>")


async def test_workday_remembers_the_france_facet_between_scans(monkeypatch):
    async def no_wait(_):
        pass

    monkeypatch.setattr("app.employers.asyncio.sleep", no_wait)
    calls = []

    def handle(request):
        calls.append(json.loads(request.content))
        payload = fixture("pwc")
        payload["facets"] = [
            {
                "descriptor": "Country",
                "facetParameter": "locationCountry",
                "values": [{"descriptor": "France", "id": "fr-id"}],
            }
        ]
        return httpx.Response(200, json=payload)

    search = SearchInput(name="Cloud", source="pwc", keywords="cloud")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        await fetch_jobs(client, search)
        assert len(calls) == 2
        await fetch_jobs(client, search)
    # The second scan sends one request, already filtered on France.
    assert len(calls) == 3
    assert calls[-1]["appliedFacets"] == {"locationCountry": ["fr-id"]}


def test_google_and_apple_searches_with_no_results_are_empty_not_errors():
    # Live markup from 2026-12-18 for a keyword with no French match.
    google = (
        "<script>AF_initDataCallback({key: 'ds:1', hash: '2', "
        "data:[null,null,0,20], sideChannel: {}});</script>"
    )
    assert parse_html_board("google", google) == []
    apple = (
        '<div id="search-no-search-results" class="text-center">'
        '<h3 class="t-quote-reduced">There are no results that match your search.</h3></div>'
    )
    assert parse_html_board("apple", apple) == []
    # A missing first row with a non-zero count is still a layout change.
    with pytest.raises(SourceError):
        parse_html_board(
            "google", "<script>AF_initDataCallback({key: 'ds:1', data:[null,null,5,20]});</script>"
        )
