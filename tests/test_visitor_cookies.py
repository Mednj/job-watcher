import json
import time

import httpx
import pytest

from app.config import Settings
from app.models import SearchInput
from app.monitor import Monitor
from app.store import Store
from app.visitor_cookies import load_cookies, save_cookies

EMPTY_PAGE = "<h1>0 offre</h1>"


@pytest.fixture
def store(tmp_path):
    database = Store(str(tmp_path / "cookies.sqlite3"))
    yield database
    database.close()


def visitor_site(seen):
    """A site that gives a first visitor a cookie."""

    def answer(request):
        seen.append(request.headers.get("cookie", ""))
        return httpx.Response(
            200, text=EMPTY_PAGE,
            headers=[
                ("set-cookie", "visitor=abc; Domain=.hellowork.com; Path=/; Max-Age=3600; Secure"),
                ("set-cookie", "visit=now; Path=/"),
            ],
        )

    return httpx.MockTransport(answer)


async def test_hellowork_cookies_survive_a_restart(store):
    search = store.add_search(
        SearchInput(name="Java", source="hellowork", keywords="java", interval_seconds=30), 1
    )
    seen = []
    for _ in range(2):  # the second round is a restarted app with a new client
        monitor = Monitor(store, Settings())
        async with httpx.AsyncClient(transport=visitor_site(seen)) as client:
            load_cookies(store, client)
            monitor.client = client
            await monitor.scan(search)
    assert seen[0] == ""
    assert "visitor=abc" in seen[1] and "visit=now" in seen[1]


async def test_only_unexpired_cookies_of_the_site_are_kept(store):
    async with httpx.AsyncClient() as client:
        client.cookies.set("other", "1", domain="www.linkedin.com")
        client.cookies.set("lookalike", "1", domain="nothellowork.com")
        save_cookies(store, "hellowork", client)
        save_cookies(store, "linkedin", client)
        assert store.get_state("visitor_cookies:hellowork") is None
        assert store.get_state("visitor_cookies:linkedin") is None

    item = {"name": "a", "value": "1", "domain": ".hellowork.com", "path": "/", "secure": True}
    store.set_state("visitor_cookies:hellowork", json.dumps([
        {**item, "expires": time.time() - 1},
        {**item, "name": "b", "expires": time.time() + 60},
        {**item, "name": "c", "domain": "example.com", "expires": None},
    ]))
    async with httpx.AsyncClient() as client:
        load_cookies(store, client)
        assert [cookie.name for cookie in client.cookies.jar] == ["b"]


@pytest.mark.parametrize("saved", ["not json", "[1]", '[{"name": "a"}]', "5"])
async def test_unreadable_saved_cookies_do_not_stop_the_app(store, saved):
    store.set_state("visitor_cookies:hellowork", saved)
    async with httpx.AsyncClient() as client:
        load_cookies(store, client)
        assert not list(client.cookies.jar)


async def test_refusal_evidence_goes_to_the_check_history_only(store):
    search = store.add_search(
        SearchInput(name="Java", source="hellowork", keywords="java", interval_seconds=30), 1
    )
    refuse = httpx.MockTransport(
        lambda request: httpx.Response(403, headers={"server": "edge", "retry-after": "60"})
    )
    monitor = Monitor(store, Settings())
    async with httpx.AsyncClient(transport=refuse) as client:
        client.cookies.set("visitor", "private-value", domain="www.hellowork.com")
        monitor.client = client
        await monitor.scan(search)
    logged = store.db.execute("SELECT error FROM source_checks").fetchone()[0]
    assert "server: edge; retry-after: 60; cookies sent: 1" in logged
    assert "private-value" not in logged
    assert "cookies sent" not in store.search(search["id"])["error"]
