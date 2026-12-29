"""Reading each client's security data through the day, so that an alert or an admin change shows within the half hour
rather than tomorrow.

What's read (``SOURCES``) is what costs one or two requests whatever the client's size, and what Microsoft itself has
within minutes: admin changes, risky users, risk detections, Defender's alerts and incidents, and Microsoft's own
outages. Each client's come round every ``EVERY`` (15 minutes). The rest stays with the night
(``worker.schedule_tick``), which still reads everything.

The sign-in log (``FOLLOWED``) comes round as often, in turns of its own. Reading it is cheap and summarising a week
of it isn't, so most turns only add what's new to the activity history (``events.py``), which people's pages and the
Activity history page read. Every ``SUMMARY`` (4 hours) the week is summarised again, and that is its picture. Its
``read_at`` is when it was last summarised, since that's how old the reports made from it are.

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
* the sign-in log gives way: a client's turn for it comes ``BEHIND`` after what alerts, and during a night not at all,
  since the night reads it. When Microsoft answers that there were too many requests for it, that client's is read half
  as often, and so on down ``PACES``; when it says so of the app as a whole, every client's is. After ``EASE`` reads
  without a word it speeds up a step;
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
    events,
    extra_data,
    findings,
    formatting,
    gate,
    logs,
    once,
    ratelimit,
    store,
    token_ids,
)
from .collectors import REGISTRY, sign_ins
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
HELD_EVERY = timedelta(minutes=1)  # between looks at the alerts held back, once none of them could go
JUDGE = "day_findings:"  # a step in ``once``, by client
REBUILD = timedelta(hours=1)  # between rebuilds of a client's stored figures


FOLLOWED = "sign_ins"  # the source whose log is read each time, and summarised less often
SUMMARY = timedelta(hours=4)
# Each read of the log looks back this far, for what Microsoft listed late, and the one before a summary as far as the
# night does. What's listed later still is the night's to find.
LOOK_BACK = timedelta(hours=1)
LOOK_BACK_FULLY = timedelta(seconds=events.OVERLAP)
LAG = timedelta(minutes=3)  # a log that's this late is worth saying in how often they're read
BEHIND = timedelta(minutes=10)  # how much longer the log waits its turn than what alerts, when there's a queue
PACES = (15, 30, 60, 120, 240)  # minutes between reads of the log, the more often Microsoft says it's too much
EASE = 4  # reads in a row without that before it's read more often again
APP_EASE = timedelta(hours=1)  # how long the pace for every client stays before it's read more often again
APP_PACE = "daytime.sign_ins_every"  # settings: the pace for every client, while Microsoft holds the app back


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
    FOLLOWED: Source(
        (
            "sign_in_account",
            "sign_in_location",
            "sign_in_country",
            "sign_in_app",
            "sign_in_failure",
            "sign_in_failure_ip",
            "risky_sign_in",
            "sign_in_policy",
            "sign_in_policy_person",
            "past_policy_sign_in",
        ),
        lambda kinds: {"log"} if _first(kinds, "sign_in_status").get("available") else set(),
    ),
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
    """The choice in force for one client: its own, its groups', or the one for all clients."""
    return client_settings.given(conn, tenant_id, (SETTING,)).get(SETTING) or setting(conn)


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
    day_pictures.forget(conn, run["tenant_id"], run["collector"], but=run["id"])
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


def _due(conn, now: datetime) -> list[tuple[int, bool]]:
    """The clients to read now, the longest overdue first, and whether it's their sign-in log's turn (which waits
    ``BEHIND`` longer in the queue) or the rest's."""
    rows = conn.execute(
        "SELECT d.tenant_id, d.collector = :followed AS log, MIN(CASE WHEN d.collector = :followed"
        " THEN strftime('%Y-%m-%dT%H:%M:%SZ', d.next_read_at, :behind) ELSE d.next_read_at END)"
        " FROM day_reads d JOIN tenants t ON t.id = d.tenant_id"
        f" LEFT JOIN ({client_settings.given_sql()}) own ON own.tenant_id = t.id AND own.key = :key"
        " WHERE d.next_read_at <= :now AND t.enabled = 1 AND t.archived_at IS NULL AND t.connection_id IS NOT NULL"
        " AND t.consented_at IS NOT NULL AND IFNULL(own.value, :standing) <> :night"
        " AND NOT EXISTS (SELECT 1 FROM runs INDEXED BY idx_runs_status WHERE status IN ('queued', 'running')"
        "                 AND tenant_id = t.id)"
        " AND NOT (d.collector = :followed AND :collecting)"
        " GROUP BY 1, 2 ORDER BY 3, 2, 1",
        {
            "key": SETTING,
            "now": now.strftime(ISO),
            "standing": setting(conn),
            "night": NIGHT,
            "followed": FOLLOWED,
            "behind": f"+{int(BEHIND.total_seconds())} seconds",
            "collecting": _night_is_on(conn),
        },
    )
    return [(r["tenant_id"], bool(r["log"])) for r in rows]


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
        """Nothing: a read by day has no run log, and what a collector says about a client stays out of the server's."""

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
        self.pushed: set[str] = set()  # the limits (``endpoints.LIMITS``) Microsoft answered 429 for

    def acquire(self, wanted) -> float:
        wanted = list(wanted)
        ours = [
            replace(c, key=f"day:{c.key}", units=max(c.units // SHARE, c.cost))
            for c in wanted
            if c.scope == "app" and c.units
        ]
        return self.limiter.acquire([*wanted, *ours])

    def pause(self, keys, seconds: float) -> None:
        keys = list(keys)
        self.pushed |= {key.split("|", 1)[0] for key in keys}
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
        self._quiet: dict[int | None, int] = {}  # reads of a client's sign-in log since Microsoft last held it back
        self._held_next: datetime | None = None  # when to look at the alerts held back again
        self._app_paced: datetime | None = None  # when the pace for every client (None above) last changed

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
            if self._held_next is None or now >= self._held_next:
                if alerts.send_held(conn, self.alerting):
                    return True
                # What most clients share can stay held for weeks, and telling takes a look at every client's reads.
                self._held_next = now + HELD_EVERY
        for tenant_id in _owed(conn):
            with self._mine(tenant_id) as mine:
                if mine:
                    self._judge(conn, tenant_id, now)
                    return True
        if not gate.collecting(self.cfg.data_dir) or (not first and _night_is_on(conn)) or gate.room(conn) is None:
            return False
        for tenant_id, its_log in _due(conn, now):
            with self._mine(tenant_id) as mine:
                if mine:
                    self._client(conn, tenant_id, now, its_log)
                    return True
        return self._rebuild_one(conn, now)

    def _mine(self, tenant_id: int) -> _Taken:
        return _Taken(self, tenant_id)

    # -- One client ----------------------------------------------------------------------------------------------------

    def _client(self, conn, tenant_id: int, now: datetime, its_log: bool = False) -> None:
        tenant = store.get_tenant(conn, tenant_id)
        rows = conn.execute(
            "SELECT * FROM day_reads WHERE tenant_id = ? AND next_read_at <= ? AND (collector = ?) = ?"
            " ORDER BY collector",
            (tenant_id, now.strftime(ISO), FOLLOWED, its_log),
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
                        try:
                            changed |= self._read(conn, tenant, connection, row, graph, now)
                        finally:
                            if its_log:
                                self._pace(conn, row, graph, now)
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
                self._judge(conn, tenant_id, now)

    def _judge(self, conn, tenant_id: int, now: datetime) -> None:
        """Bring the client's findings up to date after a read that found something changed. What was read is stored by
        then, so nothing would call it a change again: until this is done it's owed (``_owed``)."""
        tenant = store.get_tenant(conn, tenant_id)
        if tenant is not None and tenant["archived_at"] is None:
            self.sync(conn, tenant)
            with self._lock:
                self._stale.add(tenant_id)
            self._rebuild_one(conn, now, tenant_id)
        once.forget(conn, f"{JUDGE}{tenant_id}")

    def _read(self, conn, tenant, connection, row, graph, now: datetime) -> bool:
        """Read one source. Returns whether what it holds changed."""
        collector, source = REGISTRY[row["collector"]], SOURCES[row["collector"]]
        base = store.latest_run(conn, tenant["id"], collector.key)
        if base is None or base["id"] != row["base_run_id"] or clouds.missing(clouds.of(tenant), collector.key):
            conn.execute("DELETE FROM day_reads WHERE tenant_id = ? AND collector = ?", (tenant["id"], collector.key))
            if base is not None:
                plan(conn, base, now)
            return False
        graph.telemetry = ratelimit.Telemetry()
        if collector.key == FOLLOWED and not self._follow(conn, tenant, row, base, graph, now):
            return False
        nightly = _held(conn, base["id"])
        pictured = _picture(conn, tenant["id"], collector.key, base["id"])
        # After a night that got only part of it, the first read by day starts over and puts that right.
        mending = base["status"] == "partial" and pictured is None
        last = _last_whole(row, base)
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
        extra_data.ensure(conn, tenant["id"], now.strftime(ISO))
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
                # Extra data may have been switched off for the client since the read began.
                kinds = {k: rows for k, rows in ctx.kinds.items() if not extra_data.withheld(conn, tenant["id"], k)}
                day_pictures.save(conn, tenant["id"], collector.key, base["id"], now, kinds, ctx.metrics, news=changed)
            if changed:
                once.owe(conn, f"{JUDGE}{tenant['id']}", tenant["id"])
            if collector.key == activity_alerts.COLLECTOR:
                events = [dict(data, _id=i) for i, data in ctx.kinds.get("admin_event", {}).items()]
                activity_alerts.note_by_day(conn, tenant["id"], base["id"], events, now)
        return changed

    # -- Its sign-in log ---------------------------------------------------------------------------------------------

    def _follow(self, conn, tenant, row, base, graph, now: datetime) -> bool:
        """Add what's new in the sign-in log to the activity history. Returns whether it's time to summarise it."""
        last = _last_whole(row, base)
        # What the night left unread is the night's to read, and until then there's no whole week to summarise.
        due = now - last >= SUMMARY and sign_ins.read_whole_week(conn, tenant["id"]) is not None
        read_to = events.so_far(conn, tenant["id"], events.SIGNIN_LOG.source).read_to
        back_to = last - LOOK_BACK_FULLY if due else datetime.fromtimestamp(read_to or 0, UTC) - LOOK_BACK
        ctx = DayContext(
            conn=conn,
            run_id=base["id"],
            tenant=dict(tenant),
            graph=graph,
            capabilities=store.tenant_capabilities(tenant),
        )
        got = sign_ins.follow(ctx, back_to)
        if got.failures:
            raise Incomplete("Microsoft's sign-in log was too slow to answer")
        if due and not got.budget_hit:
            return True
        conn.execute(
            "UPDATE day_reads SET next_read_at = ?, failures = 0, error = NULL, requests = ?"
            " WHERE tenant_id = ? AND collector = ? AND base_run_id = ?",
            (
                (now + EVERY).strftime(ISO),
                graph.telemetry.totals()["requests"],
                tenant["id"],
                FOLLOWED,
                base["id"],
            ),
        )
        return False

    def _pace(self, conn, row, graph, now: datetime) -> None:
        """After a read of a client's sign-in log: when its next one is, going by whether Microsoft said it was asked
        too often, about this client or about the app."""
        pushed = graph.limiter.pushed if graph.limiter else set()
        of_client = "identity_reports_tenant" in pushed
        # With no word on whose limit it was, both are held for a moment (``ratelimit.to_pause``): that's the client's.
        of_app = "identity_reports" in pushed and not of_client
        own = self._step(row["tenant_id"], row["every"], of_client)
        with self._lock:
            shared = _app_pace(conn)
            # Many clients can hear it at once, and after a step it takes a round to tell whether it was enough. How
            # often enough of them have been read without a word doesn't depend on the pace.
            settle = timedelta(minutes=shared or PACES[0]) if of_app else APP_EASE
            if self._app_paced is None or now - self._app_paced >= settle:
                turned = self._step(None, shared, of_app)
                if turned != shared:
                    self._app_paced = now
                    _save_app_pace(conn, turned)
                    log.warning("Sign-ins are now read every %s minutes at most", turned or PACES[0])
                shared = turned
        every = timedelta(minutes=max(own or PACES[0], shared or PACES[0]))
        conn.execute(
            "UPDATE day_reads SET every = ?, next_read_at = MAX(next_read_at, ?) WHERE tenant_id = ? AND collector = ?",
            (own, (now + every).strftime(ISO), row["tenant_id"], FOLLOWED),
        )

    def _step(self, whose: int | None, every: int | None, pushed: bool) -> int | None:
        """The next pace after ``every`` (None: the usual) for one client, or for all of them."""
        at = PACES.index(every) if every in PACES else 0
        if pushed:
            self._quiet[whose] = 0
            at = min(at + 1, len(PACES) - 1)
        elif at:
            self._quiet[whose] = self._quiet.get(whose, 0) + 1
            if self._quiet[whose] >= EASE:
                self._quiet[whose] = 0
                at -= 1
        return PACES[at] if at else None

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


def _owed(conn) -> list[int]:
    """The clients whose findings are still to be brought up to date after a read: a worker is at it, or stopped before
    it had."""
    rows = conn.execute("SELECT tenant_id FROM once WHERE key > ? AND key < ? ORDER BY at", (JUDGE, f"{JUDGE}:"))
    return [r["tenant_id"] for r in rows]


def _last_whole(row, base) -> datetime:
    """When a source was last read in full: by day, or by the night the reads by day came after."""
    return parse_iso(row["read_at"] or base["started_at"] or base["finished_at"])


def _app_pace(conn) -> int | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (APP_PACE,)).fetchone()
    return int(row["value"]) if row is not None and row["value"].isdecimal() else None


def _save_app_pace(conn, every: int | None) -> None:
    if every is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (APP_PACE,))
        return
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (APP_PACE, str(every)),
    )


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
        "UPDATE day_reads SET failures = failures + 1, error = ?, next_read_at = MAX(next_read_at, ?)"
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
    sign_ins: int  # clients whose sign-in log is read by day
    sign_ins_every: timedelta  # how often, for a client Microsoft isn't holding back
    slowed: int  # of those, read less often because Microsoft said it was asked too often


def status(conn, now: datetime | None = None) -> Status:
    now = now or datetime.now(UTC)
    row = conn.execute(
        "SELECT COUNT(DISTINCT d.tenant_id) AS clients, COUNT(DISTINCT CASE WHEN d.failures > 0 THEN d.tenant_id END)"
        " AS failing, MIN(CASE WHEN d.failures = 0 AND d.collector <> :followed THEN d.next_read_at END) AS due,"
        " MIN(CASE WHEN d.failures = 0 AND d.collector = :followed THEN d.next_read_at END) AS log_due,"
        " TOTAL(d.collector = :followed) AS logs, TOTAL(d.every IS NOT NULL) AS slowed, TOTAL(d.requests) AS requests"
        " FROM day_reads d JOIN tenants t ON t.id = d.tenant_id"
        f" LEFT JOIN ({client_settings.given_sql()}) own"
        " ON own.tenant_id = t.id AND own.key = :key WHERE t.enabled = 1 AND t.archived_at IS NULL"
        " AND IFNULL(own.value, :standing) <> :night",
        {"followed": FOLLOWED, "key": SETTING, "standing": setting(conn), "night": NIGHT},
    ).fetchone()
    late = now - parse_iso(row["due"]) if row["due"] else timedelta()
    every = max(EVERY, timedelta(minutes=_app_pace(conn) or 0))
    # During a night they all wait for it, which says nothing about how often they're read.
    behind = now - parse_iso(row["log_due"]) if row["log_due"] and not _night_is_on(conn) else timedelta()
    return Status(
        row["clients"],
        row["failing"],
        EVERY + late if late > EVERY else None,
        int(row["requests"]),
        int(row["logs"]),
        every + behind if behind > LAG else every,
        int(row["slowed"]),
    )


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
