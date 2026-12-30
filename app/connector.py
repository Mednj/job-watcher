"""Keep the Claude connector's sign-in storage off the website's loop.

The MCP package saves its sign-ins and renewals (about one an hour per connection) with
plain SQLite calls inside ``async`` methods. On the server's slow disk one save froze the
whole website for up to 3.3 s on 2026-12-30.
"""

import asyncio
import copy
import functools
import sqlite3

# Every storage call the OAuth endpoints and the token check make. None of them waits for
# anything but the database.
STORAGE_CALLS = (
    "get_client", "register_client", "authorize", "load_authorization_code",
    "exchange_authorization_code", "load_refresh_token", "exchange_refresh_token",
    "load_access_token", "revoke_token",
)


def _in_thread(method):
    @functools.wraps(method)
    async def call(*args, **kwargs):
        return await asyncio.to_thread(lambda: asyncio.run(method(*args, **kwargs)))

    return call


def keep_off_the_loop(remote, path: str) -> None:
    """Run the connector's storage in threads, and let reads go on during a save."""
    store = remote.store
    # As for the main database, a power cut can at most lose the last sign-in.
    store.db.execute("PRAGMA journal_mode=WAL")
    store.db.execute("PRAGMA synchronous=NORMAL")
    # A connection serves one call at a time, so a read on the loop would wait for a save
    # running in a thread. Reads get their own connection.
    reading = copy.copy(store)
    reading.db = sqlite3.connect(path, check_same_thread=False)
    reading.db.row_factory = sqlite3.Row
    reading.db.execute("PRAGMA query_only=ON")
    store.get_client = reading.get_client
    store.get_pending = reading.get_pending
    store.get_grant = reading.get_grant
    close = store.close

    def close_both():
        reading.db.close()
        close()

    store.close = close_both
    for name in STORAGE_CALLS:
        setattr(remote.provider, name, _in_thread(getattr(remote.provider, name)))
