import asyncio
import json
import logging
import time
from copy import copy
from types import SimpleNamespace

import httpx

from app import parsing
from app.checklog import classify
from app.config import Settings
from app.employer_catalog import EMPLOYERS, PAUSED
from app.employers import WORKDAY_FACETS, employer_accepts, shared_board, shares_query
from app.freezes import FreezeWatch
from app.health import HealthReporter
from app.models import SOURCES, SearchInput
from app.oncall import OnCall
from app.pacing import recovered, restricted
from app.prepared import Prepared
from app.sources import (
    LINKEDIN_COMPLETE_WINDOW,
    LINKEDIN_FIRST_BACKOFF,
    LINKEDIN_MAX_BACKOFF,
    LINKEDIN_WINDOW,
    SourceError,
    feed_accepts,
    feed_terms,
    fetch_jobs,
    linkedin_feed_query,
)
from app.store import Store
from app.telegram import (
    DONE_LABELS,
    DeliveryError,
    Telegram,
    alert_buttons,
    format_message,
    parse_callback,
)
from app.visitor_cookies import load_cookies, save_cookies

logger = logging.getLogger(__name__)

# One small request reads all of Station F: every minute is quick and still light.
STATIONF_GAP_SECONDS = 60
# Every Workday board is hosted by the same company, which limits them together. After a
# restart they are all due at once, so their first checks are spread out.
WORKDAY_START_STAGGER_SECONDS = 15
CHECKPOINT_SECONDS = 15

# Cut-short LinkedIn rounds kept for later; older ones are left to the 24 h sweep.
FEED_BACKLOG_MAX = 3


class Monitor:
    def __init__(self, store: Store, settings: Settings, fetcher=fetch_jobs):
        self.store, self.settings, self.fetcher = store, settings, fetcher
        self.tasks = []
        self.wake_delivery = asyncio.Event()
        self.client = None
        self.telegram_client = None
        self.callback_client = None
        self.update_offsets = {}
        self.telegram = None
        self.delivery_error = {}
        self.running = False
        self.telegram_gate = {}
        self.health = HealthReporter(self)
        self.oncall = OnCall(self)
        self.freezes = FreezeWatch(self.health.publish)
        self.prepared = Prepared(store)
        self.source_tasks = {}
        self.sleep = asyncio.sleep
        self.last_sweep = {}
        # LinkedIn feed: until when each search's offers were read, and 429s in a row.
        self.feed_covered = {}
        # Rounds a refusal cut short, oldest first: where to go on reading each one.
        self.feed_backlog = []
        self.linkedin_strikes = 0

    async def start(self):
        self.client = httpx.AsyncClient(
            timeout=self.settings.http_timeout,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; JobWatcher/0.1)",
                "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            },
        )
        load_cookies(self.store, self.client)
        self.telegram_client = httpx.AsyncClient(timeout=self.settings.http_timeout)
        self.telegram = Telegram(self.settings, self.telegram_client)
        self.running = True
        self.oncall.topic()  # Created once, here rather than when a page asks for it.
        parsing.start()
        self.load_workday_facets()
        self.stagger_workday_boards()
        self.source_tasks = {
            source: asyncio.create_task(self.source_loop(source)) for source in SOURCES
        }
        self.tasks = list(self.source_tasks.values())
        self.tasks.append(asyncio.create_task(self.delivery_loop()))
        self.store.checkpoint_elsewhere()
        self.tasks.append(asyncio.create_task(self.checkpoint_loop()))
        self.tasks.append(asyncio.create_task(self.prepare_loop()))
        if self.settings.telegram_buttons:
            # A separate client so button polling can never queue behind or delay alerts.
            self.callback_client = httpx.AsyncClient(timeout=10)
            self.tasks.append(asyncio.create_task(self.callback_loop()))
        if self.settings.health_alerts:
            self.tasks.append(asyncio.create_task(self.health_loop()))

    def reading(self, store):
        """This Monitor's live state for a page, with the page's own connection."""
        view = copy(self)
        view.store = store
        view.oncall = copy(self.oncall)
        view.oncall.monitor = view
        return view

    async def stop(self):
        self.running = False
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.oncall.close()
        parsing.stop()
        if self.client:
            await self.client.aclose()
        if self.telegram_client:
            await self.telegram_client.aclose()
        if self.callback_client:
            await self.callback_client.aclose()

    def workday_sources(self):
        return [s for s in SOURCES if EMPLOYERS.get(s, {}).get("kind") == "workday"]

    def stagger_workday_boards(self):
        """Spread the boards' first checks; a later cooldown already in place is kept."""
        now = time.time()
        for index, source in enumerate(self.workday_sources()):
            ready = now + index * WORKDAY_START_STAGGER_SECONDS
            if self.store.source_ready_at(source) < ready:
                self.store.set_source_ready(source, ready)

    def load_workday_facets(self):
        """Reuse the board filters learned before the restart.

        Without them, the first check of every board needs two requests instead of one.
        """
        try:
            for url, (filters, expires) in json.loads(
                self.store.get_state("workday_filters") or "{}"
            ).items():
                if {"france", "intern"} <= set(filters) and time.time() < float(expires):
                    WORKDAY_FACETS.setdefault(url, (filters, float(expires)))
        except (ValueError, TypeError, AttributeError):
            logger.warning("Ignored unreadable saved Workday filters")

    def save_workday_facets(self):
        value = json.dumps(WORKDAY_FACETS)
        if WORKDAY_FACETS and self.store.get_state("workday_filters") != value:
            self.store.set_state("workday_filters", value)

    async def scan(self, search):
        config = SearchInput.model_validate(search).for_source(
            search.get("source") or search["sources"][0]
        )
        start = time.perf_counter()
        window = (
            LINKEDIN_WINDOW.set(self.linkedin_window(search))
            if config.source == "linkedin"
            else None
        )
        try:
            # Whether this search has a stored first page to catch up to. Without one
            # (first scan, or the first after this upgrade) there is nothing to reach.
            has_baseline = self.store.has_seen(search["id"], config.source)
            jobs = await self.fetcher(self.client, config)
            elapsed = (time.perf_counter() - start) * 1000
            new = self.store.record_scan(search["id"], config, jobs, elapsed)
            save_cookies(self.store, config.source, self.client)
            if config.source == "linkedin":
                self.linkedin_strikes = 0
            self.store.checks.record(
                config.source, "ok", search_id=search["id"], duration_ms=elapsed,
                fetched=len(jobs), new=new,
            )
            if new:
                self.wake_delivery.set()
            if has_baseline:
                new += await self.read_more_pages(search, config, jobs)
            raw_keys = getattr(jobs, "raw_keys", None)
            if raw_keys is not None:
                self.store.mark_seen(search["id"], config.source, raw_keys)
            minimum = self.min_gap(config.source)
            pacing = self.store.source_pacing(config.source, minimum)
            # A restriction met on a further page keeps its cooldown and slower pacing.
            if pacing["cooldown_until"] <= time.time() and (
                config.source == "linkedin" or pacing["gap_seconds"] > minimum
            ):
                gap, successes = recovered(pacing["gap_seconds"], pacing["successes"], minimum)
                self.store.save_source_pacing(config.source, gap, successes, 0)
        except SourceError as exc:
            self.store.checks.record(
                config.source, classify(exc.status_code, str(exc)), search_id=search["id"],
                status_code=exc.status_code, error=f"{exc}{exc.detail}",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            current = self.store.search(search["id"])
            retry_after = exc.retry_after
            if config.source == "linkedin" and exc.status_code == 429:
                retry_after = self.linkedin_429_delay(retry_after)
            delay = max(retry_after or 0, config.interval_seconds * 2)
            if (
                current
                and current["enabled"]
                and config.source in current["sources"]
                and SearchInput.model_validate(current).for_source(config.source) == config
            ):
                delay = self.store.record_failure(
                    search["id"], str(exc), retry_after, config.source
                )
            # A platform restriction applies to all searches on that source.
            if retry_after:
                self.restrict_source(config.source, exc, delay)
            if exc.status_code != 429:
                self.reset_recovery(config.source)
        except Exception as exc:
            logger.error("Unexpected source error; search id=%s", search["id"])
            self.store.checks.record(
                config.source, "error", search_id=search["id"],
                error=f"Unexpected {type(exc).__name__}",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            self.reset_recovery(config.source)
            current = self.store.search(search["id"])
            if (
                current
                and current["enabled"]
                and config.source in current["sources"]
                and SearchInput.model_validate(current).for_source(config.source) == config
            ):
                self.store.record_failure(
                    search["id"],
                    "Unexpected source error; inspect the service",
                    source=config.source,
                )
        finally:
            if window is not None:
                LINKEDIN_WINDOW.reset(window)
            self.store.set_source_ready(
                config.source,
                max(
                    self.store.source_ready_at(config.source),
                    time.time() + self.source_status(config.source)["gap_seconds"],
                ),
            )

    def linkedin_group(self, chosen):
        """Every enabled LinkedIn search, from every account: the LinkedIn feed.

        One shared query serves them all; each search keeps only the listings its own
        keywords, contract, city and experience accept (feed_accepts). The query holds
        at most `linkedin_merge_max` terms, and a search needs none of its own when a
        wider one finds its offers (feed_terms). Searches left out go first next round.
        """
        if not self.settings.linkedin_merge:
            return []
        group = [
            s
            for s in self.store.searches_for_source("linkedin")
            if s["source"] == "linkedin" and s["enabled"]
        ]
        group.sort(key=lambda s: (s["id"] != chosen["id"], s["next_check"], s["id"]))
        terms, members = [], []
        for search in group:
            wider = feed_terms([*terms, SearchInput.model_validate(search)])
            if len(wider) > self.settings.linkedin_merge_max:
                continue
            terms = wider
            members.append(search)
        return members

    def shared_group(self, chosen):
        """Every enabled search, from every account, that one request to a company site
        can serve; a search it cannot serve goes alone. Empty for the other sources."""
        source = chosen["source"]
        if not shared_board(source):
            return []
        if not shares_query(SearchInput.model_validate(chosen).for_source(source)):
            return [chosen]
        return [
            s for s in self.store.searches_for_source(source)
            if s["source"] == source and s["enabled"]
            and shares_query(SearchInput.model_validate(s).for_source(source))
        ]

    def rounds(self, source):
        """Requests needed to check every search of a source once."""
        if source == "linkedin" and self.settings.linkedin_merge:
            return 1
        searches = self.store.searches_for_source(source)
        if not shared_board(source):
            return len(searches)
        shared = sum(
            shares_query(SearchInput.model_validate(s).for_source(source)) for s in searches
        )
        return len(searches) - max(0, shared - 1)

    async def scan_board(self, members):
        """One read of a company site for all `members`, each keeping its own matches.

        Newest offers come first, so reading stops at the first page every search already
        knows: page 1 in normal times, further back after an outage or for a new search.
        """
        source = members[0]["source"]
        configs = [SearchInput.model_validate(m).for_source(source) for m in members]
        ids = [m["id"] for m in members]
        note = f"shared {ids}"
        start = page_start = time.perf_counter()
        pages, candidates, raw_keys, complete, failure = 0, {}, [], False, None
        try:
            offset = 0
            while pages < self.settings.max_pages:
                if pages:
                    await self.sleep(self.settings.shared_board_page_gap)
                page_start = time.perf_counter()
                # Like every fetcher call, page 1 is asked for without an offset.
                page = await self.fetcher(self.client, configs[0], *([offset] if offset else []))
                pages += 1
                keys = list(getattr(page, "raw_keys", ()))
                candidates.update({j.key: j for j in getattr(page, "candidates", page)})
                self.store.checks.record(
                    source, "ok", page=pages, fetched=len(getattr(page, "candidates", page)),
                    duration_ms=(time.perf_counter() - page_start) * 1000, error=note,
                )
                if (
                    not getattr(page, "has_more", False)
                    or set(keys) <= set(raw_keys)  # Past the end, a board repeats page 1.
                    or all(self.store.seen_any(i, source, keys) for i in ids)
                ):
                    raw_keys += keys
                    break
                raw_keys += keys
                offset = page.next_offset
            complete = True
        except SourceError as exc:
            failure = exc
            self.store.checks.record(
                source, classify(exc.status_code, str(exc)), page=pages + 1,
                status_code=exc.status_code, error=f"{exc} ({note})",
                duration_ms=(time.perf_counter() - page_start) * 1000,
            )
        except Exception as exc:
            logger.error("Unexpected error on a company site; source=%s", source)
            failure = SourceError("Unexpected source error; inspect the service")
            self.store.checks.record(
                source, "error", error=f"Unexpected {type(exc).__name__} ({note})",
                duration_ms=(time.perf_counter() - page_start) * 1000,
            )
        self.save_workday_facets()
        found = 0
        if pages:  # Offers read before a failure on a later page still count.
            elapsed = (time.perf_counter() - start) * 1000
            for member, config in zip(members, configs):
                matched = [job for job in candidates.values() if employer_accepts(job, config)]
                found += self.store.record_scan(member["id"], config, matched, elapsed)
                if complete:  # Otherwise the next round reads the missing pages again.
                    self.store.mark_seen(member["id"], source, raw_keys)
        if found:
            self.wake_delivery.set()
        if failure:
            delay = max(failure.retry_after or 0, self.min_gap(source))
            if not pages:
                for member in members:
                    delay = max(delay, self.store.record_failure(
                        member["id"], str(failure), failure.retry_after, source
                    ))
            if failure.retry_after:
                self.restrict_source(source, failure, delay)
            if failure.status_code != 429:
                self.reset_recovery(source)
        else:
            minimum = self.min_gap(source)
            pacing = self.store.source_pacing(source, minimum)
            if pacing["cooldown_until"] <= time.time() and pacing["gap_seconds"] > minimum:
                gap, successes = recovered(pacing["gap_seconds"], pacing["successes"], minimum)
                self.store.save_source_pacing(source, gap, successes, 0)
        self.store.set_source_ready(
            source,
            max(
                self.store.source_ready_at(source),
                time.time() + self.source_status(source)["gap_seconds"],
            ),
        )

    async def report_sweep_misses(self, keys, window_seconds):
        """The 24 h sweep found offers the short windows never returned: log it."""
        logger.warning("LinkedIn sweep found %s offers the feed missed", len(keys))
        self.store.checks.record(
            "linkedin", "ok", error=f"sweep found {len(keys)} missed: {', '.join(keys[:10])}"
        )
        await self.health.publish({
            "kind": "linkedin_sweep_missed",
            "severity": "warning",
            "source": "linkedin",
            "title": f"LinkedIn sweep found {len(keys)} offer(s) the fast checks missed",
            "detail": "They were alerted now. If this repeats, the short window or the "
            "request budget is too tight.",
            "data": {"keys": keys[:50], "window_seconds": window_seconds},
        })

    def linkedin_429_delay(self, retry_after):
        """Seconds to wait after a LinkedIn 429: 10, 20, then 30 minutes.

        Retrying every 5 minutes kept LinkedIn's block going (check log, 2026-12-15),
        so each 429 in a row doubles the wait. A success resets the count.
        """
        self.linkedin_strikes += 1
        backoff = min(
            LINKEDIN_MAX_BACKOFF, LINKEDIN_FIRST_BACKOFF * 2 ** (self.linkedin_strikes - 1)
        )
        return max(1, retry_after or 0, backoff)

    def feed_window(self, members, now):
        """(seconds, sweep) for the next shared LinkedIn query.

        The window covers everything since the last round that got an answer, for the
        member waiting longest, plus a 2 minute overlap, never less than
        `linkedin_window`. It therefore follows the request pace by itself, and
        stretches when page 1 is refused; later pages go to read_backlog. Every
        `linkedin_sweep` seconds, or when nothing is known, a 24 h sweep runs instead.
        """
        for member in members:
            # After a restart, or for a new search: go back to its last success.
            if member["id"] not in self.feed_covered and member.get("last_success"):
                self.feed_covered[member["id"]] = member["last_success"]
        known = [self.feed_covered.get(m["id"]) for m in members]
        covered = min(known) if known and all(known) else None
        last_sweep = self.last_sweep.setdefault("feed", now)
        if covered is None or now - last_sweep >= self.settings.linkedin_sweep:
            return 86400, True
        return int(min(86400, max(self.settings.linkedin_window, now - covered + 120))), False

    async def scan_group(self, members):
        """The LinkedIn feed: one query for every LinkedIn search, filtered here.

        Keywords are joined with OR (see linkedin_feed_query); contract, city and
        experience that differ between searches are checked on our side by
        feed_accepts. A short window is read to its last page because LinkedIn
        orders results by relevance, not date. The sweep reads up to
        `linkedin_sweep_pages` pages of the last 24 h and reports any offer the short
        windows missed.
        """
        configs = [SearchInput.model_validate(m).for_source("linkedin") for m in members]
        feed = linkedin_feed_query(configs)
        now = time.time()
        window_seconds, sweep = self.feed_window(members, now)
        if sweep:
            self.last_sweep["feed"] = now
        token = LINKEDIN_WINDOW.set(window_seconds)
        max_pages = self.settings.linkedin_sweep_pages if sweep else self.settings.max_pages
        ids = [m["id"] for m in members]
        note = f"{'sweep' if sweep else 'feed'} {window_seconds}s {ids}"
        start = time.perf_counter()
        pages, complete, refused = [], False, False
        next_gap = None
        try:
            page = await self.fetcher(self.client, feed)
            pages.append(page)
            self.store.checks.record(
                "linkedin", "ok", duration_ms=(time.perf_counter() - start) * 1000,
                fetched=len(getattr(page, "candidates", page)), error=note,
            )
            complete = not getattr(page, "has_more", False)
            while not complete and len(pages) < max_pages:
                # Pages of one round follow shortly; rounds keep the long gap.
                await self.sleep(self.settings.linkedin_page_gap)
                page_start = time.perf_counter()
                try:
                    page = await self.fetcher(self.client, feed, page.next_offset)
                except SourceError as exc:
                    refused = True
                    self.store.checks.record(
                        "linkedin", classify(exc.status_code, str(exc)),
                        page=len(pages) + 1, status_code=exc.status_code,
                        error=f"{exc} ({note})",
                        duration_ms=(time.perf_counter() - page_start) * 1000,
                    )
                    if exc.status_code == 429:
                        delay = self.linkedin_429_delay(exc.retry_after)
                        self.restrict_source("linkedin", exc, delay)
                    elif exc.retry_after:
                        self.restrict_source("linkedin", exc, max(1, exc.retry_after))
                    break
                if not page.raw_keys or set(page.raw_keys) <= {
                    k for p in pages for k in p.raw_keys
                }:
                    complete = True
                    break
                pages.append(page)
                self.store.checks.record(
                    "linkedin", "ok", page=len(pages),
                    duration_ms=(time.perf_counter() - page_start) * 1000,
                    fetched=len(getattr(page, "candidates", page)), error=note,
                )
                complete = not getattr(page, "has_more", False)
            requests = len(pages) + (complete and page is not pages[-1])
            elapsed = (time.perf_counter() - start) * 1000
            candidates = {job.key: job for p in pages for job in getattr(p, "candidates", p)}
            raw_keys = [k for p in pages for k in getattr(p, "raw_keys", ())]
            found, new_keys = 0, set()
            for member, config in zip(members, configs):
                was_known = member.get("last_success")
                matched = [
                    job for job in candidates.values() if feed_accepts(job, config, feed)
                ]
                if sweep and was_known:
                    fresh = [
                        job.key for job in matched
                        if not self.store.seen_any(member["id"], "linkedin", [job.key])
                    ]
                    new_keys.update(fresh)
                found += self.store.record_scan(member["id"], config, matched, elapsed)
                if raw_keys:
                    self.store.mark_seen(member["id"], "linkedin", raw_keys)
            if found:
                self.wake_delivery.set()
            # An answered round moves the next window forward, even one that reached the
            # page limit: LinkedIn sorts by relevance, so a longer window returns the
            # same top results again, never completes, and used to grow to 24 h
            # (2026-12-29). Pages lost to a refusal are read later from where it
            # stopped (read_backlog). The sweep looks for other leftovers; it reads only
            # part of its 24 h, so it counts only when it reached the end.
            if complete or not sweep:
                for member in members:
                    self.feed_covered[member["id"]] = now
            if refused and not sweep:
                self.feed_backlog.append({
                    "since": now - window_seconds, "offset": pages[-1].next_offset,
                    "feed": feed, "ids": ids, "pages": len(pages),
                })
                del self.feed_backlog[:-FEED_BACKLOG_MAX]
            if sweep and new_keys:
                await self.report_sweep_misses(sorted(new_keys), window_seconds)
            self.linkedin_strikes = 0
            minimum = self.min_gap("linkedin")
            pacing = self.store.source_pacing("linkedin", minimum)
            if pacing["cooldown_until"] <= time.time():
                gap, successes = recovered(pacing["gap_seconds"], pacing["successes"], minimum)
                self.store.save_source_pacing("linkedin", gap, successes, 0)
            if complete and not sweep:
                await self.read_backlog(max_pages - requests)
        except SourceError as exc:
            self.store.checks.record(
                "linkedin", classify(exc.status_code, str(exc)), status_code=exc.status_code,
                error=f"{exc} ({note})",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            retry_after = exc.retry_after
            if exc.status_code == 429:
                retry_after = self.linkedin_429_delay(retry_after)
            delay = 0
            for member in members:
                delay = max(
                    delay,
                    self.store.record_failure(member["id"], str(exc), retry_after, "linkedin"),
                )
            if retry_after:
                self.restrict_source("linkedin", exc, max(delay, retry_after))
            if exc.status_code != 429:
                self.reset_recovery("linkedin")
        except Exception as exc:
            logger.error("Unexpected LinkedIn feed error; searches=%s", ids)
            self.store.checks.record(
                "linkedin", "error", error=f"Unexpected {type(exc).__name__} ({note})",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            self.reset_recovery("linkedin")
            for member in members:
                self.store.record_failure(
                    member["id"], "Unexpected source error; inspect the service", source="linkedin"
                )
        except asyncio.CancelledError:
            # A restart cut this check short and nothing was saved: waiting the whole
            # 30 minute gap would lose it, so it is asked for again soon after start-up.
            next_gap = self.settings.source_gap
            raise
        finally:
            LINKEDIN_WINDOW.reset(token)
            if next_gap is None:
                next_gap = self.source_status("linkedin")["gap_seconds"]
            self.store.set_source_ready(
                "linkedin",
                max(self.store.source_ready_at("linkedin"), time.time() + next_gap),
            )

    async def read_backlog(self, budget):
        """Go on with rounds LinkedIn cut short, newest first, from the page it refused.

        Uses only the pages the current round left unread, so a round never sends more
        requests than before. Offers posted since push older ones to later positions, so
        going on from the saved offset can repeat an offer but does not jump over one.
        """
        while self.feed_backlog and budget > 0:
            item = self.feed_backlog[-1]
            window = int(time.time() - item["since"]) + 1
            rows = {s["id"]: s for s in self.store.searches_for_source("linkedin")
                    if s["enabled"]}
            members = [rows[i] for i in item["ids"] if i in rows]
            if window >= 86400 or not members:
                self.feed_backlog.pop()
                continue
            await self.sleep(self.settings.linkedin_page_gap)
            budget -= 1
            note = f"feed {window}s {item['ids']} continued"
            number, start = item["pages"] + 1, time.perf_counter()
            token = LINKEDIN_WINDOW.set(window)
            try:
                page = await self.fetcher(self.client, item["feed"], item["offset"])
            except SourceError as exc:
                self.store.checks.record(
                    "linkedin", classify(exc.status_code, str(exc)), page=number,
                    status_code=exc.status_code, error=f"{exc} ({note})",
                    duration_ms=(time.perf_counter() - start) * 1000,
                )
                if exc.status_code == 429:
                    delay = self.linkedin_429_delay(exc.retry_after)
                    self.restrict_source("linkedin", exc, delay)
                elif exc.retry_after:
                    self.restrict_source("linkedin", exc, max(1, exc.retry_after))
                return
            finally:
                LINKEDIN_WINDOW.reset(token)
            elapsed = (time.perf_counter() - start) * 1000
            candidates = getattr(page, "candidates", page)
            self.store.checks.record(
                "linkedin", "ok", page=number, duration_ms=elapsed,
                fetched=len(candidates), error=note,
            )
            found = 0
            for member in members:
                config = SearchInput.model_validate(member).for_source("linkedin")
                matched = [job for job in candidates if feed_accepts(job, config, item["feed"])]
                found += self.store.record_scan(member["id"], config, matched, elapsed)
                if page.raw_keys:
                    self.store.mark_seen(member["id"], "linkedin", page.raw_keys)
            if found:
                self.wake_delivery.set()
            if not page.has_more:
                self.feed_backlog.pop()
                continue
            item["offset"], item["pages"] = page.next_offset, number

    def linkedin_window(self, search):
        """Seconds of LinkedIn history to ask for on this scan.

        Normally the last `linkedin_window` seconds (15 min), read to the last page.
        After an outage, a restart or a cooldown, the window stretches to cover the
        time since this search's last successful check. Every `linkedin_sweep`
        seconds a 24 h sweep catches anything the short windows could have missed.
        """
        now = time.time()
        base = self.settings.linkedin_window
        last_ok = search.get("last_success")
        # The first sweep comes one interval after start-up, not in a burst at boot.
        last_sweep = self.last_sweep.setdefault(search["id"], now)
        if not last_ok or now - last_sweep >= self.settings.linkedin_sweep:
            self.last_sweep[search["id"]] = now
            return 86400
        return int(min(86400, max(base, now - last_ok + 120)))

    def min_gap(self, source):
        """Normal pace of a source: the shared gap, or a slower floor where needed."""
        if source == "linkedin":
            # Spread a fixed hourly budget evenly: LinkedIn blocks bursts, not just rates.
            return max(
                self.settings.source_gap,
                self.settings.linkedin_gap,
                3600 / self.settings.linkedin_budget,
            )
        if source == "stationf":
            return max(self.settings.source_gap, STATIONF_GAP_SECONDS)
        if shared_board(source):
            return max(self.settings.source_gap, self.settings.shared_board_gap)
        return self.settings.source_gap

    def reset_recovery(self, source):
        """Any failure restarts the count of consecutive successes needed to speed up."""
        minimum = self.min_gap(source)
        pacing = self.store.source_pacing(source, minimum)
        if source == "linkedin" or pacing["gap_seconds"] > minimum:
            self.store.save_source_pacing(
                source, pacing["gap_seconds"], 0, pacing["cooldown_until"]
            )

    def restrict_source(self, source, exc, delay):
        ready = max(self.store.source_ready_at(source), time.time() + delay)
        self.store.set_source_ready(source, ready)
        if exc.status_code in (403, 429, 999):
            # Every source, not only LinkedIn, slows down after "too many requests" or a
            # refusal: going straight back to the normal pace invites the next block.
            minimum = self.min_gap(source)
            pacing = self.store.source_pacing(source, minimum)
            gap = restricted(pacing["gap_seconds"], minimum)
            self.store.save_source_pacing(source, gap, 0, ready)

    async def read_more_pages(self, search, config, page):
        """Keep reading result pages until reaching listings this search already saw.

        Normally the first page already overlaps the previous scan and nothing more is
        requested. After downtime, a restriction or a burst of publications, the first
        page can be entirely new: then older pages may hold offers that were never seen.
        Each extra request waits for the source's normal gap, so pacing is unchanged.
        Errors on extra pages never fail the scan; the first page is already recorded.
        """
        new, pages, seen_now = 0, 1, set(getattr(page, "raw_keys", ()))
        reached = self.store.seen_any(search["id"], config.source, seen_now)
        # A short LinkedIn window is not in date order but is small: read all of it.
        complete = (
            config.source == "linkedin" and LINKEDIN_WINDOW.get() <= LINKEDIN_COMPLETE_WINDOW
        )
        while (
            getattr(page, "has_more", False)
            and pages < self.settings.max_pages
            and (complete or not reached)
        ):
            await self.sleep(self.source_status(config.source)["gap_seconds"])
            start = time.perf_counter()
            try:
                page = await self.fetcher(self.client, config, page.next_offset)
            except SourceError as exc:
                self.store.checks.record(
                    config.source, classify(exc.status_code, str(exc)), search_id=search["id"],
                    page=pages + 1, status_code=exc.status_code, error=str(exc),
                    duration_ms=(time.perf_counter() - start) * 1000,
                )
                if exc.retry_after:
                    self.restrict_source(config.source, exc, max(1, exc.retry_after))
                logger.warning("Stopped reading further pages; source=%s", config.source)
                break
            except Exception:
                logger.error("Unexpected error on a further page; source=%s", config.source)
                break
            raw_keys = set(getattr(page, "raw_keys", ()))
            if not raw_keys or raw_keys <= seen_now:
                break  # Empty page, or the source ignored the offset.
            seen_now |= raw_keys
            pages += 1
            reached = self.store.seen_any(search["id"], config.source, raw_keys)
            elapsed = (time.perf_counter() - start) * 1000
            found = self.store.record_scan(search["id"], config, page, elapsed)
            self.store.checks.record(
                config.source, "ok", search_id=search["id"], page=pages,
                duration_ms=elapsed, fetched=len(page), new=found,
            )
            if found:
                new += found
                self.wake_delivery.set()
            self.store.mark_seen(search["id"], config.source, page.raw_keys)
        if pages > 1:
            logger.info(
                "Read %s result pages; source=%s search id=%s new=%s",
                pages, config.source, search["id"], new,
            )
        return new

    def source_status(self, source):
        minimum = self.min_gap(source)
        pacing = self.store.source_pacing(source, minimum)
        cooldown = pacing["cooldown_until"]
        return {
            "source": source,
            "next_request": max(self.store.source_ready_at(source), cooldown),
            "gap_seconds": pacing["gap_seconds"],
            "cooldown_until": cooldown,
            "pacing_status": (
                "cooling_down" if cooldown > time.time()
                else "recovering" if pacing["gap_seconds"] > minimum
                else "normal"
            ),
        }

    async def source_loop(self, source):
        while True:
            try:
                now = time.time()
                # Cheap checks first: loading every search is the costly part.
                candidates = [
                    s
                    for s in self.store.searches_for_source(source)
                    if s["source"] == source and s["enabled"] and s["next_check"] <= now
                ] if (
                    source not in PAUSED
                    and self.store.source_due(source, now)
                    and self.source_status(source)["next_request"] <= now
                ) else []
                if candidates:
                    chosen = min(candidates, key=lambda s: (s["next_check"], s["id"]))
                    group = self.linkedin_group(chosen) if source == "linkedin" else []
                    board_group = self.shared_group(chosen)
                    if group:
                        await self.scan_group(group)
                    elif board_group:
                        await self.scan_board(board_group)
                    else:
                        await self.scan(chosen)
            except Exception:
                logger.error("Source worker error; source=%s", source)
            await asyncio.sleep(0.5)

    def bot_for(self, user_id, telegram_token="", telegram_chat_id="", client=None):
        if not telegram_token and user_id == 1:
            return Telegram(self.settings, client) if client else self.telegram
        return Telegram(
            SimpleNamespace(
                telegram_token=telegram_token,
                telegram_chat_id=telegram_chat_id,
                telegram_configured=bool(telegram_token and telegram_chat_id),
            ),
            client or self.telegram_client,
        )

    def restart_source_worker(self, source):
        """Self-healing: replace a dead or stuck source worker. Returns True if done."""
        if not self.running or source not in self.source_tasks:
            return False
        old = self.source_tasks[source]
        if not old.done():
            old.cancel()
        new = asyncio.create_task(self.source_loop(source))
        self.source_tasks[source] = new
        self.tasks = [new if task is old else task for task in self.tasks]
        logger.warning("Restarted source worker; source=%s", source)
        return True

    async def checkpoint_loop(self):
        while True:
            await asyncio.sleep(CHECKPOINT_SECONDS)
            try:
                await asyncio.to_thread(self.store.checkpoint)
            except Exception:
                logger.exception("Database checkpoint failed; it will be tried again")

    async def prepare_loop(self):
        while True:
            pause = 60
            try:
                spent, pause = await asyncio.to_thread(self.prepared.prepare)
                self.freezes.answered("Monitoring reports, in the background", spent)
            except Exception:
                logger.exception("Monitoring reports could not be prepared; trying again")
            await asyncio.sleep(pause)

    async def health_loop(self):
        while True:
            await asyncio.sleep(60)
            try:
                await self.health.check()
            except Exception:
                logger.error("Health check error")
            try:
                await self.oncall.tick()
            except Exception:
                logger.error("On-call paging error")

    async def deliver_one(self, job):
        start = time.perf_counter()
        user_id = job.get("user_id", 1)
        telegram_token = job.get("telegram_token", "")
        telegram_chat_id = job.get("telegram_chat_id", "")
        personal_bot = self.bot_for(user_id, telegram_token, telegram_chat_id)
        try:
            try:
                names = self.store.job_search_names(user_id, [job["key"]])
            except Exception:  # Context is optional; never hold an alert back for it.
                names = {}
            job["matched_searches"] = names.get(job["key"], [])
            buttons = (
                alert_buttons(job["job_id"])
                if self.settings.telegram_buttons and job.get("job_id")
                else None
            )
            message_id = await personal_bot.send(format_message(job), buttons)
            self.store.delivery_sent(
                job["user_id"], job["key"], (time.perf_counter() - start) * 1000
            )
            self.delivery_error.pop(job["user_id"], None)
            self.telegram_gate[job["user_id"]] = time.time() + 1.05
            if job.get("priority"):
                await personal_bot.pin(message_id)
        except DeliveryError as exc:
            delay = max(exc.retry_after or 0, min(3600, 2 ** min(job["attempts"] + 1, 10)))
            self.store.delivery_failed(job["user_id"], job["key"], str(exc), delay, exc.permanent)
            self.delivery_error[job["user_id"]] = str(exc)
            # Slow or invalid bot credentials must not trigger a burst for every queued job.
            self.telegram_gate[job["user_id"]] = time.time() + (60 if exc.permanent else delay)

    async def delivery_loop(self):
        while True:
            try:
                job = self.store.next_delivery(configured_only=True)
                if job and time.time() >= self.telegram_gate.get(job["user_id"], 0):
                    await self.deliver_one(job)
                    continue
            except Exception:
                logger.error("Unexpected notification worker error")
            self.wake_delivery.clear()
            try:
                await asyncio.wait_for(self.wake_delivery.wait(), timeout=0.5)
            except TimeoutError:
                pass

    async def callback_loop(self):
        """Poll each account's bot for alert-button taps (short polls, every few seconds)."""
        while True:
            try:
                for user in self.store.bot_users():
                    await self.poll_buttons(user)
            except Exception:
                logger.error("Telegram button worker error")
            await self.sleep(3)

    async def poll_buttons(self, user):
        bot = self.bot_for(
            user["id"], user["telegram_token"], user["telegram_chat_id"], self.callback_client
        )
        if not bot.settings.telegram_configured:
            return
        offset = self.update_offsets.get(user["id"])
        for update in await bot.updates(offset):
            self.update_offsets[user["id"]] = update["update_id"] + 1
            query = update.get("callback_query")
            if query:
                await self.handle_button(user["id"], bot, query)

    async def handle_button(self, user_id, bot, query):
        message = query.get("message") or {}
        chat_id = str((message.get("chat") or {}).get("id", ""))
        parsed = parse_callback(query.get("data"))
        job = parsed and self.store.alert_job(user_id, parsed[1])
        # Only taps from this account's own chat on its own alerts are honored.
        if not parsed or not job or chat_id != str(bot.settings.telegram_chat_id):
            await bot.call("answerCallbackQuery", {
                "callback_query_id": query.get("id"),
                "text": "This alert is no longer available.",
            })
            return
        action = parsed[0]
        if action == "applied":
            self.store.set_applied(job["key"], True, user_id)
        elif action == "not_relevant":
            self.store.set_feedback(job["key"], "not_relevant", user_id)
        elif action == "block":
            self.store.ban_recruiter(job["company"], user_id)
        await bot.call("answerCallbackQuery", {
            "callback_query_id": query.get("id"), "text": DONE_LABELS[action],
        })
        if message.get("message_id"):
            await bot.call("editMessageReplyMarkup", {
                "chat_id": chat_id,
                "message_id": message["message_id"],
                "reply_markup": {"inline_keyboard": [[
                    {"text": DONE_LABELS[action], "callback_data": "done"}
                ]]},
            })
