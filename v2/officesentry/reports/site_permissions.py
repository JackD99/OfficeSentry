"""Site permissions: who is in each SharePoint site's groups, and what stopped following its permissions.

Reads the snapshots written by ``collectors/site_permissions.py`` (SharePoint's own API) and expands every
SharePoint group into its members, and Microsoft 365 groups into theirs where the Groups collection has them,
so "who can get into the Finance site, and through what" has one answer per person. Leads with what needs
attention: guests in an owners group, sites open to everyone, groups that hide who is in them, and lists and
subsites that don't follow their site's permissions. SharePoint doesn't tell a read-only app who holds which
permission level, so the report says so and goes by the group's role on the site instead.
"""

from __future__ import annotations

from datetime import datetime

from .. import site_groups
from ..collectors.sharepoint_lookup import is_system_site
from ..snapshot import TenantSnapshot
from ..text import counted, plural, verb
from .data_reports import DataReport, Link, Rows, Section, Tile, metric_trend
from .registry import report
from .set_aside import NoLicence

LISTED = 20  # sites named in a person's row before "and N more"
ROLE_TITLES = {"owners": "Owners", "members": "Members", "visitors": "Visitors"}
OTHER = "Other group"
RANK = [*ROLE_TITLES.values(), OTHER]  # most access to least, or unknown
HIDDEN = "Hidden by the group"
NOT_READ = "Not read"
INSIDE = "People and groups in it"
KIND_TITLES = {
    "person": "Person",
    "guest": "Guest",
    "group_members": "Microsoft 365 group",
    "group_owners": "Microsoft 365 group owners",
    "security_group": "Security group",
    "everyone": "Everyone",
    "everyone_but_guests": "Everyone",
}
WAITING = (
    "Waiting for the client to approve the SharePoint permission. Office Sentry reads SharePoint groups and "
    "lists with their own permissions through SharePoint's own API, which needs "
    "Sites.Read.All on Office 365 SharePoint Online. It comes with the next permission update: send the consent "
    "link from the client page to their Global Admin. Until then, Site access shows owners, admins and guests."
)
UNREADABLE = (
    "No site's permissions could be read on the last collection: SharePoint answered every site with an error. "
    "The run log on the client page has Microsoft's messages; the next collection tries again."
)
DENIED = (
    "SharePoint refused every site on the last collection, although this client has approved the permission Office "
    "Sentry asks for, so sending the consent link again won't help. The run log under Data collection says what was "
    "refused, with Microsoft's message. Site access still shows each site's owners, admins and guests."
)
LIMITS = (
    "SharePoint doesn't show read-only apps who holds which permission level. People given access to a site one by "
    "one aren't listed here, and a group whose level was changed looks like any other: owners normally have Full "
    "Control, members Edit and visitors Read. Site access lists what each site's default library grants, people "
    "included."
)


def _site_cell(row: dict):
    name = row.get("name") or row.get("url") or "?"
    url = row.get("url")
    return Link(name, url) if isinstance(url, str) and url else name


def _none_found(whole: str, unread: int, sites: int) -> str:
    """What an empty table says: that there are none, only when every site was read."""
    if not unread:
        return f"{whole}."
    if unread == sites:
        return "Couldn't be read; see the notes above."
    return f"{whole} on the sites that could be read."


def _role(group: dict) -> str:
    return ROLE_TITLES.get(group.get("role") or "", OTHER)


class _Directory:
    """People and groups from the Users and Groups collections, to expand groups into people."""

    def __init__(self, snap: TenantSnapshot):
        self.users = {u["_id"]: u for u in snap.objects("users", "user") or [] if isinstance(u, dict) and u.get("_id")}
        self.groups = {
            g["_id"].lower(): g for g in snap.objects("groups", "group") or [] if isinstance(g, dict) and g.get("_id")
        }

    def name(self, kind: str, gid) -> str | None:
        g = self.groups.get(str(gid or "").lower())
        return g.get("displayName") if g else None

    def people(self, kind: str, gid) -> tuple[list[tuple[str, bool]], bool]:
        """``([(address, is guest)], complete)`` for a Microsoft 365 group's members or owners, or a security
        group's members. Empty and incomplete when the group isn't known."""
        g = self.groups.get(str(gid or "").lower())
        if not g or not g.get("examined"):
            return [], False
        if kind == "group_owners":
            out = []
            for o in g.get("owners") or []:
                if isinstance(o, dict) and isinstance(o.get("upn"), str) and "#ext#" not in o["upn"].lower():
                    out.append((o["upn"].lower(), False))
            return out, True
        out = []
        for uid in g.get("memberIds") or []:
            u = self.users.get(uid)
            if not u:
                continue
            address = (u.get("userPrincipalName") or u.get("mail") or "").lower()
            if address and u.get("userType") != "Guest" and "#ext#" not in address:
                out.append((address, False))
        return out, bool(g.get("memberIdsComplete"))


def _who(p: dict, directory: _Directory) -> str:
    kind = p.get("kind")
    if kind in ("group_members", "group_owners", "security_group"):
        name = directory.name(kind, p.get("id")) or p.get("name") or "a group"
        return (
            f"Owners of {name}"
            if kind == "group_owners"
            else (name if kind == "security_group" else f"Members of {name}")
        )
    if kind in ("person", "guest") and isinstance(p.get("id"), str) and "@" in p["id"]:
        return p["id"]  # the address, which links to the person's page
    return p.get("name") or p.get("id") or "?"


def _people_of(p: dict, directory: _Directory) -> list[tuple[str, bool]]:
    """``(address, is guest)`` for everyone a SharePoint group's member stands for: one person, or a group's."""
    kind = p.get("kind")
    if kind in ("person", "guest"):
        return [(str(p.get("id") or p.get("name") or "?").lower(), kind == "guest")]
    if kind in site_groups.NESTED:
        guests = [(address, True) for address in site_groups.nested_guests(p, directory.groups)]
        return directory.people(kind, p.get("id"))[0] + guests
    return []


@report(
    "site-permissions",
    "Site permissions",
    "Who is in each SharePoint site's owners, members, visitors and other groups, and the lists, libraries and "
    "subsites with permissions of their own.",
    ("site_permissions", "groups", "users"),
    group="files",
    order=17,
    keywords="sharepoint groups permission levels full control inheritance broken unique lists "
    "libraries subsites who can access members visitors owners",
    uses=("sharing",),
)
def site_permissions(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = (snap.objects("site_permissions", "permissions_status") or [None])[0]
    if status is None:
        report.unavailable = (
            'Site permissions haven\'t been collected yet. Refresh "Site permissions" on the client page.'
        )
        return
    # Older collections stored a run that read no site at all as available, with every site unreadable.
    nothing_read = status.get("available") and not status.get("sites") and status.get("unreadable")
    if not status.get("available") or nothing_read:
        reason = "unreadable" if nothing_read else status.get("reason")
        report.unavailable = {
            "no_sharepoint": NoLicence("This tenant has no SharePoint licence."),
            "consent": WAITING,
            "no_certificate": "Office Sentry reads SharePoint permissions with the app's certificate, and this "
            "connection has none. Add the certificate under App connection.",
            "denied": DENIED,
            "unreadable": UNREADABLE,
        }.get(
            reason,
            "Office Sentry can't read this tenant's sites yet. It needs the Sites.Read.All permission: open the "
            "client page, send the consent link to the client's Global Admin again and ask them to accept.",
        )
        return
    rows = sorted(
        (
            r
            for r in snap.objects("site_permissions", "site") or []
            if isinstance(r, dict) and not is_system_site(r.get("url"))  # collected before 2.4.0
        ),
        key=lambda r: (r.get("name") or "").lower(),
    )
    directory = _Directory(snap)

    access = Section(
        "Who has access to each site",
        ["Site", "Who", "Type", "SharePoint group", "Role on the site", "Outside the organisation"],
        intro="Everyone in each site's SharePoint groups. Owners normally have Full Control, members can edit and "
        "visitors can read; another group may only be used on a list or library, or nowhere. Permissions on single "
        "files and folders are in File and folder permissions.",
        empty="No site has anyone in its SharePoint groups.",
        group="Site",
        filter_columns=("Type", "Role on the site", "Outside the organisation"),
        about=("Site", "Who", "SharePoint group", "Role on the site"),
    )
    groups = Section(
        "SharePoint groups",
        ["Site", "Group", "Role on the site", INSIDE, "Guests", "Group owner"],
        intro="Each site's owners, members and visitors groups and any others, and who can change them. A guest in "
        "an owners group has full control of the site. A group can show its members only to its own members; one "
        "that does says so here, which doesn't mean it's empty.",
        empty="No SharePoint groups.",
        filter_columns=("Role on the site", INSIDE),
        about=("Site", "Group"),
    )
    people: dict[str, dict] = {}
    everyone_sites: set[str] = set()
    hidden = 0
    for r in rows:
        site = r.get("name") or r.get("url") or "?"
        for g in site_groups.of(r):
            role, name = _role(g), g.get("name") or "?"
            guests: set[str] = set()
            for m in site_groups.members(g):
                kind = m.get("kind")
                inside = _people_of(m, directory)
                guests |= {address for address, guest in inside if guest}
                everyone = kind in ("everyone", "everyone_but_guests")
                if everyone and role != OTHER:
                    everyone_sites.add(r["_id"])
                flag = None
                if role == ROLE_TITLES["owners"] and (everyone or any(guest for _, guest in inside)):
                    flag = "high"
                elif kind == "everyone":
                    flag = "medium"
                elif everyone or m.get("outside"):
                    flag = "low"
                who = _who(m, directory)
                outside = bool(m.get("outside"))
                access.add([_site_cell(r), who, KIND_TITLES.get(kind, "Other"), name, role, outside], flag)
                for address, guest in inside:
                    entry = people.setdefault(address, {"guest": guest, "sites": {}})
                    entry["sites"].setdefault(r["_id"], (site, set()))[1].add(role)
            unseen = site_groups.hidden(g)
            hidden += unseen
            flag = "high" if guests and g.get("role") == "owners" else ("low" if guests else None)
            groups.add(
                [
                    _site_cell(r),
                    name,
                    role,
                    HIDDEN if unseen else g.get("memberCount", len(g["members"])),
                    "Unknown" if unseen else (sorted(guests) or "None"),
                    g.get("owner") or "Unknown",
                ],
                flag,
            )

    # None from a run where SharePoint wouldn't say; a run before those were kept has no count at all.
    no_lists = sum("listCount" in r and r["listCount"] is None for r in rows)
    no_subsites = sum("listCount" in r and r.get("subsiteCount") is None for r in rows)
    some_subsites = [n for r in rows if isinstance(n := r.get("subsitesUnread"), int) and n]
    lists = Section(
        "Lists and libraries with their own permissions",
        ["Site", "List or library", "Type", "Items"],
        intro="Lists and libraries that stopped following their site's permissions, so the site's groups don't say "
        "who can open them. Each is worth a look: the reason is often a one-off that was never undone. To see who "
        "can open one, open it in SharePoint, then its settings, then Permissions for this list or library.",
        empty=_none_found("Every list and library follows its site's permissions", no_lists, len(rows)),
        drifts=("Items",),
        about=("Site", "List or library"),
    )
    subsites = Section(
        "Subsites with their own permissions",
        ["Site", "Subsite"],
        intro="Subsites that don't follow their parent site's permissions.",
        empty=_none_found(
            "Every subsite follows its parent site's permissions", no_subsites + len(some_subsites), len(rows)
        ),
        about=("Site", "Subsite"),
    )
    for r in rows:
        for x in r.get("lists") or []:
            if isinstance(x, dict):
                title = x.get("title") or "?"
                cell = Link(title, x["url"]) if isinstance(x.get("url"), str) and x["url"] else title
                lists.add([_site_cell(r), cell, "Library" if x.get("library") else "List", x.get("items")])
        for w in r.get("subsites") or []:
            if isinstance(w, dict) and w.get("unique"):
                title = w.get("title") or w.get("url") or "?"
                subsites.add([_site_cell(r), Link(title, w["url"]) if isinstance(w.get("url"), str) else title])

    by_person = Section(
        "Access by person",
        ["Person", "Outside the organisation", "Sites", "Highest role", "Which sites"],
        intro="Everyone in at least one site's SharePoint groups, with guests first. Microsoft 365 groups are opened "
        "up into their people where the Groups collection has them; security groups aren't.",
        empty="Nobody is recorded in a site's SharePoint groups.",
        needs=("groups", "users"),
        filter_columns=("Outside the organisation", "Highest role"),
    )
    owning = 0  # guests in an owners group
    for address, entry in sorted(people.items(), key=lambda kv: (not kv[1]["guest"], -len(kv[1]["sites"]), kv[0])):
        sites = sorted(name for name, _ in entry["sites"].values())
        role = min((role for _, roles in entry["sites"].values() for role in roles), key=RANK.index)
        owns = entry["guest"] and role == ROLE_TITLES["owners"]
        owning += owns
        by_person.add(
            [
                address,
                entry["guest"],
                len(sites),
                role,
                sites[:LISTED] + ([f"and {len(sites) - LISTED} more"] if len(sites) > LISTED else []),
            ],
            "high" if owns else ("low" if entry["guest"] else None),
        )

    unique_lists = sum(int(r.get("uniqueListCount") or 0) for r in rows)
    guests_in = sum(1 for entry in people.values() if entry["guest"])
    report.tiles = [
        Tile(
            "Guests in an owners group",
            owning,
            "Can change who has access and delete anything",
            "bad" if owning else "ok",
            Rows("Access by person", {"Outside the organisation": "Yes", "Highest role": ROLE_TITLES["owners"]}),
            needs=("groups", "users"),
        ),
        Tile(
            "Guests in any group",
            guests_in,
            "Across every site's SharePoint groups",
            "warn" if guests_in else None,
            Rows("Access by person", {"Outside the organisation": "Yes"}),
            needs=("groups", "users"),
        ),
        Tile(
            "Sites open to everyone",
            len(everyone_sites),
            "Everyone or Everyone except external users",
            "warn" if everyone_sites else None,
            Rows("Who has access to each site", {"Type": "Everyone", "Role on the site": list(ROLE_TITLES.values())}),
        ),
        Tile(
            "Lists and libraries with their own permissions",
            NOT_READ if rows and no_lists == len(rows) else f"At least {unique_lists}" if no_lists else unique_lists,
            f"{plural(no_lists, 'site')} couldn't be read"
            if no_lists
            else f"On {plural(sum(1 for r in rows if r.get('uniqueListCount')), 'site')}",
            None,
            Rows("Lists and libraries with their own permissions"),
            metric_trend(snap, "site_permissions.unique_lists", now),
        ),
        Tile("Sites", len(rows), "Not counting OneDrives", rows=Rows("SharePoint groups", by="SharePoint group")),
    ]
    if hidden:
        report.tiles.insert(
            3,
            Tile(
                "Groups hiding their members",
                hidden,
                "Only their own members can see who is in them",
                "warn",
                Rows("SharePoint groups", {INSIDE: HIDDEN}),
            ),
        )
    report.sections = [access, groups, lists, subsites, by_person]
    report.notes.append(LIMITS)
    for unread, what in ((no_lists, "lists and libraries"), (no_subsites, "subsites")):
        if unread:
            report.notes.append(
                f"The {what} of {plural(unread, 'site')} couldn't be read; see the Site permissions collection's log."
            )
    if some_subsites:
        n = sum(some_subsites)
        report.notes.append(
            f"{counted(n, 'subsite')} couldn't be read in full, so {verb(n, 'it', 'they')} or one below may have "
            "permissions of its own that aren't listed here."
        )
    if status.get("unreadable"):
        report.notes.append(f"The permissions of {plural(status['unreadable'], 'site')} couldn't be read.")
    if not status.get("complete", True):
        report.notes.append("The last collection stopped before every site was read; the rest follow next night.")
    report.footnote = f"Read from SharePoint for {plural(len(rows), 'site')}."
