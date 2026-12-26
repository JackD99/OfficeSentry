"""Specific reports: one question each, named the way somebody would ask for it ("Guests who never accepted").

There are far more of these than detail reports (``registry``), and each is only a few lines, because an entry holds no
data of its own. It names a table of a detail report and the filters that answer its question, in the same terms as the
address of that report (``views.View``), so its rows are always that report's rows and its number is the number that
report gives. Who may open it, what the client's licences have to include and when it was read are the detail
report's too. Those that ask different things of the same table share a page (``Family``), so the lists stay short.

Each area is a module here with one ``Area`` and its entries (``entry.py`` says how to write them). A new module is
found by itself: nothing else has to be changed to add one. ``judge.py`` works out an entry's rows for one client,
``counts.py`` keeps how many there are, ``across.py`` puts every client's together and ``find.py`` searches the names.
"""

from __future__ import annotations

from importlib import import_module
from pkgutil import iter_modules

from .entry import AREAS, ENTRIES, Area, Entry, Family, Topic

_ENGINE = frozenset({"entry", "judge", "counts", "across", "find"})

for _module in sorted(m.name for m in iter_modules(__path__)):
    if _module not in _ENGINE:
        import_module(f"{__name__}.{_module}")
AREAS.sort(key=lambda a: (a.order, a.title))

__all__ = ["AREAS", "ENTRIES", "Area", "Entry", "Family", "Topic"]
