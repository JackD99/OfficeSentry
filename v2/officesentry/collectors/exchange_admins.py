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
# Groups whose members Exchange takes from an Entra ID role. The first kind is named "TenantAdmins_-123456789".
FROM_ENTRA = re.compile(r"^[A-Za-z-]+_-?[0-9A-Za-z]+$")
KEPT_BY_ENTRA = {"Security Administrator", "Security Reader"}
ROLE_GROUP = "RoleGroup"


def _texts(value) -> list[str]:
    return [v for v in value if isinstance(v, str) and v] if isinstance(value, list) else []


def _from_entra(name: str | None) -> bool:
    return bool(name) and (name in KEPT_BY_ENTRA or FROM_ENTRA.match(name) is not None)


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
        groups = [
            g
            for g in ctx.exchange.invoke("Get-RoleGroup")
            if text_or_none(g.get("Name")) and not _from_entra(g["Name"])
        ]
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
            members = [
                m for m in found if not (m.get("RecipientTypeDetails") == ROLE_GROUP and _from_entra(m.get("Name")))
            ]
            row.update(members=[_member(m) for m in members[:MEMBERS_KEPT]], memberCount=len(members))
        if failed:
            ctx.warn(f"Could not read the members of {plural(failed, 'Exchange admin group')}")
        if sum(not r["membersRead"] for _, r in rows) > failed:
            ctx.warn(f"Read the members of the first {GROUP_LIMIT} Exchange admin groups")
        ctx.objects("exchange_admin_group", rows)
        ctx.objects("exchange_admin_status", [("status", {"available": True})])
        ctx.metric("exchange_admins.members", len({m["id"] or m["name"] for _, r in rows for m in r["members"]}))
