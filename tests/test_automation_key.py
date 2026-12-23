"""The automation key: one account, three routes, nothing else."""

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.models import Job, SearchInput


def login(client, username, password):
    token = client.post(
        "/api/auth/login", json={"username": username, "password": password}
    ).json()["token"]
    return {"Authorization": "Bearer " + token}


def new_key(client, session):
    created = client.post("/api/automation-key", headers=session)
    assert created.status_code == 201 and created.headers["cache-control"] == "no-store"
    return {"Authorization": "Bearer " + created.json()["token"]}


@pytest.fixture
def two_accounts(tmp_path):
    """The admin and Alice both track the same offer."""
    app = create_app(Settings(database=str(tmp_path / "keys.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        store = app.state.store
        alice = store.add_user("alice", "alice-password")
        job = Job("linkedin", "7", "Cloud engineer", "Example", "Paris", "https://x.test/7")
        for user_id in (1, alice["id"]):
            config = SearchInput(name="Cloud", source="linkedin", keywords="cloud")
            search = store.add_search(config, user_id=user_id)
            store.record_scan(search["id"], config, [job], 5)
            store.set_applied(job.key, True, user_id)
            store.add_tracking(job.key, user_id, "2026-12-01")
        yield client, store, job.key, alice["id"]


def test_key_reads_applications_and_changes_only_the_status(two_accounts):
    client, store, job_key, _ = two_accounts
    session = login(client, "admin", "admin@")
    url = f"/api/applications/{job_key}"
    note = {"status": "applied", "notes": "Private", "applied_on": "2026-12-02", "version": 1}
    assert client.put(url, json=note, headers=session).status_code == 200
    key = new_key(client, session)

    listed = client.get("/api/applications", headers=key).json()
    assert [item["job_key"] for item in listed["items"]] == [job_key]
    assert "Private" not in str(listed) + client.get(url, headers=key).text
    change = {"status": "rejected", "version": listed["items"][0]["version"]}
    changed = client.put(url + "/status", json=change, headers=key)
    assert changed.status_code == 200 and "Private" not in changed.text

    after = client.get(url, headers=session).json()
    assert (after["status"], after["notes"], after["applied_on"]) == (
        "rejected",
        "Private",
        "2026-12-02",
    )
    assert after["history"][0]["kind"] == "automation"
    # A retry is harmless; a change based on an outdated read is refused.
    assert client.put(url + "/status", json=change, headers=key).status_code == 200
    assert store.tracked_application(job_key, 1)["version"] == after["version"]
    stale = {"status": "interviewing", "version": change["version"]}
    assert client.put(url + "/status", json=stale, headers=key).status_code == 409
    for status in ("accepted", "withdrawn", "nonsense"):
        bad = {"status": status, "version": after["version"]}
        assert client.put(url + "/status", json=bad, headers=key).status_code == 422


def test_key_never_touches_another_account(two_accounts):
    client, store, job_key, alice_id = two_accounts
    admin_key = new_key(client, login(client, "admin", "admin@"))
    alice_key = new_key(client, login(client, "alice", "alice-password"))
    url = f"/api/applications/{job_key}/status"
    # Same offer, tracked by both: even the admin's key changes the admin's copy alone.
    body = {"status": "rejected", "version": 1, "user_id": alice_id}
    assert client.put(f"{url}?user_id={alice_id}", json=body, headers=admin_key).status_code == 200
    assert store.tracked_application(job_key, 1)["status"] == "rejected"
    assert store.tracked_application(job_key, alice_id)["status"] == "applied"
    alice_items = client.get("/api/applications", headers=alice_key).json()["items"]
    assert [item["status"] for item in alice_items] == ["applied"]
    # An offer only Alice tracks does not exist for the admin's key.
    store.remove_tracking(job_key, 1)
    body = {"status": "rejected", "version": 1}
    assert client.put(url, json=body, headers=admin_key).status_code == 404
    assert store.tracked_application(job_key, alice_id)["status"] == "applied"


def test_admin_key_is_refused_everywhere_else(two_accounts):
    client, store, job_key, _ = two_accounts
    key = new_key(client, login(client, "admin", "admin@"))
    allowed = {
        ("GET", "/api/applications"),
        ("GET", "/api/applications/{job_key}"),
        ("PUT", "/api/applications/{job_key}/status"),
    }
    public = {
        "/api/auth/login", "/api/auth/register", "/api/auth/forgot-password",
        "/api/auth/reset-password",
    }
    checked = 0
    for path, operations in client.app.openapi()["paths"].items():
        if not path.startswith("/api/") or path in public:
            continue
        for method in map(str.upper, operations):
            if (method, path) in allowed:
                continue
            real = path.replace("{job_key}", job_key)
            while "{" in real:
                real = real[: real.index("{")] + "1" + real[real.index("}") + 1 :]
            answer = client.request(method, real, headers=key, json={})
            assert answer.status_code == 403, (method, path, answer.status_code)
            checked += 1
    assert checked > 25
    assert store.tracked_application(job_key, 1)["status"] == "applied"


def test_key_is_hashed_replaced_and_revoked(two_accounts):
    client, store, _, alice_id = two_accounts
    session = login(client, "alice", "alice-password")
    works = lambda key: client.get("/api/applications", headers=key).status_code == 200  # noqa: E731
    assert client.get("/api/automation-key", headers=session).json() == {"key": None}
    first = new_key(client, session)
    secret = first["Authorization"][7:]
    assert secret not in "\n".join(store.db.iterdump())
    assert works(first)
    shown = client.get("/api/automation-key", headers=session).json()["key"]
    assert shown["last_used"] and set(shown) == {"created_at", "last_used"}
    second = new_key(client, session)
    assert works(second) and not works(first)
    assert client.delete("/api/automation-key", headers=session).json() == {"ok": True}
    assert not works(second)
    third = new_key(client, session)
    store.change_password(alice_id, "alice-password", "another-password")
    assert not works(third)
    fourth = new_key(client, login(client, "alice", "another-password"))
    store.set_user_active(alice_id, False)
    store.set_user_active(alice_id, True)
    assert not works(fourth)


def test_admin_sees_who_used_automation_and_others_do_not(two_accounts):
    client, store, job_key, alice_id = two_accounts
    admin = login(client, "admin", "admin@")
    alice = login(client, "alice", "alice-password")

    def seen():
        data = client.get("/api/admin/activity", headers=admin).json()
        users = {a["username"]: a["automation"] for a in data["accounts"]}
        return data["totals"]["automation_users"], users

    unused = {"has_key": False, "first_used": None, "last_used": None, "changes": 0}
    assert seen() == (0, {"admin": unused, "alice": unused})
    key = new_key(client, alice)
    assert seen()[0] == 0 and seen()[1]["alice"]["has_key"]
    body = {"status": "rejected", "version": 1}
    for _ in range(2):  # The retry changes nothing, so it is not counted.
        client.put(f"/api/applications/{job_key}/status", json=body, headers=key)
    total, users = seen()
    assert total == 1 and users["admin"] == unused
    assert users["alice"]["last_used"] and users["alice"]["changes"] == 1
    # Usage stays visible after the key is gone.
    new_key(client, alice)
    client.delete("/api/automation-key", headers=alice)
    assert seen()[0] == 1 and not seen()[1]["alice"]["has_key"]
    detail = client.get(f"/api/admin/activity/{alice_id}", headers=admin)
    kinds = [e["kind"] for e in detail.json()["events"] if e["kind"].startswith("automation")]
    assert kinds == [
        "automation_key_revoked",
        "automation_key_replaced",
        "automation_first_use",
        "automation_key_created",
    ]
    assert "jwa_" not in detail.text
    assert client.get("/api/admin/activity", headers=alice).status_code == 403
