"""Run the scanner and the alerts apart from the website.

They used to share one event loop and one database connection. The server's disk sometimes
takes seconds to accept a save, and every page then waited with the scanner. The Monitor now
has a thread, an event loop and a connection of its own; the website only reads beside it.
"""

import asyncio
import logging
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

logger = logging.getLogger(__name__)


class Background:
    """The running Monitor. Until start(), its work simply happens in the caller's loop."""

    def __init__(self, monitor):
        self.monitor = monitor
        self.loop = None
        self.thread = None
        self.finish = None

    async def start(self):
        ready = asyncio.get_running_loop().create_future()
        web = asyncio.get_running_loop()

        def report(error=None):
            if not ready.done():
                ready.set_exception(error) if error else ready.set_result(None)

        async def main():
            self.loop, self.finish = asyncio.get_running_loop(), asyncio.Event()
            try:
                await self.monitor.start()
                web.call_soon_threadsafe(report)
                await self.finish.wait()
            finally:
                await self.monitor.stop()

        def run():
            try:
                asyncio.run(main())
            except Exception as exc:
                logger.exception("The scanner's thread ended with an error")
                if not web.is_closed():
                    web.call_soon_threadsafe(report, exc)

        self.thread = threading.Thread(target=run, name="scanner", daemon=True)
        self.thread.start()
        await ready

    async def stop(self):
        if self.thread and self.thread.is_alive():
            self.loop.call_soon_threadsafe(self.finish.set)
            await asyncio.to_thread(self.thread.join)
        self.loop = None

    async def call(self, function, *args):
        """Await one of the Monitor's coroutines where its clients and database live."""
        if self.loop is None:
            return await function(*args)
        return await asyncio.wrap_future(
            asyncio.run_coroutine_threadsafe(function(*args), self.loop)
        )

    def wake_delivery(self):
        if self.loop is None:
            self.monitor.wake_delivery.set()
        else:
            self.loop.call_soon_threadsafe(self.monitor.wake_delivery.set)


class Notes:
    """Small usage counters, saved one after the other in a thread: no page waits for them."""

    def __init__(self, store, apart):
        self.store = store
        self.worker = ThreadPoolExecutor(1, "notes") if apart else None

    def add(self, save, *args):
        """Run `save(db, *args)`. A counter that cannot be saved is only logged."""
        if self.worker is None:
            self._save(self.store.db, save, args)
        else:
            self.worker.submit(self._save_apart, save, args)

    def _save_apart(self, save, args):
        try:
            with closing(sqlite3.connect(self.store.path, timeout=30)) as db:
                db.row_factory = sqlite3.Row
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute("PRAGMA foreign_keys=ON")
                db.execute(f"PRAGMA wal_autocheckpoint={self.store.WAL_SAFETY_PAGES}")
                self._save(db, save, args)
        except Exception:
            logger.exception("Could not open the database to record usage")

    @staticmethod
    def _save(db, save, args):
        try:
            save(db, *args)
        except Exception:
            logger.exception("Could not record usage")

    def close(self):
        if self.worker:
            self.worker.shutdown(wait=True)
