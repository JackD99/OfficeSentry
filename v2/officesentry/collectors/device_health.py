"""Laptop health: whether Microsoft Defender Antivirus is on, current and scanning on each Windows PC Intune manages,
what it found, and what Endpoint analytics says about each computer (Windows 11 readiness, start-up time, restarts
and crashes).

Everything here is v1.0 and needs Intune and DeviceManagementManagedDevices.Read.All, which the Devices collection
already uses. Antivirus state comes one computer at a time: Microsoft documents no list of it. The four parts are read
separately, so one that fails is stored as failed and the reports say so. A client that hasn't set Endpoint
analytics up gets empty lists, stored as ``empty``: no data, which isn't the same as no problems.
"""

from __future__ import annotations

from ..devices import is_server, is_windows
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..laptops import ANTIVIRUS, CHECKS, EMPTY, FAILED, PERFORMANCE, READ, READINESS, THREATS, UNLICENSED, happened
from ..text import plural
from .base import Collector, RunContext, register
from .devices import MANAGED_FIELDS

MANAGED = "/deviceManagement/managedDevices"
MALWARE = "/deviceManagement/windowsMalwareInformation"
STARTUP = "/deviceManagement/userExperienceAnalyticsDevicePerformance"
ANYWHERE = "/deviceManagement/userExperienceAnalyticsWorkFromAnywhereMetrics"
ALL_DEVICES = "allDevices"  # the metric the Intune portal reads, when Microsoft lists none
COMPUTER_LIMIT = 5000
THREAT_LIMIT = 500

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
        states[ANTIVIRUS], extra["unread"] = self._antivirus(ctx)
        states[THREATS] = self._threats(ctx)
        states[PERFORMANCE] = self._performance(ctx)
        states[READINESS] = self._readiness(ctx)
        self._status(ctx, states, **extra)

    @staticmethod
    def _status(ctx: RunContext, states: dict[str, str], **extra) -> None:
        ctx.objects("device_health_status", [("status", {**states, **extra})])

    @staticmethod
    def _list(
        ctx: RunContext, what: str, path: str, params: dict | None = None, failed: str = FAILED
    ) -> tuple[list[dict], str]:
        """A list and how reading it went. ``failed`` is ``EMPTY`` for one Microsoft may not have for this client."""
        try:
            items = ctx.paged(ctx.graph.get_all(path, params=params))
        except LicenseRequired as exc:
            ctx.log(f"The tenant's licences don't include {what} ({exc.message})")
            return [], UNLICENSED
        except GraphError as exc:
            if failed == EMPTY:
                ctx.log(f"Microsoft has no {what} for this tenant ({exc.message})")
            else:
                ctx.warn(f"Couldn't read {what}: {exc.message}")
            return [], failed
        return [i for i in items if _id(i)], READ

    def _antivirus(self, ctx: RunContext) -> tuple[str, int]:
        """Each Windows PC's antivirus state: the part's state, and how many couldn't be read."""
        found, state = self._list(ctx, "Intune's devices", MANAGED, {"$select": MANAGED_FIELDS})
        if state != READ:
            return state, 0
        pcs = [d["id"] for d in found if self._is_pc(d)]
        if len(pcs) > COMPUTER_LIMIT:
            ctx.warn(f"Read antivirus on the first {COMPUTER_LIMIT} of {plural(len(pcs), 'Windows PC')}")
        rows, unread, refusal = [], max(len(pcs) - COMPUTER_LIMIT, 0), None
        for pc in pcs[:COMPUTER_LIMIT]:
            try:
                body = ctx.graph.get(f"{MANAGED}/{pc}/windowsProtectionState")
            except ValueError:  # an empty answer: Intune has no state for it
                continue
            except GraphError as exc:
                if exc.status == 404:  # no state for it, or it left Intune since the list was read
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
            return (UNLICENSED if isinstance(refusal, LicenseRequired) else FAILED), 0
        if refusal is not None:
            ctx.warn(
                f"Couldn't read antivirus state for {unread} of {plural(len(pcs), 'Windows PC')}: {refusal.message}"
            )
        ctx.objects("antivirus_state", rows)
        return READ, unread

    @staticmethod
    def _is_pc(device: dict) -> bool:
        named = {"operatingSystem": device["operatingSystem"]} if isinstance(device.get("operatingSystem"), str) else {}
        return is_windows(named) and not is_server(named)

    def _threats(self, ctx: RunContext) -> str:
        """Every threat Defender found, once for each computer it was on."""
        threats, state = self._list(ctx, "the threats Defender found", MALWARE)
        if state != READ:
            return state
        if len(threats) > THREAT_LIMIT:
            ctx.warn(f"Read the first {THREAT_LIMIT} of {plural(len(threats), 'threat')} Defender found")
            threats = threats[:THREAT_LIMIT]
        rows: dict[str, dict] = {}
        for t in threats:
            on, state = self._list(ctx, "which computers a threat was on", f"{MALWARE}/{t['id']}/deviceMalwareStates")
            if state != READ:
                return FAILED  # part of a list of threats would read as all of it
            for d in on:
                rows[f"{t['id']}:{d['id']}"] = {
                    "threat": t.get("displayName"),
                    "category": t.get("category"),
                    "severity": t.get("severity"),
                    "deviceId": d["id"],
                    "name": d.get("deviceName"),
                    "state": d.get("threatState"),
                    "first": d.get("initialDetectionDateTime"),
                    "changed": d.get("lastStateChangeDateTime"),
                    "times": d.get("detectionCount"),
                }
        ctx.objects("device_threat", list(rows.items()))
        ctx.metric("laptops.open_threats", sum(happened(r)[1] for r in rows.values()))
        return READ

    def _performance(self, ctx: RunContext) -> str:
        found, state = self._list(ctx, "Endpoint analytics start-up performance", STARTUP)
        if state != READ:
            return state
        ctx.objects("device_performance", [(d["id"], _pick(d, PERFORMANCE_FIELDS)) for d in found])
        return READ if found else EMPTY

    def _readiness(self, ctx: RunContext) -> str:
        """Windows 11 readiness, from Endpoint analytics' "Work from anywhere" report."""
        what = "Endpoint analytics Windows 11 readiness"
        metrics, state = self._list(ctx, what, ANYWHERE)
        if state != READ:
            return state
        rows: dict[str, dict] = {}
        for metric in [m["id"] for m in metrics] or [ALL_DEVICES]:
            # With Endpoint analytics off there are no metrics, and asking for the usual one is refused.
            missing = FAILED if metrics else EMPTY
            found, state = self._list(ctx, what, f"{ANYWHERE}/{metric}/metricDevices", failed=missing)
            if state != READ:
                return state
            for d in found:
                rows[d["id"]] = {
                    "deviceId": d.get("deviceId"),
                    "name": d.get("deviceName"),
                    "eligibility": d.get("upgradeEligibility"),
                    "failed": [c for c in CHECKS if d.get(f"{c}CheckFailed") is True],
                }
        ctx.objects("windows_readiness", list(rows.items()))
        return READ if rows else EMPTY
