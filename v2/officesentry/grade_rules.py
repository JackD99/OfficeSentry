"""Which of the two sets of rules a client's grade is worked out by, and since when.

2.22 made a grade count every critical or high security problem, wherever it was found (``grades.py``). That lowers some
grades although nothing changed at the client, so an install that had clients then goes on with the rules it had
(``BEFORE``) until somebody has seen whose grade changes and why, and starts the new ones (``NOW``) for every client at
once. A month approved before that keeps the rules it was approved by (``of_month``).

One setting says all of it: no row is an install that never had the old rules, an empty one is waiting, and otherwise
it's the time the new ones were started."""

from __future__ import annotations

from .db import utcnow

SETTING = "grade.counts_more_from"
BEFORE, NOW = "before", "now"


def since(conn) -> str | None:
    """When the new rules were started: "" while that's waiting, None on an install that always had them."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    return row["value"] if row else None


def waiting(conn) -> bool:
    return since(conn) == ""


def current(conn) -> str:
    return BEFORE if waiting(conn) else NOW


def of_month(conn, month: dict) -> str:
    """The rules a client's copy of a month (``month_end.report_context``) is graded by: one approved before the new
    ones were started keeps the old."""
    return BEFORE if (month.get("approved_at") or "~") < (since(conn) or "") else current(conn)


def start(conn) -> bool:
    """Grade every client by the new rules from now on. False when that was done already."""
    return conn.execute("UPDATE settings SET value = ? WHERE key = ? AND value = ''", (utcnow(), SETTING)).rowcount == 1
