"""What somebody who is leaving would leave behind, in one sentence, for Coming up and the email about them.

The checklist on their page (``leavers.py``) has each thing and what to do about it. This counts the ones a client has
to decide about before the day: licences, mailboxes they can open, devices, teams only they own and the people who
report to them. It says nothing about costs, and nothing from a report that takes more than the person's page to open.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime

from ...snapshot import TenantSnapshot
from ...text import plural, verb
from .base import Person
from .leavers import Stored, reclaim

READS = ("licences", "devices", "groups")  # the parts of the checklist it counts


def reports_to(snap: TenantSnapshot, user_id: str) -> int | None:
    """How many people who can sign in have this person as their manager; None when managers weren't read."""
    people = snap.objects("user_details", "person")
    if people is None:
        return None
    working = {u["_id"] for u in snap.objects("users", "user") or [] if u.get("accountEnabled")}
    return sum((p.get("manager") or {}).get("id") == user_id and p["_id"] in working for p in people)


def summary(user: dict, stored: Stored, now: datetime) -> str:
    """Such as "Leaves behind 2 licences, 1 device and 3 people who report to them."."""
    p = Person(stored.snap, user, now)
    left = Counter(i.area for i in reclaim(p, stored, lambda report: report in READS).left_open)
    boxes, people = len(stored.opens(p, stored.mailbox(p))), reports_to(stored.snap, p.id)
    said = [
        text
        for n, text in (
            (left["Licence"], plural(left["Licence"], "licence")),
            (boxes, f"access to {plural(boxes, 'other mailbox', 'other mailboxes')}"),
            (left["Device"], plural(left["Device"], "device")),
            (left["Group owner"], f"{plural(left['Group owner'], 'team or group', 'teams or groups')} only they own"),
            (people, f"{plural(people or 0, 'person', 'people')} who {verb(people or 0, 'reports', 'report')} to them"),
        )
        if n
    ]
    gaps = [
        name
        for name, missing in (
            ("mailboxes", stored.boxes is None and not stored.no_exchange),
            ("devices", stored.computers is None),
            ("groups", stored.owned is None),
            ("managers", people is None),
        )
        if missing
    ]
    behind = f"Leaves behind {_and(said)}." if said else "Nothing found that they'd leave behind."
    return behind + (f" Not checked, because it couldn't be read: {', '.join(gaps)}." if gaps else "")


def _and(parts: list[str]) -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} and {parts[-1]}"
