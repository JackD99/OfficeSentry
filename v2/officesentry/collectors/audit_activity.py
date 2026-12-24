"""The audit log add-on's data source: each opted-in client's file, sharing and mailbox events, read from
Microsoft's audit log feed (``auditlog/feed.py``) and kept in the activity history (``events.py``, store
``activity``).

Only collected for clients the add-on is on for (``addon.active``); for everyone else it's never queued. Each
run reads only GETs, signed in as the add-on's own app:

1. The feed's subscriptions. A content type that's off at Microsoft (the client's admin turned it off) marks
   the client Off and queues a task that stops the rest of the feed (``addon.check_running``); a client that
   removed the add-on app (``addon.removed``) is marked Off too. Neither is started again without an admin. Only
   this decides that: the reads through the day (``auditlog/day.py``) never switch a client off.
2. Everything Microsoft made available since the last read, by night or by day (``auditlog/reading.py``), with what
   it calls for an alert about, which ``audit_alerts.py`` sends once the run has finished.
3. The last 30 days' figures as metrics, for the report's trends.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .. import events
from ..auditlog import addon, feed, operations, reading
from ..text import plural
from .base import Collector, RunContext, register

BATCH_BUDGET = 5000  # batches downloaded per run; the next run carries on from there
FIGURE_DAYS = 30


def _stamp(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


@register
class AuditActivity(Collector):
    key = "audit_activity"
    title = "Files and mailbox access"
    description = (
        "Files deleted, downloaded and shared, mailboxes opened by someone other than their owner, inbox rules, "
        "forwarding and mailbox permissions, from the client's Microsoft 365 audit log. Only for clients that "
        "approved the audit log add-on."
    )
    permissions = ()  # not Graph: the add-on's own app, with ActivityFeed.Read on the Office 365 Management APIs
    addon = True

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        return addon.active(conn, tenant)

    def collect(self, ctx: RunContext) -> None:
        if not addon.active(ctx.conn, ctx.tenant):
            ctx.log("The audit log add-on isn't on for this client, so there's nothing to read")
            return
        with reading.only_one(ctx.conn, ctx.tenant["id"]):
            self._read(ctx)

    def _read(self, ctx: RunContext) -> None:
        conn, tenant = ctx.conn, ctx.tenant
        now = events.clock().replace(microsecond=0)
        try:
            subscriptions = ctx.feed.subscriptions()
            if not addon.check_running(conn, tenant, subscriptions).ok:
                off = addon.row_for(conn, tenant["id"])
                ctx.warn(off["stop_reason"] or "The audit log feed is off at Microsoft.")
                return
            row = addon.row_for(conn, tenant["id"])
            run = reading.Reading(
                conn, tenant, row, ctx.feed, now, enough=lambda batches: batches >= BATCH_BUDGET, note=ctx.log
            )
            covered = run.read()
        except feed.FeedError as exc:
            if not addon.removed(exc):
                raise
            addon.mark_removed(conn, tenant["id"])
            ctx.warn(addon.REMOVED)
            return
        end = int(now.timestamp())
        ctx.log(
            f"Read {plural(run.batches, 'batch', 'batches')} of audit records: kept {run.kept:,} ({run.new:,} new), "
            f"left out {run.dropped:,}" + (f"; {run.expired} had expired" if run.expired else "")
        )
        if run.alerts:
            ctx.log(f"{plural(run.alerts, 'thing')} worth an alert among the new records")

        since = max(int(run.started.timestamp()), end - FIGURE_DAYS * events.DAY)
        unread, lost = [], []
        for content_type, cov in covered.items():
            for lo, hi in cov.missing(since, end):
                gone = any(a <= lo and hi <= b for a, b in cov.lost)
                (lost if gone else unread).append((content_type, lo, hi))
        if unread:
            ctx.truncated = run.stopped_early
            ranges = ", ".join(f"{c} {_stamp(lo)} to {_stamp(hi)}" for c, lo, hi in unread[:3])
            ctx.warn(
                f"Audit records from {ranges} haven't been read yet"
                + (f" (more than {BATCH_BUDGET:,} batches in one run)" if run.stopped_early else "")
                + "; the next run carries on from there"
            )
        history = [cov.detailed_from for cov in covered.values() if cov.detailed_from is not None]
        ctx.objects(
            "audit_feed",
            [
                (
                    "feed",
                    {
                        "startedAt": row["started_at"],
                        "contentTypes": subscriptions,
                        "historyFrom": _stamp(max(history)) if history else None,
                        "lost": [[c, _stamp(lo), _stamp(hi)] for c, lo, hi in lost][:20],
                        "batches": run.batches,
                        "kept": run.kept,
                        "new": run.new,
                        "budgetHit": run.stopped_early,
                    },
                )
            ],
        )
        recent = list(events.activity_between(conn, tenant["id"], now - timedelta(days=FIGURE_DAYS), now))
        for key, value in operations.figures(recent).items():
            ctx.metric(f"audit_activity.{key}", value)
