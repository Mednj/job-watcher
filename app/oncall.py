"""On-call paging: wake the administrator's phone when scanning stops.

Pages go to the ntfy app (free push notifications, https://ntfy.sh) on a private,
random topic, never to users' Telegram chats. Conditions:

- The scanner stopped: a source worker died, or no source at all was checked for
  `page_after_seconds` (10 min) while searches are enabled.
- A big-three source (LinkedIn, JobTeaser, HelloWork) had no successful check for
  10 min although it was tried (every try failed or was refused), or the health
  monitor reports it stalled.

A new incident pages at once (urgent priority), tries the known self-healing action,
and asks Claude once for a diagnosis, sent as a second message. While anything stays
down, one combined reminder is sent every `page_repeat_seconds` (1 h), and the same
problem never pages twice within that hour, even if it recovers in between. A recovery
sends a quiet message. Every step is also written to the Monitoring page's events.
"""

import asyncio
import json
import logging
import secrets
import time

import httpx

from app import diagnosis
from app.health import duration, monitored, source_name
from app.providers import UNAVAILABLE

logger = logging.getLogger(__name__)

BIG_THREE = ("linkedin", "jobteaser", "hellowork")
STATE_KEY = "oncall_incidents"
LAST_PAGED_KEY = "oncall_last_paged"
TOPIC_KEY = "ntfy_topic"
# ntfy.sh limits anonymous publishers; stay well below whatever the quota is.
DAILY_PUSH_LIMIT = 200
URGENT, HIGH, DEFAULT, LOW = 5, 4, 3, 2
# Claude's messages look like a teammate's, never like the app's urgent pages.
AGENT = "\U0001f916 Claude (on-call agent):"
AGENT_TAGS = ("claude-agent",)
STUCK_BROWSER = ("did not load search results in time", "jobteaser page failed")


class OnCall:
    def __init__(self, monitor):
        self.monitor = monitor
        self.started_at = time.time()
        self.client = None
        self.tasks = set()
        self.diagnose = diagnosis.diagnose

    @property
    def store(self):
        return self.monitor.store

    @property
    def settings(self):
        return self.monitor.settings

    # ---- configuration -------------------------------------------------------------

    def topic(self):
        """NTFY_TOPIC, or a random private topic created once and kept in the database."""
        if self.settings.ntfy_topic:
            return self.settings.ntfy_topic
        topic = self.store.get_state(TOPIC_KEY)
        if not topic:
            topic = "jobwatcher-" + secrets.token_urlsafe(18).replace("_", "").replace("-", "")
            self.store.set_state(TOPIC_KEY, topic)
        return topic

    def incidents(self):
        try:
            return json.loads(self.store.get_state(STATE_KEY, "{}") or "{}")
        except ValueError:
            return {}

    def save(self, incidents):
        self.store.set_state(STATE_KEY, json.dumps(incidents))

    def status(self, now=None):
        now = time.time() if now is None else now
        topic = self.topic()
        return {
            "paging": self.settings.paging,
            "ntfy_url": self.settings.ntfy_url,
            "topic": topic,
            "subscribe_url": f"{self.settings.ntfy_url}/{topic}",
            "page_after_minutes": round(self.settings.page_after_seconds / 60),
            "repeat_minutes": round(self.settings.page_repeat_seconds / 60),
            "self_heal": self.settings.self_heal,
            "heartbeat": bool(self.settings.heartbeat_url),
            "pushes_today": self._pushes_today(now),
            "open": [
                {"key": key, **{k: v for k, v in value.items() if k != "diagnosis"}}
                for key, value in sorted(self.incidents().items())
            ],
            "diagnosis": diagnosis.status(self.store, self.settings, now),
        }

    # ---- delivery ------------------------------------------------------------------

    def _pushes_today(self, now):
        day = int(now // 86400)
        return int(self.store.get_state(f"ntfy_pushes:{day}", "0") or 0)

    async def push(self, title, message, priority=DEFAULT, tags=(), now=None):
        """Publish one ntfy message. Never raises; returns True when ntfy accepted it."""
        now = time.time() if now is None else now
        if not self.settings.paging:
            return False
        day_key = f"ntfy_pushes:{int(now // 86400)}"
        sent = int(self.store.get_state(day_key, "0") or 0)
        if sent >= DAILY_PUSH_LIMIT and priority < URGENT:
            logger.warning("ntfy daily limit reached; skipped a non-urgent push")
            return False
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=15)
        payload = {
            "topic": self.topic(),
            "title": title[:200],
            "message": message[:3500],
            "priority": priority,
            "tags": list(tags),
        }
        if self.monitor.settings.public_origin:
            payload["click"] = self.monitor.settings.public_origin
        try:
            response = await self.client.post(self.settings.ntfy_url + "/", json=payload)
            ok = response.status_code < 300
        except httpx.HTTPError:
            ok = False
        if ok:
            self.store.set_state(day_key, sent + 1)
        else:
            logger.error("ntfy push failed")
        return ok

    async def close(self):
        for task in list(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.client:
            await self.client.aclose()
            self.client = None

    # ---- detection -----------------------------------------------------------------

    def watched(self):
        sources = set()
        for user in self.store.users():
            if user["active"]:
                sources.update(
                    source for source in monitored(self.store, user["id"])
                    if source not in UNAVAILABLE
                )
        return sources

    def page_after(self, source=None):
        """How long without a successful check before paging.

        The LinkedIn feed runs one round every 3600 / LINKEDIN_HOURLY_BUDGET seconds
        (an hour): it pages after two missed rounds, not after one refused request.
        """
        limit = self.settings.page_after_seconds
        settings = self.settings
        if source == "linkedin" and getattr(settings, "linkedin_merge", False):
            limit = max(limit, 2 * 3600 / max(1, settings.linkedin_budget))
        return limit

    def problems(self, now):
        """Current page-worthy problems, keyed `scanner` or `source:<name>`."""
        limit = self.settings.page_after_seconds
        watched = self.watched()
        found = {}
        db = self.store.db

        dead = sorted(
            source for source, task in getattr(self.monitor, "source_tasks", {}).items()
            if task.done()
        ) if self.monitor.running else []
        last_any = db.execute("SELECT MAX(at) FROM source_checks").fetchone()[0] or 0
        idle = now - max(last_any, self.started_at)
        if dead:
            found["scanner"] = {
                "title": "Scanner stopped: source workers died",
                "error": "dead workers: " + ", ".join(source_name(s) for s in dead[:10]),
                "dead": dead,
                "since": now,
            }
        elif watched and idle >= limit:
            found["scanner"] = {
                "title": "Scanner stopped: no board checked",
                "error": f"no check of any board for {duration(idle)}",
                "dead": [],
                "since": now - idle,
            }

        health = self.store.open_incidents()
        incidents = self.incidents()
        for source in BIG_THREE:
            if source not in watched:
                continue
            limit = self.page_after(source)
            last_ok = db.execute(
                # Newest first: stops at the first success instead of reading the week.
                "SELECT at FROM source_checks WHERE source=? AND outcome='ok' "
                "ORDER BY at DESC LIMIT 1", (source,)
            ).fetchone()
            last_ok = last_ok[0] if last_ok else 0
            # A restart gives a source a fresh start, but it does not repair one that was
            # already down: only a successful check ends an open incident.
            known = incidents.get(f"source:{source}")
            if known and last_ok <= known["since"]:
                since = known["since"]
            else:
                since = max(last_ok, self.started_at)
            if now - since < limit:
                continue
            failed = db.execute(
                "SELECT at,outcome,status_code,error FROM source_checks WHERE source=? AND at>? "
                "ORDER BY at DESC LIMIT 1",
                (source, since),
            ).fetchone()
            if failed is None and source not in health and not known:
                continue  # Not tried: idle by schedule, not down.
            if failed is not None:
                error = (
                    (f"HTTP {failed[2]} " if failed[2] else "")
                    + f"{failed[1]}: {failed[3] or 'no detail'}"
                )[:300]
            elif source in health:
                error = f"checks {health[source]['kind']} without an error"
            else:
                error = known["error"]
            found[f"source:{source}"] = {
                "source": source,
                "title": f"{source_name(source)}: no successful scan",
                "error": error,
                "health": health.get(source, {}).get("kind"),
                "last_ok": last_ok or None,
                "since": since,
            }
        return found

    # ---- self-healing --------------------------------------------------------------

    async def heal(self, key, problem):
        """Known, safe fixes only. Returns a description, or '' when nothing applies."""
        if not self.settings.self_heal:
            return ""
        actions = []
        if key == "scanner":
            sources = problem.get("dead") or list(getattr(self.monitor, "source_tasks", {}))
            restarted = [s for s in sources if self.monitor.restart_source_worker(s)]
            if restarted:
                actions.append(f"restarted {len(restarted)} source workers")
        else:
            source = problem["source"]
            error = (problem.get("error") or "").casefold()
            if problem.get("health") == "stalled":
                if self.monitor.restart_source_worker(source):
                    actions.append(f"restarted the {source_name(source)} worker")
            if source == "jobteaser" and any(text in error for text in STUCK_BROWSER):
                from app.jobteaser_browser import restart_browser

                actions.append(await restart_browser())
                # Retry soon instead of waiting out the 5 minute backoff.
                self.store.retry_source_soon(source)
        return "; ".join(action for action in actions if action)

    # ---- main loop step ------------------------------------------------------------

    def last_paged(self):
        try:
            return json.loads(self.store.get_state(LAST_PAGED_KEY, "{}") or "{}")
        except ValueError:
            return {}

    async def tick(self, now=None):
        """Called every minute by the health loop.

        Each problem pages at most once per `page_repeat_seconds` (1 h), counting pages
        from earlier incidents of the same problem, so a flapping source cannot ring
        the phone again and again. A problem still open after that gets one combined
        "Still down" reminder. Claude's diagnosis follows the first page actually sent.
        """
        now = time.time() if now is None else now
        if not self.settings.paging:
            return
        quiet = self.settings.page_repeat_seconds
        problems = self.problems(now)
        incidents = self.incidents()
        paged = self.last_paged()

        for key, problem in sorted(problems.items()):
            if key in incidents:
                incidents[key]["error"] = problem["error"]
                continue
            healed = ""
            try:
                healed = await self.heal(key, problem)
            except Exception:  # noqa: BLE001
                logger.error("Self-healing failed; incident=%s", key)
                healed = "self-healing failed with an unexpected error"
            silent = now - paged.get(key, 0) < quiet
            incident = {
                "title": problem["title"],
                "source": problem.get("source"),
                "since": problem["since"],
                "error": problem["error"],
                "opened_at": now,
                # A silent incident pages once the hour since the last page is over.
                "last_page": paged.get(key, now) if silent else now,
                "pages": 0 if silent else 1,
                "healed": healed,
                "diagnosed": not silent,
            }
            incidents[key] = incident
            detail = (
                f"{problem['error']}. Down for {duration(now - problem['since'])}."
                + (f" Self-healing: {healed}." if healed else "")
            )
            await self.monitor.health.publish({
                "kind": "page_opened", "severity": "critical", "source": problem.get("source"),
                "title": ("Not paged (paged less than an hour ago): " if silent else "Paged: ")
                + problem["title"],
                "detail": detail,
                "data": {"key": key, "silent": silent},
            })
            if not silent:
                paged[key] = now
                await self.push(problem["title"], detail, URGENT, ("rotating_light",), now)
                self._start_diagnosis(key, dict(incident))

        due = [
            (key, incident) for key, incident in incidents.items()
            if key in problems and incident["opened_at"] != now
            and now - incident["last_page"] >= quiet
        ]
        if due:
            lines = [
                f"{incident['title']} for {duration(now - incident['since'])}: "
                f"{incident['error'][:150]}"
                for _, incident in sorted(due)
            ]
            title = (
                f"Still down: {due[0][1]['title']}" if len(due) == 1
                else f"Still down: {len(due)} problems"
            )
            await self.push(title, "\n".join(lines), URGENT, ("rotating_light",), now)
            for key, incident in due:
                incident["last_page"] = now
                incident["pages"] += 1
                paged[key] = now
                if not incident.get("diagnosed", True):
                    incident["diagnosed"] = True
                    self._start_diagnosis(key, dict(incident))

        for key in [key for key in incidents if key not in problems]:
            incident = incidents.pop(key)
            detail = f"Working again after {duration(now - incident['since'])}."
            await self.monitor.health.publish({
                "kind": "page_resolved", "severity": "ok", "source": incident.get("source"),
                "title": f"Resolved: {incident['title']}", "detail": detail,
                "data": {"key": key, "pages": incident["pages"]},
            })
            if incident["pages"]:
                # Only a problem that rang the phone gets a (quiet) all-clear.
                await self.push(
                    f"Back to normal: {incident['title'].split(':')[0]}", detail, LOW,
                    ("white_check_mark",), now,
                )
        self.save(incidents)
        self.store.set_state(LAST_PAGED_KEY, json.dumps(
            {key: at for key, at in paged.items() if now - at < 86400}
        ))

        if not problems and self.settings.heartbeat_url:
            await self.heartbeat()

    async def heartbeat(self):
        if self.client is None:
            self.client = httpx.AsyncClient(timeout=15)
        try:
            await self.client.get(self.settings.heartbeat_url)
        except httpx.HTTPError:
            logger.warning("Heartbeat ping failed")

    def _start_diagnosis(self, key, incident):
        if not diagnosis.switched_on(self.store, self.settings):
            return  # Turned off: nothing is sent to the Claude API.
        task = asyncio.create_task(self._diagnosis(key, incident))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _diagnosis(self, key, incident):
        try:
            text, reason = await self.diagnose(self.store, self.monitor, incident)
        except Exception:  # noqa: BLE001
            logger.error("Diagnosis failed; incident=%s", key)
            text, reason = None, "unexpected error while asking Claude"
        subject = source_name(incident["source"]) if incident.get("source") else "scanner"
        title = f"{AGENT} {subject} alert"
        if text:
            name = self.greeting_name()
            message = f"Hi{' ' + name if name else ''}, I looked into the {subject} alert.\n{text}"
            await self.monitor.health.publish({
                "kind": "diagnosis", "severity": "info", "source": incident.get("source"),
                "title": title, "detail": message,
                "data": {"key": key, "model": self.settings.diagnosis_model},
            })
            await self.push(title, message, DEFAULT, AGENT_TAGS)
            return
        if (
            reason and diagnosis.key_present()
            and diagnosis.switched_on(self.store, self.settings)
        ):
            # Only worth telling when a diagnosis was expected.
            message = f"I couldn't look into the {subject} alert this time: {reason}."
            await self.monitor.health.publish({
                "kind": "diagnosis_unavailable", "severity": "info",
                "source": incident.get("source"),
                "title": title, "detail": message,
                "data": {"key": key},
            })
            await self.push(title, message, LOW, AGENT_TAGS)

    def greeting_name(self):
        """ONCALL_NAME, else the first administrator's user name unless it is "admin"."""
        if self.settings.oncall_name:
            return self.settings.oncall_name
        for user in self.store.users():
            if user.get("role") == "admin" and user["active"]:
                name = str(user.get("username") or "")
                if name and name.casefold() != "admin" and "@" not in name:
                    return name[:40].title()
                return ""
        return ""

    async def test_page(self):
        return await self.push(
            "Test page from Job Watcher",
            "If your phone rang, paging works. Real pages arrive like this one.",
            URGENT, ("bell",),
        )
