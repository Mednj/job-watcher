import json
import math
import secrets
import sqlite3
import statistics
import time
from contextlib import contextmanager
from copy import copy
from functools import lru_cache
from hashlib import blake2b
from pathlib import Path
from queue import Empty, Full, Queue

from app import activity
from app.auth import hash_password, session_hash, verify_password
from app.checklog import CheckLog
from app.dedupe import fingerprint, payload_fingerprint
from app.matching import suggestions
from app.models import Job, SearchInput, normalize
from app.publication import posted_since, publication_sort_time

# Ordinary failures (timeouts, HTTP 5xx, parser errors) retry within ten minutes so a
# transient outage cannot hide new offers for an hour. Explicit restrictions such as
# HTTP 429 with Retry-After still wait as long as the platform asks.
FAILURE_BACKOFF_CAP_SECONDS = 600
# Raw listing keys kept per search and source to recognize where the last scan ended.
SEEN_RETENTION_SECONDS = 14 * 86400
# Monitoring events (failures, recoveries, daily summaries) kept for the admin page.
EVENT_RETENTION_SECONDS = 90 * 86400


AUTOMATION_PREFIX = "jwa_"


@lru_cache(maxsize=256)
def _internship_search(config, priority):
    return SearchInput.model_validate_json(config).model_copy(
        update={"priority_companies": json.loads(priority or "[]")}
    )


@lru_cache(maxsize=20_000)
def _normalized_company(name):
    """The feed asks this for every offer on each refresh, for the same few employers."""
    return normalize(name)


class Store:
    # Only the owning account's linked searches can authorize an old queued offer.
    # Deleted searches retain their historical behavior; broader searches still qualify.
    INTERNSHIP_ELIGIBLE = """(
        NOT EXISTS (
            SELECT 1 FROM search_jobs sj JOIN searches s ON s.id=sj.search_id
            WHERE sj.job_key=jobs.key AND s.user_id=state.user_id
            AND json_extract(s.config, '$.contract')='Stage'
        ) OR EXISTS (
            SELECT 1 FROM search_jobs sj JOIN searches s ON s.id=sj.search_id
            WHERE sj.job_key=jobs.key AND s.user_id=state.user_id
            AND (COALESCE(json_extract(s.config, '$.contract'),'any')!='Stage'
                 OR matches_internship_search(jobs.payload,s.config,(
                     SELECT json_group_array(p.normalized) FROM user_priority_companies p
                     WHERE p.user_id=s.user_id)))
        )
    )"""

    # The feed asks this for every offer on each refresh. The answer depends only on its
    # three arguments, so it is remembered under a short digest instead of the full texts.
    MATCH_CACHE_SIZE = 50_000
    # About 64 MB of log: only reached if checkpoint() no longer runs.
    WAL_SAFETY_PAGES = 16_000
    # An unchanged offer still listed by its board is saved again this often.
    RESAVE_SECONDS = 600

    def _matches_internship_search(self, payload, config, priority="[]"):
        key = blake2b(
            "\0".join((payload, config, priority or "[]")).encode(), digest_size=16
        ).digest()
        cached = self.match_cache.get(key)
        if cached is None:
            cached = Job(**json.loads(payload)).matches(_internship_search(config, priority))
            if len(self.match_cache) >= self.MATCH_CACHE_SIZE:
                self.match_cache.clear()
            self.match_cache[key] = cached
        return cached

    def __init__(self, path: str, bootstrap_password="", telegram_token="", telegram_chat_id=""):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        # The website and the scanner each have a Store; one may wait for the other's save.
        self.db = sqlite3.connect(path, timeout=15, check_same_thread=False)
        self.path = path
        self._readers = Queue(maxsize=4)
        self.match_cache = {}
        self._prepare(self.db)
        self.db.execute("PRAGMA journal_mode=WAL")
        # With WAL, NORMAL flushes to disk at checkpoints instead of at every commit. A
        # crash of the app loses nothing; a power cut can lose the last moments, never
        # corrupt the file. Each flush takes about 65 ms on the server.
        self.db.execute("PRAGMA synchronous=NORMAL")
        # 64 MB kept in memory (2 MB by default), so that saving rarely waits for the disk.
        self.db.execute("PRAGMA cache_size=-65536")
        self.db.execute("PRAGMA foreign_keys=ON")
        # `jobs` is shared across accounts, so it is safe to copy its legacy delivery
        # state to admin only when upgrading a pre-account database. Detect that
        # schema before the multi-user migration adds searches.user_id below.
        searches_exists = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='searches'"
        ).fetchone()
        legacy_single_user_db = bool(
            searches_exists
            and "user_id" not in {row[1] for row in self.db.execute("PRAGMA table_info(searches)")}
        )
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY, username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'user',
                active INTEGER NOT NULL DEFAULT 1, telegram_token TEXT NOT NULL DEFAULT '',
                telegram_chat_id TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS password_resets (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                token_hash TEXT NOT NULL UNIQUE, expires_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS automation_keys (
                user_id INTEGER PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
                key_hash TEXT NOT NULL UNIQUE,
                created_at REAL NOT NULL, last_used REAL
            );
            CREATE TABLE IF NOT EXISTS banned_recruiters (
                name TEXT NOT NULL, normalized TEXT PRIMARY KEY, created_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS searches (
                id INTEGER PRIMARY KEY, config TEXT NOT NULL, initialized INTEGER DEFAULT 0,
                next_check REAL DEFAULT 0, last_check REAL, last_success REAL,
                last_duration_ms REAL, last_count INTEGER DEFAULT 0, last_new INTEGER DEFAULT 0,
                failures INTEGER DEFAULT 0, error TEXT
            );
            CREATE TABLE IF NOT EXISTS jobs (
                key TEXT PRIMARY KEY, source TEXT NOT NULL, payload TEXT NOT NULL,
                first_seen REAL NOT NULL, last_seen REAL NOT NULL,
                status TEXT NOT NULL, attempts INTEGER DEFAULT 0,
                next_attempt REAL DEFAULT 0, sent_at REAL, delivery_ms REAL, error TEXT
            );
            CREATE TABLE IF NOT EXISTS search_jobs (
                search_id INTEGER REFERENCES searches(id) ON DELETE CASCADE,
                job_key TEXT REFERENCES jobs(key), PRIMARY KEY(search_id, job_key)
            );
            CREATE TABLE IF NOT EXISTS search_sources (
                search_id INTEGER REFERENCES searches(id) ON DELETE CASCADE,
                source TEXT NOT NULL, initialized INTEGER DEFAULT 0,
                next_check REAL DEFAULT 0, last_check REAL, last_success REAL,
                last_duration_ms REAL, last_count INTEGER DEFAULT 0, last_new INTEGER DEFAULT 0,
                failures INTEGER DEFAULT 0, error TEXT, PRIMARY KEY(search_id, source)
            );
            CREATE INDEX IF NOT EXISTS jobs_pending ON jobs(status, next_attempt);
            CREATE TABLE IF NOT EXISTS source_state (
                source TEXT PRIMARY KEY, next_request REAL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS source_pacing (
                source TEXT PRIMARY KEY, gap_seconds REAL NOT NULL,
                successes INTEGER NOT NULL DEFAULT 0, cooldown_until REAL NOT NULL DEFAULT 0
            );
            CREATE TABLE IF NOT EXISTS user_priority_companies (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL, normalized TEXT NOT NULL, created_at REAL NOT NULL,
                PRIMARY KEY(user_id, normalized)
            );
            CREATE TABLE IF NOT EXISTS user_bans (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL, normalized TEXT NOT NULL, created_at REAL NOT NULL,
                PRIMARY KEY(user_id, normalized)
            );
            CREATE TABLE IF NOT EXISTS user_job_state (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                job_key TEXT NOT NULL REFERENCES jobs(key) ON DELETE CASCADE,
                status TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0,
                next_attempt REAL NOT NULL DEFAULT 0, sent_at REAL, delivery_ms REAL,
                error TEXT, applied INTEGER NOT NULL DEFAULT 0,
                detected_at REAL NOT NULL DEFAULT 0, last_seen REAL NOT NULL DEFAULT 0,
                PRIMARY KEY(user_id, job_key)
            );
            CREATE TABLE IF NOT EXISTS application_tracking (
                user_id INTEGER NOT NULL, job_key TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'applied', notes TEXT NOT NULL DEFAULT '',
                applied_on TEXT, active INTEGER NOT NULL DEFAULT 1,
                created_at REAL NOT NULL, updated_at REAL NOT NULL,
                version INTEGER NOT NULL DEFAULT 1,
                PRIMARY KEY(user_id,job_key),
                FOREIGN KEY(user_id,job_key) REFERENCES user_job_state(user_id,job_key)
                    ON DELETE CASCADE
            );
            CREATE TABLE IF NOT EXISTS application_events (
                id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL, job_key TEXT NOT NULL,
                kind TEXT NOT NULL, status TEXT NOT NULL, notes TEXT NOT NULL,
                applied_on TEXT, created_at REAL NOT NULL,
                FOREIGN KEY(user_id,job_key) REFERENCES application_tracking(user_id,job_key)
                    ON DELETE CASCADE
            );
            CREATE INDEX IF NOT EXISTS application_events_job
                ON application_events(user_id,job_key,id);
            CREATE TABLE IF NOT EXISTS search_seen (
                search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
                source TEXT NOT NULL, job_key TEXT NOT NULL, seen_at REAL NOT NULL,
                PRIMARY KEY(search_id, source, job_key)
            );
            -- Matches a search found while its Telegram alerts were off: turning them
            -- back on must not send this backlog.
            CREATE TABLE IF NOT EXISTS muted_search_jobs (
                search_id INTEGER NOT NULL REFERENCES searches(id) ON DELETE CASCADE,
                job_key TEXT NOT NULL REFERENCES jobs(key) ON DELETE CASCADE,
                PRIMARY KEY(search_id, job_key)
            );
            CREATE TABLE IF NOT EXISTS health_alerts (
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                source TEXT NOT NULL, kind TEXT NOT NULL, since REAL NOT NULL,
                alerted_at REAL NOT NULL, PRIMARY KEY(user_id, source)
            );
            CREATE TABLE IF NOT EXISTS app_state (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS source_incidents (
                source TEXT PRIMARY KEY, kind TEXT NOT NULL, since REAL NOT NULL,
                opened_at REAL NOT NULL
            );
            CREATE TABLE IF NOT EXISTS monitor_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, created_at REAL NOT NULL,
                kind TEXT NOT NULL, severity TEXT NOT NULL, source TEXT,
                title TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '',
                data TEXT NOT NULL DEFAULT '{}'
            );
        """)
        activity.ensure_schema(self.db)
        self.checks = CheckLog(self.db)
        if "failing_since" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(search_sources)")
        }:
            self.db.execute("ALTER TABLE search_sources ADD COLUMN failing_since REAL")
            self.db.commit()
        if not self.db.execute("SELECT 1 FROM users LIMIT 1").fetchone():
            # The pre-multi-user access token becomes the initial admin password.
            # If local development has no token, localhost API access uses this admin implicitly.
            password = bootstrap_password or "admin@"
            with self.db:
                self.db.execute(
                    "INSERT INTO users(username,password_hash,role,telegram_token,"
                    "telegram_chat_id,created_at) "
                    "VALUES ('admin',?,'admin',?,?,?)",
                    (hash_password(password), telegram_token, telegram_chat_id, time.time()),
                )
        if "email" not in {row[1] for row in self.db.execute("PRAGMA table_info(users)")}:
            self.db.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT ''")
        # When the person ticked the privacy box; empty for accounts made before it existed.
        if "privacy_accepted_at" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(users)")
        }:
            self.db.execute("ALTER TABLE users ADD COLUMN privacy_accepted_at REAL")
        self.db.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email COLLATE NOCASE) "
            "WHERE email<>''"
        )
        if "user_id" not in {row[1] for row in self.db.execute("PRAGMA table_info(searches)")}:
            self.db.execute("ALTER TABLE searches ADD COLUMN user_id INTEGER NOT NULL DEFAULT 1")
        if "telegram_alerts" not in {
            row[1] for row in self.db.execute("PRAGMA table_info(searches)")
        }:
            self.db.execute(
                "ALTER TABLE searches ADD COLUMN telegram_alerts INTEGER NOT NULL DEFAULT 1"
            )
        # Move legacy shared recruiter bans into the initial administrator's private list.
        self.db.execute(
            "INSERT OR IGNORE INTO user_bans(user_id,name,normalized,created_at) "
            "SELECT 1,name,normalized,created_at FROM banned_recruiters"
        )
        self.db.commit()
        if "applied" not in {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}:
            self.db.execute("ALTER TABLE jobs ADD COLUMN applied INTEGER NOT NULL DEFAULT 0")
        user_state_columns = {
            row[1] for row in self.db.execute("PRAGMA table_info(user_job_state)")
        }
        if "detected_at" not in user_state_columns:
            self.db.execute(
                "ALTER TABLE user_job_state ADD COLUMN detected_at REAL NOT NULL DEFAULT 0"
            )
        if "match_tier" not in user_state_columns:
            self.db.execute(
                "ALTER TABLE user_job_state ADD COLUMN match_tier TEXT NOT NULL DEFAULT 'strong'"
            )
        if "feedback" not in user_state_columns:
            self.db.execute("ALTER TABLE user_job_state ADD COLUMN feedback TEXT")
        if "opened_at" not in user_state_columns:
            self.db.execute("ALTER TABLE user_job_state ADD COLUMN opened_at REAL")
        job_columns = {row[1] for row in self.db.execute("PRAGMA table_info(jobs)")}
        if "fingerprint" not in job_columns:
            # One-time backfill so offers found before this change still group together.
            self.db.execute("ALTER TABLE jobs ADD COLUMN fingerprint TEXT")
            self.db.execute("UPDATE jobs SET fingerprint=job_fingerprint(payload)")
        self.db.execute("CREATE INDEX IF NOT EXISTS jobs_fingerprint ON jobs(fingerprint)")
        # The feed looks up an offer's searches: without this it reads the whole table
        # once per offer.
        self.db.execute("CREATE INDEX IF NOT EXISTS search_jobs_job ON search_jobs(job_key)")
        # The delivery worker looks for pending alerts twice a second.
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS user_job_state_pending "
            "ON user_job_state(next_attempt) WHERE status='pending'"
        )
        if "last_seen" not in user_state_columns:
            self.db.execute(
                "ALTER TABLE user_job_state ADD COLUMN last_seen REAL NOT NULL DEFAULT 0"
            )
        # Preserve alert state and application markers only during the one-time
        # migration from the old single-user schema. On a multi-user database this
        # would assign shared listings discovered by any account to the admin.
        if legacy_single_user_db:
            self.db.execute(
                "INSERT OR IGNORE INTO user_job_state "
                "(user_id,job_key,status,attempts,next_attempt,sent_at,delivery_ms,error,applied,"
                "detected_at,last_seen) "
                "SELECT 1,key,status,attempts,next_attempt,sent_at,delivery_ms,error,"
                "COALESCE(applied,0),first_seen,last_seen FROM jobs"
            )
        self.db.execute(
            "UPDATE user_job_state SET "
            "detected_at=(SELECT first_seen FROM jobs WHERE key=job_key), "
            "last_seen=(SELECT last_seen FROM jobs WHERE key=job_key) "
            "WHERE detected_at=0 OR last_seen=0"
        )
        self.db.commit()
        # France Travail results were once read by relevance: those listings are not a
        # catch-up boundary for the date-ordered query, so forget them once. The next scan
        # then reads one page instead of alerting on several pages of older offers.
        if self.get_state("francetravail_date_order") is None:
            with self.db:
                self.db.execute("DELETE FROM search_seen WHERE source='francetravail'")
            self.set_state("francetravail_date_order", 1)
        # Upgrade existing single-platform searches without losing health or job history.
        with self.db:
            for row in self.db.execute("SELECT * FROM searches").fetchall():
                config = SearchInput.model_validate(json.loads(row["config"]))
                for source in config.sources:
                    self.db.execute(
                        "INSERT OR IGNORE INTO search_sources(search_id,source,initialized,"
                        "next_check,last_check,last_success,last_duration_ms,last_count,"
                        "last_new,failures,error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                        (
                            row["id"],
                            source,
                            row["initialized"],
                            row["next_check"],
                            row["last_check"],
                            row["last_success"],
                            row["last_duration_ms"],
                            row["last_count"],
                            row["last_new"],
                            row["failures"],
                            row["error"],
                        ),
                    )
                self.db.execute(
                    "UPDATE searches SET config=? WHERE id=?", (config.model_dump_json(), row["id"])
                )

    def create_session(self, user_id):
        token = secrets.token_urlsafe(36)
        now = time.time()
        with self.db:
            self.db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            self.db.execute(
                "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES (?,?,?)",
                (session_hash(token), user_id, now + 30 * 86400),
            )
        return token

    def authenticate(self, username, password):
        # Accounts sign in with their username or, for self sign-ups, their email.
        row = self.db.execute(
            "SELECT * FROM users WHERE (username=? COLLATE NOCASE OR "
            "(email<>'' AND email=? COLLATE NOCASE)) AND active=1 ORDER BY id LIMIT 1",
            (username.strip(), username.strip()),
        ).fetchone()
        if not row or not verify_password(password, row["password_hash"]):
            return None
        return dict(row)

    def authenticate_identity_taken(self, identity):
        """True when a username or email already signs in as this identity."""
        return bool(
            self.db.execute(
                "SELECT 1 FROM users WHERE username=? COLLATE NOCASE OR "
                "(email<>'' AND email=? COLLATE NOCASE)",
                (identity, identity),
            ).fetchone()
        )

    def session_user(self, token):
        if not token:
            return None
        row = self.db.execute(
            "SELECT users.* FROM sessions JOIN users ON users.id=sessions.user_id "
            "WHERE token_hash=? AND sessions.expires_at>? AND users.active=1",
            (session_hash(token), time.time()),
        ).fetchone()
        return dict(row) if row else None

    def revoke_session(self, token):
        with self.db:
            self.db.execute("DELETE FROM sessions WHERE token_hash=?", (session_hash(token),))

    def create_automation_key(self, user_id):
        """One key per account; a new key replaces the old one. Only its hash is kept."""
        key = AUTOMATION_PREFIX + secrets.token_urlsafe(36)
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO automation_keys(user_id,key_hash,created_at) "
                "VALUES (?,?,?)",
                (user_id, session_hash(key), time.time()),
            )
        return key

    def automation_key(self, user_id):
        row = self.db.execute(
            "SELECT created_at,last_used FROM automation_keys WHERE user_id=?", (user_id,)
        ).fetchone()
        return dict(row) if row else None

    def automation_user(self, key):
        row = self.db.execute(
            "SELECT users.*,automation_keys.last_used AS key_used FROM automation_keys "
            "JOIN users ON users.id=automation_keys.user_id "
            "WHERE key_hash=? AND users.active=1",
            (session_hash(key),),
        ).fetchone()
        if not row:
            return None
        user, now = dict(row), time.time()
        if now - (user.pop("key_used") or 0) >= 60:
            with self.db:
                self.db.execute(
                    "UPDATE automation_keys SET last_used=? WHERE user_id=?", (now, user["id"])
                )
        return user

    def revoke_automation_key(self, user_id):
        with self.db:
            return bool(
                self.db.execute(
                    "DELETE FROM automation_keys WHERE user_id=?", (user_id,)
                ).rowcount
            )

    def user(self, user_id):
        row = self.db.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        return dict(row) if row else None

    def users(self):
        return [
            {
                "id": row["id"],
                "username": row["username"],
                "email": row["email"],
                "role": row["role"],
                "active": bool(row["active"]),
            }
            for row in self.db.execute(
                "SELECT id,username,email,role,active FROM users ORDER BY id"
            )
        ]

    def add_user(self, username, password, email="", privacy_accepted=False):
        now = time.time()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO users(username,password_hash,email,created_at,privacy_accepted_at) "
                "VALUES (?,?,?,?,?)",
                (
                    username.strip(), hash_password(password), email or "", now,
                    now if privacy_accepted else None,
                ),
            )
        return self.user(cursor.lastrowid)

    def set_user_active(self, user_id, active):
        row = self.db.execute("SELECT role FROM users WHERE id=?", (user_id,)).fetchone()
        if row and row["role"] == "admin" and not active:
            active_admins = self.db.execute(
                "SELECT count(*) FROM users WHERE role='admin' AND active=1"
            ).fetchone()[0]
            if active_admins <= 1:
                return False
        with self.db:
            updated = bool(
                self.db.execute(
                    "UPDATE users SET active=? WHERE id=?", (int(active), user_id)
                ).rowcount
            )
            if updated and not active:
                self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
                self.db.execute("DELETE FROM automation_keys WHERE user_id=?", (user_id,))
            return updated

    def change_password(self, user_id, current_password, new_password):
        row = self.db.execute("SELECT password_hash FROM users WHERE id=?", (user_id,)).fetchone()
        if not row or not verify_password(current_password, row[0]):
            return False
        self._replace_password(user_id, new_password)
        return True

    def _replace_password(self, user_id, new_password):
        """Set the password and end everything opened with the old one."""
        with self.db:
            self.db.execute(
                "UPDATE users SET password_hash=? WHERE id=?",
                (hash_password(new_password), user_id),
            )
            self.db.execute("DELETE FROM sessions WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM automation_keys WHERE user_id=?", (user_id,))
            self.db.execute("DELETE FROM password_resets WHERE user_id=?", (user_id,))

    def create_password_reset(self, email, lifetime):
        """(user, one-time token) for an active account registered with this email, or None."""
        row = self.db.execute(
            "SELECT * FROM users WHERE email<>'' AND email=? COLLATE NOCASE AND active=1",
            (email,),
        ).fetchone()
        if not row:
            return None
        token = secrets.token_urlsafe(32)
        with self.db:
            # One row per account: asking again replaces the previous link.
            self.db.execute(
                "INSERT OR REPLACE INTO password_resets(user_id,token_hash,expires_at) "
                "VALUES (?,?,?)",
                (row["id"], session_hash(token), time.time() + lifetime),
            )
        return dict(row), token

    def reset_password(self, token, new_password):
        """Use a reset link once; returns the account id, or None for a dead link."""
        row = self.db.execute(
            "SELECT users.id FROM password_resets JOIN users ON users.id=password_resets.user_id "
            "WHERE token_hash=? AND expires_at>? AND users.active=1",
            (session_hash(token), time.time()),
        ).fetchone()
        if not row:
            return None
        self._replace_password(row["id"], new_password)
        return row["id"]

    def telegram_settings(self, user_id):
        row = self.db.execute(
            "SELECT telegram_token,telegram_chat_id FROM users WHERE id=?", (user_id,)
        ).fetchone()
        if not row:
            return {"configured": False, "chat_id": ""}
        return {
            "configured": bool(row["telegram_token"] and row["telegram_chat_id"]),
            "chat_id": row["telegram_chat_id"],
        }

    def save_telegram_settings(self, user_id, bot_token, chat_id):
        current = self.user(user_id)
        if not current:
            return False
        token = bot_token.strip() or current["telegram_token"]
        chat = chat_id.strip()
        with self.db:
            self.db.execute(
                "UPDATE users SET telegram_token=?,telegram_chat_id=? WHERE id=?",
                (token, chat, user_id),
            )
        return True

    def clear_telegram_settings(self, user_id):
        with self.db:
            self.db.execute(
                "UPDATE users SET telegram_token='',telegram_chat_id='' WHERE id=?", (user_id,)
            )

    def banned_recruiters(self, user_id=1):
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT name,normalized,created_at FROM user_bans WHERE user_id=? ORDER BY name",
                (user_id,),
            )
        ]

    def is_banned(self, company, user_id=1):
        return bool(
            self.db.execute(
                "SELECT 1 FROM user_bans WHERE user_id=? AND normalized=?",
                (user_id, normalize(company)),
            ).fetchone()
        )

    def ban_recruiter(self, name, user_id=1):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO user_bans VALUES (?,?,?,?)",
                (user_id, name.strip(), normalize(name), time.time()),
            )
        return self.banned_recruiters(user_id)

    def unban_recruiter(self, name, user_id=1):
        with self.db:
            return bool(
                self.db.execute(
                    "DELETE FROM user_bans WHERE user_id=? AND normalized=?",
                    (user_id, normalize(name)),
                ).rowcount
            )

    # Telegram alert buttons (Applied / Not relevant / Block company).
    def bot_users(self):
        """Active accounts with their own bot, plus the admin (env bot fallback)."""
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT id,telegram_token,telegram_chat_id FROM users WHERE active=1 "
                "AND ((telegram_token!='' AND telegram_chat_id!='') OR id=1) ORDER BY id"
            )
        ]

    def alert_job(self, user_id, job_id):
        """The job behind an alert button, only if this account has it."""
        row = self.db.execute(
            "SELECT jobs.key,json_extract(jobs.payload,'$.company') AS company FROM jobs "
            "JOIN user_job_state state ON state.job_key=jobs.key AND state.user_id=? "
            "WHERE jobs.rowid=?",
            (user_id, job_id),
        ).fetchone()
        return dict(row) if row else None

    def set_feedback(self, key, feedback, user_id=1):
        with self.db:
            return bool(
                self.db.execute(
                    "UPDATE user_job_state SET feedback=? WHERE job_key=? AND user_id=?",
                    (feedback, key, user_id),
                ).rowcount
            )

    # Priority companies: alerted first and louder, starred in the feed.
    PRIORITY = (
        "EXISTS (SELECT 1 FROM user_priority_companies p WHERE p.user_id=state.user_id "
        "AND p.normalized=normalize_company(json_extract(jobs.payload, '$.company')))"
    )

    def company_counts(self):
        """Every company seen in an offer, with how many offers mention it."""
        return [
            (row[0], row[1])
            for row in self.db.execute(
                "SELECT trim(json_extract(payload,'$.company')) AS company, count(*) "
                "FROM jobs WHERE company IS NOT NULL AND company<>'' GROUP BY company"
            )
        ]

    def priority_companies(self, user_id=1):
        return [
            dict(row)
            for row in self.db.execute(
                "SELECT name,normalized,created_at FROM user_priority_companies "
                "WHERE user_id=? ORDER BY name",
                (user_id,),
            )
        ]

    def add_priority_company(self, name, user_id=1):
        with self.db:
            self.db.execute(
                "INSERT OR IGNORE INTO user_priority_companies VALUES (?,?,?,?)",
                (user_id, name.strip(), normalize(name), time.time()),
            )
        return self.priority_companies(user_id)

    def remove_priority_company(self, name, user_id=1):
        with self.db:
            return bool(
                self.db.execute(
                    "DELETE FROM user_priority_companies WHERE user_id=? AND normalized=?",
                    (user_id, normalize(name)),
                ).rowcount
            )

    def _prepare(self, db):
        """What every connection needs: named columns and the functions the queries call."""
        db.row_factory = sqlite3.Row
        db.create_function("normalize_company", 1, _normalized_company, deterministic=True)
        db.create_function("job_fingerprint", 1, payload_fingerprint, deterministic=True)
        db.create_function("publication_sort_time", 2, publication_sort_time, deterministic=True)
        db.create_function("posted_since", 4, posted_since, deterministic=True)
        db.create_function(
            "matches_internship_search", 3, self._matches_internship_search, deterministic=True
        )

    @contextmanager
    def reader(self):
        """This store on a read-only connection of its own, for one page request.

        Requests run in worker threads: a long read then never holds up the scanner, the
        alerts or the other pages, which all share the main connection.
        """
        try:
            view = self._readers.get_nowait()
        except Empty:
            db = sqlite3.connect(self.path, timeout=5, check_same_thread=False)
            self._prepare(db)
            db.execute("PRAGMA query_only=ON")
            view = copy(self)
            view.db = db
            view.checks = self.checks.on(db)
        try:
            yield view
        finally:
            try:
                self._readers.put_nowait(view)
            except Full:
                view.db.close()

    def checkpoint_elsewhere(self):
        """Leave copying the write-ahead log into the database file to checkpoint().

        SQLite does it inside an ordinary save once 1,000 pages wait. On the server's
        disk that can take seconds, and here it would stop the website meanwhile.
        """
        self.db.execute(f"PRAGMA wal_autocheckpoint={self.WAL_SAFETY_PAGES}")

    def wait_for_turn(self):
        """Wait, in a worker thread, until nobody else is saving."""
        db = sqlite3.connect(self.path, timeout=15)
        try:
            db.execute("BEGIN IMMEDIATE")
            db.rollback()
        except sqlite3.OperationalError:
            pass  # Still busy: the save itself will wait or say so.
        finally:
            db.close()

    def checkpoint(self):
        """Copy the log on a connection of its own; saves and reads go on meanwhile."""
        if self.path == ":memory:":
            return
        db = sqlite3.connect(self.path, timeout=5)
        try:
            for _ in range(2):  # The second pass takes what was saved during the first.
                db.execute("PRAGMA wal_checkpoint(PASSIVE)").fetchall()
        finally:
            db.close()

    def close(self):
        while not self._readers.empty():
            self._readers.get_nowait().db.close()
        self.db.close()

    def _search_base(self, row, priorities):
        """A saved search as its owner configured it, without the state of its sources."""
        owner = row["user_id"]
        if owner not in priorities:
            priorities[owner] = [
                company["normalized"] for company in self.priority_companies(owner)
            ]
        return {
            "id": row["id"], "user_id": owner, **json.loads(row["config"]),
            "priority_companies": priorities[owner],
            "telegram_alerts": bool(row["telegram_alerts"]),
        }

    @staticmethod
    def _source_state(row):
        state = dict(row)
        state.pop("search_id")
        state["initialized"] = bool(state["initialized"])
        return state

    def _load_searches(self, where, params):
        rows = self.db.execute(
            f"SELECT * FROM searches WHERE {where} ORDER BY user_id,id", params
        ).fetchall()
        # One read for the sources of all these searches, instead of one per search.
        states_of = {row["id"]: [] for row in rows}
        for state in self.db.execute(
            f"SELECT * FROM search_sources WHERE search_id IN "
            f"(SELECT id FROM searches WHERE {where}) ORDER BY search_id,source",
            params,
        ):
            # A search added between the two reads shows up in the next one.
            if state["search_id"] in states_of:
                states_of[state["search_id"]].append(self._source_state(state))
        result, priorities = [], {}
        for row in rows:
            data = self._search_base(row, priorities)
            states = states_of[row["id"]]
            data["source_statuses"] = states
            data["initialized"] = all(x["initialized"] for x in states)
            for key in ("last_count", "last_new", "failures"):
                data[key] = sum(x[key] for x in states)
            for key in ("last_check", "last_success", "last_duration_ms"):
                values = [x[key] for x in states if x[key] is not None]
                data[key] = max(values) if values else None
            data["next_check"] = min((x["next_check"] for x in states), default=0)
            data["error"] = (
                "; ".join(f"{x['source']}: {x['error']}" for x in states if x["error"]) or None
            )
            result.append(data)
        return result

    def searches(self, user_id=1):
        return self._load_searches("user_id=?", (user_id,))

    def source_due(self, source, now):
        """Cheap test, run twice a second per source, before loading any search."""
        return self.db.execute(
            "SELECT 1 FROM search_sources ss JOIN searches s ON s.id=ss.search_id "
            "WHERE ss.source=? AND ss.next_check<=? "
            "AND json_extract(s.config,'$.enabled') LIMIT 1",
            (source, now),
        ).fetchone() is not None

    def searches_for_source(self, source, user_id=None):
        """Every search on one source, with its state there (not its other sources).

        The scanner asks for this all the time: it reads that source's rows only."""
        owner = "" if user_id is None else " AND s.user_id=?"
        params = (source,) if user_id is None else (source, user_id)
        states = {
            row["search_id"]: self._source_state(row)
            for row in self.db.execute("SELECT * FROM search_sources WHERE source=?", (source,))
        }
        priorities = {}
        return [
            {**self._search_base(row, priorities), **states[row["id"]]}
            for row in self.db.execute(
                "SELECT s.* FROM searches s JOIN search_sources ss ON ss.search_id=s.id "
                f"WHERE ss.source=?{owner} ORDER BY s.user_id,s.id",
                params,
            ).fetchall()
            if row["id"] in states
        ]

    def search(self, search_id, user_id=None):
        found = (
            self._load_searches("id=?", (search_id,)) if user_id is None
            else self._load_searches("id=? AND user_id=?", (search_id, user_id))
        )
        return found[0] if found else None

    def add_search(self, config: SearchInput, user_id=1):
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO searches(config,user_id) VALUES (?,?)",
                (config.model_dump_json(), user_id),
            )
            search_id = cursor.lastrowid
            for source in config.sources:
                self.db.execute(
                    "INSERT INTO search_sources(search_id,source) VALUES (?,?)", (search_id, source)
                )
        return self.search(search_id, user_id)

    def update_search(self, search_id, config: SearchInput, user_id=1):
        old = self.search(search_id, user_id)
        if not old:
            return None
        fields = ["keywords", "location", "contract", "experience", "exclude_keywords"]
        changed = any(old[k] != config.model_dump()[k] for k in fields)
        with self.db:
            self.db.execute(
                "UPDATE searches SET config=? WHERE id=? AND user_id=?",
                (config.model_dump_json(), search_id, user_id),
            )
            for source in old["sources"]:
                if source not in config.sources:
                    self.db.execute(
                        "DELETE FROM search_sources WHERE search_id=? AND source=?",
                        (search_id, source),
                    )
            for source in config.sources:
                self.db.execute(
                    "INSERT OR IGNORE INTO search_sources(search_id,source) VALUES (?,?)",
                    (search_id, source),
                )
            self.db.execute(
                "UPDATE search_sources SET initialized=CASE WHEN ? THEN 0 ELSE initialized END,"
                "next_check=0,failures=0,error=NULL,failing_since=NULL WHERE search_id=?",
                (changed, search_id),
            )
            if changed:
                # Listings seen under the old criteria are not a catch-up boundary.
                self.db.execute("DELETE FROM search_seen WHERE search_id=?", (search_id,))
        return self.search(search_id, user_id)

    def set_search_alerts(self, search_id, enabled, user_id=1):
        """Turn one search's Telegram alerts on or off. It keeps scanning either way.

        Kept out of the search config on purpose: editing a search cannot reset it, and
        changing it neither restarts the scan schedule nor discards a running scan.
        """
        with self.db:
            if not self.db.execute(
                "UPDATE searches SET telegram_alerts=? WHERE id=? AND user_id=?",
                (int(enabled), search_id, user_id),
            ).rowcount:
                return None
            if not enabled:
                # Alerts still queued for this search stop too, unless another search
                # with alerts on also found the offer.
                queued = [
                    row[0]
                    for row in self.db.execute(
                        "SELECT state.job_key FROM user_job_state state "
                        "JOIN search_jobs sj ON sj.job_key=state.job_key AND sj.search_id=? "
                        "WHERE state.user_id=? AND state.status IN ('pending','failed') "
                        "AND NOT EXISTS (SELECT 1 FROM search_jobs o "
                        "JOIN searches s ON s.id=o.search_id WHERE o.job_key=state.job_key "
                        "AND s.user_id=state.user_id AND s.telegram_alerts=1)",
                        (search_id, user_id),
                    )
                ]
                self.db.executemany(
                    "UPDATE user_job_state SET status='muted',error=NULL "
                    "WHERE user_id=? AND job_key=?",
                    [(user_id, key) for key in queued],
                )
                self.db.executemany(
                    "INSERT OR IGNORE INTO muted_search_jobs VALUES (?,?)",
                    [(search_id, key) for key in queued],
                )
        return self.search(search_id, user_id)

    def delete_search(self, search_id, user_id=1):
        with self.db:
            return (
                self.db.execute(
                    "DELETE FROM searches WHERE id=? AND user_id=?", (search_id, user_id)
                ).rowcount
                > 0
            )

    def request_check(self, search_id, user_id=1):
        with self.db:
            self.db.execute(
                "UPDATE search_sources SET next_check=0 WHERE search_id IN "
                "(SELECT id FROM searches WHERE id=? AND user_id=?)",
                (search_id, user_id),
            )

    def retry_source_soon(self, source, delay=60):
        """After a self-healing action, retry failing searches of a source within
        `delay` seconds instead of waiting out their backoff. Pacing and cooldowns
        (HTTP 429) are unchanged."""
        with self.db:
            self.db.execute(
                "UPDATE search_sources SET next_check=MIN(next_check,?) "
                "WHERE source=? AND failures>0",
                (time.time() + delay, source),
            )

    def source_ready_at(self, source):
        row = self.db.execute(
            "SELECT next_request FROM source_state WHERE source=?", (source,)
        ).fetchone()
        return row[0] if row else 0

    def source_pacing(self, source, minimum):
        row = self.db.execute(
            "SELECT gap_seconds,successes,cooldown_until FROM source_pacing WHERE source=?",
            (source,),
        ).fetchone()
        return (
            {**dict(row), "gap_seconds": max(minimum, row["gap_seconds"])}
            if row else {"gap_seconds": minimum, "successes": 0, "cooldown_until": 0}
        )

    def save_source_pacing(self, source, gap, successes, cooldown_until):
        with self.db:
            self.db.execute(
                "INSERT INTO source_pacing VALUES (?,?,?,?) "
                "ON CONFLICT(source) DO UPDATE SET gap_seconds=excluded.gap_seconds,"
                "successes=excluded.successes,cooldown_until=excluded.cooldown_until",
                (source, gap, successes, cooldown_until),
            )

    def set_source_ready(self, source, timestamp):
        with self.db:
            self.db.execute(
                "INSERT INTO source_state(source,next_request) VALUES (?,?) "
                "ON CONFLICT(source) DO UPDATE SET next_request=excluded.next_request",
                (source, timestamp),
            )

    DUPLICATE_WINDOW = 30 * 86400

    def _alerted_elsewhere(self, user_id, job, now):
        """True when this account was already alerted about the same offer on another board."""
        key = fingerprint(job.title, job.company, job.location)
        if not key:
            return False
        return bool(self.db.execute(
            "SELECT 1 FROM jobs JOIN user_job_state state ON state.job_key=jobs.key "
            # Only across boards: two postings with the same title on one board can be
            # two real openings, and missing one is worse than a second alert.
            "WHERE jobs.fingerprint=? AND jobs.source!=? AND state.user_id=? "
            "AND state.status IN ('pending','sent','failed') AND state.detected_at>=? LIMIT 1",
            (key, job.source, user_id, now - self.DUPLICATE_WINDOW),
        ).fetchone())

    def record_scan(self, search_id, config: SearchInput, jobs: list[Job], duration_ms: float):
        with self.db:
            # The website may change or delete a search meanwhile: it waits until the end.
            self.db.execute("BEGIN IMMEDIATE")
            return self._record_scan(search_id, config, jobs, duration_ms)

    def _record_scan(self, search_id, config, jobs, duration_ms):
        current = self.search(search_id)
        # Ignore a result if its search was deleted, paused or changed while the request ran.
        if not current or not current["enabled"]:
            return 0
        if (
            config.source not in current["sources"]
            or SearchInput.model_validate(current).for_source(config.source) != config
        ):
            return 0
        tiers = {}
        for job in jobs:
            # Fetchers already dropped irrelevant listings; a direct caller's job with no
            # tier keeps the historical behavior of a full match.
            tier = job.match_tier(config)
            if config.contract == "Stage" and tier is None:
                continue
            if not self.is_banned(job.company, current["user_id"]):
                tiers[job.key] = tier or "strong"
        jobs = [job for job in jobs if job.key in tiers]
        now = time.time()
        new_count = 0
        alerts_on = current["telegram_alerts"]
        with self.db:
            for job in jobs:
                payload = json.dumps(job.to_dict(), ensure_ascii=False)
                self.db.execute(
                    "INSERT OR IGNORE INTO jobs(key,source,payload,first_seen,last_seen,status,"
                    "fingerprint) VALUES (?,?,?,?,?,?,?)",
                    (
                        job.key,
                        job.source,
                        payload,
                        now,
                        now,
                        "pending",
                        fingerprint(job.title, job.company, job.location),
                    ),
                )
                # Every check lists the same offers again. Saving each one each time kept
                # the server's disk busy enough to freeze the website for seconds.
                known = self.db.execute(
                    "SELECT payload,last_seen FROM jobs WHERE key=?", (job.key,)
                ).fetchone()
                refresh = (
                    known["payload"] != payload
                    or now - known["last_seen"] >= self.RESAVE_SECONDS
                )
                # Alert and application state belongs to a user, even when the listing
                # itself was already found by another user's search.
                # Near misses are kept for the dashboard but never alerted.
                tier = tiers[job.key]
                status = "near_miss" if tier == "near" else "pending"
                if status == "pending" and self._alerted_elsewhere(current["user_id"], job, now):
                    # Same offer already alerted from another board: keep the earliest alert.
                    status = "duplicate"
                if status == "pending" and not alerts_on:
                    status = "muted"
                state_cursor = self.db.execute(
                    "INSERT OR IGNORE INTO user_job_state "
                    "(user_id,job_key,status,detected_at,last_seen,match_tier) "
                    "VALUES (?,?,?,?,?,?)",
                    (
                        current["user_id"],
                        job.key,
                        status,
                        now,
                        now,
                        tier,
                    ),
                )
                if state_cursor.rowcount:
                    new_count += status == "pending"
                else:
                    # A near miss that now matches (e.g. a newly added term, or another
                    # search) is alerted; a possible match confirmed as strong is relabeled.
                    promoted = tier != "near" and self.db.execute(
                        "UPDATE user_job_state SET status=?,match_tier=?,"
                        "detected_at=?,next_attempt=0 WHERE user_id=? AND job_key=? "
                        "AND status='near_miss'",
                        (
                            "pending" if alerts_on else "muted",
                            tier,
                            now,
                            current["user_id"],
                            job.key,
                        ),
                    ).rowcount
                    if tier != "near" and alerts_on and not promoted:
                        # Only searches with alerts off had found this offer; this one
                        # alerts. Its own matches from a time it was off stay quiet.
                        promoted = self.db.execute(
                            "UPDATE user_job_state SET status=?,detected_at=?,next_attempt=0 "
                            "WHERE user_id=? AND job_key=? AND status='muted' "
                            "AND NOT EXISTS (SELECT 1 FROM muted_search_jobs m "
                            "WHERE m.search_id=? AND m.job_key=user_job_state.job_key)",
                            (status, now, current["user_id"], job.key, search_id),
                        ).rowcount and status == "pending"
                    new_count += bool(promoted and alerts_on)
                    if tier == "strong":
                        self.db.execute(
                            "UPDATE user_job_state SET match_tier='strong' WHERE user_id=? "
                            "AND job_key=? AND match_tier='possible'",
                            (current["user_id"], job.key),
                        )
                    # "Published 5 min ago" counts from last_seen, so an account's copy is
                    # never older than the saved text it is shown with.
                    self.db.execute(
                        "UPDATE user_job_state SET last_seen=? WHERE user_id=? AND job_key=? "
                        "AND last_seen<?",
                        (
                            now, current["user_id"], job.key,
                            now if refresh else known["last_seen"],
                        ),
                    )
                if refresh:
                    self.db.execute(
                        "UPDATE jobs SET last_seen=?,payload=?,fingerprint=? WHERE key=?",
                        (
                            now,
                            payload,
                            fingerprint(job.title, job.company, job.location),
                            job.key,
                        ),
                    )
                self.db.execute(
                    "INSERT OR IGNORE INTO search_jobs VALUES (?,?)", (search_id, job.key)
                )
                if not alerts_on and tier != "near":
                    self.db.execute(
                        "INSERT OR IGNORE INTO muted_search_jobs VALUES (?,?)",
                        (search_id, job.key),
                    )
            self.db.execute(
                "UPDATE search_sources SET initialized=1,last_check=?,last_success=?,next_check=?,"
                "last_duration_ms=?,last_count=?,last_new=?,failures=0,error=NULL,"
                "failing_since=NULL WHERE search_id=? AND source=?",
                (
                    now,
                    now,
                    now + config.interval_seconds,
                    duration_ms,
                    len(jobs),
                    new_count,
                    search_id,
                    config.source,
                ),
            )
        return new_count

    def record_failure(self, search_id, error, retry_after=None, source=None):
        parent = self.search(search_id)
        if parent and source is None:
            source = parent["sources"][0]
        current = next((x for x in self.searches_for_source(source) if x["id"] == search_id), None)
        if not current:
            return 60
        failures = current["failures"] + 1
        delay = max(
            retry_after or 0,
            min(FAILURE_BACKOFF_CAP_SECONDS, current["interval_seconds"] * 2 ** min(failures, 6)),
        )
        with self.db:
            self.db.execute(
                "UPDATE search_sources SET last_check=?,next_check=?,failures=?,error=?,"
                "failing_since=COALESCE(failing_since,?) WHERE search_id=? AND source=?",
                (
                    time.time(),
                    time.time() + delay,
                    failures,
                    error,
                    time.time(),
                    search_id,
                    source,
                ),
            )
        return delay

    def seen_any(self, search_id, source, keys):
        """True when an earlier scan of this search already listed any of these keys."""
        keys = list(keys)
        for start in range(0, len(keys), 500):
            chunk = keys[start : start + 500]
            if self.db.execute(
                "SELECT 1 FROM search_seen WHERE search_id=? AND source=? AND job_key IN ("
                + ",".join("?" * len(chunk))
                + ") LIMIT 1",
                (search_id, source, *chunk),
            ).fetchone():
                return True
        return False

    def has_seen(self, search_id, source):
        return bool(
            self.db.execute(
                "SELECT 1 FROM search_seen WHERE search_id=? AND source=? LIMIT 1",
                (search_id, source),
            ).fetchone()
        )

    def mark_seen(self, search_id, source, keys):
        now = time.time()
        with self.db:
            self.db.executemany(
                "INSERT INTO search_seen VALUES (?,?,?,?) ON CONFLICT(search_id,source,job_key) "
                # Once a day is enough for a 14-day memory, and saves nearly every write:
                # the same offers are listed again at each check.
                "DO UPDATE SET seen_at=excluded.seen_at "
                "WHERE excluded.seen_at-search_seen.seen_at>=86400",
                [(search_id, source, key, now) for key in keys],
            )
            self.db.execute(
                "DELETE FROM search_seen WHERE search_id=? AND source=? AND seen_at<?",
                (search_id, source, now - SEEN_RETENTION_SECONDS),
            )

    # Service monitoring. Events form an append-only stream with increasing ids, so
    # any consumer (the admin page, a future admin-only Telegram bot) can read
    # everything after the last id it processed.
    def open_incidents(self):
        return {
            row["source"]: dict(row)
            for row in self.db.execute("SELECT * FROM source_incidents")
        }

    def open_incident(self, source, kind, since):
        with self.db:
            self.db.execute(
                "INSERT INTO source_incidents VALUES (?,?,?,?) ON CONFLICT(source) "
                "DO UPDATE SET kind=excluded.kind,since=excluded.since",
                (source, kind, since, time.time()),
            )

    def close_incident(self, source):
        with self.db:
            self.db.execute("DELETE FROM source_incidents WHERE source=?", (source,))

    def append_event(self, event):
        now = time.time()
        with self.db:
            cursor = self.db.execute(
                "INSERT INTO monitor_events(created_at,kind,severity,source,title,detail,data) "
                "VALUES (?,?,?,?,?,?,?)",
                (
                    now,
                    event["kind"],
                    event["severity"],
                    event.get("source"),
                    event["title"],
                    event.get("detail", ""),
                    json.dumps(event.get("data") or {}),
                ),
            )
            self.db.execute(
                "DELETE FROM monitor_events WHERE created_at<?", (now - EVENT_RETENTION_SECONDS,)
            )
        return cursor.lastrowid

    def monitor_events(self, after=0, limit=100):
        """Events with id > after, oldest first when paging forward from a cursor,
        newest first when after is 0 (the latest events)."""
        if after:
            rows = self.db.execute(
                "SELECT * FROM monitor_events WHERE id>? ORDER BY id LIMIT ?", (after, limit)
            )
        else:
            rows = self.db.execute(
                "SELECT * FROM monitor_events ORDER BY id DESC LIMIT ?", (limit,)
            )
        return [{**dict(row), "data": json.loads(row["data"])} for row in rows]

    def get_state(self, key, default=None):
        row = self.db.execute("SELECT value FROM app_state WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def set_state(self, key, value):
        with self.db:
            self.db.execute(
                "INSERT INTO app_state VALUES (?,?) ON CONFLICT(key) DO UPDATE SET "
                "value=excluded.value",
                (key, str(value)),
            )

    def activity_since(self, user_id, since):
        """New offers found and alerts sent for one account since a timestamp."""
        row = self.db.execute(
            "SELECT count(*), sum(status='sent' AND sent_at>=?) FROM user_job_state "
            "WHERE user_id=? AND detected_at>=?",
            (since, user_id, since),
        ).fetchone()
        return {"found": row[0] or 0, "sent": row[1] or 0}

    @staticmethod
    def decode_job(row):
        data = dict(row)
        data.update(json.loads(data.pop("payload")))
        data["applied"] = bool(data["applied"])
        data["tracked"] = bool(data.get("tracked", False))
        data["priority"] = bool(data.get("priority", False))
        return data

    def jobs(
        self, limit=100, source=None, status=None, query=None, user_id=1, include_unmatched=False,
        sort="discovered_desc", opened_not_applied=False, offset=0, posted_after=None,
        with_total=False,
    ):
        """Offers for the feed. with_total=True returns (offers, total for these filters)."""
        orders = {
            "discovered_desc": "state.detected_at DESC,jobs.key",
            "published_desc": "publication_sort_at IS NULL,publication_sort_at DESC,"
                              "state.detected_at DESC,jobs.key",
            "published_asc": "publication_sort_at IS NULL,publication_sort_at ASC,"
                             "state.detected_at DESC,jobs.key",
        }
        if sort not in orders:
            raise ValueError("Unsupported job sort order")
        where, params = self._jobs_filter(
            source, status, query, user_id, include_unmatched, opened_not_applied, posted_after
        )
        rows = self.db.execute(
            "SELECT jobs.key,jobs.source,jobs.payload,jobs.fingerprint,"
            "state.detected_at AS first_seen,"
            "publication_sort_time(jobs.payload,jobs.last_seen) AS publication_sort_at,"
            "state.last_seen,"
            "state.status,state.attempts,state.next_attempt,state.sent_at,state.delivery_ms,"
            "state.error,state.applied,state.opened_at,state.feedback,state.match_tier,"
            + self.PRIORITY + " AS priority,"
            "EXISTS(SELECT 1 FROM application_tracking t "
            "WHERE t.user_id=state.user_id AND t.job_key=jobs.key AND t.active=1) AS tracked,"
            # The page total comes from the same pass over the filter, so numbered
            # pages cost no second scan (the filter calls Python per row).
            "COUNT(*) OVER () AS total_count "
            "FROM jobs "
            "JOIN user_job_state state ON state.job_key=jobs.key"
            + where
            + " ORDER BY " + orders[sort] + " LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        total = rows[0]["total_count"] if rows else None
        result = [self.decode_job(row) for row in rows]
        for job in result:
            job.pop("total_count", None)
            job["user_id"] = user_id
        if not with_total:
            return result
        if total is None:
            # Empty page (past the end, or nothing matches): count separately.
            total = 0 if offset == 0 else self.jobs_count(
                source, status, query, user_id, include_unmatched, opened_not_applied,
                posted_after,
            )
        return result, total

    def jobs_count(
        self, source=None, status=None, query=None, user_id=1, include_unmatched=False,
        opened_not_applied=False, posted_after=None,
    ):
        """How many offers the same filters as jobs() match, for numbered pages."""
        where, params = self._jobs_filter(
            source, status, query, user_id, include_unmatched, opened_not_applied, posted_after
        )
        return self.db.execute(
            "SELECT COUNT(*) FROM jobs JOIN user_job_state state ON state.job_key=jobs.key"
            + where,
            params,
        ).fetchone()[0]

    def _jobs_filter(
        self, source, status, query, user_id, include_unmatched, opened_not_applied,
        posted_after=None,
    ):
        clauses, params = (
            [
                "NOT EXISTS (SELECT 1 FROM user_bans b WHERE b.user_id=? "
                "AND b.normalized=normalize_company(json_extract(jobs.payload, '$.company')))"
            ],
            [user_id],
        )
        if opened_not_applied:
            clauses.append("state.opened_at IS NOT NULL AND state.applied=0")
        if source:
            clauses.append("jobs.source=?")
            params.append(source)
        if status:
            clauses.append("state.status=?")
            params.append(status)
        else:
            # Near misses have their own view; they are not discovered matches.
            clauses.append("state.status!='near_miss'")
        if query:
            clauses.append("jobs.payload LIKE ?")
            params.append("%" + query + "%")
        if not include_unmatched and status not in ("baseline", "near_miss"):
            # Keep applied/tracked offers accessible, and preserve hidden records in history.
            clauses.append(
                "(state.applied=1 OR EXISTS (SELECT 1 FROM application_tracking t "
                "WHERE t.user_id=state.user_id AND t.job_key=jobs.key AND t.active=1) OR "
                + self.INTERNSHIP_ELIGIBLE + ")"
            )
        if posted_after is not None:
            clauses.append(
                "posted_since(jobs.payload,state.last_seen,state.detected_at,?)"
            )
            params.append(posted_after)
        clauses.append("state.user_id=?")
        params.append(user_id)
        return " WHERE " + " AND ".join(clauses), params

    def term_suggestions(self, key, user_id):
        """New terms from a relevant offer's title, for each of the user's searches
        that saw it. Returns None when the offer is unknown to this account."""
        row = self.db.execute(
            "SELECT jobs.payload FROM user_job_state state JOIN jobs ON jobs.key=state.job_key "
            "WHERE state.user_id=? AND state.job_key=?",
            (user_id, key),
        ).fetchone()
        if not row:
            return None
        title = json.loads(row["payload"])["title"]
        result = []
        for search_row in self.db.execute(
            "SELECT s.id,s.config FROM searches s JOIN search_jobs sj ON sj.search_id=s.id "
            "WHERE s.user_id=? AND sj.job_key=? ORDER BY s.id",
            (user_id, key),
        ):
            config = SearchInput.model_validate_json(search_row["config"])
            terms = suggestions(title, config.keywords, config.synonyms)
            if terms:
                result.append(
                    {"search_id": search_row["id"], "search": config.name, "terms": terms}
                )
        return {"title": title, "searches": result}

    def add_synonyms(self, search_id, terms, user_id):
        current = self.search(search_id, user_id)
        if not current:
            return None
        data = SearchInput.model_validate(current).model_dump()
        data["synonyms"] = [*data["synonyms"], *terms]
        return self.update_search(search_id, SearchInput.model_validate(data), user_id)

    def mark_opened(self, key: str, user_id=1):
        """Remember the first time this user opened an offer (for "Opened, not applied")."""
        with self.db:
            result = self.db.execute(
                "UPDATE user_job_state SET opened_at=coalesce(opened_at,?) "
                "WHERE job_key=? AND user_id=?",
                (time.time(), key, user_id),
            )
        return bool(result.rowcount)

    def set_applied(self, key: str, applied: bool, user_id=1):
        with self.db:
            result = self.db.execute(
                "UPDATE user_job_state SET applied=? WHERE job_key=? AND user_id=?",
                (int(applied), key, user_id),
            )
            if not applied:
                self._remove_tracking(key, user_id)
        return bool(result.rowcount)

    def _tracking_event(self, key, user_id, kind):
        self.db.execute(
            "INSERT INTO application_events"
            "(user_id,job_key,kind,status,notes,applied_on,created_at) "
            "SELECT user_id,job_key,?,status,notes,applied_on,? FROM application_tracking "
            "WHERE user_id=? AND job_key=?",
            (kind, time.time(), user_id, key),
        )

    def _remove_tracking(self, key, user_id):
        result = self.db.execute(
            "UPDATE application_tracking SET active=0,updated_at=?,version=version+1 "
            "WHERE user_id=? AND job_key=? AND active=1",
            (time.time(), user_id, key),
        )
        if result.rowcount:
            self._tracking_event(key, user_id, "removed")
        return bool(result.rowcount)

    def add_tracking(self, key, user_id, applied_on=None):
        with self.db:
            job = self.db.execute(
                "SELECT applied FROM user_job_state WHERE user_id=? AND job_key=?",
                (user_id, key),
            ).fetchone()
            if not job:
                return None
            if not job["applied"]:
                raise ValueError("Confirm that you applied before adding this offer to tracking")
            now = time.time()
            result = self.db.execute(
                "INSERT OR IGNORE INTO application_tracking "
                "(user_id,job_key,applied_on,created_at,updated_at) VALUES (?,?,?,?,?)",
                (user_id, key, applied_on, now, now),
            )
            if result.rowcount:
                self._tracking_event(key, user_id, "added")
            elif self.db.execute(
                "UPDATE application_tracking SET active=1,updated_at=?,version=version+1 "
                "WHERE user_id=? AND job_key=? AND active=0",
                (now, user_id, key),
            ).rowcount:
                self._tracking_event(key, user_id, "readded")
        return self.tracked_application(key, user_id)

    @staticmethod
    def _decode_tracking(row):
        result = dict(row)
        payload = json.loads(result.pop("payload"))
        for field in ("title", "company", "location", "url"):
            result[field] = payload.get(field, "")
        result.pop("user_id")
        return result

    def tracked_application(self, key, user_id):
        row = self.db.execute(
            "SELECT t.*,j.payload,j.source FROM application_tracking t "
            "JOIN jobs j ON j.key=t.job_key JOIN user_job_state s "
            "ON s.user_id=t.user_id AND s.job_key=t.job_key "
            "WHERE t.user_id=? AND t.job_key=? AND t.active=1 AND s.applied=1",
            (user_id, key),
        ).fetchone()
        if not row:
            return None
        result = self._decode_tracking(row)
        result["history"] = [
            dict(event)
            for event in self.db.execute(
                "SELECT id,kind,status,notes,applied_on,created_at FROM application_events "
                "WHERE user_id=? AND job_key=? ORDER BY id DESC LIMIT 100",
                (user_id, key),
            )
        ]
        return result

    def tracked_applications(self, user_id, status=None, query=None, limit=50, offset=0):
        base = (
            " FROM application_tracking t JOIN jobs j ON j.key=t.job_key "
            "JOIN user_job_state s ON s.user_id=t.user_id AND s.job_key=t.job_key "
            "WHERE t.user_id=? AND t.active=1 AND s.applied=1"
        )
        counts = {
            row["status"]: row["n"]
            for row in self.db.execute(
                "SELECT t.status,count(*) n" + base + " GROUP BY t.status", (user_id,)
            )
        }
        params = [user_id]
        if status:
            base += " AND t.status=?"
            params.append(status)
        if query:
            base += (
                " AND instr(normalize_company(json_extract(j.payload,'$.title') || ' ' || "
                "json_extract(j.payload,'$.company')),normalize_company(?))>0"
            )
            params.append(query)
        total = self.db.execute("SELECT count(*)" + base, params).fetchone()[0]
        rows = self.db.execute(
            "SELECT t.*,j.payload,j.source"
            + base
            + " ORDER BY t.updated_at DESC,t.job_key LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
        items = [self._decode_tracking(row) for row in rows]
        return {"items": items, "total": total, "counts": counts}

    def update_tracking(self, key, user_id, update):
        with self.db:
            current = self.tracked_application(key, user_id)
            if not current:
                return None
            if current["version"] != update.version:
                raise ValueError("This application changed. Close and reopen it before saving.")
            applied_on = update.applied_on.isoformat() if update.applied_on else None
            if (current["status"], current["notes"], current["applied_on"]) != (
                update.status,
                update.notes,
                applied_on,
            ):
                self.db.execute(
                    "UPDATE application_tracking SET status=?,notes=?,applied_on=?,updated_at=?,"
                    "version=version+1 WHERE user_id=? AND job_key=?",
                    (update.status, update.notes, applied_on, time.time(), user_id, key),
                )
                self._tracking_event(key, user_id, "updated")
        return self.tracked_application(key, user_id)

    def update_tracking_status(self, key, user_id, status, version):
        """Change only the progress, leaving the person's notes and date as they are."""
        with self.db:
            current = self.tracked_application(key, user_id)
            if not current:
                return None
            # A retried request that already succeeded is not a conflict.
            if current["status"] == status:
                return current
            result = self.db.execute(
                "UPDATE application_tracking SET status=?,updated_at=?,version=version+1 "
                "WHERE user_id=? AND job_key=? AND active=1 AND version=?",
                (status, time.time(), user_id, key, version),
            )
            if not result.rowcount:
                raise ValueError("This application changed. Read it again before updating.")
            self._tracking_event(key, user_id, "automation")
        return self.tracked_application(key, user_id)

    def remove_tracking(self, key, user_id):
        with self.db:
            return self._remove_tracking(key, user_id)

    def next_delivery(self, configured_only=False):
        configured_clause = (
            "AND users.telegram_token!='' AND users.telegram_chat_id!='' "
            if configured_only
            else ""
        )
        rows = self.db.execute(
            "SELECT jobs.rowid AS job_id,jobs.key,jobs.source,jobs.payload,"
            "state.detected_at AS first_seen,state.last_seen,state.status,state.attempts,"
            "state.next_attempt,state.sent_at,"
            "state.delivery_ms,state.error,state.match_tier," + self.PRIORITY + " AS priority,"
            "state.applied,state.user_id,users.telegram_token,users.telegram_chat_id,"
            + self.INTERNSHIP_ELIGIBLE + " AS internship_eligible "
            "FROM user_job_state state JOIN jobs ON jobs.key=state.job_key "
            "JOIN users ON users.id=state.user_id WHERE state.status='pending' "
            "AND state.next_attempt<=? AND users.active=1 "
            + configured_clause
            # Priority companies jump the queue; otherwise first found, first sent.
            + "ORDER BY priority DESC,state.detected_at,jobs.key",
            (time.time(),),
        )
        for row in list(rows):
            if not row["internship_eligible"]:
                with self.db:
                    self.db.execute(
                        "UPDATE user_job_state SET status='baseline',error=? "
                        "WHERE user_id=? AND job_key=? AND status='pending'",
                        ("No longer matches your internship searches", row["user_id"], row["key"]),
                    )
                continue
            job = self.decode_job(row)
            job["user_id"] = row["user_id"]
            job["telegram_token"] = row["telegram_token"]
            job["telegram_chat_id"] = row["telegram_chat_id"]
            if not self.is_banned(job["company"], row["user_id"]):
                return job
        return None

    def delivery_sent(self, user_id, key=None, duration_ms=None):
        if isinstance(key, (int, float)) and duration_ms is None:
            user_id, key, duration_ms = 1, user_id, key
        elif key is None:
            user_id, key = 1, user_id
        with self.db:
            self.db.execute(
                "UPDATE user_job_state SET status='sent',sent_at=?,delivery_ms=?,error=NULL "
                "WHERE user_id=? AND job_key=?",
                (time.time(), duration_ms, user_id, key),
            )

    def delivery_failed(self, user_id, key=None, message=None, delay=None, permanent=False):
        if isinstance(user_id, str):
            user_id, key, message, delay = 1, user_id, key, message
        with self.db:
            self.db.execute(
                "UPDATE user_job_state SET status=?,attempts=attempts+1,error=?,next_attempt=? "
                # Alerts turned off while this one was being sent: do not queue it again.
                "WHERE user_id=? AND job_key=? AND status!='muted'",
                ("failed" if permanent else "pending", message, time.time() + delay, user_id, key),
            )

    def retry_failed(self, user_id=1):
        with self.db:
            self.db.execute(
                "UPDATE user_job_state SET status='pending',next_attempt=0 "
                "WHERE user_id=? AND status='failed'",
                (user_id,),
            )

    def summary(self, user_id=1):
        counts = {
            row[0]: row[1]
            for row in self.db.execute(
                "SELECT status,count(*) FROM user_job_state WHERE user_id=? GROUP BY status",
                (user_id,),
            )
        }
        latency_rows = self.db.execute(
            "SELECT (state.sent_at-state.detected_at)*1000 FROM user_job_state state "
            "WHERE state.user_id=? AND state.status='sent'",
            (user_id,),
        ).fetchall()
        latencies = [max(0, row[0]) for row in latency_rows if row[0] is not None]
        ordered_latencies = sorted(latencies)
        median_latency = statistics.median(ordered_latencies) if ordered_latencies else None
        p95_latency = (
            ordered_latencies[math.ceil(0.95 * len(ordered_latencies)) - 1]
            if ordered_latencies
            else None
        )
        near_misses = counts.pop("near_miss", 0)
        # Real new offers only: the first-scan baseline and near misses are not "found".
        found = self.db.execute(
            "SELECT sum(detected_at>=?),max(detected_at) FROM user_job_state "
            "WHERE user_id=? AND status IN ('pending','sent','failed','muted')",
            (time.time() - 86400, user_id),
        ).fetchone()
        return {
            "found_24h": found[0] or 0,
            "last_found_at": found[1],
            "jobs": sum(counts.values()),
            "near_miss": near_misses,
            "baseline": counts.get("baseline", 0),
            "pending": counts.get("pending", 0),
            "sent": counts.get("sent", 0),
            "failed": counts.get("failed", 0),
            # Keep the mean available to API clients, but display the median so a
            # one-time unconfigured-Telegram backlog cannot dominate the dashboard.
            "average_detection_to_delivery_ms": statistics.mean(latencies) if latencies else None,
            "median_detection_to_delivery_ms": median_latency,
            "p95_detection_to_delivery_ms": p95_latency,
            "delayed_delivery_count": sum(delay > 300_000 for delay in latencies),
        }

    def job_search_names(self, user_id, keys):
        """Map each job key to the names of this user's searches that matched it."""
        names = {}
        keys = list(dict.fromkeys(keys))
        for start in range(0, len(keys), 500):
            chunk = keys[start:start + 500]
            rows = self.db.execute(
                "SELECT sj.job_key,json_extract(s.config,'$.name') FROM search_jobs sj "
                "JOIN searches s ON s.id=sj.search_id "
                "WHERE s.user_id=? AND sj.job_key IN (" + ",".join("?" * len(chunk)) + ") "
                "ORDER BY s.id",
                [user_id, *chunk],
            )
            for key, name in rows:
                names.setdefault(key, []).append(name)
        return names

    def recent_payloads(self, since, sources, user_id):
        """Payloads of offers seen since `since` on `sources`, minus this user's bans."""
        sources = list(sources)
        return [
            row[0]
            for row in self.db.execute(
                "SELECT payload FROM jobs WHERE first_seen>=? AND source IN ("
                + ",".join("?" * len(sources))
                + ") AND NOT EXISTS (SELECT 1 FROM user_bans b WHERE b.user_id=? "
                "AND b.normalized=normalize_company(json_extract(jobs.payload, '$.company')))",
                [since, *sources, user_id],
            )
        ]
