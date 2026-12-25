"""The first rows of a long list, and the rest when somebody asks.

A page over 150 clients opens with what matters first, not with every row of every client. The same address with
``rows=`` draws more, so whatever the page checks before it shows a client is checked again for each extra fetch:

    ?rows=<list>:300          that many rows of one list (its id on the page)
    ?rows=<list>:all          every row of it
    ?rows=all                 every row of every list on the page
    ?find=<list>:<words>      only the rows with all of these words, from all of them (the search box over the list)

Totals, counts, filters and downloads are worked out from every row before a list comes here. ``tables.js`` opens these
addresses in place.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from urllib.parse import urlencode

from flask import request
from markupsafe import Markup

from ..reports import views

# Rows a page draws before it's asked for more, by how much each row of the page weighs. Tables of a report have their
# own (views.PAGE_ROWS). tests/test_page_sizes.py holds every page to a size with 150 clients.
CLIENTS = 40  # the Clients page and a report for all clients: a client is drawn up to four times
CHECKS = 25  # clients, each with a square for every check
PROJECTS = 60
TODAY = 8  # lines of one part of Today
TODAY_MORE = 50  # and how many more at a time

ALL = "all"


def _asked(name: str) -> list[str]:
    """What the address says of this list: ["300"] for ``rows=<name>:300``."""
    return [v[len(name) + 1 :] for v in request.args.getlist("rows") if v.startswith(f"{name}:")]


def limit(name: str, size: int) -> int | None:
    """How many rows of this list to draw: ``size`` unless the address asks for more. None is every row."""
    if ALL in request.args.getlist("rows"):
        return None
    for value in _asked(name):
        if value == ALL:
            return None
        if value.isdecimal() and len(value) < 10:
            return max(size, int(value))
    return size


def words(name: str) -> str:
    """What's searched for in this list, as it's compared: small letters, single spaces."""
    found = next((v for v in request.args.getlist("find") if v.startswith(f"{name}:")), "")
    return " ".join(found[len(name) + 1 :][:200].lower().split())


def _href(name: str, rows: str) -> str:
    """This page with that much of the list, and the rest of its address as it is."""
    kept = [
        (k, v)
        for k, v in request.args.items(multi=True)
        if k != "row" and not (k == "rows" and v.startswith(f"{name}:"))
    ]
    return f"{request.path}?{urlencode([*kept, ('rows', f'{name}:{rows}')])}"


@dataclass
class Shown:
    """The rows of a list this page draws, and what there is besides."""

    name: str
    rows: list
    total: int  # every row of the list
    found: int  # the rows with the words searched for; every row without any
    words: str = ""
    step: int = 0
    groups: list = field(default_factory=list)  # of a report's table under headings (views.Group)
    keys: list = field(default_factory=list)  # a report table's key for each row

    @property
    def left(self) -> int:
        """How many rows there are that the page doesn't draw."""
        return self.found - len(self.rows)

    @property
    def more(self) -> int:
        """How many "Show more" adds, or 0 when that would be all of them."""
        return self.step if self.left > self.step else 0

    @property
    def more_href(self) -> str:
        return _href(self.name, str(len(self.rows) + self.step))

    @property
    def all_href(self) -> str:
        return _href(self.name, ALL)

    @property
    def attrs(self) -> Markup:
        """What tables.js needs to know on the <table>: that rows are left out, and what was searched for."""
        out = Markup(' data-list="{}"').format(self.name)
        if self.left:
            out += Markup(" data-rest")
        if self.left or self.words:
            out += Markup(' data-total="{}"').format(self.total)
        if self.words:
            out += Markup(' data-found="{}" data-matches="{}"').format(self.words, self.found)
        return out


def take(
    name: str, rows: list, size: int, text: Callable | None = None, step: int = 0, among: Callable | None = None
) -> Shown:
    """The first ``size`` of ``rows``, or as many as the address asks for. ``text`` gives a row's words, for a list with
    a search box: only what the row shows, or a search would tell what the page keeps back. ``among``
    names the part of the list a row is in: some rows of every part are drawn, not only the first part's."""
    asked = words(name) if text else ""
    found = [r for r in rows if views.has_words(text(r), asked.split())] if asked else list(rows)
    n = views.room(len(found), limit(name, size))
    if among and n < len(found):
        parts: dict = {}
        for r in found:
            parts.setdefault(among(r), []).append(r)
        kept = views.shares([len(p) for p in parts.values()], n)
        first = [r for part, k in zip(parts.values(), kept, strict=True) for r in part[:k]]
    else:
        first = found[:n]
    return Shown(name, first, len(rows), len(found), asked, step or size)


def table(tv: views.TableView) -> Shown:
    """The same for a report's table, which is searched by what its rows and headings say."""
    name = f"tbl-{tv.slug}"
    asked = words(name)
    drawn = tv.drawn(limit(name, tv.page_rows or views.PAGE_ROWS), asked.split())
    return Shown(name, drawn.rows, len(tv.rows), drawn.found, asked, views.PAGE_ROWS, drawn.groups, drawn.keys)


def client_words(row) -> str:
    """What a list of clients is searched by."""
    return f"{row.tenant['name']} {row.tenant['tenant_ref']}"
