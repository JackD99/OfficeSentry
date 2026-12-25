"""Site access: who owns, administers and can reach each SharePoint site.

Reads the snapshots written by ``collectors/site_access.py`` (with the usage report for activity and
sharing counts) and leads with what needs attention: sites nobody owns, sites with a single owner,
guests, and sites open to everyone in the organisation.
"""

from __future__ import annotations

from datetime import datetime

from ..collectors.sharepoint_lookup import is_system_site
from ..snapshot import TenantSnapshot
from ..text import plural
from ..usage_sites import finder
from .data_reports import Chart, DataReport, Link, Rows, Section, Tile, _date, metric_trend
from .registry import report
from .set_aside import NoLicence
from .sharepoint import site_type

LISTED = 20  # sites named in a person's row before "and N more"

EVERYONE_WORDS = {"all": "Yes, including guests", "members": "Yes"}
WAITING_NOTE = (
    "Members of SharePoint groups on {sites} with no Microsoft 365 group aren't listed here; those sites show "
    "their site administrators and what the default library grants. The Site permissions report lists every "
    "SharePoint group and its members{once}."
)
ONCE_APPROVED = " once the client approves the SharePoint permission"


def _site_cell(row: dict):
    name = row.get("name") or row.get("url") or "?"
    url = row.get("url")
    return Link(name, url) if isinstance(url, str) and url else name


def _admins(r: dict) -> list[str] | str:
    """A site's administrators: people, then the groups and Entra roles that administer it."""
    return [*_names(r.get("admins") or []), *(r.get("adminGroups") or [])] or "None recorded"


def _names(people: list, key: str = "name") -> list[str]:
    return [p.get(key) or p.get("upn") or "?" for p in people if isinstance(p, dict)]


def _problem(row: dict) -> str | None:
    count = row.get("ownerCount")
    if count is None:
        return None
    if count == 0:
        return "No owner"
    if count == 1:
        return "One owner"
    return None


def _owners(row: dict) -> list[str]:
    out = []
    for o in row.get("owners") or []:
        if isinstance(o, dict):
            out.append((o.get("name") or o.get("upn") or "?") + ("" if o.get("enabled", True) else " (disabled)"))
    return out


def _members(row: dict) -> str | int:
    if row.get("memberCount") is not None:
        return row["memberCount"]
    if row.get("group"):
        return "Unknown"
    return f"{plural(row.get('people') or 0, 'person')} recorded" if row.get("userList") else "Unknown"


def _group_guests(row: dict, groups: dict) -> tuple[int | None, set[str]]:
    """How many guests are members of the site's Microsoft 365 group, and their addresses, from the Groups
    collection (the site's own guest list also holds guests given access on the site itself)."""
    group = row.get("group") if isinstance(row.get("group"), dict) else None
    found = groups.get((group or {}).get("id") or "")
    if not isinstance(found, dict) or not found.get("examined"):
        return None, set()
    addresses = {g.lower() for g in found.get("guests") or [] if isinstance(g, str)}
    count = found.get("guestCount")
    return (count if isinstance(count, int) else len(addresses)), addresses


def _access_rows(row: dict, groups: dict) -> list[tuple[list, str | None]]:
    """What the site grants and to whom, from the default library, the group and the site's user list."""
    rows: list[tuple[list, str | None]] = []
    seen: set[tuple[str, str]] = set()
    site = _site_cell(row)
    group = row.get("group") if isinstance(row.get("group"), dict) else None
    group_guests, in_group = _group_guests(row, groups)
    if group and row.get("ownerSource") == "group":
        owners = _owners(row)
        rows.append(
            (
                [
                    site,
                    f"Owners of {group.get('name') or 'the Microsoft 365 group'}: {', '.join(owners) or 'nobody'}",
                    "Microsoft 365 group",
                    "Full control",
                    False,
                ],
                None,
            )
        )
        members = row.get("memberCount")
        guests = group_guests or 0
        if members is not None:
            text = f"Members of {group.get('name') or 'the Microsoft 365 group'}: {plural(members, 'person')}"
            if guests:
                text += f", {guests:,} of them {'a guest' if guests == 1 else 'guests'}"
            rows.append(([site, text, "Microsoft 365 group", "Edit", guests > 0], "low" if guests else None))
    for a in row.get("access") or []:
        if not isinstance(a, dict):
            continue
        key = (str(a.get("who")), str(a.get("how")))
        if key in seen:
            continue
        seen.add(key)
        outside = bool(a.get("outside"))
        flag = "medium" if a.get("how") == "Sharing link" and outside else ("low" if outside else None)
        rows.append(([site, a.get("who") or "?", a.get("how") or "?", a.get("can") or "Unknown", outside], flag))
    if row.get("everyone") and not any(r[0][2] == "Everyone" for r in rows):
        who = "Everyone, including guests" if row["everyone"] == "all" else "Everyone in the organisation"
        rows.append(([site, who, "Everyone", "Given access on the site", row["everyone"] == "all"], None))
    listed = {r[0][1] for r in rows}
    for g in row.get("guests") or []:
        if isinstance(g, str) and g not in listed and g.lower() not in in_group:  # group guests are counted above
            rows.append(([site, g, "Guest", "Given access on the site", True], "low"))
    return rows


@report(
    "site-access",
    "Site access",
    "Who owns, administers and can reach each SharePoint site: ownerless sites, guests, and sites open to "
    "everyone in the organisation.",
    ("site_access", "sharepoint_usage", "groups", "users"),
    group="files",
    order=15,
    keywords="owners admins administrators guests permissions members everyone ownerless who can access",
    uses=("sharing",),
)
def site_access(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = (snap.objects("site_access", "access_status") or [None])[0]
    if status is None:
        report.unavailable = 'Site access hasn\'t been collected yet. Refresh "Site access" on the client page.'
        return
    if not status.get("available"):
        report.unavailable = (
            NoLicence("This tenant has no SharePoint licence.")
            if status.get("reason") == "no_sharepoint"
            else "Office Sentry can't read this tenant's sites yet. It needs the Sites.Read.All permission: "
            "open the client page, send the consent link to the client's Global Admin again and ask them "
            "to accept."
        )
        return
    rows = [
        r
        for r in snap.objects("site_access", "site") or []
        if isinstance(r, dict) and not is_system_site(r.get("url"), r.get("template"))  # collected before 2.4.0
    ]
    groups = {g["_id"]: g for g in snap.objects("groups", "group") or [] if isinstance(g, dict) and g.get("_id")}
    usage = finder(snap)

    def used(r):
        return usage(r.get("_id"), r.get("url"))

    def activity(r):
        if not used(r):
            return "Not known"  # not in Microsoft's usage report
        return _date(used(r).get("lastActivityDate")) or "None recorded"

    def kind(r):  # collected without it while the usage report left the address out
        template = r.get("template") or used(r).get("template")
        return site_type({"template": template}) if template else "Unknown"

    def sharing(r):
        found = used(r).get("externalSharing") if r.get("externalSharing") is None else r["externalSharing"]
        return "Unknown" if found is None else bool(found)

    ownerless = [r for r in rows if _problem(r) == "No owner"]
    single = [r for r in rows if _problem(r) == "One owner"]
    guests = {g for r in rows for g in (r.get("guests") or []) if isinstance(g, str)}
    open_sites = [r for r in rows if r.get("everyone")]
    # Snapshots from before 2.3.1 don't say; they were collected as if it were always known.
    everyone_unknown = [r for r in rows if not r.get("everyone") and r.get("everyoneKnown") is False]
    unknown_owner = [r for r in rows if r.get("ownerCount") is None]
    report.tiles = [
        Tile(
            "Sites with no owner",
            len(ownerless),
            "Nobody enabled owns them",
            "bad" if ownerless else "ok",
            Rows("Sites needing an owner", {"Problem": "No owner"}),
            metric_trend(snap, "sites.ownerless", now),
        ),
        Tile(
            "One owner only",
            len(single),
            "A leaver would leave them orphaned",
            "warn" if single else None,
            Rows("Sites needing an owner", {"Problem": "One owner"}),
            metric_trend(snap, "sites.single_owner", now),
        ),
        Tile(
            "Guests with access",
            len(guests),
            f"On {plural(sum(1 for r in rows if r.get('guestCount')), 'site')}",
            "warn" if guests else None,
            Rows("Guests and the sites they can reach"),
            metric_trend(snap, "sites.guests", now),
        ),
        Tile(
            "Open to everyone in the organisation",
            len(open_sites),
            f"Not known for {plural(len(everyone_unknown), 'site')}"
            if everyone_unknown
            else "Everyone or Everyone except external users",
            "warn" if any(r.get("everyone") == "all" for r in open_sites) else None,
            Rows("Who can access each site", {"Everyone in the organisation": list(EVERYONE_WORDS.values())}),
            metric_trend(snap, "sites.open_to_everyone", now),
        ),
        Tile(
            "Sites",
            len(rows),
            f"Owners unknown for {plural(len(unknown_owner), 'site')}" if unknown_owner else "Not counting OneDrives",
            rows=Rows("Who can access each site"),
        ),
    ]
    waiting = [r for r in rows if not r.get("group") and r.get("userList") and not r.get("sharePointRead")]
    if waiting:
        permissions = (snap.objects("site_permissions", "permissions_status") or [None])[0]
        pending = not isinstance(permissions, dict) or permissions.get("reason") == "consent"
        report.notes.append(
            WAITING_NOTE.format(sites=plural(len(waiting), "site"), once=ONCE_APPROVED if pending else "")
        )
    uncounted = sum(1 for r in unknown_owner if r.get("sharePointRead") and r.get("userList"))
    if uncounted:
        report.notes.append(
            f"{plural(uncounted, 'site')} may have more owners than can be counted, so they aren't listed as needing "
            "one: their owners group hides its members, or has another group in it."
        )
    if status.get("unreadable"):
        report.notes.append(
            f"The user list of {plural(status['unreadable'], 'site')} couldn't be read; those sites show only "
            "what their default library grants."
        )

    needing = Section(
        "Sites needing an owner",
        ["Site", "Type", "Problem", "Owners", "Admins", "Last activity"],
        intro="A site with no enabled owner has nobody to approve access or answer for its content; one owner "
        "is one leaver away from that. Owners are the Microsoft 365 group's owners, or for a site with no group "
        "its site administrators and the people in its owners group.",
        empty="Every site has at least two enabled owners.",
    )
    for r in sorted(ownerless + single, key=lambda r: (_problem(r) != "No owner", (r.get("name") or "").lower())):
        needing.add(
            [
                _site_cell(r),
                kind(r),
                _problem(r),
                _owners(r) or "None",
                _admins(r),
                activity(r),
            ],
            "high" if _problem(r) == "No owner" else "low",
        )

    every = Section(
        "Who can access each site",
        [
            "Site",
            "Type",
            "Owners",
            "Admins",
            "Members",
            "Guests",
            "Everyone in the organisation",
            "External sharing on",
            "Last activity",
        ],
        intro="Each site's owners, site administrators, how many people are in its group, which guests have "
        "access and whether everyone in the organisation can open it.",
        empty="No sites.",
        filter_columns=("Type", "Everyone in the organisation"),
    )
    every.chart = Chart("Type", ("Guests",), title="Guests by site type", tones=("bad",))
    for r in sorted(rows, key=lambda r: (-(r.get("guestCount") or 0), (r.get("name") or "").lower())):
        everyone = EVERYONE_WORDS.get(r.get("everyone") or "", "Unknown" if r.get("everyoneKnown") is False else "No")
        every.add(
            [
                _site_cell(r),
                kind(r),
                _owners(r) or ("Unknown" if r.get("ownerCount") is None else "None"),
                _admins(r),
                _members(r),
                r.get("guestCount") or 0,
                everyone,
                sharing(r),
                activity(r),
            ],
            "medium" if r.get("everyone") == "all" else ("low" if r.get("guestCount") else None),
        )

    access = Section(
        "Access by site",
        ["Site", "Who", "How", "Can", "Outside the organisation"],
        intro="What each site grants and to whom: the Microsoft 365 group's owners and members, what the "
        "default document library gives to site groups, groups and people, and guests given access on "
        "the site. Full control, Edit and View are the owner, member and visitor access Microsoft reports; "
        "the Site permissions report shows who is in each SharePoint group.",
        empty="Nothing to show.",
        group="Site",
        filter_columns=("How",),
        about=("Site", "Who"),
    )
    for r in sorted(rows, key=lambda r: (r.get("name") or "").lower()):
        for cells, flag in _access_rows(r, groups):
            access.add(cells, flag)

    by_guest: dict[str, dict] = {}
    for r in rows:
        _, in_group = _group_guests(r, groups)
        for g in r.get("guests") or []:
            if not isinstance(g, str):
                continue
            entry = by_guest.setdefault(g, {"sites": [], "how": set()})
            entry["sites"].append(r.get("name") or r.get("url") or "?")
            entry["how"].add("Member of the site's group" if g.lower() in in_group else "Given access on the site")
    guest_table = Section(
        "Guests and the sites they can reach",
        ["Guest", "Sites", "Which sites", "How"],
        intro="Every outside account with access to a site, through the site's group or by being given access "
        "to the site, a library or a folder. Check each one still needs it.",
        empty="No guest has access to a site.",
    )
    for g, entry in sorted(by_guest.items(), key=lambda kv: (-len(kv[1]["sites"]), kv[0])):
        sites = sorted(entry["sites"])
        guest_table.add(
            [
                g,
                len(sites),
                sites[:LISTED] + ([f"and {len(sites) - LISTED} more"] if len(sites) > LISTED else []),
                sorted(entry["how"]),
            ],
            "low",
        )

    by_admin: dict[str, dict] = {}
    for r in rows:
        for a in r.get("admins") or []:
            if not isinstance(a, dict):
                continue
            who = a.get("upn") or a.get("email") or a.get("name") or "?"
            entry = by_admin.setdefault(who, {"name": a.get("name") or who, "sites": []})
            entry["sites"].append(r.get("name") or r.get("url") or "?")
        for name in r.get("adminGroups") or []:
            entry = by_admin.setdefault(name, {"name": name, "sites": []})
            entry["sites"].append(r.get("name") or r.get("url") or "?")
    admins = Section(
        "Site administrators",
        ["Person or group", "Sites", "Which sites"],
        intro="Site collection administrators have full control of everything on the site, whatever its groups "
        "say. People who administer many sites are usually IT staff; check anyone else. Microsoft adds the Global "
        "Administrator and SharePoint Administrator roles to some sites itself. From each site's user list, which "
        "doesn't always mark every administrator.",
        empty="No site's user list marks an administrator. SharePoint doesn't always mark them there, so this doesn't "
        "mean there are none.",
    )
    for who, entry in sorted(by_admin.items(), key=lambda kv: (-len(kv[1]["sites"]), kv[0])):
        sites = sorted(entry["sites"])
        admins.add(
            [who, len(sites), sites[:LISTED] + ([f"and {len(sites) - LISTED} more"] if len(sites) > LISTED else [])]
        )

    report.sections = [needing, every, access, guest_table, admins]
    report.footnote = (
        f"Read {plural(status.get('sites') or 0, 'site')}' user lists and default libraries. "
        "Sites appear here once the nightly collection has read them; OneDrives are in the OneDrive report."
    )
