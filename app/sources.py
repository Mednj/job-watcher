import contextvars
import re
import time
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup

from app.locations import is_french_location
from app.models import Job, SearchInput, normalize


class SourceError(Exception):
    def __init__(
        self, message: str, retry_after: float | None = None, *, status_code=None, detail=""
    ):
        super().__init__(message)
        self.retry_after = retry_after
        self.status_code = status_code
        # Extra evidence for the admin check history, not shown on the search itself.
        self.detail = detail


def refusal_detail(response):
    """Who refused a request and on what terms; cookies are counted, never shown."""
    names = ("server", "retry-after", "cf-mitigated")
    parts = [f"{name}: {response.headers[name][:40]}" for name in names if name in response.headers]
    sent = response.request.headers.get("cookie", "")
    parts.append(f"cookies sent: {len(sent.split(';')) if sent else 0}")
    return f" [{'; '.join(parts)}]"


class PageJobs(list):
    """Matching jobs from one result page, plus what pagination needs.

    `raw_keys` lists every listing on the page before location/keyword filtering,
    so the monitor can tell whether it has reached listings it already scanned.
    Plain lists (e.g. single-page integrations) simply mean "no further pages".
    """

    def __init__(self, jobs=(), raw_keys=(), has_more=False, next_offset=None, candidates=None):
        super().__init__(jobs)
        self.raw_keys = list(raw_keys)
        self.has_more = has_more
        self.next_offset = next_offset
        # French listings before keyword matching, for a merged query that several
        # searches share: each search then keeps the ones that match it.
        self.candidates = list(candidates) if candidates is not None else list(jobs)


# LinkedIn's guest search ignores sortBy=DD: a 24 h window comes back in relevance
# order, so a brand-new offer can sit on page 3. Asking only for the last few
# minutes keeps the whole result set small enough to read completely. The monitor
# sets this per scan (longer after an outage, 24 h for the periodic safety sweep).
LINKEDIN_WINDOW = contextvars.ContextVar("linkedin_window", default=86400)
# Windows up to this size are read to the last page; larger ones stop at seen offers.
LINKEDIN_COMPLETE_WINDOW = 3600

# Sources whose search results can be read beyond the first page.
PAGINATED_SOURCES = ("linkedin", "hellowork", "francetravail")


def restriction_delay(value):
    """Retry-After supports both whole seconds and an HTTP date."""
    if value.isdigit():
        return max(1, int(value))
    try:
        return max(1, parsedate_to_datetime(value).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return 300


def text(node, selector: str) -> str:
    item = node.select_one(selector)
    return item.get_text(" ", strip=True) if item else ""


def parse_linkedin(html: str) -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select('[data-entity-urn*="jobPosting:"]')
    if not cards:
        # A legitimate empty guest fragment has no text. Login/challenge pages do.
        if soup.get_text(strip=True):
            raise SourceError("LinkedIn returned an unrecognized page or access challenge")
        return []
    jobs = {}
    for card in cards:
        source_id = card.get("data-entity-urn", "").split(":")[-1]
        title = text(card, ".base-search-card__title")
        company = text(card, ".base-search-card__subtitle")
        date = card.select_one("time[datetime]")
        if not source_id.isdigit() or not title:
            raise SourceError("LinkedIn job card structure changed; check the parser")
        jobs[source_id] = Job(
            source="linkedin",
            source_id=source_id,
            title=title,
            company=company or "Not listed",
            location=text(card, ".job-search-card__location") or "Not listed",
            url=f"https://www.linkedin.com/jobs/view/{source_id}/",
            published_at=date.get("datetime") if date else None,
            published_precision="day" if date else None,
            published_label=date.get_text(" ", strip=True) if date else "",
        )
    return list(jobs.values())


def parse_hellowork(html: str) -> list[Job]:
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select('[data-cy="serpCard"]')
    if not cards:
        heading = text(soup, "h1")
        if re.search(r"\b0\s+offre", heading, re.I) or "aucune offre" in heading.lower():
            return []
        raise SourceError("HelloWork returned an unrecognized page or access challenge")
    jobs = {}
    for card in cards:
        link = card.select_one('[data-cy="offerTitle"]')
        if not link:
            raise SourceError("HelloWork job card structure changed; check the parser")
        match = re.search(r"/emplois/(\d+)\.html", link.get("href", ""))
        # HelloWork changed the heading's direct children from paragraphs to spans.
        # Keep the legacy format, but do not accept arbitrary heading text as a title.
        title = text(link, "h3 > p:first-child, h3 > span:first-child")
        company = text(link, "h3 > p:nth-child(2), h3 > span:nth-child(2)")
        if not match or not title:
            raise SourceError("HelloWork job card structure changed; check the parser")
        source_id = match[1]
        jobs[source_id] = Job(
            source="hellowork",
            source_id=source_id,
            title=title,
            company=company or "Not listed",
            location=text(card, '[data-cy="localisationCard"]') or "Not listed",
            contract=text(card, '[data-cy="contractCard"]') or "Not listed",
            url=f"https://www.hellowork.com/fr-fr/emplois/{source_id}.html",
            # Relative labels are displayed verbatim, never converted to false precision.
            published_label=text(card, "div.typo-s.text-grey-500"),
        )
    return list(jobs.values())


def search_url(search: SearchInput, offset: int = 0) -> str:
    if search.source == "linkedin":
        # LinkedIn guest results expose employment categories, not French legal contracts.
        # Use the requested French contract as a search term rather than mislabel full-time CDI.
        keywords = search.keywords
        if keywords.strip().casefold() == "it":
            keywords = f"({IT_QUERY})"
        if search.contract != "any":
            keywords += " " + search.contract
        params = {
            "keywords": keywords,
            "location": search.location,
            "sortBy": "DD",
            "f_TPR": f"r{max(60, min(86400, int(LINKEDIN_WINDOW.get())))}",
            "start": str(offset),
        }
        if search.experience != "any":
            params["f_E"] = "1,2" if search.experience == "entry" else "3,4,5,6"
        base = "https://www.linkedin.com/jobs-guest/jobs/api/seeMoreJobPostings/search?"
        return base + urlencode(params)
    keywords = "informatique" if search.keywords.strip().casefold() == "it" else search.keywords
    params = {"k": keywords, "l": search.location, "st": "date"}
    if search.contract != "any":
        params["c"] = search.contract
    if search.experience != "any":
        params["e"] = (
            ["deb", "0-1y"] if search.experience == "entry" else ["2-3y", "4-5y", "6-10y", "gt10y"]
        )
    if offset:
        # HelloWork pages are 1-based; offset counts pages already read.
        params["p"] = offset + 1
    return "https://www.hellowork.com/fr-fr/emploi/recherche.html?" + urlencode(params, doseq=True)


async def fetch_jobs(client: httpx.AsyncClient, search: SearchInput, offset: int = 0):
    """Fetch one result page. `offset` is the value a previous page's `next_offset` gave."""
    if search.source not in ("linkedin", "hellowork"):
        from app.providers import fetch_extended

        return await fetch_extended(client, search, offset)
    try:
        response = await client.get(search_url(search, offset))
    except httpx.HTTPError:
        raise SourceError("Source request failed or timed out") from None
    if response.status_code in (403, 429, 999):
        retry = response.headers.get("retry-after", "").strip()
        raise SourceError(
            f"Source access restricted (HTTP {response.status_code}); monitoring will back off",
            restriction_delay(retry),
            status_code=response.status_code,
            detail=refusal_detail(response),
        )
    if response.status_code != 200:
        if offset and response.status_code in (400, 404, 410):
            # Past the last page: some boards answer with an error instead of an empty page.
            return PageJobs()
        raise SourceError(f"Source returned HTTP {response.status_code}")
    # HTTPX honors charset declarations; both live sources currently return UTF-8 HTML.
    html = response.content.decode("utf-8", errors="replace")
    parser = parse_linkedin if search.source == "linkedin" else parse_hellowork
    from app.parsing import parse  # It raises this module's SourceError.

    jobs = await parse(parser, html)
    if search.source == "linkedin":
        # Guest result pages hold up to 10 cards and are addressed by card offset.
        has_more, next_offset = len(jobs) >= 10, offset + len(jobs)
    else:
        has_more, next_offset = len(jobs) >= 10, offset + 1
    french = [job for job in jobs if is_french_location(job.location)]
    return PageJobs(
        [job for job in french if job.match_tier(search)],
        [job.key for job in jobs],
        has_more,
        next_offset,
        french,
    )


IT_QUERY = "informatique OR IT OR cloud OR devops OR data OR software OR cybersécurité"


# After a LinkedIn 429: wait 10 minutes, then 20, then at most 30 (see Monitor).
LINKEDIN_FIRST_BACKOFF = 600
LINKEDIN_MAX_BACKOFF = 1800

SENIOR_TITLE = re.compile(
    r"(?<!\w)(?:senior|sr\.?|lead|principal|staff|head|manager|director|directeur|"
    r"confirme|experimente|expert)(?!\w)"
)
JUNIOR_TITLE = re.compile(r"(?<!\w)(?:stage|stagiaire|internship|intern|pfe|alternance)(?!\w)")


def _term(config, with_contract):
    keywords = config.keywords.strip()
    if keywords.casefold() == "it":
        keywords = IT_QUERY
    if with_contract and config.contract != "any":
        keywords = f"{keywords} {config.contract}"
    return f"({keywords})"


OPERATORS = re.compile(r"[\"()]|(?<!\w)(?:OR|AND|NOT)(?!\w)|(?<!\S)-")


def _covers(wide, narrow):
    """Whether every LinkedIn result of `narrow` is also one of `wide`."""
    if wide.contract not in ("any", narrow.contract):
        return False
    a, b = wide.keywords.strip(), narrow.keywords.strip()
    if a.casefold() == b.casefold():
        return True
    if any(k.casefold() == "it" or OPERATORS.search(k) for k in (a, b)):
        return False
    return set(normalize(a).split()) <= set(normalize(b).split())


def feed_terms(configs):
    """The fewest searches whose keywords find what all of `configs` look for.

    "data engineer" needs no term of its own next to "data": both words are required,
    so its offers are already among those of "data". Keeping the OR list short lets
    more searches share one request (2026-12-31: 42 different terms became 33).
    """
    kept = []
    for config in configs:
        if any(_covers(other, config) for other in kept):
            continue
        kept = [other for other in kept if not _covers(config, other)] + [config]
    return kept


def merged_keywords(configs, with_contract=False):
    """One LinkedIn query covering several searches: (a) OR (b) OR ..."""
    terms = [_term(config, with_contract) for config in feed_terms(configs)]
    return "(" + " OR ".join(terms) + ")" if len(terms) > 1 else terms[0][1:-1]


def _same(values):
    values = set(values)
    return values.pop() if len(values) == 1 else None


def linkedin_feed_query(configs):
    """The single LinkedIn query that serves every search (the LinkedIn feed).

    Keywords are joined with OR. A contract, location or experience level shared by
    every search goes into the query as before; when searches differ, the contract
    word stays inside that search's own OR term, the location widens to France and
    the experience filter is dropped, and feed_accepts checks them on our side.
    """
    contract = _same(c.contract for c in configs)
    location = _same(normalize(c.location) for c in configs)
    experience = _same(c.experience for c in configs)
    keywords = merged_keywords(configs, with_contract=contract is None)
    if contract and contract != "any":
        keywords = f"{keywords} {contract}"
    return configs[0].model_copy(
        update={
            "keywords": keywords,
            "contract": "any",
            "location": configs[0].location if location else "France",
            "experience": experience or "any",
        }
    )


def feed_accepts(job, config, feed):
    """Whether a listing from the shared LinkedIn query belongs to this search."""
    if not job.match_tier(config):
        return False
    place = normalize(config.location)
    if place not in ("france", normalize(feed.location)) and place not in normalize(
        job.location
    ):
        return False
    if feed.experience == "any" and config.experience != "any":
        title = normalize(job.title)
        if config.experience == "entry" and SENIOR_TITLE.search(title):
            return False
        if config.experience == "experienced" and JUNIOR_TITLE.search(title):
            return False
    return True
