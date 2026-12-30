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
from copy import copy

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

    def on(self, db):
        """The same reports, read through another connection."""
        view = copy(self)
        view.db = db
        return view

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
        # SQLite does the counting: a busy day is over 100,000 checks, and loading each
        # one into Python made the page wait and held up everything else. The "+" makes it
        # find the window by time instead of reading the whole week in source order.
        totals = self.db.execute(
            "SELECT source,count(*) AS total,min(at) AS first,sum(new) AS new,"
            "sum(fetched) AS fetched,"
            + ",".join(f"sum(outcome='{outcome}') AS {outcome}" for outcome in OUTCOMES)
            + ",min(CASE WHEN outcome='ok' THEN at END) AS first_ok,"
            "max(CASE WHEN outcome='ok' THEN at END) AS last_ok "
            f"FROM source_checks WHERE {where} GROUP BY +source",
            params,
        ).fetchall()
        problems = {}
        for source, status, error, count in self.db.execute(
            "SELECT source,status_code,error,count(*) FROM source_checks "
            f"WHERE {where} AND outcome!='ok' GROUP BY source,status_code,error "
            "ORDER BY source,min(at)",
            params,
        ):
            key = f"HTTP {status}" if status else (error or "error")[:80]
            errors = problems.setdefault(source, {})
            errors[key] = errors.get(key, 0) + count
        # Pauses between two successful checks: those that count as outages, and the longest.
        pauses, longest = {}, {}
        for source, start, end in self.db.execute(
            "WITH pauses AS MATERIALIZED (SELECT source,at,"
            "lag(at) OVER (PARTITION BY +source ORDER BY at) AS previous "
            f"FROM source_checks WHERE {where} AND outcome='ok') "
            "SELECT * FROM (SELECT source,previous,at FROM pauses WHERE at-previous>=? "
            "ORDER BY source,at) "
            "UNION ALL SELECT source,NULL,max(at-previous) FROM pauses GROUP BY source",
            [*params, OUTAGE_SECONDS],
        ):
            if start is None:
                longest[source] = end
            else:
                pauses.setdefault(source, []).append((start, end))
        result = [
            self._source_stats(
                row, problems.get(row["source"], {}), pauses.get(row["source"], []),
                longest.get(row["source"]) or 0, since, now,
            )
            for row in totals
        ]
        result.sort(key=lambda item: (-item["down_seconds"], item["source"]))
        return {"hours": hours, "since": since, "until": now, "sources": result}

    def _source_stats(self, row, errors, pauses, longest, since, now):
        source, total, ok = row["source"], row["total"], row["ok"]
        last_error = self.db.execute(
            "SELECT at,outcome,status_code,error FROM source_checks "
            "WHERE source=? AND at>=? AND outcome!='ok' ORDER BY at DESC,id DESC LIMIT 1",
            (source, since),
        ).fetchone() if ok < total else None
        # Gaps between successful checks (and from the last one to now) show how long
        # the source really went without a scan. Clipped to the report window.
        # Before logging began there is nothing to judge: start at the first check.
        begin = since if self._logged_before(source, since) else row["first"]
        gaps = (
            [(begin, row["first_ok"]), *pauses, (row["last_ok"], now)] if ok else [(begin, now)]
        )
        outages = [
            {
                "from": start,
                "to": end,
                "seconds": round(end - start),
                "ongoing": index == len(gaps) - 1,
            }
            for index, (start, end) in enumerate(gaps)
            if end - start >= OUTAGE_SECONDS
        ]
        return {
            "source": source,
            "checks": total,
            **{outcome: row[outcome] for outcome in OUTCOMES},
            "success_rate": round(ok / total, 3),
            "new": row["new"] or 0,
            "fetched": row["fetched"] or 0,
            "last_ok": row["last_ok"],
            "avg_seconds_between_ok": (
                round((row["last_ok"] - row["first_ok"]) / (ok - 1), 1) if ok > 1 else None
            ),
            "max_seconds_without_ok": round(
                max(longest, *(end - start for start, end in gaps))
            ),
            "down_seconds": round(sum(outage["seconds"] for outage in outages)),
            "outages": outages[-20:],
            "top_errors": sorted(errors.items(), key=lambda kv: -kv[1])[:5],
            "last_error": dict(last_error) if last_error else None,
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
