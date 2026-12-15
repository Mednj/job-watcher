"""Service health monitoring: no silent failures and no silent stalls.

One event is recorded when a monitored source has failed, or has not been checked,
for longer than the configured threshold, one when it recovers, and a daily summary.
Events go to the monitoring stream for administrators, never to users' Telegram
chats, which receive job offers only. Incident state is stored, so a restart neither
repeats an event nor forgets a recovery.
"""

import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.employer_catalog import EMPLOYERS
from app.providers import UNAVAILABLE

NAMES = {
    "linkedin": "LinkedIn",
    "hellowork": "HelloWork",
    "wttj": "Welcome to the Jungle",
    "francetravail": "France Travail",
    "jobteaser": "JobTeaser",
    "polytech": "Career Polytech",
    "quirecrute": "QuiRecrute",
    "apec": "APEC",
    "glassdoor": "Glassdoor",
    "indeed": "Indeed",
    "monster": "Monster",
    **{key: value["name"] for key, value in EMPLOYERS.items()},
}


logger = logging.getLogger(__name__)


def source_name(source):
    return NAMES.get(source, source.title())


def duration(seconds):
    minutes = max(1, round(seconds / 60))
    if minutes < 60:
        return f"{minutes} min"
    hours, minutes = divmod(minutes, 60)
    return f"{hours} h {minutes:02d}" if minutes else f"{hours} h"


def monitored(store, user_id):
    """Enabled search/source rows of one account, grouped by source."""
    grouped = {}
    for search in store.searches(user_id):
        if not search["enabled"]:
            continue
        for status in search["source_statuses"]:
            grouped.setdefault(status["source"], []).append({**status, "name": search["name"]})
    return grouped


def source_issues(store, monitor, user_id, now, threshold, started_at):
    """Sources of one account that have failed or stalled for at least `threshold` seconds."""
    issues = {}
    for source, rows in monitored(store, user_id).items():
        if source in UNAVAILABLE:
            continue  # Known unavailable integrations are shown in the daily report only.
        failing = [row for row in rows if row["failures"] and row.get("failing_since")]
        if failing:
            since = min(row["failing_since"] for row in failing)
            if now - since >= threshold:
                latest = max(failing, key=lambda row: row["last_check"] or 0)
                issues[source] = {
                    "kind": "failing",
                    "since": since,
                    "searches": len(failing),
                    "total": len(rows),
                    "error": latest["error"] or "Unknown error",
                    "next_check": min(row["next_check"] for row in failing),
                }
                continue
        # A stall is a check that is overdue although nothing reported an error, e.g. a
        # stuck worker. Pacing and cooldowns are expected waits, not stalls. A busy
        # source legitimately queues searches, so allow two full rounds of its gap.
        pacing = monitor.source_status(source)
        healthy = [row for row in rows if not row["failures"]]
        # The LinkedIn feed serves every search with one request per round.
        rounds = (
            1
            if source == "linkedin" and monitor.settings.linkedin_merge
            else len(store.searches_for_source(source))
        )
        allowed = max(threshold, 2 * pacing["gap_seconds"] * rounds)
        due = [
            max(row["next_check"], pacing["next_request"], started_at) for row in healthy
        ]
        if due and now - min(due) >= allowed:
            last_success = max((row["last_success"] or 0 for row in healthy), default=0)
            issues[source] = {
                "kind": "stalled",
                "since": min(due),
                "searches": len(healthy),
                "total": len(rows),
                "last_success": last_success or None,
            }
    return issues


def failure_event(source, issue, now):
    name = source_name(source)
    scope = (
        "all searches" if issue["searches"] == issue["total"]
        else f"{issue['searches']} of {issue['total']} searches"
    )
    if issue["kind"] == "failing":
        retry = max(0, issue["next_check"] - now)
        return {
            "kind": "source_failing",
            "severity": "critical",
            "source": source,
            "title": f"{name} checks are failing",
            "detail": (
                f"No successful check for {duration(now - issue['since'])} ({scope}). "
                f"Last error: {str(issue['error'])[:300]}. "
                f"Next retry in {duration(retry) if retry >= 60 else 'under a minute'}."
            ),
            "data": {"since": issue["since"], "searches": issue["searches"]},
        }
    return {
        "kind": "source_stalled",
        "severity": "critical",
        "source": source,
        "title": f"{name} checks have stalled",
        "detail": (
            f"Checks are {duration(now - issue['since'])} overdue ({scope}) without any "
            "error being reported. The watcher may need a restart."
        ),
        "data": {"since": issue["since"], "searches": issue["searches"]},
    }


def recovery_event(source, incident, now):
    return {
        "kind": "source_recovered",
        "severity": "ok",
        "source": source,
        "title": f"{source_name(source)} has recovered",
        "detail": f"Checks are working again after {duration(now - incident['since'])}.",
        "data": {"since": incident["since"], "duration": now - incident["since"]},
    }


def system_issues(store, monitor, now, threshold, started_at):
    """Source problems across every active account, merged per source."""
    merged, watched = {}, set()
    for user in store.users():
        if not user["active"]:
            continue
        watched.update(
            source for source in monitored(store, user["id"]) if source not in UNAVAILABLE
        )
        for source, issue in source_issues(
            store, monitor, user["id"], now, threshold, started_at
        ).items():
            current = merged.get(source)
            if current is None:
                merged[source] = dict(issue)
                continue
            if issue["kind"] == "failing" and current["kind"] != "failing":
                merged[source] = {**issue, "searches": issue["searches"] + current["searches"],
                                  "total": issue["total"] + current["total"]}
                continue
            if issue["kind"] == current["kind"]:
                current["since"] = min(current["since"], issue["since"])
                current["searches"] += issue["searches"]
                current["total"] += issue["total"]
    return merged, watched


def daily_event(store, monitor, now, threshold, started_at):
    issues, watched = system_issues(store, monitor, now, threshold, started_at)
    found = sent = 0
    for user in store.users():
        if user["active"]:
            activity = store.activity_since(user["id"], now - 86400)
            found += activity["found"]
            sent += activity["sent"]
    if issues:
        problems = ", ".join(
            f"{source_name(source)} ({'failing' if issue['kind'] == 'failing' else 'stalled'} "
            f"for {duration(now - issue['since'])})"
            for source, issue in sorted(issues.items())
        )
        title = f"Daily check: {len(issues)} of {len(watched)} sources need attention"
        detail = f"Needs attention: {problems}. "
    else:
        title = f"Daily check: all {len(watched)} sources OK"
        detail = ""
    detail += f"Last 24 h across all accounts: {found} new offers found, {sent} alerts sent."
    return {
        "kind": "daily_summary",
        "severity": "warning" if issues else "info",
        "source": None,
        "title": title,
        "detail": detail,
        "data": {"found": found, "sent": sent, "sources": len(watched), "issues": len(issues)},
    }


def local_now(timezone, now):
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return datetime.fromtimestamp(now, zone)


class HealthReporter:
    """Writes service health to the monitoring event stream, never to users' chats.

    Users' Telegram chats receive job offers only. Failures, stalls, recoveries and a
    daily summary are appended to `monitor_events` (shown on the admin Monitoring page
    and readable with a cursor from /api/monitoring/events). Extra consumers, such as
    a future admin-only Telegram bot, can be added to `sinks`.
    """

    def __init__(self, monitor):
        self.monitor = monitor
        self.started_at = time.time()
        self.sinks = []

    @property
    def store(self):
        return self.monitor.store

    @property
    def settings(self):
        return self.monitor.settings

    async def publish(self, event):
        event = {**event, "id": self.store.append_event(event), "created_at": time.time()}
        for sink in self.sinks:
            try:
                await sink(event)
            except Exception:
                logger.error("Monitoring sink failed; event id=%s", event["id"])
        return event

    async def check(self, now=None):
        """Record due failure, recovery and daily events. Returns the events published."""
        now = time.time() if now is None else now
        published = []
        threshold = self.settings.failure_alert_seconds
        issues, watched = system_issues(
            self.store, self.monitor, now, threshold, self.started_at
        )
        incidents = self.store.open_incidents()
        for source, issue in sorted(issues.items()):
            if source in incidents:
                continue
            published.append(await self.publish(failure_event(source, issue, now)))
            self.store.open_incident(source, issue["kind"], issue["since"])
        for source, incident in incidents.items():
            if source in issues:
                continue
            if source in watched:
                published.append(await self.publish(recovery_event(source, incident, now)))
            self.store.close_incident(source)
        local = local_now(self.settings.timezone, now)
        if (
            watched
            and local.hour >= self.settings.daily_report_hour
            and self.store.get_state("daily_summary") != local.date().isoformat()
        ):
            published.append(
                await self.publish(
                    daily_event(self.store, self.monitor, now, threshold, self.started_at)
                )
            )
            self.store.set_state("daily_summary", local.date().isoformat())
        return published
