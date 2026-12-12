"""Estimate how many recent offers a search would have matched (dashboard only)."""

import json

from app.locations import is_french_location
from app.models import Job, SearchInput, normalize


def preview(payloads, search: SearchInput):
    """Count strong and possible matches among already-seen offer payloads."""
    place = normalize(search.location)
    counts = {"strong": 0, "possible": 0}
    for payload in payloads:
        try:
            job = Job(**json.loads(payload))
        except (TypeError, ValueError):
            continue
        if not is_french_location(job.location):
            continue
        if place not in ("france", "any", "") and place not in normalize(job.location):
            continue
        tier = job.match_tier(search.for_source(job.source))
        if tier in counts:
            counts[tier] += 1
    return {"total": counts["strong"] + counts["possible"], **counts}
