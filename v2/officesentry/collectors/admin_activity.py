"""Admin activity: security-relevant changes from the Entra ID directory audit log.

Every directory audit event is kept in the activity history (``events.py``): each run reads only what is
new since the last one, from a stored cursor, and the first run reads back as far as Microsoft keeps the
log (30 days with Entra ID P1, otherwise 7). Through the day (``daytime.py``) it reads what came since the last read
and the snapshot is worked out again. The snapshot holds the last 30 days of the changes worth
knowing about (``adminactivity.ACTIVITIES``), for the federation check and the account page, and who did for
themselves what a setting can keep to admins (``adminactivity.self_service``); the Admin
activity report reads further back from the history itself.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .. import events, own_app
from ..adminactivity import ACTIVITIES, FREE_RETENTION_DAYS, WINDOW_DAYS, kind_of, normalise, self_service
from ..devices import parse_ts
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from ..times import ISO, from_unix
from .base import Collector, RunContext, register

OURS_BACK = timedelta(days=7)  # how far back to look for our own certificate changes: nothing older sends an alert
PAGE_BUDGET = 50  # pages read per run (about 50,000 events), newest first; the next run carries on from there


@register
class AdminActivity(Collector):
    key = "admin_activity"
    title = "Admin activity"
    description = (
        "Admin role, Conditional Access, app credential, consent, domain and account changes from "
        "the directory audit log, kept in the activity history (Microsoft keeps 30 days with Entra ID "
        "P1, otherwise 7)."
    )
    permissions = ("AuditLog.Read.All",)
    more_with = ("entra_p1",)

    def collect(self, ctx: RunContext) -> None:
        now = events.clock().replace(microsecond=0)
        start = now - timedelta(days=WINDOW_DAYS)
        since = start.strftime(ISO)
        p1 = ctx.capabilities.get("entra_p1")
        window = {
            "requested_days": WINDOW_DAYS,
            "since": since,
            "retention_days": None if p1 is None else (WINDOW_DAYS if p1 else FREE_RETENTION_DAYS),
        }
        try:
            got = events.ingest(
                ctx,
                events.AUDIT_LOG,
                FREE_RETENTION_DAYS if p1 is False else WINDOW_DAYS,
                PAGE_BUDGET,
                now=now,
                by_day=ctx.by_day,
            )
        except (LicenseRequired, PermissionMissing) as exc:
            why = (
                "the tenant's licence doesn't include it"
                if isinstance(exc, LicenseRequired)
                else "AuditLog.Read.All consent missing"
            )
            ctx.warn(f"The directory audit log wasn't readable ({why}): {exc.message}")
            ctx.objects("audit_window", [("window", {**window, "available": False, "reason": exc.message})])
            return

        # Without P1 Microsoft only has the last 7 days, so the rest of the 30 isn't missing, just not there.
        floor = now - timedelta(days=FREE_RETENTION_DAYS) if p1 is False else start
        coverage = events.so_far(ctx.conn, ctx.tenant["id"], events.AUDIT_LOG.source)
        missing = coverage.missing(int(floor.timestamp()), int(now.timestamp()))
        if missing and (got.coverage.gaps or not ctx.by_day):  # by day, what the night left is the night's to read
            ranges = ", ".join(f"{from_unix(lo)} to {from_unix(hi)}" for lo, hi in missing[:3])
            ctx.truncated = got.budget_hit
            ctx.warn(
                f"Directory audit events from {ranges} haven't been read yet"
                + (
                    f" (more than {PAGE_BUDGET * events.AUDIT_LOG.page_size:,} events in one run)"
                    if got.budget_hit
                    else " (Microsoft timed out)"
                )
                + "; the next run carries on from there"
            )
        ctx.log(f"Read {plural(got.read, 'directory audit event')} from Microsoft ({got.new:,} new)")

        stored = list(events.audits_between(ctx.conn, ctx.tenant["id"], start, now))
        times = sorted(e["activityDateTime"] for e in stored if isinstance(e.get("activityDateTime"), str))
        kept = [(e["id"], normalise(e)) for e in stored if e.get("id") and kind_of(e)]
        self._mark_our_certificates(ctx, [e for _, e in kept], now - OURS_BACK)
        history = coverage.detailed_from
        ctx.objects(
            "audit_window",
            [
                (
                    "window",
                    {
                        **window,
                        "available": True,
                        "capped": bool(missing),
                        "read": len(stored),
                        "kept": len(kept),
                        "oldest": times[0] if times else None,
                        "newest": times[-1] if times else None,
                        "historyFrom": from_unix(history) if history is not None else None,
                        # What this run looked for, so an update that lists more isn't taken for new changes.
                        "listed": sorted({name for _, name in ACTIVITIES}),
                        "selfService": True,
                    },
                )
            ],
        )
        ctx.objects("admin_event", kept)
        ctx.objects("self_service", self_service(stored))

        done = [e for _, e in kept if e["result"] == "success"]
        ctx.metric("admin_activity.events", len(kept))
        ctx.metric("admin_activity.role_changes", sum(e["kind"] in ("role_grant", "role_removal") for e in done))
        ctx.metric("admin_activity.ca_changes", sum(e["kind"] == "ca" for e in done))
        ctx.metric("admin_activity.app_credential_changes", sum(e["kind"] == "app_credential" for e in done))

    @staticmethod
    def _mark_our_certificates(ctx: RunContext, kept: list[dict], since: datetime) -> None:
        """Mark each change that only added a certificate Office Sentry itself signs in with to one of its own apps
        (``own_certificate``), so no alert is sent for replacing it. The log says which app and the new key's
        ID, so the app is read and its certificate compared with ours. A secret, someone else's certificate, or one
        that can't be read is never marked."""
        apps = {a.client_id.lower(): a for a in own_app.every_app(ctx.conn)}
        read: dict[str, dict[str, str | None]] = {}
        for e in kept:
            added, app_ids = e["keys_added"], e["app_ids"]
            at = parse_ts(e["time"])
            if e["result"] != "success" or not added or set(added.values()) != {"certificate"} or not at or at < since:
                continue
            if len(app_ids) != 1 or (app := apps.get(app_ids[0])) is None:
                continue
            if app.client_id not in read:
                try:
                    read[app.client_id] = _certificates(ctx, app.client_id)
                except GraphError as exc:
                    ctx.log(f"Couldn't tell whose certificate was added to Office Sentry's own app: {exc.message}")
                    read[app.client_id] = {}
            marks = [read[app.client_id].get(key.lower()) for key in added]
            if all(mark is not None and mark in app.certificates for mark in marks):
                e["own_certificate"] = True


def _certificates(ctx: RunContext, client_id: str) -> dict[str, str | None]:
    """The thumbprint of each certificate on an app registered in this client, by the key's ID, worked out from the
    certificate. Microsoft only gives certificates when one app is asked for by its object ID. Nothing here is kept."""
    found = ctx.graph.get("/applications", params={"$filter": f"appId eq '{client_id}'", "$select": "id,appId"})
    rows = [r for r in found.get("value") or [] if isinstance(r, dict)]
    here = next((r["id"] for r in rows if str(r.get("appId") or "").lower() == client_id.lower() and r.get("id")), None)
    if here is None:
        return {}
    app = ctx.graph.get(f"/applications/{here}", params={"$select": "id,appId,keyCredentials"})
    return {
        str(c.get("keyId") or "").lower(): own_app.certificate_thumbprint(c.get("key"))
        for c in app.get("keyCredentials") or []
        if isinstance(c, dict)
    }
