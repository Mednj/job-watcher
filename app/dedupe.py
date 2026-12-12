"""Recognize the same offer published on several boards."""

import json
import re

from app.models import normalize

# Gender markers and similar suffixes that boards add or drop: "(H/F)", "F/H", "M/F/X".
MARKERS = re.compile(r"\(?\b[hfmx](?:\s*/\s*[hfmx]){1,2}\b\)?")


def fingerprint(title, company, location):
    """Same title, employer and city => same offer. None when too little is known."""
    title = MARKERS.sub(" ", normalize(title or ""))
    title = " ".join(re.sub(r"[^\w]+", " ", title).split())
    company = " ".join(re.sub(r"[^\w]+", " ", normalize(company or "")).split())
    # City = first segment of the location, without postcodes or arrondissements.
    first = re.split(r"[,(/;]| - ", normalize(location or ""))[0]
    city = " ".join(
        t for t in re.sub(r"[^\w]+", " ", first).split()
        if not re.search(r"\d", t) and t not in ("arrondissement", "cedex")
    )
    if not title or not company or company in ("not listed", "unknown", "confidentiel"):
        return None
    return f"{title}|{company}|{city}"


def payload_fingerprint(payload):
    try:
        job = json.loads(payload)
        return fingerprint(job.get("title"), job.get("company"), job.get("location"))
    except (ValueError, TypeError, AttributeError):
        return None
