"""Group nesting: the members of security groups and distribution lists, and dynamic membership rules.

Groups and Teams reads the owners and members of teams and Microsoft 365 groups, which can't contain other
groups. This reads the other groups' members: how many there are and which of them are groups, so the
report can show empty groups and groups inside groups. Members are object IDs only; nothing about the
people is kept. Groups that can be given admin roles also have their owners read, since an owner can add
anyone to them.
"""

from __future__ import annotations

from ..deadlines import uses_member_of
from ..graph import GraphError, PermissionMissing
from .base import Collector, RunContext, register
from .groups import OWNER_FIELDS, OWNERS_KEPT, _owner, group_kind

GROUP_FIELDS = (
    "id,displayName,groupTypes,mailEnabled,securityEnabled,membershipRule,membershipRuleProcessingState,"
    "onPremisesSyncEnabled,isAssignableToRole,resourceProvisioningOptions,createdDateTime,mail"
)
GROUP_LIMIT = 2000  # security groups and distribution lists whose members are read (one call each, mostly)
MEMBER_PAGES = 20  # 999 members a page
CHILDREN_KEPT = 200  # groups inside a group, by ID
USERS_KEPT = 5000  # people in a group, by ID, so the report can name blocked accounts still in it


def _summary(group: dict) -> dict:
    rule = group.get("membershipRule")
    state = group.get("membershipRuleProcessingState")
    return {
        "displayName": group.get("displayName"),
        "kind": group_kind(group),
        "isTeam": "Team" in (group.get("resourceProvisioningOptions") or []),
        "mail": group.get("mail"),
        "createdDateTime": group.get("createdDateTime"),
        "dynamic": "DynamicMembership" in (group.get("groupTypes") or []) or bool(rule),
        "rule": rule if isinstance(rule, str) and rule else None,
        "ruleState": state if isinstance(state, str) and state else None,
        "synced": bool(group.get("onPremisesSyncEnabled")),
        "roleAssignable": group.get("isAssignableToRole") is True,
        "examined": False,
    }


@register
class GroupNesting(Collector):
    key = "group_nesting"
    title = "Group nesting"
    description = (
        "How many members each security group and distribution list has, the groups inside each, and "
        "dynamic membership rules."
    )
    permissions = ("Directory.Read.All",)

    def collect(self, ctx: RunContext) -> None:
        groups = ctx.paged(ctx.graph.get_all("/groups", params={"$select": GROUP_FIELDS, "$top": "999"}))
        rows = {g["id"]: _summary(g) for g in groups if g.get("id")}
        others = sorted(
            (gid for gid, g in rows.items() if g["kind"] != "microsoft365"),
            key=lambda gid: (rows[gid]["displayName"] or "").lower(),
        )
        if len(others) > GROUP_LIMIT:
            ctx.warn(f"Read members of the first {GROUP_LIMIT} of {len(others)} security groups and distribution lists")
        for gid in others[:GROUP_LIMIT]:
            try:
                rows[gid].update(self._members(ctx, gid))
                if rows[gid]["roleAssignable"]:  # its owners can make anyone an admin; there are only a few
                    owners = [
                        _owner(o)
                        for o in ctx.graph.get_all(
                            f"/groups/{gid}/owners", params={"$select": OWNER_FIELDS, "$top": "999"}
                        ).items
                    ]
                    rows[gid].update(owners=owners[:OWNERS_KEPT], ownerCount=len(owners))
            except PermissionMissing as exc:
                ctx.warn(f"Group members weren't readable: {exc.message}")
                break
            except GraphError as exc:  # e.g. deleted since the list was read
                ctx.log(f"Could not read the members of {rows[gid]['displayName']}: {exc.message}", "warning")
                ctx.missed("group", exc)
        self._priorities(ctx, rows)
        ctx.objects("group", list(rows.items()))

        examined = [g for g in rows.values() if g["examined"]]
        ctx.metric("group_nesting.examined", len(examined))
        ctx.metric("group_nesting.empty", sum(g["memberCount"] == 0 for g in examined))
        ctx.metric("group_nesting.containing_groups", sum(bool(g["groupIds"]) for g in examined))
        ctx.metric("group_nesting.dynamic", sum(g["dynamic"] for g in rows.values()))

    @staticmethod
    def _priorities(ctx: RunContext, rows: dict[str, dict]) -> None:
        """Whether each group whose rule uses memberOf was moved to the preview's replacement, which looks the same
        in the rule. Only beta says; without it the report asks someone to check."""
        old = [g for g in rows.values() if uses_member_of(g["rule"])]
        if not old:
            return
        try:
            groups = ctx.graph.get_all(
                "/groups",
                params={
                    "$select": "id,dynamicMembershipPriority",
                    "$filter": "groupTypes/any(t:t eq 'DynamicMembership')",
                    "$top": "999",
                },
                version="beta",
            )
        except GraphError as exc:
            ctx.log(f"Whether groups using memberOf moved to its replacement wasn't readable: {exc.message}")
            ctx.missed("group setting", exc)
            return
        for g in groups.items:
            row = rows.get(g.get("id"))
            if row and uses_member_of(row["rule"]) and isinstance(g.get("dynamicMembershipPriority"), str):
                row["rulePriority"] = g["dynamicMembershipPriority"]

    @staticmethod
    def _members(ctx: RunContext, gid: str) -> dict:
        result = ctx.graph.get_all(
            f"/groups/{gid}/members", params={"$select": "id", "$top": "999"}, max_pages=MEMBER_PAGES
        )
        by_type: dict[str, list[str]] = {"group": [], "user": []}
        for m in result.items:
            kind = (m.get("@odata.type") or "").rsplit(".", 1)[-1]
            if kind in by_type and isinstance(m.get("id"), str):
                by_type[kind].append(m["id"])
        groups, users = by_type["group"], by_type["user"]
        return {
            "examined": True,
            "memberCount": len(result.items),
            "membersComplete": not result.truncated,
            "groupIds": groups[:CHILDREN_KEPT],
            "groupCount": len(groups),
            "userIds": users[:USERS_KEPT],
            "userIdsComplete": len(users) <= USERS_KEPT,
        }
