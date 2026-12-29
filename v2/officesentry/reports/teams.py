"""Teams: channels, the guests and people from other organisations in private and shared channels, the apps
added to each team, and teams nobody has used lately.

Reads ``collectors/teams.py``. Channels, channel members and apps need permissions added in 2.2; while the
client hasn't approved them the report says so (``permission_batch.waiting_text``) and shows what it has.
A team is inactive when it's older than ``INACTIVE_DAYS`` and Microsoft says it was last used before then: a date in
the Teams activity report, or its site's in the SharePoint one when Teams has none. A team whose site was used since
isn't, and one Microsoft gives no date for at all is counted as not known. Where Microsoft hides names in usage
reports (its default), the activity report hides each team's ID too (all zeros), so its rows can't be matched to teams
and inactive teams can't be told.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date, datetime, timedelta

from ..devices import parse_day
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from ..usage import CONCEALED_NOTICE
from ..usage_sites import usage_sites
from ..values import as_text
from .data_reports import NOT_CHECKED, DataReport, Rows, Section, Tile
from .registry import report
from .sharepoint import NOT_KNOWN
from .site_page import is_group_site, url_key

NOT_COLLECTED = "Teams haven't been collected yet. Refresh Teams on the client page."
INACTIVE_DAYS = 90
PRIVACY = {"Private": "Private", "Public": "Public", "HiddenMembership": "Hidden membership"}
CHANNEL_TYPES = {"standard": "Standard", "private": "Private", "shared": "Shared"}
GUEST = "Guest"
EXTERNAL = "From another organisation"
CUSTOM_UPLOAD = "Custom upload"

EVERY = "Every team"
SETTINGS = "What members and guests can change"
# Each column of that table, and Microsoft's name for the setting behind it.
MAY = {
    "Members add channels": ("memberSettings", "allowCreateUpdateChannels"),
    "Members add private channels": ("memberSettings", "allowCreatePrivateChannels"),
    "Members delete channels": ("memberSettings", "allowDeleteChannels"),
    "Members add apps": ("memberSettings", "allowAddRemoveApps"),
    "Members change tabs": ("memberSettings", "allowCreateUpdateRemoveTabs"),
    "Members change connectors": ("memberSettings", "allowCreateUpdateRemoveConnectors"),
    "Guests add channels": ("guestSettings", "allowCreateUpdateChannels"),
    "Guests delete channels": ("guestSettings", "allowDeleteChannels"),
}
INACTIVE = "Inactive teams"
UNKNOWN = "Not known"
CHANNELS = "Private and shared channels"
PEOPLE = "Guests and people from other organisations"
APPS = "Apps in teams"


def _count(value) -> int | str:
    return value if isinstance(value, int) else ""


def _status(snap: TenantSnapshot) -> dict:
    rows = snap.objects("teams", "teams_status") or []
    return rows[0] if rows and isinstance(rows[0], dict) else {}


def _site_used(snap: TenantSnapshot) -> Callable[[dict], date | None]:
    """When a team's own site was last used: people can work in its files and never open Teams."""
    found: dict[str, tuple[int, str]] = {}  # by the owner's address and by the end of its own, the first one listed
    for n, site in enumerate(usage_sites(snap) or []):
        if not site.get("lastActivityDate") or not is_group_site(site):
            continue
        used = (n, site["lastActivityDate"])
        found.setdefault(as_text(site.get("ownerPrincipalName")).lower(), used)
        if (path := url_key(site.get("url")).rpartition("/sites/"))[1]:
            found.setdefault(f"/{path[2]}", used)

    def last(team: dict) -> date | None:
        mail = as_text(team.get("mail")).lower()
        mine = [found[k] for k in (mail, f"/{mail.split('@')[0]}") if k in found] if mail else []
        return parse_day(min(mine)[1]) if mine else None

    return last


def _inactive(team: dict, read_at: datetime, activity_read: bool, site: date | None) -> str | None:
    """Why a team counted as inactive when Teams was read (its last activity, in words), ``UNKNOWN`` when Microsoft
    says nothing about when it was used, or None. ``site`` is when its site was last used."""
    if not activity_read or team.get("isArchived") is True:  # put away on purpose already
        return None
    created = parse_day(team.get("createdDateTime"))
    cutoff = (read_at - timedelta(days=INACTIVE_DAYS)).date()
    if created is None or created > cutoff:
        return None
    last = parse_day(team.get("lastActivity"))
    if (last and last > cutoff) or (site and site > cutoff):
        return None
    if last is None and site is None:
        return UNKNOWN
    return last.isoformat() if last else "None recorded"


@report(
    "teams",
    "Teams channels, guests and apps",
    "Each team's private and shared channels and who is in them, guests and people from other organisations, "
    "the apps added to each team, what members and guests can change, and teams nobody has used lately.",
    ("teams",),
    group="files",
    order=55,
    keywords="teams channels private channels shared channels guests external people apps installed "
    "inactive teams unused teams microsoft teams clean up cleanup archived team settings",
    uses=("sharing",),
)
def teams_report(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    teams = snap.objects("teams", "team")
    if teams is None:
        out.unavailable = NOT_COLLECTED
        return
    status = _status(snap)
    parts = status.get("parts") if isinstance(status.get("parts"), dict) else {}
    out.parts = dict(parts)
    have_channels = parts.get("channels") == "read"
    have_members = have_channels and parts.get("members") == "read"
    have_apps = parts.get("apps") == "read"
    hidden = status.get("concealed") is True
    activity_read = status.get("activity") is True and not hidden
    waiting = [p for p in status.get("waiting") or [] if isinstance(p, str)]
    notices = []
    if waiting:
        notices.append(waiting_text(snap.tenant["name"], waiting))
    if status.get("concealed"):
        notices.append(CONCEALED_NOTICE)
    out.notice = " ".join(notices)

    def missing(part: str, what: str) -> str:
        if parts.get(part) == "waiting":
            return f"{what} will show once the client approves the new permission."
        return f"{what} couldn't be read; see the Teams collection's log."

    def unread(part: str) -> tuple[str, str]:
        """A tile's value and foot for a part that wasn't read."""
        if parts.get(part) == "waiting":
            return "Waiting", "For the client's approval"
        return "Not read", "See the collection's log"

    every = Section(
        EVERY,
        [
            "Team",
            "Privacy",
            "Channels",
            "Private channels",
            "Shared channels",
            "Guests in channels",
            "From other organisations",
            "Apps",
            "Last activity",
            f"Active people ({INACTIVE_DAYS} days)",
            "Created",
        ],
        empty="This tenant has no teams.",
        drifts=(f"Active people ({INACTIVE_DAYS} days)",),
        optional=("Private channels", "Shared channels", "Created"),
    )
    inactive = Section(
        INACTIVE,
        ["Team", "Last activity", "Site last used", "Privacy", "Channels", "Created"],
        empty=f"Every team older than {INACTIVE_DAYS} days was used in the last {INACTIVE_DAYS} days."
        if activity_read
        else "Microsoft hides team names in this tenant's usage reports, so its activity can't be matched to "
        "teams and inactive teams can't be told. The note above says how to show names."
        if hidden
        else "Microsoft's Teams activity report wasn't available, so inactive teams can't be told.",
    )
    channels = Section(
        CHANNELS,
        ["Team", "Channel", "Type", "Members", "Owners", "Guests", "From other organisations", "Created"],
        empty="No team has a private or shared channel." if have_channels else missing("channels", "Channels"),
        about=("Team", "Channel"),
    )
    people = Section(
        PEOPLE,
        ["Team", "Channel", "Channel type", "Person", "Email", "Who"],
        empty="No guests or people from other organisations are in a private or shared channel."
        if have_members
        else missing("members" if have_channels else "channels", "Who is in each private and shared channel"),
        about=("Team", "Channel", "Person", "Email"),
    )
    apps = Section(
        APPS,
        ["Team", "App", "Source", "Version"],
        empty="No apps are added to any team." if have_apps else missing("apps", "The apps in each team"),
        about=("Team", "App"),
    )
    n_private = n_shared = n_guests = n_external = n_custom = 0
    stale = untold = 0
    site_used = _site_used(snap)
    for team in sorted(teams, key=lambda t: as_text(t.get("displayName")).lower()):
        name = as_text(team.get("displayName")) or "Unnamed team"
        active = team.get("activeUsers")
        privacy = PRIVACY.get(as_text(team.get("visibility")), as_text(team.get("visibility")))
        listed = [c for c in team.get("channels") or [] if isinstance(c, dict)] if have_channels else []
        read = isinstance(team.get("channels"), list)
        guests = external = 0
        for c in listed:
            kind = as_text(c.get("type")) or "standard"
            if kind not in ("private", "shared"):
                continue
            n_private += kind == "private"
            n_shared += kind == "shared"
            members_read = c.get("membersRead") is True
            g, x = _count(c.get("guestCount")), _count(c.get("externalCount"))
            guests += g or 0
            external += x or 0
            no_owner = members_read and not c.get("ownerCount")
            channels.add(
                [
                    name,
                    as_text(c.get("name")),
                    CHANNEL_TYPES.get(kind, kind),
                    _count(c.get("memberCount")) if members_read else "Not read",
                    _count(c.get("ownerCount")) if members_read else "",
                    g if members_read else "",
                    x if members_read else "",
                    as_text(c.get("createdDateTime"))[:10],
                ],
                "medium" if no_owner else "low" if (g or x) else None,
            )
            for p in c.get("members") or [] if members_read else []:
                if not isinstance(p, dict) or not (p.get("external") or p.get("role") == "guest"):
                    continue
                people.add(
                    [
                        name,
                        as_text(c.get("name")),
                        CHANNEL_TYPES.get(kind, kind),
                        as_text(p.get("name")),
                        as_text(p.get("email")),
                        EXTERNAL if p.get("external") else GUEST,
                    ],
                    "low",
                )
        n_guests += guests
        n_external += external
        team_apps = [a for a in team.get("apps") or [] if isinstance(a, dict)] if have_apps else []
        for a in team_apps:
            custom = a.get("distribution") == "sideloaded"
            n_custom += custom
            apps.add(
                [name, as_text(a.get("name")), as_text(a.get("source")) or "Unknown", as_text(a.get("version"))],
                "medium" if custom else None,
            )
        used = site_used(team)
        why = _inactive(team, snap.read_at("teams", now), activity_read, used)
        if why == UNKNOWN:
            why, untold = None, untold + 1
        stale += why is not None
        if why is not None:
            inactive.add(
                [
                    name,
                    why,
                    used.isoformat() if used else UNKNOWN,
                    privacy,
                    len(listed) if read else "",
                    as_text(team.get("createdDateTime"))[:10],
                ],
                "low",
            )
        every.add(
            [
                name,
                privacy,
                len(listed) if read else "",
                sum(c.get("type") == "private" for c in listed) if read else "",
                sum(c.get("type") == "shared" for c in listed) if read else "",
                guests if have_members and read else "",
                external if have_members and read else "",
                len(team_apps) if have_apps and isinstance(team.get("apps"), list) else "",
                as_text(team.get("lastActivity")) or ("None recorded" if activity_read else ""),
                NOT_KNOWN if active is None and team.get("inActivityReport") else _count(active),
                as_text(team.get("createdDateTime"))[:10],
            ],
            "low" if why is not None else None,
        )

    n = len(teams)
    every.intro = (
        f"{plural(n, 'team')}. Guests and people from other organisations are counted in private and shared "
        "channels; a team's own guests are in the Groups and Teams report."
    )
    inactive.intro = (
        f"{plural(stale, 'team')} older than {INACTIVE_DAYS} days with no activity in the last {INACTIVE_DAYS} "
        f"days, in Teams or its site (Microsoft's reports run a couple of days behind). Ask "
        f"{verb(stale, 'its', 'their')} owners whether they're still needed; archiving a team in the Teams "
        "admin centre keeps its content read-only."
    )
    if untold:
        out.notes.append(
            f"Microsoft doesn't say when {plural(untold, 'team')} {verb(untold, 'was', 'were')} last used, so "
            f"{verb(untold, 'it is', 'they are')} not counted as inactive."
        )
    channels.intro = (
        "Private channels are only visible to their members. Shared channels can include people from other "
        "organisations, who never become guests here. A channel without an owner has nobody to manage its "
        "members."
    )
    people.intro = (
        "Guests (accounts invited into this tenant) and people from other organisations in each private and "
        "shared channel. Check each still needs access."
    )
    apps.intro = (
        "Apps added to each team. Custom uploads (sideloaded apps) bypass the Teams store and your "
        "organisation's app catalogue, so check each is expected."
    )
    if status.get("limit"):
        out.notes.append(f"Channels and apps were read for the first {status['limit']} teams only.")
    out.tiles = [
        Tile("Teams", n, "Teams in this tenant", rows=Rows(EVERY)),
        Tile(
            "Inactive teams",
            stale if activity_read else "Hidden" if hidden else "Not read",
            f"No activity in {INACTIVE_DAYS} days"
            if activity_read
            else "Microsoft hides team names"
            if hidden
            else "Needs Microsoft's activity report",
            ("warn" if stale else "ok") if activity_read else None,
            Rows(INACTIVE),
        ),
        Tile(
            "Private and shared channels",
            n_private + n_shared if have_channels else unread("channels")[0],
            f"{n_private} private, {n_shared} shared" if have_channels else unread("channels")[1],
            rows=Rows(CHANNELS),
        ),
        Tile(
            "Guests and outsiders in channels",
            n_guests + n_external if have_members else unread("members" if have_channels else "channels")[0],
            f"{plural(n_guests, 'guest')}, {n_external} from other organisations"
            if have_members
            else unread("members" if have_channels else "channels")[1],
            ("warn" if n_guests + n_external else "ok") if have_members else None,
            Rows(PEOPLE),
        ),
        Tile(
            "Custom uploaded apps",
            n_custom if have_apps else unread("apps")[0],
            "Apps added outside the store and catalogue" if have_apps else unread("apps")[1],
            ("warn" if n_custom else "ok") if have_apps else None,
            Rows(APPS, {"Source": CUSTOM_UPLOAD}),
        ),
    ]
    settings, archived = _settings(teams)
    out.tiles.append(archived)
    out.sections = [inactive, channels, people, apps, settings, every]


def _settings(teams: list[dict]) -> tuple[Section, Tile]:
    """Which teams are archived, and what each lets its members and guests change."""
    section = Section(
        SETTINGS,
        ["Team", "Archived", *MAY],
        intro="Each team's owners choose these in Teams, under Manage team, Settings. Teams where a guest can delete a "
        "channel are flagged. An archived team is read-only, so nobody can change it until it's restored.",
        empty="This tenant has no teams.",
        optional=("Members add private channels", "Members change tabs", "Members change connectors"),
        needs=("teams",),
    )
    archived = unread = 0
    for team in sorted(teams, key=lambda t: as_text(t.get("displayName")).lower()):
        name = as_text(team.get("displayName")) or "Unnamed team"
        if team.get("settingsRead") is not True:
            unread += 1
            section.add([name, NOT_CHECKED, *[NOT_CHECKED] * len(MAY)])
            continue
        away = team.get("isArchived") is True
        archived += away
        may = [(team.get(part) or {}).get(setting) for part, setting in MAY.values()]
        risky = (team.get("guestSettings") or {}).get("allowDeleteChannels") is True and not away
        section.add(
            [
                name,
                NOT_CHECKED if team.get("isArchived") is None else away,
                *(NOT_CHECKED if m is None else m for m in may),
            ],
            "low" if risky else None,
        )
    if unread:
        section.unread = tuple(section.columns[1:])
    return section, Tile(
        "Archived teams",
        NOT_CHECKED if teams and unread == len(teams) else archived,
        f"{plural(unread, 'team')} not checked" if unread else "Read-only, and not counted as inactive",
        rows=Rows(SETTINGS, {"Archived": "Yes"}),
    )
