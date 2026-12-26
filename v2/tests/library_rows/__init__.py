"""Made-up rows for the report library's entries that find nothing on the demo data, one module for each area.

Each module has ``ROWS``: an entry's key, with rows it should find and rows it shouldn't, by the column's name in the
table. Write what the report would write, and leave out the columns the entry doesn't look at (``flag`` is the row's)::

    ROWS = {
        "guests-blocked": ([{"Sign-in allowed": "No"}], [{"Sign-in allowed": "Yes"}]),
    }

``test_library_rows.py`` reads them, and fails for an entry that has never found anything.
"""

import importlib
import pkgutil
from datetime import UTC, datetime, timedelta


def day(ago: int) -> str:
    """A date this many days ago, as a table has it."""
    return f"{datetime.now(UTC) - timedelta(days=ago):%Y-%m-%d}"


def every() -> dict[str, tuple[list[dict], list[dict]]]:
    out: dict = {}
    for found in pkgutil.iter_modules(__path__):
        rows = importlib.import_module(f"{__name__}.{found.name}").ROWS
        assert not out.keys() & rows.keys(), f"{found.name} has rows for an entry another area has"
        out |= rows
    return out
