"""Keep only what Office Sentry's own upgrades put in the database.

Somebody who could write to the database can leave a trigger in it that undoes what's done after a break-in: put a
password back, say. There are many ways to disguise one, so this doesn't look for them. It makes the database the
upgrades make, in memory, and takes out whatever isn't in it, word for word. Only comments and spacing may differ: they
change nothing, and an old server's can be worded differently. Tables hold what people entered, so one that was changed
isn't put right but refused (``Altered``), and nothing is done to the database.
"""

from __future__ import annotations

import logging
import re
import sqlite3
from collections import Counter
from contextlib import closing

from .db import (
    DatabaseTooNew,
    _split_statements,
    _too_new_message,
    latest_version,
    migration_files,
    schema_version,
    transaction,
)
from .text import plural

log = logging.getLogger(__name__)

# What SQLite reads as one piece: spaces, a comment, something quoted, a word or number, or a sign.
PIECE = re.compile(
    rb"""(?P<nothing>[ \t\n\f\r]+|--[^\n]*|/\*.*?(?:\*/|\Z))"""
    rb"""|'(?:[^']|'')*'|"(?:[^"]|"")*"|`(?:[^`]|``)*`|\[[^\]]*\]|[\w$\x80-\xff]+|.""",
    re.DOTALL,
)


def _words(sql: bytes | None) -> tuple[bytes, ...] | None:
    """The text without its comments and spacing."""
    if sql is None or b"\0" in sql:  # SQLite stops reading there
        return None if sql is None else (sql,)
    return tuple(m[0] for m in PIECE.finditer(sql) if not m["nothing"])


# SQLite's own, for its query planner. ``PRAGMA optimize`` makes them when it finds them useful.
STATISTICS = {
    (b"table", name, name, _words(b"CREATE TABLE %s(%s)" % (name, columns)))
    for name, columns in ((b"sqlite_stat1", b"tbl,idx,stat"), (b"sqlite_stat4", b"tbl,idx,neq,nlt,ndlt,sample"))
}

# Who can sign in, and to what. Their indexes are made again from the tables: one that leaves a row out would hide it
# from a change to every row.
SIGN_IN = (
    "api_token_tenants",
    "api_tokens",
    "client_portal",
    "roles",
    "sessions",
    "settings",
    "setup_sign_ins",
    "share_links",
    "user_access",
    "user_recovery_codes",
    "user_tenant_groups",
    "user_tenants",
    "users",
)


# Not something anybody changed: said as it is.
NOT_A_CHANGE = (sqlite3.SQLITE_FULL, sqlite3.SQLITE_IOERR, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_BUSY)


# Whatever was changed is still there, so nothing in the app can be relied on, a lockdown included.
WHAT_NOW = (
    "Close the server's firewall first, so that nobody can reach it. Then follow the steps under \"The server may be "
    'compromised", from the top.'
)


class Altered(RuntimeError):
    """The database isn't as Office Sentry made it, and can't be put right without losing something."""

    def __init__(self, what: str):
        super().__init__(f"This database was changed by something other than Office Sentry ({what}).")


def _entries(conn: sqlite3.Connection) -> list[tuple[int, int, tuple]]:
    """Everything in the schema: its row, where its content starts, and what it is (type, name, table and ``_words``).
    As bytes, which compare exactly and can always be read."""
    rows = conn.execute(
        "SELECT rowid, rootpage, CAST(type AS BLOB), CAST(name AS BLOB), CAST(tbl_name AS BLOB), CAST(sql AS BLOB)"
        " FROM main.sqlite_master ORDER BY rowid"
    ).fetchall()
    found = [(r[0], r[1], (r[2], r[3], r[4], _words(r[5]))) for r in rows]
    return [f for f in found if f[2] not in STATISTICS]


def _made_by_upgrades(version: int) -> dict[tuple, str]:
    """What the upgrades up to ``version`` make, with the statement that makes it."""
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as fresh:
        for number, path in migration_files():
            if number <= version:
                for statement in _split_statements(path.read_text(encoding="utf-8")):
                    fresh.execute(statement)
        made = dict(fresh.execute("SELECT rowid, sql FROM sqlite_master"))
        return {entry: made[row] for row, _, entry in _entries(fresh)}


def _added(conn: sqlite3.Connection, ours: dict) -> list[tuple[int, int, tuple]]:
    left, added = Counter(ours.keys()), []
    for row, page, entry in _entries(conn):
        if left[entry]:
            left[entry] -= 1
        else:
            added.append((row, page, entry))
    return added


def _said(name: bytes | None) -> str:
    return (name or b"no name").decode("utf-8", "replace")[:60]


def _read_again(conn: sqlite3.Connection) -> None:
    """Have this connection and every other one read the schema again before they next use it."""
    cookie = conn.execute("PRAGMA main.schema_version").fetchone()[0]
    conn.execute(f"PRAGMA main.schema_version = {(int(cookie) + 1) % 2**31}")
    conn.execute("PRAGMA writable_schema = RESET")


def keep_only_ours(conn: sqlite3.Connection) -> list[str]:
    """Take out everything the upgrades didn't make, and return the names. Call it inside a transaction, before
    anything else is changed. Raises ``Altered`` when a table of ours isn't as it was made."""
    if not conn.in_transaction:
        raise RuntimeError("keep_only_ours needs a transaction, to undo what it did when it can't finish")
    version = schema_version(conn)
    if version > latest_version():
        raise DatabaseTooNew(_too_new_message(conn, version, latest_version()))
    ours = _made_by_upgrades(version)
    found = _entries(conn)
    there = Counter(entry for _, _, entry in found)
    for entry in ours:
        if entry[3] is None or entry[0] == b"table":  # a table, or the index that's part of one
            if there[entry] != 1:
                raise Altered(_said(entry[2]))
    pages = Counter(r[0] for r in conn.execute("SELECT rootpage FROM main.sqlite_master") if r[0])
    if any(n > 1 for n in pages.values()):
        raise Altered("two tables or indexes with the same content")
    try:
        names = _take_out(conn, ours)
        left = {entry for _, _, entry in _entries(conn)}
        for statement in [statement for entry, statement in ours.items() if entry not in left]:
            conn.execute(statement)  # an index of ours that was gone, or wasn't as we made it
        _read_again(conn)
        for table in SIGN_IN:
            if any(entry[0] == b"table" and entry[1] == table.encode() for entry in ours):
                conn.execute(f"REINDEX main.{table}")
    except (sqlite3.DatabaseError, sqlite3.Warning) as exc:
        if (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in NOT_A_CHANGE:
            raise
        raise Altered(str(exc)) from exc
    if Counter(entry for _, _, entry in _entries(conn)) != Counter(ours.keys()):
        raise Altered(", ".join(_said(entry[1]) for _, _, entry in _added(conn, ours)) or "something is missing")
    return names


def clear_out(conn: sqlite3.Connection) -> str:
    """``keep_only_ours`` for a lockdown, which holds either way. Returns what there is to say about it, or nothing."""
    try:
        with transaction(conn):
            names = keep_only_ours(conn)
    except (Altered, DatabaseTooNew):
        found = "The database was changed by something other than Office Sentry, so a lockdown may not hold."
    else:
        if not names:
            return ""
        found = f"Office Sentry took {plural(len(names), 'thing')} out of the database that it didn't put there."
    return f"{found} Somebody may have got into the server. {WHAT_NOW}"


def _take_out(conn: sqlite3.Connection, ours: dict) -> list[str]:
    added = _added(conn, ours)
    for row, _, entry in added:  # what it was is evidence
        text = conn.execute("SELECT CAST(sql AS BLOB) FROM main.sqlite_master WHERE rowid = ?", (row,)).fetchone()[0]
        log.warning("Taking %r out of the database, which Office Sentry didn't put there: %.2000r", entry[1], text)
    # Triggers, views and virtual tables have no content of their own, so their row is all there is of them. They go
    # first and without DROP, which would run a trigger, and doesn't find one whose row was written by hand.
    conn.execute("PRAGMA writable_schema = ON")
    try:
        for row, page, _ in added:
            if not page:
                conn.execute("DELETE FROM main.sqlite_master WHERE rowid = ?", (row,))
    finally:
        conn.execute("PRAGMA writable_schema = OFF")
    _read_again(conn)
    for kind in (b"index", b"table"):  # an index's table may be one of ours
        for _, page, (was, name, _, sql) in added:
            if page and was == kind and sql is not None:
                quoted = (name or b"").decode("utf-8", "replace").replace('"', '""')
                conn.execute(f'DROP {kind.decode().upper()} main."{quoted}"')
    return [_said(entry[1]) for _, _, entry in added]
