"""QuiRecrute public search adapter for permission-authorized installations."""

import re

import httpx
from bs4 import BeautifulSoup

from app.locations import is_french_location
from app.models import Job, normalize
from app.parsing import parse
from app.sources import SourceError, restriction_delay

ORIGIN = "https://quirecrute.fr"


def parse_quirecrute(html):
    soup = BeautifulSoup(html, "html.parser")
    listing = soup.select_one("ul.liste")
    cards = listing.select("li.carte") if listing else []
    if not cards:
        empty = soup.select_one(".vide p")
        search = soup.select_one('form input[name="q"]')
        if (
            not listing
            and not soup.select_one('a[href^="/offre/"]')
            and empty
            and search
            and normalize(empty.get_text(" ", strip=True)) == ("aucune offre ne correspond.")
        ):
            return []
        raise SourceError("QuiRecrute returned an unrecognized page or access challenge")
    if len(cards) > 20 or len(listing.select(":scope > li")) != len(cards):
        raise SourceError("QuiRecrute result structure changed")
    jobs, seen = [], set()
    for card in cards:
        link = card.select_one("h2 a.lien-carte")
        company = card.select_one(".carte-entreprise")
        place = card.select_one(".faits > li:first-child")
        contract = card.select_one(".faits .contrat")
        date = card.select_one(".quand")
        href = link.get("href", "") if link else ""
        match = re.fullmatch(r"/offre/[^/?#]+-([0-9]+)", href)
        if (
            not match
            or match[1] in seen
            or not link.get_text(strip=True)
            or not company
            or not company.get_text(strip=True)
            or not place
            or not place.get_text(strip=True)
            or "contrat" in place.get("class", [])
        ):
            raise SourceError("QuiRecrute job structure changed")
        seen.add(match[1])
        location = place.get_text(" ", strip=True)
        if not is_french_location(location):
            continue
        label = contract.get_text(" ", strip=True) if contract else "Not listed"
        label = next(
            (
                x
                for x in ("CDI", "CDD", "Stage", "Alternance", "Freelance")
                if normalize(x) == normalize(label)
            ),
            label,
        )
        jobs.append(
            Job(
                source="quirecrute",
                source_id=match[1],
                title=link.get_text(" ", strip=True),
                company=company.get_text(" ", strip=True),
                location=location,
                contract=label,
                url=ORIGIN + href,
                published_label=date.get_text(" ", strip=True) if date else "",
            )
        )
    return jobs


async def fetch_quirecrute(client, search):
    if search.experience != "any":
        raise SourceError("QuiRecrute experience filtering is not supported yet", 3600)
    params = {
        "q": "informatique" if normalize(search.keywords) == "it" else search.keywords,
        "titre": "1",
    }
    if search.contract != "any":
        params["contrat"] = search.contract.upper()
    try:
        response = await client.get(ORIGIN + "/", params=params)
    except httpx.HTTPError:
        raise SourceError("QuiRecrute request failed or timed out") from None
    if response.status_code in (403, 429, 999):
        raise SourceError(
            f"QuiRecrute access restricted (HTTP {response.status_code})",
            restriction_delay(response.headers.get("retry-after", "").strip()),
            status_code=response.status_code,
        )
    if response.status_code != 200:
        raise SourceError(f"QuiRecrute returned HTTP {response.status_code}")
    jobs = await parse(
        parse_quirecrute, response.content.decode("utf-8", errors="replace")
    )
    return [
        job
        for job in jobs
        if job.match_tier(search)
        and (
            normalize(search.location) in ("france", "any", "")
            or normalize(search.location) in normalize(job.location)
        )
    ]
