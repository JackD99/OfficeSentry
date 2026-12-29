"""Specific reports: one question each, named the way somebody would ask for it ("Guests who never accepted").

There are far more of these than detail reports (``registry``), and each is only a few lines, because an entry holds no
data of its own. It names a table of a detail report and the filters that answer its question, in the same terms as the
address of that report (``views.View``), so its rows are always that report's rows and its number is the number that
report gives. Who may open it, what the client's licences have to include and when it was read are the detail
report's too. Those that ask different things of the same table share a page (``Family``), so the lists stay short.

Each other module here has some entries (``entry.py`` says how to write them) and whatever rows they need that no detail
report has (``registry.source``). A new module is found by itself: nothing else has to be changed to add one. Where an
entry shows is ``categories.py``, and ``jobs.py`` has the short lists picked for one piece of work. ``judge.py`` works
out an entry's rows for one client, ``counts.py`` keeps how many there are, ``across.py`` puts every client's together
``find.py`` searches the names, and ``retired.py`` says where a report that
was folded into another one went.
"""

from __future__ import annotations

from importlib import import_module
from pkgutil import iter_modules

from .categories import topic
from .entry import CATEGORIES, ENTRIES, TOPICS, Category, Entry, Family, Topic
from .jobs import JOBS, Job
from .retired import RETIRED, Retired, current

_ENGINE = frozenset({"entry", "categories", "jobs", "judge", "counts", "across", "find", "said", "retired"})

for _module in sorted(m.name for m in iter_modules(__path__)):
    if _module not in _ENGINE:
        import_module(f"{__name__}.{_module}")


def count() -> int:
    """How many detailed reports there are, for the documents and the website. A page gives what the person opens."""
    return len(ENTRIES)


__all__ = [
    "CATEGORIES",
    "ENTRIES",
    "JOBS",
    "TOPICS",
    "Category",
    "Entry",
    "Family",
    "RETIRED",
    "Job",
    "Retired",
    "Topic",
    "count",
    "current",
    "topic",
]
