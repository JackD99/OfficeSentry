"""Reading each client's audit log through the day, so that what can't wait for the night is alerted on soon after it
happens.

Two threads in the worker (``start``), and nothing else uses them, so a long night of collections or a month-end
doesn't hold an alert up. Each looks for the next thing to do (``Day.step``):

1. Alerts that are waiting and due go out (``audit_alerts.send``): from a read cut short, or that no destination took.
2. The client whose read is due soonest is read (``reading.py``), every ``reading.EVERY`` (30 minutes), and what it
   found goes out at once.

A client is read by day only when that could alert someone: the add-on is on for it, the admin left *Through the day*
chosen, a destination is set up and one of ``watch.URGENT`` is ticked for it (``audit_alerts.by_day``). What to
promise is "usually within about two hours": Microsoft itself takes 60 to 90 minutes to list most records, and
guarantees nothing.

A read by day isn't a collection: it makes no run, and syncs no findings. It only adds to the activity history what
the night would have read, and rebuilds the one stored row that depends on it. It gives up quickly, waits longer each
time it fails (``WAITS``), and never switches a client off, whatever Microsoft answers: only the night's collection
decides that. But when Microsoft goes on refusing for ``REFUSED_FOR``, that is an alert of its own, since taking the
add-on away is how someone would keep the rest quiet.

The gate is looked at before every client: a lockdown holds what's waiting, and stops the reading too when it stops
collections. After a crash or a restart every client simply carries on from its cursor.
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

from .. import alerts, audit_alerts, client_settings, formatting, gate, logs, store
from ..db import connect
from ..devices import parse_ts
from . import addon, feed, ledger, reading, watch

log = logging.getLogger(__name__)

THREADS = 2
IDLE_WAIT = 15  # seconds between looks when nothing was due
WAITS = tuple(timedelta(minutes=m) for m in (30, 60, 120, 240))  # after the first, second... failed read in a row
# Refusals this long are an alert. The waits put reads at 0, 0.5, 1.5 and 3.5 hours, so it comes after 3 and a half.
REFUSED_FOR = timedelta(hours=3)
LONGEST = 600  # seconds one client's read goes on starting another six hours of feed; the next read carries on
REMEMBER = 3600  # seconds a batch is remembered, so the overlap between two reads isn't downloaded twice


def _refused(exc: Exception) -> bool:
    """The client's end stopped it: the add-on was taken away, or its feed turned off. Not a problem at ours, such as
    the add-on app's certificate, which every client would have at once and the certificate alerts cover."""
    return isinstance(exc, feed.FeedNotStarted) or (isinstance(exc, feed.FeedError) and addon.removed(exc))


class Day:
    """What the day threads share."""

    def __init__(self, cfg, alerting: alerts.Alerting, feed_factory: Callable):
        self.cfg, self.alerting, self.feed_factory = cfg, alerting, feed_factory
        self.seen: dict[int, dict[str, float]] = {}  # client: the batches read lately, by ID

    def step(self, conn, now: datetime | None = None) -> bool:
        """Do the next thing that's due. Returns whether there was one."""
        now = now or datetime.now(UTC)
        if gate.RESTORE in gate.closed(self.cfg.data_dir):
            return False  # the database is being replaced
        if gate.quiet(conn):
            ledger.hold(conn)
        elif self._send(conn, now):
            return True
        if not gate.collecting(self.cfg.data_dir) or gate.room(conn) is None:
            return False
        for tenant_id in self._due(conn, now):
            with reading.only_one(conn, tenant_id, wait=False) as free:
                if free and self._still_due(conn, tenant_id, now):
                    self._read(conn, store.get_tenant(conn, tenant_id), now)
                    return True
        return False

    def _send(self, conn, now: datetime) -> bool:
        for tenant_id in ledger.due(conn, now):
            with reading.only_one(conn, tenant_id, wait=False) as free:
                if free and ledger.waiting(conn, tenant_id, now):
                    audit_alerts.send(conn, self.alerting, tenant_id, now)
                    return True
        return False

    # -- Whose turn it is ------------------------------------------------------------------------------------

    def _due(self, conn, now: datetime) -> list[int]:
        """The clients to read now, the longest overdue first."""
        if not addon.enabled(conn):
            return []
        s = alerts.settings(conn)
        own = client_settings.given_every(conn, client_settings.ALERT_KEYS)
        goes: dict[str, bool] = {}  # whether an alert has somewhere to go, which a client's own email choice can change

        def by_day(tenant_id: int) -> bool:
            mine = {**s, **own.get(tenant_id, {})}
            if mine["alerts.audit_when"] != "day" or not alerts.audit_kinds(mine) & watch.URGENT:
                return False
            email = mine["alerts.email"]
            if email not in goes:
                goes[email] = alerts.wanted(conn, mine)
            return goes[email]

        return [
            r["tenant_id"]
            for r in conn.execute(
                "SELECT f.tenant_id FROM audit_feeds f JOIN tenants t ON t.id = f.tenant_id"
                " WHERE t.enabled = 1 AND t.archived_at IS NULL AND f.started_at IS NOT NULL AND f.stopped_at IS NULL"
                " AND (f.next_read_at IS NULL OR f.next_read_at <= ?) ORDER BY f.next_read_at, f.tenant_id",
                (ledger.iso(now),),
            )
            if by_day(r["tenant_id"])
        ]

    @staticmethod
    def _still_due(conn, tenant_id: int, now: datetime) -> bool:
        """Once it's this thread's: nobody else read it, switched it off or deleted it meanwhile."""
        tenant = store.get_tenant(conn, tenant_id)
        if tenant is None or not addon.active(conn, tenant):
            return False
        due = parse_ts(addon.row_for(conn, tenant_id)["next_read_at"])
        return due is None or due <= now

    # -- One client --------------------------------------------------------------------------------------------

    def _read(self, conn, tenant, now: datetime) -> None:
        row = addon.row_for(conn, tenant["id"])
        with logs.context(tenant=tenant["id"], collector="audit_activity"):
            try:
                self._feed(conn, tenant, row, now)
            except (feed.FeedError, addon.AddonError) as exc:
                self._failed(conn, tenant, row, now, exc)
            except Exception as exc:  # a bug, or the database stayed locked: this client waits, the others go on
                log.exception("Reading the audit log by day failed")
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                self._failed(conn, tenant, row, now, exc)
        audit_alerts.send(conn, self.alerting, tenant["id"], now)

    def _feed(self, conn, tenant, row, now: datetime) -> None:
        began = time.monotonic()
        edge = now.timestamp() - REMEMBER
        seen = {k: at for k, at in self.seen.get(tenant["id"], {}).items() if at > edge}
        self.seen[tenant["id"]] = seen
        read = reading.Reading(
            conn,
            tenant,
            row,
            self.feed_factory(conn, dict(tenant)),
            now,
            enough=lambda batches: time.monotonic() - began > LONGEST,
            seen=seen,
            note=log.info,
        )
        read.read()
        if read.new:
            conn.execute("UPDATE audit_feeds SET found_at = ? WHERE tenant_id = ?", (ledger.iso(now), tenant["id"]))
            self._rebuild(conn, tenant)
        log.info("Read the audit log: %s batches, %s new records, %s to alert on", read.batches, read.new, read.alerts)

    @staticmethod
    def _rebuild(conn, tenant) -> None:
        """The client's row on the All clients page of the report, so nobody has to wait for it there."""
        from ..reports import rollups

        try:
            rollups.data_rollup(conn, [tenant], audit_alerts.KEY)
        except Exception:  # the page builds it
            log.exception("Building the stored row failed")

    @staticmethod
    def _failed(conn, tenant, row, now: datetime, exc: Exception) -> None:
        refused = _refused(exc)
        since = parse_ts(row["refused_since"]) or (now if refused else None)  # only a read that works clears it
        wait = WAITS[min(row["read_failures"], len(WAITS) - 1)]
        why = addon.problem_reading(exc)
        conn.execute(
            "UPDATE audit_feeds SET read_error = ?, read_failures = read_failures + 1, next_read_at = ?,"
            " refused_since = ? WHERE tenant_id = ?",
            (why[:500], ledger.iso(now + wait), ledger.iso(since) if since else None, tenant["id"]),
        )
        log.warning("Couldn't read the audit log by day: %s", why)
        if refused and now - since >= REFUSED_FOR:
            ledger.stopped(
                conn, tenant["id"], f"Microsoft has refused since {formatting.when(ledger.iso(since))}. {why}", now
            )


def start(cfg, stop: threading.Event, alerting: alerts.Alerting, feed_factory: Callable, liveness) -> list:
    """The worker's day threads, until ``stop`` is set. ``liveness`` notices one that's stuck."""
    day = Day(cfg, alerting, feed_factory)

    def loop():
        conn = connect(cfg.db_path)
        try:
            while not stop.wait(0):
                liveness.start_run(0, "audit log read")
                try:
                    with formatting.using(formatting.display_for(conn, cfg.timezone)):
                        busy = day.step(conn)
                except Exception:  # say, the database stayed locked: keep the thread alive
                    log.exception("Looking for audit logs to read failed; trying again shortly")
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

    threads = [threading.Thread(target=loop, name=f"audit-log-{n + 1}", daemon=True) for n in range(THREADS)]
    for thread in threads:
        thread.start()
    return threads
