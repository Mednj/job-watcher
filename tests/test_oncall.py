"""Phone paging (ntfy), self-healing and the one-call Claude diagnosis."""

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from app import diagnosis
from app.config import Settings
from app.main import create_app
from app.models import SearchInput
from app.monitor import Monitor
from app.store import Store

T0 = 1_800_000_000.0


@pytest.fixture
def clock(monkeypatch):
    now = [T0]
    monkeypatch.setattr("time.time", lambda: now[0])
    return now


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "oncall.sqlite3"))
    yield database
    database.close()


@pytest.fixture(autouse=True)
def no_key(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)


def search(store, source="linkedin"):
    return store.add_search(
        SearchInput(name="Cloud", source=source, keywords="cloud", interval_seconds=60)
    )


class Phone:
    """Records what ntfy received."""

    def __init__(self):
        self.messages = []

    def handler(self, request):
        assert str(request.url) == "https://ntfy.sh/"
        self.messages.append(json.loads(request.content))
        return httpx.Response(200, json={"id": "x"})


def oncall_for(store, clock, **settings):
    monitor = Monitor(store, Settings(**settings))
    phone = Phone()
    oncall = monitor.oncall
    oncall.started_at = clock[0]
    oncall.client = httpx.AsyncClient(transport=httpx.MockTransport(phone.handler))
    diagnoses = []

    async def fake_diagnose(store, monitor, incident, now=None):
        diagnoses.append(incident)
        return None, "no ANTHROPIC_API_KEY on the server"

    oncall.diagnose = fake_diagnose
    return monitor, oncall, phone, diagnoses


async def settle(oncall):
    await asyncio.gather(*oncall.tasks, return_exceptions=True)


async def test_failing_source_pages_hourly_and_recovers(store, clock):
    search(store, "hellowork")
    monitor, oncall, phone, diagnoses = oncall_for(store, clock)
    store.checks.record("hellowork", "ok", now=clock[0])
    for minute in range(1, 10):
        store.checks.record("hellowork", "rate_limited", status_code=429, error="HTTP 429",
                            now=T0 + minute * 60)
    clock[0] = T0 + 9 * 60
    await oncall.tick()
    assert phone.messages == []  # Not yet 10 minutes.

    clock[0] = T0 + 10 * 60
    await oncall.tick()
    await settle(oncall)
    assert len(phone.messages) == 1
    page = phone.messages[0]
    assert page["priority"] == 5
    assert page["topic"] == oncall.topic() and page["topic"].startswith("jobwatcher-")
    assert page["title"] == "HelloWork: no successful scan"
    assert "HTTP 429" in page["message"]
    assert len(diagnoses) == 1  # One diagnosis per incident.

    clock[0] += 59 * 60
    store.checks.record("hellowork", "error", error="HTTP 503", now=clock[0] - 1)
    await oncall.tick()
    assert len(phone.messages) == 1  # No repeat within the hour.
    clock[0] += 60
    await oncall.tick()
    assert len(phone.messages) == 2
    assert phone.messages[1]["title"].startswith("Still down")
    assert phone.messages[1]["priority"] == 5
    assert len(diagnoses) == 1

    store.checks.record("hellowork", "ok", now=clock[0])
    clock[0] += 60
    await oncall.tick()
    assert phone.messages[-1]["priority"] == 2
    assert phone.messages[-1]["title"].startswith("Back to normal")
    assert oncall.incidents() == {}
    kinds = [event["kind"] for event in store.monitor_events()]
    assert kinds[:2] == ["page_resolved", "page_opened"]
    await oncall.close()


async def test_restart_does_not_resolve_a_source_that_is_still_down(store, clock):
    search(store, "hellowork")
    _, before, _, _ = oncall_for(store, clock)
    store.checks.record("hellowork", "ok", now=T0)
    store.checks.record("hellowork", "blocked", status_code=403, error="HTTP 403", now=T0 + 60)
    clock[0] = T0 + 600
    await before.tick()
    await settle(before)
    await before.close()

    # A deployment restarts the app while HelloWork still refuses every request.
    clock[0] = T0 + 1200
    _, after, phone, diagnoses = oncall_for(store, clock)
    for _ in range(12):
        clock[0] += 60
        store.checks.record(
            "hellowork", "blocked", status_code=403, error="HTTP 403", now=clock[0]
        )
        await after.tick()
    assert phone.messages == [] and diagnoses == []  # No all-clear and no second page.
    assert after.incidents()["source:hellowork"]["since"] == T0
    assert "page_resolved" not in [event["kind"] for event in store.monitor_events()]

    store.checks.record("hellowork", "ok", now=clock[0])
    await after.tick()
    assert after.incidents() == {}
    assert phone.messages[-1]["title"].startswith("Back to normal")
    await after.close()


async def test_flapping_source_rings_at_most_once_an_hour(store, clock):
    search(store, "hellowork")
    monitor, oncall, phone, diagnoses = oncall_for(store, clock)
    store.checks.record("hellowork", "ok", now=T0)
    store.checks.record("hellowork", "error", error="HTTP 503", now=T0 + 60)
    clock[0] = T0 + 600
    await oncall.tick()
    await settle(oncall)
    assert len(phone.messages) == 1 and len(diagnoses) == 1

    # Recovers at +15 min (quiet all-clear), fails again and stays down.
    store.checks.record("hellowork", "ok", now=T0 + 900)
    clock[0] = T0 + 960
    await oncall.tick()
    assert phone.messages[-1]["title"].startswith("Back to normal")
    store.checks.record("hellowork", "error", error="HTTP 503", now=T0 + 1000)
    clock[0] = T0 + 900 + 600
    await oncall.tick()
    await settle(oncall)
    assert len(phone.messages) == 2  # Second outage within the hour: no new page.
    assert store.monitor_events()[0]["title"].startswith("Not paged")
    assert len(diagnoses) == 1

    # The hour since the first page is over: it rings once, then Claude looks at it.
    clock[0] = T0 + 600 + 3600
    store.checks.record("hellowork", "error", error="HTTP 503", now=clock[0] - 1)
    await oncall.tick()
    await settle(oncall)
    assert phone.messages[-1]["title"] == "Still down: HelloWork: no successful scan"
    assert len(diagnoses) == 2

    # Recovering silently after a silent incident sends no all-clear.
    store.checks.record("hellowork", "ok", now=clock[0])
    clock[0] += 60
    await oncall.tick()
    assert phone.messages[-1]["title"].startswith("Back to normal")
    count = len(phone.messages)
    store.checks.record("hellowork", "error", error="HTTP 503", now=clock[0] + 10)
    clock[0] += 600
    await oncall.tick()
    store.checks.record("hellowork", "ok", now=clock[0])
    clock[0] += 60
    await oncall.tick()
    assert len(phone.messages) == count
    await oncall.close()


async def test_linkedin_pages_after_two_missed_feed_rounds(store, clock):
    search(store)
    monitor, oncall, phone, _ = oncall_for(store, clock)
    assert oncall.page_after("linkedin") == 7200  # 1 request an hour: rounds an hour apart.
    store.checks.record("linkedin", "ok", now=T0)
    store.checks.record("linkedin", "rate_limited", status_code=429, now=T0 + 3600)
    clock[0] = T0 + 3660
    await oncall.tick()
    assert phone.messages == []  # One refused round is not an outage.
    store.checks.record("linkedin", "rate_limited", status_code=429, now=T0 + 7190)
    clock[0] = T0 + 7200
    await oncall.tick()
    await settle(oncall)
    assert phone.messages[0]["title"] == "LinkedIn: no successful scan"
    unmerged = Monitor(store, Settings(linkedin_merge=False)).oncall
    assert unmerged.page_after("linkedin") == 600
    await oncall.close()


async def test_idle_source_and_other_sources_do_not_page(store, clock):
    search(store)
    search(store, "wttj")
    monitor, oncall, phone, _ = oncall_for(store, clock)
    store.checks.record("linkedin", "ok", now=T0)
    # Welcome to the Jungle is not one of the big three.
    store.checks.record("wttj", "error", error="boom", now=T0 + 60)
    clock[0] = T0 + 9 * 60
    store.checks.record("wttj", "error", error="boom", now=clock[0])
    clock[0] = T0 + 11 * 60
    # LinkedIn was not tried since its last success: idle by schedule, not down.
    store.checks.record("wttj", "ok", now=clock[0])
    await oncall.tick()
    assert phone.messages == []
    await oncall.close()


async def test_scanner_stop_pages_and_restarts_workers(store, clock):
    search(store)
    monitor, oncall, phone, _ = oncall_for(store, clock)
    restarted = []
    monitor.restart_source_worker = lambda source: restarted.append(source) or True
    monitor.source_tasks = {"linkedin": SimpleNamespace(done=lambda: False)}
    clock[0] = T0 + 10 * 60
    await oncall.tick()
    await settle(oncall)
    assert phone.messages[0]["title"] == "Scanner stopped: no board checked"
    assert restarted == ["linkedin"]
    events = store.monitor_events()
    assert "restarted 1 source workers" in events[0]["detail"]
    await oncall.close()


async def test_dead_worker_is_restarted_for_real(store, clock):
    monitor = Monitor(store, Settings(health_alerts=False))
    monitor.client = httpx.AsyncClient()
    monitor.running = True

    async def dead():
        return None

    task = asyncio.create_task(dead())
    await task
    monitor.source_tasks = {"linkedin": task}
    monitor.tasks = [task]
    assert monitor.restart_source_worker("linkedin")
    assert not monitor.source_tasks["linkedin"].done()
    assert monitor.tasks == [monitor.source_tasks["linkedin"]]
    monitor.running = False
    monitor.source_tasks["linkedin"].cancel()
    await asyncio.gather(*monitor.tasks, return_exceptions=True)
    await monitor.client.aclose()


async def test_stuck_jobteaser_browser_is_restarted(store, clock, monkeypatch):
    item = search(store, "jobteaser")
    monitor, oncall, phone, _ = oncall_for(store, clock)
    calls = []

    async def restart_browser():
        calls.append(True)
        return "restarted the JobTeaser browser"

    monkeypatch.setattr("app.jobteaser_browser.restart_browser", restart_browser)
    store.db.execute(
        "UPDATE search_sources SET failures=3,next_check=? WHERE search_id=?",
        (T0 + 3600, item["id"]),
    )
    store.db.commit()
    store.checks.record(
        "jobteaser", "error",
        error="JobTeaser page did not load search results in time; check the browser",
        now=T0 + 300,
    )
    clock[0] = T0 + 600
    await oncall.tick()
    await settle(oncall)
    assert calls == [True]
    next_check = store.db.execute(
        "SELECT next_check FROM search_sources WHERE search_id=?", (item["id"],)
    ).fetchone()[0]
    assert next_check <= clock[0] + 60
    assert "Self-healing: restarted the JobTeaser browser" in phone.messages[0]["message"]
    await oncall.close()


async def test_jobteaser_challenge_is_never_touched(store, clock, monkeypatch):
    search(store, "jobteaser")
    monitor, oncall, phone, _ = oncall_for(store, clock)

    async def restart_browser():
        raise AssertionError("must not restart on a challenge")

    monkeypatch.setattr("app.jobteaser_browser.restart_browser", restart_browser)
    store.checks.record("jobteaser", "blocked", error="JobTeaser security challenge",
                        now=T0 + 300)
    clock[0] = T0 + 600
    await oncall.tick()
    await settle(oncall)
    assert phone.messages[0]["title"] == "JobTeaser: no successful scan"
    await oncall.close()


async def test_paging_off_sends_nothing(store, clock):
    search(store)
    monitor, oncall, phone, _ = oncall_for(store, clock, paging=False)
    clock[0] = T0 + 3600
    await oncall.tick()
    assert phone.messages == [] and oncall.incidents() == {}
    await oncall.close()


async def test_diagnosis_is_sent_as_second_message(store, clock):
    search(store)
    monitor, oncall, phone, _ = oncall_for(store, clock)

    async def answer(store, monitor, incident, now=None):
        return "Cause: LinkedIn rate limit.\nConfidence: high", None

    oncall.diagnose = answer
    store.checks.record("linkedin", "rate_limited", status_code=429, now=T0 + 7100)
    clock[0] = T0 + 7200
    await oncall.tick()
    await settle(oncall)
    assert [m["title"] for m in phone.messages] == [
        "LinkedIn: no successful scan", "\U0001f916 Claude (on-call agent): LinkedIn alert",
    ]
    agent = phone.messages[1]
    assert agent["priority"] == 3 and agent["tags"] == ["claude-agent"]
    assert agent["message"].startswith("Hi, I looked into the LinkedIn alert.\nCause:")
    assert store.monitor_events()[0]["kind"] == "diagnosis"
    await oncall.close()


async def test_agent_greets_by_name_and_explains_a_missing_analysis(
    store, clock, monkeypatch
):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    search(store)
    monitor, oncall, phone, _ = oncall_for(store, clock, oncall_name="Sam")

    async def answer(store, monitor, incident, now=None):
        return "What happened: LinkedIn refuses us.", None

    oncall.diagnose = answer
    await oncall._diagnosis("source:linkedin", incident())
    assert phone.messages[-1]["message"].startswith("Hi Sam, I looked into the LinkedIn alert.")

    async def empty(store, monitor, incident, now=None):
        return None, "Claude returned an empty answer twice (stop reason: max_tokens)"

    oncall.diagnose = empty
    await oncall._diagnosis("source:linkedin", incident())
    assert phone.messages[-1]["priority"] == 2
    assert phone.messages[-1]["message"] == (
        "I couldn't look into the LinkedIn alert this time: "
        "Claude returned an empty answer twice (stop reason: max_tokens)."
    )
    await oncall.close()


# --- Claude diagnosis --------------------------------------------------------------


class FakeMessages:
    def __init__(self, outcome):
        # One outcome for every call, or a list consumed in order.
        self.outcomes = list(outcome) if isinstance(outcome, list) else None
        self.outcome, self.calls = outcome, []

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes.pop(0) if self.outcomes is not None else self.outcome
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


class FakeClient:
    def __init__(self, outcome):
        self.messages = FakeMessages(outcome)
        self.closed = False

    async def close(self):
        self.closed = True


def reply(text, stop_reason="end_turn"):
    return SimpleNamespace(
        stop_reason=stop_reason,
        usage=SimpleNamespace(input_tokens=3000, output_tokens=120),
        content=[SimpleNamespace(type="thinking", thinking=""),
                 SimpleNamespace(type="text", text=text)],
    )


def incident():
    return {"title": "LinkedIn: no successful scan", "source": "linkedin",
            "since": T0, "error": "HTTP 429 rate_limited", "healed": ""}


async def test_no_key_means_no_call(store, clock):
    monitor = Monitor(store, Settings())
    client = FakeClient(reply("x"))
    text, reason = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text is None and "ANTHROPIC_API_KEY" in reason
    assert client.messages.calls == []


async def test_one_small_call_with_daily_cap(store, clock, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings(diagnosis_daily_cap=2))
    for minute in range(400):  # More checks than the bundle may hold.
        store.checks.record("linkedin", "rate_limited", status_code=429,
                            error="Source access restricted " * 10, now=T0 - minute)
    client = FakeClient(reply("Cause: rate limit."))
    text, reason = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert (text, reason) == ("Cause: rate limit.", None)
    call = client.messages.calls[0]
    assert call["model"] == "claude-haiku-5-5"
    assert call["max_tokens"] == diagnosis.MAX_OUTPUT_TOKENS
    assert "cache_control" not in call and "tools" not in call
    assert call["system"] == diagnosis.RUNBOOK
    bundle = call["messages"][0]["content"]
    assert len(bundle) <= diagnosis.MAX_BUNDLE_CHARS
    assert "LAST" in bundle and "CHECKS OF linkedin" in bundle
    assert "test-placeholder" not in bundle
    assert "local time (Europe/Paris)" in bundle and "UTC" not in bundle
    assert "now 09:00:00 local time" in bundle  # 08:00 UTC is 09:00 in Paris in January.
    assert client.closed

    await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    text, reason = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text is None and "daily limit of 2" in reason
    assert len(client.messages.calls) == 2


async def test_api_errors_and_refusals_degrade_gracefully(store, clock, monkeypatch):
    import anthropic

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings())
    request = httpx2_request()
    error = anthropic.BadRequestError(
        "Your credit balance is too low", response=httpx2_response(request, 400), body=None
    )
    text, reason = await diagnosis.diagnose(
        store, monitor, incident(), T0, lambda: FakeClient(error)
    )
    assert text is None and reason == "no Anthropic API credit left"
    text, reason = await diagnosis.diagnose(
        store, monitor, incident(), T0, lambda: FakeClient(reply("", "refusal"))
    )
    assert text is None and reason == "Claude declined to answer"
    off = Monitor(store, Settings(diagnosis=False))
    text, reason = await diagnosis.diagnose(store, off, incident(), T0, lambda: None)
    assert text is None and "switched off" in reason


def httpx2_request():
    import httpx2

    return httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


def httpx2_response(request, status):
    import httpx2

    return httpx2.Response(status, request=request)


# --- API -----------------------------------------------------------------------------


def login(client, username, password):
    response = client.post("/api/auth/login", json={"username": username, "password": password})
    assert response.status_code == 200, response.text
    return {"Authorization": "Bearer " + response.json()["token"]}


def test_oncall_api_is_admin_only_and_never_exposes_a_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    app = create_app(
        Settings(database=str(tmp_path / "api.sqlite3"), access_token="admin-test-password"),
        run_monitor=False,
    )
    with TestClient(app) as client:
        admin = login(client, "admin", "admin-test-password")
        client.post("/api/users", json={"username": "bob", "password": "bob-test-password"},
                    headers=admin)
        bob = login(client, "bob", "bob-test-password")
        assert client.get("/api/admin/oncall", headers=bob).status_code == 403
        assert client.post("/api/admin/oncall/test", headers=bob).status_code == 403
        response = client.get("/api/admin/oncall", headers=admin)
        assert response.status_code == 200
        data = response.json()
        assert data["topic"].startswith("jobwatcher-")
        assert data["subscribe_url"] == "https://ntfy.sh/" + data["topic"]
        assert data["diagnosis"]["key_configured"] is True
        assert "test-placeholder" not in response.text

        sent = []

        async def fake_push(*args, **kwargs):
            sent.append(args)
            return True

        app.state.monitor.oncall.push = fake_push
        assert client.post("/api/admin/oncall/test", headers=admin).json()["ok"] is True
        assert sent and sent[0][2] == 5


async def test_empty_answer_is_asked_again_and_logged(store, clock, monkeypatch, caplog):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings())
    empty = SimpleNamespace(stop_reason="max_tokens", content=[],
                            usage=SimpleNamespace(input_tokens=3000, output_tokens=2048))
    client = FakeClient([empty, reply("Cause: rate limit.")])
    with caplog.at_level("WARNING", logger="app.diagnosis"):
        text, reason = await diagnosis.diagnose(
            store, monitor, incident(), T0, lambda: client
        )
    assert (text, reason) == ("Cause: rate limit.", None)
    assert len(client.messages.calls) == 2
    assert all(call["thinking"] == {"type": "disabled"} for call in client.messages.calls)
    assert all(call["max_tokens"] == 2048 for call in client.messages.calls)
    logged = caplog.text
    assert "stop_reason=max_tokens" in logged and "output_tokens=2048" in logged
    assert "blocks=none" in logged and "Cause: rate limit" not in logged
    assert diagnosis.used_today(store, monitor.settings, T0) == 1  # One diagnosis.

    client = FakeClient([empty, empty])
    text, reason = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text is None
    assert reason == "Claude returned an empty answer twice (stop reason: max_tokens)"


async def test_cut_short_answer_is_kept_and_marked(store, clock, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings())
    client = FakeClient(reply("Cause: rate limit.", "max_tokens"))
    text, _ = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text == "Cause: rate limit.\n(answer cut short)"


async def test_rejected_thinking_setting_falls_back_to_defaults(store, clock, monkeypatch):
    import anthropic

    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings())
    rejected = anthropic.BadRequestError(
        "thinking: disabled is not supported",
        response=httpx2_response(httpx2_request(), 400), body=None,
    )
    client = FakeClient([rejected, reply("Cause: rate limit.")])
    text, _ = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text == "Cause: rate limit."
    assert "thinking" in client.messages.calls[0]
    assert "thinking" not in client.messages.calls[1]


async def test_admin_switch_off_sends_nothing_to_claude(store, clock, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-placeholder")
    monitor = Monitor(store, Settings())
    assert diagnosis.status(store, monitor.settings)["enabled"] is True
    diagnosis.set_admin_switch(store, False)
    client = FakeClient(reply("Cause: x."))
    text, reason = await diagnosis.diagnose(store, monitor, incident(), T0, lambda: client)
    assert text is None and "turned off on the Monitoring page" in reason
    assert client.messages.calls == []
    assert diagnosis.used_today(store, monitor.settings, T0) == 0
    status = diagnosis.status(store, monitor.settings)
    assert status["enabled"] is False and status["admin_switch"] is False

    # The page still rings, with no Claude message and no "couldn't look" message.
    search(store, "hellowork")
    monitor, oncall, phone, diagnoses = oncall_for(store, clock)
    store.checks.record("hellowork", "error", error="HTTP 503", now=T0 + 60)
    clock[0] = T0 + 600
    await oncall.tick()
    await settle(oncall)
    assert [m["title"] for m in phone.messages] == ["HelloWork: no successful scan"]
    assert diagnoses == []

    # Survives a restart (kept in the database), and can be turned back on.
    path = store.db.execute("PRAGMA database_list").fetchone()[2]
    restarted = Store(path)
    assert diagnosis.admin_switch(restarted) is False
    diagnosis.set_admin_switch(restarted, True)
    assert diagnosis.admin_switch(restarted) is True
    restarted.close()
    await oncall.close()


def test_diagnosis_switch_api_is_admin_only(tmp_path):
    app = create_app(
        Settings(database=str(tmp_path / "api.sqlite3"), access_token="admin-test-password"),
        run_monitor=False,
    )
    with TestClient(app) as client:
        admin = login(client, "admin", "admin-test-password")
        client.post("/api/users", json={"username": "bob", "password": "bob-test-password"},
                    headers=admin)
        bob = login(client, "bob", "bob-test-password")
        off = {"enabled": False}
        assert client.post("/api/admin/oncall/diagnosis", json=off, headers=bob).status_code == 403
        response = client.post("/api/admin/oncall/diagnosis", json=off, headers=admin)
        assert response.status_code == 200
        assert response.json()["diagnosis"]["admin_switch"] is False
        assert client.get("/api/admin/oncall", headers=admin).json()["diagnosis"][
            "admin_switch"] is False
        events = client.get("/api/monitoring/events", headers=admin).json()["events"]
        assert events[0]["title"] == "Claude analysis turned off"
        on = client.post("/api/admin/oncall/diagnosis", json={"enabled": True}, headers=admin)
        assert on.json()["diagnosis"]["admin_switch"] is True
