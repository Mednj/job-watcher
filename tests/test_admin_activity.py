import json
import time

from fastapi.testclient import TestClient

from app import activity
from app.config import Settings
from app.main import create_app


def _login(client, username, password, agent="Mozilla/5.0 (iPhone; CPU iPhone OS 18_0)"):
    response = client.post(
        "/api/auth/login",
        json={"username": username, "password": password},
        headers={"User-Agent": agent},
    )
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def _add_job(store, user_id, key="linkedin:1", sent_at=None):
    now = time.time()
    store.db.execute(
        "INSERT INTO jobs(key,source,payload,first_seen,last_seen,status) VALUES (?,?,?,?,?,?)",
        (key, "linkedin",
         json.dumps({"title": "Data Engineer", "company": "Acme", "url": "https://x"}),
         now, now, "sent"),
    )
    store.db.execute(
        "INSERT INTO user_job_state(user_id,job_key,status,sent_at,detected_at,last_seen) "
        "VALUES (?,?,?,?,?,?)",
        (user_id, key, "sent", sent_at or now - 120, now - 130, now),
    )
    store.db.commit()


def test_admin_sees_other_accounts_activity(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "a.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        admin = _login(client, "admin", "admin@", agent="Mozilla/5.0 (Windows NT 10.0)")
        client.post("/api/users", json={"username": "bob", "password": "bob-password-1"},
                    headers=admin)
        bob = _login(client, "bob", "bob-password-1")
        bob_id = next(u["id"] for u in client.get("/api/users", headers=admin).json()
                      if u["username"] == "bob")
        config = {"name": "Data", "sources": ["linkedin"], "keywords": "data engineer",
                  "location": "Lyon", "contract": "CDI"}
        assert client.post("/api/searches", json=config, headers=bob).status_code == 201
        # Typing in the feed box is logged once, not once per keystroke.
        for query in ("dat", "data", "data eng"):
            client.get(f"/api/jobs?q={query}", headers=bob)
        _add_job(app.state.store, bob_id)
        assert client.post("/api/jobs/linkedin:1/opened", headers=bob).status_code == 200
        assert client.patch("/api/jobs/linkedin:1/application", json={"applied": True},
                            headers=bob).status_code == 200

        overview = client.get("/api/admin/activity", headers=admin).json()
        row = next(a for a in overview["accounts"] if a["username"] == "bob")
        assert row["logins_total"] == 1 and row["logins_30d"] == 1
        assert row["search_keywords"] == ["data engineer"]
        assert row["opened_total"] == 1 and row["applied_total"] == 1
        assert row["alerts_sent_total"] == 1
        assert 100 < row["median_alert_to_open_s"] < 200
        assert row["active_days_30d"] == 1 and row["last_seen"]
        assert overview["totals"]["accounts"] == 2
        assert overview["totals"]["active_today"] == 2
        assert "telegram_token" not in json.dumps(overview)
        assert "password" not in json.dumps(overview)

        detail = client.get(f"/api/admin/activity/{bob_id}", headers=admin).json()
        kinds = [event["kind"] for event in detail["events"]]
        assert kinds == ["applied", "opened", "feed_query", "search_created", "login"]
        assert detail["events"][2]["detail"]["query"] == "data eng"
        assert detail["events"][-1]["detail"]["device"] == "Phone"
        assert detail["events"][0]["detail"]["company"] == "Acme"
        assert detail["searches"][0]["location"] == "Lyon"
        assert detail["opened"][0]["title"] == "Data Engineer"
        assert len(detail["daily"]) == 30 and detail["daily"][-1]["opened"] == 1
        assert detail["daily"][-1]["logins"] == 1

        assert client.get("/api/admin/activity", headers=bob).status_code == 403
        assert client.get(f"/api/admin/activity/{bob_id}", headers=bob).status_code == 403
        assert client.get("/api/admin/activity/999", headers=admin).status_code == 404


def test_feed_query_merging_and_presence(tmp_path):
    app = create_app(Settings(database=str(tmp_path / "b.sqlite3")), run_monitor=False)
    with TestClient(app):
        db = app.state.store.db
        activity.record(db, 1, "feed_query", {"query": "python"}, now=1000)
        activity.record(db, 1, "feed_query", {"query": "python dev"}, now=1010)
        activity.record(db, 1, "feed_query", {"query": "java"}, now=1020)
        activity.record(db, 1, "feed_query", {"query": "java"}, now=2000)
        rows = db.execute("SELECT detail FROM user_activity ORDER BY id").fetchall()
        assert [json.loads(r[0])["query"] for r in rows] == ["python dev", "java", "java"]
        activity.touch(db, 1, "Europe/Paris", now=5000)
        activity.touch(db, 1, "Europe/Paris", now=5060)
        assert db.execute("SELECT minutes FROM user_presence").fetchone()[0] == 2


def test_device_labels():
    assert activity.device_label("Mozilla/5.0 (Linux; Android 14; Pixel) Mobile") == "Phone"
    assert activity.device_label("Mozilla/5.0 (iPad; CPU OS 17_0)") == "Tablet"
    assert activity.device_label("Mozilla/5.0 (Macintosh; Intel Mac OS X)") == "Computer"
    assert activity.device_label("python-httpx/0.28") == "AI agent / API"
    assert activity.device_label("") == "Unknown"
