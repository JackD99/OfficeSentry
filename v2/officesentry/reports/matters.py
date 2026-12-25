"""Who matters most in a list of people, or of what belongs to them: Global Administrators, and people who have left.

Both come from other reports (Admins and roles, and Leavers), told the same way as there and joined on Microsoft's id
for the account. Each is only told to somebody who opens the report it's from, so a mark, a filter or a sentence never
gives away what another page would refuse them.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..snapshot import TenantSnapshot
from .data_reports import Section
from .identity_reports import _named, _roles
from .leavers import is_leaver
from .profile.base import Person
from .profile.leavers import Stored

GLOBAL_ADMIN = "Global Administrator"
HAS_LEFT = "Has left"
ADMINS, LEAVERS, ACCOUNTS = "admins", "leavers", "all-users"  # the reports they're from


@dataclass
class Matters:
    """The accounts that matter, by id, and what each person is called."""

    marks: dict[str, str] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)


def of(snap: TenantSnapshot, now, opens: Callable[[str], bool]) -> Matters:
    """Who matters at a client, as far as whoever is reading may know. Someone who has left and is still an admin is
    marked as having left: that's what to act on."""
    users = snap.objects("users", "user") or []
    # A report has sign-in names of its own. What people are called is in the list of accounts.
    found = Matters(names={u["_id"]: _named(u) for u in users} if opens(ACCOUNTS) else {})
    if opens(ADMINS):
        found.marks |= {
            pid: GLOBAL_ADMIN for pid, p in (_roles(snap) or {}).items() if p["global_admin"] and p["type"] == "user"
        }
    if opens(LEAVERS):
        stored, read = Stored(snap, now), snap.read_at("users", now)
        for u in users:
            if u.get("accountEnabled") is not False or u.get("userType") == "Guest":
                continue
            if is_leaver(u, stored.mailbox(Person(snap, u, now, stored.roles)), read):
                found.marks[u["_id"]] = HAS_LEFT
    return found


def mark(section: Section, matters: Matters, leave_out: Iterable = ()) -> None:
    """Say on each row whose it is, when that picks some of them out: with half the rows marked or more, none are.
    ``leave_out`` holds the ids of rows somebody has already decided about."""
    out = set(leave_out)
    who = [
        (matters.marks[person],) if person in matters.marks and key not in out else ()
        for person, key in zip(section.people, section.keys, strict=True)
    ]
    if 2 * sum(map(bool, who)) >= len(who):
        who = [()] * len(who)
    section.who = who
