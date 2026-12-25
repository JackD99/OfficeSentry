"""The settings of Microsoft's Baseline Security Mode that nothing else here reads: what apps may add, old sign-ins to
SharePoint, who approves sensitive Intune actions, the notice people get when a device is enrolled, and whether a
device without a compliance policy counts as compliant.

The baseline itself is ``reports/schemes_microsoft_baseline.py``, which also reads what the other collectors store.
Every part is read on its own and says how it went (``STATES``), so that a setting that couldn't be read is shown as
not read. It uses permissions clients have already approved, and asks for none of its own.
"""

from __future__ import annotations

from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..text import plural
from ..values import text_or_none
from .base import Collector, RunContext, register
from .batch_reads import FAILED, READ, UNAVAILABLE, UNLICENSED, WAITING
from .connection import awaiting, granted

APPS, SHAREPOINT, APPROVALS, NOTICES, COMPLIANCE = "apps", "sharepoint", "approvals", "notices", "compliance"
STATES = (READ, WAITING, UNLICENSED, UNAVAILABLE, FAILED)
DEFAULT_APP_POLICY = "/policies/defaultAppManagementPolicy"
APP_POLICIES = "/policies/appManagementPolicies"
SHAREPOINT_SETTINGS = "/admin/sharepoint/settings"
APPROVAL_POLICIES = "/deviceManagement/operationApprovalPolicies"
ENROLMENT = "/deviceManagement/deviceEnrollmentConfigurations"
DEVICE_MANAGEMENT = "/deviceManagement"
NOTICE = "enrollmentNotificationsConfiguration"
NOTICE_TYPE = "#microsoft.graph.deviceEnrollmentNotificationConfiguration"
EVERYONE = "#microsoft.graph.allLicensedUsersAssignmentTarget"
LEFT_OUT = "#microsoft.graph.exclusionGroupAssignmentTarget"
# What an app may be stopped from adding: a secret Microsoft makes, one somebody types in, and a shared key.
ADDITIONS = ("passwordAddition", "customPasswordAddition", "symmetricKeyAddition")
GONE = (400, 404)  # Microsoft answers these where Intune or SharePoint isn't set up


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}


def _dicts(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _restriction(r: dict) -> dict:
    """One restriction: whether it's on, whether it's only for newer apps, and whether some people skip it."""
    return {
        "state": text_or_none(r.get("state")),
        "since": text_or_none(r.get("restrictForAppsCreatedAfterDateTime")),
        "exempt": bool(r.get("excludeActors")),
    }


def _side(value) -> dict:
    """What a policy says about apps or about service principals: each addition it restricts, and which apps may be
    open to other organisations."""
    side = _dict(value)
    found = {
        r["restrictionType"]: _restriction(r)
        for r in _dicts(side.get("passwordCredentials"))
        if r.get("restrictionType") in ADDITIONS
    }
    audiences = _dict(side.get("audiences")).get("azureAdMultipleOrgs")
    return {"additions": found, "multiTenant": _restriction(audiences) if isinstance(audiences, dict) else None}


def default_policy(p: dict) -> dict:
    return {
        "isEnabled": p.get("isEnabled") if isinstance(p.get("isEnabled"), bool) else None,
        "applications": _side(p.get("applicationRestrictions")),
        "servicePrincipals": _side(p.get("servicePrincipalRestrictions")),
    }


def notice(p: dict, assignments: list[dict]) -> dict:
    """A notice sent when a device is enrolled: for which devices, and whether everyone gets it."""
    targets = [_dict(a.get("target")) for a in assignments]
    kinds = [t.get("@odata.type") for t in targets]
    narrowed = any(t.get("deviceAndAppManagementAssignmentFilterType") in ("include", "exclude") for t in targets)
    return {
        "name": text_or_none(p.get("displayName")),
        "platform": text_or_none(p.get("platformType")),
        "assigned": any(k != LEFT_OUT for k in kinds),
        "everyone": EVERYONE in kinds and LEFT_OUT not in kinds and not narrowed,
    }


@register
class MicrosoftBaseline(Collector):
    key = "microsoft_baseline"
    title = "Microsoft's security baseline"
    description = (
        "Settings only Microsoft's security baseline asks about: what apps may add, old SharePoint sign-ins, "
        "Intune approvals, enrolment notices, and devices with no compliance policy."
    )
    permissions = (
        "Policy.Read.All",
        "SharePointTenantSettings.Read.All",
        "DeviceManagementRBAC.Read.All",
        "DeviceManagementServiceConfig.Read.All",
        "DeviceManagementConfiguration.Read.All",
    )
    more_with = ("intune", "sharepoint")

    def collect(self, ctx: RunContext) -> None:
        states = {
            part: self._read(ctx, part, capability, permission, what, read)
            for part, capability, permission, what, read in (
                (APPS, "", "Policy.Read.All", "App management policies", self._apps),
                (
                    SHAREPOINT,
                    "sharepoint",
                    "SharePointTenantSettings.Read.All",
                    "Old sign-ins to SharePoint",
                    self._sharepoint,
                ),
                (APPROVALS, "intune", "DeviceManagementRBAC.Read.All", "Intune approval policies", self._approvals),
                (NOTICES, "intune", "DeviceManagementServiceConfig.Read.All", "Enrolment notices", self._notices),
                (
                    COMPLIANCE,
                    "intune",
                    "DeviceManagementConfiguration.Read.All",
                    "Intune's compliance settings",
                    self._compliance,
                ),
            )
        }
        ctx.objects("baseline_status", [("status", states)])

    @staticmethod
    def _read(ctx: RunContext, part: str, capability: str, permission: str, what: str, read) -> str:
        if capability and ctx.capabilities.get(capability) is False:
            ctx.log(f"{what} skipped: the tenant's licences don't include it")
            return UNLICENSED
        if awaiting(ctx, permission):
            ctx.log(f"Waiting for the client to approve {permission}; {what} skipped")
            return WAITING
        try:
            read(ctx)
        except LicenseRequired as exc:
            ctx.log(f"{what} aren't available with the tenant's licences: {exc.message}")
            return UNLICENSED
        except PermissionMissing as exc:
            if granted(ctx, permission):  # approved, so Microsoft doesn't offer it here
                ctx.log(f"{what} aren't available for this tenant: {exc.message}")
                return UNAVAILABLE
            ctx.log(f"{what} skipped: {permission} isn't approved yet ({exc.message})")
            return WAITING
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"{what} aren't available for this tenant: {exc.message}")
                return UNAVAILABLE
            ctx.warn(f"{what} weren't readable: {exc.message}")
            return FAILED
        return READ

    @staticmethod
    def _apps(ctx: RunContext) -> None:
        default = ctx.graph.get(DEFAULT_APP_POLICY, version="beta")
        others = ctx.paged(ctx.graph.get_all(APP_POLICIES, version="beta"))
        rows = [
            (
                p["id"],
                {
                    "name": text_or_none(p.get("displayName")),
                    "isEnabled": p.get("isEnabled") is True,
                    # What it says of apps open to other organisations is one level down, unlike the default policy's.
                    **_side(
                        {
                            **_dict(_dict(p.get("restrictions")).get("applicationRestrictions")),
                            **_dict(p.get("restrictions")),
                        }
                    ),
                },
            )
            for p in _dicts(others)
            if text_or_none(p.get("id"))
        ]
        ctx.objects("app_management_policy", [("default", default_policy(default))])
        ctx.objects("app_management_exception", rows)

    @staticmethod
    def _sharepoint(ctx: RunContext) -> None:
        value = ctx.graph.get(SHAREPOINT_SETTINGS).get("isLegacyAuthProtocolsEnabled")
        ctx.objects("sharepoint_sign_in", [("sharepoint", {"legacy": value if isinstance(value, bool) else None})])

    @staticmethod
    def _approvals(ctx: RunContext) -> None:
        found = ctx.paged(ctx.graph.get_all(APPROVAL_POLICIES, version="beta"))
        rows = []
        for p in _dicts(found):
            if not text_or_none(p.get("id")):
                continue
            chosen = _dict(p.get("policySet"))
            rows.append(
                (
                    p["id"],
                    {
                        "name": text_or_none(p.get("displayName")),
                        "type": text_or_none(chosen.get("policyType")) or text_or_none(p.get("policyType")),
                        "platform": text_or_none(chosen.get("policyPlatform")) or text_or_none(p.get("policyPlatform")),
                        "approvers": len([g for g in p.get("approverGroupIds") or [] if isinstance(g, str)]),
                    },
                )
            )
        ctx.objects("intune_approval_policy", rows)

    @staticmethod
    def _notices(ctx: RunContext) -> None:
        found = _dicts(ctx.paged(ctx.graph.get_all(ENROLMENT, version="beta")))
        rows = []
        for p in found:
            ident = text_or_none(p.get("id"))
            if ident and (p.get("deviceEnrollmentConfigurationType") == NOTICE or p.get("@odata.type") == NOTICE_TYPE):
                given = ctx.paged(ctx.graph.get_all(f"{ENROLMENT}/{ident}/assignments", version="beta"))
                rows.append((ident, notice(p, _dicts(given))))
        ctx.objects("enrolment_notice", rows)
        ctx.log(f"{plural(len(rows), 'enrolment notice')} set up")

    @staticmethod
    def _compliance(ctx: RunContext) -> None:
        settings = _dict(ctx.graph.get(DEVICE_MANAGEMENT, params={"$select": "settings"}).get("settings"))
        value = settings.get("secureByDefault")
        ctx.objects("intune_settings", [("settings", {"secureByDefault": value if isinstance(value, bool) else None})])
