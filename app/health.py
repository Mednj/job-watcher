"""Telegram health alerts: no silent failures and no silent stalls.

Each account gets one alert when a source it monitors has failed, or has not been
checked, for longer than the configured threshold, one message when it recovers,
and a short daily status report. Alert state is stored, so a restart neither
repeats an alert nor forgets to announce a recovery.
"""

import html
import time
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.employer_catalog import EMPLOYERS
from app.providers import RESTRICTED

# Integrations that cannot work today and fail by design. JobTeaser is listed in
# RESTRICTED for public search but is monitored through its dedicated browser.
UNAVAILABLE = set(RESTRICTED) - {"jobteaser"}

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
        allowed = max(threshold, 2 * pacing["gap_seconds"] * len(store.searches_for_source(source)))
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


def failure_message(source, issue, now):
    name = html.escape(source_name(source))
    scope = (
        "all searches" if issue["searches"] == issue["total"]
        else f"{issue['searches']} of {issue['total']} searches"
    )
    if issue["kind"] == "failing":
        retry = max(0, issue["next_check"] - now)
        return (
            f"⚠️ <b>{name} checks are failing</b>\n\n"
            f"No successful check for {duration(now - issue['since'])} ({scope}).\n"
            f"Last error: {html.escape(str(issue['error'])[:300])}\n"
            f"Next retry in {duration(retry) if retry >= 60 else 'under a minute'}. "
            "New offers from this source may be missed until it recovers."
        )
    return (
        f"⚠️ <b>{name} checks have stalled</b>\n\n"
        f"Checks are {duration(now - issue['since'])} overdue ({scope}) without any error "
        "being reported. The watcher may need a restart."
    )


def recovery_message(source, alert, now):
    return (
        f"✅ <b>{html.escape(source_name(source))} has recovered</b>\n\n"
        f"Checks are working again after {duration(now - alert['since'])}. "
        "Pages published during the outage are read again where the source allows it."
    )


def daily_message(store, monitor, user_id, now, threshold, started_at):
    grouped = monitored(store, user_id)
    active = [source for source in grouped if source not in UNAVAILABLE]
    unavailable = [source for source in grouped if source in UNAVAILABLE]
    issues = source_issues(store, monitor, user_id, now, threshold, started_at)
    activity = store.activity_since(user_id, now - 86400)
    lines = []
    if issues:
        lines.append(
            f"🟠 <b>Daily check: {len(issues)} of {len(active)} sources need attention</b>\n"
        )
        for source, issue in sorted(issues.items()):
            state = "failing" if issue["kind"] == "failing" else "stalled"
            lines.append(
                f"• {html.escape(source_name(source))}: {state} for "
                f"{duration(now - issue['since'])}"
            )
        lines.append("")
    else:
        lines.append(f"🟢 <b>Daily check: all {len(active)} sources OK</b>\n")
    lines.append(
        f"Last 24 h: {activity['found']} new offers found, {activity['sent']} alerts sent."
    )
    if active:
        lines.append("Watching: " + html.escape(", ".join(sorted(map(source_name, active)))))
    if unavailable:
        lines.append(
            "Not monitorable right now: "
            + html.escape(", ".join(sorted(map(source_name, unavailable))))
        )
    return "\n".join(lines)


def local_now(timezone, now):
    try:
        zone = ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        zone = ZoneInfo("UTC")
    return datetime.fromtimestamp(now, zone)


class HealthReporter:
    def __init__(self, monitor):
        self.monitor = monitor
        self.started_at = time.time()

    @property
    def store(self):
        return self.monitor.store

    @property
    def settings(self):
        return self.monitor.settings

    def recipients(self):
        return [
            user["id"]
            for user in self.store.users()
            if user["active"] and self.store.telegram_settings(user["id"])["configured"]
        ]

    async def check(self, now=None):
        """Send due failure, recovery and daily messages. Returns the messages sent."""
        now = time.time() if now is None else now
        sent = []
        threshold = self.settings.failure_alert_seconds
        for user_id in self.recipients():
            issues = source_issues(
                self.store, self.monitor, user_id, now, threshold, self.started_at
            )
            alerts = self.store.health_alerts(user_id)
            watched = monitored(self.store, user_id)
            for source, issue in issues.items():
                if source in alerts:
                    continue
                if await self.monitor.send_to_user(user_id, failure_message(source, issue, now)):
                    self.store.save_health_alert(user_id, source, issue["kind"], issue["since"])
                    sent.append((user_id, "failure", source))
            for source, alert in alerts.items():
                if source in issues:
                    continue
                if source not in watched:
                    self.store.clear_health_alert(user_id, source)
                    continue
                if await self.monitor.send_to_user(user_id, recovery_message(source, alert, now)):
                    self.store.clear_health_alert(user_id, source)
                    sent.append((user_id, "recovery", source))
            local = local_now(self.settings.timezone, now)
            key = f"daily_report:{user_id}"
            if (
                watched
                and local.hour >= self.settings.daily_report_hour
                and self.store.get_state(key) != local.date().isoformat()
            ):
                message = daily_message(
                    self.store, self.monitor, user_id, now, threshold, self.started_at
                )
                if await self.monitor.send_to_user(user_id, message):
                    self.store.set_state(key, local.date().isoformat())
                    sent.append((user_id, "daily", None))
        return sent
