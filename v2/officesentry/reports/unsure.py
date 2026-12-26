"""Telling "there are none" from "nobody could say": what own checks and specific reports ask of a filtered table."""

from __future__ import annotations

import re
from datetime import date

from . import views
from .data_reports import Section

# What a cell says when it couldn't be told, not that there's nothing.
NOT_KNOWN = re.compile(
    r"^(unknown|not (known|collected|read|checked|reported|available|compared|assessed|worked out|looked at|listed|sure"
    r"|all checked|everything)|couldn't)\b"
    r"|^(hidden|not given|not in microsoft's report yet|needs (a permission|entra id p[12]))$",
    re.IGNORECASE,
)
# A note under a report that says part of it wasn't looked at.
MISSING = re.compile(
    r"\b(couldn't|can't|wasn't|weren't|hasn't|haven't|isn't known|aren't known|not known|not checked|not read"
    r"|until .* (collected|read|approve[sd]?)|the first \d[\d,]*|cut short|are missing|may be missing)\b",
    re.IGNORECASE,
)


def on_it(section: Section, table: str, view: views.View, today: date) -> tuple[list[int], int]:
    """The rows a filter leaves, and how many more it might if every cell it reads were known."""
    slugs = views.column_slugs(section)
    at = {c: slugs.index(c) for _, c in view.reads if c in slugs}
    found = views.on_it(section, table, view, today)
    maybe = set(range(len(section.rows)))
    for key in view.reads:
        fits = set(views.on_it(section, table, view.filters_of(lambda k, key=key: k == key), today))
        if (i := at.get(key[1])) is not None:
            named = {*view.filters.get(key, ()), *view.excluded.get(key, ())}  # the filter says what it makes of it
            fits |= {
                r
                for r, row in enumerate(section.rows)
                if any(v not in named and NOT_KNOWN.match(v) for v in views.values_of(row[i]))
            }
        maybe &= fits
    return found, len(maybe - set(found))
