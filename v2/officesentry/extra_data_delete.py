"""Deleting the extra data kept for a client (``extra_data.py``), when whoever switches it off asks for that.

The switch notes that it was asked for (``extra_data_told.forget_at``), so reports stop showing it at once. A task takes
it out of every collection and the daily history, and out of the activity history's logs. The job looks for any that's
still waiting: after a restore, that's every client this was ever asked for, since the copy brings their rows back.
"""

from __future__ import annotations

from . import events, extra_data, tasks
from .db import transaction, utcnow
from .devices import parse_ts
from .schedule import periodic


def queue(conn, tenant_id: int, user: str | None = None) -> int:
    return tasks.enqueue(conn, "extra_data_delete", key=key(tenant_id), tenant_id=tenant_id, user=user)


def key(tenant_id: int) -> str:
    return f"extra_data_delete:{tenant_id}"


def waiting(conn) -> list[int]:
    rows = conn.execute(
        "SELECT DISTINCT tenant_id FROM extra_data_told WHERE forget_at IS NOT NULL AND forgotten_at IS NULL"
    )
    return [r["tenant_id"] for r in rows]


@periodic("extra_data_delete")
def _waiting_job(ctx) -> None:
    for tenant_id in waiting(ctx.conn):
        queue(ctx.conn, tenant_id)


@tasks.handler("extra_data_delete")
def _delete_task(ctx: tasks.TaskContext) -> dict:
    tenant = ctx.tenant
    if tenant is None:
        return {"skipped": "gone"}
    from .reports import precomputed  # it builds the reports, which import the collectors

    lists = forget(ctx.conn, tenant["id"])
    if tenant["archived_at"] is None:
        # A rebuild even when one is running now: that one may have read what has just gone.
        precomputed.queue(ctx.conn, tenant["id"], rebuild=True)
    return {"lists": lists}


def forget(conn, tenant_id: int) -> int:
    """Take out what was kept for the client until it was last asked for (``forget_at``), and anything worked out from
    it. Returns how many lists of it there were. Told again since, what's been read from then on stays, apart from
    Microsoft's own logs: the next night reads those again."""
    from .reports import benchmark, kept_rows

    on = extra_data.row_for(conn, tenant_id) is not None
    row = conn.execute(
        "SELECT MAX(forget_at) FROM extra_data_told WHERE tenant_id = ? AND forgotten_at IS NULL", (tenant_id,)
    ).fetchone()
    if row[0] is None:
        return 0
    until = row[0]
    kinds = sorted({k for i in extra_data.ITEMS for k in i.kinds})
    marks = ", ".join("?" * len(kinds))
    since = "" if not on else " AND COALESCE(started_at, created_at) <= ?"
    whose = f"SELECT id FROM runs WHERE tenant_id = ?{since}"
    args = (tenant_id, until) if since else (tenant_id,)
    with transaction(conn, immediate=True):
        # What a read by day found is laid over these runs, and may hold the same.
        conn.execute(
            f"DELETE FROM day_pictures WHERE tenant_id = ? AND base_run_id IN"
            f" (SELECT run_id FROM objects WHERE kind IN ({marks}) AND run_id IN ({whose}))",
            (tenant_id, *kinds, *args),
        )
        lists = conn.execute(
            f"SELECT COUNT(*) FROM (SELECT DISTINCT run_id, kind FROM objects WHERE kind IN ({marks})"
            f" AND run_id IN ({whose}))",
            (*kinds, *args),
        ).fetchone()[0]
        conn.execute(f"DELETE FROM objects WHERE kind IN ({marks}) AND run_id IN ({whose})", (*kinds, *args))
        # The daily history never records these kinds (``retention.UNRECORDED``). This is for one that once was.
        conn.execute(f"DELETE FROM state_series WHERE tenant_id = ? AND kind IN ({marks})", (tenant_id, *kinds))
        conn.execute(
            "DELETE FROM state_packs WHERE tenant_id = ? AND id NOT IN (SELECT v.pack_id FROM state_versions v"
            " JOIN state_series s ON s.id = v.series_id WHERE s.tenant_id = ?)",
            (tenant_id, tenant_id),
        )
        conn.execute("DELETE FROM summary_cache WHERE tenant_id = ? AND kind != ?", (tenant_id, benchmark.KIND))
        kept_rows.forget(conn, tenant_id)
    for store in sorted({s for i in extra_data.ITEMS for s in i.logs}):
        if on and events.coverage(conn, tenant_id, store).read_to is None:  # not a log that can be read again
            events.prune(conn, store, None, own={tenant_id: parse_ts(until)})
        else:
            events.delete_log(conn, tenant_id, store)
    conn.execute(
        "UPDATE extra_data_told SET forgotten_at = ? WHERE tenant_id = ? AND forget_at <= ?",
        (utcnow(), tenant_id, until),
    )
    return lists
