"""Remote MCP endpoint: OAuth sign-in with a Job Watcher account, then read-only tools."""

import base64
import hashlib
import secrets
import threading
from urllib.parse import parse_qs, urlsplit

from fastapi.testclient import TestClient
from job_watcher_mcp.remote import TokenStore, build_remote_app

from app.config import Settings
from app.connector import keep_off_the_loop
from app.main import create_app
from app.models import Job, SearchInput

PUBLIC = "https://jw.test"
REDIRECT = "https://claude.ai/api/mcp/auth_callback"
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "MCP-Protocol-Version": "2025-06-18",
}


def remote_app(tmp_path, **extra):
    settings = Settings(
        database=str(tmp_path / "jobs.sqlite3"), access_token="app-secret",
        mcp_public_url=PUBLIC, **extra,
    )
    return create_app(settings, run_monitor=False)


def test_sign_ins_are_saved_without_waiting_for_the_disk(tmp_path):
    with TestClient(remote_app(tmp_path), base_url=PUBLIC, follow_redirects=False) as client:
        connect(client)
        assert (tmp_path / "mcp-auth.sqlite3-wal").stat().st_size > 0


def test_renewing_a_sign_in_leaves_the_website_free(tmp_path, monkeypatch):
    saved_in, loop_thread = {}, []
    for name in ("save_client", "add_pending", "take_grant", "add_grant"):
        original = getattr(TokenStore, name)

        def save(self, *args, _name=name, _original=original, **kwargs):
            saved_in.setdefault(_name, []).append(threading.get_ident())
            return _original(self, *args, **kwargs)

        monkeypatch.setattr(TokenStore, name, save)
    app = remote_app(tmp_path)

    @app.middleware("http")
    async def note_thread(request, call_next):
        loop_thread.append(threading.get_ident())
        return await call_next(request)

    with TestClient(app, base_url=PUBLIC, follow_redirects=False) as client:
        tokens = connect(client, everything=True)
        assert loop_thread[0] not in saved_in["save_client"] + saved_in["add_pending"]
        saved_in.clear()
        renewal = {"grant_type": "refresh_token", "refresh_token": tokens["refresh_token"],
                   "client_id": tokens["client_id"]}
        renewed = client.post("/token", data=renewal)
        assert renewed.status_code == 200, renewed.text
        assert set(saved_in) == {"take_grant", "add_grant"}
        assert loop_thread[0] not in saved_in["take_grant"] + saved_in["add_grant"]
        assert client.post("/token", data=renewal).status_code == 400  # Single use.
        found = call(client, renewed.json()["access_token"], "list_searches")
        assert found["isError"] is False


def test_the_connector_reads_while_a_save_is_running(tmp_path):
    path = str(tmp_path / "mcp-auth.sqlite3")
    remote = build_remote_app(PUBLIC, path)
    keep_off_the_loop(remote, path)
    token, _ = remote.store.add_grant("access", "c", "s", "user", [], None, 60)
    remote.store.db.execute("BEGIN IMMEDIATE")
    remote.store.db.execute("DELETE FROM grants")
    assert remote.store.get_grant("access", token)["session"] == "s"
    remote.store.db.commit()
    assert remote.store.get_grant("access", token) is None
    remote.store.close()


def connect(client, everything=False):
    """Register like Claude does, sign in on the page and exchange the code."""
    registered = client.post("/register", json={
        "client_name": "Claude", "redirect_uris": [REDIRECT],
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none",
    })
    assert registered.status_code == 201, registered.text
    client_id = registered.json()["client_id"]
    verifier = secrets.token_urlsafe(48)
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    authorize = client.get("/authorize", params={
        "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
        "code_challenge": challenge, "code_challenge_method": "S256", "state": "s",
        "scope": "jobwatcher.read", "resource": f"{PUBLIC}/mcp",
    })
    assert authorize.status_code == 302, authorize.text
    request_id = parse_qs(urlsplit(authorize.headers["location"]).query)["request"][0]
    page = client.get("/mcp/sign-in", params={"request": request_id})
    assert page.status_code == 200 and "Job Watcher username" in page.text
    signed = client.post("/mcp/sign-in", data={
        "request": request_id, "username": "admin", "password": "app-secret",
        "decision": "allow"})
    assert signed.status_code == 302, signed.text
    code = parse_qs(urlsplit(signed.headers["location"]).query)["code"][0]
    token = client.post("/token", data={
        "grant_type": "authorization_code", "code": code, "client_id": client_id,
        "redirect_uri": REDIRECT, "code_verifier": verifier})
    assert token.status_code == 200, token.text
    if everything:
        return {**token.json(), "client_id": client_id}
    return token.json()["access_token"]


def call(client, token, name, arguments=None):
    response = client.post("/mcp", headers={**MCP_HEADERS, "Authorization": f"Bearer {token}"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                 "params": {"name": name, "arguments": arguments or {}}})
    assert response.status_code == 200, response.text
    return response.json()["result"]


def test_remote_mcp_end_to_end(tmp_path):
    with TestClient(remote_app(tmp_path), base_url=PUBLIC, follow_redirects=False) as client:
        store = client.app.state.store
        config = SearchInput(name="DevOps", sources=["linkedin"], keywords="devops")
        search = store.add_search(config)
        job = Job("linkedin", "42", "Stage DevOps AWS", "Example", "Lyon",
                  "https://www.linkedin.com/jobs/view/42/")
        store.record_scan(search["id"], config.for_source("linkedin"), [job], 5)

        challenge = client.post("/mcp", headers=MCP_HEADERS,
                                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
        assert challenge.status_code == 401
        assert "resource_metadata=" in challenge.headers["www-authenticate"]
        metadata = client.get("/.well-known/oauth-protected-resource/mcp").json()
        assert metadata["resource"] == f"{PUBLIC}/mcp"

        token = connect(client)
        found = call(client, token, "search_jobs", {"period": "all", "keywords": ["devops"]})
        assert found["isError"] is False
        assert found["structuredContent"]["jobs"][0]["key"] == "linkedin:42"
        health = call(client, token, "app_health")
        assert health["structuredContent"]["overall"] == "down"  # no scanner in tests
        assert call(client, token, "list_searches")["structuredContent"]["searches"][0][
            "name"] == "DevOps"
        store.set_applied("linkedin:42", True)
        applied = call(client, token, "list_applications")["structuredContent"]["applications"]
        assert [(a["key"], a["tracked"]) for a in applied] == [("linkedin:42", False)]
        # Tool calls are counted for the MCP page (search_jobs, app_health, list_searches).
        calls = store.db.execute("SELECT sum(calls) FROM mcp_usage WHERE user_id=1").fetchone()[0]
        assert calls >= 3


def test_existing_routes_keep_priority_and_wrong_password_is_refused(tmp_path):
    with TestClient(remote_app(tmp_path), base_url=PUBLIC, follow_redirects=False) as client:
        assert client.get("/").status_code == 200
        assert client.get("/api/status").status_code == 401
        assert client.get("/static/app.js").status_code == 200
        registered = client.post("/register", json={
            "client_name": "x", "redirect_uris": [REDIRECT], "token_endpoint_auth_method": "none"})
        client_id = registered.json()["client_id"]
        authorize = client.get("/authorize", params={
            "response_type": "code", "client_id": client_id, "redirect_uri": REDIRECT,
            "code_challenge": "a" * 43, "code_challenge_method": "S256"})
        request_id = parse_qs(urlsplit(authorize.headers["location"]).query)["request"][0]
        refused = client.post("/mcp/sign-in", data={
            "request": request_id, "username": "admin", "password": "wrong",
            "decision": "allow"})
        assert refused.status_code == 401


def test_remote_mcp_is_off_without_a_public_origin(tmp_path):
    settings = Settings(database=str(tmp_path / "off.sqlite3"))
    with TestClient(create_app(settings, run_monitor=False)) as client:
        assert client.post("/mcp", json={}).status_code == 404
        assert client.get("/.well-known/oauth-authorization-server").status_code == 404


def test_mcp_settings_from_environment(monkeypatch):
    monkeypatch.setenv("APP_PUBLIC_ORIGIN", "https://jw.example/")
    monkeypatch.delenv("MCP_PUBLIC_URL", raising=False)
    assert Settings.from_env().mcp_public_url == "https://jw.example"
    monkeypatch.setenv("MCP_PUBLIC_URL", "https://other.example")
    assert Settings.from_env().mcp_public_url == "https://other.example"
    monkeypatch.setenv("MCP_REMOTE", "off")
    assert Settings.from_env().mcp_public_url == ""
