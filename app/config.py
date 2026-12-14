import os
from dataclasses import dataclass

from dotenv import load_dotenv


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
    workday_gap: float = 30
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
            workday_gap=max(15, float(os.getenv("WORKDAY_REQUEST_GAP_SECONDS", "30"))),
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
        )
