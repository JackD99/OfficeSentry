"""The answers of the files and Teams reports (``answers``): one sentence on what matters now, and one on what changed.

Two keep their description: Group membership, a list to look things up in, and Ready for Copilot, whose page already
opens with its answer."""

from __future__ import annotations

import re
from datetime import timedelta

from ..checks.groups import group_owner_problem, m365_groups
from ..snapshot import TenantSnapshot
from ..text import verb
from . import file_activity, group_structure, sharepoint, teams
from .answer_rows import (
    Names,
    answer,
    apart_from,
    at,
    by_address,
    follow,
    give_ids,
    new,
    on,
    only,
    owned,
    people,
    since,
    table,
    things,
    undecided,
)
from .answers import ANSWERS, CHECKS, NEW, NEW_HERE, Asked, _joined, _n, _s, _sentence, _with, day
from .data_reports import Answer, Rows, Section
from .matters import HAS_LEFT

MONTH = 30


def _file(text: str) -> str:
    """ "Photos/Event photos (folder)" as "the folder Event photos", and a file without the folders it's in."""
    folder = text.endswith(" (folder)")
    name = text.removesuffix(" (folder)").rsplit("/", 1)[-1]
    return f"the folder {name}" if folder else name


# -- Shared files -------------------------------------------------------------------------------------

ANYONE, OUTSIDE, WHOLE = (
    "Shared with anyone",
    "Shared with people outside the organisation",
    "Shared with the whole organisation",
)


def _items(_index, known: TenantSnapshot):
    """Microsoft's id for the file a row links to, which it keeps when it's renamed or moved."""
    by_url: dict[str, set[str]] = {}
    for i in known.objects("shared_files", "shared_item") or []:
        by_url.setdefault(str(i.get("webUrl")).lower().rstrip("/"), set()).add(i["_id"])

    def key(row) -> str:
        found = by_url.get(row["href"], set())
        return next(iter(found)) if len(found) == 1 else ""

    return key


def shared_files(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, said = asked.section(ANYONE), table(asked.section(ANYONE))
    item_ids = list(map(_items({}, snap), said))
    for title in (ANYONE, OUTSIDE, WHOLE):
        give_ids(asked, snap, title, _items)
    fresh = follow(asked, ANYONE)[ANYONE]
    then = _links_since(asked, section, fresh)
    rows = list(range(len(section.rows)))
    left, accepted = undecided(asked, rows, dict(enumerate(item_ids)))
    change = [i for i in left if said[i]["flag"] == "high"]
    columns = ("File or folder", "Location")
    for found, can in ((change, "change"), (left, "open")):
        if found:
            which = things(
                asked,
                section,
                found,
                *columns[:1],
                "file or folder",
                "files and folders",
                "Access",
                *columns,
                name=_file,
            )
            return Answer(_sentence(_s(f"anyone who has the link can {can} "), which, _s(", without signing in")), then)
    if accepted:
        return Answer(apart_from(section, rows, "nothing is open to anyone with a link", *columns), then)
    if asked.whole and not rows and not asked.report.notice:
        return Answer(_sentence(_s("no file or folder can be opened by just anyone with a link")), then)
    return Answer((), then)


def _links_since(asked: Asked, section: Section, fresh: list[int]):
    if not fresh:
        return ()
    n = len(fresh)
    if n == len(section.rows):
        words = "it wasn't" if n == 1 else "neither was" if n == 2 else "none of them was"
        return _sentence(_s(f"{words} open like this on {day(asked.since)}"))
    return since(asked, _s(_n(n, "more has", "more have"), new(section.title)), _s(" been opened to anyone"))


# -- Teams --------------------------------------------------------------------------------------------


def _teams(snap: TenantSnapshot) -> dict[str, dict | None]:
    """Each team by its name, or None for a name two teams share."""
    found: dict[str, dict | None] = {}
    for t in snap.objects("teams", "team") or []:
        name = str(t.get("displayName"))
        found[name] = None if name in found else t
    return found


def channels(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, said = asked.section(teams.CHANNELS), table(asked.section(teams.CHANNELS))

    def app(_index, known):
        by_name = _teams(known)

        def key(row) -> str:
            team = by_name.get(row["Team"]) or {}
            same = [a for a in team.get("apps") or [] if isinstance(a, dict) and a.get("name") == row["App"]]
            return f"{team['_id']} {same[0].get('appId') or row['App']}" if len(same) == 1 else ""

        return key

    old, apps, then = give_ids(asked, snap, teams.APPS, app), asked.section(teams.APPS), ()
    if old is not None:
        there = {t["_id"] for t in old.objects("teams", "team") or []}
        theirs = {k: [None] for k in apps.keys if k.split(" ", 1)[0] not in there}  # a new team comes with its apps
        if n := len(follow(asked, teams.APPS, extra={teams.APPS: theirs})[teams.APPS]):
            then = since(asked, _s(_n(n, "app"), new(teams.APPS)), _s(f" {verb(n, 'was', 'were')} added to a team"))
    parts = asked.report.parts
    outside, guests = "From other organisations", "Guests"
    found = at(section, lambda r: r[outside] not in ("", "0") or r[guests] not in ("", "0"))
    if found:
        n = len(found)
        if n == 1 and asked.matters:
            row = said[found[0]]
            number = int(row[outside] or 0) + int(row[guests] or 0)
            who = verb(number, "someone from outside", "people from outside")
            link = only(section, found, "Channel", "Team")
            return Answer(
                _sentence(_s("the "), _s(row["Channel"], link), _s(f" channel in {row['Team']} includes {who}")), then
            )
        link = only(section, found, "Channel", "Team")
        return Answer(_sentence(_s(_n(n, "private or shared channel"), link),
                                _s(f" {verb(n, 'includes', 'include')} people from outside")), then)  # fmt: skip
    read = parts.get("channels") == parts.get("members") == "read" and not any(r["Members"] == "Not read" for r in said)
    if said and asked.whole and read and not any("first" in n and "teams only" in n for n in asked.report.notes):
        return Answer(_sentence(_s("nobody from outside is in a private or shared channel")), then)
    return Answer((), then)


# -- Teams and groups ---------------------------------------------------------------------------------


def _groups(snap: TenantSnapshot) -> dict[str, dict | None]:
    found: dict[str, dict | None] = {}
    for g in m365_groups(snap) or []:
        name = str(g.get("displayName") or g["_id"])
        found[name] = None if name in found else g
    return found


def groups(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, every = asked.section("Needs attention"), asked.section("Teams and groups")
    said, by_name = table(section), _groups(snap)
    then = _groups_since(asked, snap, every)
    ownerless = [i for i, r in enumerate(said) if r["flag"] in ("medium", "low")]
    left, accepted = undecided(
        asked, ownerless, {i: (by_name.get(said[i]["Team or group"]) or {}).get("_id") for i in ownerless}
    )
    if left:
        which = things(asked, section, left, "Team or group", "team or group", "teams and groups", "Problem")
        owners = {
            o.get("id"): o for i in left for o in (by_name.get(said[i]["Team or group"]) or {}).get("owners") or [{}]
        }
        one = next(iter(owners)) if len(owners) == 1 else None
        alone = all(said[i]["Problem"].startswith("Only owner is disabled") for i in left)
        if one and alone and asked.matters and (name := asked.matters.names.get(one)):
            gone = "who has left" if asked.matters.marks.get(one) == HAS_LEFT else "whose sign-in is blocked"
            return Answer(_sentence(_s("the only owner of "), which, _s(f" is {name}, {gone}")), then)
        n = len(left)
        return Answer(_sentence(_s("nobody who can sign in owns "), which) if n <= 2 and asked.matters else
                      _sentence(which, _s(f" {verb(n, 'has', 'have')} no owner who can sign in")), then)  # fmt: skip
    if accepted:
        return Answer(apart_from(section, ownerless, "every team and group has an owner", "Team or group"), then)
    found = m365_groups(snap) or []
    if len(found) > 1 and asked.whole and all(g.get("examined") and not group_owner_problem(g) for g in found):
        n = len(found)
        what = _s("both" if n == 2 else f"all {n:,} teams and groups", Rows(every.title))
        return Answer(_sentence(what, _s(" have an owner who can still sign in")), then)
    return Answer((), then)


def _groups_since(asked: Asked, snap: TenantSnapshot, every: Section):
    """Teams and groups created, and guests added to those that were there already."""
    guests = "Guests in teams and groups"

    def make(_index, known):
        by_name = _groups(known)

        def key(row) -> str:
            group = by_name.get(row.get("Name") or row["Team or group"])
            return f"{group['_id']} {row.get('Guest', '').lower()}" if group else ""

        return key

    old = give_ids(asked, snap, every.title, make)
    if old is None:
        return ()
    give_ids(asked, snap, guests, make)
    there = {g["_id"] for g in m365_groups(old) or []}
    more = asked.section(guests)
    theirs = {k: [None] for k in more.keys if k.split(" ", 1)[0] not in there}
    found = follow(asked, every.title, guests, extra={guests: theirs})
    start = (asked.report.generated_at - timedelta(days=MONTH)).date().isoformat()
    created = found[every.title]
    clauses = []
    if created and all(table(every)[i]["Created"] >= start for i in created):  # one that only turned up isn't new
        n = len(created)
        clauses.append([_s(_n(n, "team or group", "teams and groups"), new(every.title)),
                        _s(f" {verb(n, 'was', 'were')} created")])  # fmt: skip
    if found[guests] and not any("more guest" in str(more.rows[i][0]) for i in range(len(more.rows))):
        n = len(found[guests])
        clauses.append([_s(_n(n, "guest"), new(guests)), _s(f" {verb(n, 'was', 'were')} added")])
    return since(asked, _joined(clauses)) if clauses else ()


def expiring(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section(group_structure.EXPIRING)
    if section is None:
        return None
    said = table(section)
    soon = at(section, lambda r: r["Days left"].isdigit() and int(r["Days left"]) <= MONTH)
    if not soon:
        return None
    n = len(soon)
    which = things(asked, section, soon, "Group", "team or group", "teams and groups", "Expires")
    when = (
        f" on {on(asked, said[soon[0]]['Expires'])}"
        if len({said[i]["Expires"] for i in soon}) == 1
        else f" within {MONTH} days"
    )
    return Answer(
        _sentence(which, _s(f" {verb(n, 'expires', 'expire')}{when} unless {verb(n, 'it is', 'they are')} renewed"))
    )


# -- Sites --------------------------------------------------------------------------------------------

SHARING_ON = "Sharing switched on"


def sites(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, every = asked.section(sharepoint.SHARED_SITES), asked.section("All sites")
    if section is None or every is None:
        return None
    old, was, then = give_ids(asked, snap, every.title, by_address("Address")), asked.then("All sites"), ()
    column = "External sharing on"
    if old is not None and was is not None and len(was.keys) == len(was.rows):
        off = {k for k, r in zip(was.keys, table(was), strict=True) if r[column] == "No"}
        opened = [i for i, k in enumerate(every.keys) if k in off and table(every)[i][column] == "Yes"]
        follow(asked, every.title, extra={every.title: {every.keys[i]: [SHARING_ON] for i in opened}})
        if opened and len(opened) == _with(every, SHARING_ON):
            n = len(opened)
            what = _s(_n(n, "site"), Rows(every.title, moved=(SHARING_ON,)))
            then = since(asked, _s("sharing outside was switched on for "), what)
    links = at(section, lambda r: r["Anyone links"] not in ("", "0"))
    if links:
        which = things(asked, section, links, "Site", "site", "sites")
        n, end = len(links), ""
        if (
            n == 1
            and asked.matters
            and asked.opens
            and asked.opens("site-access")
            and _nobody_owns(snap, section, links[0])
        ):
            end = ", and nobody who can sign in owns it"
        return Answer(_sentence(which, _s(f" {verb(n, 'has', 'have')} links that anyone can open{end}")), then)
    if every.rows and asked.whole and not asked.report.notes:
        return Answer(_sentence(_s("no site has a link that just anyone can open")), then)
    return Answer((), then)


def _nobody_owns(snap: TenantSnapshot, section: Section, i: int) -> bool:
    """Whether Site access says nobody who can sign in owns a site."""
    address = table(section)[i]["href"]
    same = [r for r in snap.objects("site_access", "site") or [] if address and _address(r.get("url")) == address]
    return len(same) == 1 and same[0].get("ownerCount") == 0


def site_access(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section, every = asked.section("Sites needing an owner"), asked.section("Who can access each site")
    said, each = table(section), table(every)
    none = [i for i, r in enumerate(said) if r["Problem"] == "No owner"]
    if none:
        which = things(asked, section, none, "Site", "site", "sites", "Type", "Problem")
        n = len(none)
        if n <= 2 and asked.matters:
            return Answer(_sentence(_s("nobody who can sign in owns "), which))
        return Answer(_sentence(which, _s(f" {verb(n, 'has', 'have')} no owner who can sign in")))
    n = len(each)
    if n > 1 and asked.whole and not said and not any(r["Owners"] in ("Unknown", "None") for r in each):
        what = _s("both sites" if n == 2 else f"all {n:,} sites", Rows(every.title))
        return Answer(_sentence(what, _s(" have at least two owners who can sign in")))
    return None


def site_permissions(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Who has access to each site")
    names, said = Names(asked, snap), table(section)

    def make(index, known):
        there = {_address(r.get("url")): r["_id"] for r in known.objects("site_permissions", "site") or []}

        def key(row) -> str:
            site, who = there.get(row["href"]), row["Who"].lower()
            return f"{site} {index.get(who, who)} {row['SharePoint group']}" if site else ""

        return key

    give_ids(asked, snap, section.title, make)
    fresh = [i for i in follow(asked, section.title)[section.title] if said[i]["Role on the site"] == "Owners"]
    then = ()
    if fresh:
        n = len(fresh)
        link = Rows(section.title, {"Role on the site": "Owners"}, moved=(NEW, NEW_HERE))
        if n == 1 and (who := names.of(said[fresh[0]]["Who"])):
            then = since(asked, _s(who, link), _s(f" was made an owner of {said[fresh[0]]['Site']}"))
        else:
            then = since(asked, _s(_n(n, "new owner"), link), _s(f" {verb(n, 'was', 'were')} added to a site"))
    owners = at(section, lambda r: r["Role on the site"] == "Owners" and r["Outside the organisation"] == "Yes")
    if owners:
        whose, n = people(names, section, owners, "Who", "person", "people", "Role on the site", "Site")
        where = {said[i]["Site"] for i in owners}
        if len(where) == 1 and asked.matters:
            place = f"{verb(n, 'is an owner', 'are owners')} of {next(iter(where))}"
        else:
            place = f"{verb(n, 'owns', 'own')} {'a site' if len(where) == 1 else 'sites'}"
        lead = "from outside, " if "@" in whose[0].text else ""
        out = "" if lead else " from outside"
        return Answer(_sentence(_s(lead), whose, _s(f"{out} {place} and can change who gets in")), then)
    tile = next((t for t in asked.report.tiles if t.label == "Guests in an owners group"), None)
    if section.rows and asked.whole and tile and tile.value == 0 and tile.tone == "ok":
        return Answer(_sentence(_s("nobody from outside is an owner of a site")), then)
    return Answer((), then)


def _address(url) -> str:
    return str(url or "").lower().rstrip("/")


def storage(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Sites by storage")
    if section is None or len(section.rows) < 2 or not asked.matters:
        return None
    sites = [s for s in snap.objects("sharepoint_storage", "site_storage") or [] if not s.get("system")]
    if any(s.get("used") is None for s in sites):
        return None  # a share of what every site uses can't be told
    found = sorted((s for s in sites if s["used"]), key=lambda s: -s["used"])
    total = sum(s["used"] for s in found)
    top = next((s for s in found if (s.get("site") or s.get("siteUrl")) == str(section.rows[0][0])), None)
    if top is None or top is not found[0] or round(100 * top["used"] / total) < 40:
        return None
    row = table(section)[0]
    share, old, versions = top["used"] / total, top.get("staleBytes") or 0, top.get("versions") or 0
    more = ""
    if old * 2 > top["used"]:
        more = ", and more than half of it hasn't been touched for 2 years"
    elif versions * 4 > top["used"]:
        more = f", and {row['Older versions']} of it is old versions"
    held = f" holds {row['Storage used']}, {share:.0%} of what every site uses{more}"
    return Answer(_sentence(_s(row["Site"], only(section, [0], "Site")), _s(held)))


def onedrive(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    """Files that are still shared outside from the OneDrive of an account nobody can sign in to."""
    gone, sharing = asked.section("OneDrives of people who've left"), asked.section("Sharing by person")
    if gone is None or sharing is None:
        return None
    left = {r["Person"].lower() for r in table(gone)}
    found = at(sharing, lambda r: r["Person"].lower() in left and r["flag"] in ("high", "medium"))
    if not found:
        return None
    n = len(found)
    name = Names(asked, snap).of(str(sharing.rows[found[0]][0])) if n == 1 else ""
    link = only(sharing, found, "Person")
    if name:
        return Answer(
            _sentence(
                _s("files in "),
                _s(f"{owned(name)}", link),
                _s(" OneDrive are still shared outside, though the account is no longer in use"),
            )
        )
    return Answer(
        _sentence(
            _s(_n(n, "OneDrive"), link),
            _s(f" of accounts no longer in use still {verb(n, 'shares', 'share')} files outside"),
        )
    )


# -- Files --------------------------------------------------------------------------------------------

WITH_ALL = {
    "Everyone in the organisation": "with the whole organisation",
    "Anyone with the link": "with anyone who has the link",
}


def file_permissions(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    who, newly = asked.section("Access by person"), asked.section("Newly shared")
    if who is None or newly is None:
        return None
    names = Names(asked, snap)
    then = ()
    if len(newly.rows) == 1 and asked.matters:
        row = table(newly)[0]
        by, whom = names.of(row["Shared by"]), WITH_ALL.get(row["Shared with"]) or ""
        if by and whom:
            link = _s(_file(row["File or folder"]), Rows(newly.title))
            then = _sentence(_s(f"{by} shared "), link, _s(f" {whom} on {on(asked, row['Shared on'])}"))
    rows = at(who, lambda r: r["Type"] == "Guest or outside address" and r["Of them, can edit"] not in ("", "0"))
    if rows:
        said = table(who)
        whose, n = people(names, who, rows, "Person or group", "person", "people", "Of them, can edit")
        lead = "from outside, " if "@" in whose[0].text else ""
        files = f"{int(said[rows[0]]['Of them, can edit']):,}" if n == 1 else ""
        what = "a shared file or folder" if files == "1" else "shared files and folders"
        return Answer(_sentence(_s(lead), whose, _s(f"{'' if lead else ' from outside'} can change {what}")), then)
    outside = at(who, lambda r: r["Type"] == "Guest or outside address")
    anyone = any("Anyone with the link" in str(r[2]) for r in asked.section("Files and folders").rows)
    if outside and asked.whole and not anyone and not asked.report.notice:
        return Answer(_sentence(_s("people outside can only look at what's shared with them, not change it")), then)
    return Answer((), then)


def activity(asked: Asked, snap: TenantSnapshot) -> Answer | None:
    section = asked.section("Needs attention")
    if section is None:
        return None
    said, names = table(section), Names(asked, snap)
    deletes = [
        (int(m[1].replace(",", "")), i)
        for i, r in enumerate(said)
        if r["What"] == "Mass delete" and (m := re.match(r"([\d,]+) files", r["Item"]))
    ]
    if not deletes:
        return None
    n, i = max(deletes)
    row = said[i]
    link = only(section, [i], "When (UTC)", "What", "Who", "Item")
    name = names.of(row["Who"])
    return Answer(
        _sentence(
            _s(name or "one person", link), _s(f" deleted {n:,} files within an hour on {on(asked, row['When (UTC)'])}")
        )
    )


ANSWERS.update(
    {
        "shared-files": answer(shared_files),
        "teams": answer(channels),
        "groups": answer(groups),
        "group-structure": answer(expiring),
        "sharepoint": answer(sites),
        "site-access": answer(site_access),
        "site-permissions": answer(site_permissions),
        "sharepoint-storage": answer(storage),
        "onedrive": answer(onedrive),
        "file-permissions": answer(file_permissions),
        file_activity.KEY: answer(activity),
    }
)
CHECKS.update({"shared-files": ("anyone_links",), "groups": ("ownerless_groups",)})
