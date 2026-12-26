"""Autopilot and enrolment: the computers registered with Windows Autopilot, the Intune policies that say which
platforms and whose devices may enrol, and the other enrolment settings in the same list (``SETTINGS``): how many
devices each person may enrol, what a new computer waits for, and Windows Hello.

Both need DeviceManagementServiceConfig.Read.All, added in Office Sentry 2.8 (``permission_batch``): until the client
approves it, nothing is read and the status says waiting, so the run doesn't fail. Each list is read on its own, so
one that fails doesn't lose the other. Product keys and hardware details Microsoft sends with a computer aren't kept.

The enrolment policies come from beta: v1.0 only has the older kind that covers every platform at once, without
Android work profiles, and leaves the settings out of a policy made for one platform. v1.0 is read when beta fails,
and the policies whose settings it left out are counted, so the report says so rather than guess.
"""

from __future__ import annotations

from urllib.parse import quote

from ..enrolment import AUTOPILOT, PERMISSION, RESTRICTIONS
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from ..values import trimmed_or_none
from .base import Collector, RunContext, register
from .connection import awaiting, granted
from .intune_policies import assignments

DEVICES_PATH = "/deviceManagement/windowsAutopilotDeviceIdentities"
POLICIES_PATH = "/deviceManagement/deviceEnrollmentConfigurations"
MAX_PAGES = 100
GONE = (400, 404)  # Microsoft answers these where Intune isn't set up

EVERY_PLATFORM = "#microsoft.graph.deviceEnrollmentPlatformRestrictionsConfiguration"
ONE_PLATFORM = "#microsoft.graph.deviceEnrollmentPlatformRestrictionConfiguration"
# The settings of a policy covering every platform -> the platform they're stored under. Microsoft has two for macOS.
RESTRICTED = {
    "windowsRestriction": "windows",
    "macRestriction": "mac",
    "macOSRestriction": "mac",
    "iosRestriction": "ios",
    "androidForWorkRestriction": "androidForWork",
    "androidRestriction": "android",
}
ONE_PLATFORM_KEYS = ("windows", "mac", "ios", "androidForWork", "android", "linux", "allPlatforms")


# The other settings in the list: Microsoft's type -> what it's stored as, and the fields kept.
SETTINGS = {
    "deviceEnrollmentLimitConfiguration": ("limit", ("limit",)),
    "windows10EnrollmentCompletionPageConfiguration": (
        "setup",
        (
            "showInstallationProgress",
            "installProgressTimeoutInMinutes",
            "allowDeviceUseOnInstallFailure",
            "allowDeviceResetOnInstallFailure",
            "trackInstallProgressForAutopilotOnly",
            "disableUserStatusTrackingAfterFirstUser",
        ),
    ),
    "deviceEnrollmentWindowsHelloForBusinessConfiguration": (
        "hello",
        (
            "state",
            "pinMinimumLength",
            "pinMaximumLength",
            "pinExpirationInDays",
            "securityDeviceRequired",
            "unlockWithBiometricsEnabled",
            "securityKeyForSignIn",
        ),
    ),
}


def _flag(value) -> bool | None:
    return value if isinstance(value, bool) else None


def device(d: dict) -> dict:
    return {
        "serial": trimmed_or_none(d.get("serialNumber")),
        "manufacturer": trimmed_or_none(d.get("manufacturer")),
        "model": trimmed_or_none(d.get("model")),
        "groupTag": trimmed_or_none(d.get("groupTag")),
        "purchaseOrder": trimmed_or_none(d.get("purchaseOrderIdentifier")),
        "state": trimmed_or_none(d.get("enrollmentState")),
        "lastContact": trimmed_or_none(d.get("lastContactedDateTime")),
        "user": trimmed_or_none(d.get("userPrincipalName")) or trimmed_or_none(d.get("addressableUserName")),
        "managedDeviceId": trimmed_or_none(d.get("managedDeviceId")),
    }


def _limits(restriction) -> dict | None:
    if not isinstance(restriction, dict):
        return None
    return {
        "blocked": _flag(restriction.get("platformBlocked")),
        "personalBlocked": _flag(restriction.get("personalDeviceEnrollmentBlocked")),
        "min": trimmed_or_none(restriction.get("osMinimumVersion")),
        "max": trimmed_or_none(restriction.get("osMaximumVersion")),
    }


def _kind(p: dict) -> str:
    """What sort of enrolment configuration this is. The list also has device limits, Windows Hello and the
    enrolment status page. v1.0 leaves the type off one it doesn't know, whose ID still ends with it."""
    kind, stated, ident = p.get("@odata.type"), p.get("deviceEnrollmentConfigurationType"), str(p.get("id") or "")
    if kind == EVERY_PLATFORM or stated in ("platformRestrictions", "defaultPlatformRestrictions"):
        return "every"
    if kind == ONE_PLATFORM or stated == "singlePlatformRestriction" or ident.endswith("_SinglePlatformRestriction"):
        return "one"
    return "other"


def setting(p: dict) -> dict | None:
    """One of the other enrolment settings as stored, or None for a kind no report shows."""
    found = SETTINGS.get(str(p.get("@odata.type") or "").rpartition(".")[2])
    if not found:
        return None
    kind, fields = found
    ident, priority = str(p.get("id") or ""), p.get("priority")
    apps = p.get("selectedMobileAppIds")
    return {
        "kind": kind,
        "name": trimmed_or_none(p.get("displayName")),
        "default": "_Default" in ident or priority == 0,
        "priority": priority if isinstance(priority, int) and not isinstance(priority, bool) else None,
        "modified": trimmed_or_none(p.get("lastModifiedDateTime")),
        "settings": {f: p[f] for f in fields if p.get(f) is not None},
        **({"apps": [a for a in apps if isinstance(a, str)]} if isinstance(apps, list) else {}),
    }


def _is_default(p: dict) -> bool:
    return (
        p.get("deviceEnrollmentConfigurationType") == "defaultPlatformRestrictions"
        or str(p.get("id") or "").endswith("_DefaultPlatformRestrictions")
        or (p.get("priority") == 0 and p.get("@odata.type") == EVERY_PLATFORM)
    )


def policy(p: dict) -> dict | None:
    """A platform restriction policy as stored, or None when Microsoft left its settings out."""
    platforms: dict[str, dict] = {}
    if _kind(p) == "every":
        for name, key in RESTRICTED.items():
            limits = _limits(p.get(name))
            if limits is not None:
                platforms.setdefault(key, limits)
    else:
        limits, key = _limits(p.get("platformRestriction")), p.get("platformType")
        if limits is not None and key in ONE_PLATFORM_KEYS:
            platforms[key] = limits
    if not platforms:
        return None
    priority = p.get("priority")
    return {
        "name": trimmed_or_none(p.get("displayName")),
        "default": _is_default(p),
        "priority": priority if isinstance(priority, int) and not isinstance(priority, bool) else None,
        "platforms": platforms,
    }


@register
class Autopilot(Collector):
    key = "autopilot"
    title = "Autopilot and enrolment"
    description = (
        "Computers registered with Windows Autopilot, which devices and how many Intune lets people enrol, what a new "
        "computer waits for while it sets itself up, and Windows Hello."
    )
    permissions = (PERMISSION,)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; no Autopilot or enrolment settings to read")
            self._status(ctx, dict.fromkeys((AUTOPILOT, RESTRICTIONS), "unavailable"))
            return
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; Autopilot and enrolment are skipped")
            self._status(ctx, dict.fromkeys((AUTOPILOT, RESTRICTIONS), "waiting"))
            return
        states, extra = {}, {}
        states[AUTOPILOT] = self._read(ctx, "Autopilot devices", lambda: self._devices(ctx))
        states[RESTRICTIONS] = self._read(
            ctx, "Enrolment restrictions", lambda: extra.update(unread=self._policies(ctx))
        )
        self._status(ctx, states, **extra)

    @staticmethod
    def _read(ctx: RunContext, what: str, read) -> str:
        try:
            read()
        except LicenseRequired as exc:
            ctx.log(f"{what} aren't available (Intune isn't set up): {exc.message}")
            return "unavailable"
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):  # approved, so the refusal is Intune's: it isn't set up
                ctx.log(f"{what} aren't available (Intune isn't set up): {exc.message}")
                return "unavailable"
            ctx.log(f"{what} skipped: {PERMISSION} isn't approved yet ({exc.message})")
            return "waiting"
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"{what} aren't available for this tenant: {exc.message}")
                return "unavailable"
            ctx.warn(f"{what} weren't readable: {exc.message}")
            return "failed"
        return "read"

    @staticmethod
    def _devices(ctx: RunContext) -> None:
        found = ctx.paged(ctx.graph.get_all(DEVICES_PATH, max_pages=MAX_PAGES))
        rows = [(d["id"], device(d)) for d in found if isinstance(d, dict) and isinstance(d.get("id"), str)]
        ctx.objects("autopilot_device", rows)
        ctx.metric("autopilot.devices", len(rows))
        ctx.log(f"{plural(len(rows), 'computer')} registered with Autopilot")

    def _policies(self, ctx: RunContext) -> int:
        """Store the platform restriction policies; how many Microsoft gave without their settings."""
        try:
            found = ctx.paged(ctx.graph.get_all(POLICIES_PATH, version="beta"))
        except (LicenseRequired, PermissionMissing):
            raise
        except GraphError as exc:
            ctx.log(f"Reading enrolment restrictions from v1.0 instead of beta: {exc.message}")
            found = ctx.paged(ctx.graph.get_all(POLICIES_PATH))
        self._settings(ctx, found)
        rows, unread = [], 0
        for p in found:
            if not isinstance(p, dict) or not isinstance(p.get("id"), str) or _kind(p) == "other":
                continue
            kept = policy(p)
            if kept is None:
                unread += 1
            else:
                rows.append((p["id"], kept))
        ctx.objects("enrolment_policy", rows)
        return unread

    @staticmethod
    def _settings(ctx: RunContext, found: list[dict]) -> None:
        """Store the other enrolment settings, each with who gets it. The default one is everybody's, and isn't
        assigned to anyone; one whose assignments weren't read has none stored."""
        rows = []
        for p in found:
            if not isinstance(p, dict) or not isinstance(p.get("id"), str) or (kept := setting(p)) is None:
                continue
            if not kept["default"]:
                try:
                    given = ctx.paged(
                        ctx.graph.get_all(f"{POLICIES_PATH}/{quote(p['id'], safe='')}/assignments", version="beta")
                    )
                except GraphError as exc:
                    ctx.log(f"Couldn't read who gets {kept['name']}: {exc.message}", "warning")
                    ctx.missed("enrolment setting's groups", exc)
                else:
                    kept["assignments"] = assignments({"assignments": given})
            rows.append((p["id"], kept))
        ctx.objects("enrolment_setting", rows)

    @staticmethod
    def _status(ctx: RunContext, states: dict, **extra) -> None:
        ctx.objects("autopilot_status", [("status", {**states, **extra})])
