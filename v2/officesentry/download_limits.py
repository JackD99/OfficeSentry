"""How much one person can download in an hour, so a stolen browser session can't take everything at once.

* **Ask again.** Past ``ask`` different clients in an hour, or for one file covering more clients than that, the next
  download asks for the password and code. Answering counts for an hour on that browser.
* **Stop.** Past ``stop`` files in an hour, downloads stop for that person until enough of them are an hour old. A file
  covering several clients counts as ``ACROSS`` files. Every Administrator is told.

A download is counted before the file is made (``claim``), in the one statement that also checks the limit: many at
once can't all pass a count taken before any of them. One that turns out to be no file (an error, say) is given back.

What isn't counted: reports sent by email or by the month-end run, reading pages, and the API and AI assistants. A
program can't type a password, and taking every client nightly is what an API is for, so there it's noticed instead:
``note_api`` counts the clients each token reads in an hour, and ``unusual_tokens`` finds one doing far more than usual.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .db import iso, transaction, try_write

HOUR = timedelta(hours=1)
ASK_KEY, STOP_KEY = "downloads.ask", "downloads.stop"  # "0" is off
KEYS = (ASK_KEY, STOP_KEY)
DEFAULTS = {ASK_KEY: 25, STOP_KEY: 300}
CHOICES = {ASK_KEY: (10, 25, 50, 100, 250, 0), STOP_KEY: (100, 200, 300, 600, 1200, 0)}
ACROSS = 10  # files that one covering several clients counts as

NEW_TOKEN = timedelta(days=7)
NEW_TOKEN_CLIENTS = 25  # more than this in an hour from a token this new: it has no usual yet
TOKEN_CLIENTS = 10  # an older token is never unusual below this
TOKEN_TIMES = 2  # nor below this many times its own busiest hour
TOKEN_PAST = timedelta(days=60)


@dataclass(frozen=True)
class Limits:
    ask: int  # 0: never
    stop: int


def limits(conn) -> Limits:
    found = dict(DEFAULTS)
    for row in conn.execute("SELECT key, value FROM settings WHERE key IN (?, ?)", KEYS):
        if row["value"].isdecimal():
            found[row["key"]] = int(row["value"])
    return Limits(found[ASK_KEY], found[STOP_KEY])


def save(conn, new: Limits) -> None:
    for key, value in ((ASK_KEY, new.ask), (STOP_KEY, new.stop)):
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, str(value)),
        )


def looser(old: Limits, new: Limits) -> bool:
    """Whether ``new`` lets anyone take more than ``old`` in either way."""
    return any(b != a and (b == 0 or (a != 0 and b > a)) for a, b in ((old.ask, new.ask), (old.stop, new.stop)))


def described(now: Limits) -> str:
    ask = f"asks after {now.ask} clients" if now.ask else "never asks"
    return f"{ask}, " + (f"stops at {now.stop} files" if now.stop else "never stops")


# -- One download -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Claim:
    id: int | None  # None: over the limit, and nothing was counted
    clients: int = 0  # different clients this hour, this one included: what ``Limits.ask`` is compared with


def claim(conn, user_id: int, now: datetime, limit: int, tenant_id: int | None = None, covers: int = 0) -> Claim:
    """Count one download. ``covers``: how many clients are in a file that is about several."""
    files = ACROSS if covers else 1
    since = _exact(now - HOUR)
    row = conn.execute(
        "INSERT INTO download_claims (user_id, tenant_id, files, covers, at)"
        " SELECT :user, :tenant, :files, :covers, :at WHERE :limit = 0 OR :files + COALESCE("
        "(SELECT SUM(files) FROM download_claims WHERE user_id = :user AND at > :since), 0) <= :limit RETURNING id",
        {
            "user": user_id,
            "tenant": tenant_id,
            "files": files,
            "covers": covers,
            "at": _exact(now),
            "since": since,
            "limit": limit,
        },
    ).fetchone()
    if row is None:
        return Claim(None)
    one = conn.execute(
        "SELECT COUNT(DISTINCT tenant_id) FROM download_claims WHERE user_id = ? AND at > ?", (user_id, since)
    ).fetchone()[0]
    return Claim(row["id"], max(one, covers))


def give_back(conn, claim_id: int) -> None:
    try_write(conn, "DELETE FROM download_claims WHERE id = ?", (claim_id,))


def free_at(conn, user_id: int, now: datetime, limit: int, files: int = 1) -> datetime:
    """When this person can next download something that counts as ``files``."""
    rows = conn.execute(
        "SELECT files, at FROM download_claims WHERE user_id = ? AND at > ? ORDER BY at, id",
        (user_id, _exact(now - HOUR)),
    ).fetchall()
    over = sum(r["files"] for r in rows) + files - limit
    for r in rows:
        over -= r["files"]
        if over <= 0:
            return datetime.fromisoformat(r["at"]) + HOUR
    return now + HOUR


def told_lately(conn, username: str, now: datetime) -> bool:
    """Whether the activity log says already that this person was stopped this hour."""
    return (
        conn.execute(
            "SELECT 1 FROM audit_log WHERE action = 'downloads_stopped' AND username = ? AND ts > ? LIMIT 1",
            (username, iso(now - HOUR)),
        ).fetchone()
        is not None
    )


def _exact(at: datetime) -> str:
    """To the microsecond, always as long, so they sort as text."""
    return at.astimezone(UTC).isoformat(timespec="microseconds")


# -- The API and AI assistants ------------------------------------------------------------------------------------


def note_api(conn, token_id: int, tenant_ids: set[int], now: datetime) -> None:
    """Note which clients' data a token has just been given. Best effort, like the rest of what's kept of its use."""
    hour = now.strftime("%Y-%m-%dT%H")
    known = {
        r[0] for r in conn.execute("SELECT tenant_id FROM api_reads WHERE token_id = ? AND hour = ?", (token_id, hour))
    }
    if not (fresh := tenant_ids - known):
        return
    marks = ", ".join("(?, ?, ?)" for _ in fresh)
    values = [v for t in sorted(fresh) for v in (token_id, hour, t)]
    if try_write(conn, f"INSERT OR IGNORE INTO api_reads (token_id, hour, tenant_id) VALUES {marks}", values):
        try_write(
            conn,
            "INSERT INTO api_hours (token_id, hour, clients) SELECT ?1, ?2, COUNT(*) FROM api_reads"
            " WHERE token_id = ?1 AND hour = ?2 GROUP BY token_id"
            " ON CONFLICT (token_id, hour) DO UPDATE SET clients = excluded.clients",
            (token_id, hour),
        )


@dataclass(frozen=True)
class Unusual:
    token_id: int
    name: str
    username: str
    clients: int
    busiest: int | None  # None: it's new


def unusual_tokens(conn, now: datetime) -> list[Unusual]:
    """Tokens that have read far more clients this hour, or the last, than they usually do."""
    lately = [(now - back).strftime("%Y-%m-%dT%H") for back in (timedelta(), HOUR)]
    found = []
    for r in conn.execute(
        "SELECT h.token_id, MAX(h.clients) AS clients, t.name, t.created_at, u.username FROM api_hours h"
        " JOIN api_tokens t ON t.id = h.token_id JOIN users u ON u.id = t.user_id"
        " WHERE h.hour IN (?, ?) GROUP BY h.token_id",
        lately,
    ).fetchall():
        if r["created_at"] > iso(now - NEW_TOKEN):
            if r["clients"] > NEW_TOKEN_CLIENTS:
                found.append(Unusual(r["token_id"], r["name"], r["username"], r["clients"], None))
            continue
        busiest = conn.execute(
            "SELECT COALESCE(MAX(clients), 0) FROM api_hours WHERE token_id = ? AND hour < ?",
            (r["token_id"], min(lately)),
        ).fetchone()[0]
        if r["clients"] >= max(TOKEN_CLIENTS, TOKEN_TIMES * busiest):
            found.append(Unusual(r["token_id"], r["name"], r["username"], r["clients"], busiest))
    return found


def prune(conn, now: datetime | None = None) -> None:
    now = now or datetime.now(UTC)
    with transaction(conn):
        conn.execute("DELETE FROM download_claims WHERE at <= ?", (_exact(now - HOUR),))
        conn.execute("DELETE FROM api_reads WHERE hour < ?", ((now - 2 * HOUR).strftime("%Y-%m-%dT%H"),))
        conn.execute("DELETE FROM api_hours WHERE hour < ?", ((now - TOKEN_PAST).strftime("%Y-%m-%dT%H"),))
