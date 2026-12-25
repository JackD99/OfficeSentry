"""Who has what's coming up, in words, for the staff pages that say so (``my_work.py`` has the forms). Apart from it,
since the report pages say it too and My work needs what they need."""

from __future__ import annotations

from collections.abc import Iterable

from flask import g

from .. import home, item_states, upcoming
from .access import can, is_staff


def held_on(items: Iterable[upcoming.Item]) -> dict[str, str]:
    """Who is dealing with each thing on Coming up and where they are with it, by ``Item.place``, in words."""
    items = [i for i in items if i.tenant]
    states = item_states.load(g.db, {i.tenant["id"] for i in items})
    rows = {i.place: row for i in items if (row := item_states.of(states, i)) and item_states.is_held(row)}
    names = home.usernames(g.db, {r["handed_to"] for r in rows.values() if r["handed_to"]})
    gone = "Deleted account"
    return {place: names.get(r["handed_to"], gone) + item_states.how_far(r) for place, r in rows.items()}


def held_here(tenant, path: str) -> list[tuple[upcoming.Item, str]]:
    """What somebody has of the things coming up that this page of the client's is about, for staff only: the report
    that shows it doesn't otherwise say so."""
    if not is_staff() or not can("reports.tenant", tenant["id"]):
        return []
    if not any(k.startswith("due:") for _, k in item_states.load(g.db, [tenant["id"]])):
        return []
    here = [i for i in upcoming.collect(g.db, [tenant]).items if i.href.partition("#")[0] == path]
    held = held_on(here)
    return [(i, held[i.place]) for i in here if i.place in held]
