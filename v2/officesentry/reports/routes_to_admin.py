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

from datetime import datetime

from .. import admin_routes as ar
from ..route_finder import BLOCKED, CONTROLLED, FULL, RANK, ROUTES, SOME, SWITCH, Finder, Look
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import DataReport, PageLink, Rows, Section, Tile
from .registry import DECLARED, report

PEOPLE = "Who could end up with admin rights"
APPS = "Apps that could hand out admin rights"
LOOKED = "What was looked at"
NOT_KNOWN = "Not known"


@report(
    "routes-to-admin",
    "Routes to admin",
    "Who could end up with admin rights they don't hold all the time, by which route, and how to close it.",
    ("admin_roles", "users", "group_nesting", "groups", "app_consents", "admin_units", ar.COLLECTOR),
    group="identity",
    order=32,
    keywords="privilege escalation elevation attack path shadow admin hidden admins owner of app registration service "
    "principal role-assignable group pim eligible become global administrator tier 0",
    uses=("cleanup",),
    draws_on=("admins", "apps", "group-structure", "admin-units"),
    compared=False,  # each part's own report says what changed in it, to whoever can open that one
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not any(snap.has(c) for c in ("admin_roles", ar.COLLECTOR)):
        out.unavailable = "Admin roles haven't been collected yet. Refresh Admin roles on the client page."
        return
    f = Finder(snap, out.may_use)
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
        else "Nobody was found in what the last table lists. That isn't proof that nobody could: the end of this page "
        "says what isn't looked at.",
        filter_columns=("Kind", "Could reach", "Route"),
        compare=False,
        about=("Account", "Could reach"),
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
        "This covers Entra ID's admin roles and what apps may do by themselves in Microsoft Graph. An empty list isn't "
        "proof that nobody could become an admin. Not looked at: roles inside Exchange, Intune, Azure and other "
        "services; who could reset the password of somebody listed here; what access packages give; permissions apps "
        "use on behalf of somebody signed in; partners' own admins; accounts synced from the client's own servers; "
        "and whoever controls the place an app runs or signs in from. Microsoft's own apps are listed only when "
        "somebody here owns one."
    )


def _apps_table(f: Finder, gaps: list[Look]) -> Section:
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
        about=("App", "Could reach"),
    )
    rows = []
    for aid, app in f.apps.items():
        row = app.row
        owners = [o.get("upn") or o.get("name") or "Somebody" for o in row.get("owners") or []]
        if not app.own or (row.get("microsoft") is True and not owners):
            continue
        if app.unread:
            owners = [*owners, "Others not read"] if owners else "Not read"
        by = "This client" if row.get("ownTenant") else row.get("publisher") or NOT_KNOWN
        if row.get("kind") == "ManagedIdentity":
            by = "Azure (managed identity)"
        text = app.text[:1].upper() + app.text[1:] + "." + (" Switched off." if app.off else "")
        todo = (
            "Remove it if nobody needs it any more."
            if app.off
            else "Check who looks after it and that it still needs this. If not, take the permission or role away."
        )
        severity = "medium" if app.full and not app.off else "low"
        cells = [app.name, FULL if app.full else SOME, text, by, owners or "Nobody", todo]
        rows.append(((RANK[severity], not app.full, app.name.lower()), cells, severity, aid))
    for _, cells, severity, aid in sorted(rows, key=lambda r: r[0]):
        apps.add(cells, severity, key=aid)
    return apps


def _looked_table(f: Finder, out: DataReport) -> Section:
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


def _tiles(out: DataReport, f: Finder, people: Section) -> None:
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
