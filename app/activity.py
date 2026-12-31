"""Per-account usage tracking for the administrator activity page.

Records sign-ins, search changes, feed searches and offer clicks, plus a per-day
presence counter (roughly one tick per active minute). Counts of opened, applied
and tracked offers come from the existing per-user tables, so they include
history from before this module existed; sign-ins and presence start when it
is deployed. Nothing here is ever sent to Telegram.
"""

import json
import statistics
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

RETENTION_SECONDS = 180 * 86400
# A feed search typed within this window replaces the previous one when it extends
# or shortens it, so typing "data eng" then "data engineer" is logged once.
QUERY_MERGE_SECONDS = 90
DAY = 86400

SCHEMA = """
CREATE TABLE IF NOT EXISTS user_activity (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at REAL NOT NULL, kind TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '{}'
);
CREATE INDEX IF NOT EXISTS user_activity_user ON user_activity(user_id, id);
CREATE INDEX IF NOT EXISTS user_activity_time ON user_activity(created_at);
CREATE TABLE IF NOT EXISTS mcp_usage (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL, endpoint TEXT NOT NULL, calls INTEGER NOT NULL DEFAULT 0,
    first_at REAL NOT NULL, last_at REAL NOT NULL, PRIMARY KEY(user_id, day, endpoint)
);
CREATE TABLE IF NOT EXISTS automation_usage (
    user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
    first_at REAL NOT NULL, last_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS user_presence (
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    day TEXT NOT NULL, minutes INTEGER NOT NULL DEFAULT 0,
    first_at REAL NOT NULL, last_at REAL NOT NULL, PRIMARY KEY(user_id, day)
);
"""


def ensure_schema(db):
    db.executescript(SCHEMA)


def _zone(timezone):
    try:
        return ZoneInfo(timezone)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def local_day(now, timezone):
    return datetime.fromtimestamp(now, _zone(timezone)).date().isoformat()


def device_label(user_agent: str) -> str:
    agent = (user_agent or "").lower()
    if not agent:
        return "Unknown"
    if agent.startswith("job-watcher-mcp"):
        return "AI assistant (MCP)"
    if "python-httpx" in agent or "testclient" in agent:
        return "AI agent / API"
    if "iphone" in agent or ("android" in agent and "mobile" in agent):
        return "Phone"
    if "ipad" in agent or "android" in agent or "tablet" in agent:
        return "Tablet"
    return "Computer"


def record(db, user_id, kind, detail=None, now=None):
    """Append one activity event for an account."""
    now = time.time() if now is None else now
    detail = {key: value for key, value in (detail or {}).items() if value not in (None, "")}
    with db:
        if kind == "feed_query":
            last = db.execute(
                "SELECT id,kind,created_at,detail FROM user_activity WHERE user_id=? "
                "ORDER BY id DESC LIMIT 1",
                (user_id,),
            ).fetchone()
            recent = last and now - last["created_at"] < QUERY_MERGE_SECONDS
            if recent and last["kind"] == "feed_query":
                previous = json.loads(last["detail"]).get("query", "").lower()
                current = detail.get("query", "").lower()
                if current == previous:
                    return last["id"]
                if current.startswith(previous) or previous.startswith(current):
                    db.execute(
                        "UPDATE user_activity SET created_at=?,detail=? WHERE id=?",
                        (now, json.dumps(detail), last["id"]),
                    )
                    return last["id"]
        cursor = db.execute(
            "INSERT INTO user_activity(user_id,created_at,kind,detail) VALUES (?,?,?,?)",
            (user_id, now, kind, json.dumps(detail)),
        )
        if kind == "login":
            db.execute(
                "DELETE FROM user_activity WHERE created_at<?", (now - RETENTION_SECONDS,)
            )
    return cursor.lastrowid


def touch(db, user_id, timezone, now=None):
    """Count one active minute for an account (callers throttle to once a minute)."""
    now = time.time() if now is None else now
    with db:
        db.execute(
            "INSERT INTO user_presence(user_id,day,minutes,first_at,last_at) VALUES (?,?,1,?,?) "
            "ON CONFLICT(user_id,day) DO UPDATE SET minutes=minutes+1,last_at=excluded.last_at",
            (user_id, local_day(now, timezone), now, now),
        )


# What each REST path answers for the MCP tools, shown on the MCP page.
MCP_ENDPOINTS = {
    "/api/jobs": "Offers",
    "/api/status": "Searches and health",
    "/api/source-performance": "Source statistics",
    "/api/monitoring/events": "Monitoring events",
}


def mcp_endpoint(path):
    return MCP_ENDPOINTS.get(path, "Other")


def mcp_call(db, user_id, path, timezone, now=None):
    """Count one REST request made by the MCP server on behalf of an account."""
    now = time.time() if now is None else now
    endpoint = mcp_endpoint(path)
    with db:
        first = not db.execute(
            "SELECT 1 FROM mcp_usage WHERE user_id=? LIMIT 1", (user_id,)
        ).fetchone()
        db.execute(
            "INSERT INTO mcp_usage(user_id,day,endpoint,calls,first_at,last_at) "
            "VALUES (?,?,?,1,?,?) ON CONFLICT(user_id,day,endpoint) DO UPDATE SET "
            "calls=calls+1,last_at=excluded.last_at",
            (user_id, local_day(now, timezone), endpoint, now, now),
        )
        if first:
            db.execute(
                "INSERT INTO user_activity(user_id,created_at,kind,detail) VALUES (?,?,?,?)",
                (user_id, now, "mcp_first_use", "{}"),
            )


def automation_key_used(db, user_id, now=None):
    now = time.time() if now is None else now
    with db:
        db.execute("UPDATE automation_keys SET last_used=? WHERE user_id=?", (now, user_id))


def automation_call(db, user_id, now=None):
    """Remember that an account's automation key was used, even once it is revoked."""
    now = time.time() if now is None else now
    with db:
        first = not db.execute(
            "SELECT 1 FROM automation_usage WHERE user_id=?", (user_id,)
        ).fetchone()
        db.execute(
            "INSERT INTO automation_usage(user_id,first_at,last_at) VALUES (?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET last_at=excluded.last_at "
            "WHERE excluded.last_at-last_at>=60",
            (user_id, now, now),
        )
        if first:
            db.execute(
                "INSERT INTO user_activity(user_id,created_at,kind,detail) VALUES (?,?,?,?)",
                (user_id, now, "automation_first_use", "{}"),
            )


def _automation_stats(db, user_id):
    """Whether an account has a key, when it was used and how many statuses it changed."""
    usage = db.execute(
        "SELECT first_at,last_at FROM automation_usage WHERE user_id=?", (user_id,)
    ).fetchone()
    return {
        "has_key": bool(
            db.execute("SELECT 1 FROM automation_keys WHERE user_id=?", (user_id,)).fetchone()
        ),
        "first_used": usage["first_at"] if usage else None,
        "last_used": usage["last_at"] if usage else None,
        "changes": _scalar(
            db,
            "SELECT count(*) FROM application_events WHERE user_id=? AND kind='automation'",
            (user_id,),
        ),
    }


def _mcp_stats(db, user_id, now, timezone):
    day7 = local_day(now - 7 * DAY, timezone)
    day30 = local_day(now - 30 * DAY, timezone)
    today = local_day(now, timezone)
    row = db.execute(
        "SELECT min(first_at), max(last_at), sum(calls), "
        "sum(CASE WHEN day>=? THEN calls ELSE 0 END), "
        "sum(CASE WHEN day>=? THEN calls ELSE 0 END), "
        "sum(CASE WHEN day=? THEN calls ELSE 0 END), count(DISTINCT CASE WHEN day>=? THEN day END) "
        "FROM mcp_usage WHERE user_id=?",
        (day7, day30, today, day30, user_id),
    ).fetchone()
    if not row[0]:
        return None
    endpoints = {
        r["endpoint"]: r["calls"]
        for r in db.execute(
            "SELECT endpoint, sum(calls) AS calls FROM mcp_usage WHERE user_id=? AND day>=? "
            "GROUP BY endpoint ORDER BY calls DESC",
            (user_id, day30),
        )
    }
    return {
        "first_used": row[0],
        "last_used": row[1],
        "calls_total": row[2] or 0,
        "calls_7d": row[3] or 0,
        "calls_30d": row[4] or 0,
        "calls_today": row[5] or 0,
        "active_days_30d": row[6] or 0,
        "endpoints_30d": endpoints,
    }


def mcp_overview(db, user, now=None, timezone="Europe/Paris"):
    """The caller's own MCP usage, plus every account's for administrators."""
    now = time.time() if now is None else now
    result = {"me": _mcp_stats(db, user["id"], now, timezone)}
    if user["role"] == "admin":
        users = []
        for row in db.execute(
            "SELECT users.id, users.username FROM users WHERE id IN "
            "(SELECT DISTINCT user_id FROM mcp_usage)"
        ):
            stats = _mcp_stats(db, row["id"], now, timezone)
            if stats:
                users.append({"id": row["id"], "username": row["username"], **stats})
        users.sort(key=lambda u: u["last_used"], reverse=True)
        zone = _zone(timezone)
        today = datetime.fromtimestamp(now, zone).date()
        days = [(today - timedelta(days=offset)).isoformat() for offset in range(13, -1, -1)]
        daily = {
            r["day"]: r["calls"]
            for r in db.execute(
                "SELECT day, sum(calls) AS calls FROM mcp_usage WHERE day>=? GROUP BY day",
                (days[0],),
            )
        }
        result["users"] = users
        result["daily"] = [{"day": day, "calls": daily.get(day, 0)} for day in days]
        result["totals"] = {
            "users": len(users),
            "active_7d": sum(1 for u in users if u["calls_7d"]),
            "calls_7d": sum(u["calls_7d"] for u in users),
        }
    return result


def _search_summary(config):
    return {
        "name": config.get("name", ""),
        "keywords": config.get("keywords", ""),
        "location": config.get("location", ""),
        "contract": config.get("contract", "any"),
        "experience": config.get("experience", "any"),
        "sources": config.get("sources", []),
        "synonyms": config.get("synonyms", []),
        "exclude_keywords": config.get("exclude_keywords", []),
        "enabled": config.get("enabled", True),
    }


def search_detail(config) -> dict:
    """What a saved search looks for, for activity events (no ids or internals)."""
    data = config.model_dump() if hasattr(config, "model_dump") else dict(config)
    summary = _search_summary(data)
    return {
        "name": summary["name"],
        "keywords": summary["keywords"],
        "location": summary["location"],
        "contract": summary["contract"],
        "sources": summary["sources"],
        "enabled": summary["enabled"],
    }


def _scalar(db, sql, params=()):
    return db.execute(sql, params).fetchone()[0] or 0


def _user_stats(db, user, now, timezone):
    uid = user["id"]
    since30 = now - 30 * DAY
    since7 = now - 7 * DAY
    day30 = local_day(since30, timezone)
    day7 = local_day(since7, timezone)
    state = db.execute(
        "SELECT "
        "sum(status IN ('pending','sent','failed','muted') AND detected_at>=?),"
        "sum(status='sent' AND sent_at>=?),"
        "sum(status='sent'),"
        "sum(opened_at IS NOT NULL),"
        "sum(opened_at>=?),"
        "sum(applied=1),"
        "sum(opened_at IS NOT NULL AND applied=0) "
        "FROM user_job_state WHERE user_id=?",
        (since30, since30, since30, uid),
    ).fetchone()
    reactions = [
        row[0]
        for row in db.execute(
            "SELECT opened_at-sent_at FROM user_job_state WHERE user_id=? AND sent_at IS NOT NULL "
            "AND opened_at>=sent_at AND sent_at>=?",
            (uid, since30),
        )
    ]
    logins = db.execute(
        "SELECT count(*), sum(created_at>=?), max(created_at) FROM user_activity "
        "WHERE user_id=? AND kind='login'",
        (since30, uid),
    ).fetchone()
    presence = db.execute(
        "SELECT sum(day>=?), sum(CASE WHEN day>=? THEN minutes ELSE 0 END), max(last_at) "
        "FROM user_presence WHERE user_id=?",
        (day30, day7, uid),
    ).fetchone()
    last_action = db.execute(
        "SELECT kind,created_at FROM user_activity WHERE user_id=? ORDER BY id DESC LIMIT 1",
        (uid,),
    ).fetchone()
    searches = [
        _search_summary(json.loads(row["config"]))
        for row in db.execute("SELECT config FROM searches WHERE user_id=? ORDER BY id", (uid,))
    ]
    return {
        "id": uid,
        "username": user["username"],
        "role": user["role"],
        "active": bool(user["active"]),
        "created_at": user["created_at"],
        "telegram_configured": bool(user["telegram_token"] and user["telegram_chat_id"]),
        "last_seen": presence[2],
        "last_login": logins[2],
        "logins_total": logins[0] or 0,
        "logins_30d": logins[1] or 0,
        "active_days_30d": presence[0] or 0,
        "active_minutes_7d": presence[1] or 0,
        "searches_total": len(searches),
        "searches_enabled": sum(1 for s in searches if s["enabled"]),
        "search_keywords": [s["keywords"] for s in searches],
        "offers_found_30d": state[0] or 0,
        "alerts_sent_30d": state[1] or 0,
        "alerts_sent_total": state[2] or 0,
        "opened_total": state[3] or 0,
        "opened_30d": state[4] or 0,
        "applied_total": state[5] or 0,
        "opened_not_applied": state[6] or 0,
        "tracked_total": _scalar(
            db, "SELECT count(*) FROM application_tracking WHERE user_id=? AND active=1", (uid,)
        ),
        "median_alert_to_open_s": statistics.median(reactions) if reactions else None,
        "mcp_last_used": db.execute(
            "SELECT max(last_at) FROM mcp_usage WHERE user_id=?", (uid,)
        ).fetchone()[0],
        "automation": _automation_stats(db, uid),
        "last_action": dict(last_action) if last_action else None,
    }


def overview(db, now=None, timezone="Europe/Paris"):
    now = time.time() if now is None else now
    users = db.execute("SELECT * FROM users ORDER BY id").fetchall()
    accounts = [_user_stats(db, user, now, timezone) for user in users]
    accounts.sort(key=lambda a: a["last_seen"] or a["last_login"] or 0, reverse=True)
    day = local_day(now, timezone)
    day7 = local_day(now - 7 * DAY, timezone)
    return {
        "generated_at": now,
        "totals": {
            "accounts": len(accounts),
            "active_today": _scalar(
                db, "SELECT count(DISTINCT user_id) FROM user_presence WHERE day=?", (day,)
            ),
            "active_7d": _scalar(
                db, "SELECT count(DISTINCT user_id) FROM user_presence WHERE day>=?", (day7,)
            ),
            "logins_7d": _scalar(
                db,
                "SELECT count(*) FROM user_activity WHERE kind='login' AND created_at>=?",
                (now - 7 * DAY,),
            ),
            "opened_30d": sum(a["opened_30d"] for a in accounts),
            "applied_total": sum(a["applied_total"] for a in accounts),
            "automation_users": sum(1 for a in accounts if a["automation"]["last_used"]),
        },
        "accounts": accounts,
    }


def user_detail(db, user_id, now=None, timezone="Europe/Paris", limit=150):
    now = time.time() if now is None else now
    user = db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        return None
    zone = _zone(timezone)
    today = datetime.fromtimestamp(now, zone).date()
    days = [(today - timedelta(days=offset)).isoformat() for offset in range(29, -1, -1)]
    series = {day: {"day": day, "minutes": 0, "logins": 0, "opened": 0, "applied": 0}
              for day in days}
    for row in db.execute(
        "SELECT day,minutes FROM user_presence WHERE user_id=? AND day>=?", (user_id, days[0])
    ):
        series[row["day"]]["minutes"] = row["minutes"]
    start = now - 31 * DAY
    for row in db.execute(
        "SELECT kind,created_at FROM user_activity WHERE user_id=? AND created_at>=? "
        "AND kind IN ('login','applied')",
        (user_id, start),
    ):
        day = local_day(row["created_at"], timezone)
        if day in series:
            series[day]["logins" if row["kind"] == "login" else "applied"] += 1
    for row in db.execute(
        "SELECT opened_at FROM user_job_state WHERE user_id=? AND opened_at>=?", (user_id, start)
    ):
        day = local_day(row["opened_at"], timezone)
        if day in series:
            series[day]["opened"] += 1
    searches = [
        _search_summary(json.loads(row["config"]))
        for row in db.execute(
            "SELECT config FROM searches WHERE user_id=? ORDER BY id", (user_id,)
        )
    ]
    events = [
        {"id": row["id"], "kind": row["kind"], "created_at": row["created_at"],
         "detail": json.loads(row["detail"])}
        for row in db.execute(
            "SELECT * FROM user_activity WHERE user_id=? ORDER BY id DESC LIMIT ?",
            (user_id, limit),
        )
    ]
    opened = []
    for row in db.execute(
        "SELECT state.job_key,state.opened_at,state.sent_at,state.applied,jobs.source,"
        "jobs.payload FROM user_job_state state JOIN jobs ON jobs.key=state.job_key "
        "WHERE state.user_id=? AND state.opened_at IS NOT NULL "
        "ORDER BY state.opened_at DESC LIMIT 30",
        (user_id,),
    ):
        payload = json.loads(row["payload"])
        opened.append({
            "key": row["job_key"],
            "source": row["source"],
            "title": payload.get("title", ""),
            "company": payload.get("company", ""),
            "opened_at": row["opened_at"],
            "sent_at": row["sent_at"],
            "applied": bool(row["applied"]),
        })
    return {
        "account": _user_stats(db, user, now, timezone),
        "searches": searches,
        "daily": [series[day] for day in days],
        "events": events,
        "opened": opened,
    }


def job_detail(db, key):
    row = db.execute("SELECT source,payload FROM jobs WHERE key=?", (key,)).fetchone()
    if not row:
        return {"key": key}
    payload = json.loads(row["payload"])
    return {
        "key": key,
        "source": row["source"],
        "title": payload.get("title", ""),
        "company": payload.get("company", ""),
    }
