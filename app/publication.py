"""Publication ordering only; original source labels and precision remain unchanged."""

import json
import math
import re
from datetime import UTC, datetime

from app.models import normalize

UNITS = {
    "s": 1,
    "sec": 1,
    "secs": 1,
    "second": 1,
    "seconds": 1,
    "seconde": 1,
    "secondes": 1,
    "min": 60,
    "mins": 60,
    "minute": 60,
    "minutes": 60,
    "h": 3600,
    "hr": 3600,
    "hrs": 3600,
    "hour": 3600,
    "hours": 3600,
    "heure": 3600,
    "heures": 3600,
    "j": 86400,
    "d": 86400,
    "jour": 86400,
    "jours": 86400,
    "day": 86400,
    "days": 86400,
    "sem": 604800,
    "semaine": 604800,
    "semaines": 604800,
    "week": 604800,
    "weeks": 604800,
    "mois": 2592000,
    "month": 2592000,
    "months": 2592000,
    "an": 31536000,
    "ans": 31536000,
    "annee": 31536000,
    "annees": 31536000,
    "year": 31536000,
    "years": 31536000,
}


def relative_time(label, observed_at):
    label = normalize(label).replace("’", "'").replace("\u202f", " ")
    label = re.sub(r"^(?:publiee?|published|posted)\s*[:·-]?\s*", "", label)
    day = observed_at - observed_at % 86400
    if label in ("aujourd'hui", "aujourdhui", "today"):
        return day, False
    if label in ("hier", "yesterday"):
        return day - 86400, False
    if label in ("a l'instant", "just now", "maintenant"):
        return observed_at, True
    label = re.sub(r"^il y a\s+|\s+ago$", "", label)
    label = re.sub(r"^(?:moins (?:d'|de )|less than )", "", label)
    label = re.sub(r"^(?:une?|an?|one)\s+", "1 ", label)
    match = re.fullmatch(r"(\d+(?:[.,]\d+)?)\s*([a-z]+)", label)
    if not match or match[2] not in UNITS:
        return None, False
    seconds = float(match[1].replace(",", ".")) * UNITS[match[2]]
    if not math.isfinite(seconds):
        return None, False
    return observed_at - seconds, UNITS[match[2]] < 86400


def publication_time(job, observed_at):
    """Return (timestamp, precise); precise means accurate to within an hour or so."""
    reported = job.get("published_at")
    absolute = None
    if isinstance(reported, str):
        try:
            parsed = datetime.fromisoformat(reported.replace("Z", "+00:00"))
            absolute = parsed.replace(tzinfo=parsed.tzinfo or UTC).timestamp()
        except (ValueError, OverflowError):
            pass
    relative, subday = relative_time(job.get("published_label") or "", observed_at)
    # A date-only value cannot distinguish two offers published hours apart.
    if absolute is not None:
        date_only = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}", reported))
        if date_only and relative is not None and subday:
            return relative, True
        return absolute, not date_only
    return relative, subday


def publication_sort_time(payload, observed_at):
    try:
        return publication_time(json.loads(payload), observed_at)[0]
    except (ValueError, TypeError, AttributeError, OverflowError):
        return None


def posted_since(payload, observed_at, found_at, cutoff):
    """Date filter ("last 5 hours", "last 24 hours", "last week"), LinkedIn style.

    Uses the publication date the card shows ("Published il y a 3 jours"), the same
    value the publication sort uses, so every offer under a filter visibly fits it.
    Only an offer whose board gives no publication date at all falls back to the
    time we found it (its card then shows only "Found ...")."""
    try:
        published = publication_time(json.loads(payload), observed_at)[0]
    except (ValueError, TypeError, AttributeError, OverflowError):
        published = None
    if published is None:
        published = found_at
    return int(published is not None and published >= cutoff)


def publication_is_precise(job, observed_at):
    try:
        return publication_time(job, observed_at)[1]
    except (ValueError, TypeError, AttributeError, OverflowError):
        return False
