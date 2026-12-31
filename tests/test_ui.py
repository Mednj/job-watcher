import json
import os
import re
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from urllib.parse import urljoin

import httpx
import pytest

pytestmark = pytest.mark.skipif(os.getenv("RUN_UI_TESTS") != "1", reason="Opt-in browser checks")


@pytest.fixture
def ui_server(tmp_path_factory):
    folder = tmp_path_factory.mktemp("dashboard")
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = {
        **os.environ,
        "JOB_WATCHER_DB": str(folder / "jobs.sqlite3"),
        "TELEGRAM_BOT_TOKEN": "",
        "TELEGRAM_CHAT_ID": "",
        "APP_ACCESS_TOKEN": "",
    }
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=Path(__file__).parents[1],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
    )
    url = f"http://127.0.0.1:{port}"
    os.environ["UI_TEST_DB"] = env["JOB_WATCHER_DB"]
    try:
        with httpx.Client(timeout=1) as client:
            deadline = time.monotonic() + 15
            while time.monotonic() < deadline:
                try:
                    if client.get(url + "/api/status").status_code in (200, 401):
                        break
                except httpx.HTTPError:
                    pass
                time.sleep(0.1)
            else:
                pytest.fail("Dashboard test server did not start")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


@pytest.fixture
def page(ui_server):
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        executable = os.getenv("BROWSER_EXECUTABLE")
        browser = playwright.chromium.launch(headless=True, executable_path=executable)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))
        # The administrator has seen the getting started guide; its own test opens it.
        page.add_init_script("localStorage.setItem('jw-guide-1', 'skipped')")
        page.goto(ui_server)
        page.locator("#auth-dialog").wait_for(state="visible")
        page.locator("#login-username").fill("admin")
        page.locator("#login-password").fill("admin@")
        page.locator("#auth-form button[type=submit]").click()
        page.get_by_text("Radar online", exact=True).wait_for()
        yield page
        assert not errors, errors
        browser.close()


def test_dashboard_create_edit_remove_search(page):
    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    page.locator("#search-name").fill("UI smoke test")
    page.locator("#search-linkedin").uncheck()
    assert page.locator("#search-hellowork").is_checked()
    page.locator("#search-contract").select_option("CDD")
    page.locator("#search-keywords").fill("data")
    page.locator("#search-location").fill("Paris")
    page.locator("#search-enabled").uncheck()
    page.get_by_role("button", name="Save search", exact=True).click()
    page.locator("#search-dialog").wait_for(state="hidden")
    page.get_by_role("button", name="Saved searches").click()
    page.get_by_role("heading", name="UI smoke test", exact=True).wait_for()
    page.get_by_text("Paused", exact=True).wait_for()
    alerts = page.get_by_role("switch", name="Telegram alerts", exact=True)
    assert alerts.get_attribute("aria-checked") == "true"
    alerts.click()
    page.get_by_text("Telegram alerts off. New matches still appear").wait_for()
    page.reload()
    page.get_by_role("button", name="Saved searches").click()
    page.locator('#searches [role="switch"][aria-checked="false"]').wait_for()
    page.get_by_role("button", name="Edit", exact=True).click()
    assert not page.locator("#search-linkedin").is_checked()
    page.locator("#search-linkedin").check()
    assert page.locator("#search-contract").input_value() == "CDD"
    page.locator("#search-name").fill("Edited search")
    page.locator("#search-contract").select_option("CDI")
    page.get_by_role("button", name="Save search", exact=True).click()
    page.get_by_role("heading", name="Edited search", exact=True).wait_for()
    page.get_by_role("button", name="Remove", exact=True).click(delay=1100)
    page.get_by_role("heading", name="A focused search is a faster start.", exact=True).wait_for()


def test_mobile_and_telegram_setup(page):
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="Telegram delivery").click()
    page.get_by_role("heading", name="Not connected yet", exact=True).wait_for()
    assert page.locator("#test-telegram").is_disabled()
    page.get_by_role("button", name="Setup guide", exact=True).click()
    page.get_by_role("heading", name="Connect Telegram", exact=True).wait_for()
    page.get_by_role("button", name="Got it", exact=True).click()
    page.get_by_role("button", name="Opportunity radar").click()
    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.get_by_role("button", name="Cancel", exact=True).click()


def test_all_history_requests_retained_unmatched_offers(page):
    requested = []

    def jobs(route):
        requested.append(route.request.url)
        route.fulfill(json=[])

    page.route("**/api/jobs?*", jobs)
    with page.expect_response(lambda response: "include_unmatched=true" in response.url):
        page.get_by_role("button", name="All history", exact=True).click()
    assert any("include_unmatched=true" in url for url in requested)


def test_publication_sort_controls_order_and_preserves_filters_on_mobile(page):
    from playwright.sync_api import expect

    requested = []
    held = []
    hold_next = [False]
    base = {
        "source": "linkedin", "company": "Example", "location": "Paris",
        "contract": "Stage", "status": "sent", "first_seen": time.time(),
        "url": "https://www.linkedin.com/jobs/view/123/", "applied": False,
    }
    newer = {**base, "key": "linkedin:new", "title": "New Cloud", "published_label": "il y a 2 h"}
    older = {**base, "key": "linkedin:old", "title": "Old Cloud", "published_label": "il y a 3 j"}
    unknown = {**base, "key": "linkedin:unknown", "title": "Unknown Cloud", "published_label": ""}

    def jobs(route):
        requested.append(route.request.url)
        if hold_next[0]:
            hold_next[0] = False
            held.append(route)
            return
        order = [older, newer, unknown] if "sort=published_asc" in route.request.url else [
            newer, older, unknown
        ]
        route.fulfill(json=order)

    page.route("**/api/jobs?*", jobs)
    # A filter change must not depend on the periodic refresh rescuing it.
    page.add_init_script("window.setInterval = () => 0")
    # Leave the page first: a refresh it had already started must not be counted.
    address = page.url
    page.goto(urljoin(address, "/sw.js"))
    requested.clear()
    with page.expect_response(
        lambda answer: "/api/jobs?" in answer.url and "ready=1" not in answer.url
    ):
        page.goto(address)
    # Opening shows the server's prepared copy first, then asks for the current offers.
    assert ["ready=1" in url for url in requested] == [True, False]
    expect(page.locator("#publication-sort")).to_have_value("discovered_desc")
    expect(page.locator("#jobs h3 a")).to_have_text(["New Cloud", "Old Cloud", "Unknown Cloud"])
    assert any("sort=discovered_desc" in url for url in requested)
    hold_next[0] = True
    with page.expect_request(lambda request: "source=linkedin" in request.url):
        page.locator("#source-filter").select_option("linkedin")
    page.get_by_role("button", name="Alerted", exact=True).click()
    page.get_by_label("Sort offers by date").select_option("published_asc")
    assert len(held) == 1
    held[0].fulfill(json=[newer, older, unknown])
    expect(page.locator("#jobs h3 a")).to_have_text(["Old Cloud", "New Cloud", "Unknown Cloud"])
    assert any("sort=published_asc" in u and "source=linkedin" in u and "status=sent" in u
               for u in requested)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


@pytest.mark.parametrize(
    "source,label", [("polytech", "Career Polytech"), ("quirecrute", "QuiRecrute"),
                     ("stationf", "Station F")]
)
def test_public_source_can_be_saved_edited_and_filtered(page, source, label):
    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    page.locator("#search-name").fill(f"{label} search")
    page.locator("#search-keywords").fill("cloud")
    page.locator("#search-linkedin").uncheck()
    page.locator("#search-hellowork").uncheck()
    page.get_by_label(label, exact=True).check()
    page.locator("#search-enabled").uncheck()
    page.get_by_role("button", name="Save search", exact=True).click()
    page.get_by_role("button", name="Saved searches").click()
    page.get_by_role("heading", name=f"{label} search", exact=True).wait_for()
    page.get_by_role("button", name="Edit", exact=True).click()
    assert page.locator(f"#search-{source}").is_checked()
    page.get_by_role("button", name="Cancel", exact=True).click()
    page.get_by_role("button", name="Opportunity radar").click()
    page.locator("#source-filter").select_option(source)
    assert page.locator("#source-filter").input_value() == source


def test_light_mode_is_saved_and_keeps_mobile_layout(page):
    page.evaluate('localStorage.removeItem("jw-theme")')
    page.reload()
    assert page.locator("html").get_attribute("data-theme") == "dark"
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="Light mode", exact=True).click()
    assert page.locator("html").get_attribute("data-theme") == "light"
    page.locator("#account-toggle").click()
    assert page.get_by_role("button", name="Dark mode", exact=True).get_attribute(
        "aria-pressed"
    ) == "true"
    assert page.evaluate('localStorage.getItem("jw-theme")') == "light"
    page.reload()
    assert page.locator("html").get_attribute("data-theme") == "light"
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_linkedin_pacing_is_visible_without_hiding_source_errors(page):
    cooling = [True]

    def status(route):
        data = route.fetch().json()
        now = time.time()
        data["sources"] = [{
            "source": "linkedin", "next_request": now + 600,
            "gap_seconds": 60, "cooldown_until": now + 600 if cooling[0] else 0,
            "pacing_status": "cooling_down" if cooling[0] else "recovering",
        }]
        data["searches"] = [{
            "id": 999, "name": "Pacing test", "sources": ["linkedin"],
            "keywords": "cloud", "location": "France", "contract": "any",
            "interval_seconds": 30, "exclude_keywords": [], "enabled": True,
            "initialized": True, "error": "Source access restricted (HTTP 429)",
            "source_statuses": [{
                "source": "linkedin", "initialized": True, "last_success": now - 900,
                "last_count": 3, "last_new": 0, "last_duration_ms": 300,
                "next_check": now + 300, "error": "Source access restricted (HTTP 429)",
            }],
        }]
        route.fulfill(json=data)

    page.route("**/api/status", status)
    page.reload()
    page.locator("#health-strip").get_by_text("Cooling down", exact=True).wait_for()
    page.get_by_role("button", name="Saved searches").click()
    page.locator("#searches details.search-sources summary").click()
    page.locator("#searches").get_by_text("Source access restricted (HTTP 429)").wait_for()
    assert "Requests resume at least 60s apart" in page.locator("#searches").inner_text()
    cooling[0] = False
    page.reload()
    page.get_by_role("button", name="Saved searches").click()
    page.locator("#searches details.search-sources summary").click()
    page.locator("#searches").get_by_text(
        "Recovering after rate limiting · requests at least 60s apart."
    ).wait_for()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_job_text_cannot_inject_html(page):
    malicious = '<img src=x onerror="window.injected=true">'
    job = {
        "source": "linkedin",
        "title": malicious,
        "company": "Example",
        "location": "Paris",
        "contract": "Not listed",
        "published_label": "",
        "status": "baseline",
        "url": "javascript:alert(1)",
        "first_seen": time.time(),
        "error": None,
    }
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))
    page.locator("#source-filter").select_option("linkedin")
    page.locator("#jobs h3 a").wait_for()
    assert page.locator("#jobs h3 a").inner_text() == malicious
    assert page.locator("#jobs img:not(.source-logo-img)").count() == 0
    assert page.locator("#jobs h3 a").get_attribute("href") == "#"


def test_applied_popup_and_undo(page):
    job = {
        "key": "linkedin:999",
        "source": "linkedin",
        "title": "Cloud popup test",
        "company": "Example",
        "location": "Paris",
        "contract": "CDI",
        "url": "https://www.linkedin.com/jobs/view/999/",
        "status": "sent",
        "first_seen": time.time(),
        "applied": False,
    }
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))

    def update(route):
        job["applied"] = json.loads(route.request.post_data)["applied"]
        route.fulfill(json={"key": job["key"], "applied": job["applied"]})

    page.route("**/api/jobs/linkedin%3A999/application", update)
    page.reload()
    link = page.get_by_role("link", name="Cloud popup test")
    link.wait_for()
    # Keep the test offline while exercising the normal link click handler.
    link.evaluate('(element) => element.addEventListener("click", event => event.preventDefault())')
    link.click()
    page.locator("#application-dialog").wait_for(state="visible")
    page.get_by_role("button", name="Not yet", exact=True).click()
    page.locator("#application-dialog").wait_for(state="hidden")
    assert not job["applied"]
    link.click()
    page.get_by_role("button", name="Yes, I applied", exact=True).click()
    page.locator(".job.applied").wait_for()
    page.locator("#tracking-prompt").wait_for(state="visible")
    page.get_by_role("button", name="No, thanks", exact=True).click()
    page.reload()
    page.locator(".job.applied").wait_for()
    page.get_by_role("button", name="Undo applied", exact=True).click()
    page.locator(".job:not(.applied)").wait_for()
    assert not job["applied"]


def test_rejected_recruiter_ban_closes_popup_and_shows_reason(page):
    job = {
        "key": "hellowork:78824163",
        "source": "hellowork",
        "title": "Example role",
        "company": "Not listed",
        "location": "Paris - 75",
        "contract": "CDI",
        "url": "https://www.hellowork.com/fr-fr/emplois/78824163.html",
        "status": "sent",
        "first_seen": time.time(),
        "applied": False,
    }
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))

    def reject_ban(route):
        route.fulfill(
            status=422,
            json={
                "detail": [
                    {
                        "loc": ["body", "name"],
                        "msg": "Value error, Enter an identifiable company name",
                        "type": "value_error",
                    }
                ]
            },
        )

    page.route("**/api/recruiter-bans", reject_ban)
    page.reload()
    link = page.get_by_role("link", name="Example role")
    link.wait_for()
    link.evaluate('(element) => element.addEventListener("click", event => event.preventDefault())')
    link.click()
    page.locator("#application-dialog").wait_for(state="visible")
    page.get_by_role("button", name="Ban recruiter", exact=True).click()
    page.locator("#application-dialog").wait_for(state="hidden")
    page.locator("#toast").get_by_text(
        "Can't ban this recruiter: Enter an identifiable company name", exact=True
    ).wait_for(state="visible")


def test_account_registration_and_private_telegram_settings(page):
    page.evaluate('document.getElementById("auth-dialog").showModal()')
    page.locator("#show-register").click()
    page.locator("#register-email").fill("New.Person@Example.com")
    page.locator("#register-password").fill("ui-private-pass-123")
    page.locator("#register-confirm").fill("ui-private-pass-124")
    page.locator("#register-privacy").check()
    page.get_by_role("button", name="Create account", exact=True).click()
    page.get_by_text("The two passwords don’t match.", exact=True).wait_for()
    page.locator("#register-confirm").fill("ui-private-pass-123")
    page.get_by_role("button", name="Create account", exact=True).click()
    page.locator("#auth-dialog").wait_for(state="hidden")
    page.locator("#current-user").get_by_text("new.person@example.com", exact=True).wait_for()
    assert page.locator("#users-nav").is_hidden()
    # A new account lands in the getting started guide, which can be skipped.
    page.locator("#guide-dialog").wait_for(state="visible")
    page.get_by_role("heading", name="Welcome to Job Watcher", exact=True).wait_for()
    page.locator("#guide-skip").click()
    page.locator("#guide-dialog").wait_for(state="hidden")

    page.get_by_role("button", name="Telegram delivery").click()
    page.locator("#telegram-token").fill("private-test-bot-token")
    page.locator("#telegram-chat-id").fill("123456")
    page.get_by_role("button", name="Save bot settings", exact=True).click()
    page.locator("#toast.visible").wait_for(state="visible")
    assert page.locator("#toast").inner_text() == "Your Telegram bot is saved for this account."
    page.get_by_role("heading", name="Credentials configured", exact=True).wait_for()
    assert page.locator("#telegram-token").input_value() == ""


def test_blocked_recruiter_tab_add_remove(page):
    page.get_by_role("button", name="Blocked recruiters").click()
    page.locator("#ban-name").fill("UI blocked company")
    page.locator("#ban-form").get_by_role("button", name="Ban recruiter", exact=True).click()
    page.get_by_role("heading", name="UI blocked company", exact=True).wait_for()
    page.reload()
    page.get_by_role("button", name="Blocked recruiters").click()
    page.get_by_role("heading", name="UI blocked company", exact=True).wait_for()
    page.get_by_role("button", name="Remove ban", exact=True).click()
    page.get_by_text("No blocked recruiters.", exact=True).wait_for()


def test_application_tracking_flow_and_mobile_layout(page):
    job = {
        "key": "linkedin:tracking",
        "source": "linkedin",
        "title": "Cloud tracking test",
        "company": "Example",
        "location": "Paris",
        "contract": "CDI",
        "url": "https://www.linkedin.com/jobs/view/123/",
        "status": "sent",
        "first_seen": time.time(),
        "applied": False,
        "tracked": False,
    }
    record = None
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))

    def apply(route):
        job["applied"] = json.loads(route.request.post_data)["applied"]
        route.fulfill(json={"key": job["key"], "applied": job["applied"]})

    def listing(route):
        from urllib.parse import parse_qs, urlparse

        params = parse_qs(urlparse(route.request.url).query)
        match = (
            record
            and job["tracked"]
            and (not params.get("status") or params["status"][0] == record["status"])
        )
        route.fulfill(
            json={
                "items": [record] if match else [],
                "total": int(bool(match)),
                "counts": {record["status"]: 1} if record and job["tracked"] else {},
            }
        )

    def application(route):
        nonlocal record
        method = route.request.method
        if method == "POST":
            data = json.loads(route.request.post_data)
            if not record:
                record = {
                    **{k: job[k] for k in ("title", "company", "url", "location", "source")},
                    "job_key": job["key"],
                    "status": "applied",
                    "notes": "",
                    "applied_on": data.get("applied_on"),
                    "version": 1,
                    "created_at": time.time(),
                    "updated_at": time.time(),
                    "history": [],
                }
            job["tracked"] = True
        elif method == "PUT":
            record.update(json.loads(route.request.post_data))
            record["version"] += 1
            record["history"].insert(
                0,
                {
                    "kind": "updated",
                    "status": record["status"],
                    "notes": record["notes"],
                    "applied_on": record["applied_on"],
                    "created_at": time.time(),
                },
            )
        elif method == "DELETE":
            job["tracked"] = False
            route.fulfill(json={"ok": True})
            return
        route.fulfill(json=record)

    page.route("**/api/jobs/linkedin%3Atracking/application", apply)
    page.route("**/api/applications?*", listing)
    page.route("**/api/applications/linkedin%3Atracking", application)
    page.reload()
    link = page.get_by_role("link", name=job["title"], exact=True)
    link.wait_for()
    link.evaluate('(element) => element.addEventListener("click", event => event.preventDefault())')
    link.click()
    page.get_by_role("button", name="Yes, I applied", exact=True).click()
    page.locator("#tracking-prompt").wait_for(state="visible")
    assert record is None  # Merely confirming applied must not enroll it.
    page.get_by_role("button", name="No, thanks", exact=True).click()
    page.get_by_role("button", name="My applications").click()
    page.get_by_role("heading", name="Your next chapter starts here", exact=True).wait_for()
    page.get_by_role("button", name="Opportunity radar").click()
    page.get_by_role("button", name="Track application", exact=True).click()
    assert page.locator("#tracking-add-date").input_value() == ""
    page.locator("#tracking-add-date").fill("2026-11-03")
    page.get_by_role("button", name="Yes, track it", exact=True).click()
    page.locator("#tracking-prompt").wait_for(state="hidden")
    page.get_by_role("button", name="My applications").click()
    page.get_by_role("button", name="Update progress", exact=True).click()
    page.locator("#tracking-status").select_option("interviewing")
    note = '<img src=x onerror="window.trackingInjected=true"> Interview on Friday'
    page.locator("#tracking-notes").fill(note)
    page.get_by_role("button", name="Save progress", exact=True).click()
    page.locator("#tracking-detail").wait_for(state="hidden")
    page.locator(".tracking-badge.interviewing").wait_for()
    assert page.locator(".tracking-note").inner_text() == note
    assert not page.evaluate("Boolean(window.trackingInjected)")
    assert page.locator("#tracking-list img:not(.source-logo-img)").count() == 0
    page.locator("#tracking-filter").select_option("rejected")
    page.get_by_role("heading", name="No applications match these filters", exact=True).wait_for()
    page.locator("#tracking-filter").select_option("")
    page.locator(".tracking-card").wait_for()
    screenshots = os.getenv("TRACKING_SCREENSHOTS")
    if screenshots:
        Path(screenshots).mkdir(parents=True, exist_ok=True)
        page.screenshot(path=str(Path(screenshots) / "tracking-desktop.png"), full_page=True)
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    if screenshots:
        page.screenshot(path=str(Path(screenshots) / "tracking-mobile.png"), full_page=True)
    page.get_by_role("button", name="Update progress", exact=True).click()
    assert page.locator("#tracking-notes").input_value() == note
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator(".tracking-history summary").click()
    assert page.locator("#tracking-history li").count() == 1
    assert page.locator("#tracking-history img").count() == 0
    page.get_by_role("button", name="Remove from tracker", exact=True).click(delay=1100)
    page.get_by_role("heading", name="Your next chapter starts here", exact=True).wait_for()
    assert job["applied"]
    page.get_by_role("button", name="Opportunity radar").click()
    page.get_by_role("button", name="Track application", exact=True).click()
    page.get_by_role("button", name="Yes, track it", exact=True).click()
    page.locator("#tracking-prompt").wait_for(state="hidden")
    page.get_by_role("button", name="My applications").click()
    page.locator(".tracking-badge.interviewing").wait_for()
    assert record["notes"] == note


def test_tracking_prompt_only_after_successful_application_save(page):
    job = {
        "key": "linkedin:failure",
        "source": "linkedin",
        "title": "Cloud failed save",
        "company": "Example",
        "location": "Paris",
        "contract": "CDI",
        "url": "https://www.linkedin.com/jobs/view/123/",
        "status": "sent",
        "first_seen": time.time(),
        "applied": False,
    }
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))
    page.route(
        "**/api/jobs/linkedin%3Afailure/application",
        lambda route: route.fulfill(status=500, json={"detail": "Save failed"}),
    )
    page.reload()
    link = page.get_by_role("link", name=job["title"], exact=True)
    link.wait_for()
    link.evaluate('(element) => element.addEventListener("click", event => event.preventDefault())')
    link.click()
    page.get_by_role("button", name="Yes, I applied", exact=True).click()
    page.get_by_text("Save failed", exact=True).wait_for()
    assert page.locator("#application-dialog").is_visible()
    assert not page.locator("#tracking-prompt").is_visible()
    page.get_by_role("button", name="Decide later", exact=True).click()


def test_employer_picker_is_collapsible_searchable_and_preserves_saved_choices_on_mobile(page):
    from playwright.sync_api import expect

    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    picker = page.locator("#employer-picker")
    expect(picker).not_to_have_attribute("open", "")
    expect(page.locator("#employer-selected-count")).to_have_text("0 selected")
    expect(page.locator("#employer-options input:checked")).to_have_count(0)
    picker.locator("summary").click()
    expect(page.locator("#employer-options input")).to_have_count(28)
    page.locator("#employer-query").fill("amazon")
    expect(page.locator("#employer-options label:visible")).to_have_count(1)
    page.locator("#search-amazon").check()
    page.locator("#employer-query").fill("schneider")
    page.locator("#search-schneider").check()
    expect(page.locator("#employer-selected-count")).to_have_text("2 selected")
    picker.locator("summary").click()
    page.locator("#search-name").fill("Selected employers")
    page.locator("#search-keywords").fill("cloud")
    page.locator("#search-enabled").uncheck()
    page.locator("#save-search").click()
    expect(page.locator("#search-dialog")).not_to_be_visible()
    page.locator('[data-page="searches"]').click()
    card = page.locator(".search-card").filter(has_text="Selected employers")
    card.get_by_role("button", name="Edit", exact=True).click()
    expect(page.locator("#employer-selected-count")).to_have_text("2 selected")
    expect(picker).not_to_have_attribute("open", "")
    picker.locator("summary").click()
    expect(page.locator("#search-amazon")).to_be_checked()
    expect(page.locator("#search-schneider")).to_be_checked()
    expect(page.locator("#search-google")).not_to_be_checked()
    expect(page.locator("#employer-options label:visible")).to_have_count(28)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    # The same allowlist protects employer links in the radar and application tracker.
    assert page.evaluate("safeJobUrl('https://www.amazon.jobs/en/jobs/123/cloud')") != "#"
    assert page.evaluate("safeJobUrl('https://www.amazon.jobs.evil.example/123')") == "#"
    assert page.evaluate("trackingUrl('javascript:alert(1)')") == "#"


def test_feed_comes_first_and_health_strip_only_flags_real_breakage(page):
    def status(route):
        data = route.fetch().json()
        now = time.time()
        data["sources"] = [{
            "source": "linkedin", "next_request": now + 600, "gap_seconds": 60,
            "cooldown_until": now + 600, "pacing_status": "cooling_down",
        }]
        data["source_issues"] = {"hellowork": {"kind": "stalled", "since": now - 1200}}
        data["searches"] = [{
            "id": 998, "name": "Health test", "sources": ["linkedin", "hellowork", "apec", "lilly"],
            "keywords": "cloud", "location": "France", "contract": "any",
            "interval_seconds": 60, "exclude_keywords": [], "enabled": True,
            "initialized": True, "error": "apec: APEC search currently requires access approval",
            "source_statuses": [
                {"source": "apec", "initialized": False, "last_success": None, "last_count": 0,
                 "last_new": 0, "last_duration_ms": None, "next_check": now + 3600,
                 "error": "APEC search currently requires access approval"},
                {"source": "lilly", "initialized": False, "last_success": None, "last_count": 0,
                 "last_new": 0, "last_duration_ms": None, "next_check": now,
                 "error": "Eli Lilly and Company returned HTTP 422"},
                {"source": "hellowork", "initialized": True, "last_success": now - 30,
                 "last_count": 3, "last_new": 0, "last_duration_ms": 300,
                 "next_check": now + 30, "error": None},
                {"source": "linkedin", "initialized": True, "last_success": now - 900,
                 "last_count": 3, "last_new": 0, "last_duration_ms": 300,
                 "next_check": now + 300, "error": None},
            ],
        }]
        route.fulfill(json=data)

    page.route("**/api/status", status)
    page.reload()
    strip = page.locator("#health-strip")
    strip.get_by_text("Cooling down", exact=True).wait_for()
    strip.get_by_text("Stalled", exact=True).wait_for()
    assert "0 sources watching" in strip.inner_text()
    assert strip.locator(".health-chip.warning").count() == 2
    # Placeholder sources (APEC here) are left out of health tracking entirely.
    assert "not available" not in strip.inner_text()
    assert "Needs attention" not in strip.inner_text()
    # The feed sits directly under the strip; stats and source cards unfold from it.
    order = page.evaluate(
        "[...document.querySelectorAll("
        "'#page-radar :is(#health-strip, .feed-header, #radar-details)')]"
        ".map((el) => el.id || el.className)"
    )
    assert order == ["health-strip", "radar-details", "feed-header"]
    assert not page.locator("#connections").is_visible()
    strip.locator("[data-health-source='linkedin']").click()
    page.locator("#connections").wait_for()
    assert page.locator("#kpi-healthy").inner_text() == "0/2"
    assert page.locator("#connections .connection", has_text="APEC").count() == 0
    # Boards no active search uses are hidden too.
    assert page.locator("#connections .connection", has_text="Welcome to the Jungle").count() == 0
    # A paused career site is no problem to fix, but it stays listed with the reason.
    paused = page.locator("#employer-connections .connection.unavailable")
    assert paused.locator(".badge").text_content() == "Paused"
    assert "The site refuses every automated check" in paused.text_content()
    assert page.locator("#connections .connection").count() == 2
    page.get_by_role("button", name="Saved searches").click()
    card = page.locator("#searches .search-card")
    assert card.locator(".badge").first.inner_text() == "Watching"
    # Only placeholder sources here, so the website list stays folded until asked for.
    assert card.locator("details.search-sources").get_attribute("open") is None
    assert "Tracked websites 2" in card.locator("summary").inner_text()
    card.locator("details.search-sources summary").click()
    assert "Not available" not in card.inner_text()
    assert "requires access approval" not in card.inner_text()
    page.set_viewport_size({"width": 390, "height": 844})
    page.get_by_role("button", name="Opportunity radar").click()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_dense_feed_marks_new_and_fresh_offers_with_matched_search(page):
    now = time.time()
    base = {
        "source": "linkedin", "company": "Example", "location": "Paris",
        "contract": "Alternance", "status": "sent", "error": None, "applied": False,
        "url": "https://www.linkedin.com/jobs/view/1",
    }
    jobs = [
        {**base, "key": "linkedin:1", "title": "Fresh cloud role", "first_seen": now - 60,
         "published_label": "il y a 10 minutes", "publication_sort_at": now - 600,
         "publication_precise": True, "matched_searches": ["Cloud Paris"]},
        {**base, "key": "linkedin:2", "title": "Older cloud role", "first_seen": now - 7200,
         "published_label": "aujourd'hui", "publication_sort_at": now - 60,
         "publication_precise": False, "matched_searches": [], "match_tier": "possible"},
    ]
    # Leaving the page stores a new visit time, so seed it before each load.
    page.add_init_script(f"localStorage.setItem('jw-last-visit', '{now - 1800}')")
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=jobs))
    page.reload()
    fresh = page.locator(".job", has_text="Fresh cloud role")
    fresh.locator(".tag.new").wait_for()
    assert fresh.locator(".tag.fresh").inner_text() == "<1h"
    assert "⌕ Cloud Paris" in fresh.inner_text()
    older = page.locator(".job", has_text="Older cloud role")
    assert older.locator(".tag").all_inner_texts() == ["Possible match"]
    assert page.locator("#feed-new-count").inner_text() == "1 new"
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_headline_numbers_opened_filter_and_search_form_helpers(page):
    now = time.time()

    def status(route):
        data = route.fetch().json()
        data["summary"].update({"found_24h": 7, "last_found_at": now - 240,
                                "median_detection_to_delivery_ms": 4200})
        route.fulfill(json=data)

    requests = []

    def jobs(route):
        requests.append(route.request.url)
        route.fulfill(json=[])

    page.route("**/api/status", status)
    page.route("**/api/jobs?*", jobs)
    page.reload()
    page.locator("#kpi-found").get_by_text("7", exact=True).wait_for()
    assert page.locator("#kpi-last").inner_text() == "4m ago"
    assert page.locator("#kpi-latency").inner_text() == "4.2s"
    page.get_by_role("button", name="Opened, not applied").click()
    page.wait_for_function(
        "document.querySelector('[data-status=opened]').classList.contains('active')"
    )
    page.wait_for_timeout(300)
    assert "opened=true" in requests[-1]

    previews = []

    def preview(route):
        previews.append(route.request.post_data_json)
        route.fulfill(json={"total": 14, "strong": 12, "possible": 2, "hours": 24})

    page.route("**/api/searches/preview", preview)
    page.get_by_role("button", name="New search").first.click()
    assert not page.locator("#search-apec").is_visible()
    # New searches start on every working board.
    assert page.locator("#search-all-boards").is_checked()
    page.locator("#search-all-boards").uncheck()
    assert not page.locator("#search-linkedin").is_checked()
    page.locator("#search-all-boards").check()
    for source in (
        "linkedin", "hellowork", "wttj", "francetravail", "polytech", "quirecrute", "stationf",
    ):
        assert page.locator(f"#search-{source}").is_checked()
    assert not page.locator("#search-jobteaser").is_checked()
    page.get_by_role("button", name="Alternance Data").click()
    assert page.locator("#search-keywords").input_value() == "Data"
    assert page.locator("#search-contract").input_value() == "Alternance"
    page.locator("#search-preview").get_by_text(
        "This search would have matched 14 offers seen in the last 24 h (2 possible)."
    ).wait_for()
    assert previews[-1]["keywords"] == "Data"
    page.locator("#search-linkedin").uncheck()
    assert page.locator("#search-all-boards").is_checked() is False
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")


def test_source_performance_page(page):
    page.route("**/api/source-performance", lambda route: route.fulfill(json={
        "days": 7, "sources": [
            {"source": "linkedin", "offers": 21, "alerts": 20, "duplicates": 3,
             "offers_per_day": 3.0, "median_publish_to_alert_s": 420, "timed_alerts": 12,
             "median_found_to_alert_s": 4.2, "searches": 2, "failing": 0,
             "last_success": time.time() - 30, "error": None},
            {"source": "apec", "offers": 0, "alerts": 0, "duplicates": 0,
             "offers_per_day": 0, "median_publish_to_alert_s": None, "timed_alerts": 0,
             "median_found_to_alert_s": None, "searches": 1, "failing": 1,
             "last_success": None, "error": "APEC search currently requires access approval"},
        ],
    }))
    page.get_by_role("button", name="Source performance").click()
    rows = page.locator("#performance-rows tr")
    rows.first.wait_for()
    linkedin = rows.nth(0).inner_text()
    assert "LinkedIn" in linkedin and "3" in linkedin and "7.0m (12)" in linkedin
    assert "4.2s" in linkedin and "OK" in linkedin
    assert rows.nth(1).locator(".badge").inner_text() == "Not available"
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
def test_same_offer_on_several_boards_shows_as_one_card(page):
    now = time.time()
    base = {"title": "Alternant DevOps", "company": "Orange", "location": "Paris",
            "contract": "Alternance", "error": None, "applied": False, "published_label": "",
            "fingerprint": "alternant devops|orange|paris"}
    jobs = [
        {**base, "key": "hellowork:9", "source": "hellowork", "status": "duplicate",
         "first_seen": now - 60, "url": "https://www.hellowork.com/fr-fr/emplois/9.html"},
        {**base, "key": "linkedin:1", "source": "linkedin", "status": "sent",
         "first_seen": now - 600, "url": "https://www.linkedin.com/jobs/view/1"},
        {**base, "key": "linkedin:2", "source": "linkedin", "status": "sent",
         "first_seen": now - 900, "url": "https://www.linkedin.com/jobs/view/2"},
    ]
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=jobs))
    page.reload()
    page.locator(".also-on").wait_for()
    cards = page.locator("#jobs .job")
    # LinkedIn 1 leads (found first), HelloWork is folded in; LinkedIn 2 stays separate.
    assert cards.count() == 2
    first = cards.nth(0)
    assert first.locator("h3 a").get_attribute("href") == "https://www.linkedin.com/jobs/view/1"
    assert first.locator(".also-on").inner_text() == "Also on HelloWork"
    assert page.locator("#feed-count").inner_text() == "2"
def test_priority_company_star_in_feed_and_management_page(page):
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[{
        "key": "linkedin:5", "source": "linkedin", "title": "Cloud role", "company": "Datadog",
        "location": "Paris", "contract": "CDI", "status": "sent", "error": None,
        "applied": False, "url": "https://www.linkedin.com/jobs/view/5",
        "first_seen": time.time(), "published_label": "", "priority": False,
    }]))
    page.reload()
    page.get_by_role("button", name="Make priority company").click()
    page.locator("#priority-count").get_by_text("1", exact=True).wait_for()
    page.get_by_role("button", name="Priority companies").click()
    page.locator("#priority-companies").get_by_text("★ Datadog").wait_for()
    page.locator("#priority-name").fill("Qonto")
    page.get_by_role("button", name="Add priority company").click()
    page.locator("#priority-companies").get_by_text("★ Qonto").wait_for()
    page.locator("#priority-companies article", has_text="Datadog").get_by_role(
        "button", name="Remove"
    ).click()
    page.locator("#priority-count").get_by_text("1", exact=True).wait_for()
    assert "Datadog" not in page.locator("#priority-companies").inner_text()
def test_guided_first_run_tracks_search_and_telegram_steps(page):
    guide = page.locator("#telegram-banner")
    guide.get_by_text("Get your first alert in three steps").wait_for()
    assert page.locator("#setup-step-search.current").count() == 1
    guide.get_by_role("button", name="Create a search").click()
    page.locator("#search-dialog").wait_for()
    page.locator("#search-name").fill("Cloud")
    page.locator("#search-keywords").fill("cloud")
    page.locator("#search-enabled").uncheck()
    page.locator("#save-search").click()
    page.locator("#setup-step-search.done").wait_for(state="attached")
    assert page.locator("#setup-step-telegram.current").count() == 1
    guide.get_by_role("button", name="Connect Telegram").click()
    page.get_by_role("heading", name="Not connected yet", exact=True).wait_for()

    def configured(route):
        data = route.fetch().json()
        data["telegram_configured"] = True
        route.fulfill(json=data)

    page.route("**/api/status", configured)
    page.get_by_role("button", name="Opportunity radar").click()
    page.wait_for_function("document.getElementById('telegram-banner').classList.contains('hidden')")


def test_french_switch_translates_interface_but_not_offers_and_layout_fits_phones(page):
    job = {
        "key": "linkedin:7", "source": "linkedin", "title": "Stage", "company": "Monitoring",
        "location": "Paris", "contract": "Stage", "status": "sent", "error": None,
        "applied": False, "url": "https://www.linkedin.com/jobs/view/7",
        "first_seen": time.time() - 120, "published_label": "", "matched_searches": ["Paused"],
    }
    page.route("**/api/jobs?*", lambda route: route.fulfill(json=[job]))
    page.reload()
    page.locator(".job").wait_for()
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="Français").click()
    page.get_by_role("button", name="Radar d’offres").wait_for()
    assert page.evaluate("document.documentElement.lang") == "fr"
    row = page.locator(".job")
    # Offer text that happens to match interface words stays as published.
    assert row.locator("h3 a").inner_text() == "Stage"
    assert row.locator(".job-company").inner_text() == "Monitoring"
    assert "⌕ Paused" in row.inner_text()
    assert "Voir et postuler ↗" in row.inner_text()
    assert "Trouvée il y a 2 min" in row.inner_text()
    assert page.locator("#job-query").get_attribute("placeholder") == "Titre, entreprise…"
    page.reload()
    page.get_by_role("button", name="Radar d’offres").wait_for()
    page.set_viewport_size({"width": 390, "height": 844})
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="English").click()
    page.get_by_role("button", name="Opportunity radar").wait_for()
    assert page.locator("#job-query").get_attribute("placeholder") == "Search title, company…"


def test_employer_select_all_checks_every_company_and_respects_the_filter(page):
    from playwright.sync_api import expect

    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    page.locator("#employer-picker summary").click()
    select_all = page.locator("#employer-select-all")
    expect(select_all).not_to_be_checked()
    select_all.check()
    expect(page.locator("#employer-options input:checked")).to_have_count(28)
    expect(page.locator("#employer-selected-count")).to_have_text("28 selected")
    page.locator("#search-amazon").uncheck()
    expect(select_all).not_to_be_checked()
    expect(page.locator("#employer-selected-count")).to_have_text("27 selected")
    select_all.check()
    expect(page.locator("#employer-selected-count")).to_have_text("28 selected")
    select_all.uncheck()
    expect(page.locator("#employer-selected-count")).to_have_text("0 selected")
    page.locator("#employer-query").fill("schneider")
    select_all.check()
    expect(page.locator("#employer-selected-count")).to_have_text("1 selected")
    expect(page.locator("#search-schneider")).to_be_checked()


def test_website_list_stays_closed_when_a_website_needs_attention(page):
    from playwright.sync_api import expect

    def status(route):
        data = route.fetch().json()
        data["searches"] = [{
            "id": 1, "name": "Broken", "sources": ["hellowork"], "keywords": "cloud",
            "location": "France", "contract": "any", "interval_seconds": 60,
            "exclude_keywords": [], "enabled": True, "initialized": True, "error": "HTTP 403",
            "telegram_alerts": True, "source_statuses": [{
                "source": "hellowork", "initialized": True, "last_success": 1, "last_count": 3,
                "last_new": 0, "last_duration_ms": 300, "next_check": 1, "error": "HTTP 403",
            }],
        }]
        route.fulfill(json=data)

    page.route("**/api/status", status)
    page.reload()
    page.locator('[data-page="searches"]').click()
    card = page.locator("#searches .search-card")
    sites = card.locator("details.search-sources")
    # The card is fully visible; only its website list is closed.
    expect(card.locator(".search-detail")).to_be_visible()
    expect(card.get_by_role("button", name="Edit", exact=True)).to_be_visible()
    expect(card.locator(".search-health")).to_be_hidden()
    expect(sites.locator("summary")).to_contain_text("1 needs attention")
    sites.locator("summary").click()
    expect(card.locator(".search-health")).to_be_visible()
    page.evaluate("renderSearches()")
    expect(sites).to_have_attribute("open", "")
    sites.locator("summary").click()
    page.evaluate("renderSearches()")
    expect(card.locator(".search-health")).to_be_hidden()


def test_search_websites_are_collapsed_and_ban_form_is_spaced(page):
    from playwright.sync_api import expect

    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    page.locator("#search-name").fill("Collapsed sites")
    page.locator("#search-keywords").fill("cloud")
    page.locator("#search-enabled").uncheck()
    page.locator("#save-search").click()
    expect(page.locator("#search-dialog")).not_to_be_visible()
    page.locator('[data-page="searches"]').click()
    card = page.locator(".search-card").filter(has_text="Collapsed sites")
    sites = card.locator("details.search-sources")
    expect(sites).not_to_have_attribute("open", "")
    expect(card.locator(".search-health").first).to_be_hidden()
    sites.locator("summary").click()
    expect(card.locator(".search-health").first).to_be_visible()
    # Stays open when the dashboard re-renders on its refresh cycle.
    page.evaluate("renderSearches()")
    card = page.locator(".search-card").filter(has_text="Collapsed sites")
    expect(card.locator("details.search-sources")).to_have_attribute("open", "")

    page.locator('[data-page="bans"]').click()
    page.locator("#ban-name").fill("Acme")
    page.get_by_role("button", name="Ban recruiter", exact=True).click()
    page.locator("#banned-recruiters").get_by_text("Acme", exact=True).wait_for()
    field = page.locator("#ban-name").bounding_box()
    button = page.locator("#ban-form button").bounding_box()
    first = page.locator("#banned-recruiters .job").first.bounding_box()
    # Button sits beside the field and the list starts below the form with a gap.
    assert button["x"] >= field["x"] + field["width"]
    assert first["y"] >= button["y"] + button["height"] + 8


def test_getting_started_guide_walks_through_and_finds_the_chat(page):
    from playwright.sync_api import expect

    def detect(route):
        assert route.request.post_data_json == {"bot_token": "123456789:AAH-test-token-abcdefghij"}
        route.fulfill(json={"bot": "my_alerts_bot", "chats": [{"id": "4242", "name": "Mo"}]})

    page.route("**/api/telegram/detect-chat", detect)
    page.locator('[data-action="guide"]').click()
    dialog = page.locator("#guide-dialog")
    expect(dialog).to_be_visible()
    page.locator("#guide-next").click()
    expect(page.locator("#guide-title")).to_have_text("Get offers on Telegram")
    page.locator("#guide-token").fill("123456789:AAH-test-token-abcdefghij")
    page.locator("#guide-detect").click()
    expect(page.locator("#guide-chat-id")).to_have_value("4242")
    expect(page.locator("#guide-bot-link a")).to_have_attribute("href", "https://t.me/my_alerts_bot")
    page.locator("#guide-next").click()
    expect(page.locator("#guide-title")).to_have_text("Create your first search")
    page.locator("#guide-new-search").click()
    expect(page.locator("#search-dialog")).to_be_visible()
    page.locator("#search-name").fill("Guide search")
    page.locator("#search-keywords").fill("cloud")
    page.locator("#search-enabled").uncheck()
    page.locator("#save-search").click()
    expect(page.locator("#guide-title")).to_have_text("Ask Claude about your offers")
    page.locator("#guide-next").click()
    expect(page.locator("#guide-summary")).to_contain_text("1 saved search on watch.")
    page.locator("#guide-next").click()
    expect(dialog).to_be_hidden()
    assert page.evaluate("localStorage.getItem('jw-guide-1')") == "done"


def test_priority_company_suggestions_and_mcp_page(page):
    from playwright.sync_api import expect

    page.get_by_role("button", name="Priority companies").click()
    page.locator("#priority-name").fill("worl")
    expect(page.locator("#company-suggestions option[value='Worldline']")).to_have_count(1)
    page.get_by_role("button", name="AI assistant (MCP)").click()
    expect(page.locator("#mcp-url")).to_have_value(re.compile(r"/mcp$"))
    expect(page.locator("#mcp-admin")).to_be_visible()
    expect(page.locator("#mcp-rows")).to_contain_text("Nobody has connected Claude yet.")


def test_offer_search_ignores_browser_autofill_and_keeps_typed_text(page):
    # A password field outside any form makes browsers treat every formless box as a login.
    assert page.evaluate(
        "[...document.querySelectorAll('input[type=password]')].every((input) => input.form)"
    )
    requested = []
    page.on(
        "request",
        lambda request: "/api/jobs?" in request.url and requested.append(request.url),
    )
    # What a password manager does: set the value and fire input, with no typing.
    page.evaluate(
        """() => {
          for (const id of ['job-query', 'tracking-query']) {
            const input = document.getElementById(id);
            input.value = 'admin';
            input.dispatchEvent(new Event('input', { bubbles: true }));
          }
        }"""
    )
    assert page.locator("#job-query").input_value() == ""
    assert page.locator("#tracking-query").input_value() == ""
    # A value filled in without any event is also dropped at the next refresh.
    page.evaluate("document.getElementById('job-query').value = 'admin'")
    with page.expect_response(lambda response: "/api/jobs?" in response.url):
        page.locator("#source-filter").select_option("linkedin")
    assert page.locator("#job-query").input_value() == ""
    assert not any("q=admin" in url for url in requested)
    with page.expect_response(lambda response: "q=devops" in response.url):
        page.locator("#job-query").fill("devops")
    assert page.locator("#job-query").input_value() == "devops"
    with page.expect_response(
        lambda response: "q=dev" in response.url and "q=devops" not in response.url
    ):
        page.locator("#job-query").press("Backspace")
        page.locator("#job-query").press("Backspace")


def test_monitoring_check_history(page, ui_server):
    import sqlite3

    # Seed checks through the same database the server uses.
    from app.checklog import CheckLog

    path = os.environ.get("UI_TEST_DB")
    if not path:
        pytest.skip("UI_TEST_DB not exported by the server fixture")
    log = CheckLog(sqlite3.connect(path))
    now = time.time()
    for minute in range(0, 180, 2):
        outcome = "rate_limited" if 60 <= minute < 120 else "ok"
        log.record("linkedin", outcome, status_code=429 if outcome != "ok" else None,
                   fetched=10, new=1 if minute % 30 == 0 else 0, duration_ms=800,
                   now=now - 3 * 3600 + minute * 60)
    log.record("jobteaser", "ok", fetched=20, new=2, now=now - 60)
    page.locator("#monitoring-nav").click()
    page.locator('[data-checks-source="linkedin"]').wait_for()
    page.locator('[data-checks-source="linkedin"]').click()
    page.get_by_text("Periods without a successful scan").wait_for()
    assert page.locator(".check-hour").count() >= 3
    if os.getenv("UI_SCREENSHOT_DIR"):
        page.screenshot(path=os.path.join(os.environ["UI_SCREENSHOT_DIR"], "checks.png"),
                        full_page=True)


def test_offer_list_has_numbered_pages(page):
    from urllib.parse import parse_qs, urlparse

    from playwright.sync_api import expect

    total = 130
    offsets = []

    def jobs(route):
        query = parse_qs(urlparse(route.request.url).query)
        offset, limit = int(query["offset"][0]), int(query["limit"][0])
        offsets.append(offset)
        items = [
            {
                "key": f"linkedin:{n}", "source": "linkedin", "title": f"Offer {n}",
                "company": f"Company {n}", "location": "Paris", "contract": "Stage",
                "status": "sent", "first_seen": time.time() - n,
                "url": f"https://www.linkedin.com/jobs/view/{n}/", "applied": False,
            }
            for n in range(offset, min(offset + limit, total))
        ]
        route.fulfill(json=items, headers={"X-Total-Count": str(total)})

    page.route("**/api/jobs?*", jobs)
    page.add_init_script("window.setInterval = () => 0")
    page.reload()
    pager = page.locator("#jobs-pager")
    expect(pager).to_be_visible()
    expect(page.locator("#feed-count")).to_have_text("130")
    expect(pager.locator(".pager-number")).to_have_text(["1", "2", "3"])
    expect(pager.locator(".pager-range")).to_have_text("1–50 of 130")
    assert pager.get_by_role("button", name="Previous page").is_disabled()

    pager.get_by_role("button", name="Page 3", exact=True).click()
    expect(page.locator("#jobs h3 a").first).to_have_text("Offer 100")
    expect(pager.locator(".pager-range")).to_have_text("101–130 of 130")
    assert pager.get_by_role("button", name="Next page").is_disabled()
    assert 100 in offsets

    # Changing a filter goes back to the first page.
    page.locator("#source-filter").select_option("linkedin")
    expect(page.locator("#jobs h3 a").first).to_have_text("Offer 0")
    expect(pager.locator(".pager-number.active")).to_have_text("1")

    # LinkedIn-style date filter is sent to the server and also restarts at page 1.
    pager.get_by_role("button", name="Page 2", exact=True).click()
    expect(page.locator("#jobs h3 a").first).to_have_text("Offer 50")
    with page.expect_request(lambda request: "posted=5h" in request.url) as request:
        page.locator("#posted-filter").select_option("5h")
    assert "offset=0" in request.value.url
    # Filtering by publication date also lists by publication date.
    expect(page.locator("#publication-sort")).to_have_value("published_desc")
    assert "sort=published_desc" in request.value.url
    if os.getenv("UI_SCREENSHOT"):
        page.locator("#jobs-pager").scroll_into_view_if_needed()
        page.screenshot(path=os.environ["UI_SCREENSHOT"], full_page=False)


def test_automation_key_is_shown_once_then_replaced_and_revoked(page):
    page.get_by_role("button", name="My applications").click()
    page.get_by_text("No key yet.").wait_for()
    # The section comes first, above the counts and the list.
    top = page.locator("#automation-panel").bounding_box()["y"]
    assert top < page.locator("#tracking-summary").bounding_box()["y"]
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="Français").click()
    page.get_by_text("ne lit jamais vos e-mails.").wait_for()
    page.get_by_text("Elle ne fonctionne que pour votre compte").wait_for()
    if os.getenv("UI_SHOTS"):
        page.screenshot(path=os.environ["UI_SHOTS"] + "/fr.png")
    page.locator("#account-toggle").click()
    page.get_by_role("button", name="English").click()
    page.get_by_text("Job Watcher itself never reads your emails.").wait_for()
    if os.getenv("UI_SHOTS"):
        page.screenshot(path=os.environ["UI_SHOTS"] + "/top.png")
    page.locator("#automation-create").click()
    field = page.locator("#automation-key")
    field.wait_for()
    first = field.input_value()
    assert first.startswith("jwa_")
    shots = os.getenv("UI_SHOTS")
    if shots:
        page.locator("#automation-panel").screenshot(path=f"{shots}/desktop.png")
        page.set_viewport_size({"width": 390, "height": 844})
        page.locator("#automation-panel").screenshot(path=f"{shots}/phone.png")
        page.set_viewport_size({"width": 1440, "height": 1000})
    # Leaving the page forgets the key; only its existence is shown afterwards.
    page.get_by_role("button", name="Saved searches").click()
    page.get_by_role("button", name="My applications").click()
    page.get_by_role("button", name="Replace key").wait_for()
    assert field.input_value() == "" and not field.is_visible()
    page.on("dialog", lambda dialog: dialog.accept())
    page.get_by_role("button", name="Replace key").click()
    field.wait_for()
    assert field.input_value() != first
    page.get_by_role("button", name="Revoke key").click(delay=1100)
    page.get_by_text("No key yet.").wait_for()
    assert field.input_value() == ""


def test_admin_activity_page_shows_automation_use(page):
    page.get_by_role("button", name="My applications").click()
    page.locator("#automation-create").click()
    page.locator("#automation-key").wait_for()
    page.get_by_role("button", name="User activity").click()
    page.locator("#activity-rows").get_by_text("Key created, not used").wait_for()
    page.evaluate(
        "key => fetch('/api/applications', {headers: {Authorization: 'Bearer ' + key}})",
        page.evaluate(
            "fetch('/api/automation-key', {method: 'POST', headers: {Authorization: 'Bearer ' "
            "+ state.token}}).then(r => r.json()).then(d => d.token)"
        ),
    )
    page.locator("#activity-refresh").click()
    page.locator("#activity-rows").get_by_text("0 changes").wait_for()
    page.locator("[data-activity-user]").first.click()
    page.locator("#activity-detail").get_by_text("First automation use").wait_for()
    if os.getenv("UI_SHOTS"):
        page.screenshot(path=os.environ["UI_SHOTS"] + "/activity.png")


def _add_search(page, name="Motion search"):
    page.get_by_role("button", name="＋ New search", exact=True).first.click()
    page.locator("#search-name").fill(name)
    page.locator("#search-keywords").fill("cloud")
    page.get_by_role("button", name="Save search", exact=True).click()
    page.locator("#search-dialog").wait_for(state="hidden")
    page.get_by_role("button", name="Saved searches").click()
    page.get_by_role("heading", name=name, exact=True).wait_for()


def test_removing_a_search_needs_a_full_hold(page):
    _add_search(page)
    deleted = []
    page.on("request", lambda r: r.method == "DELETE" and deleted.append(r.url))
    remove = page.locator('[data-search-action="delete"]')
    # A click, or letting go early, only explains what to do.
    remove.click()
    page.locator("#toast").get_by_text("Hold the button to confirm.", exact=True).wait_for()
    remove.click(delay=500)
    # Sliding off the button cancels too.
    remove.hover()
    page.mouse.down()
    page.mouse.move(5, 5)
    page.wait_for_timeout(1100)
    page.mouse.up()
    # A refresh landing in the middle of a press does not swap the button away.
    remove.hover()
    page.mouse.down()
    page.evaluate("document.querySelector('[data-search-action=delete]').dataset.same = '1'")
    page.evaluate("refresh()")
    page.wait_for_timeout(400)
    assert remove.get_attribute("data-same") == "1"
    page.mouse.up()
    assert not deleted
    # The postponed refresh swaps the button now; focusing before it would lose the focus.
    page.wait_for_function(
        "!document.querySelector('[data-search-action=delete]').dataset.same"
    )
    # The keyboard works the same way.
    remove.focus()
    page.keyboard.down("Enter")
    page.get_by_role("heading", name="A focused search is a faster start.", exact=True).wait_for()
    page.keyboard.up("Enter")
    assert len(deleted) == 1


def test_hold_buttons_ask_when_the_click_has_no_press(page):
    # Screen readers and voice control send a bare click and cannot hold.
    _add_search(page)
    answers = [False, True]
    page.on("dialog", lambda d: d.accept() if answers.pop(0) else d.dismiss())
    remove = page.locator('[data-search-action="delete"]')
    remove.evaluate("(button) => button.click()")
    assert remove.count() == 1
    remove.evaluate("(button) => button.click()")
    page.get_by_role("heading", name="A focused search is a faster start.", exact=True).wait_for()
    assert not answers


def test_check_button_fills_with_the_websites_already_checked(page):
    _add_search(page)
    status = page.evaluate("api('status')")
    names = ["hellowork", "wttj"]
    search = status["searches"][0]
    search["source_statuses"] = [
        {**search["source_statuses"][0], "source": name, "next_check": 0} for name in names
    ]
    status["sources"] = [{**s, "pacing_status": "normal"} for s in status["sources"]]
    page.route("**/api/status", lambda route: route.fulfill(json=status))
    page.route("**/api/searches/*/check", lambda route: route.fulfill(json={"ok": True}))
    check = page.locator('[data-search-action="check"]')
    size = check.bounding_box()
    check.click()
    page.locator(".is-progress").wait_for()
    assert check.is_disabled()
    search["source_statuses"][0]["next_check"] = time.time() + 60
    page.wait_for_function(
        "document.querySelector('.is-progress').style.getPropertyValue('--progress') === '0.5'"
    )
    # A refresh rebuilds the cards, but the bar carries on and nothing around it moves.
    page.evaluate("refresh()")
    page.wait_for_timeout(300)
    assert page.locator(".is-progress").count() == 1
    assert check.bounding_box()["width"] == size["width"]
    search["source_statuses"][1]["next_check"] = time.time() + 60
    page.get_by_role("button", name="✓ Checked", exact=True).wait_for()
    page.get_by_role("button", name="Check all websites", exact=True).wait_for()
    assert check.is_enabled()


def test_skeleton_covers_a_slow_feed_and_leaves_after_success_or_error(page):
    held = []
    page.route("**/api/jobs?*", lambda route: held.append(route))
    page.get_by_role("button", name="Alerted", exact=True).click()
    page.locator("#jobs-stage.loading").wait_for()
    # The answer to an older request must not uncover the feed; the new one must.
    deadline = time.monotonic() + 10
    while page.locator("#jobs-stage.loading").count() and time.monotonic() < deadline:
        while held:
            held.pop(0).fulfill(json=[])
        page.wait_for_timeout(100)
    assert page.locator("#jobs-stage.loading").count() == 0
    page.wait_for_timeout(700)
    assert page.locator(".skeleton").is_hidden()
    page.unroute("**/api/jobs?*")
    page.route("**/api/jobs?*", lambda route: (
        page.wait_for_timeout(400), route.fulfill(status=500, json={"detail": "Down"})))
    page.get_by_role("button", name="All discovered", exact=True).click()
    page.get_by_text("Down", exact=True).wait_for()
    page.wait_for_timeout(700)
    assert page.locator(".skeleton").is_hidden() and page.locator("#jobs").is_visible()


def test_offer_search_unrolls_and_the_tab_pill_follows(page):
    box = page.locator("#job-query")
    clip = "getComputedStyle(document.getElementById('job-query')).clipPath"
    assert "188px" in page.evaluate(clip)
    before = page.locator("#source-filter").bounding_box()
    box.click(position={"x": 210, "y": 18})
    page.wait_for_function(f"{clip}.includes('-4px')")
    assert page.locator("#source-filter").bounding_box() == before
    box.fill("devops")
    page.locator("#page-radar h1").click()
    page.wait_for_timeout(500)
    assert "-4px" in page.evaluate(clip)  # an active filter never hides
    tab = page.get_by_role("button", name="Near misses", exact=True)
    tab.click()
    page.wait_for_timeout(500)
    pill, target = page.locator(".feed-tabs .glide-pill").bounding_box(), tab.bounding_box()
    assert all(abs(pill[k] - target[k]) < 1 for k in pill)
    page.set_viewport_size({"width": 390, "height": 844})
    page.wait_for_timeout(500)
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth")
    pill, target = page.locator(".feed-tabs .glide-pill").bounding_box(), tab.bounding_box()
    assert all(abs(pill[k] - target[k]) < 1 for k in pill)


def test_switch_knob_stretches_and_is_not_rebuilt_while_sliding(page):
    _add_search(page)
    switch = page.get_by_role("switch", name="Telegram alerts", exact=True)
    # Read the knob on every frame, on the element that was clicked.
    widths = switch.evaluate(
        """async (button) => {
          const knob = button.querySelector('.switch-knob'), seen = [];
          button.click();
          const end = performance.now() + 420;
          while (performance.now() < end) {
            await new Promise(requestAnimationFrame);
            seen.push(button.isConnected ? knob.getBoundingClientRect().width : 0);
          }
          return seen;
        }"""
    )
    assert min(widths) > 14 and max(widths) > 22, widths
    assert abs(widths[-1] - 16) < 1.5, widths
    page.locator('#searches [role="switch"][aria-checked="false"]').wait_for()


def test_reset_link_sets_a_new_password(page, ui_server):
    from app.auth import session_hash

    page.request.post(
        ui_server + "/api/auth/register",
        data={"email": "forgot@example.com", "password": "forgotten-pass-1",
              "privacy_accepted": True},
    )
    db = sqlite3.connect(os.environ["UI_TEST_DB"])
    with db:
        db.execute(
            "INSERT INTO password_resets SELECT id,?,? FROM users WHERE email='forgot@example.com'",
            (session_hash("ui-reset-token"), time.time() + 60),
        )
    db.close()
    page.goto(ui_server + "/#reset=ui-reset-token")
    page.locator("#reset-password").fill("recovered-pass-1")
    page.locator("#reset-confirm").fill("recovered-pass-2")
    assert "reset=" not in page.url
    page.get_by_role("button", name="Save new password", exact=True).click()
    page.get_by_text("The two passwords don’t match.", exact=True).wait_for()
    page.locator("#reset-confirm").fill("recovered-pass-1")
    page.get_by_role("button", name="Save new password", exact=True).click()
    page.locator("#login-username").fill("forgot@example.com")
    page.locator("#login-password").fill("recovered-pass-1")
    page.locator("#auth-form button[type=submit]").click()
    page.locator("#current-user").get_by_text("forgot@example.com", exact=True).wait_for()


@pytest.fixture
def visitor(ui_server):
    """Opens the site as someone who has never used it, on any screen."""
    from playwright.sync_api import sync_playwright

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            headless=True, executable_path=os.getenv("BROWSER_EXECUTABLE")
        )
        errors = []

        def visit(width=1440, height=900, **options):
            page = browser.new_page(viewport={"width": width, "height": height}, **options)
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.goto(ui_server)
            page.locator("#welcome-title").wait_for()
            return page

        yield visit
        assert not errors, errors
        browser.close()


def test_welcome_page_leads_a_new_visitor_to_an_account(visitor):
    page = visitor()
    assert page.locator(".shell").is_hidden() and page.locator("#auth-dialog").is_hidden()
    assert page.locator(".hero .primary").count() == 1
    shot = page.locator("#hero-window img")
    page.wait_for_function("document.querySelector('#hero-window img').naturalWidth > 0")
    assert shot.get_attribute("src") == "/static/screens/desktop-dark-en.webp"
    page.locator("#welcome [data-theme-toggle]").click()
    page.locator("#welcome [data-language-toggle]").click()
    page.get_by_role("heading", name="Postulez en premier.").wait_for()
    assert shot.get_attribute("src") == "/static/screens/desktop-light-fr.webp"
    page.locator("#welcome [data-language-toggle]").click()
    page.locator(".hero-cta").click()
    page.locator("#register-email").fill("first@example.com")
    page.locator("#register-password").fill("a-first-password")
    page.locator("#register-confirm").fill("a-first-password")
    # The box starts empty, and the account waits for it.
    page.get_by_role("button", name="Create account", exact=True).click()
    assert page.evaluate("document.querySelector('#register-privacy').validity.valueMissing")
    page.locator("#register-form [data-privacy]").click()
    page.get_by_role("heading", name="Privacy notice").wait_for()
    assert page.locator("#privacy-contact").get_attribute("href").startswith("mailto:")
    page.locator("#privacy-dialog .dialog-actions button").click()
    assert not page.locator("#register-privacy").is_checked()
    page.locator("#register-privacy").check()
    page.get_by_role("button", name="Create account", exact=True).click()
    page.locator("#guide-dialog").wait_for(state="visible")
    assert page.locator("#welcome").is_hidden()
    page.locator("#guide-skip").click()
    page.locator("#account-toggle").click()
    page.locator("#logout").click()
    page.locator("#welcome-title").wait_for()
    assert page.locator(".shell").is_hidden()
    # This browser has an account now: the next visit asks for it at once.
    page.reload()
    page.locator("#auth-dialog").wait_for(state="visible")
    page.keyboard.press("Escape")
    page.locator("#auth-dialog").wait_for(state="hidden")


def test_the_video_is_only_downloaded_when_someone_watches_it(visitor):
    page = visitor(390, 844)
    asked = []
    page.on("request", lambda request: asked.append(request.url))
    page.locator("#film").scroll_into_view_if_needed()
    page.wait_for_function("document.querySelector('.film-cover img').naturalWidth > 0")
    assert page.locator("#film video").count() == 0
    assert not [url for url in asked if url.endswith(".mp4")]
    # The link on the first screen and the picture both start the same player.
    page.locator(".hero-film").click()
    page.locator("#film video").wait_for()
    assert page.locator(".film-cover").is_hidden()
    assert page.locator("#film video").get_attribute("src") == "/static/video/explainer.mp4"
    page.locator("#welcome header [data-auth]").click()
    assert page.evaluate("document.querySelector('#film video').paused")


def test_offer_card_can_be_dragged_and_flips_without_moving(visitor):
    page = visitor()
    card = page.locator("#offer-card")
    home = card.bounding_box()
    x, y = home["x"] + 100, home["y"] + 80
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + 90, y - 60, steps=6)
    assert card.bounding_box()["x"] > home["x"] + 40
    page.mouse.up()
    # Dropping it is not a press: it swings home on the same side.
    assert card.get_attribute("aria-pressed") == "false"
    page.wait_for_function(
        "document.getElementById('offer-card').style.transform.startsWith('translate(0px, 0px)')"
    )
    card.focus()
    page.keyboard.press("Enter")
    assert card.get_attribute("aria-pressed") == "true"
    assert page.locator(".offer-back").get_attribute("aria-hidden") == "false"


@pytest.mark.parametrize("width", [320, 390, 1440])
def test_the_whole_alert_fits_on_the_card_in_french(visitor, width):
    page = visitor(width, 900)
    page.locator("#welcome [data-language-toggle]").click()
    page.locator("#offer-card").click()
    page.wait_for_timeout(700)
    inside = page.evaluate(
        """() => {
          const back = document.querySelector('.offer-back');
          const box = back.getBoundingClientRect();
          return [...back.querySelectorAll('.offer-bubble, .offer-keys > span')].every((part) => {
            const own = part.getBoundingClientRect();
            return own.bottom <= box.bottom - 8 && own.right <= box.right - 8
              && part.scrollWidth <= part.clientWidth;
          });
        }"""
    )
    assert inside


def test_phone_menu_reaches_every_page_in_two_taps(page):
    page.set_viewport_size({"width": 360, "height": 780})
    more = page.locator("#nav-more-toggle")
    assert page.locator("#nav-more").is_hidden()
    for name in ("Priority companies", "Blocked recruiters", "Source performance", "User activity"):
        more.click()
        page.locator("#nav-more").get_by_role("button", name=name).click()
        page.get_by_role("heading", name=name, level=1).wait_for()
        page.locator("#nav-more").wait_for(state="hidden")
        assert "has-current" in more.get_attribute("class")
    page.get_by_role("button", name="My applications").click()
    assert "has-current" not in more.get_attribute("class")
    page.get_by_role("button", name="Opportunity radar").click()
    # The filters are folded, and a filter in use stays visible on the button.
    assert page.locator("#source-filter").is_hidden()
    page.locator("#filters-toggle").click()
    page.locator("#source-filter").select_option("linkedin")
    page.locator("#filters-toggle.in-use").wait_for()


def test_submit_button_shows_progress_and_sends_once(page):
    sent = []

    def slow(route):
        if route.request.method == "POST":
            sent.append(route.request.url)
            page.wait_for_timeout(700)
        route.continue_()

    page.locator('[data-page="bans"]').click()
    page.route("**/api/recruiter-bans", slow)
    page.locator("#ban-name").fill("Slow Company")
    button = page.locator("#ban-form button[type=submit]")
    button.evaluate(
        """(button) => {
          window.seen = new Set();
          new MutationObserver(() => button.classList.forEach((name) => window.seen.add(name)))
            .observe(button, { attributes: true });
          button.click();
          setTimeout(() => button.click(), 200);
        }"""
    )
    page.locator("#banned-recruiters").get_by_text("Slow Company").wait_for()
    page.wait_for_function("window.seen.has('is-done')")
    assert page.evaluate("window.seen.has('is-working')")
    assert len(sent) == 1


def _seed_graphs(now):
    import sqlite3

    from app.checklog import CheckLog

    log = CheckLog(sqlite3.connect(os.environ["UI_TEST_DB"]))
    for minute in range(3, 180, 3):
        refused = 60 <= minute < 100
        log.record("hellowork", "blocked" if refused else "ok", fetched=0 if refused else 12,
                   status_code=403 if refused else 200, new=0 if refused else 1,
                   duration_ms=700, now=now - minute * 60)
        log.record("jobteaser", "ok", fetched=20, new=0, duration_ms=2000, now=now - minute * 60)
    return log


def test_monitoring_graphs_filter_drill_down_and_refresh(page):
    from playwright.sync_api import expect

    now = time.time()
    log = _seed_graphs(now)
    page.locator("#monitoring-nav").click()
    boards = page.locator("#boards [data-board]")
    expect(boards).to_have_count(2)
    expect(page.locator("#chart-new .viz-figure strong")).to_have_text("45")
    expect(page.locator("#chart-refused .viz-figure strong")).to_have_text("14")

    # One board: every graph and the list follow.
    page.locator('[data-board="hellowork"] .board-name').click()
    expect(page.locator("#monitoring-scope")).to_contain_text("HelloWork")
    expect(page.locator("#checks-log li", has_text="JobTeaser")).to_have_count(0)

    # A failed moment opens the checks behind it, by mouse and by keyboard.
    page.locator('[data-board="hellowork"] .slot.down').first.click()
    expect(page.locator("#log-title")).to_have_text("Checks behind this moment")
    expect(page.locator("#checks-log .badge.warning").first).to_have_text("Blocked")
    page.locator("#log-live").click()
    expect(page.locator("#log-title")).to_have_text("Latest checks")
    area = page.locator("#chart-new .viz-area")
    area.focus()
    page.keyboard.press("ArrowLeft")
    expect(page.locator(".viz-tip")).to_be_visible()
    assert "new offers" in area.get_attribute("aria-valuetext")
    page.keyboard.press("Enter")
    expect(page.locator("#log-title")).to_have_text("Checks behind this moment")
    page.locator("#log-live").click()

    # New checks arrive without touching anything.
    page.locator("#monitoring-scope button").click()
    log.record("wttj", "ok", fetched=5, new=5, duration_ms=300)
    expect(boards).to_have_count(3, timeout=25000)
    expect(page.locator("#chart-new .viz-figure strong")).to_have_text("50")


def test_activity_graphs(page):
    from playwright.sync_api import expect

    page.locator("#activity-nav").click()
    expect(page.locator("#activity-online")).to_contain_text("admin")
    expect(page.locator("#chart-active .viz-col")).to_have_count(30)
    page.locator('#activity-period [data-period="7"]').click()
    expect(page.locator("#chart-active .viz-col")).to_have_count(7)
    expect(page.locator("#activity-feed li").first).to_contain_text("Signed in")
    page.locator("#activity-table summary").click()
    expect(page.locator("#activity-table tbody tr")).to_have_count(7)
    page.locator("[data-activity-user]").first.click()
    expect(page.locator("#account-days .viz-col")).to_have_count(30)
