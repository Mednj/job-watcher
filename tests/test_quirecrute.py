import httpx
import pytest

from app.models import SearchInput
from app.quirecrute import parse_quirecrute
from app.sources import SourceError, fetch_jobs

CARD = """<li class="carte"><div class="carte-corps">
<div class="carte-tete"><h2><a class="lien-carte" href="/offre/stage-cloud-exemple-123">
Stage Ingénieur Cloud</a></h2></div><p class="carte-entreprise">Example &amp; Co</p>
<ul class="faits"><li>Lyon (69)</li><li class="contrat contrat-stage">Stage</li></ul>
<span class="quand">il y a 2 jours</span></div></li>"""
EMPTY = '<form><input name="q"></form><div class="vide"><p>Aucune offre ne correspond.</p></div>'


def page(cards=CARD):
    return '<ul class="liste">' + cards + "</ul>"


def search(**kwargs):
    return SearchInput(name="QuiRecrute", source="quirecrute", keywords="cloud", **kwargs)


def test_parser_preserves_metadata_and_relative_dates():
    job = parse_quirecrute(page())[0]
    assert job.key == "quirecrute:123"
    assert job.title == "Stage Ingénieur Cloud"
    assert job.company == "Example & Co"
    assert job.location == "Lyon (69)"
    assert job.contract == "Stage"
    assert job.url == "https://quirecrute.fr/offre/stage-cloud-exemple-123"
    assert job.published_label == "il y a 2 jours"
    assert job.published_at is None
    assert parse_quirecrute(EMPTY) == []


@pytest.mark.parametrize(
    "html",
    [
        "<h1>Verify you are human</h1>",
        page(""),
        page(CARD.replace('class="carte-entreprise"', 'class="changed"')),
        page(
            CARD.replace('href="/offre/stage-cloud-exemple-123"', 'href="https://evil.example/123"')
        ),
        page(CARD.replace("Lyon (69)", "")),
        page(CARD.replace("Stage Ingénieur Cloud", "")),
        page(CARD + CARD),
        EMPTY + page(CARD.replace('class="carte"', 'class="changed"')),
        page(CARD + '<li class="changed">Incomplete offer</li>'),
    ],
)
def test_unknown_malformed_or_duplicate_cards_are_errors(html):
    with pytest.raises(SourceError):
        parse_quirecrute(html)


@pytest.mark.parametrize("contract", ["any", "Stage", "CDI", "CDD", "Alternance", "Freelance"])
async def test_native_contract_filter_and_local_checks(contract):
    def respond(request):
        assert request.url.host == "quirecrute.fr"
        expected = {"q": "cloud", "titre": "1"}
        if contract != "any":
            expected["contrat"] = contract.upper()
        assert dict(request.url.params) == expected
        return httpx.Response(
            200, text=page(), headers={"Content-Type": "text/html; charset=utf-8"}
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        jobs = await fetch_jobs(client, search(contract=contract, location="Lyon"))
        assert len(jobs) == (1 if contract in ("any", "Stage") else 0)
        assert await fetch_jobs(client, search(contract=contract, location="Paris")) == []
        assert (
            await fetch_jobs(client, search(contract=contract, exclude_keywords=["example"])) == []
        )


async def test_senior_internship_recommendation_is_rejected():
    html = page(CARD.replace("Stage Ingénieur Cloud", "Stage Senior Cloud engineer"))
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, text=html))
    ) as client:
        assert await fetch_jobs(client, search(contract="Stage")) == []


async def test_it_translation():
    def respond(request):
        assert request.url.params["q"] == "informatique"
        return httpx.Response(200, text=page())

    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        config = search().model_copy(update={"keywords": "IT"})
        assert len(await fetch_jobs(client, config)) == 1


@pytest.mark.parametrize("code", [403, 429, 999, 500])
async def test_access_errors(code):
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(code, headers={"Retry-After": "600"})
        )
    ) as client:
        with pytest.raises(SourceError) as exc:
            await fetch_jobs(client, search())
    assert str(code) in str(exc.value)
    if code != 500:
        assert exc.value.retry_after == 600


async def test_network_failure_and_unsupported_experience():
    def failed(request):
        raise httpx.ConnectError("unavailable")

    async with httpx.AsyncClient(transport=httpx.MockTransport(failed)) as client:
        with pytest.raises(SourceError, match="timed out"):
            await fetch_jobs(client, search())
        with pytest.raises(SourceError, match="experience"):
            await fetch_jobs(client, search(experience="entry"))
