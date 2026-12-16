import httpx

from app.employers import fetch_employer
from app.models import Job, SearchInput
from app.store import Store

TITLE = (
    "Stage - Développement d'applications de paiement inter-bancaires et de "
    "signature électronique (F/H)"
)


def worldline(number, title=TITLE, contract="Stage"):
    return Job("worldline", number, title, "Worldline", "Blois, 41, FR",
               f"https://jobs.worldline.com/job/x/{number}/", contract=contract)


def test_priority_company_internship_matches_whatever_the_title():
    search = SearchInput(name="Java", source="worldline", keywords="java", contract="Stage")
    assert worldline("1").match_tier(search) is None
    priority = search.model_copy(update={"priority_companies": ["worldline"]})
    assert priority.model_dump().get("priority_companies") is None
    assert worldline("1").match_tier(priority) == "strong"
    # Still internships only, and exclusions still win.
    assert worldline("2", "Senior Java Developer (F/H)", "CDI").match_tier(priority) is None
    excluded = priority.model_copy(update={"exclude_keywords": ["paiement"]})
    assert worldline("3").match_tier(excluded) is None
    # Searches that are not internship searches are unchanged.
    anything = SearchInput(name="Java", source="worldline", keywords="java",
                           priority_companies=["worldline"])
    assert worldline("4").match_tier(anything) is None


def test_priority_internship_is_stored_listed_and_alerted(tmp_path):
    store = Store(str(tmp_path / "p.sqlite3"))
    saved = store.add_search(
        SearchInput(name="Java", source="worldline", keywords="java", contract="Stage")
    )
    config = SearchInput.model_validate(saved).for_source("worldline")
    assert store.record_scan(saved["id"], config, [worldline("1")], 1) == 0
    store.add_priority_company("Worldline")
    saved = store.search(saved["id"])
    assert saved["priority_companies"] == ["worldline"]
    config = SearchInput.model_validate(saved).for_source("worldline")
    assert store.record_scan(saved["id"], config, [worldline("1")], 1) == 1
    assert [j["key"] for j in store.jobs()] == ["worldline:1"]
    first = store.next_delivery()
    assert first["key"] == "worldline:1" and first["priority"] is True
    # The saved search config never stores the user's priority list.
    raw = store.db.execute("SELECT config FROM searches").fetchone()[0]
    assert "priority_companies" not in raw
    store.close()


async def test_priority_employer_board_is_asked_for_every_internship():
    seen = []

    def handler(request):
        seen.append(request.url.params.get("keywords"))
        return httpx.Response(200, text=(
            "<rss><channel><title>Jobs</title><item>"
            f"<title>{TITLE.replace('(F/H)', '')}(Blois, 41, FR)</title>"
            "<link>https://jobs.worldline.com/job/x/77/</link>"
            "</item></channel></rss>"
        ))

    plain = SearchInput(name="Java", source="worldline", keywords="java", contract="Stage")
    priority = plain.model_copy(update={"priority_companies": ["worldline"]})
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        assert await fetch_employer(client, plain) == []
        jobs = await fetch_employer(client, priority)
    assert seen == ["java", "stage"]
    assert [job.key for job in jobs] == ["worldline:77"]
