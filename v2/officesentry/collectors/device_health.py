"""Laptop health: whether Microsoft Defender Antivirus is on, current and scanning on each Windows PC Intune manages,
what it found, and what Endpoint analytics says about each computer (Windows 11 readiness, start-up time, restarts
and crashes).

Everything here needs Intune and DeviceManagementManagedDevices.Read.All, which the Devices collection already uses.
Antivirus state and threats come one computer at a time: Microsoft documents a list of threats with the computers each
was on (``windowsMalwareInformation/{id}/deviceMalwareStates``), but Intune refuses it. It refuses the documented list
of "Work from anywhere" metrics too, so Windows 11 readiness is asked for by the one metric's name, in beta. Where one
version refuses an address the other is tried, and if both do, the part is stored as ``not offered`` and logged, not
warned about, since nobody can fix it.

The four parts are read separately, so one that fails is stored as failed and the reports say so. A client that hasn't
set Endpoint analytics up gets empty lists, stored as ``empty``: no data, which isn't the same as no problems.
"""

from __future__ import annotations

from ..devices import is_server, is_windows
from ..graph import GraphError, LicenseRequired, NotOffered, PermissionMissing, unanswered
from ..laptops import (
    ANTIVIRUS,
    CHECKS,
    EMPTY,
    FAILED,
    NOT_OFFERED,
    PARTIAL,
    PERFORMANCE,
    READ,
    READINESS,
    THREATS,
    UNLICENSED,
    happened,
)
from ..text import plural
from .base import Collector, RunContext, register
from .devices import MANAGED_FIELDS

MANAGED = "/deviceManagement/managedDevices"
STARTUP = "/deviceManagement/userExperienceAnalyticsDevicePerformance"
# "allDevices" is the metric's name: Intune answers for it, but not for the list of metrics.
READY = "/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics/allDevices/metricDevices"
FOUND = "detectedMalwareState"  # on a computer's windowsProtectionState
COMPUTER_LIMIT = 5000

STATE_FIELDS = {  # stored name: Microsoft's
    "enabled": "malwareProtectionEnabled",
    "realTime": "realTimeProtectionEnabled",
    "signaturesOverdue": "signatureUpdateOverdue",
    "quickScanOverdue": "quickScanOverdue",
    "fullScanOverdue": "fullScanOverdue",
    "tamper": "tamperProtectionEnabled",
    "deviceState": "deviceState",
    "productStatus": "productStatus",
    "lastQuickScan": "lastQuickScanDateTime",
    "lastFullScan": "lastFullScanDateTime",
    "lastReported": "lastReportedDateTime",
    "engine": "engineVersion",
    "app": "antiMalwareVersion",
    "signatureVersion": "signatureVersion",
}
PERFORMANCE_FIELDS = {
    "name": "deviceName",
    "disk": "diskType",
    "bootMs": "coreBootTimeInMs",
    "loginMs": "coreLoginTimeInMs",
    "blueScreens": "blueScreenCount",
    "restarts": "restartCount",
    "health": "healthStatus",
}


def _id(item) -> str | None:
    value = item.get("id") if isinstance(item, dict) else None
    return value if isinstance(value, str) and value else None


def _pick(item: dict, fields: dict[str, str]) -> dict:
    return {ours: item.get(theirs) for ours, theirs in fields.items()}


@register
class DeviceHealth(Collector):
    key = "device_health"
    title = "Laptop health"
    description = (
        "Whether Microsoft Defender Antivirus is on, up to date and scanning on each Windows PC, the threats it found, "
        "and Endpoint analytics: Windows 11 readiness, start-up time, restarts and crashes."
    )
    permissions = ("DeviceManagementManagedDevices.Read.All",)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; laptop health isn't available")
            self._status(ctx, dict.fromkeys((ANTIVIRUS, THREATS, PERFORMANCE, READINESS), UNLICENSED))
            return
        states, extra = {}, {}
        pcs, listed = self._pcs(ctx)
        if listed == READ:
            states[ANTIVIRUS], extra["unread"], silent = self._antivirus(ctx, pcs)
            states[THREATS], extra["threatsUnread"] = self._threats(ctx, [d for d in pcs if d["id"] not in silent])
        else:
            states[ANTIVIRUS] = states[THREATS] = listed
        states[PERFORMANCE] = self._performance(ctx)
        states[READINESS] = self._readiness(ctx, states[PERFORMANCE])
        self._status(ctx, states, **extra)

    @staticmethod
    def _status(ctx: RunContext, states: dict[str, str], **extra) -> None:
        ctx.objects("device_health_status", [("status", {**states, **extra})])

    @staticmethod
    def _list(ctx: RunContext, what: str, path: str, params: dict | None = None) -> tuple[list[dict], str]:
        """A list and how reading it went."""
        try:
            items = ctx.paged(ctx.graph.get_all(path, params=params))
        except LicenseRequired as exc:
            ctx.log(f"The tenant's licences don't include {what} ({exc.message})")
            return [], UNLICENSED
        except GraphError as exc:
            ctx.warn(f"Couldn't read {what}: {exc.message}")
            return [], FAILED
        return [i for i in items if _id(i)], READ

    def _pcs(self, ctx: RunContext) -> tuple[list[dict], str]:
        """The Windows PCs Intune manages, and how reading them went."""
        found, state = self._list(ctx, "Intune's devices", MANAGED, {"$select": MANAGED_FIELDS})
        return [d for d in found if self._is_pc(d)], state

    def _antivirus(self, ctx: RunContext, computers: list[dict]) -> tuple[str, int, set[str]]:
        """Each Windows PC's antivirus state: the part's state, how many couldn't be read, and the ones Intune has no
        state for."""
        pcs, silent = [d["id"] for d in computers], set()
        if len(pcs) > COMPUTER_LIMIT:
            ctx.warn(f"Read antivirus on the first {COMPUTER_LIMIT} of {plural(len(pcs), 'Windows PC')}")
        rows, unread, refusal = [], max(len(pcs) - COMPUTER_LIMIT, 0), None
        for pc in pcs[:COMPUTER_LIMIT]:
            try:
                body = ctx.graph.get(f"{MANAGED}/{pc}/windowsProtectionState")
            except ValueError:  # an empty answer: Intune has no state for it
                silent.add(pc)
                continue
            except GraphError as exc:
                if exc.status == 404:  # no state for it, or it left Intune since the list was read
                    silent.add(pc)
                    continue
                unread, refusal = unread + 1, exc
                if isinstance(exc, PermissionMissing | LicenseRequired):
                    break  # the same answer for every one
                continue
            # Microsoft's page shows the state inside "value"; a single object usually comes without it.
            body = body.get("value") if isinstance(body.get("value"), dict) else body
            row = _pick(body, STATE_FIELDS)
            if any(v is not None for v in row.values()):
                rows.append((pc, row))
        if refusal is not None and not rows:
            ctx.warn(f"Couldn't read antivirus state: {refusal.message}")
            return (UNLICENSED if isinstance(refusal, LicenseRequired) else FAILED), 0, silent
        if refusal is not None:
            ctx.warn(
                f"Couldn't read antivirus state for {unread} of {plural(len(pcs), 'Windows PC')}: {refusal.message}"
            )
        ctx.objects("antivirus_state", rows)
        return READ, unread, silent

    @staticmethod
    def _is_pc(device: dict) -> bool:
        named = {"operatingSystem": device["operatingSystem"]} if isinstance(device.get("operatingSystem"), str) else {}
        return is_windows(named) and not is_server(named)

    def _threats(self, ctx: RunContext, pcs: list[dict]) -> tuple[str, int]:
        """What Defender found on each Windows PC: the part's state, and how many PCs it couldn't be read for. The
        ones over the limit count as unread, and so does one Microsoft has no answer for, since that isn't "none"."""
        rows: dict[str, dict] = {}
        versions, unread, refusal, answered = ["v1.0", "beta"], max(len(pcs) - COMPUTER_LIMIT, 0), None, 0
        asked = pcs[:COMPUTER_LIMIT]
        for n, pc in enumerate(asked):
            try:
                found = self._first_offered(ctx, f"{MANAGED}/{pc['id']}/windowsProtectionState/{FOUND}", versions)
            except ValueError:  # an empty answer
                unread += 1
                continue
            except GraphError as exc:
                if exc.status == 404:
                    unread += 1
                    continue
                refusal = exc
                if isinstance(exc, PermissionMissing | LicenseRequired | NotOffered):
                    unread += len(asked) - n
                    break  # the same answer for every one
                unread += 1
                continue
            answered += 1
            for t in found:
                if not (key := _id(t)):
                    continue
                rows[f"{key}:{pc['id']}"] = {
                    "threat": t.get("displayName"),
                    "category": t.get("category"),
                    "severity": t.get("severity"),
                    "deviceId": pc["id"],
                    "name": pc.get("deviceName"),
                    "state": t.get("threatState"),
                    "first": t.get("initialDetectionDateTime"),
                    "changed": t.get("lastStateChangeDateTime"),
                    "times": t.get("detectionCount"),
                }
        what = "the threats Defender found"
        if isinstance(refusal, NotOffered):
            ctx.log(f"Microsoft doesn't offer {what} for this tenant ({refusal.message})")
        elif isinstance(refusal, LicenseRequired):
            ctx.log(f"The tenant's licences don't include {what} ({refusal.message})")
        elif refusal is not None:
            ctx.warn(f"Couldn't read {what} on {unread} of {plural(len(pcs), 'Windows PC')}: {refusal.message}")
        if pcs and not answered:
            if isinstance(refusal, NotOffered):
                return NOT_OFFERED, 0
            return (UNLICENSED if isinstance(refusal, LicenseRequired) else FAILED), 0
        ctx.objects("device_threat", list(rows.items()))
        if unread:
            ctx.log(f"What Defender found isn't known for {unread} of {plural(len(pcs), 'Windows PC')}")
            return PARTIAL, unread
        ctx.metric("laptops.open_threats", sum(happened(r)[1] for r in rows.values()))
        return READ, 0

    @staticmethod
    def _first_offered(ctx: RunContext, path: str, versions: list[str]) -> list[dict]:
        """The list at ``path`` from the first of ``versions`` that has the address. One that hasn't is dropped from
        ``versions``, so it isn't asked again for the next computer."""
        while True:
            try:
                return ctx.paged(ctx.graph.get_all(path, version=versions[0]))
            except NotOffered:
                if len(versions) == 1:
                    raise
                versions.pop(0)

    def _performance(self, ctx: RunContext) -> str:
        found, state = self._list(ctx, "Endpoint analytics start-up performance", STARTUP)
        if state != READ:
            return state
        ctx.objects("device_performance", [(d["id"], _pick(d, PERFORMANCE_FIELDS)) for d in found])
        return READ if found else EMPTY

    def _readiness(self, ctx: RunContext, performance: str) -> str:
        """Windows 11 readiness, from Endpoint analytics' "Work from anywhere" report."""
        what = "Endpoint analytics Windows 11 readiness"
        try:
            found = [d for d in self._first_offered(ctx, READY, ["beta", "v1.0"]) if _id(d)]
        except LicenseRequired as exc:
            ctx.log(f"The tenant's licences don't include {what} ({exc.message})")
            return UNLICENSED
        except NotOffered as exc:
            ctx.log(f"Microsoft doesn't offer {what} for this tenant ({exc.message})")
            return NOT_OFFERED
        except GraphError as exc:
            refused = not isinstance(exc, PermissionMissing) and not unanswered(exc)
            if refused and performance == EMPTY:  # Endpoint analytics is off, so there's no such metric to ask for
                ctx.log(f"Microsoft has no {what} for this tenant ({exc.message})")
                return EMPTY
            ctx.warn(f"Couldn't read {what}: {exc.message}")
            return FAILED
        ctx.objects(
            "windows_readiness",
            [
                (
                    d["id"],  # Intune's device ID; Microsoft leaves deviceId empty
                    {
                        "deviceId": d.get("deviceId"),
                        "name": d.get("deviceName"),
                        "eligibility": d.get("upgradeEligibility"),
                        "failed": [c for c in CHECKS if d.get(f"{c}CheckFailed") is True],
                    },
                )
                for d in {d["id"]: d for d in found}.values()
            ],
        )
        return READ if found else EMPTY
