"""Who makes the changes in a client's directory, and which of them stand out: at night, from an address or a country
that isn't usual, a first change, or a great many at once. For ``reports/specific/people_tables.py``.

What people do to their own sign-in methods and devices isn't here: it's most of the log, and has its own reports.
"""

from __future__ import annotations

import ipaddress
import re
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta, tzinfo

from .adminactivity import _actor
from .directory_changes import APP, NOT_KNOWN, PERSON, SYNC, Change, _change, _targets, norm
from .directory_objects import _done
from .values import as_text

PARTNER, MICROSOFT, GUEST = "IT partner", "Microsoft", "Guest"
EMERGENCY, BLOCKED, GONE = "Emergency account", "Blocked now", "Not in the directory now"
ADMIN, NO_ROLE = "Admin", "No admin role"

# How a partner's own staff are named in a client's log: the partner's name and "Technician" is all it says beside it.
# https://learn.microsoft.com/entra/id-governance/tenant-governance/how-to-monitor-governing-activity
_TECHNICIAN = re.compile(r"^user_[0-9a-f]{32}(@|$)", re.IGNORECASE)

AREAS = {
    "usermanagement": "Accounts",
    "groupmanagement": "Groups",
    "applicationmanagement": "Apps",
    "rolemanagement": "Admin roles",
    "policy": "Policies",
    "policymanagement": "Policies",
    "authorizationpolicy": "Policies",
    "crosstenantaccesssettings": "Policies",
    "conditionalaccess": "Policies",
    "directorymanagement": "Directory settings",
    "authentication": "Directory settings",
    "administrativeunit": "Directory settings",
    "device": "Devices",
    "devicemanagement": "Devices",
    "devicekeymanagement": "Devices",
    "entitlementmanagement": "Access packages",
    "accessreviews": "Access packages",
    "workflowmanagement": "Workflows",
    "taskmanagement": "Workflows",
    "provisioningmanagement": "Account sync",
    "keymanagement": "Devices",
}
OTHER = "Other"

# What everybody does for themselves, and what services write about each other all day.
_ROUTINE = frozenset(
    (
        *("add device", "register device", "update device", "add registered owner to device"),
        *("add registered users to device", "add windows hello for business credential", "add passwordless credential"),
        *("redeem external user invite", "accept terms of use", "change user password", "invitation email"),
        *("validate user authentication", "update stsrefreshtokenvalidfrom timestamp", "started (bulk)"),
        *("import", "export", "execution", "synchronization rule action", "process escrow", "other"),
    )
)
_OWN = re.compile(r"(get|self-service|user (registered|reviewed|started|canceled|deleted|changed|updated)) ")


def counts(category: str, activity: str) -> bool:
    """Whether an event is a change somebody made, for ``events.audits_between``'s ``keep``."""
    name = norm(activity)
    return name not in _ROUTINE and not _OWN.match(name)


def area(category: str) -> str:
    return AREAS.get(category.replace(" ", "").lower(), OTHER)


@dataclass(slots=True)
class Made:
    """One change, with who made it in words."""

    change: Change
    area: str
    who: str  # as reports show them
    who_id: str  # tells two with one name apart
    kinds: list[str]
    # What could stand out about it, for a person. "" for an app, which has no hours and no address.
    time: str = ""
    address: str = ""
    place: str = ""
    first: str = ""


@dataclass
class Known:
    """What the latest reads say about the accounts and apps there are."""

    users: dict[str, dict] | None  # by ID. None until accounts have been read
    admins: set[str]  # everybody known to have a role
    all_admins: bool  # whether that's all of them
    emergency: set[str]
    microsoft: set[str]  # the IDs of Microsoft's own apps
    apps: set[str]  # and of all there are

    def kinds(self, c: Change) -> list[str]:
        if c.by_type == SYNC:
            return [SYNC]
        if c.by_type == APP:
            # Microsoft's own services often come with no ID. A name alone proves nothing: any app can have it.
            if not c.by_id:
                return [NOT_KNOWN]
            return [MICROSOFT if c.by_id in self.microsoft else APP if c.by_id in self.apps else NOT_KNOWN]
        if c.by_type != PERSON:
            return [NOT_KNOWN]
        if _TECHNICIAN.match(c.by):
            return [PARTNER]
        out = [EMERGENCY] if c.by_id in self.emergency else []
        user = (self.users or {}).get(c.by_id)
        if user is None:
            guest = [GUEST] if "#ext#" in c.by.lower() else []
            return [*out, *guest, GONE if self.users is not None and c.by_id else NOT_KNOWN]
        if user.get("userType") == "Guest" or "#ext#" in c.by.lower():
            out.append(GUEST)
        if user.get("accountEnabled") is False:
            out.append(BLOCKED)
        out.append(ADMIN if c.by_id in self.admins else NO_ROLE if self.all_admins else NOT_KNOWN)
        return out


def made(events: Iterable[dict], known: Known) -> Iterator[Made]:
    """Each event as a change, newest first as they come. What an account did to itself is left out, apart from what
    gives it a role, a group or an app."""
    for event in events:
        targets = _targets(event)
        c = _change(event, targets[0] if targets else {}, _done(event), {})
        if c is None:
            continue
        where = area(as_text(event.get("category")))
        if c.own and where not in ("Admin roles", "Groups", "Apps"):
            continue
        if c.subject == "Not named":
            c.subject = ""
        who = c.by
        if _TECHNICIAN.match(who):
            who = f"{_said_by(event) or PARTNER} ({who[:9]})"
        yield Made(c, where, who, c.by_id or c.by.lower(), known.kinds(c))


def _said_by(event: dict) -> str:
    user = (event.get("initiatedBy") or {}).get("user") or {}
    return as_text(user.get("displayName")).strip() if _actor(event)[1] == "user" else ""


# -- What stands out ------------------------------------------------------------------------------

LATE, WORKING = "Out of hours", "Working hours"
NEW, USED = "New", "Used before"
USUAL, ABROAD = "A usual country", "Another country"
YES, NO = "Yes", "No"
DAY_STARTS, DAY_ENDS = 7, 19  # the hours when most people work, Monday to Friday


def late(at: datetime, zone: tzinfo) -> bool:
    here = at.astimezone(zone)
    return here.weekday() >= 5 or not DAY_STARTS <= here.hour < DAY_ENDS


def network(address: str) -> str:
    """The network an address is in: a home or a phone gets a new address in the same one all the time."""
    try:
        ip = ipaddress.ip_address(address.strip().strip("[]"))
    except ValueError:
        return ""
    return str(ipaddress.ip_network(f"{ip}/{24 if ip.version == 4 else 64}", strict=False))


def mark(
    found: list[Made],
    zone: tzinfo,
    before: set[str] | None,
    seen: dict[str, dict[str, datetime]],
    countries: dict[str, str],
    usual: set[str],
) -> None:
    """Say what could stand out about each change a person made. ``before`` is the names of everybody who made one
    before these, or None when nobody read that far back. ``seen`` is the first sign-in from each network, by account,
    ``countries`` where each address was when somebody signed in from it, and ``usual`` the countries this client
    usually signs in from, empty where that isn't known."""
    had: dict[str, set[str]] = {}
    for m in sorted(found, key=lambda m: m.change.at):
        c = m.change
        if c.by_type != PERSON:
            continue
        m.time = LATE if late(c.at, zone) else WORKING
        m.first = NO if m.who_id in had else NOT_KNOWN if before is None else NO if c.by.lower() in before else YES
        used = had.setdefault(m.who_id, set())
        here = network(c.ip)
        if not here:
            m.address = m.place = NOT_KNOWN
            continue
        # A sign-in just before the change is part of the same visit, so it doesn't make an address an old one.
        earlier = used | {n for n, at in seen.get(c.by_id, {}).items() if at < c.at - timedelta(days=1)}
        m.address = USED if here in earlier else NEW if earlier else NOT_KNOWN
        used.add(here)
        country = countries.get(c.ip)
        m.place = NOT_KNOWN if not country or not usual else USUAL if country in usual else ABROAD


# -- Many at once ---------------------------------------------------------------------------------

MANY, MANY_DELETED = "Many changes", "Many deletions"
MANY_IS, MANY_WITHIN = 20, timedelta(minutes=10)
DELETED_IS, DELETED_WITHIN = 10, timedelta(hours=1)
_DELETIONS = frozenset(
    ("delete user", "delete external user", "delete group", "delete device", "delete application")
    + ("remove service principal",)
)


def _runs(some: list[Made], least: int, within: timedelta) -> Iterator[list[Made]]:
    """Stretches of ``some`` (oldest first) where any ``least`` in a row came ``within`` that time."""
    i = 0
    while i + least <= len(some):
        if some[i + least - 1].change.at - some[i].change.at > within:
            i += 1
            continue
        j = i + least
        while j < len(some) and some[j].change.at - some[j - least + 1].change.at <= within:
            j += 1
        yield some[i:j]
        i = j


def bursts(found: Iterable[Made]) -> list[tuple[str, list[Made]]]:
    """Many changes in a few minutes by one person or app, and many deletions within an hour, newest first. The same
    thing done twice to one account counts once, because Microsoft often writes it down twice."""
    by: dict[str, list[Made]] = defaultdict(list)
    done: set[tuple] = set()
    for m in sorted(found, key=lambda m: m.change.at):
        c = m.change
        if c.failed or {SYNC, MICROSOFT}.intersection(m.kinds) or not (c.by_id or c.by_type == PERSON):
            continue
        minute = c.at.astimezone(UTC).strftime("%Y%m%d%H%M")
        if c.who and (key := (m.who_id, c.activity, c.who, minute)) in done:
            continue
        elif c.who:
            done.add(key)
        by[m.who_id].append(m)
    out = []
    for some in by.values():
        out += [(MANY, run) for run in _runs(some, MANY_IS, MANY_WITHIN)]
        gone = [m for m in some if m.change.activity in _DELETIONS]
        out += [(MANY_DELETED, run) for run in _runs(gone, DELETED_IS, DELETED_WITHIN)]
    return sorted(out, key=lambda r: r[1][0].change.at, reverse=True)
