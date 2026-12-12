"""Wording-tolerant matching: word forms, synonyms, tiers, near misses and feedback."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.matching import canon, score, suggestions
from app.models import Job, SearchInput
from app.store import Store
from app.telegram import format_message


def search(keywords, **kwargs):
    return SearchInput(name="Search", source="linkedin", keywords=keywords, **kwargs)


def job(title, number="1", source="linkedin", contract="Not listed"):
    return Job(source, number, title, "Example", "Paris", f"https://x.test/{number}", contract)


@pytest.mark.parametrize(
    ("word", "form"),
    [
        ("ingenieure", "ingenieur"),
        ("ingenieurs", "ingenieur"),
        ("developpeuse", "developpeur"),
        ("administratrice", "administrateur"),
        ("technicienne", "technicien"),
        ("consultante", "consultant"),
        ("reseaux", "reseau"),
        ("devops", "devops"),
        ("aws", "aws"),
    ],
)
def test_word_forms(word, form):
    assert canon(word) == form


@pytest.mark.parametrize(
    ("keywords", "title"),
    [
        ("ingénieur cloud", "Ingénieure Cloud (H/F)"),
        ("ingénieur cloud", "Cloud Engineer"),
        ("ingénieur cloud", "Ingénieur AWS"),
        ("ingénieur devops", "SRE Engineer - F/H"),
        ("ingénieur devops", "Site Reliability Engineer"),
        ("développeur", "Développeuse full stack"),
        ("développeur full stack", "Fullstack Developer"),
        ("administrateur systèmes et réseaux", "Administratrice Système Réseau"),
        ("data engineer", "Ingénieur Données"),
        ("chef de projet informatique", "IT Project Manager"),
        ("senior devops", "Sr. DevOps Engineer"),
        ("cybersécurité", "Analyste SOC"),
    ],
)
def test_strong_matches_across_wording(keywords, title):
    assert score(title, keywords)[0] == "strong"
    assert job(title).matches(search(keywords))


@pytest.mark.parametrize(
    ("keywords", "title"),
    [
        ("ingénieur cloud", "Architecte Cloud"),
        ("ingénieur devops", "Consultant DevOps"),
        ("développeur python django api", "Python Django API lead"),
    ],
)
def test_possible_matches_are_alerted_and_labeled(keywords, title):
    assert score(title, keywords)[0] == "possible"
    assert job(title).matches(search(keywords))
    message = format_message({**job(title).to_dict(), "match_tier": "possible"})
    assert message.startswith("<b>Possible match · Linkedin</b>")


@pytest.mark.parametrize(
    ("keywords", "title"),
    [
        ("ingénieur cloud devops", "Ingénieur Cloud Network"),
        ("cloud", "Responsable multicloud"),
    ],
)
def test_near_misses_are_kept_but_not_alerted(keywords, title):
    assert job(title).match_tier(search(keywords)) == "near"
    assert not job(title).matches(search(keywords))


@pytest.mark.parametrize(
    ("keywords", "title"),
    [
        ("cloud", "Conseiller tourisme"),
        ("développeur python", "Développeur Java"),
        ("ingénieur", "Comptable"),
    ],
)
def test_unrelated_titles_are_dropped(keywords, title):
    assert job(title).match_tier(search(keywords)) is None


def test_search_terms_make_a_full_match():
    assert job("Platform Reliability Lead").match_tier(search("devops")) is None
    configured = search("devops", synonyms=["platform reliability"])
    assert job("Platform Reliability Lead").match_tier(configured) == "strong"


def test_exclusions_and_contract_filters_still_apply():
    assert job("Senior Cloud Engineer").match_tier(search("cloud")) == "strong"
    assert job("Senior Cloud Engineer").match_tier(
        search("cloud", exclude_keywords=["senior"])
    ) is None
    cdd = job("Cloud Engineer", source="hellowork", contract="CDD")
    assert cdd.match_tier(search("cloud", contract="CDI").for_source("hellowork")) is None


def test_suggestions_skip_covered_words():
    assert suggestions("Ingénieur Kubernetes Platform (H/F)", "ingénieur cloud") == [
        "kubernetes",
        "platform",
    ]


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "matching.sqlite3"))
    yield database
    database.close()


def test_near_miss_is_stored_hidden_and_promoted_when_it_matches(store):
    config = search("ingénieur cloud devops")
    saved = store.add_search(config)
    near = job("Ingénieur Cloud Network", "7")
    assert store.record_scan(saved["id"], config, [near], 1) == 0
    assert store.next_delivery() is None
    assert store.jobs() == []
    assert [x["key"] for x in store.jobs(status="near_miss")] == ["linkedin:7"]
    assert store.summary()["near_miss"] == 1 and store.summary()["jobs"] == 0

    # Feedback: the user marks it relevant and adds a suggested term.
    result = store.term_suggestions("linkedin:7", 1)
    assert result["searches"][0]["terms"] == ["network"]
    store.add_synonyms(saved["id"], ["network"], 1)
    updated = SearchInput.model_validate(store.search(saved["id"])).for_source("linkedin")
    assert store.record_scan(saved["id"], updated, [near], 1) == 1
    assert store.next_delivery()["key"] == "linkedin:7"


def test_possible_match_is_alerted_with_its_label(store):
    config = search("ingénieur cloud")
    saved = store.add_search(config)
    assert store.record_scan(saved["id"], config, [job("Architecte Cloud", "3")], 1) == 1
    pending = store.next_delivery()
    assert pending["match_tier"] == "possible"
    assert format_message(pending).startswith("<b>Possible match")


def test_api_feedback_flow(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post(
            "/api/auth/login", json={"username": "admin", "password": "admin@"}
        ).json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        created = client.post(
            "/api/searches",
            json={"name": "Cloud", "sources": ["linkedin"], "keywords": "ingénieur cloud devops"},
        ).json()
        store = app.state.store
        config = SearchInput.model_validate(store.search(created["id"])).for_source("linkedin")
        store.record_scan(created["id"], config, [job("Ingénieur Cloud Network", "9")], 1)
        listed = client.get("/api/jobs", params={"status": "near_miss"}).json()
        assert [x["key"] for x in listed] == ["linkedin:9"]
        assert listed[0]["match_tier"] == "near"
        suggested = client.get("/api/jobs/linkedin:9/term-suggestions").json()
        assert suggested["searches"][0]["terms"] == ["network"]
        updated = client.post(
            f"/api/searches/{created['id']}/synonyms", json={"terms": ["network"]}
        ).json()
        assert updated["synonyms"] == ["network"]
        assert client.get("/api/jobs/linkedin:404/term-suggestions").status_code == 404
        assert client.post("/api/searches/999/synonyms", json={"terms": ["x"]}).status_code == 404
