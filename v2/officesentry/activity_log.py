"""Reading new entries of the activity log (``audit_log``) from where the last read stopped, for ``portal_alerts``
and ``cloud_log``.

An entry is read whatever is in its columns, and a number Office Sentry never gives doesn't move the place that was
got to: after the highest number there can be, SQLite gives new entries random ones.
"""

from __future__ import annotations

import hashlib
import sqlite3

from .text import readable

LENGTHS = {"ts": 40, "username": 256, "action": 128, "ip": 128, "detail": 20_000}  # bytes
JUMP = 1_000_000  # from one entry's number to the next: further, and Office Sentry didn't give it
HIGHEST = 2**63 - 1
UNREADABLE = "couldn't be read"  # as an entry's action, when the database is damaged there
_DAMAGED = (sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB)
_COLUMNS = ", ".join(f"substr(CAST({c} AS BLOB), 1, {n + 1}) AS {c}" for c, n in LENGTHS.items())


def find(conn, where: str, params=()) -> list[dict]:
    """The entries that ``where`` (SQL, up to its ORDER BY and LIMIT) finds, with every column as text no longer than
    its ``LENGTHS``, and "" for one that's empty."""
    rows = conn.execute(
        f"SELECT id, CAST(tenant_id AS INTEGER) AS tenant_id, {_COLUMNS} FROM audit_log {where}", params
    )
    return [
        {"id": r["id"], "tenant_id": r["tenant_id"]} | {c: readable(r[c], n) for c, n in LENGTHS.items()} for r in rows
    ]


def entry(conn, number: int) -> dict | None:
    """One entry, or None. Of one in a damaged part of the database there's only the number."""
    try:
        return next(iter(find(conn, "WHERE id = ?", (number,))), None)
    except sqlite3.DatabaseError as exc:
        if getattr(exc, "sqlite_errorcode", 0) & 0xFF not in _DAMAGED:
            raise
        return {"id": number, "tenant_id": None} | dict.fromkeys(LENGTHS, "") | {"action": UNREADABLE}


def mark(row: dict) -> str:
    """What of an entry never changes. (A count goes up, and a deleted client account's name is taken out.)"""
    return hashlib.sha256(f"{row['id']}\n{row['ts']}\n{row['action']}".encode()).hexdigest()


def new(conn, after: int, limit: int, seen=(), most: int = 0, upto: int = HIGHEST) -> tuple[list[int], int]:
    """The numbers of up to ``limit`` entries after ``after``, in order, and how many of them come before the first
    that's more than ``JUMP`` above the one before it. ``seen`` are the ones above that jump that were read before, and
    ``most`` how many there may be of those in all."""

    def numbers(count: int) -> list[int]:
        rows = conn.execute(
            "SELECT id FROM audit_log WHERE id > ? AND id <= ? ORDER BY id LIMIT ?", (after, upto, count)
        )
        return [r[0] for r in rows]

    near, place = numbers(limit), after
    for n, number in enumerate(near):
        if number - place > JUMP:
            before = set(seen)
            far = [i for i in numbers(n + most + 1)[n:] if i not in before]
            return near[:n] + far[: max(0, min(limit - n, most - len(before)))], n
        place = number
    return near, len(near)


def still_there(conn, numbers) -> list[int]:
    """Those of ``numbers`` that are still in the log."""
    return [n for n in numbers if conn.execute("SELECT 1 FROM audit_log WHERE id = ?", (n,)).fetchone()]


def place(conn) -> int:
    """The last number before the first jump, or 0: where to go on from when nothing says how far the last read got."""
    row = conn.execute(
        "SELECT id FROM (SELECT id, LEAD(id) OVER (ORDER BY id) AS next FROM audit_log WHERE id > 0)"
        " WHERE next IS NULL OR next - id > ? ORDER BY id LIMIT 1",
        (JUMP,),
    ).fetchone()
    return row[0] if row else 0
