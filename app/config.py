import os
from dataclasses import dataclass, field

from dotenv import load_dotenv


def switch(name, default="on"):
    return os.getenv(name, default).strip().lower() not in ("0", "off", "false", "no")


@dataclass(frozen=True)
class Settings:
    database: str = "data/jobs.sqlite3"
    telegram_token: str = ""
    telegram_chat_id: str = ""
    access_token: str = ""
    public_origin: str = ""
    source_gap: float = 15
    # Slower floors for sources that answer HTTP 429 at the default pace.
    linkedin_gap: float = 20
    # One request now serves every internship search of a company site, so a round every
    # 5 minutes is as fresh as before with about ten times fewer requests.
    shared_board_gap: float = 300
    shared_board_page_gap: float = 10
    # LinkedIn feed: shortest look-back window, how often a 24 h sweep runs and how
    # many pages it reads, and the hourly request budget (spread evenly).
    linkedin_window: int = 300
    linkedin_sweep: int = 14400
    linkedin_sweep_pages: int = 3
    linkedin_budget: int = 1
    # Seconds between result pages of the same LinkedIn round.
    linkedin_page_gap: float = 60
    # Serve every LinkedIn search with one shared query (the LinkedIn feed).
    linkedin_merge: bool = True
    linkedin_merge_max: int = 30
    http_timeout: float = 20
    # Extra result pages read when a scan finds only unseen listings (e.g. after downtime).
    max_pages: int = 5
    # Service monitoring events (admin page/stream only): failures, recoveries, daily summary.
    health_alerts: bool = True
    telegram_buttons: bool = True
    failure_alert_seconds: float = 600
    daily_report_hour: int = 9
    timezone: str = "Europe/Paris"
    # Remote MCP endpoint (/mcp) for AI agents such as Claude, with OAuth sign-in by
    # Job Watcher account. Enabled when a public HTTPS origin is known.
    mcp_public_url: str = ""
    # On-call paging to the administrator's phone through ntfy (free push app), never to
    # users' Telegram chats. See docs/ONCALL.md.
    paging: bool = True
    ntfy_url: str = "https://ntfy.sh"
    ntfy_topic: str = ""
    page_after_seconds: float = 600
    page_repeat_seconds: float = 3600
    self_heal: bool = True
    # Optional dead man's switch: pinged every minute while healthy, so an outside
    # monitor can page when the whole server or app is down.
    heartbeat_url: str = ""
    # One Claude API call per incident. The API key is read from ANTHROPIC_API_KEY by
    # the SDK only, never stored in settings.
    diagnosis: bool = True
    diagnosis_model: str = "claude-haiku-5-5"
    diagnosis_daily_cap: int = 20
    # First name used to greet the administrator in Claude's messages (optional).
    oncall_name: str = ""
    # Password reset emails (app/mailer.py). Off without a username and password.
    smtp_host: str = "smtp.gmail.com"
    smtp_port: int = 587
    smtp_username: str = ""
    smtp_password: str = field(default="", repr=False)
    mail_from: str = ""

    @property
    def mail_configured(self) -> bool:
        return bool(self.smtp_username and self.smtp_password)

    @property
    def telegram_configured(self) -> bool:
        return bool(self.telegram_token and self.telegram_chat_id)

    @classmethod
    def from_env(cls):
        load_dotenv()
        return cls(
            database=os.getenv("JOB_WATCHER_DB", "data/jobs.sqlite3"),
            telegram_token=os.getenv("TELEGRAM_BOT_TOKEN", "").strip(),
            telegram_chat_id=os.getenv("TELEGRAM_CHAT_ID", "").strip(),
            access_token=os.getenv("APP_ACCESS_TOKEN", "").strip(),
            public_origin=os.getenv("APP_PUBLIC_ORIGIN", "").strip(),
            source_gap=max(15, float(os.getenv("SOURCE_REQUEST_GAP_SECONDS", "15"))),
            linkedin_gap=max(15, float(os.getenv("LINKEDIN_REQUEST_GAP_SECONDS", "20"))),
            shared_board_gap=max(60, float(os.getenv("SHARED_BOARD_GAP_SECONDS", "300"))),
            linkedin_window=max(120, min(3600, int(os.getenv("LINKEDIN_WINDOW_SECONDS", "300")))),
            linkedin_sweep=max(600, int(os.getenv("LINKEDIN_SWEEP_SECONDS", "14400"))),
            linkedin_sweep_pages=max(1, min(10, int(os.getenv("LINKEDIN_SWEEP_PAGES", "3")))),
            linkedin_budget=max(1, min(180, int(os.getenv("LINKEDIN_HOURLY_BUDGET", "1")))),
            linkedin_page_gap=max(20, float(os.getenv("LINKEDIN_PAGE_GAP_SECONDS", "60"))),
            linkedin_merge=os.getenv("LINKEDIN_MERGE", "on").strip().lower()
            not in ("0", "off", "false", "no"),
            linkedin_merge_max=max(1, min(50, int(os.getenv("LINKEDIN_MERGE_MAX", "30")))),
            http_timeout=max(5, float(os.getenv("HTTP_TIMEOUT_SECONDS", "20"))),
            max_pages=min(20, max(1, int(os.getenv("MAX_RESULT_PAGES", "5")))),
            health_alerts=os.getenv("HEALTH_ALERTS", "on").strip().lower()
            not in ("0", "off", "false", "no"),
            telegram_buttons=os.getenv("TELEGRAM_BUTTONS", "on").strip().lower()
            not in ("0", "off", "false", "no"),
            failure_alert_seconds=max(
                60, float(os.getenv("FAILURE_ALERT_MINUTES", "10")) * 60
            ),
            daily_report_hour=int(os.getenv("DAILY_REPORT_HOUR", "9")) % 24,
            timezone=os.getenv("DAILY_REPORT_TIMEZONE", "Europe/Paris").strip() or "Europe/Paris",
            mcp_public_url=""
            if os.getenv("MCP_REMOTE", "on").strip().lower() in ("0", "off", "false", "no")
            else (
                os.getenv("MCP_PUBLIC_URL", "").strip()
                or os.getenv("APP_PUBLIC_ORIGIN", "").strip()
            ).rstrip("/"),
            paging=switch("PAGING"),
            ntfy_url=(os.getenv("NTFY_URL", "").strip() or "https://ntfy.sh").rstrip("/"),
            ntfy_topic=os.getenv("NTFY_TOPIC", "").strip(),
            page_after_seconds=max(60, float(os.getenv("PAGE_AFTER_MINUTES", "10")) * 60),
            page_repeat_seconds=max(60, float(os.getenv("PAGE_REPEAT_MINUTES", "60")) * 60),
            self_heal=switch("SELF_HEAL"),
            heartbeat_url=os.getenv("HEARTBEAT_URL", "").strip(),
            diagnosis=switch("CLAUDE_DIAGNOSIS"),
            diagnosis_model=os.getenv("DIAGNOSIS_MODEL", "").strip() or "claude-haiku-5-5",
            diagnosis_daily_cap=max(0, int(os.getenv("DIAGNOSIS_DAILY_CAP", "20"))),
            oncall_name=os.getenv("ONCALL_NAME", "").strip()[:40],
            smtp_host=os.getenv("SMTP_HOST", "").strip() or "smtp.gmail.com",
            smtp_port=int(os.getenv("SMTP_PORT", "").strip() or 587),
            smtp_username=os.getenv("SMTP_USERNAME", "").strip(),
            smtp_password=os.getenv("SMTP_PASSWORD", "").strip(),
            mail_from=os.getenv("MAIL_FROM", "").strip(),
        )
