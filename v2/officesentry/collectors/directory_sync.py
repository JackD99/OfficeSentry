"""Directory sync: whether accounts come from on-premises AD, when sync last ran, and the domains.

For each domain: how it signs in, and its password expiry policy. For a client that syncs: the accounts, groups and
contacts whose address clashes with another's.

Reads the organization's sync timestamps, the domain list and, by a filter, only the objects with a clash. The Entra
Connect feature settings (/directory/onPremisesSynchronization) need a
permission Office Sentry doesn't request, so they aren't read.
"""

from __future__ import annotations

from datetime import UTC, datetime

from ..graph import GraphError
from ..hybrid import CLASH, CLASHES_STATUS, hours_since
from .base import Collector, RunContext, register

ORG_FIELDS = "id,onPremisesSyncEnabled,onPremisesLastSyncDateTime"
DOMAIN_FIELDS = (
    "id,authenticationType,isVerified,isDefault,supportedServices,passwordValidityPeriodInDays,"
    "passwordNotificationWindowInDays"
)

# Sync clashes: Microsoft leaves out an address another object already has, and says so on the object. One small
# request for each kind of object, whatever the client's size.
CLASHED = "onPremisesProvisioningErrors/any(o:o/category eq 'PropertyConflict')"
CLASH_FIELDS = "id,displayName,mail,onPremisesProvisioningErrors"
CLASH_LISTS = (
    ("user", "/users", f"{CLASH_FIELDS},userPrincipalName"),
    ("group", "/groups", CLASH_FIELDS),
    ("contact", "/contacts", CLASH_FIELDS),
)
ERROR_FIELDS = ("propertyCausingError", "value", "occurredDateTime")


@register
class DirectorySync(Collector):
    key = "directory_sync"
    title = "Directory sync"
    description = (
        "Whether accounts are synced from on-premises Active Directory, when directory and password "
        "hash sync last ran, and how each domain signs in and how often its passwords expire. Where "
        "accounts are synced, also the addresses that clash with another account's, group's or contact's."
    )
    permissions = ("Organization.Read.All", "Directory.Read.All")

    def collect(self, ctx: RunContext) -> None:
        now = datetime.now(UTC)
        orgs = ctx.graph.get("/organization", params={"$select": ORG_FIELDS}).get("value", [])
        org = orgs[0] if orgs else {}
        raw = org.get("onPremisesSyncEnabled")
        status = {
            "onPremisesSyncEnabled": raw,  # None: never synced; False: sync was turned off after being used
            "enabled": raw is True,
            "lastSyncDateTime": org.get("onPremisesLastSyncDateTime"),
            "lastPasswordSyncDateTime": None,
            "passwordSyncChecked": False,
        }
        if status["enabled"]:
            self._password_sync(ctx, status)
        ctx.objects("sync_status", [("sync_status", status)])

        domains = ctx.paged(ctx.graph.get_all("/domains", params={"$select": DOMAIN_FIELDS}))
        ctx.objects("domain", [(d["id"], {k: d.get(k) for k in DOMAIN_FIELDS.split(",")[1:]}) for d in domains])

        ctx.metric("sync.enabled", int(status["enabled"]))
        ctx.metric("sync.federated_domains", sum(d.get("authenticationType") == "Federated" for d in domains))
        if status["enabled"]:
            last = hours_since(status["lastSyncDateTime"], now)
            if last is not None:
                ctx.metric("sync.hours_since_last_sync", round(last, 1))
            password = hours_since(status["lastPasswordSyncDateTime"], now)
            if password is not None:
                ctx.metric("sync.hours_since_password_sync", round(password, 1))
            self._clashes(ctx)

    @staticmethod
    def _password_sync(ctx: RunContext, status: dict) -> None:
        # onPremisesLastPasswordSyncDateTime is beta-only (v1.0 silently drops it from $select),
        # so this one call uses beta.
        try:
            orgs = ctx.graph.get(
                "/organization", version="beta", params={"$select": "id,onPremisesLastPasswordSyncDateTime"}
            ).get("value", [])
        except GraphError as exc:
            ctx.warn(f"The last password hash sync time wasn't readable: {exc.message}")
            return
        status["lastPasswordSyncDateTime"] = (orgs[0] if orgs else {}).get("onPremisesLastPasswordSyncDateTime")
        status["passwordSyncChecked"] = True

    @staticmethod
    def _clashes(ctx: RunContext) -> None:
        """Every address left out because something else has it. Extra to the rest: if Microsoft won't say, the run
        still succeeds and the report says they haven't been read."""
        rows = []
        for kind, path, fields in CLASH_LISTS:
            try:
                found = ctx.paged(
                    ctx.graph.get_all(path, params={"$filter": CLASHED, "$select": fields, "$top": "999"})
                )
            except GraphError as exc:
                ctx.log(f"Sync clashes weren't readable: {exc.message}", "warning")
                ctx.objects(CLASHES_STATUS, [("status", {"state": "failed"})])
                return
            for o in found:
                errors = [
                    {k: e.get(k) for k in ERROR_FIELDS}
                    for e in o.get("onPremisesProvisioningErrors") or []
                    if isinstance(e, dict) and e.get("value")
                ]
                if o.get("id") and errors:
                    kept = {k: o.get(k) for k in ("displayName", "userPrincipalName", "mail")}
                    rows.append((o["id"], {"type": kind, **kept, "errors": errors}))
        ctx.objects(CLASHES_STATUS, [("status", {"state": "read"})])
        ctx.objects(CLASH, rows)
        ctx.metric("sync.clashes", sum(len(r["errors"]) for _, r in rows))
