"""Pages kept ready in memory, so that opening the site never waits for the disk.

What a page opens with is spread over thousands of places in the database file. When nobody
has looked for a while the server has to fetch them from its slow disk again: 7 s for the
offers and 11 s for the Monitoring reports were measured. Both are therefore prepared every
minute, in a worker thread. The page shows that copy at once, then asks for the current one.
"""

import logging
import threading
import time

from app import insights

logger = logging.getLogger(__name__)

# The window the Monitoring page opens with.
OPENING_HOURS = 24
EVERY_SECONDS = 60
# A disk that is slow anyway spends at most a twentieth of its time on this.
REST_FACTOR = 20
SLOW_SECONDS = 1


class Prepared:
    def __init__(self, store):
        self.store = store
        self.reports = {}  # (name, hours): (when, seconds it took, report)
        self.fresh_for = {}
        self.locks = {}

    def summary(self, hours, ready=False):
        """Current, or with `ready` the prepared one if there is one."""
        return self._get("summary", hours, ready)

    def timeline(self, hours, ready=False):
        return self._get("timeline", hours, ready)

    def prepare(self):
        """Read the opening reports again; returns how long to wait before the next time."""
        spent = 0
        for name in ("summary", "timeline"):
            spent += self._read(name, OPENING_HOURS)
        pause = max(EVERY_SECONDS, spent * REST_FACTOR)
        for name in ("summary", "timeline"):
            # Still served while the next one is being read.
            self.fresh_for[name, OPENING_HOURS] = pause + 2 * spent + 30
        return spent, pause

    def _get(self, name, hours, ready):
        report = self._kept(name, hours, ready)
        if report is None:
            # Two visits at once share one read.
            with self.locks.setdefault((name, hours), threading.Lock()):
                report = self._kept(name, hours, ready)
                if report is None:
                    self._read(name, hours)
                    report = self.reports[name, hours][2]
        return report

    def _kept(self, name, hours, ready):
        if (name, hours) not in self.reports:
            return None
        when, seconds, report = self.reports[name, hours]
        # Otherwise only keep it if reading it again is slow.
        fresh_for = EVERY_SECONDS if seconds >= SLOW_SECONDS else 0
        if ready:
            fresh_for = max(fresh_for, self.fresh_for.get((name, hours), 0))
        return report if time.monotonic() - when < fresh_for else None

    def _read(self, name, hours):
        start = time.monotonic()
        with insights.connect(self.store.path) as db:
            if name == "summary":
                report = self.store.checks.on(db).summary(hours)
            else:
                report = insights.checks_timeline(db, hours)
        end = time.monotonic()
        self.reports[name, hours] = (end, end - start, report)
        return end - start


# Accounts seen in the last days get their first screen prepared.
SEEN_SECONDS = 7 * 86400
# A copy older than this is not shown, even for the moment until the current one arrives.
OLDEST_SECONDS = 15 * 60


class Openings:
    """The first screen of every active account: its status and first page of offers."""

    def __init__(self, store, build):
        self.store = store
        self.build = build  # build(store, user) -> what the first screen needs.
        self.screens = {}  # user id: (when, screen)
        self.changes = {}  # user id: how many times the account changed something.

    def prepare(self):
        """Build every active account's screen; returns the time spent and the next pause."""
        start = time.monotonic()
        with self.store.reader() as store:
            users = [dict(row) for row in store.db.execute(
                "SELECT * FROM users WHERE active=1 AND id IN "
                "(SELECT user_id FROM user_presence WHERE last_at>=?)",
                (time.time() - SEEN_SECONDS,),
            )]
        for user in users:
            changes = self.changes.get(user["id"], 0)
            try:
                with self.store.reader() as store:
                    screen = self.build(store, user)
            except Exception:
                logger.exception("Could not prepare the first screen of an account")
                continue
            self.screens[user["id"]] = (time.monotonic(), screen)
            if self.changes.get(user["id"], 0) != changes:
                self.screens.pop(user["id"], None)  # Read before the change was saved.
        for user_id in set(self.screens) - {user["id"] for user in users}:
            self.screens.pop(user_id, None)
        spent = time.monotonic() - start
        return spent, max(EVERY_SECONDS, spent * REST_FACTOR)

    def get(self, user_id):
        when, screen = self.screens.get(user_id, (0, None))
        return screen if screen and time.monotonic() - when < OLDEST_SECONDS else None

    def changed(self, user_id):
        """The account saved something: its copy would show the state before."""
        self.changes[user_id] = self.changes.get(user_id, 0) + 1
        self.screens.pop(user_id, None)
