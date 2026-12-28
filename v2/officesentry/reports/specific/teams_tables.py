"""Rows for the team and phone entries that no detail report has: teams put together with their files, their use and
the people in them. ``teams_joined.py`` has the entries. ``files_tables.py`` says who somebody is and whether they can
still sign in, the same way for every table."""

from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timedelta

from ... import countries, outsiders
from ... import phone_numbers as phones
from ...checks.groups import m365_groups
from ...devices import parse_day
from ...permission_batch import waiting_text
from ...snapshot import TenantSnapshot
from ...text import plural
from ...usage import CONCEALED_NOTICE
from ...usage_sites import usage_sites
from ..data_reports import DataReport, Section, _date
from ..phone_numbers import _why_not
from ..registry import source
from ..sharepoint import NOT_KNOWN, known, size, url_key
from ..site_page import matches_group
from ..teams import CHANNEL_TYPES, INACTIVE_DAYS, NOT_COLLECTED, _status
from .files_tables import (
    BLOCKED,
    DELETED,
    FILES,
    GUEST,
    IDENTITY,
    NO_ACCOUNT,
    WORKING,
    People,
    names,
    signed_in,
    tail,
    yes_no,
)

TENANT = "reports.tenant"
ELSEWHERE = "Another organisation"
FILLER = {"team", "teams", "the", "group"}  # words two teams' names can differ by and still be mixed up


def _teams(snap: TenantSnapshot, report: DataReport) -> tuple[list[dict], dict] | None:
    """Every team and what of them was read, or None with ``report.unavailable`` set."""
    teams = snap.objects("teams", "team")
    if teams is None:
        report.unavailable = NOT_COLLECTED
        return None
    return sorted(teams, key=lambda t: str(t.get("displayName") or "").lower()), _status(snap)


def _missing(snap: TenantSnapshot, status: dict, part: str, what: str) -> str:
    """Why a part of Teams wasn't read, or "" when it was."""
    state = (status.get("parts") or {}).get(part)
    if state == "waiting":
        waiting = [p for p in status.get("waiting") or [] if isinstance(p, str)]
        return waiting_text(snap.tenant["name"], waiting)
    return "" if state == "read" else f"{what} couldn't be read; see the Teams collection's log."


def _limited(report: DataReport, status: dict) -> None:
    if status.get("limit"):
        report.notes.append(f"Channels and apps were read for the first {status['limit']} teams only.")


def _alike(name: str) -> str:
    """What's left of a team's name without its capitals, its spaces and punctuation, and words like "team"."""
    words = "".join(c if c.isalnum() else " " for c in name.casefold()).split()
    return " ".join(sorted(w for w in words if w not in FILLER) or words)


# -- Teams -----------------------------------------------------------------------------------------


@source(
    "team-overview",
    "Teams, their files and their use",
    "Each team's storage, members, guests and use in one line, and teams with nearly the same name.",
    ("teams", "groups", "sharepoint_usage", "shared_files", "site_access", "sharepoint_storage", "site_permissions"),
    needs=(FILES,),
)
def team_overview(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, status = read
    hidden = status.get("concealed") is True
    if hidden:
        report.notice = CONCEALED_NOTICE
    told = status.get("activity") is True and not hidden
    groups = {g["_id"].lower(): g for g in m365_groups(snap) or []}
    sites: dict[str, list[dict]] = defaultdict(list)
    for s in usage_sites(snap) or []:
        for key in {str(s.get("ownerPrincipalName") or "").lower(), url_key(s.get("url")).rpartition("/sites/")[2]}:
            if key:
                sites[key].append(s)
    same: dict[str, list[str]] = defaultdict(list)
    for t in teams:
        same[_alike(t.get("displayName") or "")].append(t.get("displayName") or "Unnamed team")
    cutoff = (snap.read_at("teams", now) - timedelta(days=INACTIVE_DAYS)).date()
    table = Section(
        "Teams, their files and their use",
        [
            "Team",
            "Same name as",
            "Storage used",
            "Members",
            "Guests",
            f"Active people ({INACTIVE_DAYS} days)",
            "Share taking part",
            f"Used in {INACTIVE_DAYS} days",
            "Last activity",
        ],
        intro="Storage is what the team's site uses, without the sites of its private and shared channels. Names count "
        "as the same without capitals, punctuation and words like “team”.",
        empty="This tenant has no teams.",
        needs=("teams", "groups", "sharepoint_usage"),
        about=("Team",),
        compare=False,
    )

    def lately(t: dict) -> str:
        if t.get("isArchived") is True:
            return "Archived"
        last, made = parse_day(t.get("lastActivity")), parse_day(t.get("createdDateTime"))
        if last and last > cutoff:
            return "Yes"
        if not told:
            return NOT_KNOWN
        return "New team" if made and made > cutoff else "No"

    for t in teams:
        name, group = t.get("displayName") or "Unnamed team", groups.get(t["_id"].lower()) or {}
        mail = str(t.get("mail") or "").lower()
        near = [*sites.get(mail, ()), *sites.get(mail.partition("@")[0], ())] if mail else []
        site = next((s for s in near if matches_group(s, mail)), {})
        members = group.get("memberCount") if group.get("examined") else None
        guests = group.get("guestCount") if group.get("examined") else None
        active = t.get("activeUsers")
        share = NOT_KNOWN if active is None or members is None else f"{min(100 * active / members, 100):.0f}%"
        others = list(same[_alike(name)])
        others.remove(name)
        table.add(
            [
                name,
                names(others) if others else "",
                known(site.get("storageUsed"), size),
                known(members),
                known(guests),
                known(active),
                share if members != 0 else "",
                lately(t),
                _date(t.get("lastActivity")) or ("None recorded" if told else NOT_KNOWN),
            ]
        )
    tail(report, table)


@source(
    "team-people",
    "What each person has in Teams",
    "How many teams each person is in and owns, and when they last signed in.",
    ("groups", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def team_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    groups, people = m365_groups(snap), People(snap)
    if groups is None or not people.read:
        report.unavailable = (
            "Teams and groups haven't been collected yet. Refresh Groups and Teams on the client page."
            if groups is None
            else "Accounts haven't been collected yet. Refresh Users on the client page."
        )
        return
    teams = [g for g in groups if g.get("isTeam")]
    unread = [g for g in teams if not g.get("examined") or g.get("memberIdsComplete") is False]
    if unread:
        report.notes.append(f"Who is in {plural(len(unread), 'team')} couldn't be read in full.")
    member, owner, alone = Counter(), Counter(), defaultdict(list)
    for g in teams:
        member.update(set(g.get("memberIds") or []))
        owners = {o["id"]: bool(o.get("enabled")) for o in g.get("owners") or [] if o.get("id")}
        owner.update(owners.keys())
        able = [i for i, enabled in owners.items() if enabled]
        if g.get("enabledOwnerCount") == 1 and len(able) == 1:
            alone[able[0]].append(g.get("displayName") or "Unnamed team")
    table = Section(
        "What each person has in Teams",
        [
            "Person",
            "Type",
            "Account",
            "Licensed",
            "Department",
            "Teams",
            "Owner of",
            "Only owner of",
            "Teams with only them",
            "Last sign-in",
        ],
        intro="Only owner of: teams where nobody else who can sign in is an owner.",
        empty="The tenant has no accounts.",
        needs=("groups", "users"),
        about=("Person",),
        compare=False,
    )
    for u in sorted(people.users, key=lambda u: str(u.get("userPrincipalName") or "").lower()):
        uid, only = u["_id"], alone.get(u["_id"], [])
        table.add(
            [
                outsiders.address(u) if outsiders.from_outside(u) else u.get("userPrincipalName") or uid,
                outsiders.kind(u),
                people.account(u),
                yes_no(u.get("licensed")),
                people.department(u),
                NOT_KNOWN if unread and not member[uid] else member[uid],
                owner[uid],
                len(only),
                names(only) if only else "",
                signed_in(u),
            ],
            "low" if only else None,
        )
    tail(report, table, people=people)


# -- Channels --------------------------------------------------------------------------------------


@source(
    "channel-people",
    "Who is in private and shared channels",
    "Each person in each private and shared channel, with whether they can still sign in.",
    ("teams", "users", "user_details"),
    needs=(FILES, IDENTITY),
)
def channel_people(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, status = read
    if why := _missing(snap, status, "channels", "Channels") or _missing(
        snap, status, "members", "Who is in each private and shared channel"
    ):
        report.unavailable = why
        return
    _limited(report, status)
    people = People(snap)
    table = Section(
        "Who is in private and shared channels",
        ["Team", "Channel", "Type", "Person", "Role", "Account", "Department", "Owners who can sign in"],
        intro="One line for each person in each channel. A team's own list of members doesn't show who is in these.",
        empty="No team has a private or shared channel with anyone in it.",
        needs=("teams", "users"),
        about=("Team", "Channel", "Person"),
        compare=False,
    )
    short = 0
    for t in teams:
        for c in t.get("channels") or []:
            if c.get("type") not in ("private", "shared"):
                continue
            listed = c.get("members") or []
            cut = c.get("membersRead") is not True or (c.get("memberCount") or 0) > len(listed)
            short += cut
            said = [(m, ELSEWHERE if m.get("external") else people.status(m.get("email"))) for m in listed]
            owners = sum(m.get("role") == "owner" and a in (WORKING, GUEST, ELSEWHERE) for m, a in said)
            unsure = cut or any(m.get("role") == "owner" and a in (NOT_KNOWN, NO_ACCOUNT) for m, a in said)
            for m, account in said:
                table.add(
                    [
                        t.get("displayName") or "Unnamed team",
                        c.get("name") or "?",
                        CHANNEL_TYPES.get(c["type"], c["type"]),
                        m.get("email") or m.get("name") or "?",
                        str(m.get("role") or "member").capitalize(),
                        account,
                        people.department(people.find(m.get("email"))),
                        NOT_KNOWN if not owners and unsure else owners,
                    ],
                    "medium"
                    if m.get("role") == "owner" and not owners and not unsure
                    else "low"
                    if account in (BLOCKED, DELETED)
                    else None,
                )
    if short:
        report.notes.append(f"Everybody in {plural(short, 'channel')} couldn't be read, so some people are missing.")
    tail(report, table, people=people)


# -- Apps ------------------------------------------------------------------------------------------


@source(
    "team-app-use",
    "How many teams each app is in",
    "Each app added to a team, how many teams have it, and which versions they have.",
    ("teams",),
    needs=(FILES,),
)
def team_app_use(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, status = read
    if why := _missing(snap, status, "apps", "The apps in each team"):
        report.unavailable = why
        return
    _limited(report, status)
    held: dict[str, list[tuple[str, dict]]] = defaultdict(list)
    for t in teams:
        for a in t.get("apps") or []:
            held[a.get("appId") or a.get("name") or "?"].append((t.get("displayName") or "Unnamed team", a))
    if n := sum(not isinstance(t.get("apps"), list) for t in teams):
        report.notes.append(f"The apps in {plural(n, 'team')} couldn't be read.")
    table = Section(
        "How many teams each app is in",
        ["App", "Source", "Teams", "Versions", "Which versions", "Which teams"],
        intro="A team keeps the version of an app it was given until somebody updates it there.",
        empty="No apps are added to any team.",
        needs=("teams",),
        about=("App",),
        compare=False,
    )
    for found in sorted(held.values(), key=lambda f: (-len(f), str(f[0][1].get("name")).lower())):
        versions = sorted({str(a["version"]) for _, a in found if a.get("version")})
        app = found[0][1]
        table.add(
            [
                app.get("name") or "?",
                app.get("source") or "Unknown",
                len({t for t, _ in found}),
                len(versions) or NOT_KNOWN,
                versions,
                names(list({t for t, _ in found})),
            ]
        )
    tail(report, table)


# -- Phone numbers ---------------------------------------------------------------------------------


def _country(code) -> str:
    return countries.named(code).removeprefix("the ") or code or "Not given"


@source(
    "phone-number-places",
    "Phone numbers by place and by person",
    "How many Teams phone numbers there are in each place, and who has more than one.",
    ("phone_numbers", "users", "user_details"),
    needs=(TENANT, IDENTITY),
)
def phone_number_places(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = phones.status(snap)
    if why := _why_not(snap, status):
        report.unavailable = why
        return
    if status.get("cut") is True:
        report.notice = "Microsoft's list of numbers was cut short, so some are missing."
    people, full, held = People(snap), phones.show_full(snap.conn, snap.tenant["id"]), phones.numbers(snap)
    places: dict[tuple[str, str], list] = defaultdict(list)
    owned: dict[str, list] = defaultdict(list)
    for n in held:
        places[_country(n.row.get("country")), n.row.get("city") or "Not given"].append(n)
        if n.row.get("use") == phones.PERSON and n.user is not None:
            owned[n.user["_id"]].append(n)
    by_place = Section(
        "Phone numbers by place",
        ["Country", "City", "Numbers", "In use", "Nobody has", "Held by a blocked or deleted account"],
        intro="Where each number belongs, as Microsoft has it. A caller elsewhere can still ring it.",
        empty="No Teams phone numbers.",
        needs=("phone_numbers",),
        about=("Country", "City"),
    )
    for (country, city), found in sorted(places.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        free = sum(n.row.get("use") == phones.NOBODY for n in found)
        idle = sum(bool(n.unused()) for n in found) - free
        by_place.add([country, city, len(found), len(found) - free - idle, free, idle if people.read else NOT_KNOWN])
    by_person = Section(
        "Phone numbers by person",
        ["Person", "Account", "Department", "Numbers", "Which"],
        intro="Everyone with a Teams phone number." + ("" if full else " Numbers are part-hidden on purpose."),
        empty="Nobody has a Teams phone number.",
        needs=("phone_numbers", "users"),
        about=("Person",),
    )
    for uid, found in sorted(owned.items(), key=lambda kv: (-len(kv[1]), str(people.by_id[kv[0]].get("displayName")))):
        user = people.by_id[uid]
        by_person.add(
            [
                user.get("userPrincipalName") or uid,
                people.account(user),
                people.department(user),
                len(found),
                [phones.shown(n.number, full) for n in found],
            ]
        )
    tail(report, by_place, by_person, people=people)
