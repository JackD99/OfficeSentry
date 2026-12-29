"""Steps that mustn't happen twice, remembered across a crash: an email, a message to Teams, a ticket.

What leaves the server can't be taken back, and it can't go in the same transaction as our record of it. So the
record is written in two steps around it (the ``once`` table, one row per step's ``key``):

* ``start`` just before it's handed over. A worker killed after that leaves the row, and whoever does the step
  next finds it ``STARTED``: it may have gone, and nothing can say.
* ``done`` or ``forget`` in the same transaction as the caller's own record of the outcome.

An email found started is never sent again by itself (``mailer.Unconfirmed``): the email history says it may have
arrived, and a person decides. A message to Teams, a webhook or Autotask only gets ``done``, so one interrupted
half-way is posted again: missing an alert is worse than reading it twice, and each carries a ``key`` that says
it's the same one.

A key names the thing done once: ``schedule:<id>:<period>``, ``run:<id>:...``. Finished steps are pruned after ``KEEP``.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .db import utcnow
from .times import ISO

STARTED, DONE = "started", "done"
KEEP = timedelta(days=30)
UNDER_WAY = timedelta(minutes=5)  # longer than handing one over takes, so an older one was interrupted


def state(conn, key: str | None) -> str | None:
    """``STARTED``, ``DONE`` or None for a step not begun (or no key: a step nobody asked to remember)."""
    if not key:
        return None
    row = conn.execute("SELECT state FROM once WHERE key = ?", (key,)).fetchone()
    return row["state"] if row else None


def under_way(conn, key: str | None, now: datetime | None = None) -> bool:
    """Whether someone started the step moments ago, so they may well still be at it."""
    if not key:
        return False
    since = ((now or datetime.now(UTC)) - UNDER_WAY).strftime(ISO)
    query = "SELECT 1 FROM once WHERE key = ? AND state = ? AND at > ?"
    return conn.execute(query, (key, STARTED, since)).fetchone() is not None


def _set(conn, key: str | None, value: str, tenant_id: int | None) -> None:
    if key:
        conn.execute(
            "INSERT INTO once (key, tenant_id, state, at) VALUES (?, ?, ?, ?)"
            " ON CONFLICT (key) DO UPDATE SET state = excluded.state, at = excluded.at",
            (key, tenant_id, value, utcnow()),
        )


def start(conn, key: str | None, tenant_id: int | None = None) -> None:
    """The step is about to happen. Commits at once, so it's never called inside a transaction."""
    if key and conn.in_transaction:
        raise RuntimeError("once.start has to commit before the step it announces")
    _set(conn, key, STARTED, tenant_id)


def owe(conn, key: str, tenant_id: int | None = None) -> None:
    """The step has to happen because of what the caller's transaction stores: ``STARTED`` until whoever does it
    says ``forget``. For one that may be done twice."""
    _set(conn, key, STARTED, tenant_id)


def done(conn, key: str | None, tenant_id: int | None = None) -> None:
    """The step is finished and never happens again, whatever its outcome was."""
    _set(conn, key, DONE, tenant_id)


def forget(conn, key: str | None) -> None:
    """The step didn't happen, or its outcome is recorded elsewhere: the next one with this key goes ahead."""
    if key:
        conn.execute("DELETE FROM once WHERE key = ?", (key,))


def prune(conn, now: datetime | None = None) -> int:
    """One that was started stays until somebody settles it, however long the server was off in between."""
    cutoff = ((now or datetime.now(UTC)) - KEEP).strftime(ISO)
    return conn.execute("DELETE FROM once WHERE state = ? AND at < ?", (DONE, cutoff)).rowcount
