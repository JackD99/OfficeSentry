"""Routes to admin: who could end up with admin rights they don't hold all the time, and how to close each way in.

Being an admin isn't the only way to become one. Whoever owns a group that holds an admin role decides who is in it;
whoever owns an app with the right permission can act as it; some roles can hand out any other; and somebody who can
switch a role on is an admin whenever they choose. This puts the routes together, one row per account, the ones that
lead to everything first, then the apps that could do the same with nobody signed in.

It says what the risk is and how to close it, never how it would be used. Each part comes from a report of its own and
is only used when the person reading can open that one (``DataReport.may_use``). A part that wasn't read is listed as
not looked at, and turns a figure of nought into "Not known". Reads stored data only.
"""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime

from .. import admin_routes as ar
from ..admin_routes import APP, APP_ROLES, CUT, GLOBAL_ADMIN, GROUP, PERMISSION_POWERS, READ, ROLE_POWERS
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from ..values import as_text
from .azure_common import listed
from .data_reports import DataReport, PageLink, Rows, Section, Tile
from .registry import DECLARED, report

PEOPLE = "Who could end up with admin rights"
APPS = "Apps that could hand out admin rights"
LOOKED = "What was looked at"
NOT_KNOWN = "Not known"

FULL, SOME = "Full control", "Some admin rights"
BY_GROUP = "Through a group they control"
BY_APP = "Through an app they control"
BY_ROLE = "Through a role that can do more"
SWITCH = "Can switch on a role"
ROUTES = (BY_GROUP, BY_APP, BY_ROLE, SWITCH)  # in the order a row says them
CONTROLLED = [BY_GROUP, BY_APP]
RANK = {"high": 0, "medium": 1, "low": 2, None: 3}

LOOKED_AT = "Looked at"
WAITING = "Not collected yet"
NOT_READ = "Couldn't be read"
NEEDS_P2 = "Not used here: needs Entra ID P2"
NO_GROUPS = "No group holds a powerful admin role"
CLOSED = "Left out: you can't open this report"
BLOCKED = "Sign-in to this account is blocked, but the route is there again if anyone unblocks it."


@dataclass
class Account:
    """Somebody with a route, and each route's sentences in ``ROUTES`` order."""

    label: str
    kind: str
    blocked: bool = False
    full: bool = False
    severity: str | None = None
    how: dict[str, list[str]] = field(default_factory=dict)
    todo: list[str] = field(default_factory=list)


@dataclass
class App:
    """An app that could hand out admin rights: what's stored about it, and the admin roles it holds."""

    row: dict
    roles: list[str] = field(default_factory=list)
    full: bool = False
    text: str = ""  # "holds Exchange Administrator, and can give anyone any admin role"

    @property
    def name(self) -> str:
        return self.row.get("name") or "An app with no name"

    @property
    def off(self) -> bool:
        return self.row.get("enabled") is False


@dataclass
class _Look:
    """One thing that was looked at: what, the report it's from, how it went, and whether something is missing."""

    what: str
    report: str
    words: str
    gap: bool = False


def _status(snap: TenantSnapshot, collector: str, kind: str) -> dict | None:
    rows = snap.objects(collector, kind)
    return None if rows is None else rows[0] if rows and isinstance(rows[0], dict) else {}


def _role(r: dict) -> str:
    return (r.get("roleName") or "Unknown role") + ("" if ar.everywhere(r) else " (limited scope)")


class _Finder:
    """Reads each source, works out the routes, and notes how reading each one went."""

    def __init__(self, snap: TenantSnapshot, out: DataReport):
        self.snap, self.out = snap, out
        self.looked: list[_Look] = []
        self.accounts: dict[str, Account] = {}
        self.users = {u["_id"]: u for u in snap.objects("users", "user") or []}
        self.by_upn = {as_text(u.get("userPrincipalName")).lower(): u["_id"] for u in self.users.values()}
        self.roles = snap.objects("admin_roles", "role_assignment") if out.may_use("admins") else None
        self.pim = _status(snap, "admin_roles", "pim_groups_status") or {}
        self.standing = self._standing()
        self.role_groups = self._role_groups()
        self.apps = self._apps()

    # -- What there is to reach ----------------------------------------------------------------------

    def _standing(self) -> dict[str, set[str]]:
        """The roles each account holds over the whole client all the time. One it can switch on doesn't count,
        even if it was switched on when the roles were read: it would come and go from this report otherwise."""
        eligible = {
            (r.get("principalId"), r.get("roleName")) for r in self.roles or [] if r.get("assignment") == "eligible"
        }
        held: dict[str, set[str]] = defaultdict(set)
        for r in self.roles or []:
            who = (r.get("principalId"), r.get("roleName"))
            if r.get("assignment") == "active" and ar.everywhere(r) and not r.get("activated") and who not in eligible:
                held[who[0]].add(who[1])
        return held

    def _role_groups(self) -> dict[str, list[dict]]:
        groups: dict[str, list[dict]] = defaultdict(list)
        for r in self.roles or []:
            if r.get("principalType") == "group" and r.get("principalId") and ar.matters(r):
                groups[r["principalId"]].append(r)
        return groups

    def _apps(self) -> dict[str, App]:
        rows = self.snap.objects(ar.COLLECTOR, "admin_app") if self.out.may_use("apps") else None
        apps = {a["_id"]: App(a) for a in rows or []}
        for r in self.roles or []:
            who = r.get("principalId")
            if not (who and ar.is_app(r.get("principalType")) and r.get("assignment") == "active"):
                continue
            if ar.matters(r) and ar.everywhere(r):
                app = apps.setdefault(who, App({"_id": who, "name": r.get("displayName"), "unread": True}))
                name = r.get("roleName") or "a role whose name wasn't read"
                if name not in app.roles:
                    app.roles.append(name)
        # What can act as another app only reaches as far as the furthest one, so those that need no help come first.
        self.strong: list[str] = []
        self._strong_ids: set[str] = set()
        for aid, app in apps.items():
            direct = [PERMISSION_POWERS.get(p) for p in app.row.get("permissions") or []]
            direct += [ROLE_POWERS.get(r) for r in app.roles]
            if any(p and not p.through for p in direct) and app.row.get("microsoft") is not True:
                self._strong_ids.add(aid)
                self.strong.append(app.name)
        for aid, app in apps.items():
            app.full, app.text = self._reach(aid, app)
        return {aid: app for aid, app in apps.items() if app.text}

    def _reach(self, aid: str, app: App) -> tuple[bool, str]:
        """Whether an app can reach everything, and what it can do in words ("" for nothing that matters here)."""
        full, can = False, []
        powers = [PERMISSION_POWERS.get(p) for p in app.row.get("permissions") or []]
        for power in powers + [ROLE_POWERS.get(r) for r in app.roles if r != GLOBAL_ADMIN]:
            if power is None or (power.through == GROUP and not self.role_groups):
                continue
            if power.through == GROUP:
                full |= any(self.reaches_all(r) for rows in self.role_groups.values() for r in rows)
            elif power.through == APP:
                full |= bool(self._strong_ids - {aid})
            else:
                full = True
            if power.can not in can:
                can.append(power.can)
        full |= GLOBAL_ADMIN in app.roles
        parts = [f"holds {listed(sorted(app.roles))}"] if app.roles else []
        if can:
            parts.append(f"can {listed(can, len(can))}")
        return full, ", and ".join(parts)

    def reaches_all(self, r: dict) -> bool:
        """Whether a role leads to everything: it is Global Administrator, or can hand it out."""
        power = ROLE_POWERS.get(r.get("roleName"))
        if power is None or not ar.everywhere(r):
            return False
        return not power.through or bool(self._strong_ids)

    def explained(self, rows: list[dict]) -> str:
        """A sentence for each role that reaches everything without its name saying so."""
        names = sorted({r["roleName"] for r in rows if self.reaches_all(r)} - {GLOBAL_ADMIN})
        alone = len({r.get("roleName") for r in rows}) == 1
        return "".join(f" {'That role' if alone else name} can {ROLE_POWERS[name].can}." for name in names)

    # -- Accounts ------------------------------------------------------------------------------------

    def _who(self, given: dict) -> tuple[str, Account]:
        """An owner or a role holder as an account: from Users when it's a person there, else from what was read
        with the group, app or role."""
        name = given.get("userPrincipalName") or given.get("upn")
        uid = given.get("principalId") or given.get("id") or self.by_upn.get(as_text(name).lower())
        user = self.users.get(uid) or {}
        label = user.get("userPrincipalName") or name or given.get("displayName") or given.get("name") or uid
        type_ = given.get("principalType") or given.get("type")
        app = ar.is_app(type_)
        guest = (user.get("userType") or given.get("userType")) == "Guest" or given.get("guest") is True
        if "accountEnabled" in user:
            blocked = user["accountEnabled"] is False
        else:
            blocked = type_ == "user" and False in (given.get("accountEnabled"), given.get("enabled"))
        kind = "App" if app else "Guest" if guest else "Person"
        return uid or f"name:{label}", Account(label or "Somebody whose name wasn't read", kind, blocked)

    def add(self, given: dict, route: str, full: bool, severity: str | None, how: str, todo: str) -> None:
        uid, account = self._who(given)
        account = self.accounts.setdefault(uid, account)
        if account.blocked:
            severity = "low"
        account.full |= full
        if RANK[severity] < RANK[account.severity]:
            account.severity = severity
        said = account.how.setdefault(route, [])
        if how not in said:
            said.append(how)
        if todo not in account.todo:
            account.todo.append(todo)

    def has(self, given: dict, roles: set[str]) -> bool:
        """Whether the account already holds everything a route leads to, all the time, so it's no route for it."""
        uid = self._who(given)[0]
        held = self.standing.get(uid, set())
        if GLOBAL_ADMIN in held:
            return True
        return bool(roles) and roles <= held

    # -- Each route ----------------------------------------------------------------------------------

    def switched_on(self) -> None:
        """Roles people can switch on for a while, themselves or by joining a group (PIM)."""
        settings = {s["_id"]: s for s in self.snap.objects("admin_roles", "role_setting") or []}
        found: dict[str, dict[tuple, list[dict]]] = defaultdict(lambda: defaultdict(list))
        for r in self.roles or []:
            if r.get("assignment") != "eligible" or r.get("principalType") == "group" or not r.get("principalId"):
                continue
            if not ar.matters(r) or self.has(r, {r.get("roleName")}):
                continue
            asked = {} if r.get("viaPim") else settings.get(r.get("roleDefinitionId")) or {}
            approval = asked.get("approval")
            second = True if asked.get("context") else asked.get("mfa")
            found[r["principalId"]][approval, second, r.get("viaGroup") or "", bool(r.get("viaPim"))].append(r)
        for ways in found.values():
            for (approval, second, group, joins), rows in ways.items():
                names = listed(sorted({_role(r) for r in rows}))
                full = any(self.reaches_all(r) for r in rows)
                how = f"Can switch on {names}"
                if group:
                    how += f" by joining the group {group}" if joins else f" through the group {group}"
                if approval:
                    how += ", once somebody approves it."
                elif approval is False and second:
                    how += ", with a second factor but nobody's approval."
                elif approval is False and second is False:
                    how += ", with no approval and no second factor asked for."
                else:
                    how += ". What that asks for wasn't read."
                how += self.explained(rows)
                severity = "medium" if full and approval is False and second is False else "low" if full else None
                self.add(rows[0], SWITCH, full, severity, how, _pim_todo(approval, second))

    def by_role(self) -> None:
        """Roles held all the time that can do more than their name says."""
        for r in self.roles or []:
            name, power = r.get("roleName"), ROLE_POWERS.get(r.get("roleName"))
            if power is None or r.get("principalType") != "user" or not r.get("principalId"):
                continue
            if name not in self.standing.get(r["principalId"], set()) or not self.reaches_all(r):
                continue
            if r.get("assignment") != "active" or self.has(r, set()):
                continue
            through = f" through the group {r['viaGroup']}" if r.get("viaGroup") else ""
            such = f", {listed(sorted(self.strong))} included" if power.through == APP else ""
            self.add(
                r,
                BY_ROLE,
                True,
                "medium",
                f"Holds {name}{through}, which can {power.can}{such}.",
                f"Protect this account like a Global Administrator's, or take {name} away if they don't need it.",
            )

    def by_group(self) -> None:
        """Owners of the groups that hold a role: they decide who is in it."""
        can_own: dict[str, list[dict]] = defaultdict(list)
        for o in self.snap.objects("admin_roles", "role_group_owner") or []:
            can_own[o.get("groupId")].append(o)
        for gid, rows in self.role_groups.items():
            name = rows[0].get("displayName") or "a group with no name"
            full = any(self.reaches_all(r) for r in rows)
            whole = any(ar.everywhere(r) for r in rows)
            gives = []
            for eligible, words in ((False, "hold"), (True, "can switch on")):
                if held := sorted({_role(r) for r in rows if (r.get("assignment") == "eligible") is eligible}):
                    gives.append(f"{words} {listed(held)}")
            what = f"the group {name}, whose members {' and '.join(gives)}.{self.explained(rows)}"
            roles = {_role(r) for r in rows}
            severity = "high" if full else "medium" if whole else "low"
            for o in self.owners_of(gid) or []:
                if not self.has(o, roles):
                    self.add(o, BY_GROUP, full, severity, f"Owns {what}", f"Take them off the owners of {name}.")
            for o in can_own[gid]:
                if not self.has(o, roles):
                    lower = "medium" if full else "low"
                    how = f"Can switch on being an owner of {what}"
                    self.add(o, BY_GROUP, full, lower, how, f"Take away their eligible ownership of {name}.")

    def owners_of(self, gid: str) -> list[dict] | None:
        """Who owns a group that holds a role, or None when that wasn't read."""
        if not self.out.may_use("group-structure"):
            return None
        for collector in ("group_nesting", "groups"):
            group = self._groups(collector).get(gid) or {}
            if isinstance(group.get("owners"), list):
                return group["owners"]
        return None

    def _groups(self, collector: str) -> dict[str, dict]:
        return {g["_id"]: g for g in self.snap.objects(collector, "group") or [] if g["_id"] in self.role_groups}

    def by_app(self) -> None:
        """Owners of the apps that could hand out admin rights, and whoever holds an admin role for one alone."""
        ids = {}
        for aid, app in self.apps.items():
            ids[aid] = ids[app.row.get("registrationId")] = app
            for o in app.row.get("owners") or []:
                self._controls(o, app, f"Owns the app {app.name}", f"Take them off the owners of {app.name}")
        for r in self.roles or []:
            app = ids.get(as_text(r.get("directoryScopeId")).strip("/")) if r.get("roleName") in APP_ROLES else None
            if app and r.get("principalId") and r.get("principalType") != "group":
                verb_ = "Can switch on" if r.get("assignment") == "eligible" else "Holds"
                held = f"{verb_} {r['roleName']} for the app {app.name}"
                self._controls(r, app, held, f"Take away their {r['roleName']} role for {app.name}")

    def _controls(self, given: dict, app: App, how: str, todo: str) -> None:
        if self.has(given, set(app.roles) if not app.row.get("permissions") else set()):
            return
        severity = "low" if app.off else "high" if app.full else "medium"
        said = f"{how}, which {app.text}."
        if app.off:
            said += " The app is switched off."
        self.add(given, BY_APP, app.full, severity, said, f"{todo}, or remove what the app no longer needs.")

    # -- How it went ---------------------------------------------------------------------------------

    def look(self) -> None:
        self._look_at_roles()
        self._look_at_groups()
        self._look_at_apps()

    def _look_at_roles(self) -> None:
        what = ("Who holds admin roles", "Roles people can switch on", "Groups people can join for a while")
        asks, custom = "What switching on a role asks for", "Custom admin roles"
        if not self.out.may_use("admins") or self.roles is None:
            words = WAITING if self.out.may_use("admins") else CLOSED
            self.looked += [_Look(w, "admins", words, True) for w in (*what, asks, custom)]
            return
        unread = {
            g: rows[0] for g, rows in self.role_groups.items() if any(r.get("membersRead") is False for r in rows)
        }
        self.looked.append(
            _Look(what[0], "admins", f"Not the members of {_names(unread.values())}", True)
            if unread
            else _Look(what[0], "admins", LOOKED_AT)
        )
        p2 = self.snap.capabilities.get("entra_p2")
        state = self.pim.get("roles")
        if state is None:  # stored before this was noted: somebody who can switch one on shows that it was read
            direct = any(r.get("assignment") == "eligible" and not r.get("viaPim") for r in self.roles)
            state = READ if direct else "unlicensed" if p2 is False else "waiting"
        self.looked.append(_pim_look(what[1], state))
        joined = self.pim.get("state")
        if joined == "none" or not self.role_groups:
            self.looked.append(_Look(what[2], "admins", NO_GROUPS))
        else:
            self.looked.append(_pim_look(what[2], joined, "Waiting for the client to approve a permission"))
        asked = _status(self.snap, "admin_roles", "role_setting_status") or {}
        self.looked.append(_pim_look(asks, asked.get("state")))
        own = {d["_id"]: d for d in self.snap.objects("admin_roles", "role_definition") or []}
        held = {r.get("roleDefinitionId") for r in self.roles}
        made = {d: own[d] for d in held if d in own and own[d].get("isBuiltIn") is False}
        self.looked.append(
            _Look(custom, "admins", f"Not what they allow: {_names(made.values())}", True)
            if made
            else _Look(custom, "admins", "None in use")
        )

    def _look_at_groups(self) -> None:
        what, key = "Owners of groups that hold an admin role", "group-structure"
        if not self.out.may_use(key):
            self.looked.append(_Look(what, key, CLOSED, True))
        elif self.roles is None:
            self.looked.append(_Look(what, key, "Needs the list of who holds admin roles", True))
        elif not self.role_groups:
            self.looked.append(_Look(what, key, NO_GROUPS))
        elif not self.snap.has("group_nesting") and not self.snap.has("groups"):
            self.looked.append(_Look(what, key, WAITING, True))
        else:
            unread = [rows[0] for gid, rows in self.role_groups.items() if self.owners_of(gid) is None]
            short = [rows[0] for gid, rows in self.role_groups.items() if self._cut(gid)]
            if unread:
                self.looked.append(_Look(what, key, f"Couldn't be read for {_names(unread)}", True))
            elif short:
                self.looked.append(_Look(what, key, f"Not every owner of {_names(short)}", True))
            else:
                self.looked.append(_Look(what, key, LOOKED_AT))

    def _cut(self, gid: str) -> bool:
        for collector in ("group_nesting", "groups"):
            group = self._groups(collector).get(gid) or {}
            if isinstance(group.get("owners"), list):
                return isinstance(group.get("ownerCount"), int) and group["ownerCount"] > len(group["owners"])
        return False

    def _look_at_apps(self) -> None:
        what, who = "What apps are allowed to do", "Who owns those apps"
        status = _status(self.snap, ar.COLLECTOR, "admin_apps_status")
        if not self.out.may_use("apps") or status is None:
            words = WAITING if self.out.may_use("apps") else CLOSED
            self.looked += [_Look(w, "apps", words, True) for w in (what, who)]
            return
        state = status.get("permissions")
        words = {READ: LOOKED_AT, CUT: "Only part of a very long list", ar.WAITING: WAITING}.get(state, NOT_READ)
        self.looked.append(_Look(what, "apps", words, state != READ))
        unread = [a.row for a in self.apps.values() if a.row.get("unread") or a.row.get("ownersRead") is False]
        if unread:
            self.looked.append(_Look(who, "apps", f"Couldn't be read for {_names(unread)}", True))
        elif state != READ:
            self.looked.append(_Look(who, "apps", "Only for the apps that were found", True))
        else:
            self.looked.append(_Look(who, "apps", LOOKED_AT if self.apps else "No app here has that much power"))


def _names(rows) -> str:
    return listed(sorted(str(r.get("displayName") or r.get("name") or "one with no name") for r in rows))


def _pim_look(what: str, state, waiting: str = "Not known until Admin roles is next collected") -> _Look:
    if state == READ:
        return _Look(what, "admins", LOOKED_AT)
    if state == "unlicensed":
        return _Look(what, "admins", NEEDS_P2)
    if state in ("waiting", None):
        return _Look(what, "admins", waiting, True)
    return _Look(what, "admins", NOT_READ, True)


def _pim_todo(approval, second) -> str:
    if approval:
        return "Check they still need the role."
    if approval is False and second:
        return "Check they still need the role, and have somebody approve each time it's switched on."
    if approval is False and second is False:
        return "Check they still need the role, and ask for a second factor and somebody's approval to switch it on."
    return "Check they still need the role, and what switching it on asks for."


@report(
    "routes-to-admin",
    "Routes to admin",
    "Who could end up with admin rights they don't hold all the time, by which route, and how to close it.",
    ("admin_roles", "users", "group_nesting", "groups", "app_consents", ar.COLLECTOR),
    group="identity",
    order=32,
    keywords="privilege escalation elevation attack path shadow admin hidden admins owner of app registration service "
    "principal role-assignable group pim eligible become global administrator tier 0",
    uses=("cleanup",),
    draws_on=("admins", "apps", "group-structure"),
    compared=False,  # each part's own report says what changed in it, to whoever can open that one
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not any(snap.has(c) for c in ("admin_roles", ar.COLLECTOR)):
        out.unavailable = "Admin roles haven't been collected yet. Refresh Admin roles on the client page."
        return
    f = _Finder(snap, out)
    f.by_group()
    f.by_app()
    f.by_role()
    f.switched_on()
    f.look()
    gaps = [look for look in f.looked if look.gap]

    people = Section(
        PEOPLE,
        ["Account", "Kind", "Could reach", "Route", "How", "What to do"],
        intro=f"One row for each account, the most serious first. {FULL} means Global Administrator, or a way to "
        "get it. The owners of a group decide who is in it, and an app's owners can act as the app. People who are "
        "Global Administrators all the time aren't listed: Admins and roles has them.",
        empty="Nobody was found, but some of it couldn't be read: see the last table."
        if gaps
        else "Nobody was found who could give themselves admin rights, in everything listed in the last table.",
        filter_columns=("Kind", "Could reach", "Route"),
        compare=False,
    )
    order = sorted(f.accounts.items(), key=lambda a: (RANK[a[1].severity], not a[1].full, str(a[1].label).lower()))
    for uid, a in order:
        routes = [r for r in ROUTES if r in a.how]
        how = " ".join(s for r in routes for s in a.how[r])
        people.add(
            [
                a.label,
                f"{a.kind} (blocked)" if a.blocked else a.kind,
                FULL if a.full else SOME,
                routes,
                f"{how} {BLOCKED}" if a.blocked else how,
                " ".join(a.todo),
            ],
            a.severity,
            key=uid,
        )
    out.sections = [people, _apps_table(f, gaps), _looked_table(f, out)]
    _tiles(out, f, people)
    if unread := [look.what for look in gaps if out.may_use(look.report)]:
        n = plural(len(unread), "thing")
        out.gaps = f"{n} {verb(len(unread), 'wasn', 'weren')}'t fully looked at"
        out.notes.append(
            f"A route could be missing, because {n} {verb(len(unread), 'wasn', 'weren')}'t fully looked at: "
            f"{', '.join(unread)}. {LOOKED}, below, says why."
        )
    out.footnote = (
        "This covers Entra ID's admin roles and what apps may do in Microsoft Graph. Roles inside Exchange, Intune, "
        "Azure and other services, and who could reset the password of somebody listed here, aren't looked at. "
        "Microsoft's own apps are listed only when somebody here owns one."
    )


def _apps_table(f: _Finder, gaps: list[_Look]) -> Section:
    apps = Section(
        APPS,
        ["App", "Could reach", "What it can do", "Made by", "Owners here", "What to do"],
        intro="An app uses these rights by itself, with nobody signed in and no second factor. Backup, security and "
        "management tools often have a good reason to. Look into any you don't recognise.",
        empty="No app was found, but not everything apps are allowed to do could be read: see the last table."
        if any(look.report in ("admins", "apps") for look in gaps)
        else "No app was found that could hand out admin rights.",
        filter_columns=("Could reach", "Made by"),
        compare=False,
    )
    rows = []
    for aid, app in f.apps.items():
        row = app.row
        owners = [o.get("upn") or o.get("name") or "Somebody" for o in row.get("owners") or []]
        if row.get("microsoft") is True and not owners:
            continue
        unread = row.get("unread") or row.get("ownersRead") is False
        by = "This client" if row.get("ownTenant") else row.get("publisher") or NOT_KNOWN
        if row.get("kind") == "ManagedIdentity":
            by = "Azure (managed identity)"
        text = app.text[:1].upper() + app.text[1:] + "." + (" Switched off." if app.off else "")
        todo = (
            "Remove it if nobody needs it any more."
            if app.off
            else "Check who looks after it and that it still needs this. If not, take the permission or role away."
        )
        severity = "low" if app.off or not app.full else "medium"
        cells = [app.name, FULL if app.full else SOME, text, by, "Not read" if unread else owners or "Nobody", todo]
        rows.append(((RANK[severity], not app.full, app.name.lower()), cells, severity, aid))
    for _, cells, severity, aid in sorted(rows, key=lambda r: r[0]):
        apps.add(cells, severity, key=aid)
    return apps


def _looked_table(f: _Finder, out: DataReport) -> Section:
    looked = Section(
        LOOKED,
        ["What", "How it went", "Report"],
        intro="Where the routes come from. Something that wasn't looked at says nothing about anyone, good or bad.",
        compare=False,
    )
    for look in f.looked:
        link = PageLink(DECLARED[look.report].title, f"/tenants/{out.tenant['id']}/data/{look.report}")
        looked.add([look.what, look.words, link], "low" if look.gap else None)
    return looked


def _tiles(out: DataReport, f: _Finder, people: Section) -> None:
    def tile(label: str, found: int, foot: str, tone: str, rows: Rows, *sources: str) -> Tile:
        unread = sum(look.gap for look in f.looked if not sources or look.report in sources)
        short = f"{plural(unread, 'thing')} couldn't be fully looked at"
        if not found and unread:
            return Tile(label, NOT_KNOWN, short, None, rows)
        return Tile(label, found, foot if found else "None found", tone if found else "ok", rows)

    accounts = list(f.accounts.values())
    apps = next(s for s in out.sections if s.title == APPS)
    full = [a for a in accounts if a.full]
    out.tiles = [
        tile(
            "Could reach full control",
            len(full),
            "As much as a Global Administrator",
            "bad" if any(a.severity == "high" for a in full) else "warn",
            Rows(PEOPLE, {"Could reach": FULL}),
        ),
        tile(
            "Through something they control",
            sum(any(r in a.how for r in CONTROLLED) for a in accounts),
            "A group or an app with admin rights",
            "bad" if any(a.severity == "high" for a in accounts) else "warn",
            Rows(PEOPLE, {"Route": CONTROLLED}),
            "admins",
            "apps",
            "group-structure",
        ),
        tile(
            "Can switch on a role",
            sum(SWITCH in a.how for a in accounts),
            "Admins only when they choose to be",
            "",
            Rows(PEOPLE, {"Route": SWITCH}),
            "admins",
        ),
        tile(APPS, len(apps.rows), "With nobody signed in", "warn", Rows(APPS), "admins", "apps"),
    ]
