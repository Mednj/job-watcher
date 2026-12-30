"""Notice when the whole service stops answering, and what it was doing.

All pages share one event loop. If one step keeps it busy, every page waits, and nothing
shows it afterwards. A small thread watches the loop and notes the code it was running; the
Monitoring page then says so. It also names the page data that took long to answer, which
can happen without a freeze.
"""

import asyncio
import logging
import sys
import threading
import time
import traceback
from collections import Counter
from pathlib import Path

logger = logging.getLogger(__name__)
APP = str(Path(__file__).parent)
FREEZE_SECONDS = 1.5
BEAT_SECONDS = 0.25
SLOW_ANSWER_SECONDS = 2
# At most one event per this long; it counts the freezes since the previous one.
REPORT_EVERY_SECONDS = 900


def where(frame):
    """The innermost steps of our own code, like "store.py:1160 mark_seen"."""
    stack = traceback.extract_stack(frame)
    ours = [step for step in stack if step.filename.startswith(APP)] or stack[-3:]
    return " < ".join(
        f"{Path(step.filename).name}:{step.lineno} {step.name}" for step in reversed(ours[-4:])
    )


class FreezeWatch:
    def __init__(self, publish):
        self.publish = publish
        self.beat = time.monotonic()
        self.stopped = threading.Event()
        self.pending = []  # (seconds, place), filled by the thread, emptied by the loop.
        self.last_report = None
        self.slow = {}  # What was asked: (longest wait, how many times).
        self.last_slow_report = None

    async def run(self):
        loop_thread = threading.get_ident()
        self.beat = time.monotonic()
        threading.Thread(
            target=self._watch, args=(loop_thread,), name="freeze-watch", daemon=True
        ).start()
        reporting = None
        try:
            while True:
                await asyncio.sleep(BEAT_SECONDS)
                self.beat = time.monotonic()
                # Saving an event can take long too: the beat goes on meanwhile.
                if reporting is None or reporting.done():
                    reporting = asyncio.create_task(self._report_all())
        finally:
            self.stopped.set()
            if reporting:
                reporting.cancel()

    async def _report_all(self):
        try:
            await self._report()
            await self._report_slow()
        except Exception:
            logger.exception("Could not report a freeze")

    def _watch(self, loop_thread):
        places, seen, longest = Counter(), None, 0
        while not self.stopped.wait(BEAT_SECONDS):
            beat = self.beat
            if seen is not None and beat != seen:
                self.pending.append((longest, places.most_common(1)[0][0]))
                places, seen, longest = Counter(), None, 0
            late = time.monotonic() - beat
            if late >= FREEZE_SECONDS:
                seen, longest = beat, late
                frame = sys._current_frames().get(loop_thread)
                places[where(frame) if frame else "unknown"] += 1

    async def _report(self):
        now = time.monotonic()
        if not self.pending or (
            self.last_report is not None and now - self.last_report < REPORT_EVERY_SECONDS
        ):
            return
        freezes, self.pending = self.pending, []
        self.last_report = now
        seconds, place = max(freezes)
        await self.publish({
            "kind": "service_froze",
            "severity": "warning",
            "source": None,
            "title": f"The website stopped answering for {seconds:.1f} s",
            "detail": f"It was busy in: {place}. Freezes since the last report: {len(freezes)}.",
            "data": {"seconds": round(seconds, 1), "place": place, "count": len(freezes)},
        })

    def answered(self, what, seconds):
        """Note how long one answer took; only slow ones are kept."""
        if seconds >= SLOW_ANSWER_SECONDS:
            longest, count = self.slow.get(what, (0, 0))
            self.slow[what] = (max(longest, seconds), count + 1)

    async def _report_slow(self):
        now = time.monotonic()
        if not self.slow or (
            self.last_slow_report is not None
            and now - self.last_slow_report < REPORT_EVERY_SECONDS
        ):
            return
        slow, self.slow = self.slow, {}
        self.last_slow_report = now
        worst = sorted(slow.items(), key=lambda item: -item[1][0])[:5]
        await self.publish({
            "kind": "slow_answers",
            "severity": "info",
            "source": None,
            "title": f"Page data took up to {worst[0][1][0]:.1f} s to load",
            "detail": "; ".join(
                f"{what}: {longest:.1f} s ({count}×)" for what, (longest, count) in worst
            ) + ".",
            "data": {"slow": [[what, round(longest, 1), n] for what, (longest, n) in worst]},
        })
