"""Rows for the entries about admins and people that no detail report has: everybody with admin rights once each,
wherever they got them, each admin role with who holds it, and people and their MFA by part of the business.
``people_joined.py`` has the entries.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

from ... import outsiders
from ...licences import is_stale
from ...snapshot import TenantSnapshot
from ...text import listed, plural
from ...values import as_text
from ..all_users import _sign_in
from ..data_reports import DataReport, Section
from ..identity_reports import Registration, _kind, _phishing_resistant, _roles, _users
from ..registry import source

ENTRA, UNIT, EXCHANGE, INTUNE = "Entra ID", "One part of the company", "Exchange", "Intune"
LIMITED = " (limited scope)"
NAMES_SHOWN = 20
NOT_SET = "Not set"
NO_ROLES = "Admin role data hasn't been collected yet. Refresh Admin roles on the client page."
NO_USERS = "User data hasn't been collected yet. Refresh Users on the client page."
NO_DETAILS = (
    "Departments, offices and job titles haven't been collected yet. Refresh Departments and managers on the client "
    "page."
)


def _account(u: dict) -> str:
    return u.get("userPrincipalName") or u.get("mail") or u.get("displayName") or u.get("_id") or ""


def _said(known: bool | None) -> str | bool:
    return "Unknown" if known is None else known


def _elsewhere(
    snap: TenantSnapshot, users: dict[str, dict], holders: set[str], report: DataReport
) -> dict[str, dict[str, list[str]]]:
    """Admin rights Entra ID doesn't list, by person: {id: {Exchange: [group], Intune: [role]}}. ``holders``: the people
    who hold a role there. Says what it couldn't read and who it can't place, so somebody missing here isn't taken for
    somebody without rights."""
    out: dict[str, dict[str, list[str]]] = {}
    unplaced: dict[str, str] = {}  # people who aren't among the accounts read, by id or name
    others: dict[str, str] = {}  # groups and apps, which aren't people

    def add(uid: str | None, where: str, name: str, member: dict) -> None:
        kind = as_text(member.get("type"))
        shown = (
            as_text(member.get("address") or member.get("userPrincipalName"))
            or as_text(member.get("name") or member.get("displayName"))
            or uid
            or "Unknown"
        )
        if uid not in users and uid not in holders:
            apart = "Group" in kind or "List" in kind or "ServicePrincipal" in kind
            (others if apart else unplaced)[uid or shown] = shown
        else:
            held = out.setdefault(uid, {}).setdefault(where, [])
            if name not in held:
                held.append(name)

    unread = []
    status = (snap.objects("exchange_admins", "exchange_admin_status") or [None])[0]
    if status is None and snap.capabilities.get("exchange") is not False:
        unread.append("Exchange's own admin groups")
    by_address = {
        a.lower(): uid
        for uid, u in users.items()
        for a in (u.get("mail"), u.get("userPrincipalName"))
        if isinstance(a, str) and a
    }
    for g in snap.objects("exchange_admins", "exchange_admin_group") or []:
        name = as_text(g.get("name")) or "Unknown group"
        members = g.get("members") or []
        if not g.get("membersRead") or (g.get("memberCount") or 0) > len(members):
            unread.append(f"everybody in {name}, in Exchange")
        for m in members:
            add(as_text(m.get("id")) or by_address.get(as_text(m.get("address")).lower()), EXCHANGE, name, m)

    status = (snap.objects("intune_roles", "intune_role_status") or [None])[0]
    if status is None and snap.capabilities.get("intune") is not False:
        unread.append("Intune's own admin roles")
    names = {r["_id"]: r.get("name") for r in snap.objects("intune_roles", "intune_role") or []}
    groups = {g["_id"]: g for g in snap.objects("intune_roles", "intune_role_group") or []}
    for a in snap.objects("intune_roles", "intune_role_assignment") or []:
        role = names.get(a.get("roleId")) or "Unknown role"
        for gid in a.get("groups") or []:
            group = groups.get(gid) or {}
            if group.get("members") is None and not group.get("deleted"):
                unread.append(f"who holds {role}, in Intune")
            for m in group.get("members") or []:
                add(m.get("id"), INTUNE, role, m)
    if unread:
        report.notes.append(
            "These couldn't be read, so somebody may be missing: " + ", ".join(sorted(set(unread))) + "."
        )
    if n := len(unplaced):
        report.notes.append(
            f"{plural(n, 'person', 'people')} with admin rights in Exchange or Intune {'is' if n == 1 else 'are'} left "
            f"out, because the account couldn't be read: {listed(sorted(unplaced.values()))}."
        )
    if n := len(others):
        report.notes.append(
            f"{plural(n, 'group or app', 'groups or apps')} with admin rights in Exchange {'is' if n == 1 else 'are'} "
            f"left out, and who's behind {'it' if n == 1 else 'them'} can't be told: {listed(sorted(others.values()))}."
        )
    return out


@source(
    "admin-people",
    "Everybody with admin rights",
    "Everybody who holds an admin role in Entra ID, Exchange or Intune, once each, with all they hold.",
    ("admin_roles", "users", "user_details", "mfa_registration", "exchange_admins", "intune_roles"),
    needs=("reports.identity",),
)
def admin_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    roles, users = _roles(snap), _users(snap)
    if roles is None or users is None:
        report.unavailable = NO_ROLES if roles is None else NO_USERS
        return
    admins = {pid for pid, p in roles.items() if p["type"] == "user"}
    reg, elsewhere = Registration(snap), _elsewhere(snap, users, admins, report)
    details = {d["_id"]: d for d in snap.objects("user_details", "person") or [] if d.get("_id")}
    outside = outsiders.outside_members(snap)
    if reg.note:
        report.notes.append(reg.note)
    section = Section(
        "Everybody with admin rights",
        [
            "Account",
            "Kind",
            "Department",
            "Admin in",
            "Places",
            "Roles",
            "Roles held",
            "MFA set up",
            "Phishing-resistant",
            "Sign-in",
            "Last sign-in",
            "Created",
        ],
        intro="Each person once, with every admin role they hold or can switch on, in Entra ID, Exchange and Intune. "
        "Roles in Azure aren't here.",
        empty="Nobody holds an admin role.",
        optional=("Department", "Phishing-resistant", "Created"),
        unread=() if details else ("Department",),
        filter_columns=("Kind", "Admin in", "MFA set up", "Sign-in"),
        about=("Account",),
    )
    people = admins | elsewhere.keys()
    rows = []
    for pid in people:
        u, held = users.get(pid, {}), roles.get(pid)
        entra = [*held["active"], *(f"{n} (eligible)" for n in held["eligible"])] if held else []
        where: dict[str, list[str]] = {}
        for name in entra:
            where.setdefault(UNIT if LIMITED in name else ENTRA, []).append(name)
        where |= elsewhere.get(pid, {})
        named = [n if w in (ENTRA, UNIT) else f"{n} ({w})" for w, names in where.items() for n in names]
        has_mfa = reg.registered(pid)
        blocked = u.get("accountEnabled", held["enabled"] if held else None) is False
        strong = None if reg.get(pid) is None else _phishing_resistant(reg.get(pid))
        if held:
            kind = _kind(held)
        else:
            kind = outsiders.kind(u) if outsiders.from_outside(u) or pid in outside else "User"
        flag = "low" if blocked else "high" if has_mfa is False else None
        label = _account(u) or (held["label"] if held else pid)
        rows.append(
            (
                ({"high": 0, None: 1}.get(flag, 2), -len(named), label.lower()),
                [
                    label,
                    kind,
                    as_text(details.get(pid, {}).get("department")),
                    list(where),
                    len(where),
                    named,
                    len(named),
                    _said(has_mfa),
                    _said(strong),
                    "Blocked" if blocked else "Allowed",
                    _sign_in(u) if u else "Not checked",
                    str(u.get("createdDateTime") or "")[:10],
                ],
                flag,
                pid,
            )
        )
    for _, row, flag, pid in sorted(rows, key=lambda r: r[0]):
        section.add(row, flag, key=pid, person=pid)
    report.sections = [section]


@source(
    "admin-roles-held",
    "Admin roles in use",
    "Every Entra ID admin role somebody holds, with how many people, apps and groups hold it.",
    ("admin_roles", "users", "mfa_registration"),
    needs=("reports.identity",),
)
def admin_roles_held(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    assigned, holders = snap.objects("admin_roles", "role_assignment"), _roles(snap)
    if assigned is None or holders is None:
        report.unavailable = NO_ROLES
        return
    reg = Registration(snap)
    if reg.note:
        report.notes.append(reg.note)
    section = Section(
        "Admin roles in use",
        [
            "Role", "Powerful", "People", "From outside", "Apps", "Groups", "Always on", "Switched on when needed",
            "No MFA", "Who",
        ],
        intro="Accounts whose sign-in is blocked aren't counted. Somebody who holds a role twice is counted once.",
        empty="No admin role has been given to anybody.",
        filter_columns=("Powerful",),
        about=("Role",),
    )  # fmt: skip
    by_role: dict[str, dict] = {}
    for r in assigned:
        holder = holders.get(r.get("principalId") or "")
        if holder is None or holder["enabled"] is False:
            continue
        role = by_role.setdefault(
            r.get("roleName") or "Unknown role", {"powerful": False, "active": set(), "eligible": set()}
        )
        role["powerful"] |= bool(r.get("privileged"))
        role["active" if r.get("assignment") == "active" else "eligible"].add(holder["id"])
    for name, role in sorted(by_role.items(), key=lambda x: (not x[1]["powerful"], x[0].lower())):
        held = [holders[i] for i in role["active"] | role["eligible"]]
        people = [p for p in held if p["type"] == "user"]
        bare = [p for p in people if reg.registered(p["id"]) is False]
        who = sorted((p["label"] for p in held), key=str.lower)
        section.add(
            [
                name,
                role["powerful"],
                len(people),
                sum(_kind(p) != "User" for p in people),
                sum(p["type"] == "servicePrincipal" for p in held),
                sum(p["type"] == "group" for p in held),
                len(role["active"]),
                len(role["eligible"] - role["active"]),
                "Unknown" if reg.note else len(bare),
                who[:NAMES_SHOWN] + ([f"and {len(who) - NAMES_SHOWN} more"] if len(who) > NAMES_SHOWN else []),
            ],
            "high" if bare and role["powerful"] else None,
            key=name,
        )
    report.sections = [section]


GROUPS = (
    ("Department", "department"),
    ("Office", "officeLocation"),
    ("Job title", "jobTitle"),
    ("Company", "companyName"),
    ("Country", "country"),
)


def _split(people: list[dict], read: Callable[[dict], object]) -> list[tuple[str, list[dict]]]:
    """A name written in two ways ("Sales", "sales ") is one. Those with none come last."""
    found: dict[str, tuple[str, list[dict]]] = {}
    for u in people:
        name = " ".join(as_text(read(u)).split())
        found.setdefault(name.casefold(), (name or NOT_SET, []))[1].append(u)
    return [found[k] for k in sorted(found, key=lambda k: (not k, k))]


@source(
    "people-by-group",
    "People by department and more",
    "How many staff each department, office, job title, company or country has, and how many of them have MFA.",
    ("users", "user_details", "mfa_registration"),
    needs=("reports.identity",),
)
def people_by_group(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    users, details = snap.objects("users", "user"), snap.objects("user_details", "person")
    if users is None or details is None:
        report.unavailable = NO_USERS if users is None else NO_DETAILS
        return
    reg, read = Registration(snap), snap.read_at("users", now)
    if reg.note:
        report.notes.append(reg.note)
    by_id = {d["_id"]: d for d in details if d.get("_id")}
    staff = [u for u in users if u.get("accountEnabled") is True and not outsiders.is_guest(u)]
    dated = any(u.get("signInActivityAvailable") for u in staff)
    section = Section(
        "People by department and more",
        ["Group by", "Name", "People", "With MFA", "Share with MFA", "No MFA", "Not signed in for 90 days"],
        intro="Staff accounts that can sign in. Guests and blocked accounts aren't counted.",
        empty="No staff account can sign in.",
        filter_columns=("Group by",),
        about=("Group by", "Name"),
        unread=() if dated else ("Not signed in for 90 days",),
    )
    for label, key in GROUPS:
        for name, people in _split(staff, lambda u, key=key: by_id.get(u["_id"], {}).get(key)):
            known = [reg.registered(u["_id"]) for u in people]
            have, bare = known.count(True), known.count(False)
            away = [is_stale(u, read) for u in people]  # None for a person whose last sign-in wasn't given
            section.add(
                [
                    label,
                    name,
                    len(people),
                    have if have or bare else "Unknown",
                    f"{round(100 * have / (have + bare))}%" if have or bare else "Unknown",
                    bare if have or bare else "Unknown",
                    "Not checked" if not dated else "Unknown" if away.count(None) == len(away) else away.count(True),
                ],
                key=f"{label}|{name}",
            )
    report.sections = [section]
