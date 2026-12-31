"""Station F's startup job board, read the way its own search page reads it.

The page hands every visitor a search key limited to this board. One request returns every
offer in France, newest first, and each saved search keeps its own matches.
"""

import json
import re
import time

import httpx
from bs4 import BeautifulSoup

from app.employers import employer_accepts
from app.models import Job, normalize
from app.parsing import parse
from app.sources import PageJobs, SourceError, refusal_detail, restriction_delay

ORIGIN = "https://jobs.stationf.co"
WEBSITE = "station-f-job-board"
INDEX_URL = "https://csekhvms53-dsn.algolia.net/1/indexes/wk_cms_jobs_production_careers"
APP_ID = "CSEKHVMS53"
RESULT_LIMIT = 1000
KEY_TTL = 24 * 3600
CONTRACTS = {
    "FULL_TIME": "CDI",
    "TEMPORARY": "CDD",
    "APPRENTICESHIP": "Alternance",
    "INTERNSHIP": "Stage",
    "FREELANCE": "Freelance",
}
FIELDS = (
    "slug", "name", "reference", "published_at", "contract_type", "offices",
    "organization.name", "organization.slug", "organization.website_organization", "website",
)
INTERNSHIP = re.compile(r"(?<!\w)(?:stage|stagiaire|internship|intern|pfe)(?!\w)")
APPRENTICESHIP = re.compile(r"(?<!\w)(?:alternance|alternant|alternante|apprentissage)(?!\w)")
SLUG = re.compile(r"[\w.~%-]+")
# The page's public search key and when to read it again. Kept in memory only.
KEY = {"value": "", "expires": 0.0}


def contract_label(kind, title):
    """The board's label, except that big groups file their internships as permanent jobs."""
    if kind not in ("INTERNSHIP", "APPRENTICESHIP", "FREELANCE"):
        title = normalize(title)
        if INTERNSHIP.search(title):
            return "Stage"
        if APPRENTICESHIP.search(title):
            return "Alternance"
    return CONTRACTS.get(kind, "Not listed")


def parse_key(html):
    field = BeautifulSoup(html, "html.parser").select_one("input#algolia_api_key")
    value = field.get("value", "") if field else ""
    if not value:
        raise SourceError("Station F returned an unrecognized page or access challenge")
    return value


def parse_stationf(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("hits"), list):
        raise SourceError("Station F returned an invalid search response")
    total = payload.get("nbHits")
    if type(total) is not int or len(payload["hits"]) != min(total, RESULT_LIMIT):
        raise SourceError("Station F returned an incomplete result page")
    jobs = []
    for row in payload["hits"]:
        try:
            if row["website"]["reference"] != WEBSITE:
                raise SourceError("Station F search is no longer limited to its own board")
            cities = list(dict.fromkeys(
                office.get("city") or "" for office in row["offices"]
                if office.get("country_code") == "FR"
            ))
            if not cities:
                continue
            org = row["organization"]
            company_slug = (org.get("website_organization") or {}).get("slug") or org["slug"]
            if not (
                row["reference"] and row["name"].strip() and org["name"].strip()
                and SLUG.fullmatch(company_slug) and SLUG.fullmatch(row["slug"])
            ):
                raise SourceError("Station F job structure changed")
            published = row.get("published_at")
            jobs.append(Job(
                source="stationf",
                source_id=row["reference"],
                title=" ".join(row["name"].split()),
                company=org["name"].strip(),
                location=", ".join([*filter(None, cities), "France"]),
                contract=contract_label(row.get("contract_type"), row["name"]),
                url=f"{ORIGIN}/companies/{company_slug}/jobs/{row['slug']}",
                published_at=published,
                published_precision="second" if published else None,
            ))
        except (KeyError, TypeError, AttributeError):
            raise SourceError("Station F job structure changed") from None
    return jobs


async def request(client, url, **options):
    try:
        response = await client.get(url, **options)
    except httpx.HTTPError:
        raise SourceError("Station F request failed or timed out") from None
    if response.status_code in (403, 429, 999):
        raise SourceError(
            f"Station F access restricted (HTTP {response.status_code}); "
            "monitoring will back off",
            restriction_delay(response.headers.get("retry-after", "").strip()),
            status_code=response.status_code,
            detail=refusal_detail(response),
        )
    if response.status_code != 200:
        raise SourceError(
            f"Station F returned HTTP {response.status_code}", status_code=response.status_code
        )
    return response


async def read_key(client):
    page = await request(client, f"{ORIGIN}/search")
    KEY.update(value=await parse(parse_key, page.text), expires=time.time() + KEY_TTL)


async def search_board(client):
    return await request(
        client,
        INDEX_URL,
        params={
            "query": "",
            "filters": "offices.country_code:FR",
            "hitsPerPage": RESULT_LIMIT,
            "attributesToRetrieve": json.dumps(FIELDS),
            "attributesToHighlight": "[]",
        },
        headers={"x-algolia-application-id": APP_ID, "x-algolia-api-key": KEY["value"]},
    )


async def fetch_stationf(client, search):
    if search.experience != "any":
        raise SourceError("Station F does not support experience filtering", 3600)
    reused = KEY["expires"] > time.time()
    if not reused:
        await read_key(client)
    try:
        response = await search_board(client)
    except SourceError as exc:
        if exc.status_code not in (400, 401, 403):
            raise
        KEY["expires"] = 0.0
        if not reused:
            raise
        # The page may have a new key since this one was read.
        await read_key(client)
        response = await search_board(client)
    try:
        payload = response.json()
    except ValueError:
        raise SourceError("Station F returned an invalid search response") from None
    jobs = await parse(parse_stationf, payload)
    return PageJobs(
        [job for job in jobs if employer_accepts(job, search)],
        [job.key for job in jobs],
        candidates=jobs,
    )
