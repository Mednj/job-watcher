import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.publication import publication_sort_time
from app.store import Store

OBSERVED = datetime(2026, 11, 30, 12, tzinfo=UTC).timestamp()


def publication(label="", date=None):
    return publication_sort_time(
        json.dumps({"published_label": label, "published_at": date}), OBSERVED
    )


@pytest.mark.parametrize(
    "label,age",
    [
        ("il y a 2 heures", 7200),
        ("Publié il y a 3 jours", 259200),
        ("il y a 15 min", 900),
        ("il y a 1 j", 86400),
        ("2 hours ago", 7200),
        ("30 minutes ago", 1800),
        ("moins d’une heure", 3600),
        ("less than a minute ago", 60),
        ("1 semaine", 604800),
        ("il y a 2 mois", 5184000),
        ("1 year ago", 31536000),
        ("il y a 1,5 heure", 5400),
        ("à l'instant", 0),
    ],
)
def test_relative_labels_use_observation_time(label, age):
    assert publication(label) == OBSERVED - age


def test_absolute_dates_precision_and_unknown_labels():
    assert publication("il y a 2 heures", "2026-11-29T12:00:00+01:00") == (
        datetime(2026, 11, 29, 11, tzinfo=UTC).timestamp()
    )
    assert publication("il y a 2 heures", "2026-11-30") == OBSERVED - 7200
    assert publication("il y a 2 jours", "2026-11-28") == OBSERVED - 216000
    assert publication("aujourd'hui") == OBSERVED - 43200
    assert publication("hier") == OBSERVED - 129600
    assert publication("not provided", "invalid") is None
    assert publication("") is None
    assert publication("9" * 400 + " days ago") is None
    assert publication_sort_time("invalid json", OBSERVED) is None


def put(store, search, config, id, label, date=None):
    job = Job(
        "linkedin",
        id,
        "Cloud engineer",
        "Example",
        "Paris",
        "https://example.com/" + id,
        published_label=label,
        published_at=date,
    )
    store.record_scan(search["id"], config, [job], 1)
    store.db.execute("UPDATE jobs SET last_seen=? WHERE key=?", (OBSERVED, job.key))
    store.db.commit()
    return job.key


def test_sorting_precedes_limit_unknowns_stay_last_and_user_data_stays_private(tmp_path):
    store = Store(str(tmp_path / "sorting.sqlite3"))
    config = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
    search = store.add_search(config)
    oldest = put(store, search, config, "oldest", "il y a 2 jours")
    newest = put(store, search, config, "newest", "il y a 2 heures")
    unknown = put(store, search, config, "unknown", "not provided")
    alice = store.add_user("alice", "test-password-only")
    private = store.add_search(config, alice["id"])
    put(store, private, config, "private", "il y a 1 minute")
    assert [j["key"] for j in store.jobs(sort="published_desc")] == [newest, oldest, unknown]
    assert [j["key"] for j in store.jobs(sort="published_asc")] == [oldest, newest, unknown]
    assert store.jobs(limit=1, sort="published_asc")[0]["key"] == oldest
    assert store.jobs(limit=1, sort="published_desc")[0]["key"] == newest
    assert store.jobs(query="not provided", sort="published_desc")[0]["key"] == unknown
    assert store.jobs(source="hellowork", sort="published_desc") == []
    assert len(store.jobs(user_id=alice["id"], sort="published_desc")) == 1
    # A later API refresh must not make an unchanged relative label newer.
    first = store.jobs(sort="published_desc")[0]["publication_sort_at"]
    assert store.jobs(sort="published_desc")[0]["publication_sort_at"] == first
    with pytest.raises(ValueError):
        store.jobs(sort="drop table jobs")
    store.close()


def test_api_accepts_sort_and_rejects_invalid_values(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api-sort.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        config = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
        search = app.state.store.add_search(config)
        old = put(app.state.store, search, config, "old", "il y a 1 semaine")
        new = put(app.state.store, search, config, "new", "il y a 1 heure")
        for sort, key in (("published_asc", old), ("published_desc", new)):
            response = client.get(f"/api/jobs?sort={sort}&limit=1", headers=headers)
            assert response.status_code == 200
            assert response.json()[0]["key"] == key
        assert client.get("/api/jobs?sort=invalid", headers=headers).status_code == 422
