import json

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.employer_catalog import PAUSED
from app.main import create_app
from app.models import Job, SearchInput
from app.providers import RESTRICTED, UNAVAILABLE
from app.publication import publication_is_precise

OBSERVED = 1_800_000_000


@pytest.mark.parametrize(
    "label,date,precise",
    [
        ("il y a 15 min", None, True),
        ("il y a 2 heures", None, True),
        ("il y a 3 jours", None, False),
        ("aujourd'hui", None, False),
        ("", "2026-12-11T09:30:00Z", True),
        ("", "2026-12-11", False),
        ("il y a 20 minutes", "2026-12-11", True),
        ("not provided", None, False),
        ("", None, False),
    ],
)
def test_publication_precision_only_trusts_sub_day_information(label, date, precise):
    job = {"published_label": label, "published_at": date}
    assert publication_is_precise(job, OBSERVED) is precise


def test_placeholder_sources_are_reported_but_jobteaser_is_not():
    placeholders = set(UNAVAILABLE) - set(PAUSED)
    assert placeholders == {"apec", "glassdoor", "indeed", "monster"}
    assert placeholders < set(RESTRICTED)


def test_jobs_api_lists_matched_searches_and_status_lists_unavailable_sources(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "feed.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        store = app.state.store
        cloud = SearchInput(name="Cloud Paris", source="linkedin", keywords="cloud")
        devops = SearchInput(name="DevOps", source="linkedin", keywords="devops")
        cloud_search, devops_search = store.add_search(cloud), store.add_search(devops)
        job = Job(
            "linkedin", "42", "Cloud DevOps engineer", "Example", "Paris",
            "https://www.linkedin.com/jobs/view/42", published_label="il y a 10 minutes",
        )
        store.record_scan(cloud_search["id"], cloud, [job], 1)
        store.record_scan(devops_search["id"], devops, [job], 1)
        alice = store.add_user("alice", "test-password-only")
        store.add_search(SearchInput(name="Alice secret", source="linkedin", keywords="x"),
                         alice["id"])

        status = client.get("/api/status", headers=headers).json()
        assert status["unavailable_sources"] == list(UNAVAILABLE)
        assert status["paused_sources"] == PAUSED
        assert status["source_issues"] == {}
        jobs = client.get("/api/jobs?include_unmatched=true", headers=headers).json()
        assert [j["key"] for j in jobs] == [job.key]
        assert jobs[0]["matched_searches"] == ["Cloud Paris", "DevOps"]
        assert jobs[0]["publication_precise"] is True
        assert json.dumps(jobs).count("Alice secret") == 0


def test_installable_app_files_are_served(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "pwa.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        page = client.get("/").text
        assert "/static/manifest.webmanifest" in page
        manifest = client.get("/static/manifest.webmanifest").json()
        assert manifest["start_url"] == "/" and manifest["display"] == "standalone"
        for icon in manifest["icons"]:
            assert client.get(icon["src"]).status_code == 200
        worker = client.get("/sw.js")
        assert worker.status_code == 200
        assert worker.headers["content-type"].startswith("text/javascript")
        assert "/api/" in worker.text  # API calls are never cached
