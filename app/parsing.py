"""Read job pages outside the website's process.

Turning a page into offers is pure Python work. Python runs one thread at a time, so even in
a worker thread it slows every page of the website: measured with one page being parsed, the
offer list went from 50 ms to many seconds. A separate process leaves the website alone.
"""

import asyncio
import logging
import multiprocessing
import os
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool

from app.sources import SourceError

logger = logging.getLogger(__name__)
# Far above any real page, waiting for its turn included; it only catches a stuck worker.
PARSE_TIMEOUT_SECONDS = 90
_pool = None
_enabled = False


def _lower_priority():
    try:
        os.nice(5)
    except (AttributeError, OSError):
        pass


def start():
    """Use a separate process from now on (the running service; tests stay in threads)."""
    global _enabled
    _enabled = True


def stop():
    global _enabled
    _enabled = False
    _discard()


def _discard(pool=None):
    global _pool
    if _pool is None or (pool is not None and pool is not _pool):
        return
    old, _pool = _pool, None
    for process in list((old._processes or {}).values()):
        process.terminate()
    # Pages still waiting see a broken pool and are read in a thread. Never cancel them:
    # a cancellation would end the worker of the source that is waiting.
    old.shutdown(wait=False)


def _current_pool():
    global _pool
    if _pool is None:
        _pool = ProcessPoolExecutor(
            max_workers=1,
            # A fresh interpreter: copying a process that already has threads can hang.
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_lower_priority,
        )
    return _pool


async def parse(function, *args):
    """Result of `function(*args)`, a module-level parser, without holding up the website."""
    if not _enabled:
        return await asyncio.to_thread(function, *args)
    pool = None
    try:
        pool = _current_pool()
        future = asyncio.get_running_loop().run_in_executor(pool, function, *args)
        return await asyncio.wait_for(future, PARSE_TIMEOUT_SECONDS)
    except BrokenProcessPool:
        logger.warning("The page reader stopped; reading this page here and restarting it")
        _discard(pool)
        return await asyncio.to_thread(function, *args)
    except TimeoutError:
        logger.error("The page reader is stuck; restarting it")
        _discard(pool)
        raise SourceError("Reading the page took too long; it will be tried again") from None
