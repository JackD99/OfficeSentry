"""Intune's own admin roles: who holds each, through which group, and over which devices and people.

Intune has roles of its own (Help Desk Operator, custom roles) beside Entra ID's, given to groups, so someone can
wipe or configure devices without showing on Admins and roles. Needs Intune and DeviceManagementRBAC.Read.All, added
in 2.8 (``permission_batch``). Microsoft's list of assignments names the groups that hold a role and the groups it
covers but not the role, and the list under each role names the assignments, so the two are joined by assignment.
"""

from __future__ import annotations

from ..graph import GraphError
from ..text import plural
from ..values import text_or_none
from .base import Collector, RunContext, register
from .batch_reads import FAILED, UNLICENSED, read_all

PERMISSION = "DeviceManagementRBAC.Read.All"
ROLES = "/deviceManagement/roleDefinitions"
ASSIGNMENTS = "/deviceManagement/roleAssignments"
MAX_PAGES = 10
GROUP_LIMIT = 200
MEMBER_FIELDS = "id,displayName,userPrincipalName,accountEnabled,userType"
USER = "#microsoft.graph.user"
# Intune's own stand-ins for everyone and every device: IDs a role can cover that aren't groups in Entra ID.
EVERYONE = {
    "acacacac-9df4-4c7d-9d50-4ef0226f57a9": "All users",
    "adadadad-808e-44e2-905a-0b7873a8a531": "All devices",
}


def _ids(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


@register
class IntuneRoles(Collector):
    key = "intune_roles"
    title = "Intune admin roles"
    description = "Who holds Intune's own admin roles, through which groups, and over which devices and people."
    permissions = (PERMISSION, "Directory.Read.All")
    needs = ("intune",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("intune") is False:
            ctx.log("Tenant has no Intune licence; Intune's admin roles aren't available")
            self._status(ctx, UNLICENSED)
            return
        roles, state, _ = read_all(ctx, PERMISSION, "Intune admin roles", ROLES, {}, MAX_PAGES)
        if state == "read":
            assignments, state, _ = read_all(ctx, PERMISSION, "Intune role assignments", ASSIGNMENTS, {}, MAX_PAGES)
        if state != "read":
            self._status(ctx, state)
            return
        roles = [r for r in roles if text_or_none(r.get("id"))]
        assignments = [a for a in assignments if text_or_none(a.get("id"))]
        role_of, unread = self._roles_of(ctx, roles, {a["id"] for a in assignments})
        if unread and not role_of:
            self._status(ctx, FAILED)
            return
        ctx.objects(
            "intune_role",
            [
                (
                    r["id"],
                    {
                        "name": text_or_none(r.get("displayName")),
                        "description": text_or_none(r.get("description")),
                        "builtIn": r.get("isBuiltIn") is True,
                    },
                )
                for r in roles
            ],
        )
        ctx.objects(
            "intune_role_assignment",
            [
                (
                    a["id"],
                    {
                        "name": text_or_none(a.get("displayName")),
                        "roleId": role_of.get(a["id"]),
                        "groups": _ids(a.get("members")),
                        "scopes": _ids(a.get("resourceScopes")),
                    },
                )
                for a in assignments
            ],
        )
        holding = list(dict.fromkeys(g for a in assignments for g in _ids(a.get("members"))))
        covered = [g for a in assignments for g in _ids(a.get("resourceScopes"))]
        people = self._groups(ctx, holding, covered)
        self._status(ctx, "read", unread=unread)
        ctx.metric("intune_roles.assignments", len(assignments))
        ctx.metric("intune_roles.people", len(people))
        ctx.log(f"{plural(len(people), 'person', 'people')} with an Intune admin role")

    @staticmethod
    def _roles_of(ctx: RunContext, roles: list[dict], wanted: set[str]) -> tuple[dict[str, str], int]:
        """The role each assignment gives, asking role by role until every assignment is placed, and how many
        roles couldn't be read."""
        found: dict[str, str] = {}
        unread = 0
        for r in roles:
            if wanted <= found.keys():
                break
            try:
                for a in ctx.paged(ctx.graph.get_all(f"{ROLES}/{r['id']}/roleAssignments")):
                    if isinstance(a, dict) and text_or_none(a.get("id")):
                        found[a["id"]] = r["id"]
            except GraphError as exc:
                unread += 1
                ctx.warn(f"Couldn't read who holds {r.get('displayName') or 'an Intune role'}: {exc.message}")
        return found, unread

    @staticmethod
    def _groups(ctx: RunContext, holding: list[str], covered: list[str]) -> set[str]:
        """Store the name of every group that holds a role or is covered by one, with the people in those that
        hold one (members of groups inside it too), and return those people."""
        every = [g for g in dict.fromkeys(holding + covered) if g not in EVERYONE]
        if len(every) > GROUP_LIMIT:
            ctx.warn(f"Read the first {GROUP_LIMIT} of {len(every)} groups Intune's admin roles use")
        rows, people = [], set()
        for gid in every[:GROUP_LIMIT]:
            row = {"name": None, "members": None}
            try:
                row["name"] = text_or_none(
                    ctx.graph.get(f"/groups/{gid}", params={"$select": "displayName"}).get("displayName")
                )
                if gid in holding:
                    members = ctx.paged(
                        ctx.graph.get_all(
                            f"/groups/{gid}/transitiveMembers", params={"$select": MEMBER_FIELDS, "$top": "999"}
                        )
                    )
                    row["members"] = [
                        {
                            "id": m["id"],
                            "displayName": text_or_none(m.get("displayName")),
                            "userPrincipalName": text_or_none(m.get("userPrincipalName")),
                            "accountEnabled": m.get("accountEnabled"),
                            "userType": text_or_none(m.get("userType")),
                        }
                        for m in members
                        if isinstance(m, dict) and text_or_none(m.get("id")) and (m.get("@odata.type") or USER) == USER
                    ]
                    people |= {m["id"] for m in row["members"]}
            except GraphError as exc:
                if exc.status == 404:
                    row["deleted"] = True
                    ctx.log(f"A group an Intune role names no longer exists ({gid})")
                else:
                    ctx.warn(f"Couldn't read a group that Intune's admin roles use: {exc.message}")
            rows.append((gid, row))
        ctx.objects("intune_role_group", rows)
        return people

    @staticmethod
    def _status(ctx: RunContext, state: str, **extra) -> None:
        ctx.objects("intune_role_status", [("status", {"state": state, **extra})])
