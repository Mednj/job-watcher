"""Bounded, public employer-board readers. Restrictions remain source failures."""

import asyncio
import json
import re
import time
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from urllib.parse import quote, urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

from app.employer_catalog import EMPLOYERS
from app.models import Job, normalize
from app.sources import SourceError, restriction_delay

LIMIT = 50
# Workday's France facet id per board. Looking it up costs a second request on every
# scan, which doubled the load that made Workday boards answer HTTP 429.
WORKDAY_FACETS = {}
WORKDAY_FACET_TTL = 6 * 3600


def contract_label(title, label=""):
    # Full-time is a schedule, not evidence of a French CDI.
    for value in (title, label):
        value = normalize(value)
        for pattern, contract in (
            (r"\b(alternance|apprentice|apprenticeship|apprentissage)\b", "Alternance"),
            (r"\b(cdi|permanent)\b", "CDI"),
            (r"\b(cdd|fixed.term|temporary)\b", "CDD"),
            (r"\b(freelance|contractor)\b", "Freelance"),
            (r"\b(stage|stagiaire|intern|internship|pfe)\b", "Stage"),
        ):
            if re.search(pattern, value):
                return contract
    return "Not listed"


def french_place(value):
    """Global boards require positive France evidence, not absence of another country."""
    return bool(re.search(r"\b(france|fr|fra)\b", normalize(value)))


def publication(value):
    if not value:
        return None, None
    if re.match(r"^\d{4}-\d{2}-\d{2}(T|$)", value):
        return value, "second" if "T" in value else "day"
    for fmt in ("%B %d, %Y", "%b %d, %Y", "%d %b %Y"):
        try:
            return datetime.strptime(" ".join(value.split()), fmt).date().isoformat(), "day"
        except ValueError:
            pass
    try:
        return parsedate_to_datetime(value).isoformat(), "second"
    except (ValueError, TypeError):
        return None, None


def make_job(source, identity, title, place, url, *, label="", published="", scoped=False):
    board = EMPLOYERS[source]
    if not all(isinstance(x, str) and x.strip() for x in (str(identity or ""), title, place, url)):
        raise SourceError(f"{board['name']} job structure changed")
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.hostname != board["host"]
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
    ):
        raise SourceError(f"{board['name']} returned an unexpected job link")
    if not french_place(place):
        if not scoped:
            return None
        place += ", France"
    date, precision = publication(published)
    return Job(
        source=source,
        source_id=str(identity),
        title=title.strip(),
        company=board["name"],
        location=place.strip(),
        url=url,
        contract=contract_label(title, label),
        published_at=date,
        published_precision=precision,
        published_label=published,
    )


def rows(payload, key):
    if not isinstance(payload, dict) or not isinstance(payload.get(key), list):
        raise SourceError("Employer search response changed")
    if any(not isinstance(row, dict) for row in payload[key]):
        raise SourceError("Employer job structure changed")
    return payload[key]


def parse_json_board(source, payload):
    board = EMPLOYERS[source]
    kind, result = board["kind"], []
    if not isinstance(payload, dict):
        raise SourceError("Employer search response changed")
    error = payload.get("error")
    if (any(error.values()) if isinstance(error, dict) else error) or payload.get(
        "success"
    ) is False:
        raise SourceError("Employer search failed")
    if kind == "eightfold":
        if payload.get("status") != 200 or not isinstance(payload.get("data"), dict):
            raise SourceError("Employer search failed")
        data = rows(payload["data"], "positions")
    elif kind == "smart":
        data = rows(payload, "content")
        if type(payload.get("totalFound")) is not int:
            raise SourceError("Employer search count missing")
    elif kind == "workday":
        data = rows(payload, "jobPostings")
        if type(payload.get("total")) is not int:
            raise SourceError("Employer search count missing")
    else:
        data = rows(payload, "jobs")
    count_key = {"smart": "totalFound", "workday": "total", "amazon": "hits"}.get(kind)
    if count_key and (
        type(payload.get(count_key)) is not int
        or payload[count_key] < len(data)
        or (payload[count_key] > 0 and not data)
    ):
        raise SourceError("Employer returned an incomplete result window")
    if kind == "amazon" and payload.get("error"):
        raise SourceError("Amazon search failed")
    for row in data:
        if kind == "amazon":
            job = make_job(
                source,
                row.get("id_icims"),
                row.get("title"),
                row.get("location"),
                urljoin("https://www.amazon.jobs", row.get("job_path", "")),
                published=row.get("posted_date", ""),
            )
        elif kind == "smart":
            loc = row.get("location") or {}
            job = make_job(
                source,
                row.get("id"),
                row.get("name"),
                f"{loc.get('city', '')}, {loc.get('country', '')}",
                (
                    "https://jobs.smartrecruiters.com/"
                    f"{board['url'].split('/')[-2]}/{row.get('id', '')}"
                ),
                label=(row.get("typeOfEmployment") or {}).get("id", ""),
                published=row.get("releasedDate", ""),
            )
        elif kind == "ashby":
            if row.get("isListed") is False:
                continue
            locations = [(row.get("location"), row.get("address"))]
            locations += [
                (x.get("location"), x.get("address")) for x in row.get("secondaryLocations", [])
            ]
            places = []
            for loc, address in locations:
                country = ((address or {}).get("postalAddress") or address or {}).get(
                    "addressCountry", ""
                )
                place = f"{loc or ''}, {country}"
                if french_place(place):
                    places.append(place)
            job = make_job(
                source,
                row.get("id"),
                row.get("title"),
                "; ".join(places) or row.get("location"),
                row.get("jobUrl"),
                label=row.get("employmentType", ""),
                published=row.get("publishedAt", ""),
            )
        elif kind == "greenhouse":
            job = make_job(
                source,
                row.get("id"),
                row.get("title"),
                (row.get("location") or {}).get("name"),
                row.get("absolute_url"),
                published=row.get("first_published", ""),
            )
        elif kind == "jibe":
            row = row["data"]
            job = make_job(
                source,
                row.get("req_id"),
                row.get("title"),
                f"{row.get('city', '')}, {row.get('country', '')}",
                f"https://careers.se.com/jobs/{row.get('slug', '')}",
                label=" ".join(row.get("tags1", [])),
                published=row.get("posted_date", ""),
            )
        elif kind == "workday":
            # Results can include ambiguous 'N Locations'; never guess their country.
            path = row.get("externalPath", "")
            if not isinstance(path, str) or not path.startswith("/job/"):
                raise SourceError("Employer job path changed")
            site = board["url"].split("/")[-2]
            job = make_job(
                source,
                path.rsplit("/", 1)[-1],
                row.get("title"),
                row.get("locationsText"),
                f"https://{board['host']}/en-US/{site}{path}",
                published=row.get("postedOn", "").removeprefix("Posted "),
            )
        elif kind == "eightfold":
            identity = row.get("id")
            job = make_job(
                source,
                identity,
                row.get("name"),
                "; ".join(row.get("locations", [])),
                f"https://{board['host']}/careers/job/{identity}",
            )
        else:
            raise SourceError("Unknown employer board")
        if job:
            result.append(job)
    return result


def node_text(node, selector):
    match = node.select_one(selector)
    return match.get_text(" ", strip=True) if match else ""


def parse_html_board(source, html):
    board = EMPLOYERS[source]
    kind, result = board["kind"], []
    soup = BeautifulSoup(html, "html.parser")
    if kind == "google":
        for script in soup.select("script"):
            if "AF_initDataCallback" not in script.text or "key: 'ds:1'" not in script.text:
                continue
            match = re.search(r"\bdata:\s*", script.text)
            if not match:
                continue
            data = json.JSONDecoder().raw_decode(script.text[match.end() :])[0]
            # A search with no results is [null, null, 0, page_size], not a layout change.
            if isinstance(data, list) and len(data) > 2 and data[0] is None and data[2] == 0:
                return []
            if not isinstance(data, list) or not isinstance(data[0], list):
                raise SourceError("Google career search structure changed")
            for row in data[0]:
                places = [loc[0] for loc in row[9] if loc[5] == "FR"]
                if not places:
                    continue
                job = make_job(
                    source,
                    row[0],
                    row[1],
                    "; ".join(places),
                    "https://www.google.com/about/careers/applications/jobs/results/" + row[0],
                )
                if job:
                    result.append(job)
            return result
        raise SourceError("Google career search data missing or access restricted")
    if kind == "phenom":
        match = re.search(r'"eagerLoadRefineSearch"\s*:\s*', html)
        if not match:
            raise SourceError("Employer search data missing or access restricted")
        payload = json.JSONDecoder().raw_decode(html[match.end() :])[0]
        if payload.get("status") != 200:
            raise SourceError("Employer search failed")
        for row in rows(payload["data"], "jobs"):
            job = make_job(
                source,
                row.get("jobId"),
                row.get("title"),
                "; ".join(row.get("multi_location") or [row.get("location", "")]),
                f"https://careers.bcg.com/global/en/job/{row['jobId']}",
                published=row.get("postedDate", ""),
            )
            if job:
                result.append(job)
        return result
    selectors = {
        "successfactors": "tr.data-row",
        "teamtailor": 'li:has(a[href*="/jobs/"])',
        "siemens": "article.article--result",
        "google": 'li:has(a[href^="jobs/results/"])',
        "apple": "li.rc-accordion-item:has(a[href*='/details/'])",
    }
    cards = soup.select(selectors[kind])
    if not cards:
        # Positive provider-specific empty markers only, never generic empty HTML.
        empty = {
            "successfactors": "#noresults",
            "teamtailor": "[data-jobs-empty]",
            "siemens": ".list--no-results",
            "google": ".no-results-confirmed",
            "apple": "#no-results, #search-no-search-results",
        }
        if soup.select_one(empty[kind]):
            return []
        raise SourceError(f"{board['name']} returned an unrecognized page or access challenge")
    for card in cards:
        label, date, scoped = "", "", False
        if kind == "successfactors":
            link = card.select_one("a.jobTitle-link")
            place = node_text(card, ".colLocation .jobLocation")
            date = node_text(card, ".jobDate")
        elif kind == "teamtailor":
            link = card.select_one('a[href*="/jobs/"]')
            place = node_text(card, "div.text-md")
            scoped = bool(re.search(r"\bDeezer (Paris|Bordeaux)\b", place))
        elif kind == "siemens":
            link = card.select_one("h3 a")
            place = node_text(card, ".list-item-location")
        elif kind == "google":
            link = card.select_one('a[href^="jobs/results/"]')
            place = "; ".join(x.get_text(" ", strip=True) for x in card.select(".r0wTof"))
        else:
            link = card.select_one('h3 a[href*="/details/"]')
            place = node_text(card, ".job-title-location").removeprefix("Location")
            date = node_text(card, ".job-posted-date")
            scoped = True  # Native location=france-FRAC on this dedicated request.
        if not link:
            raise SourceError("Employer job link missing")
        base = (
            "https://www.google.com/about/careers/applications/"
            if kind == "google"
            else board["url"]
        )
        url = urljoin(base, link.get("href", ""))
        title = node_text(card, "h3") if kind == "google" else link.get_text(" ", strip=True)
        identity = re.search(r"(?:/|^)(\d[\w-]*)(?:[/?]|$)", urlsplit(url).path)
        if not identity:
            raise SourceError("Employer job identity missing")
        job = make_job(
            source, identity[1], title, place, url, label=label, published=date, scoped=scoped
        )
        if job:
            result.append(job)
    return result


def parse_rss(source, xml):
    root = ET.fromstring(xml)
    if root.tag != "rss" or root.find("channel/title") is None:
        raise SourceError("Employer returned an invalid feed")
    result = []
    for item in root.findall("channel/item"):
        title = item.findtext("title", "")
        match = re.fullmatch(r"(.+) \(([^()]+)\)", title)
        url = item.findtext("link", "")
        identity = re.search(r"/(\d+)/?$", urlsplit(url).path)
        if not match or not identity:
            raise SourceError("Employer feed structure changed")
        job = make_job(
            source, identity[1], match[1], match[2], url, published=item.findtext("pubDate", "")
        )
        if job:
            result.append(job)
    return result


async def fetch_employer(client, search):
    board = EMPLOYERS[search.source]
    if search.experience != "any":
        raise SourceError(
            "Experience filtering is not supported by employer career boards yet", 3600
        )
    kind = board["kind"]
    # IT expands locally; do not constrain it to literal 'IT' on the provider.
    keyword = "" if normalize(search.keywords) == "it" else search.keywords
    # A priority company's own board lists every internship, not only the keyword's.
    if search.contract == "Stage" and normalize(board["name"]) in search.priority_companies:
        keyword = ""
    if search.contract == "Stage" and not keyword:
        if kind in ("rss", "successfactors"):
            keyword = "stage"
        elif kind in ("amazon", "google", "eightfold", "phenom"):
            keyword = "intern"
    params, body = {}, None
    if kind == "amazon":
        params = {
            "base_query": keyword,
            "normalized_country_code[]": "FRA",
            "result_limit": LIMIT,
            "offset": 0,
            "sort": "recent",
        }
    elif kind == "smart":
        params = {"q": keyword, "country": "fr", "limit": LIMIT, "offset": 0}
    elif kind == "workday":
        body = {"appliedFacets": {}, "limit": 20, "offset": 0, "searchText": keyword}
    elif kind == "eightfold":
        params = {
            "domain": "microsoft.com" if search.source == "microsoft" else "slb.com",
            "query": keyword,
            "location": "France",
            "start": 0,
            "sort_by": "timestamp",
        }
    elif kind == "rss":
        params = {"locale": "en_US", "keywords": keyword}
    elif kind == "jibe":
        params = {"keywords": keyword, "location": "France", "limit": 20, "page": 1}
    elif kind == "successfactors":
        params = {
            "q": keyword,
            "sortColumn": "referencedate",
            "sortDirection": "desc",
            "optionsFacetsDD_country": "FR",
        }
    elif kind == "apple":
        params = {"search": keyword, "location": "france-FRAC", "sort": "newest"}
    elif kind == "google":
        params = {"q": keyword, "location": "France", "sort_by": "date"}
    elif kind == "phenom":
        params = {"keywords": keyword, "location": "France"}
    elif kind == "siemens":
        # Keyword is a path component on the Avature board.
        board = {**board, "url": board["url"] + quote(keyword, safe="")}
    cached = WORKDAY_FACETS.get(search.source) if kind == "workday" else None
    if cached and cached[1] > time.time():
        body["appliedFacets"] = cached[0]
    response = await request_board(client, board, params, body)
    if kind == "workday" and not (cached and cached[1] > time.time()):
        try:
            data = response.json()
            rows(data, "jobPostings")
            for facet in data.get("facets", []):
                if normalize(facet.get("descriptor", "")) not in ("country", "pays"):
                    continue
                france = next(
                    (
                        value
                        for value in facet.get("values", [])
                        if normalize(value.get("descriptor", "")) == "france"
                    ),
                    None,
                )
                if france:
                    body["appliedFacets"] = {facet["facetParameter"]: [france["id"]]}
                    await asyncio.sleep(2)
                    response = await request_board(client, board, params, body)
                break
            # Also remembered when the board has no France facet: one request per scan.
            WORKDAY_FACETS[search.source] = (
                dict(body["appliedFacets"]),
                time.time() + WORKDAY_FACET_TTL,
            )
        except (ValueError, KeyError, TypeError, AttributeError):
            raise SourceError(f"{board['name']} returned invalid country filters") from None
    try:
        if kind == "rss":
            jobs = await asyncio.to_thread(parse_rss, search.source, response.text)
        elif kind in ("successfactors", "teamtailor", "siemens", "google", "apple", "phenom"):
            jobs = await asyncio.to_thread(parse_html_board, search.source, response.text)
        else:
            jobs = await asyncio.to_thread(parse_json_board, search.source, response.json())
    except (ValueError, KeyError, IndexError, TypeError, AttributeError, ET.ParseError):
        raise SourceError(
            f"{board['name']} returned an invalid or changed search response"
        ) from None
    unique = {job.key: job for job in jobs}
    return [
        job
        for job in unique.values()
        if job.match_tier(search)
        and (
            normalize(search.location) in ("france", "any", "")
            or normalize(search.location) in normalize(job.location)
        )
    ]


async def request_board(client, board, params, body):
    try:
        response = (
            await client.post(board["url"], json=body)
            if body is not None
            else await client.get(board["url"], params=params)
        )
    except httpx.HTTPError:
        raise SourceError(f"{board['name']} request failed or timed out") from None
    if response.status_code in (403, 429, 999):
        raise SourceError(
            (
                f"{board['name']} access restricted (HTTP {response.status_code}); "
                "monitoring will back off"
            ),
            restriction_delay(response.headers.get("retry-after", "").strip()),
            status_code=response.status_code,
        )
    if response.status_code != 200:
        raise SourceError(f"{board['name']} returned HTTP {response.status_code}")
    return response
