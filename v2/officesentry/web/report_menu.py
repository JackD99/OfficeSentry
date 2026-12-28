"""One client's report menu: every report the reader may open there, those with nothing to say in one closed line at
the end, and a mark on one that couldn't be read or has just got something to show.

Change report (``_macros.report_picker``), a client's Reports tab and the Reports card on its overview
(``_report_list.report_directory``) and the Reports page for one client (``library.html``) all list ``of()``. Which
reports have nothing to say is ``reports/set_aside.py``'s to decide. Only a report that opens for the reader is looked
at here, its parts too, so neither the line nor its count says anything of a report left out of a client's portal. A
client isn't given the reasons: those name licences.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from flask import g

from .. import capabilities, store
from ..permissions import SUMMARY_CAPABILITY
from ..reports import library, registry, set_aside
from ..text import day, plural, verb
from .access import can, hidden_reports, is_staff, report_capability

NEW, UNREAD = "New", "Not read"


@dataclass
class Item(library.Entry):
    mark: str = ""  # NEW, UNREAD or ""
    about_mark: str = ""
    why: str = ""  # why it's in the line at the end, for the MSP's own people


@dataclass
class Menu:
    areas: list[library.Area]  # as ``library.catalogue`` has them, the summaries first
    aside: list[Item] = field(default_factory=list)
    title: str = ""  # "11 reports with nothing to show"
    why: str = ""  # "7 need a licence, 4 are empty"


def entry_capability(entry: library.Entry) -> str:
    return SUMMARY_CAPABILITY.get(entry.kind) or report_capability(entry.key)


def of(tenant_id: int, on: str | None = None) -> Menu:
    """The menu for one client. On a past day (``on``) every report is in its place: what a report shows now says
    nothing about that day."""
    hide = hidden_reports(tenant_id)
    areas = library.catalogue(hide)
    for area in areas:
        area.entries = [e for e in area.entries if can(entry_capability(e), tenant_id)]
    return arrange(tenant_id, areas, hide) if not on else Menu(areas)


def arrange(tenant_id: int, areas: list[library.Area], hide: frozenset[str]) -> Menu:
    """``areas``, which hold what the reader may open and nothing in ``hide``, as a menu."""
    places = set_aside.places(g.db, tenant_id)
    if not places:  # the worker hasn't looked at this client yet
        return Menu(areas)
    menu, why = Menu([]), []
    for area in areas:
        kept = []
        for e in area.entries:
            item, state = _item(tenant_id, e, places, hide) if e.kind == "data" else (e, "")
            if state:
                menu.aside.append(item)
                why.append(state)
            else:
                kept.append(item)
        menu.areas.append(library.Area(area.key, area.title, kept))
    if menu.aside:
        menu.title = f"{plural(len(why), 'report')} with nothing to show"
        if is_staff():
            menu.why = _counted(why.count(set_aside.LICENCE), why.count(set_aside.EMPTY))
    return menu


def _counted(licence: int, empty: int) -> str:
    said = []
    if licence:
        said.append(f"{licence} {verb(licence, 'needs', 'need')} a licence")
    if empty:
        said.append(f"{empty} {verb(empty, 'is', 'are')} empty")
    return ", ".join(said)


def _item(tenant_id: int, e: library.Entry, places: dict, hide: frozenset[str]) -> tuple[Item, str]:
    """The entry with its mark, and why it goes in the line at the end ("" when it keeps its place). A report whose page
    shows others as well only goes there when none the reader opens has anything to say."""
    parts = [k for k in registry.parts_of(e.key) if k not in hide and can(report_capability(k), tenant_id)]
    found = [places.get(k, set_aside.Place(set_aside.UNSURE)) for k in (e.key, *parts)]
    states = [p.state for p in found]
    item = Item(**vars(e))
    if all(s in set_aside.ASIDE for s in states):
        return replace(item, why=_reason(tenant_id, e.key, states[0]) if is_staff() else ""), states[0]
    if states[0] == set_aside.UNREAD or (set_aside.UNREAD in states and set_aside.SHOWS not in states):
        return replace(item, mark=UNREAD, about_mark="It couldn't be read. Open it to see why."), ""
    if since := max(p.since for p in found):
        return replace(item, mark=NEW, about_mark=f"It has had something to show since {day(since)}."), ""
    return item, ""


def licence_gap(tenant, report: str):
    """What the client's licences lack for a report (``capabilities.gap``)."""
    try:
        caps = store.tenant_capabilities(tenant)
    except (KeyError, IndexError, TypeError, ValueError):  # a row without them, or not readable
        caps = {}
    return capabilities.gap(caps, report)


def _reason(tenant_id: int, key: str, state: str) -> str:
    thing = set_aside.THINGS.get(key)
    if state == set_aside.EMPTY:
        return thing.none
    caps = store.tenant_capabilities(store.get_tenant(g.db, tenant_id))
    needs = capabilities.gap(caps, key)[0] or ([capabilities.label(thing.needs)] if thing and thing.needs else [])
    return f"Needs {' and '.join(needs)}" if needs else "Needs a licence they don't have"
