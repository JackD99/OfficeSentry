"""Group membership: who is in which group, of every kind.

Built from what's already stored, matched to the tenant's accounts: Groups and Teams has the member object IDs
(``memberIds``), owners and guest addresses of teams and Microsoft 365 groups, and Group nesting the member IDs of
security groups and distribution lists. Nothing here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime

from .. import outsiders
from ..checks.groups import m365_groups, other_groups
from ..collectors import group_nesting
from ..collectors.groups import GROUP_LIMIT, MEMBER_IDS_KEPT
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from .data_reports import VISIBILITY, DataReport, Rows, Section, Tile, _owner_names
from .registry import report

GUEST_MANY = 5  # a guest in this many teams and groups is flagged for review

BY_PERSON = "By person"
BY_GROUP = "By team or group"
EVERY = "Every membership"

KINDS = {
    "security": "Security group",
    "mail_security": "Mail-enabled security group",
    "distribution": "Distribution list",
}
NOT_READ = "Not read"  # who owns a security group or list, apart from those that can be given admin roles

DIRECT_NOTE = (
    "Members are the people added to each group itself. Somebody who's only in a group inside it isn't listed: "
    "Empty, nested and dynamic groups shows which groups hold others."
)
OTHERS_MISSING = (
    "Security groups and distribution lists show after the next collection of Group nesting. Until then only teams "
    "and Microsoft 365 groups are included."
)


class _Person:
    def __init__(self, account: str, name: str, kind: str, status: str):
        self.account, self.name, self.kind, self.status = account, name, kind, status
        self.groups: dict[str, str] = {}  # group id -> name
        self.added = 0  # of those, the ones somebody put them in, not a rule

    @property
    def guest(self) -> bool:
        return self.kind == outsiders.GUEST

    @property
    def outside(self) -> bool:
        return self.kind != outsiders.MEMBER

    @property
    def disabled(self) -> bool:
        return self.status == "Disabled"


def _sort_name(text: str) -> str:
    return (text or "").lower()


def _kind(g: dict) -> str:
    return "Team" if g.get("isTeam") else KINDS.get(g.get("kind"), "Microsoft 365 group")


def _owners(g: dict) -> str:
    if g.get("kind") in KINDS and not isinstance(g.get("owners"), list):
        return NOT_READ
    return _owner_names(g)


def _not_checked(g: dict) -> str:
    if g.get("kind") in KINDS:
        limit = group_nesting.GROUP_LIMIT
        return f"Not checked: past the first {limit:,} read, or Microsoft didn't answer for it"
    return f"Not checked: members are read for the first {GROUP_LIMIT} teams and groups only"


@report(
    "group-membership",
    "Group membership",
    "Who is in which team, Microsoft 365 group, security group and distribution list: each person's groups, "
    "each group's members, and every membership in one table.",
    ("groups", "users", "group_nesting"),
    group="files",
    order=60,
    keywords="members membership teams groups who is in security groups distribution lists member of",
)
def membership(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    groups = m365_groups(snap)
    users = snap.objects("users", "user")
    if groups is None:
        report.unavailable = "Group data hasn't been collected yet. Refresh Groups and Teams on the client page."
        return
    if users is None:
        report.unavailable = "User data hasn't been collected yet. Refresh Users on the client page."
        return

    people: dict[str, _Person] = {}
    by_address: dict[str, str] = {}
    for u in users:
        account = u.get("userPrincipalName") or u.get("mail") or u["_id"]
        people[u["_id"]] = _Person(
            account,
            u.get("displayName") or "",
            outsiders.kind(u),
            "Enabled" if u.get("accountEnabled") else "Disabled",
        )
        for key in ("mail", "userPrincipalName"):
            if isinstance(u.get(key), str) and u[key]:
                by_address.setdefault(u[key].lower(), u["_id"])

    others_read = other_groups(snap)
    groups = sorted([*groups, *(others_read or [])], key=lambda g: _sort_name(g.get("displayName")))
    checked = [g for g in groups if g.get("examined")]
    truncated = [g for g in checked if g.get("memberIdsComplete") is False]
    members_of: dict[str, list[str]] = {}  # group id -> person keys
    others: dict[str, int] = {}  # group id -> members that aren't accounts
    for g in checked:
        gid, name = g["_id"], g.get("displayName") or g["_id"]
        keys = [mid for mid in g.get("memberIds") or [] if mid in people]
        unmatched = len(g.get("memberIds") or []) - len(keys)
        # Guest addresses are stored separately: add any guest the ID list didn't reach (a truncated list),
        # or whose account isn't in the user list.
        for address in g.get("guests") or []:
            key = by_address.get(address.lower())
            if key is None:
                key = f"guest:{address.lower()}"
                people.setdefault(key, _Person(address, "", outsiders.GUEST, "Not in the user list"))
                if g.get("memberIdsComplete") is not False:
                    unmatched -= 1  # its object ID was among the unmatched ones
            if key not in keys:
                keys.append(key)
        # What's left isn't an account: a nested group, a device or a contact. Group nesting keeps only the IDs of
        # people and groups, so there it's the rest of the count.
        if g.get("kind") in KINDS and g.get("memberIdsComplete") is not False:
            unmatched = (g.get("memberCount") or 0) - len(keys)
        others[gid] = max(unmatched, 0)
        for key in keys:
            people[key].groups[gid] = name
            people[key].added += not g.get("dynamic")
        members_of[gid] = keys

    # -- By person
    person = Section(
        BY_PERSON,
        ["Account", "Name", "Type", "Account status", "Teams and groups", "Member of"],
        intro="Every account and the teams, groups and lists it's a member of. " + DIRECT_NOTE,
        empty="The tenant has no accounts.",
    )
    ordered = sorted(people.values(), key=lambda p: (_sort_name(p.name or p.account), _sort_name(p.account)))
    for p in ordered:
        count = len(p.groups)
        flag = None
        if p.added and p.disabled:
            flag = "low"  # a leaver who still has access when the account is re-enabled
        elif p.guest and p.added >= GUEST_MANY:
            flag = "low"
        person.add(
            [
                p.account,
                p.name,
                p.kind,
                p.status,
                count,
                sorted(p.groups.values(), key=_sort_name),
            ],
            flag,
        )

    # -- By team or group
    group = Section(
        BY_GROUP,
        ["Name", "Kind", "Team", "Visibility", "Owners", "Members", "Member list", "Guests", "Note"],
        intro="Every team, Microsoft 365 group, security group and distribution list, and the accounts in it. "
        "Owners of security groups and lists show only for groups that can hold admin roles; Distribution lists "
        "has who manages each list.",
        empty="The tenant has no groups.",
        filter_columns=("Kind",),
        optional=("Team", "Visibility"),
    )
    every = Section(
        EVERY,
        ["Account", "Name", "Type", "Account status", "Team or group", "Kind", "Team", "Owner"],
        intro="One row per person per team or group, to filter and pivot in Excel.",
        empty="Nobody is a member of a group.",
        compare=False,
        filter_columns=("Kind",),
        optional=("Team",),
    )
    for g in groups:
        gid, name = g["_id"], g.get("displayName") or g["_id"]
        visibility = VISIBILITY.get(g.get("visibility"), g.get("visibility") or "")
        if not g.get("examined"):
            group.add(
                [
                    name,
                    _kind(g),
                    g.get("isTeam"),
                    visibility,
                    _owners(g),
                    "Not checked",
                    [],
                    [],
                    _not_checked(g),
                ]
            )
            continue
        keys = members_of.get(gid, [])
        listed = sorted((people[k].account for k in keys), key=_sort_name)
        note = []
        if g.get("memberIdsComplete") is False:
            hidden = max((g.get("memberCount") or 0) - len(g.get("memberIds") or []), 0)
            listed.append(plural(hidden, "more member") + " not listed")
            note.append(f"Member list cut at the first {MEMBER_IDS_KEPT:,}")
        if others.get(gid, 0) > 0:
            listed.append(plural(others[gid], "other member") + " (groups, devices or contacts)")
        if g.get("kind") in KINDS:
            guests = sorted((people[k].account for k in keys if people[k].outside), key=_sort_name)
        else:
            guests = list(g.get("guests") or [])
        if (g.get("guestCount") or 0) > len(guests):
            guests.append(plural(g["guestCount"] - len(guests), "more guest"))
        group.add(
            [
                name,
                _kind(g),
                g.get("isTeam"),
                visibility,
                _owners(g),
                g.get("memberCount") or 0,
                listed,
                guests,
                "; ".join(note),
            ]
        )
        owners = {(o.get("upn") or "").lower() for o in g.get("owners") or [] if o.get("upn")}
        owners_read = _owners(g) != NOT_READ
        for k in keys:
            p = people[k]
            every.add(
                [
                    p.account,
                    p.name,
                    p.kind,
                    p.status,
                    name,
                    _kind(g),
                    g.get("isTeam"),
                    p.account.lower() in owners if owners_read else NOT_READ,
                ]
            )
    every_sorted = sorted(
        zip(every.rows, every.flags, strict=True),
        key=lambda rf: (_sort_name(rf[0][1] or rf[0][0]), _sort_name(rf[0][4])),
    )
    every.rows, every.flags = [r for r, _ in every_sorted], [f for _, f in every_sorted]

    # -- Headline figures
    in_some = [p for p in people.values() if p.groups]
    counts = sorted({str(len(p.groups)) for p in in_some}, key=int)
    guests_in = [p for p in in_some if p.outside]
    set_up = outsiders.as_members(sum(not p.guest for p in guests_in))
    disabled_in = sum(p.disabled for p in in_some)
    guest_memberships = sum(
        sum(people[k].outside for k in members_of[g["_id"]]) if g.get("kind") in KINDS else g.get("guestCount") or 0
        for g in checked
    )
    report.tiles = [
        Tile(
            "Teams and groups checked",
            len(checked),
            f"of {plural(len(groups), 'team, group or list', 'teams, groups and lists')}",
            "warn" if len(checked) < len(groups) else None,
            Rows(BY_GROUP),
        ),
        Tile(
            "People in at least one",
            len(in_some),
            plural(disabled_in, "disabled account") + " among them" if disabled_in else "",
            "warn" if disabled_in else None,
            Rows(BY_PERSON, {"Teams and groups": counts}) if counts else None,
        ),
        Tile(
            "People in none",
            len(people) - len(in_some),
            "Not a member of any team, group or list"
            if others_read is not None
            else "Not a member of any team or Microsoft 365 group",
            rows=Rows(BY_PERSON, {"Teams and groups": "0"}),
        ),
        Tile(
            "Guests in groups",
            len(guests_in),
            (f"{set_up}, " if set_up else "") + f"{plural(guest_memberships, 'guest membership')} in all",
            rows=Rows(BY_PERSON, {"Type": list(outsiders.OUTSIDE), "Teams and groups": counts}) if guests_in else None,
        ),
    ]

    if others_read is None:
        report.notes.append(OTHERS_MISSING)
    if len(checked) < len(groups):
        report.notes.append(
            f"Members were read for {len(checked):,} of {len(groups):,} teams, groups and lists. Office Sentry reads "
            f"the first {GROUP_LIMIT:,} teams and Microsoft 365 groups and the first {group_nesting.GROUP_LIMIT:,} "
            "security groups and distribution lists. The rest show as Not checked, and their members aren't counted."
        )
    if truncated:
        report.notes.append(
            f"{plural(len(truncated), 'group')} with more than {MEMBER_IDS_KEPT:,} members "
            f"{verb(len(truncated), 'is', 'are')} listed only in part: "
            + ", ".join(g.get("displayName") or g["_id"] for g in truncated)
            + "."
        )
    report.sections = [person, group, every]
