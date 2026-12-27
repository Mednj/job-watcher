"""One Claude API call per incident: a short diagnosis for the administrator's page.

The app packs a small, fixed-size bundle (recent checks of the affected source, its
distinct errors, pacing, other sources, recent monitoring events) and sends it once,
with a fixed runbook, to a small model. No tools and no back-and-forth, so a diagnosis
costs a few thousand tokens.

Safety limits:
- The bundle is capped at MAX_BUNDLE_CHARS.
- At most `diagnosis_daily_cap` diagnoses per local day (default 20), one per incident.
  An empty answer is asked again once (at most three requests per diagnosis).
- CLAUDE_DIAGNOSIS=off disables it.
- The API key is read by the SDK from ANTHROPIC_API_KEY. This module only checks that
  the variable is set; it never reads, logs or stores its value.
- Without a key, or when the API refuses (no credit, rate limit), paging carries on
  without a diagnosis.
"""

import logging
import os
import time

from app.health import duration, local_now, source_name

logger = logging.getLogger(__name__)

# About 4 to 5k tokens. Haiku's price is flat up to 100k tokens; this stays far below.
MAX_BUNDLE_CHARS = 16000
# Room for the ~150-word answer with a wide margin; still under $0.001 per call.
MAX_OUTPUT_TOKENS = 2048
CHECKS_IN_BUNDLE = 50
REJECTED = "the Anthropic API rejected the request"
TIMEOUT_SECONDS = 60

RUNBOOK = """You are the on-call engineer for Job Watcher, a small Python service that scans \
job boards (LinkedIn, JobTeaser, HelloWork, Welcome to the Jungle, France Travail, company \
career sites) for saved searches and sends new offers to users' Telegram chats. The owner \
must never miss offers, so LinkedIn, JobTeaser and HelloWork must not stop.

You get one incident bundle and answer once. You cannot run commands or ask questions.

How the service works and known failure modes:
- Each source has its own worker. Requests to one source are spaced by a pacing gap \
(15 s default, LinkedIn 20 s, Workday company sites 300 s). HTTP 429 slows it down and sets a \
cooldown; repeated 429s mean the pace is too fast or the server IP is temporarily limited. \
The fix is waiting or a slower gap (LINKEDIN_REQUEST_GAP_SECONDS), never a bypass.
- HTTP 403 or 999 from LinkedIn, or a "challenge"/"captcha"/DataDome page, means the board \
is blocking automated access. Never suggest evading it. JobTeaser challenges are solved by \
the owner by hand in the dedicated browser viewer.
- JobTeaser is read through a dedicated Chromium (jobteaser-browser container) over CDP. \
"browser not reachable" right after a deploy is normal for under a minute; for longer it \
means the browser container is down. "did not load search results in time" or "page \
failed" usually means a stuck Chromium; restarting the browser container fixes it \
(the app may already have tried; see self-healing).
- HTTP 200 with 0 offers fetched for every search, or parser errors, after a period of \
normal results usually means the board changed its HTML or API: the parser needs a fix.
- Connection errors, DNS errors or timeouts on many sources at once point to the server's \
network, not to one board.
- Checks that are overdue with no error ("stalled") or no checks at all mean a stuck \
worker or a stuck app; the app restarts workers itself, otherwise restart the watcher.
- Every deploy restarts the app and the JobTeaser browser; failures in the first minutes \
after a restart are expected.

You are writing to the owner as their on-call teammate: first person ("I"), friendly \
and direct, plain text, under 90 words, no greeting (the app adds it), exactly these \
three lines:
What happened: what broke and since when, in one sentence. Use the times as given \
in the bundle (they are the owner's local time, HH:MM).
My read: the most likely cause, then "high", "medium" or "low" confidence, and the one \
or two facts from the bundle that support it.
What I'd do: what the owner should do now, or "nothing for now" if it should recover by \
itself, and when to worry. Name a concrete check or setting when there is one.
Do not invent facts that are not in the bundle."""


def key_present():
    return bool(os.getenv("ANTHROPIC_API_KEY", "").strip())


# Admin switch on the Monitoring page, kept in the database so it survives restarts and
# releases. Off means no request is sent to the Claude API, so no tokens are used.
SWITCH_KEY = "diagnosis_switch"


def admin_switch(store):
    return store.get_state(SWITCH_KEY, "on") != "off"


def set_admin_switch(store, on):
    store.set_state(SWITCH_KEY, "on" if on else "off")


def switched_on(store, settings):
    """Both the server setting (CLAUDE_DIAGNOSIS) and the admin switch are on."""
    return settings.diagnosis and admin_switch(store)


def enabled(settings, store=None):
    return (
        settings.diagnosis
        and (store is None or admin_switch(store))
        and settings.diagnosis_daily_cap > 0
        and key_present()
    )


def _day(settings, now):
    return local_now(settings.timezone, now).date().isoformat()


def used_today(store, settings, now=None):
    now = time.time() if now is None else now
    return int(store.get_state(f"diagnosis_count:{_day(settings, now)}", "0") or 0)


def status(store, settings, now=None):
    return {
        "enabled": enabled(settings, store),
        "switched_on": settings.diagnosis,
        "admin_switch": admin_switch(store),
        "key_configured": key_present(),
        "model": settings.diagnosis_model,
        "used_today": used_today(store, settings, now),
        "daily_cap": settings.diagnosis_daily_cap,
    }


def _clock(moment, zone="UTC"):
    return local_now(zone, moment).strftime("%H:%M:%S")


def _ago(moment, now):
    if not moment:
        return "never"
    return f"{duration(now - moment)} ago"


def build_bundle(store, monitor, incident, now, max_chars=MAX_BUNDLE_CHARS):
    """Plain-text incident summary, at most `max_chars` characters."""
    source = incident.get("source")
    zone = monitor.settings.timezone

    def clock(moment):
        return _clock(moment, zone)

    started = getattr(monitor.oncall, "started_at", None) if hasattr(monitor, "oncall") else None
    head = [
        "INCIDENT",
        f"what: {incident['title']}",
        f"down for: {duration(now - incident['since'])} "
        f"(since {clock(incident['since'])} local time); now {clock(now)} local time ({zone})",
        f"latest error: {incident.get('error') or 'none reported'}",
    ]
    if started:
        head.append(
            f"app last restarted (each deploy restarts it): {_ago(started, now)}"
        )
    if incident.get("healed"):
        head.append(f"self-healing already tried: {incident['healed']}")
    open_health = monitor.store.open_incidents()
    if open_health:
        head.append(
            "open health incidents: "
            + ", ".join(
                f"{source_name(key)} {value['kind']} since {clock(value['since'])}"
                for key, value in sorted(open_health.items())
            )
        )
    if source:
        pacing = monitor.source_status(source)
        head += [
            "",
            f"PACING {source_name(source)}: gap {round(pacing['gap_seconds'])} s, "
            f"status {pacing['pacing_status']}, next request "
            + (
                f"in {duration(pacing['next_request'] - now)}"
                if pacing["next_request"] > now else "now"
            ),
        ]
    sections = ["\n".join(head)]

    if source:
        stats = store.checks.summary(24, now=now, sources=[source])["sources"]
        if stats:
            row = stats[0]
            sections.append(
                f"{source_name(source).upper()} LAST 24 H: {row['checks']} checks, "
                f"{row['ok']} ok, {row['rate_limited']} HTTP 429, {row['blocked']} blocked, "
                f"{row['error']} errors; last ok {_ago(row['last_ok'], now)}\n"
                "distinct errors (count x error): "
                + ("; ".join(f"{count} x {error}" for error, count in row["top_errors"])
                   or "none")
            )

    others = [
        row for row in store.checks.summary(1, now=now)["sources"] if row["source"] != source
    ]
    if others:
        sections.append(
            "OTHER SOURCES LAST HOUR (source: checks, ok, last ok):\n"
            + "\n".join(
                f"{row['source']}: {row['checks']}, {row['ok']}, {_ago(row['last_ok'], now)}"
                for row in others[:25]
            )
        )

    events = monitor.store.monitor_events(0, 10)
    if events:
        sections.append(
            "RECENT MONITORING EVENTS (newest first):\n"
            + "\n".join(
                f"{clock(event['created_at'])} {event['kind']}: {event['title']}"
                for event in events
            )
        )

    checks_text = ""
    if source:
        lines = [
            f"{clock(row['at'])} p{row['page']} {row['outcome']}"
            + (f" HTTP {row['status_code']}" if row["status_code"] else "")
            + (f" {round(row['duration_ms'])}ms" if row["duration_ms"] is not None else "")
            + (f" fetched {row['fetched']} new {row['new']}" if row["fetched"] is not None else "")
            + (f" | {str(row['error'])[:160]}" if row["error"] else "")
            for row in store.checks.recent(source, CHECKS_IN_BUNDLE)
        ]
        header = f"LAST {len(lines)} CHECKS OF {source} (newest first, local times):"
        fixed = "\n\n".join(sections)
        room = max_chars - len(fixed) - len(header) - 4
        kept = []
        for line in lines:
            if room - len(line) - 1 < 0:
                break
            kept.append(line)
            room -= len(line) + 1
        checks_text = header + "\n" + "\n".join(kept)
        sections.insert(1, checks_text)

    return "\n\n".join(sections)[:max_chars]


async def diagnose(store, monitor, incident, now=None, client_factory=None):
    """Returns (text, None) or (None, reason). Never raises, never retries in a loop."""
    now = time.time() if now is None else now
    settings = monitor.settings
    if not settings.diagnosis:
        return None, "Claude diagnosis is switched off (CLAUDE_DIAGNOSIS=off)"
    if not admin_switch(store):
        return None, "Claude diagnosis is turned off on the Monitoring page"
    if not key_present():
        return None, "no ANTHROPIC_API_KEY on the server"
    day_key = f"diagnosis_count:{_day(settings, now)}"
    used = int(store.get_state(day_key, "0") or 0)
    if used >= settings.diagnosis_daily_cap:
        return None, f"daily limit of {settings.diagnosis_daily_cap} diagnoses reached"
    # Count the attempt first, so failures cannot loop past the cap.
    store.set_state(day_key, used + 1)
    bundle = build_bundle(store, monitor, incident, now)
    try:
        import anthropic
    except ImportError:
        return None, "the anthropic package is not installed"
    factory = client_factory or _client
    stop = None
    thinking_off = True
    for attempt in (1, 2):
        response, reason = await _ask(factory, settings, bundle, anthropic, thinking_off)
        if response is None and reason == REJECTED and thinking_off:
            # Should the model ever refuse "thinking disabled", ask once with defaults.
            thinking_off = False
            response, reason = await _ask(factory, settings, bundle, anthropic, False)
        if response is None:
            return None, reason
        stop = response.stop_reason
        usage = getattr(response, "usage", None)
        types = [getattr(block, "type", "?") for block in response.content]
        # Never the text itself: only what is needed to investigate an empty answer.
        # WARNING so it reaches the container log (app loggers below WARNING are not
        # printed); at most a few lines a day.
        logger.warning(
            "Claude diagnosis attempt %s: stop_reason=%s input_tokens=%s output_tokens=%s "
            "blocks=%s",
            attempt, stop, getattr(usage, "input_tokens", None),
            getattr(usage, "output_tokens", None), ",".join(types) or "none",
        )
        if stop == "refusal":
            return None, "Claude declined to answer"
        text = "\n".join(
            block.text for block in response.content if getattr(block, "type", "") == "text"
        ).strip()
        if text:
            if stop == "max_tokens":
                text += "\n(answer cut short)"
            return text[:2000], None
        # Empty answer: ask once more, the same request. Counted as one diagnosis.
    return None, f"Claude returned an empty answer twice (stop reason: {stop})"


async def _ask(factory, settings, bundle, anthropic, thinking_off=True):
    """One API request. Returns (response, None) or (None, reason)."""
    client = factory()
    request = {
        "model": settings.diagnosis_model,
        "max_tokens": MAX_OUTPUT_TOKENS,
        "system": RUNBOOK,
        "output_config": {"effort": "low"},
        "messages": [{"role": "user", "content": bundle}],
    }
    if thinking_off:
        # A short summary needs no extended thinking. With thinking on, the thinking
        # could use the whole output budget and leave no text: an empty answer.
        request["thinking"] = {"type": "disabled"}
    try:
        response = await client.messages.create(**request)
    except anthropic.AuthenticationError:
        return None, "the Anthropic API key was rejected"
    except anthropic.PermissionDeniedError:
        return None, "the Anthropic API key is not allowed to use this model"
    except anthropic.BadRequestError as exc:
        text = str(getattr(exc, "message", "")).casefold()
        if "credit" in text or "billing" in text:
            return None, "no Anthropic API credit left"
        logger.warning("Anthropic API rejected the diagnosis request: %s", text[:300])
        return None, REJECTED
    except anthropic.RateLimitError:
        return None, "the Anthropic API rate limit or spend limit was reached"
    except anthropic.APIStatusError as exc:
        return None, f"the Anthropic API answered HTTP {exc.status_code}"
    except anthropic.APIConnectionError:
        return None, "the Anthropic API could not be reached"
    except Exception:  # noqa: BLE001
        logger.error("Unexpected diagnosis error")
        return None, "unexpected error while asking Claude"
    finally:
        try:
            await client.close()
        except Exception:  # noqa: BLE001
            pass
    return response, None


def _client():
    import anthropic

    return anthropic.AsyncAnthropic(max_retries=1, timeout=TIMEOUT_SECONDS)
