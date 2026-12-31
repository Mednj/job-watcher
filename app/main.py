import asyncio
import hashlib
import html
import json
import logging
import threading
import time
from contextlib import asynccontextmanager, contextmanager
from functools import partial, wraps
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from urllib.parse import urlsplit

import httpx
from fastapi import BackgroundTasks, FastAPI, HTTPException, Query, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import ValidationError

from app import activity, diagnosis, insights, mailer
from app.background import Background, Notes
from app.config import Settings
from app.employer_catalog import EMPLOYERS, PAUSED
from app.health import source_issues
from app.logos import LogoCache
from app.models import (
    SOURCES,
    ApplicationStatus,
    ApplicationUpdate,
    DiagnosisSwitch,
    LoginInput,
    PasswordChange,
    PasswordForgotten,
    PasswordReset,
    RecruiterBan,
    RegisterInput,
    SearchAlertsInput,
    SearchInput,
    Source,
    SynonymInput,
    TelegramSettings,
    TrackingCreate,
    TrackingStatusUpdate,
    TrackingUpdate,
    UserCreate,
    normalize,
)
from app.monitor import Monitor
from app.performance import source_performance
from app.prepared import Openings
from app.preview import preview
from app.providers import UNAVAILABLE
from app.publication import publication_is_precise
from app.store import AUTOMATION_PREFIX, Store
from app.telegram import DeliveryError, Telegram, detect_chats

STATIC = Path(__file__).parent / "static"
RESET_LINK_SECONDS = 3600
# Offers on the first page (JOBS_PER_PAGE in app.js).
FIRST_PAGE = 50
# Reachable without a session.
PUBLIC_API = (
    "/api/auth/login", "/api/auth/register", "/api/auth/forgot-password",
    "/api/auth/reset-password",
)
logger = logging.getLogger(__name__)
# httpx logs every request URL at INFO, and Telegram Bot API URLs contain the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)


def _normalize_origin(value: str) -> str | None:
    """Return a canonical web origin, rejecting values that are not origins."""
    try:
        parsed = urlsplit(value)
        if (
            parsed.scheme.lower() not in ("http", "https")
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.path not in ("", "/")
            or parsed.query
            or parsed.fragment
        ):
            return None
        host = parsed.hostname.lower()
        port = parsed.port
        if (
            port
            and not (parsed.scheme.lower() == "http" and port == 80)
            and not (parsed.scheme.lower() == "https" and port == 443)
        ):
            host = f"{host}:{port}"
        return f"{parsed.scheme.lower()}://{host}"
    except (ValueError, TypeError):
        return None


def automation_allowed(method, path):
    """The whole reach of an automation key: list, read one, change its status."""
    parts = path.strip("/").split("/")
    if parts[:2] != ["api", "applications"]:
        return False
    if method == "GET":
        return len(parts) in (2, 3)
    return method == "PUT" and len(parts) == 4 and parts[3] == "status"


def for_automation(item):
    """An application without what the person wrote for themselves."""
    return {key: value for key, value in item.items() if key not in ("notes", "history")}


def create_app(settings: Settings | None = None, run_monitor=True):
    settings = settings or Settings.from_env()
    auth_attempts = {}
    # Content hashes bypass stale CDN/browser assets without manual version bumps.
    dashboard_html = (STATIC / "index.html").read_text(encoding="utf-8")
    catalog = {
        key: {"name": value["name"], "host": value["host"]} for key, value in EMPLOYERS.items()
    }
    dashboard_html = dashboard_html.replace(
        "<!-- employer-catalog -->",
        '<script id="employer-catalog" type="application/json">'
        + json.dumps(catalog)
        + "</script>",
    )
    for asset in (
        "motion.js", "app.js", "tracking.js", "welcome.js", "i18n.js", "charts.js",
        "style.css", "theme.css", "motion.css", "welcome.css", "charts.css",
    ):
        digest = hashlib.sha256((STATIC / asset).read_bytes()).hexdigest()[:12]
        dashboard_html = dashboard_html.replace(
            f'"/static/{asset}"', f'"/static/{asset}?v={digest}"'
        )

    # Links in emails only ever use the configured address, never the request's Host header.
    reset_origin = _normalize_origin(settings.public_origin or settings.mcp_public_url)
    if reset_origin:
        # Chat apps only load a link preview picture from a full address.
        dashboard_html = dashboard_html.replace(
            'content="/static/link-preview.png"',
            f'content="{html.escape(reset_origin)}/static/link-preview.png"',
        )
    reset_enabled = bool(settings.mail_configured and reset_origin)
    if reset_enabled:
        dashboard_html = dashboard_html.replace(
            'class="auth-switch hidden" id="forgot-entry"', 'class="auth-switch" id="forgot-entry"'
        )

    def check_auth_rate_limit(request, scope, maximum, window_seconds, key=None):
        key = (scope, key or (request.client.host if request.client else "unknown"))
        now = time.time()
        recent = [stamp for stamp in auth_attempts.get(key, []) if now - stamp < window_seconds]
        if len(recent) >= maximum:
            auth_attempts[key] = recent
            return False
        recent.append(now)
        auth_attempts[key] = recent
        return True

    remote_mcp = None
    last_touch = {}

    def track(request, kind, detail=None, user_id=None):
        """Log account activity for the admin page; never let it break the request.

        Only from a request that `saves`.
        """
        try:
            user_id = user_id or request.state.user["id"]
            activity.record(request.state.store.db, user_id, kind, detail)
        except Exception:
            logger.exception("Could not record %s activity", kind)

    def touch(request, user_id):
        now = time.time()
        if now - last_touch.get(user_id, 0) < 60:
            return
        last_touch[user_id] = now
        request.app.state.notes.add(activity.touch, user_id, settings.timezone, now)

    @asynccontextmanager
    async def lifespan(app):
        def open_store():
            return Store(
                settings.database,
                settings.access_token,
                settings.telegram_token,
                settings.telegram_chat_id,
            )

        app.state.store = store = open_store()
        app.state.saving = threading.Lock()
        # The scanner saves on a connection of its own, in a thread of its own.
        scanner_store = open_store() if run_monitor else store
        app.state.monitor = monitor = Monitor(scanner_store, settings)
        app.state.background = background = Background(monitor)
        app.state.notes = Notes(store, apart=run_monitor)
        app.state.openings = openings = Openings(store, first_screen)

        async def keep_ready():
            while True:
                pause = 60
                try:
                    spent, pause = await asyncio.to_thread(openings.prepare)
                    monitor.freezes.answered("First screens, in the background", spent)
                except Exception:
                    logger.exception("First screens could not be prepared; trying again")
                await asyncio.sleep(pause)

        tasks = []
        if run_monitor:
            store.checkpoint_elsewhere()
            await background.start()
            # Watches this loop, the website's; events are saved by the scanner's side.
            monitor.freezes.publish = partial(background.call, monitor.health.publish)
            tasks = [
                asyncio.create_task(monitor.freezes.run()), asyncio.create_task(keep_ready())
            ]
        try:
            if remote_mcp is None:
                yield
            else:
                async with remote_mcp.lifespan():
                    yield
        finally:
            if run_monitor:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
                await background.stop()
                scanner_store.close()
            app.state.notes.close()
            if remote_mcp is not None:
                remote_mcp.store.close()
            app.state.store.close()

    app = FastAPI(title="Job Watcher", version="0.1.0", lifespan=lifespan)

    @app.middleware("http")
    async def protect_api(request: Request, call_next):
        if request.url.path.startswith("/api/"):
            if request.url.path not in PUBLIC_API:
                supplied = request.headers.get("authorization", "")
                token = supplied[7:] if supplied.startswith("Bearer ") else ""
                automation = token.startswith(AUTOMATION_PREFIX)
                if automation:
                    # Checked before anything else: this key opens three routes and no more.
                    user = await in_reader(lambda store: store.automation_user(token))
                    if user and not automation_allowed(request.method, request.url.path):
                        return JSONResponse(
                            {"detail": "This key can only read applications and update status"},
                            status_code=403,
                        )
                else:
                    user = await in_reader(lambda store: store.session_user(token))
                host = request.client.host if request.client else ""
                if user:
                    request.state.user = user
                    request.state.automation = automation
                    if automation:
                        # Not a visit by the person: counted apart from their own activity.
                        request.app.state.notes.add(activity.automation_call, user["id"])
                        if user.pop("key_due"):
                            request.app.state.notes.add(activity.automation_key_used, user["id"])
                    elif request.headers.get("user-agent", "").startswith("job-watcher-mcp"):
                        # Requests the MCP server makes for an AI assistant (Claude...).
                        request.app.state.notes.add(
                            activity.mcp_call, user["id"], request.url.path, settings.timezone
                        )
                    else:
                        touch(request, user["id"])
                elif not settings.access_token:
                    if host not in ("127.0.0.1", "::1", "localhost", "testclient"):
                        return JSONResponse(
                            {"detail": "Set APP_ACCESS_TOKEN before enabling remote access"},
                            status_code=403,
                        )
                    return JSONResponse({"detail": "Sign in to continue"}, status_code=401)
                else:
                    return JSONResponse({"detail": "Sign in to continue"}, status_code=401)
            # Reject browser writes from another origin, including form-based localhost attacks.
            origin = request.headers.get("origin")
            if request.method not in ("GET", "HEAD", "OPTIONS") and origin:
                request_origin = _normalize_origin(str(request.base_url))
                allowed_origins = {request_origin} if request_origin else set()
                configured_origin = _normalize_origin(settings.public_origin)
                if configured_origin:
                    allowed_origins.add(configured_origin)
                if _normalize_origin(origin) not in allowed_origins:
                    logger.warning(
                        "Rejected cross-origin API write: origin=%r request_origin=%r",
                        origin,
                        request_origin,
                    )
                    return JSONResponse(
                        {"detail": "Cross-origin writes are not allowed"}, status_code=403
                    )
        start = time.perf_counter()
        response = await call_next(request)
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            user = getattr(request.state, "user", None)
            if user:
                request.app.state.openings.changed(user["id"])
        if request.method == "GET" and request.url.path.startswith("/api/"):
            # The route, without names or numbers of a person's data.
            route = request.scope.get("route")
            request.app.state.monitor.freezes.answered(
                getattr(route, "path", "/api"), time.perf_counter() - start
            )
        return response

    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    async def dashboard():
        return HTMLResponse(dashboard_html, headers={"Cache-Control": "no-cache"})

    @app.get("/sw.js", include_in_schema=False)
    async def service_worker():
        # Served from the root so the installed app's scope covers the whole dashboard.
        return FileResponse(
            STATIC / "sw.js",
            media_type="text/javascript",
            headers={"Cache-Control": "no-cache"},
        )

    logo_cache = LogoCache(Path(settings.database).parent / "logos")
    app.state.logo_cache = logo_cache

    @app.get("/logos/{source}.png", include_in_schema=False)
    async def source_logo(source: str):
        # Public like /static: <img> tags cannot send the API bearer token.
        logo = await logo_cache.get(source)
        if logo is None:
            return JSONResponse(
                {"detail": "No logo"}, status_code=404, headers={"Cache-Control": "no-store"}
            )
        data, media_type = logo
        return Response(
            data, media_type=media_type, headers={"Cache-Control": "public, max-age=604800"}
        )

    async def in_reader(work, *args, **kwargs):
        """Run `work(store, ...)` in a worker thread, on a read-only connection.

        The scanner, the alerts and every page share one event loop: a page that reads a
        lot must not make all the others wait.
        """
        def run():
            with app.state.store.reader() as store:
                return work(store, *args, **kwargs)
        return await run_in_threadpool(run)

    @contextmanager
    def saving():
        """The website's own connection, for one thread at a time.

        A save can wait seconds for the server's disk, or for the scanner's saves. Never
        use this on the event loop: every page would wait too.
        """
        with app.state.saving:
            yield app.state.store

    def saves(endpoint):
        """A route that saves: a plain function, so it runs in a worker thread."""
        @wraps(endpoint)
        def run(*args, request: Request, **kwargs):
            with saving() as request.state.store:
                return endpoint(*args, request=request, **kwargs)
        return run

    def reads(endpoint):
        """A route that only reads, in a worker thread, on a read-only connection."""
        @wraps(endpoint)
        def run(*args, request: Request, **kwargs):
            with app.state.store.reader() as request.state.store:
                return endpoint(*args, request=request, **kwargs)
        return run

    @app.get("/api/status")
    async def status(request: Request, ready: bool = False):
        """`ready=1` accepts the copy prepared in the last minutes, answered at once."""
        screen = ready and request.app.state.openings.get(request.state.user["id"])
        if screen:
            return JSONResponse(screen["status"])
        return JSONResponse(await in_reader(dashboard_status, request.state.user))

    def offers_page(store, owner, *args, **kwargs):
        """One page of offers as the site shows them, and the total for its filters."""
        jobs, total = store.jobs(*args, with_total=True, **kwargs)
        names = store.job_search_names(owner, [job["key"] for job in jobs])
        for job in jobs:
            job.pop("user_id", None)
            job["matched_searches"] = names.get(job["key"], [])
            job["publication_precise"] = publication_is_precise(job, job["last_seen"])
        return jobs, total

    def first_screen(store, user):
        jobs, total = offers_page(store, user["id"], FIRST_PAGE, user_id=user["id"])
        return {"status": dashboard_status(store, user), "jobs": jobs, "total": total}

    def dashboard_status(store, user):
        monitor = app.state.monitor.reading(store)
        user_id = user["id"]
        searches = store.searches(user_id)
        for search in searches:
            search.pop("user_id", None)
        return {
            "user": {
                "id": user["id"],
                "username": user["username"],
                "role": user["role"],
            },
            "server_time": time.time(),
            "monitor_running": monitor.running,
            "telegram_configured": store.telegram_settings(user_id)["configured"],
            "telegram_error": monitor.delivery_error.get(user_id),
            "source_gap_seconds": settings.source_gap,
            "unavailable_sources": list(UNAVAILABLE),
            "paused_sources": PAUSED,  # Part of the unavailable ones, with the reason.
            # Failing or stalled long enough to alert; shown in the dashboard health strip.
            "source_issues": source_issues(
                store, monitor, user_id, time.time(), settings.failure_alert_seconds,
                monitor.health.started_at,
            ),
            "summary": store.summary(user_id),
            "searches": searches,
            "sources": [
                monitor.source_status(source)
                for source in SOURCES
            ],
        }

    @app.get("/api/source-performance")
    async def performance(request: Request):
        return await in_reader(source_performance, request.state.user["id"])

    @app.get("/api/jobs")
    async def jobs(
        request: Request,
        response: Response,
        limit: int = Query(default=100, ge=1, le=500),
        source: Source | None = None,
        status: Literal["baseline", "pending", "sent", "failed", "near_miss"] | None = None,
        q: str | None = Query(default=None, max_length=200),
        include_unmatched: bool = False,
        sort: Literal["discovered_desc", "published_desc", "published_asc"] = "discovered_desc",
        opened: bool = False,
        offset: int = Query(default=0, ge=0),
        posted: Literal["5h", "24h", "week"] | None = None,
        ready: bool = False,
    ):
        user_id = request.state.user["id"]
        plain = not (source or status or q or include_unmatched or opened or offset or posted)
        if ready and plain and limit == FIRST_PAGE and sort == "discovered_desc":
            screen = request.app.state.openings.get(user_id)
            if screen:
                return JSONResponse(
                    screen["jobs"], headers={"X-Total-Count": str(screen["total"])}
                )
        window = {"5h": 5 * 3600, "24h": 86400, "week": 7 * 86400}
        posted_after = time.time() - window[posted] if posted else None

        def read(store):
            return offers_page(
                store, user_id, limit, source, status, q, user_id, include_unmatched, sort,
                opened_not_applied=opened, offset=offset, posted_after=posted_after,
            )

        jobs, total = await in_reader(read)
        # Numbered pages: the body stays a plain list (MCP and older clients read it);
        # the total for the same filters travels in a header.
        response.headers["X-Total-Count"] = str(total)
        if q and q.strip():
            request.app.state.notes.add(
                activity.record, user_id, "feed_query",
                {"query": q.strip(), "results": len(jobs)},
            )
        return jobs

    @app.post("/api/auth/login")
    @saves
    def login(credentials: LoginInput, request: Request):
        # Sign-in rate limiting is off for now at Mohamed's request (2026-12-14).
        # To restore it: check_auth_rate_limit(request, "login", 10, 900) -> 429.
        user = request.state.store.authenticate(credentials.username, credentials.password)
        if not user:
            raise HTTPException(401, "Username or password is incorrect")
        track(
            request, "login",
            {"device": activity.device_label(request.headers.get("user-agent", ""))},
            user_id=user["id"],
        )
        return {
            "token": request.state.store.create_session(user["id"]),
            "user": {"id": user["id"], "username": user["username"], "role": user["role"]},
        }

    @app.post("/api/auth/register", status_code=201)
    @saves
    def register(credentials: RegisterInput, request: Request):
        if not check_auth_rate_limit(request, "register", 5, 3600):
            raise HTTPException(429, "Too many accounts created from this connection. Try later.")
        store = request.state.store
        email = credentials.email or ""
        if email and store.authenticate_identity_taken(email):
            raise HTTPException(409, "An account already uses that email. Sign in instead.")
        try:
            # Email sign-ups use the address as their sign-in name too.
            user = store.add_user(
                credentials.username or email, credentials.password, email,
                privacy_accepted=credentials.privacy_accepted,
            )
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise HTTPException(
                    409,
                    "An account already uses that email. Sign in instead."
                    if email
                    else "That username is already in use",
                ) from None
            raise
        track(
            request, "register",
            {"device": activity.device_label(request.headers.get("user-agent", ""))},
            user_id=user["id"],
        )
        return {
            "token": request.state.store.create_session(user["id"]),
            "user": {"id": user["id"], "username": user["username"], "role": user["role"]},
        }

    @app.get("/api/auth/me")
    async def current_user(request: Request):
        user = request.state.user
        return {"id": user["id"], "username": user["username"], "role": user["role"]}

    @app.post("/api/auth/logout")
    @saves
    def logout(request: Request):
        supplied = request.headers.get("authorization", "")
        token = supplied[7:] if supplied.startswith("Bearer ") else ""
        request.state.store.revoke_session(token)
        track(request, "logout")
        return {"ok": True}

    @app.put("/api/auth/password")
    @saves
    def change_password(change: PasswordChange, request: Request):
        if not request.state.store.change_password(
            request.state.user["id"], change.current_password, change.new_password
        ):
            raise HTTPException(400, "Current password is incorrect")
        supplied = request.headers.get("authorization", "")
        token = supplied[7:] if supplied.startswith("Bearer ") else ""
        request.state.store.revoke_session(token)
        track(request, "password_changed")
        return {"ok": True, "detail": "Password changed; sign in again"}

    @app.post("/api/auth/forgot-password", status_code=202)
    async def forgot_password(
        asked: PasswordForgotten, request: Request, background: BackgroundTasks
    ):
        if not reset_enabled:
            raise HTTPException(503, "Password recovery by email is not available yet")
        # Behind the reverse proxy everyone can share one address, hence the higher limit.
        if not check_auth_rate_limit(request, "forgot", 30, 3600):
            raise HTTPException(429, "Too many reset requests. Try again later.")
        # The answer is the same whether or not the account exists, or its limit is reached.
        if check_auth_rate_limit(request, "forgot-email", 3, 3600, key=asked.email):
            background.add_task(send_reset_link, request, asked.email, asked.language)
        return {"ok": True}

    def send_reset_link(request, email, language):
        with saving() as store:
            reset = store.create_password_reset(email, RESET_LINK_SECONDS)
        if not reset:
            return
        user, token = reset
        try:
            # The token sits after "#", so it never reaches server or proxy logs.
            message = mailer.reset_message(
                settings.mail_from or settings.smtp_username, user["email"],
                f"{reset_origin}/#reset={token}", language, RESET_LINK_SECONDS // 60,
            )
            mailer.send(settings, message, user["email"])
        except Exception as exc:
            # Only the type: SMTP errors can quote addresses.
            logger.error(
                "Could not send the reset email for account %s: %s",
                user["id"], type(exc).__name__,
            )
            outcome = "password_reset_failed", {"error": type(exc).__name__}
        else:
            outcome = "password_reset_sent", None
        request.app.state.notes.add(activity.record, user["id"], *outcome)

    @app.post("/api/auth/reset-password")
    @saves
    def reset_password(reset: PasswordReset, request: Request):
        user_id = request.state.store.reset_password(reset.token, reset.new_password)
        if not user_id:
            raise HTTPException(400, "This reset link has expired or was already used.")
        track(request, "password_reset", user_id=user_id)
        return {"ok": True}

    @app.get("/api/monitoring/events")
    @reads
    def monitoring_events(
        request: Request,
        after: int = Query(default=0, ge=0),
        limit: int = Query(default=100, ge=1, le=500),
    ):
        """Service health stream for administrators (users' chats get offers only).

        `after=0` returns the latest events, newest first. A consumer that keeps the
        highest id it has processed passes it as `after` to get newer events in order.
        """
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        store = request.state.store
        events = store.monitor_events(after, limit)
        return {
            "events": events,
            "open_incidents": list(store.open_incidents().values()),
            "last_id": max((event["id"] for event in events), default=after),
        }

    @app.get("/api/admin/oncall")
    @saves  # The first time, it creates the private ntfy topic.
    def oncall_status(request: Request):
        """Paging setup for the administrator: ntfy topic, open pages, diagnosis."""
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return request.app.state.monitor.reading(request.state.store).oncall.status()

    @app.post("/api/admin/oncall/diagnosis")
    async def oncall_diagnosis_switch(request: Request, body: DiagnosisSwitch):
        """Turn Claude's incident analysis on or off. Off: no Claude API request."""
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        monitor = request.app.state.monitor

        def switch():
            with saving() as store:
                diagnosis.set_admin_switch(store, body.enabled)

        def status():
            with saving() as store:
                return monitor.reading(store).oncall.status()

        await run_in_threadpool(switch)
        await request.app.state.background.call(monitor.health.publish, {
            "kind": "diagnosis_switch", "severity": "info", "source": None,
            "title": "Claude analysis turned " + ("on" if body.enabled else "off"),
            "detail": f"Changed by {request.state.user['username']} on the Monitoring page.",
            "data": {"enabled": body.enabled},
        })
        return await run_in_threadpool(status)

    @app.post("/api/admin/oncall/test")
    async def oncall_test(request: Request):
        """Send one test page to the administrator's ntfy topic."""
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        oncall = request.app.state.monitor.oncall
        if not oncall.settings.paging:
            raise HTTPException(409, "Paging is switched off (PAGING=off)")
        if not await request.app.state.background.call(oncall.test_page):
            raise HTTPException(502, "ntfy did not accept the test page")
        return {"ok": True, "detail": "Test page sent"}

    @app.get("/api/admin/source-checks")
    async def source_checks(
        request: Request, hours: int = Query(default=24, ge=1, le=24 * 7), ready: bool = False
    ):
        """Per-source check history: success rate, 429s, blocked time, gaps between scans.

        `ready=1` accepts the copy prepared in the last minutes, which is answered at once.
        """
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return await run_in_threadpool(request.app.state.monitor.prepared.summary, hours, ready)

    @app.get("/api/admin/source-checks/{source}")
    async def source_check_detail(
        request: Request,
        source: str,
        hours: int = Query(default=96, ge=1, le=24 * 180),
        limit: int = Query(default=200, ge=1, le=2000),
        before: float | None = Query(default=None, ge=0),
        report: int | None = Query(default=None, ge=1, le=24 * 7),
    ):
        """One source: summary, hourly totals and the latest individual checks.

        `report=24` takes the summary from the 24 h report of all sources, which the
        Monitoring page has just shown. Reading one busy source again takes many seconds.
        """
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        if source not in SOURCES:
            raise HTTPException(404, "Unknown source")

        def read(store):
            checks = store.checks
            if report:
                sources = request.app.state.monitor.prepared.summary(report, True)["sources"]
                summary = [item for item in sources if item["source"] == source]
            else:
                summary = checks.summary(min(hours, 24 * 7), sources=[source])["sources"]
            return {
                "source": source,
                "summary": summary[0] if summary else None,
                "hourly": checks.hourly(source, hours),
                "checks": checks.recent(source, limit, before),
            }

        return await in_reader(read)

    # The reports below are plain functions, so they run in a worker thread.
    def require_admin(request):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")

    @app.get("/api/admin/checks-timeline")
    def checks_timeline(request: Request, hours: int = Query(default=24), ready: bool = False):
        """Graphs of the Monitoring page: every source per slice of the window."""
        require_admin(request)
        if hours not in insights.WINDOWS:
            raise HTTPException(422, "Unknown window")
        return request.app.state.monitor.prepared.timeline(hours, ready)

    @app.get("/api/admin/checks-log")
    def checks_log(
        request: Request,
        source: str | None = Query(default=None, max_length=60),
        since: float | None = Query(default=None, ge=0),
        until: float | None = Query(default=None, ge=0),
        limit: int = Query(default=40, ge=1, le=200),
    ):
        """Latest individual checks, or those behind one slice of a graph."""
        require_admin(request)
        with insights.connect(settings.database) as db:
            return insights.checks_log(db, source, since, until, limit)

    @app.get("/api/admin/activity-report")
    def activity_report(request: Request, days: int = Query(default=30)):
        """Graphs of the User activity page, all accounts together, with the latest actions."""
        require_admin(request)
        if days not in insights.ACTIVITY_DAYS:
            raise HTTPException(422, "Unknown period")
        with insights.connect(settings.database) as db:
            return {
                **insights.activity_report(db, days, timezone=settings.timezone),
                "feed": insights.activity_feed(db),
            }

    @app.get("/api/mcp")
    @reads
    def mcp_info(request: Request):
        """How to connect an AI assistant over MCP, and who has used it."""
        url = (settings.mcp_public_url or str(request.base_url)).rstrip("/") + "/mcp"
        return {
            "enabled": bool(settings.mcp_public_url),
            "url": url,
            **activity.mcp_overview(
                request.state.store.db, request.state.user, timezone=settings.timezone
            ),
        }

    @app.get("/api/admin/activity")
    async def admin_activity(request: Request):
        """Usage of every account (sign-ins, searches, clicks). Administrators only."""
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return await in_reader(
            lambda store: activity.overview(store.db, timezone=settings.timezone)
        )

    @app.get("/api/admin/activity/{user_id}")
    async def admin_user_activity(
        user_id: int, request: Request, limit: int = Query(default=150, ge=1, le=500)
    ):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        result = await in_reader(lambda store: activity.user_detail(
            store.db, user_id, timezone=settings.timezone, limit=limit
        ))
        if not result:
            raise HTTPException(404, "User not found")
        return result

    @app.get("/api/users")
    @reads
    def users(request: Request):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        return request.state.store.users()

    @app.post("/api/users", status_code=201)
    @saves
    def add_user(user: UserCreate, request: Request):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        try:
            created = request.state.store.add_user(user.username, user.password)
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                raise HTTPException(409, "That username is already in use") from None
            raise
        return {"id": created["id"], "username": created["username"], "role": created["role"]}

    @app.patch("/api/users/{user_id}/active")
    @saves
    def set_user_active(user_id: int, active: bool, request: Request):
        if request.state.user["role"] != "admin":
            raise HTTPException(403, "Administrator access required")
        if user_id == request.state.user["id"] and not active:
            raise HTTPException(400, "You cannot disable your own account")
        if not request.state.store.set_user_active(user_id, active):
            target = request.state.store.user(user_id)
            if not target:
                raise HTTPException(404, "User not found")
            raise HTTPException(400, "Keep at least one administrator active")
        return {"ok": True}

    @app.get("/api/telegram/settings")
    @reads
    def telegram_settings(request: Request):
        return request.state.store.telegram_settings(request.state.user["id"])

    @app.put("/api/telegram/settings")
    @saves
    def save_telegram_settings(config: TelegramSettings, request: Request):
        request.state.store.save_telegram_settings(
            request.state.user["id"], config.bot_token, config.chat_id
        )
        track(request, "telegram_connected")
        return request.state.store.telegram_settings(request.state.user["id"])

    @app.post("/api/telegram/detect-chat")
    async def detect_telegram_chat(request: Request):
        """List chats that wrote to the bot (after /start) so the guide can fill the id."""
        try:
            body = await request.json()
        except ValueError:
            body = {}
        token = str((body or {}).get("bot_token") or "").strip()[:256]
        if not token:
            user = await in_reader(lambda store: store.user(request.state.user["id"]))
            token = (user or {}).get("telegram_token", "")
        try:
            async with httpx.AsyncClient(timeout=10) as client:
                return await detect_chats(token, client)
        except DeliveryError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.delete("/api/telegram/settings")
    @saves
    def clear_telegram_settings(request: Request):
        request.state.store.clear_telegram_settings(request.state.user["id"])
        track(request, "telegram_removed")
        return {"configured": False, "chat_id": ""}

    company_index = {"built": 0.0, "names": []}

    def company_names(store):
        """Known companies (catalog first, then by offer count), rebuilt every 10 min."""
        if time.time() - company_index["built"] > 600:
            seen, names = set(), []
            catalog = [(value["name"], 10**9) for value in EMPLOYERS.values()]
            counts = store.company_counts()
            for name, count in sorted(catalog + counts, key=lambda item: -item[1]):
                key = normalize(name)
                if key and key not in seen and key not in ("not listed", "unknown"):
                    seen.add(key)
                    names.append((name, key))
            company_index.update(built=time.time(), names=names)
        return company_index["names"]

    @app.get("/api/company-suggestions")
    @reads
    def company_suggestions(
        request: Request,
        q: str = Query(default="", max_length=100),
        limit: int = Query(default=12, ge=1, le=50),
    ):
        query = normalize(q)
        names = company_names(request.state.store)
        if not query:
            return [name for name, _ in names[:limit]]
        starts = [name for name, key in names if key.startswith(query)]
        words = [
            name for name, key in names
            if not key.startswith(query) and any(w.startswith(query) for w in key.split())
        ]
        inside = [
            name for name, key in names
            if query in key and not key.startswith(query)
            and not any(w.startswith(query) for w in key.split())
        ]
        return (starts + words + inside)[:limit]

    @app.get("/api/priority-companies")
    @reads
    def priority_companies(request: Request):
        return request.state.store.priority_companies(request.state.user["id"])

    @app.post("/api/priority-companies")
    @saves
    def add_priority_company(company: RecruiterBan, request: Request):
        track(request, "priority_added", {"company": company.name})
        return request.state.store.add_priority_company(
            company.name, request.state.user["id"]
        )

    @app.delete("/api/priority-companies/{name}")
    @saves
    def remove_priority_company(name: str, request: Request):
        if not request.state.store.remove_priority_company(name, request.state.user["id"]):
            raise HTTPException(404, "Company not found")
        return {"ok": True}

    @app.get("/api/recruiter-bans")
    @reads
    def recruiter_bans(request: Request):
        return request.state.store.banned_recruiters(request.state.user["id"])

    @app.post("/api/recruiter-bans")
    @saves
    def ban_recruiter(ban: RecruiterBan, request: Request):
        track(request, "recruiter_blocked", {"company": ban.name})
        return request.state.store.ban_recruiter(ban.name, request.state.user["id"])

    @app.delete("/api/recruiter-bans/{name}")
    @saves
    def unban_recruiter(name: str, request: Request):
        if not request.state.store.unban_recruiter(name, request.state.user["id"]):
            raise HTTPException(404, "Recruiter not found")
        return {"ok": True}

    @app.post("/api/jobs/{job_key}/opened")
    @saves
    def mark_opened(job_key: str, request: Request):
        if not request.state.store.mark_opened(job_key, request.state.user["id"]):
            raise HTTPException(404, "Opportunity not found")
        track(request, "opened", activity.job_detail(request.state.store.db, job_key))
        return {"key": job_key, "opened": True}

    @app.patch("/api/jobs/{job_key}/application")
    @saves
    def update_application(job_key: str, update: ApplicationUpdate, request: Request):
        if not request.state.store.set_applied(
            job_key, update.applied, request.state.user["id"]
        ):
            raise HTTPException(404, "Opportunity not found")
        track(
            request, "applied" if update.applied else "unapplied",
            activity.job_detail(request.state.store.db, job_key),
        )
        return {"key": job_key, "applied": update.applied}

    @app.get("/api/applications")
    @reads
    def applications(
        request: Request,
        status: ApplicationStatus | None = None,
        q: str | None = Query(default=None, max_length=200),
        limit: int = Query(default=50, ge=1, le=100),
        offset: int = Query(default=0, ge=0),
    ):
        result = request.state.store.tracked_applications(
            request.state.user["id"], status, q, limit, offset
        )
        if request.state.automation:
            result["items"] = [for_automation(item) for item in result["items"]]
        return result

    @app.get("/api/applications/{job_key}")
    @reads
    def application(job_key: str, request: Request):
        result = request.state.store.tracked_application(job_key, request.state.user["id"])
        if not result:
            raise HTTPException(404, "Tracked application not found")
        return for_automation(result) if request.state.automation else result

    @app.put("/api/applications/{job_key}/status")
    @saves
    def edit_application_status(
        job_key: str, data: TrackingStatusUpdate, request: Request
    ):
        try:
            result = request.state.store.update_tracking_status(
                job_key, request.state.user["id"], data.status, data.version
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if not result:
            raise HTTPException(404, "Tracked application not found")
        return for_automation(result)

    @app.get("/api/automation-key")
    @reads
    def automation_key(request: Request):
        return {"key": request.state.store.automation_key(request.state.user["id"])}

    @app.post("/api/automation-key", status_code=201)
    @saves
    def create_automation_key(request: Request):
        store, user_id = request.state.store, request.state.user["id"]
        replaced = store.automation_key(user_id) is not None
        token = store.create_automation_key(user_id)
        track(request, "automation_key_replaced" if replaced else "automation_key_created")
        # The only time the key itself is ever shown.
        return JSONResponse(
            {"token": token},
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    @app.delete("/api/automation-key")
    @saves
    def revoke_automation_key(request: Request):
        revoked = request.state.store.revoke_automation_key(request.state.user["id"])
        if revoked:
            track(request, "automation_key_revoked")
        return {"ok": revoked}

    @app.post("/api/applications/{job_key}")
    @saves
    def track_application(job_key: str, data: TrackingCreate, request: Request):
        try:
            result = request.state.store.add_tracking(
                job_key,
                request.state.user["id"],
                data.applied_on.isoformat() if data.applied_on else None,
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if not result:
            raise HTTPException(404, "Opportunity not found")
        track(request, "tracking_added", activity.job_detail(request.state.store.db, job_key))
        return result

    @app.put("/api/applications/{job_key}")
    @saves
    def edit_application(job_key: str, data: TrackingUpdate, request: Request):
        try:
            result = request.state.store.update_tracking(
                job_key, request.state.user["id"], data
            )
        except ValueError as exc:
            raise HTTPException(409, str(exc)) from None
        if not result:
            raise HTTPException(404, "Tracked application not found")
        return result

    @app.delete("/api/applications/{job_key}")
    @saves
    def remove_application(job_key: str, request: Request):
        if not request.state.store.remove_tracking(job_key, request.state.user["id"]):
            raise HTTPException(404, "Tracked application not found")
        return {"ok": True}

    @app.post("/api/searches/preview")
    async def preview_search(config: SearchInput, request: Request):
        # Matching runs off the event loop so a large preview never delays scans or alerts.
        payloads = await in_reader(lambda store: store.recent_payloads(
            time.time() - 86400, config.sources, request.state.user["id"]
        ))
        result = await asyncio.to_thread(preview, payloads, config)
        return {**result, "hours": 24}

    @app.post("/api/searches", status_code=201)
    @saves
    def add_search(config: SearchInput, request: Request):
        store = request.state.store
        user_id = request.state.user["id"]
        if len(store.searches(user_id)) >= 30:
            raise HTTPException(400, "Maximum 30 saved searches")
        created = store.add_search(config, user_id)
        track(request, "search_created", activity.search_detail(config))
        return created

    @app.put("/api/searches/{search_id}")
    @saves
    def update_search(search_id: int, config: SearchInput, request: Request):
        result = request.state.store.update_search(search_id, config, request.state.user["id"])
        if not result:
            raise HTTPException(404, "Search not found")
        track(request, "search_updated", activity.search_detail(config))
        return result

    @app.put("/api/searches/{search_id}/telegram")
    @saves
    def set_search_alerts(search_id: int, body: SearchAlertsInput, request: Request):
        result = request.state.store.set_search_alerts(
            search_id, body.enabled, request.state.user["id"]
        )
        if not result:
            raise HTTPException(404, "Search not found")
        track(
            request,
            "search_alerts_on" if body.enabled else "search_alerts_off",
            {"name": result["name"]},
        )
        return result

    @app.get("/api/jobs/{job_key}/term-suggestions")
    @reads
    def term_suggestions(job_key: str, request: Request):
        result = request.state.store.term_suggestions(job_key, request.state.user["id"])
        if result is None:
            raise HTTPException(404, "Offer not found")
        return result

    @app.post("/api/searches/{search_id}/synonyms")
    @saves
    def add_synonyms(search_id: int, body: SynonymInput, request: Request):
        store = request.state.store
        try:
            result = store.add_synonyms(search_id, body.terms, request.state.user["id"])
        except ValidationError:
            raise HTTPException(400, "A search can have at most 30 terms of 80 characters")
        if not result:
            raise HTTPException(404, "Search not found")
        return result

    @app.delete("/api/searches/{search_id}")
    @saves
    def delete_search(search_id: int, request: Request):
        search = request.state.store.search(search_id, request.state.user["id"])
        if not request.state.store.delete_search(search_id, request.state.user["id"]):
            raise HTTPException(404, "Search not found")
        if search:
            track(request, "search_deleted", activity.search_detail(search))
        return {"ok": True}

    @app.post("/api/searches/{search_id}/check", status_code=202)
    @saves
    def check_search(search_id: int, request: Request):
        search = request.state.store.search(search_id, request.state.user["id"])
        if not search:
            raise HTTPException(404, "Search not found")
        if not search["enabled"]:
            raise HTTPException(400, "Resume the search before checking")
        request.state.store.request_check(search_id, request.state.user["id"])
        track(request, "search_checked", {"name": search["name"]})
        return {"ok": True, "detail": "Check queued; source cooldowns still apply"}

    @app.post("/api/telegram/test")
    async def telegram_test(request: Request):
        monitor = request.app.state.monitor
        user = await in_reader(lambda store: store.user(request.state.user["id"]))
        if not (user["telegram_token"] and user["telegram_chat_id"]):
            raise HTTPException(
                400, "Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID in .env, then restart"
            )
        if not monitor.telegram_client:
            raise HTTPException(503, "Notification worker is not running")
        user_id = request.state.user["id"]
        if time.time() < monitor.telegram_gate.get(user_id, 0):
            raise HTTPException(429, "Telegram is cooling down; try again shortly")
        monitor.telegram_gate[user_id] = time.time() + 2
        try:
            personal_bot = Telegram(
                SimpleNamespace(
                    telegram_token=user["telegram_token"],
                    telegram_chat_id=user["telegram_chat_id"],
                    telegram_configured=True,
                ),
                monitor.telegram_client,
            )
            await request.app.state.background.call(
                personal_bot.send,
                "<b>Job Watcher is connected.</b>\nNew job alerts will arrive here.",
            )
        except DeliveryError as exc:
            raise HTTPException(502, str(exc)) from None
        return {"ok": True}

    @app.post("/api/telegram/retry")
    @saves
    def retry_telegram(request: Request):
        request.state.store.retry_failed(request.state.user["id"])
        request.app.state.background.wake_delivery()
        return {"ok": True}

    if settings.mcp_public_url:
        remote_mcp = _mount_remote_mcp(app, settings)
    return app


def _mount_remote_mcp(app, settings):
    """Serve the Job Watcher MCP server at /mcp for remote AI agents (e.g. Claude).

    The MCP package (github.com/Mednj/mcp-integration-for-job-application) provides
    the tools, the OAuth 2.1 endpoints and the sign-in page. Sign-in checks credentials
    with this app's /api/auth/login, and tools read this app's REST API in-process as
    the signed-in user, so the MCP layer needs no access to the database or internals.
    Mounted last: every route defined above keeps priority.
    """
    from job_watcher_mcp.remote import build_remote_app

    from .connector import keep_off_the_loop

    sign_ins = str(Path(settings.database).parent / "mcp-auth.sqlite3")
    remote = build_remote_app(
        settings.mcp_public_url,
        sign_ins,
        transport_factory=lambda: httpx.ASGITransport(app=app),
        timezone=settings.timezone,
    )
    keep_off_the_loop(remote, sign_ins)
    app.mount("/", remote.app)
    logger.info("Remote MCP endpoint enabled at %s/mcp", settings.mcp_public_url)
    return remote


app = create_app()
