"""Leavers, fully closed: everyone whose sign-in is blocked and what their account still holds, on one page.

What's left on each account is worked out by the leaver checklist of a person's own page
(``profile.leavers.reclaim``), so this report and that sheet can't disagree. Reads stored data only.
"""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timedelta

from ..checks import SEVERITY_RANK
from ..collectors import REGISTRY
from ..devices import parse_ts
from ..licences import last_sign_in, never_signed_in
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from ..usage import COLLECTOR
from .data_reports import DataReport, Rows, Section, Tile
from .identity_reports import Money
from .profile.base import Person
from .profile.leavers import LEAVER_COLLECTORS, Reclaim, Stored, reclaim
from .registry import report

OPEN = "Still open"
ITEMS = "What's left on each account"
CLOSED = "Nothing left open"
NOT_COLLECTED = "User data hasn't been collected yet. Refresh Users on the client page."
NOT_KNOWN = "Not known"
NEW_DAYS = 30  # a blocked account this new that was never used is a starter's, not a leaver's
OUTWARD = ("Forwarding", "Shared files")  # what still sends or shows the client's data to somebody

# How the summary counts each area: "2 licences", "1 phone".
AREAS = {
    "Licence": "licence",
    "Forwarding": "forwarding setting",
    "Mailbox access": "Access to other mailboxes",
    "Phone": "phone or tablet",
    "Shared files": "Shared files",
    "Device": "device",
    "Group owner": "group with no other owner",
    "List owner": "List with no other owner",
    "Admin role": "admin role",
    "Azure role": "Azure roles",
}
PLURALS = {"phone or tablet": "phones or tablets", "group with no other owner": "groups with no other owner"}


def _day(value: datetime | None) -> str:
    return value.date().isoformat() if value else ""


def _cost(costs: list[float | None], currency: str) -> object:
    """What licences cost a month together; "Not priced" when none of them has a price."""
    known = [c for c in costs if c is not None]
    return "Not priced" if costs and not known else Money(sum(known), currency)


def _areas(found: Reclaim) -> list[str]:
    """What's still open in a few words, worst first: "1 admin role", "2 licences"."""
    counts = Counter(i.area for i in found.left_open)
    worst = {}
    for item in found.left_open:
        worst[item.area] = min(worst.get(item.area, 9), SEVERITY_RANK.get(item.severity or "", 9))
    out = []
    for area in sorted(counts, key=lambda a: (worst[a], list(AREAS).index(a))):
        words = AREAS[area]
        out.append(words if words[0].isupper() else plural(counts[area], words, PLURALS.get(words)))
    return out


def is_leaver(user: dict, box: dict | None, read: datetime) -> bool | None:
    """Whether a blocked member account belonged to somebody who left. None for a new account that has never been
    used, which is probably a starter's. A shared mailbox, room or piece of equipment is blocked by design; a shared
    mailbox that was once signed in to was somebody's own."""
    last = last_sign_in(user)
    kind = (box or {}).get("RecipientTypeDetails")
    if kind not in (None, "", "UserMailbox") and not (kind == "SharedMailbox" and last):
        return False
    created = parse_ts(user.get("createdDateTime"))
    if last is None and created and created > read - timedelta(days=NEW_DAYS):
        return None
    return True


@report(
    "leavers",
    "Leavers, fully closed",
    "Everyone whose sign-in is blocked, and what is still open on their account: licences, forwarding, phones, "
    "shared files, devices, groups and admin roles.",
    (*LEAVER_COLLECTORS, "tenant_profile", "user_details", COLLECTOR),
    group="identity",
    order=52,
    keywords="offboarding offboard left staff ex-employees former employees disabled blocked accounts hr "
    "checklist reclaim licences close account",
    uses=("offboarding",),
    draws_on=(
        "all-users",
        "licences",
        "mailboxes",
        "inbox-rules",
        "mailbox-permissions",
        "mailbox-size",
        "mailbox-holds",
        "usage",
        "mobile-devices",
        "onedrive",
        "shared-files",
        "devices",
        "groups",
        "distribution-lists",
        "admins",
        "azure-security",
    ),
    compared=False,
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    users = snap.objects("users", "user")
    if users is None:
        out.unavailable = NOT_COLLECTED
        return
    stored, read = Stored(snap, now), snap.read_at("users", now)
    people = {d["_id"]: d for d in snap.objects("user_details", "person") or []} if out.may_use("all-users") else {}
    priced = out.may_use("licences")

    leavers: list[tuple[Person, Reclaim]] = []
    starters = by_design = 0
    for u in users:
        if u.get("accountEnabled") is not False or u.get("userType") == "Guest":
            continue
        p = Person(snap, u, now, stored.roles)
        left = is_leaver(u, stored.mailbox(p), read)
        if left:
            leavers.append((p, reclaim(p, stored, out.may_use)))
        elif left is None:
            starters += 1
        else:
            by_design += 1

    still, items, closed = _sections(leavers, people, priced)
    out.sections = [still, items, closed]
    missing = stored.missing(out.may_use)
    whole = not missing and out.sees_all
    _tiles(out, leavers, still, items, whole, priced, stored.currency)
    _notes(out, snap, stored, missing, starters, by_design)


def _sections(leavers, people: dict[str, dict], priced: bool) -> tuple[Section, Section, Section]:
    who = ["Account", "Name", "Department", "Last sign-in"]
    still = Section(
        OPEN,
        [*who, "Still open", *(["Licences a month"] if priced else [])],
        intro="People who can no longer sign in, but whose account still costs money, sends mail, holds a device or "
        f"keeps access. Work down the list: “{ITEMS}”, further down, says what to do about each part.",
        empty="Nobody whose sign-in is blocked has anything still open in the data collected.",
        compare=False,
        about=("Account",),
    )
    items = Section(
        ITEMS,
        ["Account", "What", "What's left", "What to do"],
        intro="Everything on the accounts above. Rows with no flag, such as the mailbox itself, are there to help "
        "you decide, and can stay.",
        empty="Nothing is left on any leaver's account in the data collected.",
        compare=False,
        filter_columns=("What",),
        about=("Account", "What", "What's left"),
    )
    closed = Section(
        CLOSED,
        [*who, "Still kept"],
        intro="People who have left with nothing for anyone to do. Their mailbox or files may be kept on purpose.",
        empty="No leaver has everything closed yet." if leavers else "Nobody has left.",
        compare=False,
        about=("Account",),
    )
    ranked = []
    for p, found in leavers:
        worst = min((SEVERITY_RANK.get(i.severity or "", 9) for i in found.left_open), default=9)
        ranked.append((worst, p.label.lower(), p, found))
    severities = {rank: name for name, rank in SEVERITY_RANK.items()}
    for worst, _, p, found in sorted(ranked, key=lambda r: r[:2]):
        last = last_sign_in(p.user)
        seen = _day(last) or (never_signed_in(p.user) if p.user.get("signInActivityAvailable") else NOT_KNOWN)
        row = [p.label, p.user.get("displayName") or "", (people.get(p.id) or {}).get("department") or "", seen]
        if not found.left_open:
            closed.add([*row, [f"{i.area}: {i.found}" for i in found.items]], key=p.id)
            continue
        cost = _cost(found.costs, found.currency)
        still.add([*row, _areas(found), *([cost] if priced else [])], severities.get(worst), key=p.id)
        for item in sorted(found.items, key=lambda i: not i.open):
            items.add([p.label, item.area, item.found, item.todo], item.severity if item.open else None)
    return still, items, closed


def _tiles(out: DataReport, leavers, still: Section, items: Section, whole: bool, priced: bool, currency: str) -> None:
    unsure = "Not everything could be checked"
    done = len(leavers) - len(still.rows)
    out.tiles = [
        Tile(
            "Leavers with something open",
            len(still.rows) if still.rows or whole else NOT_KNOWN,
            (f"Of {plural(len(leavers), 'person', 'people')} who can't sign in" if whole else f"At least. {unsure}")
            if still.rows or whole
            else unsure,
            ("bad" if "high" in still.flags else "warn") if still.rows else "ok" if whole else None,
            Rows(OPEN),
        ),
        Tile(
            "Leavers fully closed",
            done if whole else NOT_KNOWN,
            ("Nothing left to do" if done else "None yet" if leavers else "Nobody has left") if whole else unsure,
            rows=Rows(CLOSED),
        ),
    ]
    if priced:
        costs = [c for _, r in leavers for c in r.costs]
        holding, unpriced = sum(bool(r.costs) for _, r in leavers), costs.count(None)
        out.tiles.append(
            Tile(
                "Leavers' licences a month",
                _cost(costs, currency),
                f"Still held by {plural(holding, 'person', 'people')}"
                + (f"; {plural(unpriced, 'licence')} not priced" if 0 < unpriced < len(costs) else ""),
                "warn" if holding else "ok",
                Rows(ITEMS, {"What": "Licence"}),
            )
        )
    if any(out.may_use(k) for k in ("mailboxes", "inbox-rules", "shared-files")):
        outward = sum(row[1] in OUTWARD for row in items.rows)
        out.tiles.append(
            Tile(
                "Forwarding and shared files",
                outward if outward or whole else NOT_KNOWN,
                "Still sends or shows files to others" if outward else "None found" if whole else unsure,
                "bad" if outward else "ok" if whole else None,
                Rows(ITEMS, {"What": list(OUTWARD)}),
            )
        )


def _notes(out: DataReport, snap, stored: Stored, missing: list[str], starters: int, by_design: int) -> None:
    if missing:
        out.notes.append(
            f"Not checked, because the data hasn't been collected or couldn't be read: {', '.join(missing)}. Someone "
            f"under {CLOSED} may still have something open there."
        )
    if part := partly_read(snap, LEAVER_COLLECTORS):
        out.notes.append(part)
    if stored.boxes is None:
        out.notes.append(
            "Without the mailbox list, a shared mailbox's or a room's own blocked account can't be told from a "
            "person's, so some of these may not be people."
        )
    aside = []
    if by_design:
        aside.append(
            f"{plural(by_design, 'blocked account')} {verb(by_design, 'belongs', 'belong')} to a shared mailbox, room "
            f"or piece of equipment, which should be blocked, so {verb(by_design, 'it isn', 'they aren')}'t here."
        )
    if starters:
        aside.append(
            f"{plural(starters, 'blocked account')} made in the last {NEW_DAYS} days {verb(starters, 'has', 'have')} "
            f"never been used, so {verb(starters, 'it looks like a starter', 'they look like starters')} and "
            f"{verb(starters, 'isn', 'aren')}'t here."
        )
    aside.append(
        "Someone who has left but can still sign in isn't here: look for them in Inactive accounts and block their "
        "sign-in. Office Sentry doesn't collect who owns app registrations, Power Automate flows or phone numbers, "
        "so check those before you delete an account."
    )
    out.footnote = " ".join(aside)


def partly_read(snap: TenantSnapshot, collectors) -> str:
    """Said when Microsoft only answered part of a collection, so that something could be missing from a report."""
    some = [REGISTRY[c].title for c in collectors if c in snap.runs and snap.runs[c]["status"] == "partial"]
    if not some:
        return ""
    return f"Only partly read last time, so something could be missing: {'; '.join(some)}."
