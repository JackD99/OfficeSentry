"""Rows for the entries about how each team, channel and phone number is set up and used. ``team_details.py`` has the
entries. Something collected before Microsoft was asked for a detail says "Not known", never "no"."""

from __future__ import annotations

from datetime import datetime

from ... import phone_numbers as phones
from ...snapshot import TenantSnapshot
from ...text import plural
from ...usage import CONCEALED_NOTICE
from ..data_reports import DataReport, Section, _date
from ..phone_numbers import _why_not
from ..registry import source
from ..sharepoint import NOT_KNOWN, known
from ..teams import CHANNEL_TYPES, INACTIVE_DAYS
from .files_tables import FILES, IDENTITY, tail, yes_no
from .teams_tables import TENANT, _country, _limited, _missing, _teams

NAMELESS = "Unnamed team"


# -- Teams -----------------------------------------------------------------------------------------


@source(
    "team-activity",
    "Who and what is active in each team",
    "How many of each team's channels are used, and how many guests and people from other companies take part.",
    ("teams",),
    needs=(FILES,),
)
def team_activity(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, status = read
    if status.get("concealed") is True:
        report.notice = CONCEALED_NOTICE
    if why := _missing(snap, status, "channels", "Channels"):
        report.notes.append(why)
    _limited(report, status)
    table = Section(
        "Who and what is active in each team",
        [
            "Team",
            "Channels",
            "Channels used",
            "Share used",
            "Shared channels",
            "Shared channels used",
            "Active guests",
            "Active people from other companies",
            "Last activity",
        ],
        intro=f"Used and active are over {INACTIVE_DAYS} days, as Microsoft counts them. It can miss some shared "
        "channels with people from outside. People from other companies are in shared channels, with no guest account.",
        empty="This tenant has no teams.",
        needs=("teams",),
        about=("Team",),
        compare=False,
    )
    for t in teams:
        if t.get("isArchived") is True:
            continue
        listed = t.get("channels")
        there = len(listed) if isinstance(listed, list) else None
        shared = sum(c.get("type") == "shared" for c in listed) if there is not None else None
        used, seen = t.get("activeChannels"), t.get("inActivityReport")
        table.add(
            [
                t.get("displayName") or NAMELESS,
                known(there),
                known(used),
                NOT_KNOWN if used is None or there is None else f"{min(100 * used / there, 100):.0f}%" if there else "",
                known(shared),
                known(0 if shared == 0 else t.get("activeSharedChannels")),
                known(t.get("reportedGuests")),
                known(t.get("activeExternalUsers")),
                _date(t.get("lastActivity")) or ("None recorded" if seen else NOT_KNOWN),
            ]
        )
    tail(report, table)


@source(
    "team-messages",
    "What can be done to messages in each team",
    "Whether people can change or delete their messages in each team, and whether owners can delete anybody's.",
    ("teams",),
    needs=(FILES,),
)
def team_messages(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, _ = read
    table = Section(
        "What can be done to messages in each team",
        ["Team", "Archived", "People edit their own", "People delete their own", "Owners delete anybody's"],
        intro="Each team's owners choose these. A Teams messaging policy can be stricter than the team. A deleted "
        "message can still be found by an admin if a retention policy covers Teams.",
        empty="This tenant has no teams.",
        needs=("teams",),
        about=("Team",),
    )
    unread = 0
    for t in teams:
        read_it, may = t.get("settingsRead") is True, t.get("messagingSettings") or {}
        unread += not read_it
        table.add(
            [
                t.get("displayName") or NAMELESS,
                yes_no(t.get("isArchived") if read_it else None),
                *(
                    yes_no(may.get(k) if read_it else None)
                    for k in ("allowUserEditMessages", "allowUserDeleteMessages", "allowOwnerDeleteMessages")
                ),
            ]
        )
    if unread:
        report.notes.append(f"The settings of {plural(unread, 'team')} couldn't be read.")
    tail(report, table)


# -- Channels --------------------------------------------------------------------------------------


@source(
    "channel-list",
    "Every channel",
    "Every channel in every team, whether it's archived, and whether it has an email address.",
    ("teams",),
    needs=(FILES,),
)
def channel_list(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    read = _teams(snap, report)
    if read is None:
        return
    teams, status = read
    if why := _missing(snap, status, "channels", "Channels"):
        report.unavailable = why
        return
    _limited(report, status)
    if n := sum(not isinstance(t.get("channels"), list) for t in teams):
        report.notes.append(f"The channels of {plural(n, 'team')} couldn't be read.")
    table = Section(
        "Every channel",
        ["Team", "Channel", "Type", "Created", "Archived", "Has an email address", "Team archived"],
        intro="A channel gets an email address the first time somebody asks Teams for it. What's sent there is posted "
        "in the channel. Who may send to it is set on the channel, and Microsoft doesn't tell us that.",
        empty="This tenant has no teams.",
        needs=("teams",),
        about=("Team", "Channel"),
    )
    for t in teams:
        for c in sorted(t.get("channels") or [], key=lambda c: str(c.get("name") or "").lower()):
            kind = c.get("type") or "standard"
            table.add(
                [
                    t.get("displayName") or NAMELESS,
                    c.get("name") or "?",
                    CHANNEL_TYPES.get(kind, "Standard" if kind == "standard" else kind),
                    _date(c.get("createdDateTime")),
                    yes_no(c.get("archived")),
                    yes_no(c.get("takesEmail")),
                    yes_no(t.get("isArchived")),
                ]
            )
    tail(report, table)


# -- Phone numbers ---------------------------------------------------------------------------------

MOVING = {"firmOrderCommitmentAccepted": "On its way, date agreed", "completed": "Moved in"}
CAN = {
    "userAssignment": "A person",
    "voiceApplicationAssignment": "A menu or queue",
    "conferenceAssignment": "Dialling into meetings",
    "teamsPhoneMobile": "A mobile on Teams",
}


@source(
    "phone-number-details",
    "What each phone number is set up for",
    "Whether each phone number has an emergency address, is being moved in, and what it can be given to.",
    ("phone_numbers", "users"),
    needs=(TENANT, IDENTITY),
)
def phone_number_details(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = phones.status(snap)
    if why := _why_not(snap, status):
        report.unavailable = why
        return
    if status.get("cut") is True:
        report.notice = "Microsoft's list of numbers was cut short, so some are missing."
    full = phones.show_full(snap.conn, snap.tenant["id"])
    table = Section(
        "What each phone number is set up for",
        [
            "Number",
            "Used for",
            "Who has it",
            "Country",
            "Provided by",
            "Emergency address",
            "Moved from another provider",
            "Can be given to",
        ],
        intro="The emergency address is where help is sent when somebody calls the emergency services. None "
        "recorded means Microsoft has none: your phone company may hold it instead."
        + ("" if full else " Numbers are part-hidden on purpose."),
        empty="No Teams phone numbers.",
        needs=("phone_numbers",),
        about=("Number",),
    )
    for n in phones.numbers(snap):
        address, can, moving = n.row.get("emergencyAddress"), n.row.get("can"), n.row.get("moving")
        told = "moving" in n.row
        table.add(
            [
                phones.shown(n.number, full),
                n.use,
                n.holder,
                _country(n.row.get("country")),
                n.kind,
                NOT_KNOWN if address is None else "Recorded" if address else "None recorded",
                MOVING.get(moving, NOT_KNOWN) if moving else "No" if told else NOT_KNOWN,
                NOT_KNOWN if can is None else [CAN[c] for c in CAN if c in can] or "Nothing listed",
            ]
        )
    tail(report, table)
