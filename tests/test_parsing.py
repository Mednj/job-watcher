import asyncio
import os
import time

import pytest

from app import parsing
from app.jobteaser_browser import raise_if_challenge
from app.sources import SourceError, parse_linkedin

CHALLENGE = "<title>Just a moment...</title>"


@pytest.fixture
def separate():
    parsing.start()
    yield
    parsing.stop()


def stop_unless(main):
    """Dies in the page reader, answers in the website's process."""
    if os.getpid() != main:
        os._exit(1)
    return "read here"


@pytest.mark.asyncio
async def test_pages_are_read_in_another_process_and_errors_keep_their_wait(separate):
    assert await parsing.parse(os.getpid) != os.getpid()
    with pytest.raises(SourceError, match="security challenge") as caught:
        await parsing.parse(raise_if_challenge, CHALLENGE)
    assert caught.value.retry_after == 300
    with pytest.raises(SourceError):
        await parsing.parse(parse_linkedin, CHALLENGE)


@pytest.mark.asyncio
async def test_a_dead_reader_loses_no_page_and_is_replaced(separate):
    pages = await asyncio.gather(*(parsing.parse(stop_unless, os.getpid()) for _ in range(3)))
    assert pages == ["read here"] * 3
    assert await parsing.parse(os.getpid) != os.getpid()


@pytest.mark.asyncio
async def test_a_stuck_reader_is_a_source_error_and_waiting_pages_go_on(separate, monkeypatch):
    await parsing.parse(os.getpid)
    monkeypatch.setattr(parsing, "PARSE_TIMEOUT_SECONDS", 0.5)
    stuck = asyncio.create_task(parsing.parse(time.sleep, 30))
    await asyncio.sleep(0.2)
    waiting = asyncio.create_task(parsing.parse(os.getpid))
    with pytest.raises(SourceError, match="too long"):
        await stuck
    assert await waiting == os.getpid()  # Read in a thread of this process.
    monkeypatch.undo()
    assert await parsing.parse(os.getpid) != os.getpid()


@pytest.mark.asyncio
async def test_without_the_service_pages_are_read_in_a_thread():
    assert await parsing.parse(os.getpid) == os.getpid()
