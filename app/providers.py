"""Additional public sources; access challenges are failures, never empty scans."""

import re
from urllib.parse import urlencode

import httpx
from bs4 import BeautifulSoup

from app.employer_catalog import EMPLOYERS, PAUSED
from app.locations import is_french_location
from app.models import Job, SearchInput, normalize
from app.parsing import parse
from app.sources import PageJobs, SourceError

FRANCE_TRAVAIL_PAGE = 20

CONTRACTS = {
    "full_time": "CDI",
    "temporary": "CDD",
    "apprenticeship": "Alternance",
    "internship": "Stage",
    "freelance": "Freelance",
}
RESTRICTED = {
    # APEC's terms forbid robots and copying its offers, and its site checks each visitor's
    # device. It shares offers with France Travail, which is where we read them.
    "apec": "APEC does not allow automated reading; its offers shared with "
    "France Travail are found through that source",
    "glassdoor": "Glassdoor currently blocks public monitoring with a security check",
    "indeed": "Indeed currently blocks public monitoring with a security check",
    "jobteaser": "JobTeaser currently blocks public monitoring with a security check",
    "monster": "Monster currently blocks public monitoring with a security check",
}
# Partner boards on France Travail (APEC, Cadremploi...) label internships CDI or CDD.
INTERNSHIP_TITLE = re.compile(r"(?<!\w)(?:stage|stagiaire|internship|intern|pfe)(?!\w)")
# Integrations that cannot work today and fail by design. JobTeaser is listed in
# RESTRICTED for public search but is monitored through its dedicated browser.
# Paused career sites are not checked, so they are no health problem either.
UNAVAILABLE = (*(source for source in RESTRICTED if source != "jobteaser"), *PAUSED)


def parse_wttj(payload):
    if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
        raise SourceError("Welcome to the Jungle search response changed")
    jobs = []
    for row in payload["data"]:
        try:
            if (row.get("office") or {}).get("country_code") != "FR":
                continue
            org = row["organization"]
            slug = (org.get("website_organization") or {}).get("slug") or org["slug"]
            jobs.append(
                Job(
                    source="wttj",
                    source_id=row["reference"],
                    title=row["name"],
                    company=org["name"],
                    location=(row.get("office") or {}).get("city") or "Not listed",
                    contract=CONTRACTS.get(row.get("contract_type"), "Not listed"),
                    url=f"https://www.welcometothejungle.com/fr/companies/{slug}/jobs/{row['slug']}",
                    published_at=row.get("published_at"),
                    published_precision="second" if row.get("published_at") else None,
                )
            )
        except (KeyError, TypeError):
            raise SourceError("Welcome to the Jungle job structure changed") from None
    return jobs


def company_name(node):
    """Employer from "Atos&nbsp;-&nbsp;<span>city</span>"; some offers name none."""
    own = "".join(node.find_all(string=True, recursive=False)) if node else ""
    return " ".join(own.split()).strip(" -") or "Not listed"


def parse_francetravail(html):
    soup = BeautifulSoup(html, "html.parser")
    cards = soup.select("li.result[data-id-offre]")
    if not cards:
        if (
            soup.select_one(".result-list")
            or "aucune offre" in soup.get_text(" ", strip=True).lower()
        ):
            return []
        raise SourceError("France Travail returned an unrecognized page or access challenge")
    jobs = []
    for card in cards:
        title = card.select_one(".media-heading-title")
        employer = card.select_one(".subtext")
        place = employer.select_one("span") if employer else None
        contract = card.select_one(".media-right .contrat") or card.select_one(".contrat")
        label = (
            "".join(contract.find_all(string=True, recursive=False)).strip()
            if contract
            else "Not listed"
        )
        title_text = title.get_text(" ", strip=True) if title else ""
        if not title_text:
            raise SourceError("France Travail job structure changed")
        if any(term in normalize(title_text) for term in ("alternance", "apprentissage")):
            label = "Alternance"
        elif INTERNSHIP_TITLE.search(normalize(title_text)):
            label = "Stage"
        date = card.select_one(".date")
        source_id = card["data-id-offre"]
        jobs.append(
            Job(
                source="francetravail",
                source_id=source_id,
                title=title_text,
                company=company_name(employer),
                location=place.get_text(" ", strip=True) if place else "Not listed",
                contract=label,
                url=f"https://candidat.francetravail.fr/offres/recherche/detail/{source_id}",
                published_label=date.get_text(" ", strip=True) if date else "",
            )
        )
    return jobs


async def fetch_extended(client, search: SearchInput, offset: int = 0):
    if search.source in EMPLOYERS:
        from app.employers import fetch_employer

        return await fetch_employer(client, search, offset)
    if search.source == "quirecrute":
        from app.quirecrute import fetch_quirecrute

        return await fetch_quirecrute(client, search)
    if search.source == "stationf":
        from app.stationf import fetch_stationf

        return await fetch_stationf(client, search)
    if search.source == "polytech":
        from app.polytech import fetch_polytech

        return await fetch_polytech(client, search)
    if search.source == "jobteaser":
        from app.jobteaser_browser import fetch_browser

        return await fetch_browser(search)
    if search.source in RESTRICTED:
        raise SourceError(RESTRICTED[search.source] + "; integration unavailable", 3600)
    if search.experience != "any":
        raise SourceError("Experience filtering is not supported by this integration yet", 3600)
    keyword = "informatique" if normalize(search.keywords) == "it" else search.keywords
    if search.source == "wttj":
        params = {"job_title": keyword}
        if search.contract != "any":
            params["contract_type[]"] = next(
                key for key, value in CONTRACTS.items() if value == search.contract
            )
        url = "https://api.welcometothejungle.com/api/v3/public/jobs?" + urlencode(params)
    else:
        params = {
            "motsCles": keyword,
            "offresPartenaires": "true",
            "range": f"{offset}-{offset + FRANCE_TRAVAIL_PAGE - 1}",
            # 1 = newest first. 0 is relevance, which hides new offers and nearly
            # every partner board's (APEC included) behind France Travail's own.
            "tri": "1",
        }
        if search.contract in ("Alternance", "Stage"):
            params["motsCles"] += f" {search.contract.lower()}"
        url = "https://candidat.francetravail.fr/offres/recherche?" + urlencode(params)
    try:
        response = await client.get(url)
    except httpx.HTTPError:
        raise SourceError("Source request failed or timed out") from None
    if response.status_code in (403, 429, 999):
        raise SourceError(
            f"Source access restricted (HTTP {response.status_code}); monitoring will back off", 300
        )
    if response.status_code != 200:
        if offset and response.status_code in (204, 400, 404, 416):
            return PageJobs()
        raise SourceError(f"Source returned HTTP {response.status_code}")
    if search.source == "wttj":
        try:
            jobs = parse_wttj(response.json())
        except ValueError:
            raise SourceError("Welcome to the Jungle returned an invalid search response") from None
    else:
        jobs = await parse(
            parse_francetravail, response.content.decode("utf-8", errors="replace")
        )
    matching = [
        job
        for job in jobs
        if is_french_location(job.location)
        and job.match_tier(search)
        and (
            normalize(search.location) in ("france", "any", "")
            or normalize(search.location) in normalize(job.location)
        )
    ]
    if search.source != "francetravail":
        return matching
    return PageJobs(
        matching,
        [job.key for job in jobs],
        len(jobs) >= FRANCE_TRAVAIL_PAGE,
        offset + FRANCE_TRAVAIL_PAGE,
    )
