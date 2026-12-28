"""Apps Intune sends out: each app somebody added, who it's installed for, offered to or removed from, the settings
pushed into apps, and the phone apps each app protection policy covers.

Needs DeviceManagementApps.Read.All, added in Office Sentry 2.2: until the client approves it nothing is read and the
status says waiting. Microsoft no longer gives every app's assignments in one answer, so each assigned app is one
request, ``APP_LIMIT`` at most. An app whose assignments weren't read is stored without any, which isn't the same as
nobody.

An app's notes and the values of settings aren't kept: people put passwords in both. Whether an app installed on each
device isn't read: Microsoft only answers that through a kind of request Office Sentry doesn't make.
"""

from __future__ import annotations

import base64
import binascii
import json
from urllib.parse import quote

from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..intune_apps import APPS, COVERED, SETTINGS
from ..snapshot import TenantSnapshot
from ..text import plural
from ..values import trimmed_or_none
from .base import Collector, RunContext, register
from .connection import awaiting, granted
from .intune_policies import APP_PROTECTION, assignments, odata_type
from .intune_policies import APPS as PERMISSION

APPS_PATH = "/deviceAppManagement/mobileApps"
DEVICE_SETTINGS = "/deviceAppManagement/mobileAppConfigurations"  # pushed to devices Intune manages
APP_SETTINGS = "/deviceAppManagement/targetedManagedAppConfigurations"  # and into protected apps on any phone
APP_LIMIT = 500
POLICY_LIMIT = 200
GONE = (400, 404)  # Microsoft answers these where Intune isn't set up

VERSIONS = (
    "displayVersion",
    "versionNumber",
    "versionName",
    "productVersion",
    "identityVersion",
    "primaryBundleVersion",
)
IDENTIFIERS = ("bundleId", "packageId", "packageIdentifier", "primaryBundleId")


def _first(item: dict, fields: tuple[str, ...]) -> str | None:
    return next((found for f in fields if (found := trimmed_or_none(item.get(f)))), None)


def _count(value) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def is_builtin(item: dict) -> bool:
    """One of the hundred or so public apps Intune lists for every client so they can be protected, which nobody
    here added."""
    return item.get("appAvailability") == "global" and item.get("isAssigned") is not True


def app(item: dict) -> dict:
    out = {
        "name": trimmed_or_none(item.get("displayName")),
        "publisher": trimmed_or_none(item.get("publisher")),
        "type": odata_type(item),
        "version": _first(item, VERSIONS),
        "identifier": _first(item, IDENTIFIERS),
        "created": trimmed_or_none(item.get("createdDateTime")),
        "modified": trimmed_or_none(item.get("lastModifiedDateTime")),
        "assigned": item.get("isAssigned") if isinstance(item.get("isAssigned"), bool) else None,
        "ready": trimmed_or_none(item.get("publishingState")),
    }
    if (bought := _count(item.get("totalLicenseCount"))) is not None:
        used, account = _count(item.get("usedLicenseCount")), item.get("vppTokenOrganizationName")
        out["licences"] = {"bought": bought, "used": used, "account": trimmed_or_none(account)}
    return out


def given(rows: list[dict]) -> list[dict]:
    """Who an app goes to, and whether it's installed for them (required), offered, or removed (uninstall)."""
    out = []
    for a in rows:
        for one in assignments({"assignments": [a]}) or []:
            out.append({**one, "intent": a.get("intent")})
    return out


def setting_names(item: dict) -> list[str] | None:
    """What the settings pushed into an app are called, never what they're set to. None when they come as one file."""
    if isinstance(item.get("customSettings"), list):
        names = [s.get("name") for s in item["customSettings"] if isinstance(s, dict)]
    elif isinstance(item.get("settings"), list) and item["settings"]:
        names = [s.get("appConfigKey") for s in item["settings"] if isinstance(s, dict)]
    elif isinstance(item.get("payloadJson"), str):
        try:
            payload = json.loads(base64.b64decode(item["payloadJson"]))
        except (binascii.Error, ValueError):
            return None
        found = payload.get("managedProperty") if isinstance(payload, dict) else None
        names = [s.get("key") for s in found or [] if isinstance(s, dict)]
    else:
        return None
    return sorted({n for n in names if isinstance(n, str) and n})


def identifiers(rows: list[dict]) -> list[str]:
    """The store IDs of the phone apps a policy covers."""
    found = (r.get("mobileAppIdentifier") or {} for r in rows)
    return sorted({i for one in found if (i := _first(one, IDENTIFIERS))}, key=str.lower)


@register
class IntuneApps(Collector):
    key = "intune_apps"
    title = "Apps sent out by Intune"
    description = (
        "The apps added to Intune and who each is installed for, offered to or removed from, Apple licences bought and "
        "used, the names of settings pushed into apps, and the phone apps each app protection policy covers."
    )
    permissions = (PERMISSION,)
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        parts = {APPS: self._apps, SETTINGS: self._settings, COVERED: self._covered}
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; it sends out no apps")
            self._status(ctx, dict.fromkeys(parts, "unavailable"))
            return
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; the apps Intune sends out are skipped")
            self._status(ctx, dict.fromkeys(parts, "waiting"))
            return
        self._status(ctx, {part: self._read(ctx, part, read) for part, read in parts.items()})

    @staticmethod
    def _status(ctx: RunContext, states: dict[str, str]) -> None:
        ctx.objects("intune_app_status", [("status", states)])

    @staticmethod
    def _read(ctx: RunContext, what: str, read) -> str:
        what = what.capitalize()
        try:
            return read(ctx)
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

    @staticmethod
    def _under(ctx: RunContext, path: str, ident: str, part: str, name: str | None) -> list[dict] | None:
        """The list under one app or policy, or None when it couldn't be read."""
        try:
            return ctx.paged(ctx.graph.get_all(f"{path}/{quote(ident, safe='')}/{part}"))
        except GraphError as exc:
            ctx.log(f"Couldn't read the {part} of {name or ident}: {exc.message}", "warning")
            ctx.missed(f"Intune app's {part}", exc)
            return None

    def _apps(self, ctx: RunContext) -> str:
        found = ctx.paged(ctx.graph.get_all(APPS_PATH, version="beta"))  # v1.0 doesn't say which are assigned
        rows = [(a["id"], app(a)) for a in found if isinstance(a.get("id"), str) and not is_builtin(a)]
        asked = 0
        for ident, row in rows:
            if row["assigned"] is False:
                row["given"] = []
            elif asked < APP_LIMIT:
                asked += 1
                to = self._under(ctx, APPS_PATH, ident, "assignments", row["name"])
                if to is not None:
                    row["given"] = given(to)
        unread = sum("given" not in row for _, row in rows)
        if unread:
            ctx.log(f"Who gets it isn't known for {unread} of {plural(len(rows), 'app')} in Intune")
        ctx.objects("intune_app", rows)
        ctx.metric("intune.apps", len(rows))
        return "read"

    def _settings(self, ctx: RunContext) -> str:
        rows = []
        for path, on in ((DEVICE_SETTINGS, "devices"), (APP_SETTINGS, "apps")):
            for p in ctx.paged(ctx.graph.get_all(path, version="beta"))[:POLICY_LIMIT]:
                if not isinstance(p.get("id"), str):
                    continue
                row = {
                    "name": trimmed_or_none(p.get("displayName")),
                    "type": odata_type(p),
                    "on": on,
                    "created": trimmed_or_none(p.get("createdDateTime")),
                    "modified": trimmed_or_none(p.get("lastModifiedDateTime")),
                    "settings": setting_names(p),
                }
                if on == "devices":
                    row["apps"] = [a for a in p.get("targetedMobileApps") or [] if isinstance(a, str)]
                elif (apps := self._under(ctx, path, p["id"], "apps", row["name"])) is not None:
                    row["apps"] = identifiers(apps)
                if (to := self._under(ctx, path, p["id"], "assignments", row["name"])) is not None:
                    row["assignments"] = assignments({"assignments": to})
                rows.append((p["id"], row))
        ctx.objects("intune_app_setting", rows)
        return "read"

    def _covered(self, ctx: RunContext) -> str:
        """The apps of the protection policies Intune policies has just read."""
        policies = TenantSnapshot(ctx.conn, ctx.tenant).objects("intune_policies", "app_protection")
        if policies is None:
            return "failed"
        rows = []
        for p in policies[:POLICY_LIMIT]:
            path = APP_PROTECTION.get(p.get("platform"))
            apps = self._under(ctx, path, p["_id"], "apps", p.get("name")) if path else None
            if apps is not None:
                rows.append((p["_id"], {"apps": identifiers(apps)}))
        ctx.objects("intune_covered_apps", rows)
        return "read"
