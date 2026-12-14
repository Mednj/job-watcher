"""Every source check, kept so that any outage can be investigated afterwards.

Two tables:
- `source_checks`: one row per request to a source (search, page, outcome, HTTP code,
  duration, offers returned and new). Kept CHECK_DETAIL_DAYS (default 7, about 1.5 M rows).
- `source_check_hours`: per source and hour totals, kept CHECK_HOURLY_DAYS (default 180),
  so success rates and blocked time stay available long after the detail is purged.

Nothing here stores account data: only the source, the saved search id and the error.
"""

import os
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS source_checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    at REAL NOT NULL,
    source TEXT NOT NULL,
    search_id INTEGER,
    page INTEGER NOT NULL DEFAULT 1,
    outcome TEXT NOT NULL,
    status_code INTEGER,
    duration_ms REAL,
    fetched INTEGER,
    new INTEGER,
    error TEXT
);
CREATE INDEX IF NOT EXISTS source_checks_source_at ON source_checks(source, at);
CREATE INDEX IF NOT EXISTS source_checks_at ON source_checks(at);
CREATE TABLE IF NOT EXISTS source_check_hours (
    source TEXT NOT NULL,
    hour INTEGER NOT NULL,
    ok INTEGER NOT NULL DEFAULT 0,
    rate_limited INTEGER NOT NULL DEFAULT 0,
    blocked INTEGER NOT NULL DEFAULT 0,
    error INTEGER NOT NULL DEFAULT 0,
    fetched INTEGER NOT NULL DEFAULT 0,
    new INTEGER NOT NULL DEFAULT 0,
    duration_ms REAL NOT NULL DEFAULT 0,
    first_ok REAL,
    last_ok REAL,
    PRIMARY KEY(source, hour)
);
"""

OUTCOMES = ("ok", "rate_limited", "blocked", "error")
# A source with no successful check for this long counts as down in the reports.
OUTAGE_SECONDS = 10 * 60
PURGE_EVERY_SECONDS = 600


def ensure_schema(db):
    db.executescript(SCHEMA)


def classify(status_code=None, error=""):
    """ok, rate_limited (HTTP 429), blocked (403/999 or a challenge page) or error."""
    if status_code == 429:
        return "rate_limited"
    text = (error or "").casefold()
    if status_code in (403, 999) or "challenge" in text or "captcha" in text:
        return "blocked"
    return "error"


class CheckLog:
    def __init__(self, db):
        self.db = db
        ensure_schema(db)
        self.detail_days = max(1, int(os.getenv("CHECK_DETAIL_DAYS", "7")))
        self.hourly_days = max(7, int(os.getenv("CHECK_HOURLY_DAYS", "180")))
        self.next_purge = 0

    def record(
        self,
        source,
        outcome,
        *,
        search_id=None,
        page=1,
        status_code=None,
        duration_ms=None,
        fetched=None,
        new=None,
        error=None,
        now=None,
    ):
        """Never raises: losing one log line must not break a scan."""
        now = time.time() if now is None else now
        if outcome not in OUTCOMES:
            outcome = "error"
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO source_checks(at,source,search_id,page,outcome,status_code,"
                    "duration_ms,fetched,new,error) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (
                        now, source, search_id, page, outcome, status_code,
                        None if duration_ms is None else round(duration_ms, 1),
                        fetched, new, (error or None) and str(error)[:300],
                    ),
                )
                ok = outcome == "ok"
                self.db.execute(
                    f"INSERT INTO source_check_hours(source,hour,{outcome},fetched,new,"
                    "duration_ms,first_ok,last_ok) VALUES (?,?,1,?,?,?,?,?) "
                    f"ON CONFLICT(source,hour) DO UPDATE SET {outcome}={outcome}+1,"
                    "fetched=fetched+excluded.fetched,new=new+excluded.new,"
                    "duration_ms=duration_ms+excluded.duration_ms,"
                    "first_ok=COALESCE(first_ok,excluded.first_ok),"
                    "last_ok=COALESCE(excluded.last_ok,last_ok)",
                    (
                        source, int(now // 3600), fetched or 0, new or 0, duration_ms or 0,
                        now if ok else None, now if ok else None,
                    ),
                )
                if now >= self.next_purge:
                    self.next_purge = now + PURGE_EVERY_SECONDS
                    self.db.execute(
                        "DELETE FROM source_checks WHERE at<?", (now - self.detail_days * 86400,)
                    )
                    self.db.execute(
                        "DELETE FROM source_check_hours WHERE hour<?",
                        (int((now - self.hourly_days * 86400) // 3600),),
                    )
        except Exception:  # noqa: BLE001
            pass

    # ---- reports -------------------------------------------------------------------

    def summary(self, hours=24, now=None, sources=None):
        """Per source: checks, success rate, 429s, blocked time and gaps between successes."""
        now = time.time() if now is None else now
        since = now - hours * 3600
        params = [since]
        where = "at>=?"
        if sources:
            where += f" AND source IN ({','.join('?' * len(sources))})"
            params += list(sources)
        rows = self.db.execute(
            f"SELECT source,at,outcome,new,fetched,error,status_code FROM source_checks "
            f"WHERE {where} ORDER BY source,at",
            params,
        ).fetchall()
        by_source = {}
        for row in rows:
            by_source.setdefault(row[0], []).append(row)
        result = [
            self._source_stats(source, checks, since, now) for source, checks in by_source.items()
        ]
        result.sort(key=lambda item: (-item["down_seconds"], item["source"]))
        return {"hours": hours, "since": since, "until": now, "sources": result}

    def _source_stats(self, source, checks, since, now):
        counts = dict.fromkeys(OUTCOMES, 0)
        new = fetched = 0
        last_error = None
        errors = {}
        ok_times = []
        for _, at, outcome, found, got, error, status in checks:
            counts[outcome] = counts.get(outcome, 0) + 1
            new += found or 0
            fetched += got or 0
            if outcome == "ok":
                ok_times.append(at)
            else:
                key = f"HTTP {status}" if status else (error or "error")[:80]
                errors[key] = errors.get(key, 0) + 1
                last_error = {"at": at, "outcome": outcome, "status_code": status, "error": error}
        # Gaps between successful checks (and from the last one to now) show how long
        # the source really went without a scan. Clipped to the report window.
        # Before logging began there is nothing to judge: start at the first check.
        previous = since if self._logged_before(source, since) else checks[0][1]
        gaps, outages = [], []
        for index, moment in enumerate([*ok_times, now]):
            gap = moment - previous
            gaps.append(gap)
            if gap >= OUTAGE_SECONDS:
                outages.append({
                    "from": previous,
                    "to": moment,
                    "seconds": round(gap),
                    "ongoing": index == len(ok_times),
                })
            previous = moment
        between = [b - a for a, b in zip(ok_times, ok_times[1:])]
        total = len(checks)
        return {
            "source": source,
            "checks": total,
            **counts,
            "success_rate": round(counts["ok"] / total, 3) if total else None,
            "new": new,
            "fetched": fetched,
            "last_ok": ok_times[-1] if ok_times else None,
            "avg_seconds_between_ok": round(sum(between) / len(between), 1) if between else None,
            "max_seconds_without_ok": round(max(gaps)),
            "down_seconds": round(sum(o["seconds"] for o in outages)),
            "outages": outages[-20:],
            "top_errors": sorted(errors.items(), key=lambda kv: -kv[1])[:5],
            "last_error": last_error,
        }

    def _logged_before(self, source, moment):
        return bool(self.db.execute(
            "SELECT 1 FROM source_checks WHERE source=? AND at<? LIMIT 1", (source, moment)
        ).fetchone())

    def recent(self, source, limit=200, before=None):
        params = [source]
        where = "source=?"
        if before:
            where += " AND at<?"
            params.append(before)
        params.append(limit)
        rows = self.db.execute(
            f"SELECT at,search_id,page,outcome,status_code,duration_ms,fetched,new,error "
            f"FROM source_checks WHERE {where} ORDER BY at DESC LIMIT ?",
            params,
        )
        return [dict(zip(
            ("at", "search_id", "page", "outcome", "status_code", "duration_ms",
             "fetched", "new", "error"), row,
        )) for row in rows]

    def hourly(self, source, hours=96, now=None):
        now = time.time() if now is None else now
        rows = self.db.execute(
            "SELECT hour,ok,rate_limited,blocked,error,fetched,new,duration_ms "
            "FROM source_check_hours WHERE source=? AND hour>=? ORDER BY hour",
            (source, int((now - hours * 3600) // 3600)),
        )
        return [{
            "hour": row[0] * 3600, "ok": row[1], "rate_limited": row[2], "blocked": row[3],
            "error": row[4], "fetched": row[5], "new": row[6],
            "avg_duration_ms": round(row[7] / max(1, sum(row[1:5])), 1),
        } for row in rows]
