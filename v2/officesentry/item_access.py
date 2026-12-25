"""Who a shared file or folder's own permissions let in, from the ``grants`` the Shared files collector keeps.

The collector's daily count and the File permissions report both count people outside here, so they agree. A file is
only read again when it changes, and a link ending isn't a change, so whatever lists shared files reads them through
``shared_items``: as they are now, without the links and access that have ended since."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import datetime

from .devices import parse_ts
from .snapshot import TenantSnapshot

# The daily count's metric. It was sharing.external_people before 2.16, which went on counting people whose link had
# expired until the file was next read. The new key starts a new line, so the difference never reads as a change.
OUTSIDE_PEOPLE = "sharing.outside_people"


def _ended(when: str | None, now: datetime) -> bool:
    ends = parse_ts(when)
    return ends is not None and ends < now


def grants(item: dict) -> list[dict]:
    return [g for g in item.get("grants") or [] if isinstance(g, dict) and g.get("who")]


def expired(grant: dict, now: datetime) -> bool:
    return _ended(grant.get("expires"), now)


def summary(links: list[dict], people: list[dict]) -> dict:
    """What an item's links and direct access come to: how far it's shared, and with whom."""
    anyone = [lk for lk in links if lk.get("scope") == "anonymous"]
    org = [lk for lk in links if lk.get("scope") == "organization"]
    outside = {e for lk in links for e in lk.get("external") or []} | {p["who"] for p in people if p.get("external")}
    return {
        "exposure": "anyone" if anyone else ("external" if outside else ("organization" if org else None)),
        "links": links,
        "people": people,
        "externalPeople": sorted(outside),
        "internalPeople": sorted(
            {p["who"] for p in people if not p.get("external")}
            | {g for lk in links for g in lk.get("people") or [] if g not in (lk.get("external") or [])}
        ),
        "anyoneLinks": len(anyone),
        "orgLinks": len(org),
        "neverExpires": any(not lk.get("expires") for lk in anyone),
    }


def current(item: dict, now: datetime) -> dict:
    """The item as it's shared at ``now``. Its ``grants`` stay as they were read, ended ones too, since the File
    permissions report lists those."""
    if not _ended(item.get("expires"), now):  # the first of its end dates
        return item
    links = [lk for lk in item.get("links") or [] if isinstance(lk, dict) and not _ended(lk.get("expires"), now)]
    people = [p for p in item.get("people") or [] if isinstance(p, dict) and p.get("who")]
    if "grants" in item:  # people have no end date of their own: the grant each came from has it
        left = Counter(
            (g["who"], g.get("can") == "Edit") for g in grants(item) if g.get("how") == "Direct" and not expired(g, now)
        )
        held, people = people, []
        for p in held:
            grant = (p["who"], "write" in (p.get("roles") or []))
            if left[grant]:
                left[grant] -= 1
                people.append(p)
    return {**item, **summary(links, people)}


def shared_items(snap: TenantSnapshot, now: datetime) -> list[dict] | None:
    """The files and folders with permissions of their own, as they're shared at ``now``. None when never read."""
    rows = snap.objects("shared_files", "shared_item")
    return None if rows is None else [current(i, now) for i in rows if isinstance(i, dict)]


def outside_people(items: Iterable[dict], now: datetime) -> set[str]:
    """The guests and outside addresses that can open at least one of the items at ``now``, in lower case."""
    return {
        g["who"].lower()
        for i in items
        for g in grants(i)
        if g.get("outside") and g.get("kind") == "guest" and not expired(g, now)
    }
