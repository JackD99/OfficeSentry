"""Rows for the report library's reports on who can use each app and who looks after the ones registered here.

Apps and consents says who may use an app and who owns it in one cell each. These have a row for each person or group an
app was given to and for each owner, beside whether their account still works. Nothing here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime

from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section
from ..registry import source
from .apps_tables import (
    ACCESS,
    BLOCKED,
    ENABLED,
    GONE,
    IDENTITY,
    IDENTITY_KIND,
    MICROSOFT,
    NOT_COLLECTED,
    NOT_KNOWN,
    NOT_READ,
    NOTHING,
    Reading,
    _areas,
    _date,
    _flag,
    _state,
)

OPEN_TO, GIVEN, OWNED, OWNERS = (
    "Who each app is open to",
    "Who each app was given to",
    "Who owns each app",
    "App owners",
)
ANYBODY, CHOSEN, OFF = "Everyone here", "Only who it's given to", "Nobody: switched off"
PERSON, GROUP = "Person", "Group"
NO_OWNER = "Nobody"


class People:
    """What the client's directory says about an account."""

    def __init__(self, snap: TenantSnapshot):
        known, roles = snap.objects("users", "user"), snap.objects("admin_roles", "role_assignment")
        self.read = known is not None
        self.users = {u["_id"]: u for u in known or []}
        self.admins = None if roles is None else {r.get("principalId") for r in roles}

    @property
    def unread(self) -> tuple[str, ...]:
        return (*(() if self.read else ("Account", "Type")), *(() if self.admins is not None else ("Admin",)))

    def about(self, id_: str) -> tuple[str, str, str]:
        """Whether an account can sign in, whether it's a guest's and whether it's an admin's."""
        admin = NOT_KNOWN if self.admins is None else "Yes" if id_ in self.admins else "No"
        if not self.read:
            return NOT_KNOWN, NOT_KNOWN, admin
        user = self.users.get(id_)
        if user is None:
            return GONE, NOT_KNOWN, admin
        state = BLOCKED if user.get("accountEnabled") is False else ENABLED
        return state, "Guest" if user.get("userType") == "Guest" else "Member", admin

    def name(self, id_: str, otherwise: str) -> str:
        user = self.users.get(id_) or {}
        return user.get("userPrincipalName") or user.get("displayName") or otherwise


def _given(snap: TenantSnapshot, reading: Reading, people: People) -> tuple[Section, Section]:
    table = Section(
        OPEN_TO,
        ["App", "Open to", "People", "Groups", "Made by", "Reaches", "Risk", "Last used", "Activity"],
        intro="Unless somebody limited it, everyone here can sign in to an app, guests included. A group counts once, "
        "however many people are in it.",
        empty="No apps from outside Microsoft.",
        optional=("Risk", "Activity"),
    )
    rows = Section(
        GIVEN,
        ["App", "Given to", "Person or group", "Account", "Since", "Members", "Type", "Admin", "Last used"],
        intro="Apps that only let in whoever they were given to, with a row for each person and group.",
        empty="No app here is limited to chosen people, or none of those has been given to anybody.",
        optional=("Type", "Admin", "Last used"),
        about=("App", "Given to"),
    )
    asked = {
        sp["_id"]: (sp.get("assignmentRequired"), sp.get("type"))
        for sp in snap.objects("app_consents", "service_principal") or []
    }
    found = {g["_id"]: g for g in snap.objects("app_people", "app_user") or []}
    size = _group_sizes(snap)
    missing = cut = 0
    for app in reading.apps:
        limited, type_ = asked[app.id]
        if app.kind in (MICROSOFT, IDENTITY_KIND) or type_ != "Application":
            continue
        who = found.get(app.id)
        counts: list = ["", ""]
        if not app.on:
            open_to = OFF
        elif limited is False:
            open_to = ANYBODY
        elif limited is True:
            open_to = CHOSEN
            counts = [NOT_READ] * 2 if who is None else [who.get("users") or 0, who.get("groups") or 0]
        else:
            open_to, counts = NOT_READ, [NOT_READ] * 2
        lost = (limited is True and app.on and who is None) or open_to == NOT_READ
        missing += lost
        table.add(
            [
                app.name,
                open_to,
                *counts,
                app.maker,
                _areas(app.scopes | {p["permission"] for p in app.alone}),
                app.risk,
                app.last,
                app.activity,
            ],
            "medium" if open_to == ANYBODY and app.risk == "High" else None,
            key=app.id,
        )
        if open_to == NOT_READ or (limited is True and who is None):
            rows.add([app.name, *[NOT_READ] * 7, app.last], key=app.id)
        if limited is not True or who is None:
            continue
        cut += bool(who.get("cut"))
        for g in who.get("given") or []:
            person = g.get("type") == "User"
            state, sort, admin = people.about(g["id"]) if person else ("", "", "")
            members = "" if person else size.get(g["id"], NOT_KNOWN)
            rows.add(
                [
                    app.name,
                    people.name(g["id"], g["name"]) if person else g["name"],
                    PERSON if person else GROUP,
                    state,
                    _date(g.get("since")),
                    members,
                    sort,
                    admin,
                    app.last,
                ],
                "low" if state in (BLOCKED, GONE) or members == 0 else None,
                key=f"{app.id}:{g['id']}",
                person=g["id"] if person else None,
            )
    table.unread = (*reading.undated, *(("Open to", "People", "Groups") if missing == len(table.rows) else ()))
    rows.unread = (*people.unread, *reading.undated[:1], *(("Given to",) if cut else ()))
    table.worst_first()
    return table, rows


def _group_sizes(snap: TenantSnapshot) -> dict[str, int]:
    """How many members each group has, where that was read."""
    return {
        g["_id"]: g["memberCount"]
        for collector in ("group_nesting", "groups")
        for g in snap.objects(collector, "group") or []
        if isinstance(g.get("memberCount"), int)
    }


def _owned(snap: TenantSnapshot, reading: Reading, people: People, now: datetime) -> tuple[Section, Section]:
    table = Section(
        OWNED,
        ["App", "Owner", "Account", "Reaches", "Risk", "Working secrets and certificates", "Last used", "Created"]
        + ["Type", "Admin", "Owners", "Activity"],
        intro="Apps registered here, with a row for each owner. An owner can add a secret to the app and then do "
        "everything the app can.",
        empty="No apps are registered here.",
        optional=("Created", "Type", "Admin", "Owners", "Activity"),
        about=("App", "Owner"),
    )
    totals = Section(
        OWNERS,
        ["Owner", "Apps", "High-risk apps", "Account", "Type", "Admin"],
        intro="Everybody who owns an app registered here.",
        empty="Nobody owns an app registered here.",
        unread=people.unread,
    )
    found = {o["_id"]: o for o in snap.objects("app_people", "app_owner") or []}
    by_id = {a.app_id: a for a in reading.apps if a.app_id}
    held: dict[str, list[tuple[str, str]]] = {}
    missing = 0
    for app_id, r in sorted(reading.registrations.items(), key=lambda i: str(i[1].get("displayName") or "").lower()):
        app, owners = by_id.get(app_id), found.get(r["_id"])
        last, activity = reading.use(app_id)
        risk = app.risk if app else NOTHING
        missing += owners is None
        who = [None] if owners is None or not owners.get("owners") else owners["owners"]
        for o in who:
            if o is None:
                name, state, sort, admin = NO_OWNER, "", "", ""
                if owners is None:
                    name = state = sort = admin = NOT_READ
            elif o.get("type") == "user":
                state, sort, admin = people.about(o["id"])
                name = people.name(o["id"], o.get("upn") or o["name"])
                held.setdefault(o["id"], []).append((name, risk))
            else:
                name, state, sort, admin = o["name"], "An app", "", ""
            table.add(
                [
                    r.get("displayName") or app_id,
                    name,
                    state,
                    _areas(app.scopes | {p["permission"] for p in app.alone}) if app else "",
                    risk,
                    sum(_state(c, now) == "Working" for c in r.get("credentials") or []),
                    last,
                    _date(r.get("createdDateTime")),
                    sort,
                    admin,
                    NOT_READ if owners is None else owners.get("ownerCount") or 0,
                    activity,
                ],
                _flag(risk) if state in (BLOCKED, GONE) or name == NO_OWNER else None,
                key=f"{app_id}:{o['id'] if o else ''}",
                person=o["id"] if o and o.get("type") == "user" else None,
            )
    for id_, apps in sorted(held.items(), key=lambda i: (-len(i[1]), i[1][0][0].lower())):
        state, sort, admin = people.about(id_)
        high = sum(risk == "High" for _, risk in apps)
        totals.add(
            [apps[0][0], len(apps), high, state, sort, admin],
            "medium" if high and (state in (BLOCKED, GONE) or admin == "No") else None,
            key=id_,
            person=id_,
        )
    table.unread = (*people.unread, *reading.undated)
    if missing:
        totals.empty = "Who owns the apps hasn't been read yet."
    table.worst_first()
    return table, totals


@source(
    "app-people",
    "Who uses and owns apps",
    "Who each app is open to, who it was given to, and who owns the apps registered here.",
    ("app_consents", "app_people", "app_sign_ins", "users", "admin_roles", "groups", "group_nesting"),
    needs=(ACCESS, IDENTITY),
)
def app_people(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if snap.objects("app_consents", "service_principal") is None:
        out.unavailable = NOT_COLLECTED
        return
    if snap.objects("app_people", "app_owner") is None:
        out.unavailable = "Who uses and owns apps hasn't been collected yet. It's read after Apps and consents."
        return
    reading, people = Reading(snap, now), People(snap)
    out.sections = [*_given(snap, reading, people), *_owned(snap, reading, people, now)]
    lost = {row[0] for row in out.sections[2].rows if row[1] == NOT_READ}
    if lost:
        out.notes.append(f"Who owns {plural(len(lost), 'app')} couldn't be read, so this may be short.")
    unread = sum(a.unread and a.kind not in (MICROSOFT, IDENTITY_KIND) for a in reading.apps)
    if unread:
        out.notes.append(f"What {plural(unread, 'app')} may do by itself couldn't be read, so risk may be short.")
