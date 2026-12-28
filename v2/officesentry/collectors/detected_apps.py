"""Installed apps: every app version Intune has found on the tenant's managed devices.

Reads ``/deviceManagement/detectedApps`` (needs Intune and DeviceManagementManagedDevices.Read.All, which
the devices collector already uses). Each row is one version of one app with how many devices have it. Which
devices would be a request per row, so Office Sentry only asks for AI tools (``ai_tools``), the most installed first
and ``AI_ROWS`` at most. Only devices the company owns are kept by name. Personal ones, and any whose owner isn't known,
are only counted.
"""

from __future__ import annotations

from collections import defaultdict
from urllib.parse import quote

from ..ai_tools import on_device
from ..devices import is_company, is_personal
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..installed_apps import remote_tool
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import as_text
from .base import Collector, RunContext, register

MAX_PAGES = 200
AI_ROWS = 100
DEVICE_FIELDS = "id,deviceName,userPrincipalName,managedDeviceOwnerType"


def _owned(device: dict, listed: dict | None) -> bool:
    """Whether a device is the company's. The nightly list of devices says so where this answer doesn't know, and one
    that either calls personal is."""
    if any(is_personal(d) for d in (device, listed) if d):
        return False
    if as_text(device.get("managedDeviceOwnerType")).lower() in ("", "unknown"):
        return listed is not None and is_company(listed)
    return is_company(device)


def _text(value) -> str | None:
    return value.strip() if isinstance(value, str) and value.strip() else None


def detected(app: dict) -> dict:
    count = app.get("deviceCount")
    size = app.get("sizeInByte")
    return {
        "name": _text(app.get("displayName")),
        "version": _text(app.get("version")),
        "publisher": _text(app.get("publisher")),
        "platform": _text(app.get("platform")),
        "devices": count if isinstance(count, int) and not isinstance(count, bool) else None,
        "size": size if isinstance(size, int) and not isinstance(size, bool) else None,
    }


@register
class DetectedApps(Collector):
    key = "detected_apps"
    title = "Installed apps"
    description = (
        "Every app and version Intune has found on managed devices, with how many devices have each, and which company "
        "devices have an AI tool."
    )
    permissions = ("DeviceManagementManagedDevices.Read.All",)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; no installed apps to read")
            ctx.objects("detected_app_status", [("status", {"state": "unavailable"})])
            return
        try:
            result = ctx.graph.get_all("/deviceManagement/detectedApps", max_pages=MAX_PAGES)
        except (LicenseRequired, PermissionMissing) as exc:
            ctx.log(f"Installed apps aren't available (Intune isn't set up): {exc.message}")
            ctx.objects("detected_app_status", [("status", {"state": "unavailable"})])
            return
        except GraphError as exc:
            ctx.warn(f"Installed apps weren't readable: {exc.message}")
            ctx.objects("detected_app_status", [("status", {"state": "failed"})])
            return
        apps = [
            (a["id"], detected(a)) for a in ctx.paged(result) if isinstance(a, dict) and isinstance(a.get("id"), str)
        ]
        apps = [(i, a) for i, a in apps if a["name"]]
        ctx.objects("detected_app", apps)
        unread = self._ai_devices(ctx, apps)
        ctx.objects(
            "detected_app_status",
            [("status", {"state": "read", "truncated": result.truncated, "aiUnread": unread})],
        )
        ctx.metric("apps.detected", len({(a["name"].lower(), a["platform"]) for _, a in apps}))
        ctx.metric("apps.remote_access", len({remote_tool(a["name"]) for _, a in apps} - {None}))

    @staticmethod
    def _ai_devices(ctx: RunContext, apps: list[tuple[str, dict]]) -> int:
        """Which devices have each version of an AI tool, and how many versions that isn't known for."""
        found = sorted(
            ((i, a) for i, a in apps if on_device(a["name"], a["publisher"])), key=lambda r: -(r[1]["devices"] or 0)
        )
        rows, counted = [], defaultdict(set)
        managed = TenantSnapshot(ctx.conn, ctx.tenant).objects("devices", "managed_device") if found else None
        listed = {d["_id"]: d for d in managed or []}
        for i, a in found[:AI_ROWS]:
            try:
                devices = ctx.paged(
                    ctx.graph.get_all(
                        f"/deviceManagement/detectedApps/{quote(i, safe='')}/managedDevices",
                        params={"$select": DEVICE_FIELDS},
                    )
                )
            except GraphError as exc:
                ctx.log(f"Couldn't read which devices have {a['name']}: {exc.message}", "warning")
                ctx.missed("AI tool's devices", exc)
                continue
            devices = [d for d in devices if isinstance(d, dict) and _text(d.get("id"))]
            company = {d["id"] for d in devices if _owned(d, listed.get(d["id"]))}
            on = [
                {"id": d["id"], "name": _text(d.get("deviceName")), "user": _text(d.get("userPrincipalName"))}
                for d in devices
                if d["id"] in company
            ]
            # One with two versions of the tool is counted under the first of them only.
            others = {d["id"] for d in devices} - company - counted[on_device(a["name"], a["publisher"])]
            counted[on_device(a["name"], a["publisher"])] |= others
            rows.append((i, {"on": sorted(on, key=lambda d: d["id"]), "others": len(others)}))
        ctx.objects("ai_tool_devices", rows)
        if found:
            ctx.log(f"{plural(len({on_device(a['name'], a['publisher']) for _, a in found}), 'AI tool')} on devices")
        return len(found) - len(rows)
