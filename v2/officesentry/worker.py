"""Background worker: runs queued collector runs, background tasks, the
collection schedule, emailed reports and snapshot retention.

One process, no broker. Run it with ``python -m officesentry worker``. Inside
it, ``cfg.worker_concurrency`` collector threads each claim and execute runs
(one tenant per thread at a time, see ``store.claim_next_run``) and
``TASK_THREADS`` task threads run ``tasks.py`` work (month-end approvals,
due report emails and each tenant's precomputed cross-tenant rows), two more read
the audit log's clients through the day (``auditlog/day.py``) and ``daytime.THREADS`` every client's
security data (``daytime.py``), while the main thread does the once-a-minute
housekeeping, so a long collection or a month-end of PDFs doesn't hold up the
schedule. Every thread has its own SQLite connection. Claimed runs and tasks
carry a lease the heartbeat thread renews; one whose worker died is failed
(a run) or queued again (a task) once its lease runs out. It records a
heartbeat so the portal and ``healthcheck`` can tell it is running.
"""

from __future__ import annotations

import importlib
import logging
import os
import signal
import sqlite3
import sys
import threading
import time
import traceback
from collections import defaultdict
from collections.abc import Callable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from functools import partial

import requests

from . import (
    activity_alerts,
    alert_email,  # noqa: F401 - registers the team contacts' email as an alert destination
    alerts,
    app_setup,
    audit_alerts,
    change_ledger,
    clouds,
    daytime,
    defender_app,
    delivery,
    download_limits,
    extra_data,
    faults,
    findings,
    formatting,
    gate,
    jobs,
    leaving,
    lifecycle,
    logs,
    memory,
    mfa_people,
    once,
    own_check_alerts,
    own_check_runs,
    ratelimit,
    restoring,
    retention,
    schedule,
    state_history,
    store,
    tasks,
    tenant_keys,
    throttle,
    token_ids,
    upcoming,
)
from .arm import ArmError
from .auditlog import addon, day, older
from .auditlog.feed import FeedClient, FeedError
from .azure import AzureProblem
from .collectors import REGISTRY, RunContext
from .collectors.base import NothingToRead
from .config import Config
from .connection_check import explain
from .crypto import Vault
from .db import connect, is_full, is_locked, migrate, prune_audit, utcnow, while_locked
from .defender_api import DefenderClient, DefenderError
from .exchange import ExchangeClient, ExchangeError
from .graph import GraphClient, GraphError, LicenseRequired, PermissionMissing
from .reports import benchmark, monthly_review, precomputed
from .sharepoint_api import SharePointError
from .text import plural

log = logging.getLogger(__name__)


class NotConnected(Exception):
    pass


# Microsoft's answers that waiting fixes, once the client's own retries of the request have run out: too many
# requests, a server error or outage, or no answer at all (status 0: the network, or the sign-in service).
PASSING_STATUSES = {0, 429, 500, 502, 503, 504}


def passing(exc: BaseException) -> bool:
    """Whether a run that failed with ``exc`` may work if tried again later, with nobody changing anything
    (``store.plan_retry``). A permission, a licence, a sign-in Microsoft refused or a bug needs someone first."""
    if isinstance(exc, GraphError | ExchangeError | FeedError | SharePointError | DefenderError | ArmError):
        return exc.status in PASSING_STATUSES
    return is_locked(exc) or is_full(exc)  # past the busy timeout, or until somebody makes room


DISK_FULL = "The server's disk is full, so what was read couldn't be saved. Free some space on the server."
DATABASE_BUSY = "Office Sentry's own database was busy for too long, so what was read couldn't be saved."


def _failed(conn, run_id: int, error: str, exc: BaseException, parts: list[dict], said: str) -> None:
    """Record the failure, and plan the run's retry when waiting may fix it. ``parts`` had failed before it, and
    ``said`` goes in the run's log."""
    stopped = [*parts, *filter(None, [faults.of(exc)])]
    with store.atomic(conn):
        store.log_event(conn, run_id, "error", said)
        store.finish_run(conn, run_id, "failed", error, follow_up=True, faults=faults.packed(stopped))
        when = store.plan_retry(conn, run_id) if passing(exc) else None
        if when:
            store.log_event(conn, run_id, "info", f"Trying again by itself at {when[11:16]} UTC")


_local = threading.local()


def _session() -> requests.Session:
    """One HTTP session per thread, so its connections to Microsoft are reused from run to run.

    Sessions aren't shared between threads; each collector thread has its own.
    """
    if getattr(_local, "session", None) is None:
        _local.session = requests.Session()
    return _local.session


def connection_cloud(tenant: dict, connection: dict | None) -> str:
    """The cloud to sign in to, once the tenant's app connection is known to be usable there.

    An app registration only works in the cloud it was registered in, so a tenant in
    GCC High, DoD or China needs an app connection set up for that same cloud.
    """
    cloud = clouds.of(tenant)
    if not connection or not connection["client_id"]:
        if not cloud.is_default:
            raise NotConnected(clouds.app_needed(cloud))
        raise NotConnected("client has no app connection with a client ID")
    if clouds.of(connection).key != cloud.key:
        raise NotConnected(clouds.app_needed(cloud))
    return cloud.key


def default_graph_factory(vault: Vault, **options):
    def factory(tenant: dict, connection: dict | None) -> GraphClient:
        cloud = connection_cloud(tenant, connection)
        return GraphClient.from_certificate(
            tenant["tenant_ref"],
            connection["client_id"],
            tenant_keys.private_key(vault, connection),
            connection["thumbprint"],
            cloud=cloud,
            session=_session(),
            limiter=ratelimit.LIMITER,
            **options,
        )

    return factory


def default_exchange_factory(vault: Vault):
    def factory(tenant: dict, connection: dict | None) -> ExchangeClient:
        cloud = connection_cloud(tenant, connection)
        return ExchangeClient.from_certificate(
            tenant["tenant_ref"],
            connection["client_id"],
            tenant_keys.private_key(vault, connection),
            connection["thumbprint"],
            cloud=cloud,
            session=_session(),
            limiter=ratelimit.LIMITER,
        )

    return factory


def default_feed_factory(vault: Vault, **options):
    """The audit log's feed client for a tenant, signed in as the add-on's own app in its cloud."""

    def factory(conn, tenant: dict) -> FeedClient:
        return addon.client_for(
            conn, vault, tenant, session=_session(), shared=True, limiter=ratelimit.LIMITER, **options
        )

    return factory


def default_defender_factory(vault: Vault):
    """Defender for Endpoint's API for a tenant, signed in as the Defender app in its cloud."""

    def factory(conn, tenant: dict) -> DefenderClient:
        return defender_app.client_for(conn, vault, tenant, session=_session(), limiter=ratelimit.LIMITER)

    return factory


def execute_run(
    conn,
    run,
    graph_factory,
    exchange_factory=None,
    alerting: alerts.Alerting | None = None,
    client_id: str | None = None,
    feed_factory=None,
    defender_factory=None,
    follow_up: bool = False,
) -> str:
    """Execute one claimed run. Returns the final status.

    ``client_id`` is the app the graph client signs in as, when that isn't the
    tenant's app connection (``live-test`` signs in with a separate test app).
    ``feed_factory`` makes the audit log's feed client (``default_feed_factory``), and
    ``defender_factory`` Defender for Endpoint's (``default_defender_factory``).

    Findings are synced (and alerted on) once the tenant has nothing else queued
    or running, so a night's collection evaluates the checks once on complete
    data rather than after each of its runs.

    With ``follow_up`` the caller has more to do after the run (``_execute``: its alerts), and says when that's
    done (``store.followed_up``).
    """
    status = _collect(conn, run, graph_factory, exchange_factory, client_id, feed_factory, defender_factory)
    _update_findings(conn, run, alerting)
    if not follow_up:
        store.followed_up(conn, run["id"])
    return status


# -- What follows a run ------------------------------------------------------------------------------------------
#
# Once a run has finished, its client's findings are brought up to date and the alerts go out. The run's
# ``follow_up`` is set in the transaction that finishes it and cleared when all of that is done. If the worker
# stops in between, the run's lease runs out and a collector thread takes it from there (``_resume``). Each part
# may then happen twice: a findings sync the second time finds nothing new, what it opened is kept until its
# alerts have gone (``findings.unsent_alerts``), and an alert that went isn't sent again (``once.py``).


def _update_findings(conn, run, alerting: alerts.Alerting | None) -> None:
    """Sync the client's findings and what's worked out from them, unless more of its runs are still to come."""
    tenant = store.get_tenant(conn, run["tenant_id"])
    if (
        tenant is not None
        and not conn.execute(
            "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('queued', 'running')", (tenant["id"],)
        ).fetchone()
    ):
        _sync(conn, tenant, run["id"], alerting)
        # Rebuild the tenant's dashboard row now rather than on the next page load, and its rows on
        # What changed and the check matrix in a background task.
        _refigure(conn, tenant["id"])


def _follow(conn, run, status: str, alerting) -> None:
    """The alerts one finished run calls for itself, then nothing is left to follow it."""
    alerts.after_run(conn, alerting, run["id"], status)
    activity_alerts.after_run(conn, alerting, run["id"], status)
    audit_alerts.after_run(conn, alerting, run["id"], status)
    daytime.plan(conn, conn.execute("SELECT * FROM runs WHERE id = ?", (run["id"],)).fetchone())
    store.followed_up(conn, run["id"])


def _resume(conn, run, alerting, liveness: Liveness) -> None:
    """Do what follows a run whose worker stopped before it had."""
    with logs.context(run=run["id"], tenant=run["tenant_id"], collector=run["collector"]):
        log.info("Picking up after a run whose worker stopped")
        liveness.start_run(run["id"])
        try:
            _update_findings(conn, run, alerting)
            _follow(conn, run, run["status"], alerting)
        finally:
            liveness.end_run()


_alerting_on = defaultdict(threading.Lock)  # by client: one thread at a time sends its findings' alerts


def _sync_by_day(alerting: alerts.Alerting | None, conn, tenant) -> None:
    """After a read by day (``daytime.py``) found something changed: the findings of the checks it answers, and the
    alerts for new ones."""
    _sync(conn, tenant, None, alerting, by_day=True)


def _send_findings(
    alerting: alerts.Alerting, conn, tenant, run_id: int | None = None, now: datetime | None = None
) -> None:
    """Send the client's alerts for new findings that nobody has been told about. One that no destination took stays, to
    be tried again, and while nothing may be sent (``gate.quiet``) they all wait."""
    with _alerting_on[tenant["id"]]:
        told = set()
        for alert_id, opened in findings.unsent_alerts(conn, tenant["id"], now):
            if gate.quiet(conn):
                return
            opened = [i for i in opened if i not in told]  # it closed and came back while both waited
            took = alerts.after_sync(conn, alerting, tenant, {"opened": opened}, run_id, f"findings:{alert_id}")
            if took is None and gate.quiet(conn):  # it closed meanwhile
                return
            if took is False:
                findings.alerts_failed(conn, tenant["id"], alert_id, now)
            else:
                told.update(opened)
                findings.alerts_sent(conn, alert_id)


def _send_own(alerting: alerts.Alerting, conn, tenant, run_id: int | None = None, now: datetime | None = None) -> None:
    """The same for what our own checks found (``own_check_alerts``)."""
    now = now or datetime.now(UTC)
    with _alerting_on[tenant["id"]]:
        own_check_alerts.announce(conn, alerting, tenant, run_id, now)
        due = own_check_alerts.waiting(conn, tenant["id"], "mail_due", now)
        if not due or gate.quiet(conn):
            return
        if alerting.app is not None:
            key = own_check_alerts.once_key(conn, due)
            delivery.after_own_checks(alerting.app, conn, alerting.vault, tenant, due, key, run_id)
        own_check_alerts.told(conn, due, "mail_due")  # an email that failed is tried again from its own row


def _refigure(conn, tenant_id: int) -> None:
    """Work out a client's stored figures again, as after its collection."""
    warm_rollup(conn, store.get_tenant(conn, tenant_id))
    _queue_precompute(conn, tenant_id)


def _sync(conn, tenant, run_id: int | None, alerting: alerts.Alerting | None, by_day: bool = False) -> None:
    def note(level: str, message: str) -> None:
        if run_id is not None:
            store.log_event(conn, run_id, level, message)
        elif level == "error":
            log.error("%s", message)
        else:
            log.info("%s", message)

    if not conn.execute(
        "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial') LIMIT 1", (tenant["id"],)
    ).fetchone():
        return  # nothing collected yet
    try:
        stats = findings.sync(
            conn,
            tenant,
            alert=alerting is not None,
            by_day=by_day,
            read_before=daytime.read_before(conn, tenant),
        )
        jobs.join(conn, tenant, upcoming.collect(conn, [tenant]).items)  # before anybody's told about a new one
        if any(stats.values()):
            said = "Findings: {new} new, {reopened} reopened, {resolved} resolved".format(**stats)
            if stats.get("ended"):
                said += f", {stats['ended']} closed because a link or access ended"
            if stats.get("updated"):
                said += f", {stats['updated']} opened or closed because Office Sentry's checks changed"
            note("info", said)
        if alerting is not None:
            _send_findings(alerting, conn, tenant, run_id)
    except Exception as exc:  # a rule bug must not mark a good collection as failed
        _rollback(conn)
        if passing(exc):  # whoever asked does it again (``_resume``, ``daytime``), or it would wait for the next night
            raise
        note("error", "Updating findings failed:\n" + traceback.format_exc())
    if by_day:  # it read a few sources again, and a report needs all of its own
        return
    try:
        stats = own_check_runs.after_collection(conn, tenant, alert=alerting is not None)
        if any(stats.values()):
            note("info", "Our own checks: {new} new, {back} back, {fixed} fixed".format_map(stats))
        if alerting is not None:
            _send_own(alerting, conn, tenant, run_id)
    except Exception as exc:
        _rollback(conn)
        if passing(exc):
            raise
        note("error", "Running our own checks failed:\n" + traceback.format_exc())


def _collect(
    conn, run, graph_factory, exchange_factory, client_id: str | None, feed_factory=None, defender_factory=None
) -> str:
    """Run the collector, then store how many requests it made to Microsoft (whatever the outcome)."""
    telemetry = ratelimit.Telemetry()
    try:
        return _run_collector(
            conn, run, graph_factory, exchange_factory, client_id, telemetry, feed_factory, defender_factory
        )
    finally:
        try:
            ratelimit.save(conn, run["id"], telemetry)
        except Exception:  # counting must never fail a collection
            log.exception("Storing request telemetry for run %s failed", run["id"])
        try:
            token_ids.keep(conn)  # the IDs of the tokens it got, so tomorrow its sign-ins are known to be ours
        except Exception:  # kept in memory for the next one
            log.warning("Storing the IDs of new tokens failed", exc_info=True)


def _run_collector(
    conn,
    run,
    graph_factory,
    exchange_factory,
    client_id: str | None,
    telemetry: ratelimit.Telemetry,
    feed_factory=None,
    defender_factory=None,
) -> str:
    run_id = run["id"]
    tenant = store.get_tenant(conn, run["tenant_id"])
    collector_cls = REGISTRY.get(run["collector"])
    if tenant is None or collector_cls is None:
        store.finish_run(conn, run_id, "failed", "unknown client or collector", follow_up=True)
        return "failed"

    connection = store.get_connection(conn, tenant["connection_id"]) if tenant["connection_id"] else None
    parts: list[dict] = []  # why each part that couldn't be read wasn't
    try:
        store.log_event(conn, run_id, "info", f"Starting {collector_cls.title} for {tenant['name']}")
        graph = graph_factory(dict(tenant), dict(connection) if connection else None)
        graph.telemetry = telemetry
        ctx = RunContext(
            conn=conn,
            run_id=run_id,
            tenant=dict(tenant),
            graph=graph,
            capabilities=store.tenant_capabilities(tenant),
            client_id=client_id or (connection["client_id"] if connection else None),
            faults=parts,
        )
        if exchange_factory is not None:

            def exchange() -> ExchangeClient:
                client = exchange_factory(dict(tenant), dict(connection) if connection else None)
                client.telemetry = telemetry
                return client

            ctx.exchange_factory = exchange
        if feed_factory is not None:

            def feed() -> FeedClient:
                client = feed_factory(conn, dict(tenant))
                client.telemetry = telemetry
                return client

            ctx.feed_factory = feed
        if defender_factory is not None:

            def defender() -> DefenderClient:
                client = defender_factory(conn, dict(tenant))
                client.telemetry = telemetry
                return client

            ctx.defender_factory = defender
        if why := clouds.missing(clouds.of(tenant), collector_cls.key):
            ctx.warn(why)  # Microsoft doesn't offer it in this national cloud: partial, not failed
        else:
            extra_data.ensure(conn, tenant["id"], run["started_at"])
            collector_cls().collect(ctx)
            if failure := ctx.sign_in_failure():
                raise failure  # what it read isn't the tenant's data: keep the last good run
            ctx.note_exchange_cuts()
            ctx.note_missed()
    except (
        NotConnected,
        NothingToRead,
        PermissionMissing,
        LicenseRequired,
        GraphError,
        ExchangeError,
        FeedError,
        SharePointError,
        DefenderError,
        ArmError,
        AzureProblem,
        addon.AddonError,
    ) as exc:
        _rollback(conn)  # whatever the collector left half-written isn't wanted, and mustn't hold the next write
        # Sign-in failures get the plain explanation; the raw message stays in the run log.
        problem = explain(getattr(exc, "message", ""), getattr(exc, "code", ""))
        error = f"Sign-in failed: {problem}" if problem else str(exc)
        log.error("Run failed: %s", error.splitlines()[0][:300] if error else type(exc).__name__)
        while_locked(conn, partial(_failed, conn, run_id, error, exc, parts, str(exc)))
        return "failed"
    except Exception as exc:  # a collector bug must not kill the worker
        _rollback(conn)
        said = traceback.format_exc()
        if is_full(exc) or is_locked(exc):
            error = DISK_FULL if is_full(exc) else DATABASE_BUSY
            log.error("Run failed: %s", error)
        else:
            error = f"{type(exc).__name__}: {exc}"
            log.exception("Run failed on a bug (%s)", type(exc).__name__)
        while_locked(conn, partial(_failed, conn, run_id, error, exc, parts, said))
        return "failed"

    status = "partial" if ctx.warnings else "succeeded"

    def finish() -> None:
        with store.atomic(conn):
            if ctx.truncated:
                conn.execute("UPDATE runs SET truncated = 1 WHERE id = ?", (run_id,))
            store.log_event(conn, run_id, "info", f"Finished: {status}")
            store.finish_run(
                conn, run_id, status, "; ".join(ctx.warnings) or None, follow_up=True, faults=faults.packed(parts)
            )
            if collector_cls.key == "users":  # who has left and joined changes how many people have MFA
                mfa_people.restate(conn, run["tenant_id"])

    # The data is stored by now: a lock here mustn't leave the run to be failed later as "worker stopped".
    while_locked(conn, finish)
    try:
        state_history.record_finished(conn, run_id)
    except Exception:  # the history is a second copy, written in shadow: it must never fail a collection
        log.exception("Recording run %s in the state history failed", run_id)
    if collector_cls.addon or (
        collector_cls.permissions and set(collector_cls.permissions) <= set(defender_app.PERMISSIONS)
    ):
        return status  # read as an app of its own, so it says nothing about the shared app's consent
    # Data came back, so consent exists even if it was granted outside Office Sentry's consent link.
    conn.execute(
        "UPDATE tenants SET consented_at = COALESCE(consented_at, ?) WHERE id = ?", (utcnow(), run["tenant_id"])
    )
    if tenant["consented_at"] is None:
        # Consent was given outside the link (say the client's admin opened it): collect the rest now
        # rather than at the next nightly slot.
        queued = lifecycle.queue_first_collection(conn, run["tenant_id"])
        if queued:
            store.log_event(conn, run_id, "info", f"Consent confirmed; queued {plural(queued, 'data source')}")
    elif run["collector"] == "connection" and run["trigger"] == "manual":
        # Someone pressed "Check again" after assigning Global Reader: collect what Exchange had refused.
        found = store.run_objects(conn, run_id, "connection")
        if found and found[0].get("global_reader"):
            queued = lifecycle.queue_mailbox_collection(conn, run["tenant_id"])
            if queued:
                store.log_event(conn, run_id, "info", f"Global Reader found; queued {plural(queued, 'data source')}")
    return status


def warm_rollup(conn, tenant) -> None:
    try:
        monthly_review.rollup_row(conn, tenant, cached=True)
    except Exception:  # the page builds it again, and says what's wrong
        log.exception("Building the dashboard row for tenant %s failed", tenant["id"])


def _queue_precompute(conn, tenant_id: int | None = None, rebuild: bool = False) -> bool:
    """Queue one tenant's precomputed rows (or every tenant's). Pages build a missing row themselves. Returns
    whether that worked."""
    try:
        if tenant_id is None:
            precomputed.queue_all(conn, rebuild)
        else:
            precomputed.queue(conn, tenant_id, rebuild)
    except sqlite3.Error:
        log.exception("Queueing the precomputed rows failed")
        _rollback(conn)
        return False
    return True


def warm_rollups(conn) -> None:
    """Rebuild every dashboard row that's out of date, once a day as "new" and the 4-week comparison move, then
    the other home pages' rows (``precomputed.warm``)."""
    tenants = conn.execute("SELECT * FROM tenants WHERE archived_at IS NULL ORDER BY id").fetchall()
    for tenant in tenants:
        warm_rollup(conn, tenant)
    precomputed.warm(conn, tenants)


def schedule_tick(conn, cfg: Config, now: datetime | None = None) -> int:
    """Queue the collection runs for the latest cron slot that are not queued yet.

    A collector that already succeeded within ``cfg.max_age_hours`` before the
    slot (say, a manual run that evening) is skipped for that slot.
    """
    now = now or datetime.now(UTC)
    slot_dt = schedule.previous_fire(cfg.collect_cron, cfg.timezone, now)
    slot = schedule.iso(slot_dt)
    queued = 0
    tenants = conn.execute(
        # Nothing is scheduled before consent: every run would fail to sign in.
        # Paused and archived tenants keep their data but aren't collected.
        "SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL AND connection_id IS NOT NULL"
        " AND consented_at IS NOT NULL ORDER BY id"
    ).fetchall()
    for tenant in tenants:
        for key in schedule.nightly_collectors(conn, tenant):
            done = conn.execute(
                "SELECT 1 FROM runs WHERE tenant_id = ? AND collector = ? AND scheduled_for = ?",
                (tenant["id"], key, slot),
            ).fetchone()
            if done or schedule.is_fresh(conn, tenant["id"], key, slot_dt, cfg.max_age_hours):
                continue
            store.enqueue_run(conn, tenant["id"], key, trigger="schedule", scheduled_for=slot)
            queued += 1
    return queued


# -- Heartbeat ---------------------------------------------------------------

HEARTBEAT_KEY = "worker_seen_at"
HEARTBEAT_EVERY = 30  # seconds
HEARTBEAT_STALE = timedelta(minutes=5)


def beat(conn) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (HEARTBEAT_KEY, utcnow()),
    )


def clear_heartbeat(conn) -> None:
    """A worker that stopped cleanly says so at once, rather than looking alive for HEARTBEAT_STALE."""
    conn.execute("DELETE FROM settings WHERE key = ?", (HEARTBEAT_KEY,))


def last_seen(conn) -> datetime | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (HEARTBEAT_KEY,)).fetchone()
    return datetime.fromisoformat(row["value"].replace("Z", "+00:00")) if row else None


def is_alive(conn, now: datetime | None = None) -> bool:
    seen = last_seen(conn)
    return seen is not None and (now or datetime.now(UTC)) - seen < HEARTBEAT_STALE


# The worker counts as stuck when its main loop (housekeeping) hasn't come
# round for this long, a single collection has run for longer than RUN_STALE,
# or a single task (one client's month-end, one email) for longer than TASK_STALE.
LOOP_STALE = timedelta(minutes=10)
RUN_STALE = timedelta(hours=4)
TASK_STALE = timedelta(hours=1)
DAILY_STALE = timedelta(hours=4)  # the daily pass (retention, every dashboard row), in its own thread
# A client read by day can be made to wait by Microsoft as long as a collection can.
STALE = {"run": RUN_STALE, "read by day": RUN_STALE, "task": TASK_STALE, "daily": DAILY_STALE}


class Liveness:
    """What the worker's threads are doing, shared with the heartbeat thread.

    The heartbeat is only written while the worker makes progress, so a
    wedged main loop or a collector thread stuck in one run (a deadlocked
    write, a hung request) stops the heartbeat and shows as unhealthy in the
    portal banner and ``healthcheck worker``. Collector threads record their
    runs with ``start_run``/``end_run``, task threads their tasks with
    ``start_task``/``end_task`` and the daily pass ``start_run(0, "daily")``;
    the main loop calls ``tick``. ``held`` is what this process has claimed,
    whose leases the heartbeat thread renews.
    """

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.loop_at = clock()
        self.runs: dict[int, tuple[str, int, float]] = {}  # thread ident -> ("run" or "task", id, started)
        self._lock = threading.Lock()

    def tick(self) -> None:
        with self._lock:
            self.loop_at = self.clock()

    def start_run(self, run_id: int, kind: str = "run") -> None:
        with self._lock:
            self.runs[threading.get_ident()] = (kind, run_id, self.clock())

    def end_run(self) -> None:
        with self._lock:
            self.runs.pop(threading.get_ident(), None)

    def start_task(self, task_id: int) -> None:
        self.start_run(task_id, "task")

    end_task = end_run

    def held(self, kind: str) -> list[int]:
        """The runs (``"run"``) or tasks (``"task"``) this process is working on."""
        with self._lock:
            return [item for k, item, _ in self.runs.values() if k == kind]

    def problem(self) -> str | None:
        """Why the worker looks stuck, or None while it's making progress."""
        with self._lock:
            now = self.clock()
            for kind, item, started in self.runs.values():
                if now - started > STALE.get(kind, TASK_STALE).total_seconds():
                    return f"{kind} {item} has been going for {int((now - started) // 60)} minutes"
            if now - self.loop_at > LOOP_STALE.total_seconds():
                return f"the main loop hasn't moved for {int((now - self.loop_at) // 60)} minutes"
            return None


def renew_leases(conn, liveness: Liveness | None) -> None:
    """Keep what this worker is running claimed. Done even when it looks stuck: a lease only says the
    process is alive, so another worker never takes over a run or task that is still going."""
    if liveness is None:
        return
    store.renew_run_leases(conn, liveness.held("run"))
    tasks.renew(conn, liveness.held("task"))


def expire_leases(conn, liveness: Liveness | None = None) -> None:
    """Fail runs and queue again tasks whose worker stopped without finishing them."""
    failed = store.expire_run_leases(conn, held=liveness.held("run") if liveness else ())
    if failed:
        log.warning("Marked %s as failed: the worker running it stopped", plural(failed, "run"))
    requeued, gave_up = tasks.expire_leases(conn, held=liveness.held("task") if liveness else ())
    if requeued or gave_up:
        log.warning("Tasks whose worker stopped: %s queued again, %s failed", requeued, gave_up)


def heartbeat_step(conn, liveness: Liveness | None) -> bool:
    """Record the heartbeat if the main loop is making progress. Returns whether it did."""
    try:
        renew_leases(conn, liveness)
    except sqlite3.Error:
        log.warning("Could not renew the leases of running work", exc_info=True)
    problem = liveness.problem() if liveness else None
    if problem:
        log.error("Worker looks stuck (%s); not recording a heartbeat", problem)
        return False
    beat(conn)
    return True


def _heartbeat_thread(db_path, stop: threading.Event, liveness: Liveness | None = None) -> threading.Thread:
    """Report liveness from a side thread, so a long collection doesn't look like a dead worker."""

    def loop():
        conn = connect(db_path)
        try:
            while not stop.is_set():
                try:
                    heartbeat_step(conn, liveness)
                except sqlite3.Error:
                    log.warning("Could not record worker heartbeat", exc_info=True)
                stop.wait(HEARTBEAT_EVERY)
        finally:
            conn.close()

    thread = threading.Thread(target=loop, name="heartbeat", daemon=True)
    thread.start()
    return thread


# -- Main loop ---------------------------------------------------------------


# Modules that register ``schedule.periodic`` jobs, and ``tasks.handler`` kinds. Add yours here.
JOB_MODULES = (
    "officesentry.autotask",
    "officesentry.connectwise",
    "officesentry.halopsa",
    "officesentry.documentation.work",
    "officesentry.delivery",
    "officesentry.leaver_alerts",
    "officesentry.left_out",
    "officesentry.cert_lifecycle",
    "officesentry.packing",
    "officesentry.state_history",
    "officesentry.mfa_recount",
    "officesentry.system_alerts",
    "officesentry.portal_alerts",
    "officesentry.onboarding",
    "officesentry.lifecycle",
    "officesentry.updates",
    "officesentry.auditlog.jobs",
    "officesentry.defender_jobs",
    "officesentry.azure_jobs",
    "officesentry.extra_data_delete",
    "officesentry.nightly_backup",
    "officesentry.cloud_log",
    "officesentry.new_server",
    "officesentry.outside_services",
    "officesentry.reach",
)
TASK_MODULES = (
    "officesentry.delivery",
    "officesentry.month_end",
    "officesentry.reports.precomputed",
    "officesentry.onboarding",
    "officesentry.lifecycle",
    "officesentry.auditlog.addon",
    "officesentry.defender_app",
    "officesentry.azure",
    "officesentry.documentation.work",
    "officesentry.nightly_backup",
    "officesentry.cloud_log",
    "officesentry.prospects",
    "officesentry.signin_checks",
    "officesentry.restoring",
    "officesentry.new_server",
    "officesentry.reach",
    "officesentry.own_check_runs",
)
TASK_THREADS = 2  # rendering is CPU-bound: two let one client's approval pass a long run of others


def _load_modules() -> None:
    for module in (*JOB_MODULES, *TASK_MODULES):
        importlib.import_module(module)


def _step(conn, what: str, do: Callable):
    """What ``do`` returns, or None when it fails: one step of the minute never keeps the ones after it from
    running."""
    try:
        return do()
    except Exception:
        log.exception("Couldn't %s; trying again in a minute", what)
        _rollback(conn)
        return None


def housekeeping(app, conn, vault, cfg: Config, now: datetime | None = None) -> None:
    """The once-a-minute work: queue scheduled collections, then run the periodic jobs."""
    _load_modules()
    now = now or datetime.now(UTC)
    if vault.tenant_keys and gate.RESTORE not in gate.closed(cfg.data_dir):  # not into a database being replaced
        # Any stored before the portal had the worker's public key. With the key file gone, say, collections go on
        # with the keys already read.
        _step(conn, "check the certificate keys", lambda: tenant_keys.seal_everything(conn, vault))
    if gate.collecting(cfg.data_dir):
        if queued := _step(conn, "queue the scheduled runs", lambda: schedule_tick(conn, cfg, now)):
            log.info("Queued %s", plural(queued, "scheduled run"))
        if retries := _step(conn, "queue the retries", lambda: store.queue_retries(conn, now)):
            log.info("Queued %s of runs that failed for a passing reason", plural(retries, "retry", "retries"))
    display = _step(conn, "read how dates are shown", lambda: formatting.display_for(conn, cfg.timezone))
    with formatting.using(display or formatting.Display()):
        ctx = schedule.TickContext(app=app, conn=conn, vault=vault, cfg=cfg, now=now)
        schedule.run_periodic(ctx, gate.open_jobs(cfg.data_dir))


def prune(conn, cfg: Config) -> int:
    """The daily retention pass: the admin's settings (``retention.apply``), then sign-in noise.
    Returns how many old runs' objects, sign-in detail rows and recorded states it removed: what the stored rows
    may have been worked out from."""
    done = retention.apply(conn, cfg)
    removed = done["snapshots"] + done["signin_days"] + done["state_months"]
    throttle.prune(conn)
    tasks.prune(conn)
    once.prune(conn)
    app_setup.prune(conn)
    token_ids.prune(conn)
    download_limits.prune(conn)
    change_ledger.prune(conn, datetime.now(UTC))
    leaving.prune(conn, datetime.now(UTC))
    if noise := prune_audit(conn):
        log.info("Retention: removed %s", plural(noise, "old failed sign-in record"))
    try:
        conn.execute("PRAGMA optimize")  # keeps the query planner's statistics current
    except sqlite3.OperationalError:  # a collection is writing: tomorrow's pass does it, and this one is done
        log.info("Left the database's statistics for the next daily pass: it was busy")
    return removed


TICK_EVERY = 60  # seconds between housekeeping passes
IDLE_WAIT = 2  # seconds to wait when the queue is empty


def _rollback(conn) -> None:
    if conn.in_transaction:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            log.warning("Rollback after a failed housekeeping pass failed", exc_info=True)


def _execute(
    conn, run, graph_factory, exchange_factory, alerting, liveness: Liveness, feed_factory=None, defender_factory=None
) -> None:
    # Every line logged until the run ends names it (logs.py), so an error can be matched to the run.
    with logs.context(run=run["id"], tenant=run["tenant_id"], collector=run["collector"]):
        log.info("Run started")
        liveness.start_run(run["id"])
        try:
            status = execute_run(
                conn,
                run,
                graph_factory,
                exchange_factory,
                alerting,
                feed_factory=feed_factory,
                defender_factory=defender_factory,
                follow_up=True,
            )
            _follow(conn, run, status, alerting)
        finally:
            liveness.end_run()


def _claim(conn, cfg: Config):
    if not gate.collecting(cfg.data_dir):
        return None
    try:
        if gate.room(conn) is None:  # said on System status and in the alert about the disk; runs wait in the queue
            return None
        return store.claim_next_run(conn)
    except sqlite3.OperationalError:
        log.exception("Could not claim the next run; trying again shortly")
        _rollback(conn)
        return None


def _claim_follow_up(conn, cfg: Config):
    if not gate.collecting(cfg.data_dir):
        return None
    try:
        return store.claim_follow_up(conn)
    except sqlite3.OperationalError:
        log.exception("Could not look for runs to pick up after; trying again shortly")
        _rollback(conn)
        return None


def _collector_thread(
    cfg: Config,
    number: int,
    stop: threading.Event,
    graph_factory,
    exchange_factory,
    alerting,
    liveness: Liveness | None = None,
    feed_factory=None,
    defender_factory=None,
) -> threading.Thread:
    """Claim and execute queued runs until ``stop`` is set, then finish the current run."""
    liveness = liveness or Liveness()

    def loop():
        conn = connect(cfg.db_path)
        try:
            while not stop.is_set():
                left = _claim_follow_up(conn, cfg)
                run = left or _claim(conn, cfg)
                if run is None:
                    stop.wait(IDLE_WAIT)
                    continue
                try:
                    # Alert emails sent after the run show times as the install does (formatting.py).
                    with formatting.using(formatting.display_for(conn, cfg.timezone)):
                        if left:
                            _resume(conn, run, alerting, liveness)
                        else:
                            _execute(
                                conn,
                                run,
                                graph_factory,
                                exchange_factory,
                                alerting,
                                liveness,
                                feed_factory,
                                defender_factory,
                            )
                except Exception:  # say, the database stayed locked: keep the thread alive
                    log.exception("Run %s could not be finished", run["id"])
                    _rollback(conn)
        finally:
            conn.close()

    thread = threading.Thread(target=loop, name=f"collector-{number}", daemon=True)
    thread.start()
    return thread


def _task_thread(app, vault, cfg: Config, number: int, stop: threading.Event, liveness: Liveness) -> threading.Thread:
    """Claim and run background tasks until ``stop`` is set, then finish the current one."""

    def loop():
        conn = connect(cfg.db_path)
        try:
            while not stop.is_set():
                try:
                    task = tasks.claim_next(conn, gate.open_tasks(cfg.data_dir))
                except sqlite3.OperationalError:
                    log.exception("Could not claim the next task; trying again shortly")
                    _rollback(conn)
                    task = None
                if task is None:
                    stop.wait(IDLE_WAIT)
                    continue
                liveness.start_task(task["id"])
                with logs.context(task=task["id"], kind=task["kind"], tenant=task["tenant_id"]):
                    log.info("Task started")
                    try:
                        tasks.run(app, conn, vault, cfg, task)
                    except Exception:  # say, the database stayed locked: its lease runs out and it's tried again
                        log.exception("Task %s could not be finished", task["id"])
                        _rollback(conn)
                    finally:
                        liveness.end_task()
        finally:
            conn.close()

    thread = threading.Thread(target=loop, name=f"task-{number}", daemon=True)
    thread.start()
    return thread


def _housekeeping(app, conn, vault, cfg: Config, liveness: Liveness | None = None) -> None:
    _step(conn, "take back the work a stopped worker left", lambda: expire_leases(conn, liveness))
    try:
        housekeeping(app, conn, vault, cfg)
    except Exception:  # say "database is locked": try again next minute rather than exit
        log.exception("Housekeeping failed; trying again in a minute")
        _rollback(conn)


CLEAN_UP = "clean-up"  # started (once.py) until the rows worked out from what it deleted are queued to be rebuilt


def _daily(conn, cfg: Config) -> None:
    if gate.closed(cfg.data_dir):
        return  # nothing old is deleted while someone may be looking into a break-in; tomorrow's pass does it
    # A pass that stopped part way deleted things this one won't find.
    removed = once.state(conn, CLEAN_UP) == once.STARTED
    try:
        if not gate.holding(cfg.data_dir):  # nor after a restore, until someone has looked things over
            once.start(conn, CLEAN_UP)
            removed = bool(prune(conn, cfg)) or removed
    except sqlite3.Error:
        log.exception("Pruning old snapshots failed")
        _rollback(conn)
        removed = True
    if not gate.holding(cfg.data_dir):
        try:
            older.run(conn)
        except sqlite3.Error:
            log.exception("Bringing older audit records up to date failed; trying again tomorrow")
            _rollback(conn)
    warm_rollups(conn)
    try:
        benchmark.freeze(conn)  # the month's ranges for peer comparison, on its first day
    except sqlite3.Error:
        log.exception("Keeping the month's figures for peer comparison failed")
        _rollback(conn)
    # The day moved on (what's new, ages, the periods' start), and pruning may have removed a period's
    # starting data, which the stored rows' fingerprints can't see: rebuild them all then.
    if _queue_precompute(conn, rebuild=removed):
        once.forget(conn, CLEAN_UP)


def _daily_thread(cfg: Config, liveness: Liveness) -> threading.Thread:
    """The daily pass, beside the main loop: on a large install it takes longer than ``LOOP_STALE``, and the
    main loop has to keep coming round (schedules, alerts, the heartbeat) meanwhile."""

    def work():
        liveness.start_run(0, "daily")
        try:
            conn = connect(cfg.db_path)
            try:
                _daily(conn, cfg)
            finally:
                conn.close()
        except Exception:  # say, the database stayed locked: the next day's pass tries again
            log.exception("The daily pass failed")
        finally:
            liveness.end_run()

    thread = threading.Thread(target=work, name="daily", daemon=True)
    thread.start()
    return thread


AGAIN = object()  # what _run_worker returns when the worker has to start over
FINISH_WITHIN = 120  # seconds the work under way gets to finish before a restore


def run_worker(cfg: Config, **options) -> None:
    """Run the worker until it's stopped. Around a restore (``restoring.py``) it starts over, as if the process had:
    the same steps in the same order, whatever starts it on this kind of install."""
    while _run_worker(cfg, **options) is AGAIN:
        log.info("Starting again for the restore")


def _finish_work(threads, conn, cfg: Config) -> None:
    """Wait for the collections and tasks under way before a restore: what they'd still write would go in the
    restored database, under another run's number."""
    deadline = time.monotonic() + FINISH_WITHIN
    while any(t.is_alive() for t in threads):
        for t in threads:
            t.join(timeout=2)
        restoring.still_going(cfg)
        beat(conn)
        if time.monotonic() > deadline and os.name == "posix" and threading.current_thread() is threading.main_thread():
            # A thread can't be stopped, but the process can become a new one. What it was writing is rolled back.
            log.warning("Still busy, so the worker stops what it's doing to make way for the restore")
            os.execv(sys.executable, [sys.executable, *sys.orig_argv[1:]])  # noqa: S606


def _run_worker(
    cfg: Config,
    *,
    once: bool = False,
    graph_factory=None,
    exchange_factory=None,
    stop: threading.Event | None = None,
    feed_factory=None,
    defender_factory=None,
):
    cfg = replace(cfg, is_worker=True)
    conn = connect(cfg.db_path)
    migrate(conn)
    try:
        vault = Vault(cfg.encryption_keys, tenant_keys.open_for_worker(conn, cfg))
    except tenant_keys.TenantKeyError:
        conn.close()
        raise
    tenant_keys.seal_everything(conn, vault)
    if restoring.at_start(conn, cfg, vault):
        conn.close()
        return AGAIN
    # Read again in half an hour anyway (daytime.py), so one retry is enough.
    day_graph = graph_factory or default_graph_factory(vault, max_retries=1)
    graph_factory = graph_factory or default_graph_factory(vault)
    exchange_factory = exchange_factory or default_exchange_factory(vault)
    day_feeds = feed_factory or default_feed_factory(vault, max_retries=1)  # it's read again in half an hour anyway
    feed_factory = feed_factory or default_feed_factory(vault)
    defender_factory = defender_factory or default_defender_factory(vault)
    from .web import create_app

    app = create_app(cfg, portal=False)  # for rendering emailed reports and alert emails
    alerting = alerts.Alerting(cfg.base_url, vault, app)
    _load_modules()
    expire_leases(conn)  # left by a worker that stopped (and, from before leases, any run left running)

    stop = stop or threading.Event()
    liveness = Liveness()
    if once:
        # Tests and one-off use: housekeeping, then drain the queues in this thread.
        try:
            _housekeeping(app, conn, vault, cfg)
            _daily(conn, cfg)
            while (run := _claim_follow_up(conn, cfg)) is not None:
                _resume(conn, run, alerting, liveness)
            while (run := _claim(conn, cfg)) is not None:
                _execute(conn, run, graph_factory, exchange_factory, alerting, liveness, feed_factory, defender_factory)
            tasks.drain(app, conn, vault, cfg)
        finally:
            conn.close()
        return

    told = []  # that the process should stop
    if threading.current_thread() is threading.main_thread():
        # Finish the current runs on "docker stop" rather than leave them half done.
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, lambda *_: (told.append(True), stop.set()))
    heartbeat = _heartbeat_thread(cfg.db_path, stop, liveness)
    log.info(
        "Worker started with %s. Collecting on '%s' (%s); next slot %s",
        plural(cfg.worker_concurrency, "collector thread"),
        cfg.collect_cron,
        cfg.timezone,
        schedule.next_fire(cfg.collect_cron, cfg.timezone, datetime.now(UTC)).isoformat(),
    )
    collectors = [
        _collector_thread(
            cfg, n + 1, stop, graph_factory, exchange_factory, alerting, liveness, feed_factory, defender_factory
        )
        for n in range(cfg.worker_concurrency)
    ]
    collectors += [_task_thread(app, vault, cfg, n + 1, stop, liveness) for n in range(TASK_THREADS)]
    collectors += day.start(cfg, stop, alerting, day_feeds, liveness)
    _step(conn, "work out what's read through the day", lambda: daytime.plan_all(conn))
    reader = daytime.Reader(
        cfg, alerting, day_graph, partial(_sync_by_day, alerting), _refigure, partial(_send_findings, alerting)
    )
    collectors += daytime.start(cfg, stop, reader, liveness)

    last_day = daily = None
    again = False
    while not stop.is_set():
        if restoring.waiting(cfg.data_dir):
            again = True
            restoring.close(cfg)
            stop.set()
            break
        started = time.monotonic()
        liveness.tick()
        _housekeeping(app, conn, vault, cfg, liveness)
        today = datetime.now(UTC).date()
        if today != last_day and (daily is None or not daily.is_alive()):
            daily = _daily_thread(cfg, liveness)
            last_day = today
        memory.give_back(at_rest=not liveness.runs)  # a very large client's figures take over 1 GB to work out
        liveness.tick()
        while not stop.wait(IDLE_WAIT) and time.monotonic() - started < TICK_EVERY:
            if restoring.waiting(cfg.data_dir):
                break
    working = collectors + ([daily] if daily else [])
    if again:
        _finish_work(working, conn, cfg)
    for thread in working:
        thread.join()
    heartbeat.join(timeout=10)
    try:
        clear_heartbeat(conn)
    except sqlite3.Error:
        log.warning("Could not clear the worker heartbeat", exc_info=True)
    finally:
        conn.close()
    if again and not told:
        stop.clear()
        for sig in (signal.SIGTERM, signal.SIGINT) if threading.current_thread() is threading.main_thread() else ():
            signal.signal(sig, signal.SIG_DFL)  # stopped now, it finds out at its next start how far it got
        return AGAIN
    log.info("Worker stopped")
