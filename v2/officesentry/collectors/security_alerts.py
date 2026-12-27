"""Security alerts: what Microsoft Defender has flagged in the tenant, and its incidents, which group related
alerts together.

Reads ``/security/alerts_v2`` and ``/security/incidents``, which need SecurityAlert.Read.All and
SecurityIncident.Read.All, added in Office Sentry 2.4 (``permission_batch``): until the client approves one, its
part is skipped and stored as waiting, so the run doesn't fail. A tenant that has approved the permission but
that Defender refuses (no product that reports to it) is stored as unavailable, not as a failure.

Asks for every value Microsoft has (``ALL_VALUES``): without that, an insider risk alert doesn't say it is one, and an
incident that waits for the client looks like no state at all.

Keeps what's still open, however old (Defender keeps alerts for 180 days), and what was resolved in the last
``defender.DAYS`` days. An alert's evidence is cut to the accounts and devices it names: nothing from an email, and
never a command line or a process. Nor are anyone's comments kept, or Microsoft's advice. For a client that has been
told, the files, links, addresses and apps Microsoft holds to blame are kept too, cut to the little ``alert_items.py``
says.

Through the day (``daytime.py``) it asks only for what Defender changed since the last read, and lays that over what
was held: an alert is changed or resolved, never taken away.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .. import alert_items
from ..defender import ALERTS, DAYS, INCIDENTS, OPEN_INCIDENT
from ..events import ALL_VALUES
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from ..times import ISO
from ..values import text_or_none
from .base import Collector, RunContext, register
from .connection import awaiting, granted

# Pages of Microsoft's own size (it documents none, and no $top maximum); newest first, so a cut keeps the newest.
MAX_PAGES = 200
NAMED = 10  # accounts, devices or attack methods kept per alert

USER_EVIDENCE = ("userEvidence", "mailboxEvidence")
DEVICE_EVIDENCE = ("deviceEvidence",)


def _kind(evidence: dict) -> str:
    return (evidence.get("@odata.type") or "").rsplit(".", 1)[-1]


def named(evidence: list | None) -> tuple[list[str], list[str]]:
    """The accounts and devices an alert's evidence names, without repeats."""
    users: dict[str, None] = {}
    devices: dict[str, None] = {}
    for e in evidence if isinstance(evidence, list) else []:
        if not isinstance(e, dict):
            continue
        kind = _kind(e)
        if kind in USER_EVIDENCE:
            account = e.get("userAccount") or {}
            local = "\\".join(
                x for x in (text_or_none(account.get("domainName")), text_or_none(account.get("accountName"))) if x
            )
            user = (
                text_or_none(account.get("userPrincipalName"))
                or text_or_none(e.get("primaryAddress"))
                or text_or_none(account.get("displayName"))
                or local
            )
            if user:
                users[user.lower() if "@" in user else user] = None
        elif kind in DEVICE_EVIDENCE:
            device = text_or_none(e.get("hostName")) or text_or_none(e.get("deviceDnsName"))
            if device:
                devices[device] = None
    return list(users)[:NAMED], list(devices)[:NAMED]


def _texts(value) -> list[str]:
    """The texts in a list, once each; none for anything else."""
    return list(dict.fromkeys(filter(None, map(text_or_none, value))))[:NAMED] if isinstance(value, list) else []


def _priority(value) -> int | None:
    """Defender's own order for incidents, from 0 to 100. It gives none to some clients, or while it works it out."""
    return value if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 100 else None


def alert(a: dict) -> dict:
    users, devices = named(a.get("evidence"))
    return {
        "title": text_or_none(a.get("title")),
        "severity": text_or_none(a.get("severity")),
        "status": text_or_none(a.get("status")),
        "classification": text_or_none(a.get("classification")),
        "determination": text_or_none(a.get("determination")),
        # Microsoft is replacing ``category`` with ``categories``.
        "category": text_or_none(a.get("category")) or next(iter(_texts(a.get("categories"))), None),
        "source": text_or_none(a.get("serviceSource")),
        "incident": text_or_none(a.get("incidentId")),
        "assignedTo": text_or_none(a.get("assignedTo")),
        "created": text_or_none(a.get("createdDateTime")),
        "updated": text_or_none(a.get("lastUpdateDateTime")),
        "resolved": text_or_none(a.get("resolvedDateTime")),
        "url": text_or_none(a.get("alertWebUrl")),
        "users": users,
        "devices": devices,
        # Since 2.28. An alert read before then has none of these until the next night.
        "investigation": text_or_none(a.get("investigationState")),
        "firstActivity": text_or_none(a.get("firstActivityDateTime")),
        "techniques": _texts(a.get("mitreTechniques")),
        "threat": text_or_none(a.get("threatDisplayName")),
        "family": text_or_none(a.get("threatFamilyName")),
        "actor": text_or_none(a.get("actorDisplayName")),
        "detector": text_or_none(a.get("detectionSource")),
    }


def incident(i: dict) -> dict:
    tags = i.get("customTags")
    return {
        "name": text_or_none(i.get("displayName")),
        "severity": text_or_none(i.get("severity")),
        "status": text_or_none(i.get("status")),
        "classification": text_or_none(i.get("classification")),
        "determination": text_or_none(i.get("determination")),
        "assignedTo": text_or_none(i.get("assignedTo")),
        "created": text_or_none(i.get("createdDateTime")),
        "updated": text_or_none(i.get("lastUpdateDateTime")),
        "url": text_or_none(i.get("incidentWebUrl")),
        "tags": [t for t in tags if isinstance(t, str)][:NAMED] if isinstance(tags, list) else [],
        "priority": _priority(i.get("priorityScore")),  # since 2.28
    }


@register
class SecurityAlerts(Collector):
    key = "security_alerts"
    title = "Security alerts"
    description = (
        f"Microsoft Defender's alerts and incidents: those still open, and those resolved in the last {DAYS} days."
    )
    permissions = (ALERTS, INCIDENTS)

    def collect(self, ctx: RunContext) -> None:
        since = (datetime.now(UTC) - timedelta(days=DAYS)).strftime(ISO)
        waiting = awaiting(ctx, ALERTS, INCIDENTS)
        if waiting:
            ctx.log(f"Waiting for the client to approve {', '.join(waiting)}; those Defender lists are skipped")
        parts = {"alerts": "waiting" if ALERTS in waiting else "read"}
        parts["incidents"] = "waiting" if INCIDENTS in waiting else "read"
        status: dict = {"days": DAYS, "since": since}

        told = ctx.keeps_extra(alert_items.TOLD)
        if parts["alerts"] == "read":
            found = self._read(ctx, parts, "alerts", ALERTS, "/security/alerts_v2", status)
            if found is not None:
                rows = ctx.held("security_alert") if ctx.by_day else []
                rows += [(a["id"], alert(a)) for a in found if isinstance(a, dict) and text_or_none(a.get("id"))]
                kept = [
                    (k, r) for k, r in dict(rows).items() if r["status"] != "resolved" or (r["updated"] or "") >= since
                ]
                ctx.objects("security_alert", kept)
                self._behind(ctx, told, found, {k for k, _ in kept}, status)
                live = [r for _, r in kept if r["status"] != "resolved"]
                ctx.metric("defender.alerts_open", len(live))
                ctx.metric("defender.alerts_open_high", sum(r["severity"] == "high" for r in live))
                ctx.log(f"{plural(len(live), 'open alert')}; read {plural(len(found), 'alert')}")
        if parts["incidents"] == "read":
            found = self._read(ctx, parts, "incidents", INCIDENTS, "/security/incidents", status)
            if found is not None:
                rows = ctx.held("security_incident") if ctx.by_day else []
                rows += [(str(i["id"]), incident(i)) for i in found if isinstance(i, dict) and i.get("id")]
                kept = [
                    (k, r)
                    for k, r in dict(rows).items()
                    if r["status"] in OPEN_INCIDENT or (r["status"] == "resolved" and (r["updated"] or "") >= since)
                ]
                ctx.objects("security_incident", kept)
                ctx.metric("defender.incidents_open", sum(r["status"] in OPEN_INCIDENT for _, r in kept))
        ctx.objects("security_alert_status", [("status", {**status, "parts": parts})])

    @staticmethod
    def _behind(ctx: RunContext, told: bool, found: list, kept: set[str], status: dict) -> None:
        """What was behind each alert that's kept, if the client has been told. A read by day only gets the alerts that
        changed, so it adds to what the night read and can't start it."""
        if not told:
            return
        held: list[tuple[str, dict]] = []
        if ctx.by_day:
            if not any(s.get("behind") for _, s in ctx.held("security_alert_status")):
                return
            held = ctx.held(alert_items.KIND)
        again = {a["id"]: a for a in found if isinstance(a, dict) and a.get("id") in kept}
        rows = [(k, r) for k, r in held if r["alert"] in kept and r["alert"] not in again]
        ctx.objects(alert_items.KIND, [*rows, *(row for a in again.values() for row in alert_items.behind(a))])
        status["behind"] = True

    @staticmethod
    def _read(
        ctx: RunContext,
        parts: dict,
        part: str,
        permission: str,
        path: str,
        status: dict,
    ) -> list[dict] | None:
        try:
            changed = {"$filter": f"lastUpdateDateTime ge {ctx.since.strftime(ISO)}"} if ctx.since else None
            result = ctx.graph.get_all(path, params=changed, headers=ALL_VALUES, max_pages=MAX_PAGES)
        except (LicenseRequired, PermissionMissing) as exc:
            if isinstance(exc, PermissionMissing) and not granted(ctx, permission):
                # A new permission (BATCH_OF), so a refusal before it's granted means not approved yet.
                parts[part] = "waiting"
                ctx.log(f"Defender {part} skipped: {permission} isn't approved yet ({exc.message})")
            else:
                # Granted, but Defender has nothing for this tenant: no product that reports to it.
                parts[part] = "unavailable"
                ctx.log(f"Defender {part} aren't available in this tenant: {exc.message}")
            return None
        except GraphError as exc:
            parts[part] = "failed"
            ctx.warn(f"Defender {part} weren't readable: {exc.message}")
            return None
        status[f"{part}_read"] = len(result.items)
        status[f"{part}_truncated"] = result.truncated
        return ctx.paged(result)
