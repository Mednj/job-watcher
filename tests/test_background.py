"""The scanner's saves and the website's pages do not wait for each other."""

import ast
import asyncio
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app import main
from app.config import Settings
from app.models import Job, SearchInput
from app.monitor import Monitor
from app.store import Store


async def no_offers(*_args):
    return []


@pytest.fixture
def running(tmp_path, monkeypatch):
    """The website with its scanner running, and no network."""
    class Quiet(Monitor):
        def __init__(self, store, settings):
            super().__init__(store, settings, fetcher=no_offers)

    monkeypatch.setattr(main, "Monitor", Quiet)
    settings = Settings(database=str(tmp_path / "apart.sqlite3"), access_token="test", paging=False)
    app = main.create_app(settings, run_monitor=True)
    with TestClient(app) as client:
        headers = {"authorization": "Bearer " + app.state.store.create_session(1)}
        yield app, client, headers


def test_pages_answer_while_the_scanner_is_stuck_in_a_save(running):
    app, client, headers = running
    monitor = app.state.monitor
    assert monitor.store is not app.state.store
    client.get("/api/status", headers=headers)
    stuck = threading.Event()

    async def slow_save():
        with monitor.store.db:
            monitor.store.db.execute("BEGIN IMMEDIATE")
            stuck.set()
            time.sleep(1.5)  # The disk does not answer.

    future = asyncio.run_coroutine_threadsafe(slow_save(), app.state.background.loop)
    assert stuck.wait(5)
    start = time.perf_counter()
    for path in ("status", "jobs", "monitoring/events", "admin/oncall", "admin/source-checks"):
        assert client.get("/api/" + path, headers=headers).status_code == 200
    assert not future.done()
    assert time.perf_counter() - start < 1.2
    future.result(5)


def test_only_the_request_that_saves_waits_for_the_scanner(running):
    app, client, headers = running
    client.get("/api/status", headers=headers)
    db = sqlite3.connect(app.state.store.path, check_same_thread=False)
    db.execute("BEGIN IMMEDIATE")
    saving = threading.Thread(
        target=client.post, args=("/api/telegram/retry",), kwargs={"headers": headers}
    )
    saving.start()
    time.sleep(0.3)
    start = time.perf_counter()
    assert client.get("/api/status", headers=headers).status_code == 200
    assert time.perf_counter() - start < 1
    assert saving.is_alive()
    db.rollback()
    db.close()
    saving.join(5)
    assert not saving.is_alive()


EDIT = {"name": "Edited", "keywords": "python", "sources": ["wttj"]}
SAVES = [
    ("PUT", "/api/searches/{search}", EDIT),
    ("PUT", "/api/searches/{search}/telegram", {"enabled": False}),
    ("POST", "/api/searches/{search}/check", None),
    ("PATCH", "/api/jobs/wttj:1/application", {"applied": True}),
    ("POST", "/api/jobs/wttj:1/opened", None),
    ("POST", "/api/applications/wttj:1", {}),
    ("POST", "/api/priority-companies", {"name": "Example"}),
    ("POST", "/api/recruiter-bans", {"name": "Example"}),
    ("PUT", "/api/telegram/settings", {"bot_token": "123456:" + "a" * 35, "chat_id": "1"}),
    ("POST", "/api/automation-key", None),
    ("POST", "/api/admin/oncall/diagnosis", {"enabled": False}),
    ("POST", "/api/auth/login", {"username": "admin", "password": "test"}),
]


@pytest.mark.parametrize("method,path,body", SAVES, ids=[f"{m} {p}" for m, p, _ in SAVES])
def test_pages_answer_while_the_website_is_stuck_in_a_save(running, method, path, body):
    app, client, headers = running
    store = app.state.store
    config = SearchInput(name="A", keywords="java", sources=["wttj"])
    search = store.add_search(config)["id"]
    job = Job("wttj", "1", "Java", "X", "Paris", "https://x.test")
    store.record_scan(search, config.for_source("wttj"), [job], 1)
    if "/applications/" in path:
        store.set_applied("wttj:1", True)
    client.get("/api/status", headers=headers)
    stuck, disk_answers = threading.Event(), threading.Event()

    def trace(statement):
        if statement == "COMMIT":
            stuck.set()
            disk_answers.wait(10)

    store.db.set_trace_callback(trace)
    answers = []
    saving = threading.Thread(target=lambda: answers.append(client.request(
        method, path.format(search=search), headers=headers, json=body)))
    saving.start()
    try:
        assert stuck.wait(5)
        start = time.perf_counter()
        for page in ("status", "jobs", "users", "applications", "telegram/settings", "mcp"):
            assert client.get("/api/" + page, headers=headers).status_code == 200
        assert time.perf_counter() - start < 3
        assert not answers
    finally:
        disk_answers.set()
        saving.join(10)
    assert answers[0].status_code < 300, answers[0].text


def test_no_route_uses_the_database_on_the_websites_loop():
    """Routes that save or read are plain functions, or hand it to a worker thread."""
    source = Path(main.__file__).read_text(encoding="utf-8")
    routes = [
        node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.AsyncFunctionDef)
    ]
    direct = [
        route.name for route in routes
        if route.name != "lifespan" and "state.store" in ast.get_source_segment(source, route)
        and route.name != "in_reader"
    ]
    assert direct == []


def test_website_actions_reach_the_scanner(running):
    app, client, headers = running
    asyncio.run_coroutine_threadsafe(asyncio.sleep(0), app.state.background.loop).result(5)
    assert client.post("/api/telegram/retry", headers=headers).status_code == 200
    answer = client.post(
        "/api/admin/oncall/diagnosis", headers=headers, json={"enabled": False}
    )
    assert answer.status_code == 200
    events = client.get("/api/monitoring/events", headers=headers).json()["events"]
    assert "diagnosis_switch" in [event["kind"] for event in events]


def test_a_visit_is_counted_without_the_page_waiting(running):
    app, client, headers = running
    client.get("/api/status", headers=headers)
    app.state.notes.close()
    rows = app.state.store.db.execute("SELECT minutes FROM user_presence").fetchall()
    assert [row["minutes"] for row in rows] == [1]


def test_the_scanner_stops_with_the_website(running):
    app, client, _headers = running
    thread = app.state.background.thread
    assert thread.is_alive() and app.state.monitor.running
    client.__exit__(None, None, None)
    assert not thread.is_alive() and not app.state.monitor.running
    client.__enter__()


def test_a_scan_and_a_deleted_search_do_not_mix(tmp_path):
    path = str(tmp_path / "two.sqlite3")
    scanner, website = Store(path), Store(path)
    config = SearchInput(name="A", keywords="java", sources=["wttj"])
    search = website.add_search(config)["id"]
    job = Job("wttj", "1", "Java", "X", "Paris", "https://x.test")
    website.delete_search(search, 1)
    assert scanner.record_scan(search, config.for_source("wttj"), [job], 1) == 0
    assert website.db.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    with pytest.raises(sqlite3.OperationalError), website.db:
        scanner.db.execute("BEGIN IMMEDIATE")
        website.db.execute("PRAGMA busy_timeout=50")
        website.db.execute("INSERT INTO app_state VALUES ('x','1')")
    scanner.db.rollback()
    scanner.close()
    website.close()
