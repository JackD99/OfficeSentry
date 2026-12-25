"""Intune admins: who can manage devices through a role of Intune's own, or through an Entra ID role that covers it.

Reads what ``collectors/intune_roles.py`` stores, and joins the Entra ID roles that manage Intune (Admin roles) and
MFA registration, so nothing here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime

from .. import outsiders
from ..collectors.intune_roles import EVERYONE
from ..snapshot import TenantSnapshot
from . import batch_states
from .data_reports import DataReport, Highlight, Rows, Section
from .identity_reports import Registration
from .registry import report
from .set_aside import NoLicence

PEOPLE = "People who can manage devices"
ROLES = "Intune roles in use"
NO_INTUNE = NoLicence(
    "Intune's admin roles need an Intune licence (included in Microsoft 365 Business Premium, E3 and E5). This tenant "
    "doesn't have one."
)
ENTRA_ROLES = ("Global Administrator", "Intune Administrator")  # each manages everything in Intune
EVERYTHING = "Everything in Intune"
NO_SCOPE = "Not limited to a group"


@report(
    "intune-admins",
    "Intune admins",
    "Who can manage devices through Intune's own admin roles or an Entra ID role, through which group, and over what.",
    ("intune_roles", "admin_roles", "mfa_registration"),
    group="identity",
    order=33,
    keywords="intune rbac role assignments help desk operator endpoint manager device administrators custom role "
    "scope groups who can wipe",
)
def intune_admins(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = batch_states.status(snap, "intune_roles", "intune_role_status")
    if why := batch_states.why_not(
        snap,
        status,
        title="Intune admin roles",
        permission="DeviceManagementRBAC.Read.All",
        licence=NO_INTUNE,
    ):
        report.unavailable = why
        return
    reg = Registration(snap)
    roles = {r["_id"]: r for r in snap.objects("intune_roles", "intune_role") or []}
    groups = {g["_id"]: g for g in snap.objects("intune_roles", "intune_role_group") or []}

    def named(gid: str) -> str:
        g = groups.get(gid) or {}
        return EVERYONE.get(gid) or g.get("name") or ("A deleted group" if g.get("deleted") else gid)

    people: dict[tuple[str, str, str], list] = {}
    in_use: dict[str, dict] = {}
    unread = set()
    for a in snap.objects("intune_roles", "intune_role_assignment") or []:
        role = roles.get(a.get("roleId")) or {}
        name = role.get("name") or "Unknown role"
        scope = [named(g) for g in a.get("scopes") or []] or [NO_SCOPE]
        use = in_use.setdefault(
            name, {"kind": "Built-in" if role.get("builtIn") else "Custom", "groups": [], "scopes": [], "who": set()}
        )
        use["scopes"] += [s for s in scope if s not in use["scopes"]]
        for gid in a.get("groups") or []:
            if named(gid) not in use["groups"]:
                use["groups"].append(named(gid))
            members = (groups.get(gid) or {}).get("members")
            if members is None:
                if not (groups.get(gid) or {}).get("deleted"):
                    unread.add(named(gid))
                continue
            for m in members:
                use["who"].add(m["id"])
                row = people.setdefault((m["id"], name, named(gid)), [m, []])
                row[1] += [s for s in scope if s not in row[1]]

    table = Section(
        PEOPLE,
        ["Account", "Role", "From", "Through", "Over", "MFA set up", "What to check"],
        intro="Anyone here can change, lock or wipe devices as far as their role allows. Intune's own roles don't "
        "show on Admins and roles.",
        empty="Nobody can manage devices.",
        needs=("admin_roles",),
        about=("Account", "Role", "Through", "Over"),
    )
    entries = [(m, role, "Intune", through, over) for (_, role, through), (m, over) in people.items()]
    for r in snap.objects("admin_roles", "role_assignment") or []:
        if (
            r.get("roleName") in ENTRA_ROLES
            and r.get("assignment") == "active"
            and r.get("principalType") == "user"
            and r.get("principalId")
        ):
            who = {**r, "id": r["principalId"]}
            entries.append((who, r["roleName"], "Entra ID", r.get("viaGroup") or "Given directly", [EVERYTHING]))
    ranked = []
    outside = outsiders.outside_members(snap)
    for m, role, source, through, over in entries:
        label = str(m.get("userPrincipalName") or m.get("displayName") or m["id"])
        registered = reg.registered(m["id"])
        flag, check = None, []
        if m.get("accountEnabled") is False:
            flag, check = "low", ["Disabled account still holds the role"]
        else:
            if registered is False:
                flag, check = "high", ["No MFA set up"]
            if outsiders.from_outside(m) or m["id"] in outside:
                flag = "high"
                whose = "Guest account" if outsiders.is_guest(m) else "Account from outside"
                check.append(f"{whose} that can manage devices")
        row = [
            label,
            role,
            source,
            through,
            over,
            "Unknown" if registered is None else registered,
            "; ".join(check) or "Nothing",
        ]
        ids = f"{m['id']}|{source}|{role}|{through}", m["id"]
        ranked.append((({"high": 0, "low": 1}.get(flag, 2), label.lower(), role), row, flag, ids))
    for _, row, flag, (key, person) in sorted(ranked, key=lambda r: r[0]):
        table.add(row, flag, key=key, person=person)

    used = Section(
        ROLES,
        ["Role", "Kind", "Groups that hold it", "People", "Over"],
        intro="Intune's own roles that have been given to a group.",
        empty="None of Intune's own roles has been given to anyone, so only the Entra ID admins above manage devices.",
    )
    for name, u in sorted(in_use.items()):
        used.add([name, u["kind"], u["groups"], len(u["who"]), u["scopes"]])
    report.sections = [table, used]

    # Matches the Admins report: enabled people only.
    live = {m["id"] for m, *_ in entries if m.get("accountEnabled") is not False}
    own = {m["id"] for m, _, source, *_ in entries if source == "Intune" and m.get("accountEnabled") is not False}
    no_mfa = {i for i in live if reg.registered(i) is False}
    report.highlights = [
        Highlight(
            "Can manage devices",
            len(live),
            "People with a role that reaches Intune",
            # A disabled holder is the only one flagged low: leave them out, as the figure does.
            rows=Rows(PEOPLE, {table.flag_name: ["critical", "high", "medium", "none"]}, by="person and role"),
            needs=("admin_roles",),
        ),
        Highlight(
            "Through Intune's own roles",
            len(own),
            "Not on Admins and roles",
            rows=Rows(PEOPLE, {"From": "Intune"}, by="person and role"),
        ),
        Highlight(
            "Intune admins without MFA",
            len(no_mfa) if not reg.note else "Not checked",
            "Can manage devices with only a password",
            "bad" if no_mfa else None,
            Rows(PEOPLE, {"MFA set up": "No"}, flagged=True, by="person and role"),
            needs=("admin_roles",),
        ),
    ]
    if reg.note:
        report.notes.append(reg.note)
    if snap.objects("admin_roles", "role_assignment") is None:
        report.notes.append("Admin roles haven't been collected yet, so Entra ID admins aren't listed.")
    if unread:
        report.notes.append("The members of these groups couldn't be read: " + ", ".join(sorted(unread)) + ".")
    if status.get("unread"):
        report.notes.append("Some roles couldn't be read, so a role here may show as unknown.")
