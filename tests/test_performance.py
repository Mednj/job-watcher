import time

from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput
from app.performance import source_performance
from app.store import Store


def test_per_board_volume_speed_and_health(tmp_path):
    store = Store(str(tmp_path / "perf.sqlite3"))
    saved = store.add_search(SearchInput(name="Cloud", sources=["linkedin", "hellowork"],
                                         keywords="cloud"))
    linkedin = SearchInput.model_validate(saved).for_source("linkedin")
    jobs = [
        Job("linkedin", "1", "Cloud engineer", "A", "Paris", "u1",
            published_label="il y a 5 minutes"),
        Job("linkedin", "2", "Cloud architect", "B", "Paris", "u2",
            published_label="aujourd'hui"),
    ]
    store.record_scan(saved["id"], linkedin, jobs, 1)
    now = time.time()
    store.db.execute("UPDATE jobs SET last_seen=?", (now - 60,))
    store.db.execute("UPDATE user_job_state SET status='sent',detected_at=?,sent_at=?",
                     (now - 60, now))
    store.db.commit()
    store.record_failure(saved["id"], "Source returned HTTP 500", source="hellowork")

    data = source_performance(store, 1, now)
    rows = {row["source"]: row for row in data["sources"]}
    assert data["days"] == 7
    li, hw = rows["linkedin"], rows["hellowork"]
    assert li["offers"] == 2 and li["alerts"] == 2 and li["offers_per_day"] == 0.3
    assert li["median_found_to_alert_s"] == 60
    # Only the precise "il y a 5 minutes" offer is timed: ~5 min before discovery + 1 min.
    assert li["timed_alerts"] == 1
    assert 350 <= li["median_publish_to_alert_s"] <= 370
    assert li["failing"] == 0 and li["searches"] == 1
    assert hw["offers"] == 0 and hw["failing"] == 1 and "HTTP 500" in hw["error"]
    assert source_performance(store, store.add_user("bob", "test-password-x")["id"]) == {
        "days": 7, "sources": []
    }
    store.close()


def test_performance_api(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "api.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        token = client.post("/api/auth/login", json={"username": "admin", "password": "admin@"})
        headers = {"Authorization": "Bearer " + token.json()["token"]}
        assert client.get("/api/source-performance", headers=headers).json() == {
            "days": 7, "sources": []
        }
        assert client.get("/api/source-performance").status_code == 401
