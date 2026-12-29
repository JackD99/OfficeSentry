"""Exchange's own admin groups: who has been put in one, and what each allows.

Exchange has role groups of its own (Organization Management, Discovery Management, custom ones). Somebody added to one
can run Exchange, or read everybody's mail, without holding any Entra ID role, so they aren't on Admins and roles.
Exchange also keeps a few groups in step with Entra ID roles, and puts them inside its own: those hold nobody that
report doesn't list already, so they're left out.

Get-RoleGroup is one call, and Get-RoleGroupMember one more for each group that has anybody in it. Both only read, and
Global Reader is enough: learn.microsoft.com/graph/utcm-exchange-resources#rolegroup-resource-type
"""

from __future__ import annotations

import re

from ..exchange import ExchangeAccessDenied, ExchangeError
from ..text import plural
from ..values import text_or_none
from .base import Collector, RunContext, register

GROUP_LIMIT = 100  # admin groups whose members are read; a client has about 20, most of them empty
MEMBERS_KEPT = 500
ORGANIZATION, VIEW_ONLY = "Organization Management", "View-Only Organization Management"
# Groups whose members Exchange takes from an Entra ID role, named "TenantAdmins_-123456789" and with no roles of their
# own, and the group of Exchange's that Microsoft puts each inside:
# learn.microsoft.com/exchange/permissions-exo/permissions-exo#microsoft-365-permissions-in-exchange-online
# Microsoft names only the first two in full there. The others are from clients' own Exchange and from
# exchangepermissions.alweys.ch/entramapping.
PUT_INSIDE = {
    "TenantAdmins": {ORGANIZATION},
    "ExchangeServiceAdmins": {ORGANIZATION},
    # Clients' own Exchange has it in the second, as Microsoft's page once said.
    "HelpdeskAdmins": {"Help Desk", VIEW_ONLY},
    "ComplianceAdmins": {"Compliance Management"},
    "GlobalReaders": {VIEW_ONLY},
    "SecurityAdmins": {"Security Administrator"},
    "SecurityReaders": {"Security Reader"},
}
FROM_ENTRA = re.compile(rf"^({'|'.join(PUT_INSIDE)})_-?[0-9a-f]{{5,}}$")
KEPT_BY_ENTRA = {"Security Administrator", "Security Reader"}
ROLE_GROUP = "RoleGroup"


def _texts(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def _from_entra(groups: list[dict]) -> set[str]:
    """The names of the groups that hold nobody Admins and roles doesn't list already. A client can name a group of its
    own anything, so one that's only like Microsoft's is read: one with roles, or a second of the same kind."""
    kinds: dict[str, list[str]] = {}
    for g in groups:
        if (like := FROM_ENTRA.match(g["Name"])) and not _texts(g.get("Roles")):
            kinds.setdefault(like[1], []).append(g["Name"])
    return KEPT_BY_ENTRA | {names[0] for names in kinds.values() if len(names) == 1}


def _put_there_by_microsoft(member: dict, group: str, left_out: set[str]) -> bool:
    """Whether a member is a group Exchange keeps in step with Entra ID, where Microsoft puts it. Somebody who puts the
    same group inside another of Exchange's gives everyone with that role more than Entra ID says, so that's listed."""
    name = member.get("Name")
    if member.get("RecipientTypeDetails") != ROLE_GROUP or name not in left_out:
        return False
    like = FROM_ENTRA.match(name)  # none for KEPT_BY_ENTRA, which Microsoft puts inside no other
    return like is not None and group in PUT_INSIDE[like[1]]


def _member(m: dict) -> dict:
    return {
        "id": text_or_none(m.get("ExternalDirectoryObjectId")),
        "name": text_or_none(m.get("DisplayName")) or text_or_none(m.get("Name")),
        "address": text_or_none(m.get("PrimarySmtpAddress")) or text_or_none(m.get("WindowsLiveID")),
        "type": text_or_none(m.get("RecipientTypeDetails")) or text_or_none(m.get("RecipientType")),
    }


@register
class ExchangeAdmins(Collector):
    key = "exchange_admins"
    title = "Exchange admin groups"
    description = "Who is in Exchange's own admin groups, and what each group allows (needs Global Reader)."
    permissions = ("Exchange.ManageAsApp",)
    needs = ("exchange",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("exchange") is False:
            ctx.log("Tenant has no Exchange Online licence; nothing to collect")
            ctx.objects("exchange_admin_status", [("status", {"available": False})])
            return
        named = [g for g in ctx.exchange.invoke("Get-RoleGroup") if text_or_none(g.get("Name"))]
        left_out = _from_entra(named)
        groups = [g for g in named if g["Name"] not in left_out]
        rows, read, failed = [], 0, 0
        for g in groups:
            row = {
                "name": g["Name"],
                "description": text_or_none(g.get("Description")),
                "roles": _texts(g.get("Roles")),
                "membersRead": True,
                "members": [],
                "memberCount": 0,
            }
            rows.append((text_or_none(g.get("Guid")) or g["Name"], row))
            if g.get("Members") == []:  # it lists who's in it, so an empty one needs no call of its own
                continue
            if read >= GROUP_LIMIT:
                row["membersRead"] = False
                continue
            read += 1
            try:
                found = ctx.exchange.invoke(
                    "Get-RoleGroupMember",
                    {"Identity": text_or_none(g.get("Guid")) or g["Name"], "ResultSize": "Unlimited"},
                )
            except ExchangeAccessDenied:
                raise
            except ExchangeError:
                failed += 1
                row["membersRead"] = False
                continue
            members = [m for m in found if not _put_there_by_microsoft(m, g["Name"], left_out)]
            row.update(members=[_member(m) for m in members[:MEMBERS_KEPT]], memberCount=len(members))
        if failed:
            ctx.warn(f"Could not read the members of {plural(failed, 'Exchange admin group')}")
        if sum(not r["membersRead"] for _, r in rows) > failed:
            ctx.warn(f"Read the members of the first {GROUP_LIMIT} Exchange admin groups")
        ctx.objects("exchange_admin_group", rows)
        ctx.objects("exchange_admin_status", [("status", {"available": True})])
        ctx.metric("exchange_admins.members", len({m["id"] or m["name"] for _, r in rows for m in r["members"]}))
