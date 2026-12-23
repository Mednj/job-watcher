"""Per-board speed and volume for the "Source performance" page (dashboard only)."""

import json
import statistics
import time

from app.publication import publication_time

WINDOW_DAYS = 7


def source_performance(store, user_id, now=None):
    now = time.time() if now is None else now
    since = now - WINDOW_DAYS * 86400
    boards = {}

    def board(source):
        return boards.setdefault(source, {
            "source": source, "offers": 0, "alerts": 0, "duplicates": 0,
            "publish_to_alert": [], "found_to_alert": [],
            "searches": 0, "failing": 0, "last_success": None, "error": None,
        })

    rows = store.db.execute(
        "SELECT jobs.source,jobs.payload,jobs.last_seen,state.status,state.detected_at,"
        "state.sent_at FROM user_job_state state JOIN jobs ON jobs.key=state.job_key "
        "WHERE state.user_id=? AND state.detected_at>=? "
        "AND state.status IN ('pending','sent','failed','muted','duplicate')",
        (user_id, since),
    )
    for source, payload, last_seen, status, detected_at, sent_at in rows:
        item = board(source)
        if status == "duplicate":
            item["duplicates"] += 1
            continue
        item["offers"] += 1
        if status != "sent" or not sent_at:
            continue
        item["alerts"] += 1
        item["found_to_alert"].append(max(0, sent_at - detected_at))
        try:
            published, precise = publication_time(json.loads(payload), last_seen)
        except (ValueError, TypeError, AttributeError, OverflowError):
            published, precise = None, False
        # Only precise publication times say anything about speed.
        if published is not None and precise:
            item["publish_to_alert"].append(max(0, sent_at - published))

    for search in store.searches(user_id):
        if not search["enabled"]:
            continue
        for status in search["source_statuses"]:
            item = board(status["source"])
            item["searches"] += 1
            item["failing"] += bool(status["failures"])
            item["error"] = item["error"] or status["error"]
            if status["last_success"]:
                item["last_success"] = max(item["last_success"] or 0, status["last_success"])

    result = []
    for item in boards.values():
        publish, found = item.pop("publish_to_alert"), item.pop("found_to_alert")
        item["offers_per_day"] = round(item["offers"] / WINDOW_DAYS, 1)
        item["median_publish_to_alert_s"] = statistics.median(publish) if publish else None
        item["median_found_to_alert_s"] = statistics.median(found) if found else None
        item["timed_alerts"] = len(publish)
        result.append(item)
    result.sort(key=lambda item: (-item["offers"], item["source"]))
    return {"days": WINDOW_DAYS, "sources": result}
