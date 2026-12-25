import httpx
import pytest

from app.models import SearchInput
from app.providers import RESTRICTED, parse_francetravail, parse_wttj
from app.sources import SourceError, fetch_jobs
from app.store import Store

PAYLOAD = {
    "data": [
        {
            "reference": "one",
            "name": "DevOps",
            "slug": "devops-paris",
            "organization": {"name": "Example", "slug": "example"},
            "office": {"city": "Paris", "country_code": "FR"},
            "contract_type": "apprenticeship",
            "published_at": "2026-10-05T10:00:00Z",
        }
    ]
}
HTML = """<ul class="result-list">
<li class="result" data-id-offre="ABC123"><h2>
<span class="media-heading-title">DevOps alternance</span></h2>
<p class="subtext">Example - <span>75 - PARIS</span></p>
<div class="media-right"><p class="contrat">CDD<span>Temps plein</span></p></div>
<p class="date">Publié aujourd'hui</p></li></ul>"""


def test_public_source_parsers():
    job = parse_wttj(PAYLOAD)[0]
    assert job.contract == "Alternance"
    assert job.url.endswith("/example/jobs/devops-paris")
    assert job.published_precision == "second"
    job = parse_francetravail(HTML)[0]
    assert job.company == "Example"
    assert job.contract == "Alternance"
    assert job.published_at is None
    assert parse_wttj({"data": []}) == []
    foreign = {"data": [{**PAYLOAD["data"][0], "office": {"city": "Krakow", "country_code": "PL"}}]}
    assert parse_wttj(foreign) == []
    unknown_country = {"data": [{**PAYLOAD["data"][0], "office": {"city": "Paris"}}]}
    assert parse_wttj(unknown_country) == []
    with pytest.raises(SourceError):
        parse_francetravail("<html>Security check</html>")
    with pytest.raises(SourceError):
        parse_wttj({"unexpected": []})


@pytest.mark.asyncio
@pytest.mark.parametrize("source", list(RESTRICTED))
async def test_unavailable_sources_never_succeed_with_zero(source, monkeypatch):
    monkeypatch.delenv("JOBTEASER_CDP_ENDPOINT", raising=False)
    search = SearchInput(name="test", sources=[source], keywords="devops").for_source(source)
    async with httpx.AsyncClient() as client:
        with pytest.raises(SourceError, match="integration unavailable"):
            await fetch_jobs(client, search)


@pytest.mark.asyncio
async def test_wttj_native_contract_and_local_location():
    def respond(request):
        assert request.url.params["contract_type[]"] == "apprenticeship"
        return httpx.Response(200, json=PAYLOAD)

    search = SearchInput(
        name="test", sources=["wttj"], keywords="devops", contract="Alternance", location="Paris"
    ).for_source("wttj")
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        assert len(await fetch_jobs(client, search)) == 1
        assert await fetch_jobs(client, search.model_copy(update={"location": "Lyon"})) == []


PARTNER_INTERNSHIP = """<ul class="result-list">
<li class="result" data-id-offre="9161373">
<img alt="Origine de l'offre : APEC" src="apec80.png">
<h2><span class="media-heading-title">Ingénieur devOps - Stage - F/H</span></h2>
<p class="subtext">Atos - <span>67 - Strasbourg</span></p>
<div class="media-right"><p class="contrat">CDD<span>Non renseigné</span></p></div>
<p class="date">Publié il y a 2 jours</p></li></ul>"""


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("contract", "query", "found"),
    [("Stage", "devops stage", 1), ("CDD", "devops", 0), ("any", "devops", 1)],
)
async def test_france_travail_partner_internships(contract, query, found):
    """APEC and other partner boards label internships CDI or CDD; the title decides."""
    seen = {}

    def handler(request):
        seen.update(request.url.params)
        return httpx.Response(200, text=PARTNER_INTERNSHIP)

    search = SearchInput(
        name="test", sources=["francetravail"], keywords="devops", contract=contract
    ).for_source("francetravail")
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        jobs = await fetch_jobs(client, search)
    assert seen["motsCles"] == query
    assert seen["tri"] == "1"
    assert len(jobs) == found
    assert all(job.contract == "Stage" for job in jobs)


def test_france_travail_boundary_is_forgotten_only_once(tmp_path):
    path = str(tmp_path / "jobs.sqlite3")
    store = Store(path)
    search = store.add_search(SearchInput(name="test", keywords="devops"))
    store.db.execute("DELETE FROM app_state WHERE key='francetravail_date_order'")
    store.mark_seen(search["id"], "francetravail", ["francetravail:1"])
    store.mark_seen(search["id"], "linkedin", ["linkedin:1"])
    store.close()
    store = Store(path)
    assert not store.has_seen(search["id"], "francetravail")
    assert store.has_seen(search["id"], "linkedin")
    store.mark_seen(search["id"], "francetravail", ["francetravail:2"])
    store.close()
    store = Store(path)
    assert store.has_seen(search["id"], "francetravail")
    store.close()


@pytest.mark.parametrize(
    ("subtext", "company"),
    [
        ("\nAtos\n&nbsp;-&nbsp;<span>67 - Strasbourg</span>", "Atos"),
        ("\n<span>33 - Bordeaux</span>", "Not listed"),
        ("Saint-Gobain - <span>75 - Paris</span>", "Saint-Gobain"),
    ],
)
def test_france_travail_company_name(subtext, company):
    html = PARTNER_INTERNSHIP.replace("Atos - <span>67 - Strasbourg</span>", subtext)
    assert parse_francetravail(html)[0].company == company
