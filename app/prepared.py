"""Monitoring reports kept ready, so that opening the page never waits for the disk.

A day of checks is spread over thousands of places in the database file. When nobody has
looked for a while the server has to fetch them from its slow disk again. The Monitor
therefore prepares the reports the page opens with every minute, in a worker thread. The
page shows those at once, then asks for the current ones.
"""

import threading
import time

from app import insights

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
