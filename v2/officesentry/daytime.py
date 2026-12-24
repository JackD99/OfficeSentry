"""Reading each client's security data through the day, so that an alert or an admin change shows within the half hour
rather than tomorrow.

What's read (``SOURCES``) is what costs one or two requests whatever the client's size, and what Microsoft itself has
within minutes: admin changes, risky users, risk detections, Defender's alerts and incidents, and Microsoft's own
outages. Each client's come round every ``EVERY`` (15 minutes). The rest stays with the night
(``worker.schedule_tick``), which still reads everything.

A read by day isn't a run. It uses the source's own collector (``DayContext``), and:

* when it got everything and something changed, what the source holds now is kept as its picture
  (``day_pictures.py``), which every page and check of the data as it stands then reads;
* when nothing changed, only the time is kept;
* when only fields the source ``ignores`` changed (Microsoft edits the text of its open outages all day), the picture is
  brought up to date without that counting as a change;
* when it failed or was cut short, nothing is: what's shown stays, no finding closes, nobody is alerted that
  collecting failed (only the night says that), and the source waits longer each time (``WAITS``).

After a change, the checks that judge this data are judged again (``findings.sync(by_day=True)``), new findings alert,
and so do the risky admin changes somebody asked for (``activity_alerts.note_by_day``). Each goes once, whether the day
or the night found it.

It keeps out of the way:

* the night goes first. A client with anything queued or running is left alone, and while any night's runs are left only
  one of the ``THREADS`` reads by day;
* a limit Microsoft sets for the app as a whole, all clients together, is used to a ``SHARE`` at most (``Pacer``);
* a client's stored figures are rebuilt at once after its first change and then once an hour (``REBUILD``). In between,
  a page works out what it needs, as it does after a refresh;
* with more clients than can be read in ``EVERY``, the one read longest ago is always next, so the time between
  reads grows evenly.

A lockdown that stops collections stops this too, and one that holds what goes out holds the alerts.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import ClassVar

from . import (
    activity_alerts,
    alerts,
    change_ledger,
    client_settings,
    clouds,
    day_pictures,
    findings,
    formatting,
    gate,
    logs,
    ratelimit,
    store,
    token_ids,
)
from .collectors import REGISTRY
from .collectors.base import RunContext
from .db import connect, transaction
from .graph import GraphError
from .snapshot import TenantSnapshot
from .times import ISO, parse_iso

log = logging.getLogger(__name__)

SETTING = client_settings.DAYTIME_KEY
STANDARD, NIGHT = "standard", "night"
CHOICES = {STANDARD: "Security data through the day", NIGHT: "Nightly only"}

EVERY = timedelta(minutes=15)
WAITS = tuple(timedelta(minutes=m) for m in (30, 60, 120, 240))  # after the first, second... failed read in a row
OVERLAP = timedelta(minutes=15)  # a list of what changed is asked for from this long before the last read
THREADS = 4
IDLE_WAIT = 5  # seconds between looks when nothing was due
SHARE = 4  # reads by day take at most a quarter of what Microsoft allows the app across all clients
REBUILD = timedelta(hours=1)  # between rebuilds of a client's stored figures


def _first(kinds: dict[str, dict[str, dict]], kind: str) -> dict:
    return next(iter(kinds.get(kind, {}).values()), {})


@dataclass(frozen=True)
class Source:
    """A data source read by day. ``data`` are the kinds of object whose change is worth a new picture. ``got`` says
    which parts of it a read got, from what it stored: a source is only read by day when the night got something,
    and a read by day only counts when it got the same. ``fades``: what's in it only ever goes by getting too old for
    the list, which is no news. ``ignores``: fields whose change alone isn't news either. It's kept, but nothing is
    judged or worked out again for it."""

    data: tuple[str, ...]
    got: Callable[[dict], set[str]]
    fades: bool = False
    ignores: tuple[str, ...] = ()

    def _news(self, data: dict | None) -> dict | None:
        return {k: v for k, v in data.items() if k not in self.ignores} if data and self.ignores else data

    def changed(self, before: dict, after: dict) -> bool:
        for kind in self.data:
            old, new = before.get(kind, {}), after.get(kind, {})
            if any(self._news(old.get(i)) != self._news(data) for i, data in new.items()) or (
                not self.fades and old.keys() - new.keys()
            ):
                return True
        return False

    def edited(self, before: dict, after: dict) -> bool:
        """Whether something it ``ignores`` differs, when nothing else ``changed``."""
        return bool(self.ignores) and any(before.get(kind, {}) != after.get(kind, {}) for kind in self.data)


SOURCES = {
    "admin_activity": Source(
        ("admin_event",),
        lambda kinds: {"log"} if _first(kinds, "audit_window").get("available") else set(),
        fades=True,
    ),
    "security_alerts": Source(
        ("security_alert", "security_incident"),
        lambda kinds: {
            part
            for part, state in (_first(kinds, "security_alert_status").get("parts") or {}).items()
            if state == "read" and not _first(kinds, "security_alert_status").get(f"{part}_truncated")
        },
    ),
    "risky_users": Source(
        ("risky_user",), lambda kinds: {"list"} if _first(kinds, "risky_user_status").get("available") else set()
    ),
    "risk_detections": Source(
        ("risk_detection",),
        lambda kinds: {"list"} if _first(kinds, "risk_detection_status").get("state") == "read" else set(),
        fades=True,
    ),
    # Whether something is Microsoft's fault. Microsoft edits its open issues all day, at every client at once.
    "service_health": Source(
        ("service_issue", "service_status"),
        lambda kinds: {
            part
            for part, state in (_first(kinds, "service_health_status").get("parts") or {}).items()
            if state == "read" and part != "messages"  # the message centre is the night's
        },
        ignores=("updated", "impact"),
    ),
}


# -- Whether it's on ----------------------------------------------------------------------------------------------


def setting(conn) -> str:
    """The choice for all clients."""
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (SETTING,)).fetchone()
    return NIGHT if row is not None and row["value"] == NIGHT else STANDARD


def choice(conn, tenant_id: int) -> str:
    """The choice in force for one client: its own, or the one for all clients."""
    return client_settings.own(conn, tenant_id, (SETTING,)).get(SETTING) or setting(conn)


def save_setting(conn, value: str) -> None:
    if value not in (STANDARD, NIGHT):
        raise ValueError(value)
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (SETTING, value),
    )


# -- Whose turn it is -----------------------------------------------------------------------------------------------


def _held(conn, run_id: int) -> dict[str, dict[str, dict]]:
    """What a run stored, by kind and object id."""
    out: dict[str, dict[str, dict]] = {}
    for o in store.run_objects(conn, run_id):
        kind, oid = o.pop("_kind"), o.pop("_id")
        out.setdefault(kind, {})[oid] = o
    return out


def plan(conn, run, now: datetime | None = None) -> None:
    """After a run of one of ``SOURCES`` has finished: read it by day from here on, or stop, when it has nothing a read
    by day could get (no licence, a permission not approved, a list too long to read)."""
    if run["collector"] not in SOURCES or run["status"] not in ("succeeded", "partial"):
        return  # a failed one leaves the last good run in place, and the reads after it go on
    now = now or datetime.now(UTC)
    known = conn.execute(
        "SELECT 1 FROM day_reads WHERE tenant_id = ? AND collector = ?", (run["tenant_id"], run["collector"])
    ).fetchone()
    # One that was read by day until a night Microsoft didn't answer goes on: the next read may well get it.
    if not (known and run["status"] == "partial") and not SOURCES[run["collector"]].got(_held(conn, run["id"])):
        conn.execute(
            "DELETE FROM day_reads WHERE tenant_id = ? AND collector = ?", (run["tenant_id"], run["collector"])
        )
        return
    conn.execute(
        "INSERT INTO day_reads (tenant_id, collector, base_run_id, next_read_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (tenant_id, collector) DO UPDATE SET base_run_id = excluded.base_run_id,"
        " previous_at = read_at, read_at = NULL, next_read_at = excluded.next_read_at, failures = 0, error = NULL"
        " WHERE base_run_id <> excluded.base_run_id",
        (run["tenant_id"], run["collector"], run["id"], (now + EVERY).strftime(ISO)),
    )


def read_before(conn, tenant) -> dict[str, str]:
    """When each source was last read in full before the read its data is from now (``findings.sync``), where a read by
    day knows better than the runs do."""
    runs, out = TenantSnapshot(conn, tenant).runs, {}
    for row in conn.execute("SELECT * FROM day_reads WHERE tenant_id = ?", (tenant["id"],)):
        run = runs.get(row["collector"])
        if run is None:
            continue
        # A run that has just finished may not have been planned for yet.
        if at := row["previous_at"] if row["base_run_id"] == run["id"] else row["read_at"]:
            out[row["collector"]] = at
    return out


def plan_all(conn) -> None:
    """When the worker starts: every client's, for what was collected before this version, or while it was stopped."""
    for (tenant_id,) in conn.execute("SELECT id FROM tenants WHERE archived_at IS NULL ORDER BY id").fetchall():
        for collector in SOURCES:
            run = store.latest_run(conn, tenant_id, collector)
            known = conn.execute(
                "SELECT base_run_id FROM day_reads WHERE tenant_id = ? AND collector = ?", (tenant_id, collector)
            ).fetchone()
            if run is not None and (known is None or known["base_run_id"] != run["id"]):
                plan(conn, run)


def _due(conn, now: datetime) -> list[int]:
    """The clients to read now, the longest overdue first."""
    rows = conn.execute(
        "SELECT d.tenant_id, MIN(d.next_read_at) FROM day_reads d JOIN tenants t ON t.id = d.tenant_id"
        " LEFT JOIN client_settings own ON own.tenant_id = t.id AND own.key = :key"
        " WHERE d.next_read_at <= :now AND t.enabled = 1 AND t.archived_at IS NULL AND t.connection_id IS NOT NULL"
        " AND t.consented_at IS NOT NULL AND IFNULL(own.value, :standing) <> :night"
        " AND NOT EXISTS (SELECT 1 FROM runs INDEXED BY idx_runs_status WHERE status IN ('queued', 'running')"
        "                 AND tenant_id = t.id)"
        " GROUP BY d.tenant_id ORDER BY 2, 1",
        {"key": SETTING, "now": now.strftime(ISO), "standing": setting(conn), "night": NIGHT},
    )
    return [r["tenant_id"] for r in rows]


def _wanted(conn, tenant_id: int) -> bool:
    """Whether a client whose turn it is may still be read: what ``_due`` asks of the client itself, as it is now."""
    row = conn.execute(
        "SELECT 1 FROM tenants WHERE id = ? AND enabled = 1 AND archived_at IS NULL AND connection_id IS NOT NULL"
        " AND consented_at IS NOT NULL",
        (tenant_id,),
    ).fetchone()
    return row is not None and choice(conn, tenant_id) != NIGHT


def _night_is_on(conn) -> bool:
    """Whether any of a night's runs are still to be done."""
    return (
        conn.execute(
            "SELECT 1 FROM runs INDEXED BY idx_runs_status WHERE status IN ('queued', 'running')"
            " AND trigger = 'schedule' LIMIT 1"
        ).fetchone()
        is not None
    )


# -- One read -------------------------------------------------------------------------------------------------------


@dataclass
class DayContext(RunContext):
    """What a collector writes to in a read by day: memory, not a run. ``run_id`` is the run it comes after."""

    by_day: ClassVar[bool] = True
    before: dict[str, dict[str, dict]] = field(default_factory=dict)  # what the source holds before the read
    kinds: dict[str, dict[str, dict]] = field(default_factory=dict)
    metrics: dict[str, float] = field(default_factory=dict)

    def log(self, message: str, level: str = "info") -> None:
        log.debug("%s", message)

    def objects(self, kind: str, items: list[tuple[str, dict]]) -> None:
        self.kinds.setdefault(kind, {}).update((str(i), data) for i, data in items)

    def metric(self, key: str, value: float) -> None:
        self.metrics[key] = value

    def held(self, kind: str) -> list[tuple[str, dict]]:
        return list(self.before.get(kind, {}).items())


class Pacer:
    """The worker's shared limiter, held to a ``SHARE`` of every limit Microsoft sets for the app across all its
    clients, so the reads by day never take what the night, a refresh or a report needs."""

    def __init__(self, limiter: ratelimit.Limiter):
        self.limiter = limiter

    def acquire(self, wanted) -> float:
        wanted = list(wanted)
        ours = [
            replace(c, key=f"day:{c.key}", units=max(c.units // SHARE, c.cost))
            for c in wanted
            if c.scope == "app" and c.units
        ]
        return self.limiter.acquire([*wanted, *ours])

    def pause(self, keys, seconds: float) -> None:
        self.limiter.pause(keys, seconds)


class Incomplete(Exception):
    """A read that didn't get everything, so it changes nothing."""


class Reader:
    """What the threads that read by day share.

    ``graph_factory`` makes a client's Graph client (as the worker's). ``sync`` brings the client's findings up to date
    after a change and alerts on them, and ``rebuild`` its stored figures. ``tell`` sends its
    alerts for new findings again, when no destination took them."""

    def __init__(
        self,
        cfg,
        alerting: alerts.Alerting | None,
        graph_factory: Callable,
        sync: Callable,
        rebuild: Callable,
        tell: Callable,
    ):
        self.cfg, self.alerting, self.graph_factory = cfg, alerting, graph_factory
        self.sync, self.rebuild, self.tell = sync, rebuild, tell
        self._lock = threading.Lock()
        self._taken: set[int] = set()  # the clients a thread is on
        self._rebuilt: dict[int, datetime] = {}  # when each client's figures were last rebuilt for a read by day
        self._stale: set[int] = set()  # those that changed since

    def step(self, conn, now: datetime | None = None, first: bool = True) -> bool:
        """Do the next thing that's due. Returns whether there was one. Only the ``first`` thread goes on through the
        night's collections."""
        now = now or datetime.now(UTC)
        if gate.RESTORE in gate.closed(self.cfg.data_dir):
            return False  # the database is being replaced
        if gate.quiet(conn):
            change_ledger.hold(conn)
            findings.hold_alerts(conn)
        elif self.alerting is not None:
            for tenant_id in change_ledger.due(conn, now):
                if activity_alerts.send(conn, self.alerting, tenant_id, now) is not None:
                    return True
            for tenant_id in findings.alerts_to_retry(conn, now):
                self.tell(conn, store.get_tenant(conn, tenant_id), now=now)
                return True
            if alerts.send_held(conn, self.alerting):
                return True
        if not gate.collecting(self.cfg.data_dir) or (not first and _night_is_on(conn)):
            return False
        for tenant_id in _due(conn, now):
            with self._mine(tenant_id) as mine:
                if mine:
                    self._client(conn, tenant_id, now)
                    return True
        return self._rebuild_one(conn, now)

    def _mine(self, tenant_id: int) -> _Taken:
        return _Taken(self, tenant_id)

    # -- One client ----------------------------------------------------------------------------------------------------

    def _client(self, conn, tenant_id: int, now: datetime) -> None:
        tenant = store.get_tenant(conn, tenant_id)
        rows = conn.execute(
            "SELECT * FROM day_reads WHERE tenant_id = ? AND next_read_at <= ? ORDER BY collector",
            (tenant_id, now.strftime(ISO)),
        ).fetchall()
        if tenant is None or not rows:
            return
        with logs.context(tenant=tenant_id):
            connection = store.get_connection(conn, tenant["connection_id"])
            changed = False
            graph = problem = None
            try:
                graph = self.graph_factory(dict(tenant), dict(connection) if connection else None)
                graph.limiter = Pacer(graph.limiter) if graph.limiter else None
            except Exception as exc:  # no usable app connection, say
                problem = exc
            for row in rows:
                if not (gate.collecting(self.cfg.data_dir) and _wanted(conn, tenant_id)):
                    break  # locked down, paused, archived or deleted since the last one
                if problem is None:
                    try:
                        changed |= self._read(conn, tenant, connection, row, graph, now)
                        problem = graph.sign_in_error
                        continue
                    except Exception as exc:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        if not isinstance(exc, Incomplete | GraphError):
                            log.exception("Reading %s by day failed", row["collector"])
                        _failed(conn, row, now, exc)
                        problem = graph.sign_in_error  # nothing else can be read either
                        continue
                _failed(conn, row, now, problem)
            try:
                token_ids.keep(conn)  # so tomorrow its sign-ins are known to be ours
            except Exception:  # kept in memory for the next one
                log.warning("Storing the IDs of new tokens failed", exc_info=True)
            if self.alerting is not None:  # first, since the rest can take a while for a large client
                activity_alerts.send(conn, self.alerting, tenant_id)
            if changed:
                self.sync(conn, tenant)
                with self._lock:
                    self._stale.add(tenant_id)
                self._rebuild_one(conn, now, tenant_id)

    def _read(self, conn, tenant, connection, row, graph, now: datetime) -> bool:
        """Read one source. Returns whether what it holds changed."""
        collector, source = REGISTRY[row["collector"]], SOURCES[row["collector"]]
        base = store.latest_run(conn, tenant["id"], collector.key)
        if base is None or base["id"] != row["base_run_id"] or clouds.missing(clouds.of(tenant), collector.key):
            conn.execute("DELETE FROM day_reads WHERE tenant_id = ? AND collector = ?", (tenant["id"], collector.key))
            if base is not None:
                plan(conn, base, now)
            return False
        nightly = _held(conn, base["id"])
        pictured = _picture(conn, tenant["id"], collector.key, base["id"])
        # After a night that got only part of it, the first read by day starts over and puts that right.
        mending = base["status"] == "partial" and pictured is None
        last = parse_iso(row["read_at"] or base["started_at"] or base["finished_at"])
        graph.telemetry = ratelimit.Telemetry()
        ctx = DayContext(
            conn=conn,
            run_id=base["id"],
            tenant=dict(tenant),
            graph=graph,
            capabilities=store.tenant_capabilities(tenant),
            client_id=connection["client_id"] if connection else None,
            before=pictured or nightly,
            since=None if mending else last - OVERLAP,
        )
        collector().collect(ctx)
        if failure := ctx.sign_in_failure():
            raise failure
        ctx.note_missed()
        if ctx.warnings:
            raise Incomplete("; ".join(ctx.warnings))
        got, before = source.got(ctx.kinds), source.got(ctx.before)
        if not (got and got >= before if mending else got == before):
            raise Incomplete("Microsoft didn't answer for all of it")
        changed = mending or source.changed(ctx.before, ctx.kinds)
        with transaction(conn, immediate=True):
            done = conn.execute(
                "UPDATE day_reads SET previous_at = COALESCE(read_at, ?), read_at = ?, next_read_at = ?,"
                " failures = 0, error = NULL, requests = ? WHERE tenant_id = ? AND collector = ? AND base_run_id = ?",
                (
                    base["finished_at"],
                    now.strftime(ISO),
                    (now + EVERY).strftime(ISO),
                    graph.telemetry.totals()["requests"],
                    tenant["id"],
                    collector.key,
                    base["id"],
                ),
            ).rowcount
            if not done:
                return False  # a run finished meanwhile: it read all of this, and later
            if changed or source.edited(ctx.before, ctx.kinds):
                day_pictures.save(
                    conn, tenant["id"], collector.key, base["id"], now, ctx.kinds, ctx.metrics, news=changed
                )
            if collector.key == activity_alerts.COLLECTOR:
                events = [dict(data, _id=i) for i, data in ctx.kinds.get("admin_event", {}).items()]
                activity_alerts.note_by_day(conn, tenant["id"], base["id"], events, now)
        return changed

    # -- Its stored figures ------------------------------------------------------------------------------------------

    def _rebuild_one(self, conn, now: datetime, tenant_id: int | None = None) -> bool:
        """Have the stored figures of a client that changed worked out again, unless that was done within the hour."""
        with self._lock:
            waiting = self._stale if tenant_id is None else self._stale & {tenant_id}
            ready = [t for t in waiting if (at := self._rebuilt.get(t)) is None or now - at >= REBUILD]
            if not ready:
                return False
            self._stale.discard(ready[0])
            self._rebuilt[ready[0]] = now
        self.rebuild(conn, ready[0])
        return True


class _Taken:
    """One thread at a time is on a client."""

    def __init__(self, reader: Reader, tenant_id: int):
        self.reader, self.tenant_id, self.mine = reader, tenant_id, False

    def __enter__(self) -> bool:
        with self.reader._lock:
            self.mine = self.tenant_id not in self.reader._taken
            if self.mine:
                self.reader._taken.add(self.tenant_id)
        return self.mine

    def __exit__(self, *exc) -> None:
        if self.mine:
            with self.reader._lock:
                self.reader._taken.discard(self.tenant_id)


def _picture(conn, tenant_id: int, collector: str, base_run_id: int) -> dict[str, dict[str, dict]] | None:
    """What an earlier read by day found the source to hold, if one has since the night."""
    found = day_pictures.of(conn, tenant_id, {collector: {"id": base_run_id}}).get(collector)
    if found is None:
        return None
    return {
        kind: {o["_id"]: {k: v for k, v in o.items() if k not in ("_id", "_kind")} for o in rows}
        for kind, rows in found.objects.items()
    }


def _failed(conn, row, now: datetime, exc: Exception) -> None:
    wait = WAITS[min(row["failures"], len(WAITS) - 1)]
    why = str(exc) or type(exc).__name__
    conn.execute(
        "UPDATE day_reads SET failures = failures + 1, error = ?, next_read_at = ?"
        " WHERE tenant_id = ? AND collector = ?",
        (why[:500], (now + wait).strftime(ISO), row["tenant_id"], row["collector"]),
    )
    log.warning("Couldn't read %s by day: %s", row["collector"], why.splitlines()[0][:300])


# -- How it's going -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Status:
    """How the reads by day are going, for System status."""

    clients: int  # read by day
    failing: int  # of those, with a source that couldn't be read last time
    every: timedelta | None  # how long ago the client read longest ago was read, when that's longer than it should be
    requests: int  # to Microsoft in one round of all clients, as last measured


def status(conn, now: datetime | None = None) -> Status:
    now = now or datetime.now(UTC)
    row = conn.execute(
        "SELECT COUNT(DISTINCT d.tenant_id) AS clients, COUNT(DISTINCT CASE WHEN d.failures > 0 THEN d.tenant_id END)"
        " AS failing, MIN(CASE WHEN d.failures = 0 THEN d.next_read_at END) AS due, TOTAL(d.requests) AS requests"
        " FROM day_reads d JOIN tenants t ON t.id = d.tenant_id LEFT JOIN client_settings own"
        " ON own.tenant_id = t.id AND own.key = ? WHERE t.enabled = 1 AND t.archived_at IS NULL"
        " AND IFNULL(own.value, ?) <> ?",
        (SETTING, setting(conn), NIGHT),
    ).fetchone()
    late = now - parse_iso(row["due"]) if row["due"] else timedelta()
    return Status(row["clients"], row["failing"], EVERY + late if late > EVERY else None, int(row["requests"]))


# -- The threads ----------------------------------------------------------------------------------------------------


def start(cfg, stop: threading.Event, reader: Reader, liveness) -> list:
    """The worker's threads that read by day, until ``stop`` is set. ``liveness`` notices one that's stuck."""

    def loop(first: bool):
        conn = connect(cfg.db_path)
        try:
            while not stop.wait(0):
                liveness.start_run(0, "read by day")
                try:
                    with formatting.using(formatting.display_for(conn, cfg.timezone)):
                        busy = reader.step(conn, first=first)
                except Exception:  # say, the database stayed locked: keep the thread alive
                    log.exception("Looking for clients to read by day failed; trying again shortly")
                    if conn.in_transaction:
                        try:
                            conn.execute("ROLLBACK")
                        except sqlite3.Error:
                            log.warning("Rollback failed", exc_info=True)
                    busy = False
                finally:
                    liveness.end_run()
                if not busy:
                    stop.wait(IDLE_WAIT)
        finally:
            conn.close()

    threads = [
        threading.Thread(target=loop, args=(n == 0,), name=f"daytime-{n + 1}", daemon=True) for n in range(THREADS)
    ]
    for thread in threads:
        thread.start()
    return threads
