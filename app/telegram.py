import html
import re
import time

import httpx

from app.config import Settings
from app.employer_catalog import EMPLOYERS
from app.publication import publication_time


class DeliveryError(Exception):
    def __init__(self, message, retry_after=None, permanent=False):
        super().__init__(message)
        self.retry_after = retry_after
        self.permanent = permanent


SOURCE_NAMES = {
    "linkedin": "LinkedIn",
    "hellowork": "HelloWork",
    "apec": "APEC",
    "jobteaser": "JobTeaser",
    "wttj": "Welcome to the Jungle",
    "francetravail": "France Travail",
    "polytech": "Career Polytech",
    "quirecrute": "QuiRecrute",
    "stationf": "Station F",
    **{key: value["name"] for key, value in EMPLOYERS.items()},
}


def freshness(job, now=None):
    """First line of an alert: how long ago the offer was published, as far as we know."""
    now = time.time() if now is None else now
    try:
        published, precise = publication_time(job, job.get("last_seen") or now)
    except (ValueError, TypeError, AttributeError, OverflowError):
        published, precise = None, False
    if published is not None and precise:
        minutes = max(0, int((now - published) // 60))
        if minutes < 60:
            return "⚡ Published " + ("just now" if minutes < 1 else f"{minutes} min ago")
        if minutes < 1440:
            return f"🕒 Published {minutes // 60} h ago"
    label = str(job.get("published_label") or "").strip()
    if label:
        return f"🕒 Published {label[:60]}"
    return "🕒 Publication time not given"


def format_message(job):
    def escape(value):
        return html.escape(str(value)[:400])

    source = SOURCE_NAMES.get(job["source"], str(job["source"]).title())
    details = " · ".join(
        escape(value)
        for value in (job.get("company"), job.get("location"), job.get("contract"))
        if value and value != "Not listed"
    )
    # A possible match has every subject term but a different job type, or most of a
    # long query; it is alerted at once but labeled so it can be judged quickly.
    tier = "Possible match" if job.get("match_tier") == "possible" else "Strong match"
    searches = ", ".join(job.get("matched_searches") or [])
    context = f"🔎 {escape(searches)} · {tier}" if searches else f"🔎 {tier}"
    # Priority companies get a starred first line so they stand out in the chat list.
    star = "⭐ PRIORITY · " if job.get("priority") else ""
    return (
        f"<b>{star}{escape(freshness(job))}</b> · {escape(source)}\n"
        f"<b>{escape(job['title'])}</b>\n"
        f"{details}\n"
        f"{context}\n"
        f'<a href="{html.escape(job["url"], quote=True)}">View &amp; apply</a>'
    )


ACTIONS = {"a": "applied", "n": "not_relevant", "b": "block"}
DONE_LABELS = {
    "applied": "✓ Marked as applied",
    "not_relevant": "✓ Marked not relevant",
    "block": "✓ Company blocked",
}


def alert_buttons(job_id):
    """Inline buttons under an alert. callback_data stays far below Telegram's 64 bytes."""
    return {
        "inline_keyboard": [[
            {"text": "✓ Applied", "callback_data": f"a:{job_id}"},
            {"text": "Not relevant", "callback_data": f"n:{job_id}"},
            {"text": "Block company", "callback_data": f"b:{job_id}"},
        ]]
    }


def parse_callback(data):
    """('applied'|'not_relevant'|'block', job_id) or None for anything else."""
    action, _, job_id = str(data or "").partition(":")
    if action in ACTIONS and job_id.isdigit():
        return ACTIONS[action], int(job_id)
    return None


class Telegram:
    def __init__(self, settings: Settings, client: httpx.AsyncClient):
        self.settings, self.client = settings, client

    async def pin(self, message_id):
        """Best effort: pin a priority alert. Never raises, so delivery is unaffected."""
        if not message_id or not self.settings.telegram_configured:
            return False
        try:
            response = await self.client.post(
                f"https://api.telegram.org/bot{self.settings.telegram_token}/pinChatMessage",
                json={"chat_id": self.settings.telegram_chat_id, "message_id": message_id},
            )
            return bool(response.json().get("ok"))
        except (httpx.HTTPError, ValueError, AttributeError):
            return False

    async def send(self, message, buttons=None):
        if not self.settings.telegram_configured:
            raise DeliveryError("Telegram is not configured", permanent=True)
        payload = {
            "chat_id": self.settings.telegram_chat_id,
            "text": message,
            "parse_mode": "HTML",
            "link_preview_options": {"is_disabled": True},
        }
        if buttons:
            payload["reply_markup"] = buttons
        try:
            response = await self.client.post(
                f"https://api.telegram.org/bot{self.settings.telegram_token}/sendMessage",
                json=payload,
            )
        except httpx.HTTPError:
            # Never expose request URLs: the Telegram token is part of the URL.
            raise DeliveryError("Telegram request failed or timed out") from None
        try:
            body = response.json()
        except ValueError:
            raise DeliveryError("Telegram returned an invalid response") from None
        if not isinstance(body, dict):
            raise DeliveryError("Telegram returned an invalid response")
        if response.status_code == 429 or body.get("error_code") == 429:
            raise DeliveryError(
                "Telegram rate limit reached", body.get("parameters", {}).get("retry_after", 30)
            )
        if response.status_code != 200 or not body.get("ok"):
            code = body.get("error_code", response.status_code)
            # Do not copy arbitrary upstream descriptions into logs or API responses.
            raise DeliveryError(
                f"Telegram rejected delivery (HTTP {code})", permanent=code in (400, 401, 403, 404)
            )
        return body.get("result", {}).get("message_id")

    async def call(self, method, payload, timeout=None):
        """Best-effort Bot API call for buttons; returns the result or None, never raises."""
        if not self.settings.telegram_configured:
            return None
        try:
            response = await self.client.post(
                f"https://api.telegram.org/bot{self.settings.telegram_token}/{method}",
                json=payload,
                **({"timeout": timeout} if timeout else {}),
            )
            body = response.json()
        except (httpx.HTTPError, ValueError):
            return None
        return body.get("result") if isinstance(body, dict) and body.get("ok") else None

    async def updates(self, offset=None):
        payload = {"timeout": 0, "allowed_updates": ["callback_query"]}
        if offset is not None:
            payload["offset"] = offset
        return await self.call("getUpdates", payload) or []


TOKEN_PATTERN = re.compile(r"^\d{5,16}:[A-Za-z0-9_-]{20,80}$")


async def detect_chats(token, client):
    """Find the chats that recently wrote to a bot, so a new user needn't look up an id.

    Read-only: getUpdates without an offset confirms nothing, and nothing is sent.
    Raises DeliveryError with a user-facing reason when the token does not work.
    """
    token = (token or "").strip()
    if not TOKEN_PATTERN.match(token):
        raise DeliveryError("That doesn't look like a bot token. Copy it again from @BotFather.")
    base = f"https://api.telegram.org/bot{token}"
    try:
        me = (await client.post(f"{base}/getMe")).json()
        if not isinstance(me, dict) or not me.get("ok"):
            raise DeliveryError("Telegram doesn't recognise this bot token.")
        updates = (await client.post(
            f"{base}/getUpdates", json={"timeout": 0, "allowed_updates": ["message"]}
        )).json()
    except (httpx.HTTPError, ValueError):
        # Never expose request URLs: the Telegram token is part of the URL.
        raise DeliveryError("Telegram could not be reached. Try again in a minute.") from None
    chats = {}
    for update in (updates.get("result") if isinstance(updates, dict) else None) or []:
        chat = (update.get("message") or update.get("edited_message") or {}).get("chat") or {}
        if "id" not in chat:
            continue
        name = chat.get("title") or " ".join(
            part for part in (chat.get("first_name"), chat.get("last_name")) if part
        ) or chat.get("username") or ""
        chats[str(chat["id"])] = {"id": str(chat["id"]), "name": name, "type": chat.get("type")}
    bot = me.get("result") or {}
    return {"bot": bot.get("username", ""), "chats": list(chats.values())[-5:]}
