"""Time series behind the graphs of the Monitoring and User activity pages.

Everything here only reads, on a connection of its own, so that a wide window is
aggregated in a worker thread and never holds up the scanner or the other pages.
"""

import json
import math
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timedelta

from app.activity import DAY, _zone, local_day
from app.checklog import OUTCOMES

# Window in hours: (bucket in seconds, read from the hourly totals). The wide windows
# use the totals because the detail can hold more than a million rows.
WINDOWS = {
    1: (60, False),
    6: (5 * 60, False),
    24: (20 * 60, False),
    96: (3600, True),
    168: (2 * 3600, True),
}
ACTIVITY_DAYS = (7, 30, 90)
# An open tab asks for news every few seconds and is counted once a minute.
ONLINE_SECONDS = 150

FEATURES = {
    "Opening offers": ("opened",),
    "Searching the feed": ("feed_query",),
    "Managing searches": (
        "search_created", "search_updated", "search_deleted", "search_alerts_on",
        "search_alerts_off",
    ),
    "Asking for a check now": ("search_checked",),
    "Marking as applied": ("applied", "unapplied"),
    "Tracking applications": ("tracking_added",),
    "Companies and recruiters": ("priority_added", "recruiter_blocked"),
    "Telegram set-up": ("telegram_connected", "telegram_removed"),
}


def connect(path):
    """A read-only connection for one report."""
    db = sqlite3.connect(path, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA query_only=ON")
    return closing(db)


# "GROUP BY +source" below: the "+" makes SQLite find the window by time. Without it, it
# reads every check of the week in source order, even for a one-hour graph.
def _totals(db, hourly, since, until):
    """Checks, refusals, new offers and time spent per source between two moments."""
    if hourly:
        rows = db.execute(
            "SELECT source,sum(ok+rate_limited+blocked+error) AS checks,sum(ok) AS ok,"
            "sum(new) AS new,sum(duration_ms) AS duration,"
            "sum(ok+rate_limited+blocked+error) AS timed "
            "FROM source_check_hours WHERE hour>=? AND hour<? GROUP BY source",
            (int(since // 3600), int(until // 3600)),
        )
    else:
        rows = db.execute(
            "SELECT source,count(*) AS checks,sum(outcome='ok') AS ok,sum(new) AS new,"
            "sum(duration_ms) AS duration,count(duration_ms) AS timed "
            "FROM source_checks WHERE at>=? AND at<? GROUP BY +source",
            (since, until),
        )
    return {
        row["source"]: {
            "checks": row["checks"],
            "refused": row["checks"] - row["ok"],
            "new": row["new"] or 0,
            "timed": row["timed"],
            "duration_ms": round(row["duration"] or 0),
        }
        for row in rows
    }


def checks_timeline(db, hours=24, now=None):
    """What every source did in each slice of the window, plus the window before it."""
    now = time.time() if now is None else now
    size, hourly = WINDOWS[hours]
    count = hours * 3600 // size
    # Slices sit on round clock times; the last one is still filling up.
    until = (math.floor(now / size) + 1) * size
    since = until - count * size
    if hourly:
        rows = db.execute(
            "SELECT source,(hour*3600-?)/? AS slot,sum(ok) AS ok,"
            "sum(rate_limited) AS rate_limited,sum(blocked) AS blocked,sum(error) AS error,"
            "sum(new) AS new,sum(duration_ms) AS duration,"
            "sum(ok+rate_limited+blocked+error) AS timed "
            "FROM source_check_hours WHERE hour>=? GROUP BY source,slot",
            (since, size, since // 3600),
        )
    else:
        rows = db.execute(
            "SELECT source,CAST((at-?)/? AS INTEGER) AS slot,sum(outcome='ok') AS ok,"
            "sum(outcome='rate_limited') AS rate_limited,sum(outcome='blocked') AS blocked,"
            "sum(outcome='error') AS error,sum(new) AS new,sum(duration_ms) AS duration,"
            "count(duration_ms) AS timed "
            "FROM source_checks WHERE at>=? GROUP BY +source,slot",
            (since, size, since),
        )
    sources = {}
    for row in rows:
        if not 0 <= row["slot"] < count:
            continue
        series = sources.setdefault(
            row["source"],
            {key: [0] * count for key in (*OUTCOMES, "new", "timed", "duration_ms")},
        )
        for key in (*OUTCOMES, "new", "timed"):
            series[key][row["slot"]] = row[key] or 0
        series["duration_ms"][row["slot"]] = round(row["duration"] or 0)
    result = []
    for source, series in sources.items():
        last = db.execute(
            "SELECT at,outcome,new FROM source_checks WHERE source=? ORDER BY at DESC LIMIT 1",
            (source,),
        ).fetchone()
        result.append({"source": source, "last": dict(last) if last else None, **series})
    result.sort(key=lambda item: item["source"])
    # The unfinished slice is compared with an equally unfinished one. Hourly totals
    # cannot be cut mid-hour, so there both sides cover whole slices.
    end = until if hourly else now
    span = hours * 3600
    return {
        "generated_at": now,
        "hours": hours,
        "since": since,
        "size": size,
        "count": count,
        "sources": result,
        "previous": _totals(db, hourly, since - span, end - span),
    }


def checks_log(db, source=None, since=None, until=None, limit=40):
    """The newest individual checks, of one source or all, inside a slice or up to now."""
    where, params = ["1"], []
    for clause, value in (("source=?", source), ("at>=?", since), ("at<?", until)):
        if value is not None:
            where.append(clause)
            params.append(value)
    clause = " AND ".join(where)
    rows = db.execute(
        "SELECT id,at,source,page,outcome,status_code,duration_ms,fetched,new,error "
        f"FROM source_checks WHERE {clause} ORDER BY at DESC,id DESC LIMIT ?",
        (*params, limit),
    )
    checks = [dict(row) for row in rows]
    total = len(checks)
    if since is not None and total == limit:
        total = db.execute(
            f"SELECT count(*) FROM source_checks WHERE {clause}", params
        ).fetchone()[0]
    return {"checks": checks, "total": total}


def activity_report(db, days=30, now=None, timezone="Europe/Paris"):
    """How all accounts together use the site: per day, per hour of the week, per feature."""
    now = time.time() if now is None else now
    zone = _zone(timezone)
    today = datetime.fromtimestamp(now, zone).date()
    first = today - timedelta(days=days - 1)
    since = datetime(first.year, first.month, first.day, tzinfo=zone).timestamp()
    series = {
        (first + timedelta(days=offset)).isoformat(): {
            "active": 0, "minutes": 0, "logins": 0, "opened": 0, "applied": 0,
        }
        for offset in range(days)
    }
    for row in db.execute(
        "SELECT day,count(DISTINCT user_id) AS users,sum(minutes) AS minutes "
        "FROM user_presence WHERE day>=? GROUP BY day",
        (first.isoformat(),),
    ):
        if row["day"] in series:
            series[row["day"]].update(active=row["users"], minutes=row["minutes"])
    names = {kind: name for name, kinds in FEATURES.items() for kind in kinds}
    features = dict.fromkeys(FEATURES, 0)
    week = [[0] * 24 for _ in range(7)]
    columns = {"login": "logins", "opened": "opened", "applied": "applied"}
    for row in db.execute(
        "SELECT kind,created_at FROM user_activity WHERE created_at>=?", (since,)
    ):
        moment = datetime.fromtimestamp(row["created_at"], zone)
        week[moment.weekday()][moment.hour] += 1
        if row["kind"] in names:
            features[names[row["kind"]]] += 1
        day = moment.date().isoformat()
        if row["kind"] in columns and day in series:
            series[day][columns[row["kind"]]] += 1
    features["AI assistant requests"] = db.execute(
        "SELECT sum(calls) FROM mcp_usage WHERE day>=?", (first.isoformat(),)
    ).fetchone()[0] or 0
    funnel = db.execute(
        "SELECT count(*) AS sent,sum(opened_at IS NOT NULL) AS opened,sum(applied=1) AS applied "
        "FROM user_job_state WHERE sent_at>=?",
        (since,),
    ).fetchone()
    online = db.execute(
        "SELECT users.id,users.username FROM user_presence JOIN users "
        "ON users.id=user_presence.user_id WHERE day>=? AND last_at>=? "
        "GROUP BY users.id ORDER BY max(last_at) DESC",
        (local_day(now - DAY, timezone), now - ONLINE_SECONDS),
    )
    return {
        "generated_at": now,
        "days": [{"day": day, **values} for day, values in series.items()],
        "week": week,
        "features": sorted(
            ({"name": name, "count": count} for name, count in features.items() if count),
            key=lambda item: -item["count"],
        ),
        "funnel": {key: funnel[key] or 0 for key in ("sent", "opened", "applied")},
        "online": [dict(row) for row in online],
    }


def activity_feed(db, limit=30):
    """The latest actions of every account, newest first."""
    return [
        {**dict(row), "detail": json.loads(row["detail"])}
        for row in db.execute(
            "SELECT event.id,event.created_at,event.kind,event.detail,users.username "
            "FROM user_activity event JOIN users ON users.id=event.user_id "
            "ORDER BY event.id DESC LIMIT ?",
            (limit,),
        )
    ]
