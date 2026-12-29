"""Data access for tenants, connections, runs and snapshots."""

from __future__ import annotations

import json
import sqlite3
import zlib
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

from . import __version__, tenant_keys
from .db import transaction, utcnow

ISO = "%Y-%m-%dT%H:%M:%SZ"


def atomic(conn):
    """A write transaction, or the caller's own when it already has one open."""
    return nullcontext(conn) if conn.in_transaction else transaction(conn, immediate=True)


# -- App connections ---------------------------------------------------------


# app_connections.kind: the shared read-only app, the audit log (auditlog/), the Defender app (defender_app.py)
MAIN, AUDIT, DEFENDER = "main", "audit", "defender"


def create_connection(
    conn,
    vault,
    name: str,
    cert,
    client_id: str | None = None,
    multi_tenant: bool = True,
    cloud: str = "commercial",
    kind: str = MAIN,
) -> int:
    """An app registration Office Sentry signs in as, in one Microsoft cloud (``clouds.py``)."""
    with atomic(conn):
        cur = conn.execute(
            "INSERT INTO app_connections (name, client_id, multi_tenant, cert_pem, key_enc, thumbprint,"
            " not_after, created_at, cloud, kind) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                name,
                client_id,
                int(multi_tenant),
                cert.cert_pem,
                "",
                cert.thumbprint,
                cert.not_after.strftime("%Y-%m-%dT%H:%M:%SZ"),
                utcnow(),
                cloud,
                kind,
            ),
        )
        # The key is sealed together with its row's id, which exists only now.
        conn.execute(
            "UPDATE app_connections SET key_enc = ? WHERE id = ?",
            (tenant_keys.protect(conn, vault, cur.lastrowid, cert.thumbprint, cert.key_pem), cur.lastrowid),
        )
    return cur.lastrowid


def get_connection(conn, connection_id: int, kind: str | None = None):
    """The app connection, or None. With ``kind``, only a connection of that kind (a tenant's connection, chosen
    in a form, is always a ``MAIN`` one)."""
    row = conn.execute("SELECT * FROM app_connections WHERE id = ?", (connection_id,)).fetchone()
    return row if row is not None and (kind is None or row["kind"] == kind) else None


def list_connections(conn, kind: str | None = MAIN):
    """App connections of one kind, the shared read-only app's by default; ``kind=None`` for every one."""
    if kind is None:
        return conn.execute("SELECT * FROM app_connections ORDER BY id").fetchall()
    return conn.execute("SELECT * FROM app_connections WHERE kind = ? ORDER BY id", (kind,)).fetchall()


# -- Tenants -----------------------------------------------------------------


LAST_TENANT_ID = "tenants.last_id"  # settings: the highest client id ever handed out


def create_tenant(conn, name: str, tenant_ref: str, connection_id: int | None, cloud: str = "commercial") -> int:
    """A new client, with an id no client has had before. SQLite would hand out a deleted newest client's id
    again, and the activity log keeps a deleted client's rows (``lifecycle.KEPT``), so the new client would
    show them to whoever is granted it."""
    with atomic(conn):
        # Until the first client is made with this, the activity log's ids stand in for the ones handed out.
        cur = conn.execute(
            "INSERT INTO tenants (id, name, tenant_ref, connection_id, created_at, cloud) SELECT MAX("
            " COALESCE((SELECT MAX(id) FROM tenants), 0), COALESCE((SELECT CAST(value AS INTEGER) FROM settings"
            " WHERE key = ?), (SELECT MAX(tenant_id) FROM audit_log), 0)) + 1, ?, ?, ?, ?, ?",
            (LAST_TENANT_ID, name, tenant_ref, connection_id, utcnow(), cloud),
        )
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (LAST_TENANT_ID, str(cur.lastrowid)),
        )
    return cur.lastrowid


def get_tenant(conn, tenant_id: int):
    return conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()


def tenant_capabilities(tenant) -> dict:
    return json.loads(tenant["capabilities"] or "{}")


def set_capabilities(conn, tenant_id: int, caps: dict) -> None:
    conn.execute("UPDATE tenants SET capabilities = ? WHERE id = ?", (json.dumps(caps, sort_keys=True), tenant_id))


# -- Runs --------------------------------------------------------------------


# Queue priorities: someone is waiting for these (1), or nobody is (0).
PRIORITY_WAITING = 1
PRIORITY_NIGHTLY = 0

# A claimed run or task belongs to its worker until its lease runs out. The worker renews the
# leases of what it is running every ``worker.HEARTBEAT_EVERY`` seconds, so only a worker that
# has died lets one lapse (``expire_run_leases``, ``tasks.expire_leases``).
LEASE = timedelta(minutes=5)


def lease_until(now: datetime | None = None) -> str:
    return ((now or datetime.now(UTC)) + LEASE).strftime(ISO)


# A run that failed for a reason that passes by waiting (Microsoft busy or out of reach, the worker restarted
# mid-run: ``worker.passing``) is tried again this long after each failure, so up to two more times, about
# 20 minutes and then 2 hours later. A failure that needs someone to act first (a permission, a licence, the
# client removed the app, a bug) is never tried again by itself.
RETRY_DELAYS = (timedelta(minutes=20), timedelta(hours=2))
WORKER_STOPPED = "The worker stopped before the run finished (a restart or an update)."


def plan_retry(conn, run_id: int, now: datetime | None = None) -> str | None:
    """Mark a failed run to be tried again (``retry_at``) unless its failure has had every try. Returns when."""
    run = conn.execute("SELECT id, retry_of FROM runs WHERE id = ?", (run_id,)).fetchone()
    if run is None:
        return None
    first = run["retry_of"] or run["id"]
    tries = conn.execute("SELECT COUNT(*) FROM runs WHERE retry_of = ?", (first,)).fetchone()[0]
    if tries >= len(RETRY_DELAYS):
        return None
    when = ((now or datetime.now(UTC)) + RETRY_DELAYS[tries]).strftime(ISO)
    conn.execute("UPDATE runs SET retry_at = ? WHERE id = ?", (when, run_id))
    return when


def retry_pending(run, now: datetime | None = None) -> bool:
    """Whether this failed run is still to be tried again by itself (its retry isn't queued yet)."""
    at = (now or datetime.now(UTC)).strftime(ISO)
    return bool(run["status"] == "failed" and run["retry_at"] and run["retry_at"] > at)


def queue_retries(conn, now: datetime | None = None) -> int:
    """Queue the retries that are due (the worker's housekeeping, every minute). Returns how many it queued.

    A retry isn't queued once anything newer of that tenant and data source has been (someone pressed Refresh,
    the next night's run), or for a paused, archived or deleted client. Only failures planned in the last day
    are looked at, through the partial index on ``retry_at``.
    """
    now = now or datetime.now(UTC)
    due = conn.execute(
        "SELECT r.* FROM runs r INDEXED BY idx_runs_retry_at JOIN tenants t ON t.id = r.tenant_id"
        " WHERE r.retry_at > ? AND r.retry_at <= ? AND r.status = 'failed'"
        " AND t.enabled = 1 AND t.archived_at IS NULL"
        " AND NOT EXISTS (SELECT 1 FROM runs n WHERE n.tenant_id = r.tenant_id AND n.collector = r.collector"
        " AND n.id > r.id) ORDER BY r.retry_at, r.id",
        ((now - timedelta(days=1)).strftime(ISO), now.strftime(ISO)),
    ).fetchall()
    for run in due:
        enqueue_run(
            conn,
            run["tenant_id"],
            run["collector"],
            trigger=run["trigger"],
            scheduled_for=run["scheduled_for"],
            priority=PRIORITY_NIGHTLY,  # nobody is waiting on the page for it
            retry_of=run["retry_of"] or run["id"],
        )
    return len(due)


def enqueue_run(
    conn,
    tenant_id: int,
    collector: str,
    trigger: str = "manual",
    requested_by: str | None = None,
    scheduled_for: str | None = None,
    priority: int | None = None,
    retry_of: int | None = None,
) -> int:
    """Queue a run unless one for the same tenant+collector is already pending.

    Manual runs default to ``PRIORITY_WAITING``, so "Run now" goes ahead of the
    nightly backlog; asking again for a run already queued raises its priority.
    ``retry_of`` makes it a retry (``queue_retries``) of that run's failure.
    """
    if priority is None:
        priority = PRIORITY_WAITING if trigger == "manual" else PRIORITY_NIGHTLY
    with transaction(conn, immediate=True):
        existing = conn.execute(
            "SELECT id, status, priority FROM runs WHERE tenant_id = ? AND collector = ?"
            " AND status IN ('queued', 'running')",
            (tenant_id, collector),
        ).fetchone()
        if existing:
            if existing["status"] == "queued" and existing["priority"] < priority:
                conn.execute("UPDATE runs SET priority = ? WHERE id = ?", (priority, existing["id"]))
            return existing["id"]
        cur = conn.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, requested_by, scheduled_for,"
            " created_at, priority, retry_of) VALUES (?, ?, 'queued', ?, ?, ?, ?, ?, ?)",
            (tenant_id, collector, trigger, requested_by, scheduled_for, utcnow(), priority, retry_of),
        )
        return cur.lastrowid


def claim_next_run(conn):
    """Atomically move the next queued run to 'running' and return it.

    Highest priority first, then oldest. A tenant runs one collector at a time,
    so parallel workers spread over tenants (Microsoft throttles per tenant)
    and a tenant's findings are synced by one run at a time.

    Runs of paused or archived tenants stay queued (pausing removes them, so
    only a run queued in the same moment can be left) and are never claimed.
    """
    with transaction(conn, immediate=True):
        # Nearly every run has finished, so the planner's statistics make status look unselective;
        # INDEXED BY keeps this to the few queued and running rows rather than every run.
        row = conn.execute(
            "SELECT r.id FROM runs r INDEXED BY idx_runs_status CROSS JOIN tenants t ON t.id = r.tenant_id"
            " WHERE r.status = 'queued' AND t.enabled = 1 AND t.archived_at IS NULL"
            " AND r.tenant_id NOT IN (SELECT tenant_id FROM runs INDEXED BY idx_runs_status WHERE status = 'running')"
            " ORDER BY r.priority DESC, r.created_at, r.id LIMIT 1"
        ).fetchone()
        if not row:
            return None
        conn.execute(
            "UPDATE runs SET status = 'running', started_at = ?, lease_until = ? WHERE id = ?",
            (utcnow(), lease_until(), row["id"]),
        )
        return conn.execute("SELECT * FROM runs WHERE id = ?", (row["id"],)).fetchone()


def finish_run(
    conn, run_id: int, status: str, error: str | None = None, follow_up: bool = False, faults: str | None = None
) -> None:
    """Record how a run ended. With ``follow_up`` the caller goes on to what follows it (``worker._follow``) and
    keeps the run's lease until ``followed_up``, so another worker does that if this one stops first. ``faults`` is
    what stopped it or part of it (``faults.packed``), or None when that isn't known."""
    conn.execute(
        "UPDATE runs SET status = ?, error = ?, finished_at = ?, lease_until = ?, follow_up = ?,"
        " faults = ?, app_version = ?,"
        " object_count = (SELECT COALESCE(SUM(items), 0) FROM objects WHERE run_id = ?) WHERE id = ?",
        (
            status,
            error,
            utcnow(),
            lease_until() if follow_up else None,
            int(follow_up),
            faults,
            __version__,
            run_id,
            run_id,
        ),
    )


def followed_up(conn, run_id: int) -> None:
    conn.execute("UPDATE runs SET follow_up = 0, lease_until = NULL WHERE id = ?", (run_id,))


FOLLOW_UP_TRIES = 3  # workers that may start on what follows one run, before it's left to the next collection


def claim_follow_up(conn, now: datetime | None = None):
    """Take over a finished run whose worker stopped before what follows it was done, or None. Read first without
    the write lock: there's nearly always nothing to take. One that has stopped ``FOLLOW_UP_TRIES`` workers may
    be what stops them, so it's given up."""
    now = now or datetime.now(UTC)
    left = (
        "SELECT * FROM runs INDEXED BY idx_runs_follow_up WHERE follow_up > 0"
        " AND status IN ('succeeded', 'partial', 'failed') AND (lease_until IS NULL OR lease_until < ?)"
        " ORDER BY id LIMIT 1"
    )
    if conn.execute(left, (now.strftime(ISO),)).fetchone() is None:
        return None
    with transaction(conn, immediate=True):
        run = conn.execute(left, (now.strftime(ISO),)).fetchone()
        if run is None:
            return None
        # A run whose worker died collecting starts at 1 with nobody having begun on what follows it.
        if run["follow_up"] > FOLLOW_UP_TRIES:
            followed_up(conn, run["id"])
            log_event(conn, run["id"], "error", "Gave up updating the findings: the worker stopped each time")
            return None
        conn.execute(
            "UPDATE runs SET lease_until = ?, follow_up = follow_up + 1 WHERE id = ?", (lease_until(now), run["id"])
        )
    return run


def renew_run_leases(conn, run_ids, now: datetime | None = None) -> None:
    """Keep the runs this worker is executing claimed (``worker._heartbeat_thread``)."""
    ids = list(run_ids)
    if ids:
        conn.execute(
            "UPDATE runs SET lease_until = ? WHERE (status = 'running' OR follow_up > 0)"
            f" AND id IN ({','.join('?' * len(ids))})",
            (lease_until(now), *ids),
        )


def expire_run_leases(conn, now: datetime | None = None, held=()) -> int:
    """Fail runs left 'running' by a worker that stopped: their lease ran out (or, from before leases,
    they never had one). ``held`` are runs this process is executing, never expired here."""
    now_iso = (now or datetime.now(UTC)).strftime(ISO)
    held = list(held)
    with atomic(conn):
        stopped = conn.execute(
            "UPDATE runs SET status = 'failed', finished_at = ?, error = ?, lease_until = NULL, follow_up = 1"
            " WHERE id IN (SELECT id FROM runs INDEXED BY idx_runs_status WHERE status = 'running'"
            f" AND (lease_until IS NULL OR lease_until < ?)) AND id NOT IN ({','.join('?' * len(held))}) RETURNING id",
            (utcnow(), WORKER_STOPPED, now_iso, *held),
        ).fetchall()
        for row in stopped:  # nothing was wrong with the client: try again (a restart for an update, say)
            plan_retry(conn, row["id"])
    return len(stopped)


def log_event(conn, run_id: int, level: str, message: str) -> None:
    conn.execute(
        "INSERT INTO run_events (run_id, ts, level, message) VALUES (?, ?, ?, ?)",
        (run_id, utcnow(), level, message[:2000]),
    )


def says(conn, run_id: int, start: str) -> bool:
    """Whether a run has a warning that starts like this."""
    row = conn.execute(
        "SELECT 1 FROM run_events WHERE run_id = ? AND level = 'warning' AND substr(message, 1, ?) = ? LIMIT 1",
        (run_id, len(start), start),
    ).fetchone()
    return row is not None


def latest_run(conn, tenant_id: int, collector: str, successful: bool = True):
    statuses = ("succeeded", "partial") if successful else ("succeeded", "partial", "failed")
    return conn.execute(
        f"SELECT * FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ({','.join('?' * len(statuses))})"
        " ORDER BY id DESC LIMIT 1",  # by number, never by date, as in latest_runs_sql
        (tenant_id, collector, *statuses),
    ).fetchone()


def latest_runs_sql(where: str = "") -> str:
    """SQL for the newest run of each of ``:tenant``'s data sources, among those that meet ``where``.

    It looks up each source's newest run rather than reading the numbers of them all: a client has some 20,000 after a
    year, and every report and every line of the pages over every client asks. The newest is the one with the highest
    number, never the latest date: after a server's clock ran ahead and was put right, that would be old data."""
    meets = f" AND {where}" if where else ""
    return f"""
        WITH RECURSIVE source(collector) AS (
            SELECT MIN(collector) FROM runs WHERE tenant_id = :tenant
            UNION ALL
            SELECT (SELECT MIN(collector) FROM runs WHERE tenant_id = :tenant AND collector > source.collector)
            FROM source WHERE source.collector IS NOT NULL
        )
        SELECT runs.* FROM source JOIN runs ON runs.id = (
            SELECT id FROM runs INDEXED BY idx_runs_number
            WHERE tenant_id = :tenant AND collector = source.collector AND id > 0{meets} ORDER BY id DESC LIMIT 1
        )"""


# -- Snapshot data -----------------------------------------------------------
#
# A run's objects are stored compressed. Each ``objects`` row whose ``data`` is a
# BLOB is a pack: consecutive objects of one run and kind, in object id order,
# keyed by its first object's id, with ``items`` saying how many it holds. Inside,
# each object is one line of ``json.dumps([object_id, data], sort_keys=True)``,
# and the lines are compressed together: collected data takes about a
# thirteenth of the room it took as one row per object (scripts/scale_data.py,
# 200 tenants: 10.4 GB to 0.8 GB). Rows written before packing
# hold one object as JSON text (``items`` 1); every reader here takes both, and
# ``packing.py`` converts old rows in the background.
#
# Read objects through these functions, never ``objects.data`` directly, and count
# them with SUM(items) rather than COUNT(*).

PACK_ZLIB = b"\x01"  # the format byte every pack starts with: zlib-compressed lines
PACK_BYTES = 256 * 1024  # uncompressed bytes per pack, so finding one object reads a small pack
PACK_LEVEL = 6


def _line(object_id: str, data) -> bytes:
    return json.dumps([object_id, data], sort_keys=True).encode()


def _pack_rows(lines: dict[str, bytes]) -> list[tuple[str, int, bytes]]:
    """(first object id, objects, compressed blob) for each pack of ``lines`` ({object id: line})."""
    packs, chunk, size = [], [], 0
    for object_id in sorted(lines):
        chunk.append((object_id, lines[object_id]))
        size += len(lines[object_id]) + 1
        if size >= PACK_BYTES:
            packs.append(chunk)
            chunk, size = [], 0
    if chunk:
        packs.append(chunk)
    return [(c[0][0], len(c), PACK_ZLIB + zlib.compress(b"\n".join(line for _, line in c), PACK_LEVEL)) for c in packs]


def pack_lines(blob: bytes) -> list[bytes]:
    """The object lines in a pack."""
    if blob[:1] != PACK_ZLIB:
        raise ValueError(f"unknown object pack format {blob[:1]!r}")
    return zlib.decompress(blob[1:]).split(b"\n")


def read_lines(lines: list[bytes]) -> list[list]:
    """[object id, data] for each line, read as one JSON list: a third quicker than one at a time, and the objects
    share one copy of each field's name, which is most of what they'd take in memory."""
    return json.loads(b"[%s]" % b",".join(lines))


def write_packs(conn, run_id: int, kind: str, lines: dict[str, bytes]) -> None:
    """Replace everything stored for the run and kind with packs of ``lines`` ({object id: line})."""
    conn.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (run_id, kind))
    conn.executemany(
        "INSERT INTO objects (run_id, kind, object_id, data, items) VALUES (?, ?, ?, ?, ?)",
        [(run_id, kind, first, blob, n) for first, n, blob in _pack_rows(lines)],
    )


def stored_lines(conn, run_id: int, kind: str) -> dict[str, bytes]:
    """{object id: line} of everything stored for the run and kind, packed or not."""
    lines: dict[str, bytes] = {}
    for row in conn.execute(
        "SELECT object_id, data FROM objects WHERE run_id = ? AND kind = ? ORDER BY object_id", (run_id, kind)
    ):
        if isinstance(row["data"], bytes):
            lines.update((json.loads(line)[0], line) for line in pack_lines(row["data"]))
        else:  # the stored JSON as it is, so it reads back exactly as before
            lines[row["object_id"]] = b"[%s, %s]" % (json.dumps(row["object_id"]).encode(), row["data"].encode())
    return lines


def add_objects(conn, run_id: int, kind: str, items: list[tuple[str, dict]]) -> None:
    """Store objects for a run, compressed. An id stored before for the run and kind is replaced."""
    if not items:
        return
    lines = {}
    if conn.execute("SELECT 1 FROM objects WHERE run_id = ? AND kind = ? LIMIT 1", (run_id, kind)).fetchone():
        lines = stored_lines(conn, run_id, kind)  # a second batch of the same kind: repack them together
    for obj_id, data in items:
        lines[str(obj_id)] = _line(str(obj_id), data)
    write_packs(conn, run_id, kind, lines)


def _objects_in(rows, needle: bytes | None = None):
    """(kind, object id, data) for each object in stored rows, in stored order. With ``needle``, only objects
    whose JSON contains it are parsed (a cheap first filter)."""
    for row in rows:
        if isinstance(row["data"], bytes):
            for object_id, data in read_lines([x for x in pack_lines(row["data"]) if needle is None or needle in x]):
                yield row["kind"], object_id, data
        elif needle is None or needle in row["data"].encode():
            yield row["kind"], row["object_id"], json.loads(row["data"])


def run_objects(conn, run_id: int, kind: str | None = None, limit: int | None = None) -> list[dict]:
    """A run's objects (of one kind), each with ``_kind`` and ``_id``, ordered by kind then object id."""
    sql = "SELECT kind, object_id, data FROM objects WHERE run_id = ?"
    args: list = [run_id]
    if kind:
        sql += " AND kind = ?"
        args.append(kind)
    out = []
    for obj_kind, object_id, data in _objects_in(conn.execute(sql + " ORDER BY kind, object_id", args)):
        out.append(dict(data, _kind=obj_kind, _id=object_id))
        if limit and len(out) >= limit:
            break
    return out


def find_object(conn, run_id: int, kind: str, object_id: str):
    """One object of a run by its id, or None. Reads only the pack that would hold it."""
    row = conn.execute(
        "SELECT kind, object_id, data FROM objects WHERE run_id = ? AND kind = ? AND object_id <= ?"
        " ORDER BY object_id DESC LIMIT 1",
        (run_id, kind, object_id),
    ).fetchone()
    if row is None:
        return None
    if not isinstance(row["data"], bytes):
        return json.loads(row["data"]) if row["object_id"] == object_id else None
    start = _line(object_id, None)[: -len(b"null]")]  # '["<id>", '
    for line in pack_lines(row["data"]):
        if line.startswith(start):
            return json.loads(line)[1]
    return None


def _snapshot_runs(conn, tenant_id: int, collector: str):
    return conn.execute(
        "SELECT id, finished_at FROM runs WHERE tenant_id = ? AND collector = ? AND status IN ('succeeded', 'partial')"
        " ORDER BY finished_at, id",
        (tenant_id, collector),
    ).fetchall()


def object_copies(conn, tenant_id: int, collector: str, kind: str, object_id: str) -> list[tuple[str, dict]]:
    """(finished at, data) of one object in each of the collector's successful runs that still holds it,
    oldest first."""
    out = []
    for run in _snapshot_runs(conn, tenant_id, collector):
        data = find_object(conn, run["id"], kind, object_id)
        if data is not None:
            out.append((run["finished_at"], data))
    return out


def matching_objects(
    conn, tenant_id: int, collector: str, kind: str, field: str, value: str
) -> list[tuple[str, str, int, dict]]:
    """(object id, finished at, run ID, data) of every object of the kind whose ``field`` is ``value``, across
    the collector's successful runs that still hold objects, oldest run first, then by object id."""
    needle = json.dumps(value).encode() if isinstance(value, str) else None
    out = []
    for run in _snapshot_runs(conn, tenant_id, collector):
        rows = conn.execute(
            "SELECT kind, object_id, data FROM objects WHERE run_id = ? AND kind = ? ORDER BY object_id",
            (run["id"], kind),
        )
        for _, object_id, data in _objects_in(rows, needle):
            if isinstance(data, dict) and data.get(field) == value:
                out.append((object_id, run["finished_at"], run["id"], data))
    return out


def add_metric(conn, run_id: int, tenant_id: int, key: str, value: float) -> None:
    conn.execute(
        "INSERT INTO metrics (run_id, tenant_id, key, value, captured_at) VALUES (?, ?, ?, ?, ?)",
        (run_id, tenant_id, key, float(value), utcnow()),
    )


def metric_history(conn, tenant_id: int, key: str, since: str | None = None) -> list[sqlite3.Row]:
    sql = "SELECT value, captured_at FROM metrics WHERE tenant_id = ? AND key = ?"
    args: list = [tenant_id, key]
    if since:
        sql += " AND captured_at >= ?"
        args.append(since)
    return conn.execute(sql + " ORDER BY captured_at", args).fetchall()


def published_metric_history(conn, tenant_id: int, key: str, since: str | None = None) -> list[sqlite3.Row]:
    """Metric history for reports: succeeded and partial runs, plus rows with no run (kept after a run was
    removed). Failed and in-progress runs stay in ``metric_history`` for diagnostics."""
    sql = (
        "SELECT m.value, m.captured_at FROM metrics m LEFT JOIN runs r ON r.id = m.run_id"
        " WHERE m.tenant_id = ? AND m.key = ? AND (m.run_id IS NULL OR r.status IN ('succeeded', 'partial'))"
    )
    args: list = [tenant_id, key]
    if since:
        sql += " AND m.captured_at >= ?"
        args.append(since)
    return conn.execute(sql + " ORDER BY m.captured_at", args).fetchall()


@dataclass(frozen=True)
class Whose:
    """Which tenants a retention step is about, as a condition on a table's ``tenant_id``."""

    sql: str = "1 = 1"
    args: tuple = ()

    @classmethod
    def only(cls, tenant_ids) -> Whose:
        ids = tuple(sorted(tenant_ids))
        return cls(f"tenant_id IN ({','.join('?' * len(ids))})", ids)

    @classmethod
    def but(cls, tenant_ids) -> Whose:
        ids = tuple(sorted(tenant_ids))
        return cls(f"tenant_id NOT IN ({','.join('?' * len(ids))})", ids) if ids else cls()


EVERYONE = Whose()


def snapshots_to_keep(
    conn, keep_daily: int = 30, keep_monthly: int = 12, tz: str = "UTC", whose: Whose = EVERYONE
) -> set[int]:
    """Run IDs whose objects the retention policy keeps.

    Per tenant and collector, among successful runs: the last run of each of
    the ``keep_daily`` most recent days with a run, and the last run of each
    of the ``keep_monthly`` most recent months. The latest run is always one
    of those. Days and months are in the portal's timezone.
    """
    zone = ZoneInfo(tz)
    keep: set[int] = set()
    days: dict[tuple, list] = {}
    months: dict[tuple, list] = {}
    labels: dict[str, tuple] = {}  # (day, month) by the minute: thousands of runs finish in the same few hundred
    # Runs already pruned can't be kept again, so they're skipped: after a year
    # nearly every run has been pruned and reading them all took seconds.
    rows = conn.execute(
        "SELECT id, tenant_id, collector, finished_at FROM runs"
        " WHERE status IN ('succeeded', 'partial') AND finished_at IS NOT NULL"
        f" AND {whose.sql} AND EXISTS (SELECT 1 FROM objects o WHERE o.run_id = runs.id)"
        " ORDER BY tenant_id, collector, finished_at DESC, id DESC",
        whose.args,
    )
    for r in rows:
        group = (r["tenant_id"], r["collector"])
        if (minute := r["finished_at"][:16]) not in labels:
            local = datetime.fromisoformat(f"{minute}+00:00").astimezone(zone)
            labels[minute] = (local.date(), (local.year, local.month))
        day, month = labels[minute]
        # Rows arrive newest first, so the first run seen in a day/month is its last.
        for buckets, label, limit in (
            (days, day, keep_daily),
            (months, month, keep_monthly),
        ):
            seen = buckets.setdefault(group, [])
            if len(seen) < limit and (not seen or seen[-1] != label):
                seen.append(label)
                keep.add(r["id"])
    return keep


def snapshots_to_prune(
    conn,
    keep_daily: int = 30,
    keep_monthly: int = 12,
    tz: str = "UTC",
    grace_hours: int = 24,
    whose: Whose = EVERYONE,
) -> list[int]:
    """Run IDs whose objects ``prune_snapshots`` would delete now (also the settings page's dry run)."""
    keep = snapshots_to_keep(conn, keep_daily, keep_monthly, tz, whose)
    cutoff = (datetime.now(UTC) - timedelta(hours=grace_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    return [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM runs WHERE status IN ('succeeded', 'partial', 'failed') AND finished_at < ?"
            f" AND {whose.sql} AND EXISTS (SELECT 1 FROM objects o WHERE o.run_id = runs.id) ORDER BY id",
            (cutoff, *whose.args),
        )
        if r["id"] not in keep
    ]


def prune_snapshots(
    conn,
    keep_daily: int = 30,
    keep_monthly: int = 12,
    tz: str = "UTC",
    grace_hours: int = 24,
    batch: int = 200,
    whose: Whose = EVERYONE,
) -> int:
    """Delete the objects of runs the retention policy doesn't keep. Returns runs pruned.

    Metrics and the run rows are never pruned (run logs are, see
    ``prune_run_logs``; findings and sign-in detail follow ``retention``). Runs that
    finished within ``grace_hours`` are left alone, so today's extra runs stay
    inspectable until tomorrow. Deletes go in small batches so the portal
    stays responsive.
    """
    candidates = snapshots_to_prune(conn, keep_daily, keep_monthly, tz, grace_hours, whose)
    for i in range(0, len(candidates), batch):
        chunk = candidates[i : i + batch]
        with transaction(conn, immediate=True):
            conn.execute(f"DELETE FROM objects WHERE run_id IN ({','.join('?' * len(chunk))})", chunk)
    return len(candidates)


# Run log lines older than this are deleted, except warnings and errors.
RUN_LOG_DAYS = 90
RUN_LOG_WATERMARK = "run_log_pruned_to"


def run_logs_to_prune(conn, days: int = RUN_LOG_DAYS, now: datetime | None = None) -> int:
    """How many run log lines ``prune_run_logs`` would delete now (the settings page's dry run)."""
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mark = conn.execute("SELECT value FROM settings WHERE key = ?", (RUN_LOG_WATERMARK,)).fetchone()
    start = int(mark["value"]) if mark else 0
    row = conn.execute("SELECT MAX(id) AS id FROM runs WHERE id > ? AND created_at < ?", (start, cutoff)).fetchone()
    last = row["id"] if row and row["id"] else start
    return conn.execute(
        "SELECT COUNT(*) FROM run_events WHERE run_id > ? AND run_id <= ? AND level = 'info'", (start, last)
    ).fetchone()[0]


def prune_run_logs(conn, days: int = RUN_LOG_DAYS, batch: int = 500, now: datetime | None = None) -> int:
    """Delete the info lines of run logs, and per-endpoint request counts, older than ``days``.
    Returns log lines deleted.

    Warnings and errors stay, so a run's page still says why it failed or was
    partial. Works through runs in id order from where the last prune stopped
    (kept in settings), in small batches so the portal stays responsive.
    """
    cutoff = ((now or datetime.now(UTC)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    mark = conn.execute("SELECT value FROM settings WHERE key = ?", (RUN_LOG_WATERMARK,)).fetchone()
    start = int(mark["value"]) if mark else 0
    # Run ids grow with created_at, so only the runs since the last prune are read.
    row = conn.execute("SELECT MAX(id) AS id FROM runs WHERE id > ? AND created_at < ?", (start, cutoff)).fetchone()
    last = row["id"] if row and row["id"] else start
    deleted = 0
    while start < last:
        end = min(start + batch, last)
        with transaction(conn, immediate=True):
            deleted += conn.execute(
                "DELETE FROM run_events WHERE run_id > ? AND run_id <= ? AND level = 'info'", (start, end)
            ).rowcount
            conn.execute("DELETE FROM run_requests WHERE run_id > ? AND run_id <= ?", (start, end))
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (RUN_LOG_WATERMARK, str(end)),
            )
        start = end
    return deleted
