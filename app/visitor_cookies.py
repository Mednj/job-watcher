"""Keep a public site's ordinary visitor cookies across restarts, as a browser does.

HelloWork refuses requests (HTTP 403) right after a restart, when the HTTP client has
forgotten the cookies the site gave it. These are anonymous visitor cookies: JobWatcher
never signs in to the site. Values are never logged.
"""

import json
import logging
import time
from http.cookiejar import Cookie

logger = logging.getLogger(__name__)

# Source -> the domain whose cookies are kept.
COOKIE_DOMAINS = {"hellowork": "hellowork.com"}
FIELDS = ("name", "value", "domain", "path", "secure", "expires")


def _belongs(cookie_domain, domain):
    host = cookie_domain.lstrip(".").casefold()
    return host == domain or host.endswith("." + domain)


def _state_key(source):
    return f"visitor_cookies:{source}"


def save_cookies(store, source, client):
    """Store the source's cookies when they changed since the last save."""
    domain = COOKIE_DOMAINS.get(source)
    if not domain or client is None:
        return
    kept = [
        {field: getattr(cookie, field) for field in FIELDS}
        for cookie in client.cookies.jar
        if _belongs(cookie.domain, domain) and not cookie.is_expired()
    ]
    value = json.dumps(sorted(kept, key=lambda c: (c["domain"], c["path"], c["name"])))
    if kept and store.get_state(_state_key(source)) != value:
        store.set_state(_state_key(source), value)


def load_cookies(store, client):
    """Give a new client the unexpired cookies saved before the restart."""
    for source, domain in COOKIE_DOMAINS.items():
        try:
            for item in json.loads(store.get_state(_state_key(source)) or "[]"):
                expires = item["expires"]
                if not _belongs(item["domain"], domain):
                    continue
                if expires is not None and expires <= time.time():
                    continue
                client.cookies.jar.set_cookie(
                    Cookie(
                        version=0,
                        name=str(item["name"]),
                        value=item["value"],
                        port=None,
                        port_specified=False,
                        domain=item["domain"],
                        domain_specified=item["domain"].startswith("."),
                        domain_initial_dot=item["domain"].startswith("."),
                        path=item["path"],
                        path_specified=True,
                        secure=bool(item["secure"]),
                        expires=expires,
                        discard=expires is None,
                        comment=None,
                        comment_url=None,
                        rest={},
                    )
                )
        except (ValueError, TypeError, KeyError, AttributeError):
            logger.warning("Ignored unreadable saved cookies for %s", source)
