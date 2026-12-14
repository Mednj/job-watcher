import httpx
from fastapi.testclient import TestClient

from app.config import Settings
from app.employer_catalog import EMPLOYERS
from app.logos import LOGO_DOMAINS
from app.main import create_app
from app.models import SOURCES

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 32


def test_every_source_has_a_logo_domain():
    assert set(SOURCES) | set(EMPLOYERS) <= set(LOGO_DOMAINS)


def test_logo_is_fetched_once_cached_on_disk_and_served_without_auth(tmp_path):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        return httpx.Response(200, content=PNG)

    app = create_app(Settings(database=str(tmp_path / "db.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        app.state.logo_cache.transport = httpx.MockTransport(handler)
        first = client.get("/logos/linkedin.png")
        second = client.get("/logos/linkedin.png")
        assert first.status_code == second.status_code == 200
        assert first.content == PNG and first.headers["content-type"] == "image/png"
        assert "max-age" in first.headers["cache-control"]
        assert len(calls) == 1 and "url=https://www.linkedin.com" in calls[0]
        assert (tmp_path / "logos" / "linkedin.img").read_bytes() == PNG
        assert client.get("/logos/not-a-source.png").status_code == 404
        assert len(calls) == 1

    # A restart reads the disk cache instead of downloading again.
    app = create_app(Settings(database=str(tmp_path / "db.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        app.state.logo_cache.transport = httpx.MockTransport(handler)
        assert client.get("/logos/linkedin.png").content == PNG
        assert len(calls) == 1


def test_failed_or_non_image_logo_falls_back_and_is_not_retried_at_once(tmp_path):
    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(200, content=b"<html>blocked</html>")

    app = create_app(Settings(database=str(tmp_path / "db.sqlite3")), run_monitor=False)
    with TestClient(app) as client:
        app.state.logo_cache.transport = httpx.MockTransport(handler)
        assert client.get("/logos/hellowork.png").status_code == 404
        assert client.get("/logos/hellowork.png").status_code == 404
        assert len(calls) == 1
        assert not (tmp_path / "logos" / "hellowork.img").exists()
