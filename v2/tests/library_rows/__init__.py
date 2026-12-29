"""Made-up rows for the report library's entries that find nothing on the demo data, one module for each area.

Each module has ``ROWS``: an entry's key, with rows it should find and rows it shouldn't, by the column's name in the
table. Write what the report would write, and leave out the columns the entry doesn't look at (``flag`` is the row's)::

    ROWS = {
        "guests-blocked": ([{"Sign-in allowed": "No"}], [{"Sign-in allowed": "Yes"}]),
    }

``TESTED`` is for entries an area's own tests hold to data as Microsoft sends it, which proves more: the keys, taken
from what those tests are run with and never typed again, so one can't be in it without a test::

    from tests.test_specific_mail import CASES

    TESTED = {case[0] for case in CASES}

``test_library_rows.py`` reads both, and fails for an entry that has never found anything.
"""

import importlib
import pkgutil
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from officesentry.reports.specific import ENTRIES, RETIRED, Entry


def day(ago: int) -> str:
    """A date this many days ago, as a table has it."""
    return f"{datetime.now(UTC) - timedelta(days=ago):%Y-%m-%d}"


def every() -> tuple[dict[str, tuple[list[dict], list[dict]]], set[str]]:
    """(made-up rows by entry, the entries tested elsewhere) from every area, but for those folded into another."""
    out, tested = {}, set()
    for found in pkgutil.iter_modules(__path__):
        area = importlib.import_module(f"{__name__}.{found.name}")
        rows = getattr(area, "ROWS", {})
        assert not out.keys() & rows.keys(), f"{found.name} has rows for an entry another area has"
        out |= rows
        tested |= set(getattr(area, "TESTED", ()))
    return {k: v for k, v in out.items() if k not in RETIRED}, tested - RETIRED.keys()


def entry_of(key: str) -> Entry:
    """The entry with this key or, for one that was folded into another, that one with the filter its address has now,
    which still has to find the same rows."""
    if (old := RETIRED.get(key)) is None:
        return ENTRIES[key]
    return replace(ENTRIES[old.into], query=old.query)
