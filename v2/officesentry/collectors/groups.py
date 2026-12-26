"""Groups and Teams: every group, the owners and guests of each team and Microsoft 365 group, who can create
them and whether unused ones expire."""

from __future__ import annotations

from .. import service_plans
from ..devices import parse_day
from ..graph import GraphError, PermissionMissing
from ..outsiders import from_outside, is_outside_member, marked_guests
from .base import Collector, RunContext, register

GROUP_FIELDS = (
    "id,displayName,description,groupTypes,mailEnabled,securityEnabled,visibility,resourceProvisioningOptions,"
    "createdDateTime,mail,membershipRule,onPremisesSyncEnabled,expirationDateTime,assignedLicenses"
)
OWNER_FIELDS = "id,displayName,userPrincipalName,accountEnabled,userType"
MEMBER_FIELDS = "id,userType,accountEnabled,userPrincipalName,mail,externalUserState"
GROUP_LIMIT = 1000  # Microsoft 365 groups whose owners and members are read (two or more calls each)
MEMBER_PAGES = 100  # 999 members a page
OWNERS_KEPT = 20  # owner names stored per group; the counts are always complete
GUESTS_KEPT = 50  # guest addresses stored per group
ACTIVITY_DAYS = 90
ACTIVITY = f"/reports/getOffice365GroupsActivityDetail(period='D{ACTIVITY_DAYS}')"
JSON = {"$format": "application/json"}
MEMBER_IDS_KEPT = 5000  # member object IDs stored per group, for each person's page

# Microsoft's defaults when the tenant has never saved a Group.Unified setting.
DEFAULT_SETTINGS = {
    "EnableGroupCreation": True,
    "GroupCreationAllowedGroupId": "",
    "AllowGuestsToAccessGroups": True,
    "AllowToAddGuests": True,
    "UsageGuidelinesUrl": "",
}


def group_kind(group: dict) -> str:
    if "Unified" in (group.get("groupTypes") or []):
        return "microsoft365"
    if group.get("mailEnabled"):
        return "mail_security" if group.get("securityEnabled") else "distribution"
    return "security"


def _summary(group: dict) -> dict:
    return {
        "displayName": group.get("displayName"),
        "description": (group.get("description") or "")[:200] or None,
        "kind": group_kind(group),
        "isTeam": "Team" in (group.get("resourceProvisioningOptions") or []),
        "visibility": group.get("visibility"),
        "mail": group.get("mail"),
        "createdDateTime": group.get("createdDateTime"),
        "expirationDateTime": group.get("expirationDateTime"),
        "dynamic": "DynamicMembership" in (group.get("groupTypes") or []) or bool(group.get("membershipRule")),
        "synced": bool(group.get("onPremisesSyncEnabled")),
        # Licences the group gives its members (group-based licensing).
        "licenceSkuIds": [
            lic.get("skuId")
            for lic in group.get("assignedLicenses") or []
            if isinstance(lic, dict) and lic.get("skuId")
        ],
        "servicesOff": service_plans.switched_off(group.get("assignedLicenses")),
        "examined": False,
    }


def _owner(o: dict) -> dict:
    kind = (o.get("@odata.type") or "").rsplit(".", 1)[-1] or "unknown"
    return {
        "id": o.get("id"),
        "name": o.get("displayName") or o.get("userPrincipalName") or o.get("id"),
        "upn": o.get("userPrincipalName"),
        "type": kind,
        # An enabled user account: an app or a disabled leaver can't look after a group.
        "enabled": kind == "user" and o.get("accountEnabled") is not False,
        "guest": kind == "user" and o.get("userType") == "Guest",
    }


def _setting_value(value) -> bool | str:
    text = str(value if value is not None else "")
    return text.lower() == "true" if text.lower() in ("true", "false") else text


@register
class Groups(Collector):
    key = "groups"
    title = "Groups and Teams"
    description = (
        "Every group, the owners, members and guests of each team and Microsoft 365 group, "
        "when each was last used, who can create them and whether unused ones expire."
    )
    permissions = ("Directory.Read.All", "Reports.Read.All")

    def collect(self, ctx: RunContext) -> None:
        groups = ctx.paged(ctx.graph.get_all("/groups", params={"$select": GROUP_FIELDS, "$top": "999"}))
        rows = {g["id"]: _summary(g) for g in groups}
        m365 = sorted(
            (gid for gid, g in rows.items() if g["kind"] == "microsoft365"),
            key=lambda gid: (not rows[gid]["isTeam"], (rows[gid]["displayName"] or "").lower()),
        )
        if len(m365) > GROUP_LIMIT:
            ctx.warn(
                f"Read owners and members for the first {GROUP_LIMIT} of {len(m365)} teams and Microsoft 365 "
                "groups (teams first)"
            )
        for gid in m365[:GROUP_LIMIT]:
            try:
                rows[gid].update(self._people(ctx, gid))
            except PermissionMissing as exc:
                ctx.warn(f"Group owners and members weren't readable: {exc.message}")
                break
            except GraphError as exc:  # e.g. deleted since the list was read
                ctx.log(f"Could not read owners or members of {rows[gid]['displayName']}: {exc.message}", "warning")
                ctx.missed("group", exc)
        self._activity(ctx, rows)
        ctx.objects("group", list(rows.items()))
        self._settings(ctx, rows)
        self._expiration(ctx)

        checked = [g for g in rows.values() if g["examined"]]
        ctx.metric("groups.total", len(rows))
        ctx.metric("groups.m365", len(m365))
        ctx.metric("groups.teams", sum(rows[gid]["isTeam"] for gid in m365))
        ctx.metric("groups.ownerless", sum(not g["enabledOwnerCount"] for g in checked))
        # By Microsoft's guest mark, as before 2.13, so its trend doesn't step; the other has everyone from outside.
        ctx.metric("groups.with_guests", sum(bool(marked_guests(g)) for g in checked))
        ctx.metric("groups.with_outside", sum(bool(g["guestCount"]) for g in checked))
        ctx.metric("groups.guest_memberships", sum(g["guestCount"] for g in checked))

    @staticmethod
    def _people(ctx: RunContext, gid: str) -> dict:
        owners = [
            _owner(o)
            for o in ctx.paged(
                ctx.graph.get_all(f"/groups/{gid}/owners", params={"$select": OWNER_FIELDS, "$top": "999"})
            )
        ]
        members = ctx.paged(
            ctx.graph.get_all(
                f"/groups/{gid}/members", params={"$select": MEMBER_FIELDS, "$top": "999"}, max_pages=MEMBER_PAGES
            )
        )
        outside = [m for m in members if from_outside(m)]
        guests = sorted(m.get("mail") or m.get("userPrincipalName") or m["id"] for m in outside)
        return {
            "examined": True,
            "ownerCount": len(owners),
            "enabledOwnerCount": sum(o["enabled"] for o in owners),
            "owners": owners[:OWNERS_KEPT],
            "memberCount": len(members),
            "guestCount": len(guests),
            "outsideMemberCount": sum(is_outside_member(m) for m in outside),  # of those, the ones set up as members
            "guests": guests[:GUESTS_KEPT],
            "memberIds": [m["id"] for m in members[:MEMBER_IDS_KEPT] if m.get("id")],
            "memberIdsComplete": len(members) <= MEMBER_IDS_KEPT,
        }

    @staticmethod
    def _activity(ctx: RunContext, rows: dict) -> None:
        """When each Microsoft 365 group was last used: its mail, files, Teams or Viva Engage. One request for all of
        them. Where Microsoft hides names in usage reports the IDs are hidden too, so nothing can be matched."""
        status = {"available": False, "concealed": False, "days": ACTIVITY_DAYS, "reportDate": None}
        try:
            found = ctx.paged(ctx.graph.get_all(ACTIVITY, JSON, version="beta"))
        except GraphError as exc:
            ctx.warn(f"The Microsoft 365 groups activity report wasn't available: {exc.message}")
            ctx.objects("group_activity_status", [("status", status)])
            return
        used = {r["groupId"].lower(): r for r in found if isinstance(r.get("groupId"), str) and not r.get("isDeleted")}
        matched = 0
        for gid, row in rows.items():
            if row["kind"] == "microsoft365" and (seen := used.get(gid.lower())):
                matched += 1
                row["inActivityReport"] = True
                row["lastActivity"] = day.isoformat() if (day := parse_day(seen.get("lastActivityDate"))) else None
        status |= {
            "available": True,
            "concealed": bool(used) and not matched,
            "reportDate": max((str(r.get("reportRefreshDate") or "") for r in found), default="") or None,
        }
        ctx.objects("group_activity_status", [("status", status)])

    @staticmethod
    def _settings(ctx: RunContext, rows: dict) -> None:
        try:
            settings = ctx.paged(ctx.graph.get_all("/groupSettings"))
        except GraphError as exc:
            ctx.warn(f"Group settings weren't readable: {exc.message}")
            ctx.objects("group_settings", [("Group.Unified", {"available": False})])
            return
        unified = next((s for s in settings if s.get("displayName") == "Group.Unified"), None)
        values = dict(DEFAULT_SETTINGS)
        if unified is not None:
            values.update(
                {
                    v["name"]: _setting_value(v.get("value"))
                    for v in unified.get("values") or []
                    if v.get("name") in DEFAULT_SETTINGS
                }
            )
        allowed = values["GroupCreationAllowedGroupId"] or None
        ctx.objects(
            "group_settings",
            [
                (
                    "Group.Unified",
                    {
                        "available": True,
                        "source": "tenant" if unified is not None else "default",
                        "enableGroupCreation": values["EnableGroupCreation"] is not False,
                        "allowedGroupId": allowed,
                        "allowedGroupName": (rows.get(allowed) or {}).get("displayName") if allowed else None,
                        "allowGuestsToAccessGroups": values["AllowGuestsToAccessGroups"] is not False,
                        "allowToAddGuests": values["AllowToAddGuests"] is not False,
                        "usageGuidelinesUrl": values["UsageGuidelinesUrl"] or None,
                    },
                )
            ],
        )

    @staticmethod
    def _expiration(ctx: RunContext) -> None:
        try:
            policies = ctx.paged(ctx.graph.get_all("/groupLifecyclePolicies"))
        except GraphError as exc:  # LicenseRequired without Entra ID P1, PermissionMissing without consent
            ctx.warn(f"The group expiration policy wasn't readable: {exc.message}")
            ctx.objects("expiration_policy", [("expiration", {"available": False})])
            return
        policy = policies[0] if policies else {}
        ctx.objects(
            "expiration_policy",
            [
                (
                    "expiration",
                    {
                        "available": True,
                        "managedGroupTypes": policy.get("managedGroupTypes") or "None",
                        "groupLifetimeInDays": policy.get("groupLifetimeInDays"),
                        "alternateNotificationEmails": policy.get("alternateNotificationEmails") or None,
                    },
                )
            ],
        )
