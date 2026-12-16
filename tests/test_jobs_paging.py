from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput


def test_jobs_api_pages_through_every_offer_with_a_total(tmp_path):
    """A burst of offers must never push older ones out of reach: every offer is
    reachable through limit/offset, and X-Total-Count says how many pages exist."""
    app = create_app(Settings(database=str(tmp_path / "paging.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        store = app.state.store
        search = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
        saved = store.add_search(search)
        jobs = [
            Job("linkedin", str(n), f"Cloud engineer {n}", f"Company {n}", "Paris",
                f"https://www.linkedin.com/jobs/view/{n}")
            for n in range(130)
        ]
        store.record_scan(saved["id"], search, jobs, 1)

        seen = []
        for offset in (0, 50, 100):
            response = client.get(
                f"/api/jobs?include_unmatched=true&limit=50&offset={offset}", headers=headers
            )
            assert response.status_code == 200
            assert response.headers["X-Total-Count"] == "130"
            seen += [job["key"] for job in response.json()]
        assert len(seen) == 130 and set(seen) == {job.key for job in jobs}

        filtered = client.get(
            "/api/jobs?include_unmatched=true&limit=50&q=engineer%2012", headers=headers
        )
        # "engineer 12" plus 120-129.
        assert filtered.headers["X-Total-Count"] == "11"
        assert len(filtered.json()) == 11

        past_end = client.get(
            "/api/jobs?include_unmatched=true&limit=50&offset=500", headers=headers
        )
        assert past_end.json() == [] and past_end.headers["X-Total-Count"] == "130"


def test_date_posted_filter_follows_the_publication_date_shown(tmp_path):
    import time

    from app.publication import posted_since

    now = time.time()
    cutoff = now - 5 * 3600
    payload = '{{"published_label": "{}"}}'
    # Precise publication times decide.
    assert posted_since(payload.format("il y a 2 heures"), now, now - 10 * 86400, cutoff) == 1
    assert posted_since(payload.format("il y a 6 heures"), now, now, cutoff) == 0
    # A day-precise date still decides: an offer published 3 days ago and found just
    # now must not appear under "last 5 hours" (it would look out of place).
    assert posted_since(payload.format("il y a 3 jours"), now, now - 60, cutoff) == 0
    # No publication date at all: the time we found it decides.
    assert posted_since(payload.format(""), now, now - 60, cutoff) == 1
    assert posted_since(payload.format(""), now, now - 6 * 3600, cutoff) == 0
    assert posted_since("not json", now, now - 60, cutoff) == 1

    app = create_app(Settings(database=str(tmp_path / "posted.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        store = app.state.store
        search = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
        saved = store.add_search(search)
        labels = {"1": "il y a 1 heure", "2": "il y a 10 heures", "3": "il y a 3 jours",
                  "4": "il y a 2 semaines", "5": ""}
        jobs = [
            Job("linkedin", n, f"Cloud engineer {n}", "Example", "Paris",
                f"https://www.linkedin.com/jobs/view/{n}", published_label=label)
            for n, label in labels.items()
        ]
        store.record_scan(saved["id"], search, jobs, 1)
        # All found just now: the publication dates shown must decide, not the
        # discovery time. Offer 5 has no publication date, so its found time counts.
        store.db.execute("UPDATE user_job_state SET detected_at=?", (now - 60,))

        def titles(posted):
            response = client.get(
                f"/api/jobs?include_unmatched=true&posted={posted}", headers=headers
            )
            assert response.headers["X-Total-Count"] == str(len(response.json()))
            return sorted(job["title"][-1] for job in response.json())

        assert titles("5h") == ["1", "5"]
        assert titles("24h") == ["1", "2", "5"]
        # "3 jours" is day-precise, but 3 days back is still inside the week.
        assert titles("week") == ["1", "2", "3", "5"]
        assert client.get("/api/jobs?posted=1y", headers=headers).status_code == 422
