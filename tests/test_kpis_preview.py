import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.preview import preview


def client_and_headers(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "kpi.sqlite3")), run_monitor=False)
    client = TestClient(app)
    client.__enter__()
    token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
    return app, client, {"Authorization": "Bearer " + token.json()["token"]}


def job(id, title, location="Paris", source="linkedin", contract="Alternance"):
    return Job(source, id, title, "Example", location,
               f"https://www.linkedin.com/jobs/view/{id}", contract=contract)


def test_preview_counts_tiers_location_exclusions_and_sources():
    import json
    from dataclasses import asdict

    payloads = ["not json", *(json.dumps(asdict(j)) for j in (
        job("1", "Alternance Data Engineer"),
        job("2", "Alternance Data Analyst", location="Lyon"),
        job("3", "Alternance Senior Data Engineer"),
        job("4", "Alternance Cloud Engineer"),
        job("5", "Data Engineer", location="Berlin, Germany"),
    ))]
    search = SearchInput(name="p", keywords="data", location="France",
                         exclude_keywords=["senior"])
    result = preview(payloads, search)
    assert result["total"] == 2 and result["total"] == result["strong"] + result["possible"]
    paris = preview(payloads, search.model_copy(update={"location": "Paris"}))
    assert paris["total"] == 1


def test_preview_endpoint_summary_kpis_and_opened_filter(tmp_path):
    app, client, headers = client_and_headers(tmp_path)
    try:
        store = app.state.store
        search = store.add_search(SearchInput(name="Data", sources=["linkedin"], keywords="data"))
        config = SearchInput.model_validate(search).for_source("linkedin")
        store.record_scan(search["id"], config, [job("1", "Data Engineer")], 1)
        store.record_scan(search["id"], config, [job("1", "Data Engineer"),
                                                 job("2", "Data Analyst")], 1)
        body = {"name": "x", "sources": ["linkedin"], "keywords": "data"}
        result = client.post("/api/searches/preview", json=body, headers=headers).json()
        assert result == {"total": 2, "strong": 2, "possible": 0, "hours": 24}
        other = {**body, "sources": ["hellowork"]}
        empty = client.post("/api/searches/preview", json=other, headers=headers).json()
        assert empty["total"] == 0
        store.db.execute("INSERT INTO user_bans(user_id,name,normalized,created_at) "
                         "VALUES (1,'Example','example',0)")
        store.db.commit()
        assert client.post("/api/searches/preview", json=body, headers=headers).json()["total"] == 0
        store.db.execute("DELETE FROM user_bans")
        store.db.commit()

        summary = client.get("/api/status", headers=headers).json()["summary"]
        # Both offers were queued as alerts; skipped baselines and near misses would not count.
        assert summary["found_24h"] == 2
        store.db.execute("UPDATE user_job_state SET status='baseline' WHERE job_key='linkedin:1'")
        store.db.commit()
        summary = client.get("/api/status", headers=headers).json()["summary"]
        assert summary["found_24h"] == 1
        assert time.time() - summary["last_found_at"] < 60

        key = "linkedin:2"
        assert client.get("/api/jobs?opened=true", headers=headers).json() == []
        assert client.post(f"/api/jobs/{key}/opened", headers=headers).status_code == 200
        first = store.db.execute("SELECT opened_at FROM user_job_state WHERE job_key=?",
                                 (key,)).fetchone()[0]
        client.post(f"/api/jobs/{key}/opened", headers=headers)
        assert store.db.execute("SELECT opened_at FROM user_job_state WHERE job_key=?",
                                (key,)).fetchone()[0] == first
        assert [j["key"] for j in client.get("/api/jobs?opened=true", headers=headers).json()] \
            == [key]
        client.patch(f"/api/jobs/{key}/application", json={"applied": True}, headers=headers)
        assert client.get("/api/jobs?opened=true", headers=headers).json() == []
        assert client.post("/api/jobs/missing/opened", headers=headers).status_code == 404
    finally:
        client.__exit__(None, None, None)
