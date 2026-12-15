import asyncio
import logging
import time
from types import SimpleNamespace

import httpx

from app.checklog import classify
from app.config import Settings
from app.employer_catalog import EMPLOYERS
from app.health import HealthReporter
from app.models import SOURCES, SearchInput, normalize
from app.oncall import OnCall
from app.pacing import recovered, restricted
from app.sources import (
    LINKEDIN_COMPLETE_WINDOW,
    LINKEDIN_WINDOW,
    SourceError,
    fetch_jobs,
    merged_keywords,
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

logger = logging.getLogger(__name__)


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
        self.source_tasks = {}
        self.sleep = asyncio.sleep
        self.last_sweep = {}

    async def start(self):
        self.client = httpx.AsyncClient(
            timeout=self.settings.http_timeout,
            follow_redirects=True,
            headers={
                "User-Agent": "Mozilla/5.0 (compatible; JobWatcher/0.1)",
                "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
            },
        )
        self.telegram_client = httpx.AsyncClient(timeout=self.settings.http_timeout)
        self.telegram = Telegram(self.settings, self.telegram_client)
        self.running = True
        self.source_tasks = {
            source: asyncio.create_task(self.source_loop(source)) for source in SOURCES
        }
        self.tasks = list(self.source_tasks.values())
        self.tasks.append(asyncio.create_task(self.delivery_loop()))
        if self.settings.telegram_buttons:
            # A separate client so button polling can never queue behind or delay alerts.
            self.callback_client = httpx.AsyncClient(timeout=10)
            self.tasks.append(asyncio.create_task(self.callback_loop()))
        if self.settings.health_alerts:
            self.tasks.append(asyncio.create_task(self.health_loop()))

    async def stop(self):
        self.running = False
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        await self.oncall.close()
        if self.client:
            await self.client.aclose()
        if self.telegram_client:
            await self.telegram_client.aclose()
        if self.callback_client:
            await self.callback_client.aclose()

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
                status_code=exc.status_code, error=str(exc),
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            current = self.store.search(search["id"])
            retry_after = exc.retry_after
            if config.source == "linkedin" and exc.status_code == 429:
                retry_after = max(1, retry_after if retry_after is not None else 300)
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
        """Enabled LinkedIn searches (any account) that one merged query can serve.

        LinkedIn already filters only roughly; every search keeps only the listings
        its own title matching accepts, so merging keywords loses nothing as long as
        the merged window is read completely (see scan_group).
        """
        if not self.settings.linkedin_merge:
            return []

        def key(search):
            return (
                normalize(search.get("location") or "France"),
                search.get("contract") or "any",
                search.get("experience") or "any",
            )

        group = [
            s
            for s in self.store.searches_for_source("linkedin")
            if s["source"] == "linkedin" and s["enabled"] and key(s) == key(chosen)
        ]
        group.sort(key=lambda s: (s["id"] != chosen["id"], s["next_check"], s["id"]))
        return group[: self.settings.linkedin_merge_max]

    async def scan_group(self, members):
        """One LinkedIn query for several searches, then each keeps its own matches."""
        configs = [
            SearchInput.model_validate(m).for_source("linkedin") for m in members
        ]
        merged = configs[0].model_copy(update={"keywords": merged_keywords(configs)})
        window_seconds = max(self.linkedin_window(m) for m in members)
        token = LINKEDIN_WINDOW.set(window_seconds)
        complete = window_seconds <= LINKEDIN_COMPLETE_WINDOW
        ids = [m["id"] for m in members]
        start = time.perf_counter()
        pages = []
        try:
            page = await self.fetcher(self.client, merged)
            pages.append(page)
            self.store.checks.record(
                "linkedin", "ok", duration_ms=(time.perf_counter() - start) * 1000,
                fetched=len(getattr(page, "candidates", page)), error=f"merged {ids}",
            )
            # A short window is small but unordered: read all of it. A long one (sweep,
            # after an outage) stops once every search has already seen a listing.
            while getattr(page, "has_more", False) and len(pages) < self.settings.max_pages:
                if not complete and all(
                    self.store.seen_any(m["id"], "linkedin", page.raw_keys) for m in members
                ):
                    break
                await self.sleep(self.source_status("linkedin")["gap_seconds"])
                page_start = time.perf_counter()
                try:
                    page = await self.fetcher(self.client, merged, page.next_offset)
                except SourceError as exc:
                    self.store.checks.record(
                        "linkedin", classify(exc.status_code, str(exc)),
                        page=len(pages) + 1, status_code=exc.status_code, error=str(exc),
                        duration_ms=(time.perf_counter() - page_start) * 1000,
                    )
                    if exc.retry_after:
                        self.restrict_source("linkedin", exc, max(1, exc.retry_after))
                    break
                if not page.raw_keys or set(page.raw_keys) <= {
                    k for p in pages for k in p.raw_keys
                }:
                    break
                pages.append(page)
                self.store.checks.record(
                    "linkedin", "ok", page=len(pages),
                    duration_ms=(time.perf_counter() - page_start) * 1000,
                    fetched=len(getattr(page, "candidates", page)), error=f"merged {ids}",
                )
            elapsed = (time.perf_counter() - start) * 1000
            candidates = {
                job.key: job for p in pages for job in getattr(p, "candidates", p)
            }
            raw_keys = [k for p in pages for k in getattr(p, "raw_keys", ())]
            found = 0
            for member, config in zip(members, configs):
                matched = [job for job in candidates.values() if job.match_tier(config)]
                found += self.store.record_scan(member["id"], config, matched, elapsed)
                if raw_keys:
                    self.store.mark_seen(member["id"], "linkedin", raw_keys)
            if found:
                self.wake_delivery.set()
            minimum = self.min_gap("linkedin")
            pacing = self.store.source_pacing("linkedin", minimum)
            if pacing["cooldown_until"] <= time.time():
                gap, successes = recovered(pacing["gap_seconds"], pacing["successes"], minimum)
                self.store.save_source_pacing("linkedin", gap, successes, 0)
        except SourceError as exc:
            self.store.checks.record(
                "linkedin", classify(exc.status_code, str(exc)), status_code=exc.status_code,
                error=f"{exc} (merged {ids})",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            retry_after = exc.retry_after
            if exc.status_code == 429:
                retry_after = max(1, retry_after if retry_after is not None else 300)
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
            logger.error("Unexpected merged LinkedIn error; searches=%s", ids)
            self.store.checks.record(
                "linkedin", "error", error=f"Unexpected {type(exc).__name__} (merged {ids})",
                duration_ms=(time.perf_counter() - start) * 1000,
            )
            self.reset_recovery("linkedin")
            for member in members:
                self.store.record_failure(
                    member["id"], "Unexpected source error; inspect the service", source="linkedin"
                )
        finally:
            LINKEDIN_WINDOW.reset(token)
            self.store.set_source_ready(
                "linkedin",
                max(
                    self.store.source_ready_at("linkedin"),
                    time.time() + self.source_status("linkedin")["gap_seconds"],
                ),
            )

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
        missed = now - last_ok
        if missed + 120 <= base:
            return base
        return int(min(86400, missed + 300))

    def min_gap(self, source):
        """Normal pace of a source: the shared gap, or a slower floor where needed."""
        if source == "linkedin":
            return max(self.settings.source_gap, self.settings.linkedin_gap)
        if EMPLOYERS.get(source, {}).get("kind") == "workday":
            return max(self.settings.source_gap, self.settings.workday_gap)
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
        if exc.status_code == 429:
            # Every source, not only LinkedIn, slows down after "too many requests".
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
                candidates = [
                    s
                    for s in self.store.searches_for_source(source)
                    if s["source"] == source and s["enabled"] and s["next_check"] <= now
                ]
                if candidates and self.source_status(source)["next_request"] <= now:
                    chosen = min(candidates, key=lambda s: (s["next_check"], s["id"]))
                    group = self.linkedin_group(chosen) if source == "linkedin" else []
                    if len(group) > 1:
                        await self.scan_group(group)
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
