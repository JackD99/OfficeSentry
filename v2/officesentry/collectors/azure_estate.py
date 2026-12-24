"""What a client has in Azure: its subscriptions and what's in them, budgets, what Azure Advisor suggests, and its
servers with their updates and backups.

Only for clients Azure is switched on for (``azure.py``), read with ordinary GETs through ``arm.py`` and the Reader
role the client gave. Nothing inside a server, a disk, a database or a backup can be read with that role.

Money comes from budgets alone. Azure only says what was spent, service by service, to a POST, which Office Sentry
doesn't send; the older GET for it is one Microsoft is retiring. So a subscription with no budget has no figure, and
the report says so.

Whether updates are waiting comes from the last check each server made, one request a server, for the first
``SERVERS_READ`` servers."""

from __future__ import annotations

from .. import arm, azure
from .. import azure_facts as facts
from .azure_parts import Reading, inside, number, props, text, when
from .base import Collector, RunContext, register

RESOURCES_KEPT = 20_000
SERVERS_READ = 500
RETIREMENT = "serviceupgradeandretirement"
SOFT_DELETE_ON = {"on", "enabled", "alwayson"}


def _group(resource_id: str) -> str:
    found = arm.Resource.parse(resource_id)
    return found.group if found else ""


def _in(sub: str, resource_id) -> arm.Resource | None:
    """A resource listed for ``sub``, taken apart, or None when its ID isn't one or names another subscription: what's
    inside it is asked for by that ID, and only the client's own subscriptions are ever asked about."""
    found = arm.Resource.parse(resource_id)
    return found if found and found.subscription.lower() == sub else None


def _provider(sub: str, path: str) -> str:
    return f"/subscriptions/{sub}/providers/{path}"


@register
class AzureEstate(Collector):
    key = "azure_estate"
    title = "Azure"
    description = "What's in the client's Azure: subscriptions, budgets, savings, servers, their updates and backups."
    addon = True

    @classmethod
    def applies(cls, conn, tenant) -> bool:
        return azure.active(conn, tenant)

    def collect(self, ctx: RunContext) -> None:
        reading = Reading(ctx)
        subs = reading.subscriptions()
        resources = self._resources(ctx, reading, subs)
        self.groups = {r["group"].lower(): r["group"] for r in resources.values() if r["group"]}
        self._budgets(ctx, reading, subs)
        self._advice(ctx, reading, subs)
        servers = self._servers(ctx, reading, subs)
        self._backups(ctx, reading, subs)
        reading.finish()
        ctx.metric("azure.subscriptions", len(subs))
        states = reading.states()
        if states[facts.RESOURCES]["state"] == facts.READ:
            ctx.metric("azure.resources", len(resources))
        if states[facts.SERVERS]["state"] in (facts.READ, facts.UNUSED):
            ctx.metric("azure.servers", servers)

    @staticmethod
    def _resources(ctx: RunContext, reading: Reading, subs: list[str]) -> dict[str, dict]:
        rows: dict[str, dict] = {}
        for sub in subs:
            for r in reading.items(
                facts.RESOURCES, sub, f"/subscriptions/{sub}/resources", {"$expand": "createdTime,changedTime"}
            ):
                key = arm.key(r.get("id"))
                if not key:
                    continue
                rows[key] = {
                    "name": text(r.get("name")),
                    "type": text(r.get("type")),
                    "kind": text(r.get("kind")),
                    "size": text(inside(r, "sku").get("name")),
                    "location": text(r.get("location")),
                    "group": _group(r["id"]),
                    "subscription": sub,
                    "created": when(r.get("createdTime")),
                }
        if len(rows) > RESOURCES_KEPT:
            reading.truncated(facts.RESOURCES)
        ctx.objects("azure_resource", list(rows.items())[:RESOURCES_KEPT])
        return rows

    @staticmethod
    def _budgets(ctx: RunContext, reading: Reading, subs: list[str]) -> None:
        rows = {}
        for sub in subs:
            for b in reading.items(facts.BUDGETS, sub, _provider(sub, "Microsoft.Consumption/budgets")):
                p, key = props(b), arm.key(b.get("id"))
                if not key:
                    continue
                spent, forecast = inside(p, "currentSpend"), inside(p, "forecastSpend")
                rows[key] = {
                    "name": text(b.get("name")),
                    "subscription": sub,
                    "group": key.split("/resourcegroups/")[1].split("/")[0] if "/resourcegroups/" in key else "",
                    # A budget can watch one service or tag, and then its spending isn't the subscription's.
                    "filtered": bool(p.get("filter")),
                    "every": text(p.get("timeGrain")),
                    "amount": number(p.get("amount")),
                    "spent": number(spent.get("amount")),
                    "forecast": number(forecast.get("amount")),
                    "currency": text(spent.get("unit")) or text(forecast.get("unit")),
                    "ends": when(inside(p, "timePeriod").get("endDate")),
                }
        ctx.objects("azure_budget", list(rows.items()))

    @staticmethod
    def _advice(ctx: RunContext, reading: Reading, subs: list[str]) -> None:
        """Advisor's ways to spend less, and the services Microsoft is retiring. Its security advice is Defender for
        Cloud's, which the security data source reads."""
        rows = {}
        for sub in subs:
            for a in reading.items(facts.ADVICE, sub, _provider(sub, "Microsoft.Advisor/recommendations")):
                p, key = props(a), arm.key(a.get("id"))
                more, short = inside(p, "extendedProperties"), inside(p, "shortDescription")
                category = text(p.get("category"))
                sort = (text(more.get("recommendationControl")) or text(more.get("recommendationSubCategory"))).lower()
                retires = text(more.get("retirementDate"))
                retiring = bool(retires) or sort == RETIREMENT
                if not key or not (category.lower() == "cost" or retiring):
                    continue
                target = text(inside(p, "resourceMetadata").get("resourceId"))
                named = arm.Resource.parse(target)
                rows[key] = {
                    "what": "retiring" if retiring else "saving",
                    "impact": text(p.get("impact")),
                    "problem": text(short.get("problem")),
                    "solution": text(short.get("solution")),
                    "type": text(p.get("impactedField")),
                    "name": named.name if named else text(p.get("impactedValue")),
                    "resource": arm.key(target),
                    "group": named.group if named else "",
                    "subscription": sub,
                    # Microsoft writes money as text in a recommendation.
                    "savesYear": _amount(more.get("annualSavingsAmount")),
                    "savesMonth": _amount(more.get("savingsAmount")),
                    "currency": text(more.get("savingsCurrency")),
                    "term": text(more.get("term")),
                    "retires": retires[:10],
                    "service": text(more.get("retirementFeatureName")),
                    "dismissed": bool(p.get("suppressionIds")),
                }
        ctx.objects("azure_advice", list(rows.items()))

    def _servers(self, ctx: RunContext, reading: Reading, subs: list[str]) -> int:
        rows: dict[str, dict] = {}
        ids: list[tuple[str, str, arm.Resource]] = []
        for sub in subs:
            for vm in reading.items(facts.SERVERS, sub, _provider(sub, "Microsoft.Compute/virtualMachines")):
                p, key, named = props(vm), arm.key(vm.get("id")), _in(sub, vm.get("id"))
                if not key or named is None:
                    continue
                profile = inside(p, "osProfile")
                system = text(inside(p, "storageProfile", "osDisk").get("osType"))
                patching = (
                    inside(profile, "linuxConfiguration", "patchSettings")
                    if system.lower() == "linux"
                    else inside(profile, "windowsConfiguration", "patchSettings")
                )
                rows[key] = {
                    "name": text(vm.get("name")) or named.name,
                    # Azure gives servers' groups in capitals here, and as they were typed in the list of resources.
                    "group": self.groups.get(named.group.lower(), named.group),
                    "subscription": sub,
                    "location": text(vm.get("location")),
                    "size": text(inside(p, "hardwareProfile").get("vmSize")),
                    "system": system,
                    "scaleSet": arm.key(inside(p, "virtualMachineScaleSet").get("id")).rsplit("/", 1)[-1],
                    "created": when(p.get("timeCreated")),
                    "patchMode": text(patching.get("patchMode")),
                    "looked": False,
                }
                ids.append((sub, key, named))
        if not ids:
            reading.nothing(facts.UPDATES, facts.SERVERS)
        if len(ids) > SERVERS_READ:
            reading.truncated(facts.UPDATES)
        for sub, key, named in ids[:SERVERS_READ]:
            _look(reading, sub, rows[key], named)
        ctx.objects("azure_server", list(rows.items()))
        return len(rows)

    @staticmethod
    def _backups(ctx: RunContext, reading: Reading, subs: list[str]) -> None:
        vaults: dict[str, dict] = {}
        items: dict[str, dict] = {}
        for sub in subs:
            for kind, path, inner in (
                ("recovery", "Microsoft.RecoveryServices/vaults", "backupProtectedItems"),
                ("backup", "Microsoft.DataProtection/backupVaults", "backupInstances"),
            ):
                for v in reading.items(facts.VAULTS, sub, _provider(sub, path)):
                    key, named = arm.key(v.get("id")), _in(sub, v.get("id"))
                    if not key or named is None:
                        continue
                    vaults[key] = _vault(v, kind, sub, named)
                    # The path is made from Office Sentry's own name for the kind of vault: Azure's differs in case.
                    vault = arm.Resource(named.subscription, named.group, *path.split("/"), named.name)
                    before = len(items)
                    for i in reading.items(facts.BACKUPS, sub, vault.path(inner)):
                        read = _item(i, key) if kind == "recovery" else _instance(i, key)
                        if arm.key(i.get("id")) and read:
                            items[arm.key(i["id"])] = read
                    vaults[key]["items"] = len(items) - before
        if not vaults:
            reading.nothing(facts.BACKUPS, facts.VAULTS)
        ctx.objects("azure_vault", list(vaults.items()))
        ctx.objects("azure_backup", list(items.items()))


def _amount(value) -> float | None:
    try:
        return round(float(value), 2) if value not in (None, "") and not isinstance(value, bool) else None
    except (TypeError, ValueError):
        return None


def _look(reading: Reading, sub: str, row: dict, named: arm.Resource) -> None:
    """Whether a server is running, and what its last check for updates found."""
    vm = arm.Resource(named.subscription, named.group, "Microsoft.Compute", "virtualMachines", named.name)
    try:
        view = reading.ctx.arm.get(vm.path("instanceView"))
    except arm.ArmError as exc:
        reading.failed(facts.UPDATES, sub, exc)
        return
    reading.count(facts.UPDATES)
    found = inside(view, "patchStatus", "availablePatchSummary")
    installed = inside(view, "patchStatus", "lastPatchInstallationSummary")
    states = view.get("statuses")
    codes = [text(s.get("code")) for s in states if isinstance(s, dict)] if isinstance(states, list) else []
    row.update(
        looked=True,
        power=next((c.split("/", 1)[1] for c in codes if c.lower().startswith("powerstate/")), ""),
        systemName=" ".join(filter(None, (text(view.get("osName")), text(view.get("osVersion"))))),
        checkStatus=text(found.get("status")),
        checked=when(found.get("lastModifiedTime")) or when(found.get("startTime")),
        missingSecurity=number(found.get("criticalAndSecurityPatchCount")),
        missingOther=number(found.get("otherPatchCount")),
        restart=found.get("rebootPending") if isinstance(found.get("rebootPending"), bool) else None,
        installed=when(installed.get("lastModifiedTime")) or when(installed.get("startTime")),
        installStatus=text(installed.get("status")),
    )


def _vault(v: dict, kind: str, sub: str, named: arm.Resource) -> dict:
    security = inside(props(v), "securitySettings")
    soft = inside(security, "softDeleteSettings")
    state = text(soft.get("softDeleteState")) or text(soft.get("state"))
    days = number(soft.get("softDeleteRetentionPeriodInDays")) or number(soft.get("retentionDurationInDays"))
    return {
        "name": named.name,
        "kind": kind,
        "group": named.group,
        "subscription": sub,
        "location": text(v.get("location")),
        # None: Azure didn't say, which isn't the same as off.
        "softDelete": state.lower() in SOFT_DELETE_ON if state else None,
        "softDeleteFixed": state.lower() == "alwayson",
        "softDeleteDays": days,
        "immutable": text(inside(security, "immutabilitySettings").get("state")),
    }


def _item(i: dict, vault: str) -> dict:
    """Something a Recovery Services vault backs up: a server, a file share, or a database in a server."""
    p = props(i)
    return {
        "vault": vault,
        "name": text(p.get("friendlyName")) or text(i.get("name")),
        "what": text(p.get("workloadType")) or text(p.get("backupManagementType")),
        "source": arm.key(p.get("virtualMachineId")) or arm.key(p.get("sourceResourceId")),
        "state": text(p.get("protectionState")),
        "health": text(p.get("healthStatus")) or text(p.get("protectedItemHealthStatus")),
        "last": text(p.get("lastBackupStatus")),
        "lastAt": when(p.get("lastBackupTime")),
        "point": when(p.get("lastRecoveryPoint")),
        "policy": text(p.get("policyName")) or text(p.get("policyId")).rsplit("/", 1)[-1],
        "deleting": p.get("isScheduledForDeferredDelete") is True,
    }


def _instance(i: dict, vault: str) -> dict:
    """Something a Backup vault, the newer kind, backs up. Azure doesn't say here when the last backup was."""
    p = props(i)
    source = inside(p, "dataSourceInfo")
    return {
        "vault": vault,
        "name": text(p.get("friendlyName")) or text(source.get("resourceName")) or text(i.get("name")),
        "what": text(source.get("datasourceType")),
        "source": arm.key(source.get("resourceID")),
        "state": text(p.get("currentProtectionState")) or text(inside(p, "protectionStatus").get("status")),
        "health": "",
        "last": "",
        "lastAt": "",
        "point": "",
        "policy": text(inside(p, "policyInfo").get("policyId")).rsplit("/", 1)[-1],
        "deleting": text(p.get("currentProtectionState")).lower() == "softdeleted",
    }
