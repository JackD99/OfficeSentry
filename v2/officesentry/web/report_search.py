"""One search over every report the person opens, wherever it's typed: the Reports page and a client's Reports tab
(``all_reports.py``) and the box at the top of every page (``jump.py``).

There are two kinds. The reports, which are what the menus list and what a number of reports counts, and the detailed
ones behind them (``reports/specific``), each one question asked of the same rows. A search finds both at once
(``reports/specific/find.py``) and always has the reports first. Only staff have the detailed ones.

What's looked through is what this person opens, at this client or at any of theirs, so nothing they can't open is ever
found or counted.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import g

from ..reports import library
from ..reports.registry import parts_of
from ..reports.specific import Entry, find
from . import specific
from .access import can, hidden_reports, is_staff
from .report_menu import entry_capability


def opens(tenant_id: int | None) -> list[library.Entry]:
    """The reports this person opens at a client (None: at some client), in the menus' order. How many there are is the
    number every page gives."""
    if (known := g.setdefault("reports_open", {}).get(tenant_id)) is None:
        known = g.reports_open[tenant_id] = [
            e
            for area in library.catalogue(hidden_reports(tenant_id))
            for e in area.entries
            if can(entry_capability(e), tenant_id)
        ]
    return known


def detailed(tenant_id: int | None) -> list[Entry]:
    """The detailed ones they open there: none for a client's own people."""
    return specific.opened(tenant_id) if is_staff() else []


@dataclass
class Found:
    reports: list[library.Entry] = field(default_factory=list)  # best first
    exact: list[list[Entry]] = field(default_factory=list)  # detailed ones, a list for each page they're on, best first
    near: list[list[Entry]] = field(default_factory=list)  # and those that only come close
    unknown: bool = False  # a word typed is in none of them

    def __bool__(self) -> bool:
        return bool(self.reports or self.exact or self.near)


def _main(e: library.Entry) -> find.Main:
    title, words, about = e.search.split(" | ", 2)
    return find.Main(e.key, title, words, about, parts_of(e.key) if e.kind == "data" else ())


def search(q: str, tenant_id: int | None, for_clients: bool = False, guess: bool = True) -> Found:
    """What answers ``q``. ``for_clients``: only the reports worth sending one. Without ``guess`` a word no report has
    stays as it was typed, for a search that looks for people and things as well."""
    there = {e.key: e for e in opens(tenant_id)}
    hits = find.search(q, detailed(tenant_id), guess)
    asked = [_main(e) for k, e in there.items() if not for_clients or k in library.FOR_CLIENTS]
    found = Found([there[k] for k in find.reports(q, hits, asked, guess)], unknown=not all(map(knows, find.told(q))))
    if not for_clients:
        found.exact, found.near = hits.exact, hits.near
    return found


def knows(word: str, whole: bool = False) -> bool:
    """Whether any report has the word, or one that means the same, whoever is asking. ``whole``: not
    the start of one."""
    return find.known(word, whole)
