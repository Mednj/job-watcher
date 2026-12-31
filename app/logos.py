"""Real website logos for job boards and company career sites.

The dashboard shows each source's own favicon instead of letter badges. Logos are
fetched server-side from Google's favicon service for a fixed list of domains (never
a user-supplied destination), then cached in memory and on disk next to the
database so each logo is downloaded once. If a fetch fails, the route answers 404
and the dashboard keeps its letter badge.
"""

import asyncio
import logging
import time
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

# Source key -> the brand's main website, whose favicon is the logo users know.
LOGO_DOMAINS = {
    "linkedin": "www.linkedin.com",
    "hellowork": "www.hellowork.com",
    "apec": "www.apec.fr",
    "glassdoor": "www.glassdoor.fr",
    "indeed": "fr.indeed.com",
    "jobteaser": "www.jobteaser.com",
    "monster": "www.monster.fr",
    "wttj": "www.welcometothejungle.com",
    "francetravail": "www.francetravail.fr",
    "polytech": "career.polytech.network",
    "quirecrute": "quirecrute.fr",
    "stationf": "stationf.co",
    "amazon": "www.amazon.jobs",
    "worldline": "worldline.com",
    "deezer": "www.deezer.com",
    "ubisoft": "www.ubisoft.com",
    "sanofi": "www.sanofi.com",
    "bcg": "www.bcg.com",
    "schneider": "www.se.com",
    "airbus": "www.airbus.com",
    "alstom": "www.alstom.com",
    "apple": "www.apple.com",
    "hp": "www.hp.com",
    "pwc": "www.pwc.com",
    "kyndryl": "www.kyndryl.com",
    "microsoft": "www.microsoft.com",
    "technipfmc": "www.technipfmc.com",
    "stryker": "www.stryker.com",
    "ey": "www.ey.com",
    "slb": "www.slb.com",
    "lilly": "www.lilly.com",
    "iqvia": "www.iqvia.com",
    "adobe": "www.adobe.com",
    "siemens": "www.siemens.com",
    "google": "www.google.com",
    "salesforce": "www.salesforce.com",
    "datadog": "www.datadoghq.com",
    "backmarket": "www.backmarket.fr",
    "qonto": "qonto.com",
    "wavestone": "www.wavestone.com",
}

FAVICON_URL = (
    "https://t1.gstatic.com/faviconV2?client=SOCIAL&type=FAVICON"
    "&fallback_opts=TYPE,SIZE,URL&url=https://{domain}&size=128"
)
MAX_BYTES = 256 * 1024
RETRY_AFTER_FAILURE = 30 * 60
IMAGE_TYPES = {
    b"\x89PNG": "image/png",
    b"\xff\xd8\xff": "image/jpeg",
    b"GIF8": "image/gif",
    b"RIFF": "image/webp",
}


def _image_type(data: bytes) -> str | None:
    for magic, media_type in IMAGE_TYPES.items():
        if data.startswith(magic):
            return media_type
    return None


class LogoCache:
    def __init__(self, directory: Path, transport: httpx.AsyncBaseTransport | None = None):
        self.directory = Path(directory)
        self.transport = transport
        self.memory: dict[str, tuple[bytes, str]] = {}
        self.failed: dict[str, float] = {}
        self.locks: dict[str, asyncio.Lock] = {}

    async def get(self, source: str) -> tuple[bytes, str] | None:
        domain = LOGO_DOMAINS.get(source)
        if domain is None:
            return None
        if source in self.memory:
            return self.memory[source]
        lock = self.locks.setdefault(source, asyncio.Lock())
        async with lock:
            if source in self.memory:
                return self.memory[source]
            path = self.directory / f"{source}.img"
            try:
                data = path.read_bytes()
                media_type = _image_type(data)
                if media_type:
                    self.memory[source] = (data, media_type)
                    return self.memory[source]
            except OSError:
                pass
            if time.time() - self.failed.get(source, 0) < RETRY_AFTER_FAILURE:
                return None
            data = await self._download(domain)
            media_type = _image_type(data) if data else None
            if not media_type:
                self.failed[source] = time.time()
                return None
            self.failed.pop(source, None)
            self.memory[source] = (data, media_type)
            try:
                self.directory.mkdir(parents=True, exist_ok=True)
                temp = path.with_suffix(".tmp")
                temp.write_bytes(data)
                temp.replace(path)
            except OSError:
                logger.warning("Could not cache the %s logo on disk", source)
            return self.memory[source]

    async def _download(self, domain: str) -> bytes | None:
        try:
            async with httpx.AsyncClient(
                timeout=10, follow_redirects=True, transport=self.transport
            ) as client:
                response = await client.get(FAVICON_URL.format(domain=domain))
            if response.status_code != 200 or len(response.content) > MAX_BYTES:
                logger.warning("Logo for %s unavailable: HTTP %s", domain, response.status_code)
                return None
            return response.content
        except httpx.HTTPError as error:
            logger.warning("Logo for %s unavailable: %s", domain, type(error).__name__)
            return None
