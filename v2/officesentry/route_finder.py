"""The routes to admin rights in what was collected: who could end up with rights they don't hold all the time, by
which route, and how reading each part went.

For the Routes to admin report, which leaves out what comes from a report the reader can't open (``may_use``), and for
the check on new routes (``checks/identity.py``), which reads all of it and names nobody. Reads stored data only.
"""

from __future__ import annotations

import base64
import hmac
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field

from . import admin_routes as ar
from . import outsiders
from .admin_routes import APP, APP_ROLES, CUT, GLOBAL_ADMIN, GROUP, PERMISSION_POWERS, READ, ROLE_POWERS, Power
from .snapshot import TenantSnapshot
from .text import listed, plural, verb
from .values import as_text

FULL, SOME = "Full control", "Some admin rights"
BY_GROUP = "Through a group they control"
BY_APP = "Through an app they control"
BY_ROLE = "Through a role that can do more"
SWITCH = "Can switch on a role"
ROUTES = (BY_GROUP, BY_APP, BY_ROLE, SWITCH)  # in the order a row says them
CONTROLLED = [BY_GROUP, BY_APP]
RANK = {"high": 0, "medium": 1, "low": 2, None: 3}
FOUND = ("high", "medium")  # the routes the check on new ones reports

UNLICENSED = "unlicensed"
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
    live: list[str] = field(default_factory=list)  # the sentences without references, less what's switched off


@dataclass
class App:
    """An app that could hand out admin rights: what's stored about it, the admin roles it holds, and the groups that
    hold a role and the other apps it controls."""

    row: dict
    given: list[dict] = field(default_factory=list)
    groups: set[str] = field(default_factory=set)
    runs: set[str] = field(default_factory=set)
    full: bool = False
    text: str = ""  # "holds Exchange Administrator, and can give anyone any admin role"
    idle: bool = False  # all it controls is apps that are switched off

    @property
    def name(self) -> str:
        return self.row.get("name") or "An app with no name"

    @property
    def roles(self) -> set[str]:
        return {_role(r) for r in self.given}

    @property
    def own(self) -> bool:
        """It holds a role or a permission itself, and isn't here only for what it controls."""
        return bool(self.given or self.row.get("permissions"))

    @property
    def off(self) -> bool:
        return self.row.get("enabled") is False

    @property
    def unread(self) -> bool:
        """Its owners weren't read."""
        return bool(self.row.get("unread")) or self.row.get("ownersRead") is False


@dataclass(frozen=True)
class Unit:
    """An administrative unit somebody can change the sign-in of everyone in, and who that includes."""

    name: str
    all: bool  # somebody who reaches everything is in it
    some: bool  # another admin is in it
    read: bool  # everyone in it is known


@dataclass(frozen=True)
class Route:
    """One account's way to admin rights through one group or app it controls, for the check on new ones."""

    reference: str
    severity: str
    later: bool  # it has to switch on being the group's owner first (PIM for groups)
    maybe_held: bool = False  # the account may already hold what it leads to, through a group that wasn't read
    further: str = ""  # what its reference would be if it reached everything, for one that doesn't


@dataclass
class Look:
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


class Finder:
    """Reads each source, works out the routes, and notes how reading each one went."""

    def __init__(self, snap: TenantSnapshot, may_use: Callable[[str], bool]):
        self.snap, self.may_use = snap, may_use
        self.routes: list[Route] = []  # through something they control
        self._key: str | None = None
        self.closed: set[str] = set()  # the references of a Global Administrator's, for whom nothing is a route
        self.looked: list[Look] = []
        self.unasked: set[str] = set()  # the roles whose rules for switching them on weren't read
        self.accounts: dict[str, Account] = {}
        self.users = {u["_id"]: u for u in snap.objects("users", "user") or []}
        self.by_upn = {as_text(u.get("userPrincipalName")).lower(): u["_id"] for u in self.users.values()}
        self.roles = snap.objects("admin_roles", "role_assignment") if may_use("admins") else None
        self.pim = _status(snap, "admin_roles", "pim_groups_status") or {}
        self.standing = self._standing()
        # The roles held all the time by the members of a group whose members weren't read: anyone could be one.
        self._unread_roles = {
            r.get("roleName")
            for r in self.roles or []
            if r.get("membersRead") is False and r.get("assignment") == "active" and ar.everywhere(r)
        }
        self._admins = [r for r in self.roles or [] if ar.matters(r) and ar.everywhere(r) and r.get("principalId")]
        units = self.snap.objects("admin_units", "admin_unit") if may_use("admin-units") else None
        self._units = {u["_id"]: u for u in units or []}
        self._full_ids: set[str] = set()  # the apps that reach everything...
        self._strong_ids: set[str] = set()  # ...and those of them somebody here can act as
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
        rows = self.snap.objects(ar.COLLECTOR, "admin_app") if self.may_use("apps") else None
        apps = {a["_id"]: App(a) for a in rows or []}

        def known(aid: str, name) -> App:  # one that Apps with admin power didn't read
            return apps.setdefault(aid, App({"_id": aid, "name": name, "unread": True}))

        for r in self.roles or []:
            if ar.is_app(r.get("principalType")) and r.get("assignment") == "active" and r.get("principalId"):
                if ar.matters(r):
                    known(r["principalId"], r.get("displayName")).given.append(r)
        self._by_scope = {}
        for aid, app in apps.items():
            self._by_scope[aid] = self._by_scope[app.row.get("registrationId")] = aid
        # What an app reaches by controlling something else that does.
        for gid in self.role_groups:
            for o in self.owners_of(gid) or []:
                if ar.is_app(o.get("type")) and o.get("id"):
                    known(o["id"], o.get("name")).groups.add(gid)
        for aid, app in list(apps.items()):
            for o in app.row.get("owners") or []:
                if ar.is_app(o.get("type")) and o.get("id") and o["id"] != aid:
                    known(o["id"], o.get("name")).runs.add(aid)
            app.runs |= {t for r in app.given if (t := self._one_app(r)) and t != aid}

        # Whoever can act as any app reaches as far as the furthest one, and so do the groups and apps that lead to
        # them. So go round until nothing more is reached.
        while True:
            found = {aid for aid, app in apps.items() if aid in self._full_ids or self._reaches_all(aid, app)}
            if found == self._full_ids:
                break
            self._full_ids = found
            self._strong_ids = {aid for aid in found if apps[aid].row.get("microsoft") is not True}
        for aid, app in apps.items():
            app.full, app.text = aid in self._full_ids, self._in_words(app, apps)
            app.idle = not (app.own or app.groups) and all(apps[t].off for t in app.runs)
        strong = [apps[aid] for aid in self._strong_ids]
        self.strong = sorted({a.name for a in strong if a.own or a.groups} or {a.name for a in strong})
        # What acting as any app gives when none reaches everything: the admin rights of the others.
        lesser = [
            app
            for aid, app in apps.items()
            if app.row.get("microsoft") is not True and aid not in self._strong_ids and self._more_than_apps(app)
        ]
        self.lesser = sorted({app.name for app in lesser})
        self._lesser_roles = None if any(self._powers(a) for a in lesser) else {r for a in lesser for r in a.roles}
        return {aid: app for aid, app in apps.items() if app.text}

    def _powers(self, app: App) -> list[Power]:
        """What its permissions let an app do, those that lead nowhere here left out."""
        powers = [PERMISSION_POWERS.get(p) for p in app.row.get("permissions") or []]
        return [p for p in powers if p and (p.through != GROUP or self.role_groups)]

    def _more_than_apps(self, app: App) -> bool:
        """Whether an app holds something worth having besides being able to act as other apps."""
        return bool(app.given or app.groups) or any(p.through != APP for p in self._powers(app))

    def _reaches_all(self, aid: str, app: App) -> bool:
        for power in self._powers(app) + [ROLE_POWERS[r["roleName"]] for r in app.given if self._everywhere(r)]:
            if power.through == APP:
                if self._strong_ids - {aid}:
                    return True
            elif power.through == GROUP:
                if any(self.reaches_all(r) for rows in self.role_groups.values() for r in rows):
                    return True
            elif power.full:
                return True
        led_to = [r for r in app.given if not ar.everywhere(r)] + [r for g in app.groups for r in self.role_groups[g]]
        return bool(app.runs & self._full_ids) or any(self.reaches_all(r) for r in led_to)

    @staticmethod
    def _everywhere(r: dict) -> bool:
        return ar.everywhere(r) and r.get("roleName") in ROLE_POWERS

    def _in_words(self, app: App, apps: dict[str, App]) -> str:
        """What an app can do: "holds Exchange Administrator, and can give anyone any admin role". Empty when
        that's nothing that matters here."""
        can = [p.can for p in self._powers(app)]
        can += [self._can(r) for r in app.given if r.get("roleName") != GLOBAL_ADMIN and self._can(r)]
        if app.groups:
            names = sorted({self.role_groups[g][0].get("displayName") or "a group with no name" for g in app.groups})
            can.append(f"put anyone in {listed(names)}")
        if app.runs:
            can.append(f"act as {listed(sorted({apps[t].name for t in app.runs}))}")
        parts = [f"holds {listed(sorted(app.roles))}"] if app.given else []
        if can := list(dict.fromkeys(can)):
            parts.append(f"can {listed(can, len(can))}")
        return ", and ".join(parts)

    def _one_app(self, r: dict) -> str | None:
        """The app a role was given for alone, when it's one of these."""
        if r.get("roleName") not in APP_ROLES or ar.everywhere(r):
            return None
        return self._by_scope.get(as_text(r.get("directoryScopeId")).strip("/"))

    def unit(self, r: dict) -> Unit | None:
        """The administrative unit a role covers, when the role reaches the admins in it too."""
        scope = as_text(r.get("directoryScopeId"))
        if r.get("roleName") != ar.UNIT_ROLE or not scope.startswith(ar.UNIT_SCOPE):
            return None
        uid = scope.removeprefix(ar.UNIT_SCOPE)
        about = self._units.get(uid) or {}
        members, count = about.get("userIds"), about.get("userCount")
        read = isinstance(members, list) and about.get("examined") is True and about.get("membersComplete") is True
        inside = set(members or []) - {r.get("principalId")}
        return Unit(
            about.get("displayName") or "one whose name wasn't read",
            bool(inside & {a["principalId"] for a in self._admins if self.reaches_all(a)}),
            bool(inside & {a["principalId"] for a in self._admins}),
            read and count == len(members),
        )

    def reaches_all(self, r: dict) -> bool:
        """Whether a role leads to everything: it is Global Administrator, or can hand it out or act as it."""
        power = ROLE_POWERS.get(r.get("roleName"))
        if power is None:
            return False
        if ar.everywhere(r):
            return bool(self._strong_ids) if power.through else power.full
        if unit := self.unit(r):
            return unit.all
        return self._one_app(r) in self._full_ids

    def _can(self, r: dict) -> str:
        """What a role lets its holder do that its name doesn't say, or "" """
        if ar.everywhere(r):
            power = ROLE_POWERS.get(r.get("roleName"))
            return power.can if power else ""
        if unit := self.unit(r):
            whom = (
                ", Global Administrators or their equals included"
                if unit.all
                else ". Whether that includes admins isn't known"
                if not unit.read
                else ", admins included"
                if unit.some
                else ""
            )
            return f"change how anyone in the administrative unit {unit.name} signs in{whom}"
        return ""

    def explained(self, rows: list[dict]) -> str:
        """A sentence for each role that reaches everything without its name saying so."""
        said = {_role(r): self._can(r) for r in rows if self.reaches_all(r) and r["roleName"] != GLOBAL_ADMIN}
        alone = len({_role(r) for r in rows}) == 1
        return "".join(f" {'That role' if alone else name} can {can}." for name, can in sorted(said.items()) if can)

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
        # A group's or an app's owners say less about themselves than Users does.
        marked = outsiders.GUEST if given.get("guest") is True else user.get("userType") or given.get("userType")
        kind = outsiders.kind({"userPrincipalName": name, **user, "userType": marked})
        if "accountEnabled" in user:
            blocked = user["accountEnabled"] is False
        else:
            blocked = type_ == "user" and False in (given.get("accountEnabled"), given.get("enabled"))
        if app:
            kind = "App"
        elif kind == outsiders.MEMBER:
            kind = "Person" if user or not ar.kind_unread(type_) else "Not known"
        return uid or f"name:{label}", Account(label or "Somebody whose name wasn't read", kind, blocked)

    def add(
        self,
        given: dict,
        route: str,
        full: bool,
        severity: str | None,
        how: str,
        todo: str,
        over: str = "",  # the group or app it's through, for a route through something they control
        later: bool = False,
        roles: set[str] | None = None,  # what it leads to, for a route through something they control
        off: bool = False,  # what it's through is switched off
    ) -> None:
        uid, account = self._who(given)
        account = self.accounts.setdefault(uid, account)
        if account.blocked:
            severity = "low"
        if not off and how not in account.live:
            account.live.append(how)
        if over and severity in FOUND:
            # The same account and thing reaching further than before is another route.
            furthest = self.reference(uid, over, FULL)
            maybe_held = self._covers(self.standing.get(uid, set()) | self._unread_roles, roles or set())
            found = Route(furthest, severity, later, maybe_held)
            if not full:
                found = Route(self.reference(uid, over, SOME), severity, later, maybe_held, furthest)
            if found not in self.routes:
                self.routes.append(found)
            how += f" Reference {found.reference}."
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
        return self._covers(self.standing.get(self._who(given)[0], set()), roles)

    @staticmethod
    def _covers(held: set[str], roles: set[str]) -> bool:
        return GLOBAL_ADMIN in held or (bool(roles) and roles <= held)

    def no_route(self, given: dict, roles: set[str], over: str) -> bool:
        """``has``, for a route through the group or app ``over``. A Global Administrator already has everything, so
        whatever else wasn't read, one of theirs that was found before isn't a route now (``closed``)."""
        uid = self._who(given)[0]
        if over and GLOBAL_ADMIN in self.standing.get(uid, set()):
            self.closed |= {self.reference(uid, over, FULL), self.reference(uid, over, SOME)}
        return self.has(given, roles)

    def reference(self, *parts: str) -> str:
        """The same short code for the same route on every collection, which says nothing without the report."""
        if self._key is None:
            self._key = self.snap.conn.execute("SELECT value FROM settings WHERE key = 'routes.key'").fetchone()[0]
        text = "\n".join(str(p) for p in (self.snap.tenant["id"], *parts))
        return base64.b32encode(hmac.digest(self._key.encode(), text.encode(), "sha256"))[:8].decode()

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
                if approval is None or second is None:
                    self.unasked |= {_role(r) for r in rows if not joins}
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
        later = self._eligible()
        for r in self.roles or []:
            name, power = r.get("roleName"), ROLE_POWERS.get(r.get("roleName"))
            type_, who = r.get("principalType"), r.get("principalId")
            if power is None or type_ == "group" or ar.is_app(type_) or not who:
                continue
            if r.get("assignment") != "active" or r.get("activated") or (who, name, r.get("directoryScopeId")) in later:
                continue
            full, unit, such = self.reaches_all(r), self.unit(r), ""
            if not ar.everywhere(r) and (unit is None or (unit.read and not unit.some)):
                continue
            if ar.everywhere(r) and power.through == APP:
                if not full and not self.lesser:
                    continue
                such = f", {listed(self.strong if full else self.lesser)} included"
            if self.has(r, set() if full or unit else self._lesser_roles or set()):
                continue
            through = f" through the group {r['viaGroup']}" if r.get("viaGroup") else ""
            self.add(
                r,
                BY_ROLE,
                full,
                "medium" if full else "low",
                f"Holds {name}{through}, which can {self._can(r)}{such}.",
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
            later = {self._who(o)[0] for o in can_own[gid]}
            for o in self.owners_of(gid) or []:
                if not self.no_route(o, roles, gid):
                    # Switched on for now is the same route as being able to, not another that comes and goes.
                    over = "" if self._who(o)[0] in later else gid
                    todo = f"Take them off the owners of {name}."
                    self.add(o, BY_GROUP, full, severity, f"Owns {what}", todo, over, roles=roles)
            for o in can_own[gid]:
                if not self.no_route(o, roles, gid):
                    lower = "medium" if full else "low"
                    how = f"Can switch on being an owner of {what}"
                    todo = f"Take away their eligible ownership of {name}."
                    self.add(o, BY_GROUP, full, lower, how, todo, gid, True, roles)

    def owners_of(self, gid: str) -> list[dict] | None:
        """Who owns a group that holds a role, or None when that wasn't read."""
        if not self.may_use("group-structure"):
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
        for aid, app in self.apps.items():
            for o in app.row.get("owners") or []:
                self._controls(o, app, f"Owns the app {app.name}", f"Take them off the owners of {app.name}", aid)
        switched = self._eligible()
        for r in self.roles or []:
            app = self.apps.get(self._one_app(r))
            if app and r.get("principalId") and r.get("principalType") != "group":
                later = r.get("assignment") == "eligible"
                held = f"{'Can switch on' if later else 'Holds'} {r['roleName']} for the app {app.name}"
                # Switched on for now is the same route as being able to, not another that comes and goes.
                same = not later and (r["principalId"], r["roleName"], r.get("directoryScopeId")) in switched
                over = "" if same else app.row["_id"]
                self._controls(r, app, held, f"Take away their {r['roleName']} role for {app.name}", over, later)

    def _eligible(self) -> set[tuple]:
        """The roles people can switch on: one of them switched on for now isn't one they hold all the time."""
        return {
            (r.get("principalId"), r.get("roleName"), r.get("directoryScopeId"))
            for r in self.roles or []
            if r.get("assignment") == "eligible"
        }

    def _controls(self, given: dict, app: App, how: str, todo: str, over: str = "", later: bool = False) -> None:
        only_roles = not (app.row.get("permissions") or app.groups or app.runs)
        roles = app.roles if only_roles else set()
        if self.no_route(given, roles, over):
            return
        severity = "low" if app.off or app.idle else "high" if app.full else "medium"
        said = f"{how}, which {app.text}."
        if app.off:
            said += " The app is switched off."
        elif app.idle:
            said += " What it can act as is switched off."
        self.add(
            given,
            BY_APP,
            app.full,
            severity,
            said,
            f"{todo}, or remove what the app no longer needs.",
            over,
            later,
            roles,
            off=app.off or app.idle,
        )

    # -- How it went ---------------------------------------------------------------------------------

    def look(self) -> None:
        self._look_at_roles()
        self._look_at_units()
        self._look_at_groups()
        self._look_at_apps()

    def missing(self) -> str:
        """The source the routes can't do without that wasn't read, or "": without it a route that was there all along
        could look new."""
        if self.roles is None:
            return "who holds admin roles"
        if not self.snap.has("users"):
            return "the client's accounts"
        if self.pim.get("roles") not in (READ, UNLICENSED):
            return "who can switch on an admin role"
        if self.pim.get("state") not in (READ, UNLICENSED, "none"):
            return "who can join or run a group that holds an admin role for a while"
        if (_status(self.snap, ar.COLLECTOR, "admin_apps_status") or {}).get("permissions") not in (READ, CUT):
            return "what apps are allowed to do"
        return ""

    def gaps(self) -> list[str]:
        """What was read in part, by kind and number: the report says which (``look``). A route that's here is real,
        but one that isn't may only be out of sight."""
        out = []
        if n := sum(any(r.get("membersRead") is False for r in rows) for rows in self.role_groups.values()):
            out.append(f"the members of {plural(n, 'group')} that {verb(n, 'holds', 'hold')} an admin role")
        if n := len(self._kinds_unread()):
            out.append(f"who holds {plural(n, 'admin role')}")
        if n := len({u.name for u in self._units_covered() if not u.read}):
            out.append(f"who is in {plural(n, 'administrative unit')}")
        if not out and self.snap.runs["admin_roles"]["status"] != "succeeded":
            out.append("part of Admin roles")
        if n := sum(self.owners_of(gid) is None or self._cut(gid) for gid in self.role_groups):
            out.append(f"every owner of {plural(n, 'group')} that {verb(n, 'holds', 'hold')} an admin role")
        status = _status(self.snap, ar.COLLECTOR, "admin_apps_status") or {}
        apps = ["all of a very long list of what apps are allowed to do"] if status.get("permissions") == CUT else []
        if n := sum(a.unread for a in self.apps.values()):
            apps.append(f"who owns {plural(n, 'app')}")
        if not apps and self.snap.runs[ar.COLLECTOR]["status"] != "succeeded":
            apps.append("part of Apps with admin power")
        return out + apps

    def _kinds_unread(self) -> list[dict]:
        """The roles held by something Microsoft gave no details of: it could be a group, whose owners matter."""
        return [r for r in self.roles or [] if ar.matters(r) and ar.kind_unread(r.get("principalType"))]

    def _units_covered(self) -> set[Unit]:
        return {u for r in self.roles or [] if (u := self.unit(r))}

    def _look_at_units(self) -> None:
        """Only when a role that reaches the admins in a unit was given for one."""
        what, units = "Who is in the administrative units a role covers", self._units_covered()
        if not units:
            return
        if not self.may_use("admin-units"):
            self.looked.append(Look(what, "admin-units", CLOSED, True))
        elif unread := sorted({u.name for u in units if not u.read}):
            words = f"Not everyone in {listed(unread)}" if self.snap.has("admin_units") else WAITING
            self.looked.append(Look(what, "admin-units", words, True))
        else:
            self.looked.append(Look(what, "admin-units", LOOKED_AT))

    def _look_at_roles(self) -> None:
        what = ("Who holds admin roles", "Roles people can switch on", "Groups people can join for a while")
        asks, custom = "What switching on a role asks for", "Custom admin roles"
        if not self.may_use("admins") or self.roles is None:
            words = WAITING if self.may_use("admins") else CLOSED
            self.looked += [Look(w, "admins", words, True) for w in (*what, asks, custom)]
            return
        unread = {
            g: rows[0] for g, rows in self.role_groups.items() if any(r.get("membersRead") is False for r in rows)
        }
        no_details = sorted({_role(r) for r in self._kinds_unread()})
        short = [f"Not the members of {_names(unread.values())}"] if unread else []
        if no_details:
            short.append(f"Microsoft gave no details of who holds {listed(no_details)}")
        self.looked.append(Look(what[0], "admins", ". ".join(short) or LOOKED_AT, bool(short)))
        p2 = self.snap.capabilities.get("entra_p2")
        state = self.pim.get("roles")
        if state is None:  # stored before this was noted: somebody who can switch one on shows that it was read
            direct = any(r.get("assignment") == "eligible" and not r.get("viaPim") for r in self.roles)
            state = READ if direct else UNLICENSED if p2 is False else "waiting"
        self.looked.append(_pim_look(what[1], state))
        joined = self.pim.get("state")
        if joined == "none" or not self.role_groups:
            self.looked.append(Look(what[2], "admins", NO_GROUPS))
        else:
            self.looked.append(_pim_look(what[2], joined, "Waiting for the client to approve a permission"))
        state = (_status(self.snap, "admin_roles", "role_setting_status") or {}).get("state")
        if state == READ and self.unasked:
            self.looked.append(Look(asks, "admins", f"Not for {listed(sorted(self.unasked))}", True))
        else:
            self.looked.append(_pim_look(asks, state))
        own = {d["_id"]: d for d in self.snap.objects("admin_roles", "role_definition") or []}
        held = {r.get("roleDefinitionId") for r in self.roles}
        made = {d: own[d] for d in held if d in own and own[d].get("isBuiltIn") is False}
        self.looked.append(
            Look(custom, "admins", f"Not what they allow: {_names(made.values())}", True)
            if made
            else Look(custom, "admins", "None in use")
        )

    def _look_at_groups(self) -> None:
        what, key = "Owners of groups that hold an admin role", "group-structure"
        if not self.may_use(key):
            self.looked.append(Look(what, key, CLOSED, True))
        elif self.roles is None:
            self.looked.append(Look(what, key, "Needs the list of who holds admin roles", True))
        elif not self.role_groups:
            self.looked.append(Look(what, key, NO_GROUPS))
        elif not self.snap.has("group_nesting") and not self.snap.has("groups"):
            self.looked.append(Look(what, key, WAITING, True))
        else:
            unread = [rows[0] for gid, rows in self.role_groups.items() if self.owners_of(gid) is None]
            short = [rows[0] for gid, rows in self.role_groups.items() if self._cut(gid)]
            if unread:
                self.looked.append(Look(what, key, f"Couldn't be read for {_names(unread)}", True))
            elif short:
                self.looked.append(Look(what, key, f"Not every owner of {_names(short)}", True))
            else:
                self.looked.append(Look(what, key, LOOKED_AT))

    def _cut(self, gid: str) -> bool:
        for collector in ("group_nesting", "groups"):
            group = self._groups(collector).get(gid) or {}
            if isinstance(group.get("owners"), list):
                return isinstance(group.get("ownerCount"), int) and group["ownerCount"] > len(group["owners"])
        return False

    def _look_at_apps(self) -> None:
        what, who = "What apps are allowed to do", "Who owns those apps"
        status = _status(self.snap, ar.COLLECTOR, "admin_apps_status")
        if not self.may_use("apps") or status is None:
            words = WAITING if self.may_use("apps") else CLOSED
            self.looked += [Look(w, "apps", words, True) for w in (what, who)]
            return
        state = status.get("permissions")
        words = {READ: LOOKED_AT, CUT: "Only part of a very long list", ar.WAITING: WAITING}.get(state, NOT_READ)
        self.looked.append(Look(what, "apps", words, state != READ))
        unread = [a.row for a in self.apps.values() if a.unread]
        if unread:
            self.looked.append(Look(who, "apps", f"Couldn't be read for {_names(unread)}", True))
        elif state != READ:
            self.looked.append(Look(who, "apps", "Only for the apps that were found", True))
        else:
            self.looked.append(Look(who, "apps", LOOKED_AT if self.apps else "No app here has that much power"))


def _names(rows) -> str:
    return listed(sorted(str(r.get("displayName") or r.get("name") or "one with no name") for r in rows))


def _pim_look(what: str, state, waiting: str = "Not known until Admin roles is next collected") -> Look:
    if state == READ:
        return Look(what, "admins", LOOKED_AT)
    if state == UNLICENSED:
        return Look(what, "admins", NEEDS_P2)
    if state in ("waiting", None):
        return Look(what, "admins", waiting, True)
    return Look(what, "admins", NOT_READ, True)


def _pim_todo(approval, second) -> str:
    if approval:
        return "Check they still need the role."
    if approval is False and second:
        return "Check they still need the role, and have somebody approve each time it's switched on."
    if approval is False and second is False:
        return "Check they still need the role, and ask for a second factor and somebody's approval to switch it on."
    return "Check they still need the role, and what switching it on asks for."
