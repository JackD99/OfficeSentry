"""Who a shared file or folder's own permissions let in, from the ``grants`` the Shared files collector keeps.

The collector's daily count and the File permissions report both count people outside here, so they agree."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from .devices import parse_ts

# The daily count's metric. It was sharing.external_people before 2.16, which went on counting people whose link had
# expired until the file was next read. The new key starts a new line, so the difference never reads as a change.
OUTSIDE_PEOPLE = "sharing.outside_people"


def grants(item: dict) -> list[dict]:
    return [g for g in item.get("grants") or [] if isinstance(g, dict) and g.get("who")]


def expired(grant: dict, now: datetime) -> bool:
    when = parse_ts(grant.get("expires"))
    return when is not None and when < now


def outside_people(items: Iterable[dict], now: datetime) -> set[str]:
    """The guests and outside addresses that can open at least one of the items at ``now``, in lower case."""
    return {
        g["who"].lower()
        for i in items
        for g in grants(i)
        if g.get("outside") and g.get("kind") == "guest" and not expired(g, now)
    }
