"""Counting who has MFA again for earlier nights, once, after updating from a version that counted every row Microsoft
returned: guests, blocked accounts and people who had left too (mfa_people.py says who counts now). Without it the
monthly review and the trends would show a rise or a fall on the day of the update that nobody made.

Only the figures change, never what was read. The figure as it was is every row of the run, so it can be worked out for
as long as the run's rows are kept. A night whose rows are gone can't be counted the new way, so its figures are kept
under another name (``EARLIER``): trends and comparisons start at the first night that could be, rather than showing the
two ways of counting as a change.
"""

from __future__ import annotations

import logging
import sqlite3
import time
from collections.abc import Callable

from . import mfa_people, schedule, state_history, store
from .authmethods import mfa_set_up
from .reports import benchmark, kept_rows

log = logging.getLogger(__name__)

RECOUNTED = "mfa.recounted"  # the setting: the last client that was done, or DONE
DONE = "done"
SECONDS_PER_TICK = 10
EARLIER = "earlier."  # before the key of a figure that's still counted the old way


def recount(conn, tenant_id: int) -> int:
    """Work out every earlier run's figures the same way, each from the directory as it was last read before the next
    registration run, and set aside those that can't be. Returns how many runs were done."""
    until_run = conn.execute("SELECT IFNULL(MAX(id), 0) FROM runs").fetchone()[0]
    registrations = state_history._runs(conn, tenant_id, "mfa_registration")
    directories = state_history._runs(conn, tenant_id, "users")
    known: dict[str, dict] = {"user": {}, "mfa_registration": {}}

    def read(run_id: int, kind: str, make: Callable[[dict], object]) -> dict[str, object]:
        made = state_history.made_of(conn, run_id, kind, lambda _, data: make(data), known[kind])
        if made is None:  # not in the daily history yet
            made = {o["_id"]: make(o) for o in state_history.objects_of(conn, run_id, kind)}
        return made

    found: list[tuple[int, mfa_people.Count]] = []
    people, last, at = {}, None, -1
    for i, (run_id, _, _) in enumerate(registrations):
        until = registrations[i + 1][1] if i + 1 < len(registrations) else None
        while at + 1 < len(directories) and (until is None or directories[at + 1][1] < until):
            at += 1
        if at < 0:  # the directory hadn't been read yet
            found.append((run_id, mfa_people.count(None, state_history.objects_of(conn, run_id, "mfa_registration"))))
            continue
        if directories[at][0] != last:
            last = directories[at][0]
            people = read(last, "user", mfa_people.counted)
        found.append((run_id, mfa_people.tally(read(run_id, "mfa_registration", mfa_set_up), people)))
    with store.atomic(conn):
        for run_id, each in found:
            mfa_people.record(conn, run_id, tenant_id, each)
        _set_aside(conn, tenant_id, {run_id for run_id, _ in found}, until_run)
        # Rows made from the figures as they were.
        conn.execute("DELETE FROM rollup_cache WHERE tenant_id = ?", (tenant_id,))
        conn.execute("DELETE FROM summary_cache WHERE tenant_id = ? AND kind != ?", (tenant_id, benchmark.KIND))
        kept_rows.forget(conn, tenant_id)
    return len(found)


def _set_aside(conn, tenant_id: int, done: set[int], until_run: int) -> None:
    """Rename the figures of every finished run not in ``done``, and those left from a run that was removed. One
    after ``until_run`` finished meanwhile, and is counted the new way already."""
    marks = ",".join("?" * len(mfa_people.METRICS))
    rows = conn.execute(
        "SELECT m.rowid AS id, m.run_id FROM metrics m LEFT JOIN runs r ON r.id = m.run_id"
        f" WHERE m.tenant_id = ? AND m.key IN ({marks}) AND IFNULL(r.status, '') NOT IN ('queued', 'running')",
        (tenant_id, *mfa_people.METRICS),
    ).fetchall()
    conn.executemany(
        "UPDATE metrics SET key = ? || key WHERE rowid = ?",
        [(EARLIER, r["id"]) for r in rows if r["run_id"] not in done and (r["run_id"] or 0) <= until_run],
    )


@schedule.periodic("mfa_recount")
def _recount_job(ctx) -> None:
    """Once after updating, a few clients a minute. A client added since is counted right from its first run."""
    conn = ctx.conn
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (RECOUNTED,)).fetchone()
    mark = row["value"] if row else "0"
    if mark == DONE:
        return
    stop = time.monotonic() + SECONDS_PER_TICK
    while time.monotonic() < stop:
        tenant = conn.execute("SELECT id FROM tenants WHERE id > ? ORDER BY id LIMIT 1", (int(mark),)).fetchone()
        if tenant is not None:
            try:
                recount(conn, tenant["id"])
            except sqlite3.OperationalError:
                raise  # the database is busy: this client again in a minute
            except Exception:  # damaged history: start from the latest run, and carry on with the others
                log.exception("Counting who has MFA again failed for client %s", tenant["id"])
                mfa_people.restate(conn, tenant["id"])
                latest = store.latest_run(conn, tenant["id"], "mfa_registration")
                _set_aside(conn, tenant["id"], {latest["id"]} if latest else set(), latest["id"] if latest else 0)
        mark = DONE if tenant is None else str(tenant["id"])
        state_history._set(conn, RECOUNTED, mark)
        if mark == DONE:
            return
