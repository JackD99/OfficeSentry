"""How a specific report is written. A module of them looks like this::

    from .categories import topic

    accounts = topic("guests").family(
        "Guest accounts", "Everyone from outside with an account here.", report="guests", table="guest-accounts"
    )
    accounts.add("guests", "All", "All guest accounts", "Everyone from outside the company with an account.")
    accounts.add(
        "guests-never-accepted",
        "Never accepted",
        "Guests who never accepted their invitation",
        "Invited, but they've never used it. Remove the ones nobody is waiting for.",
        only={"invitation": "Not accepted"},
        sort="invited",
        words="pending unredeemed external",
        also=("accounts",),
    )

``categories.py`` has the topics, each in one category. A topic has families, and a family has entries. A family is one
page: every entry in it asks something else of the same table, and is a button on that page (its ``label``), so
near-variations don't crowd a list. Each entry is still a report of its own, with its own address, title and place in a
search. ``also`` lists it, or a whole family, under other topics where somebody would look for it: it's still one
report, at one address, counted once. ``report`` is a detail report's key and ``table`` the slug of one of its tables;
``add`` can take another table of the same report. Columns are slugs too, as they are in the report's address. What an
entry can ask:

* ``only`` / ``but``: a value or a list of them, shown only or left out (``""`` is blank, ``flag`` is the flag column)
* ``age``: ``lt30``, ``gt30``, ``gt90``, ``gt180``, ``gt365``, ``future`` or ``none`` (never), for a date
* ``least`` / ``most``: a number as the column has it (``"90%"``, ``"40 GB"``, ``1``)
* ``has``: text somewhere in the cell
* ``sort``: a column, with ``-`` before it for largest or latest first; ``top``: 10, 25, 50 or 100 rows of that order
* ``show`` / ``hide``: columns the detail report leaves out or shows; ``count``: a column to draw the rows by
* ``words``: what people type for it that isn't in its title or its line

A family, or one entry, can also be held back further than the report its rows are from: ``needs`` names capabilities
its reader holds as well, and ``staff_only`` keeps it from a client's own people and out of emails. That hides the
question, not the rows, which are still in that report for whoever opens it. Where the rows themselves are the secret,
they're a ``source`` of their own with the marks on it (``registry.source``), and every entry made from it has them.

An entry with no filter at all is the whole table, which comes first in its family. ``tests/test_specific.py`` holds
every entry to the data: its table and columns are there, its values are ones the report uses, and no two ask the same.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from functools import cached_property

from ... import permissions
from .. import views
from ..registry import SOURCES, Source

_KEY = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
TITLE_MOST = 80  # a saved view's name, which an email of one uses
LABEL_MOST = 24  # a button, which is never cut short: about three words
FAMILY_MOST = 14  # entries on one page: more than that is two questions
TOPIC_MOST = 24  # a line in a category's card
TOPICS_MOST = 10  # in a category

ENTRIES: dict[str, Entry] = {}
CATEGORIES: list[Category] = []
TOPICS: dict[str, Topic] = {}


@dataclass(frozen=True)
class Entry:
    key: str  # its address, which never changes: pins, saved links and schedules have it
    label: str  # its button on the family's page
    title: str
    about: str
    table: str  # which of the family's report's tables its rows are in, by slug
    query: str  # the filters, sort and columns, as that report's address has them
    family: Family = field(repr=False, compare=False)
    words: str = ""
    needs: tuple[str, ...] = ()  # capabilities, besides those of its report
    also: tuple[Topic, ...] = field(default=(), repr=False, compare=False)  # where else it's listed
    held: bool = False  # staff only by its own mark or its family's

    @cached_property
    def view(self) -> views.View:
        return views.View.parse(self.query)

    @property
    def report(self) -> str:
        """The detail report its rows are from."""
        return self.family.report

    @property
    def source(self) -> Source | None:
        """What says how far its rows may go, when they aren't a detail report's."""
        return SOURCES.get(self.report)

    @property
    def staff_only(self) -> bool:
        return self.held or bool(self.source and self.source.staff_only)

    @property
    def sent(self) -> bool:
        """Whether an email or an issued file may have it."""
        return not self.staff_only and (self.source is None or self.source.sent)

    @property
    def across(self) -> bool:
        """Whether it can be read for every client at once."""
        return self.source is None or self.source.across

    @property
    def recorded(self) -> bool:
        """Whether opening it is written in the activity log first."""
        return bool(self.source and self.source.recorded)

    @property
    def topic(self) -> Topic:
        return self.family.topic

    @property
    def category(self) -> Category:
        return self.family.topic.category

    @property
    def topics(self) -> tuple[Topic, ...]:
        """Its own, then those it's also listed under."""
        return (self.topic, *self.also)


@dataclass(eq=False)
class Family:
    """One page: entries that ask different things of the same data."""

    topic: Topic = field(repr=False)
    title: str
    about: str
    report: str
    table: str
    needs: tuple[str, ...] = ()
    staff_only: bool = False
    also: tuple[str, ...] = ()
    entries: list[Entry] = field(default_factory=list)

    def add(
        self,
        key: str,
        label: str,
        title: str,
        about: str,
        *,
        only: Mapping[str, object] = {},  # noqa: B006 (none of these is changed)
        but: Mapping[str, object] = {},  # noqa: B006
        age: Mapping[str, str] = {},  # noqa: B006
        least: Mapping[str, object] = {},  # noqa: B006
        most: Mapping[str, object] = {},  # noqa: B006
        has: Mapping[str, str] = {},  # noqa: B006
        sort: str = "",
        top: int = 0,
        show: tuple[str, ...] = (),
        hide: tuple[str, ...] = (),
        count: str = "",
        words: str = "",
        table: str = "",
        needs: tuple[str, ...] = (),
        staff_only: bool = False,
        also: tuple[str, ...] = (),
    ) -> Entry:
        if not _KEY.match(key) or key in ENTRIES:
            raise ValueError(f"Specific report {key!r} is declared twice, or isn't lower-case words joined with -")
        if len(title) > TITLE_MOST:
            raise ValueError(f"The name of {key!r} is over {TITLE_MOST} letters")
        if len(label) > LABEL_MOST or len(self.entries) == FAMILY_MOST or any(e.label == label for e in self.entries):
            raise ValueError(f"The button of {key!r} is too long, there already, or one too many for {self.title}")
        if "" in ([flags] if isinstance(flags := only.get(views.FLAG, ()), str) else flags):
            raise ValueError(f"Specific report {key!r} looks for rows without a flag, which is flag: none")
        table = table or self.table
        asked: list[tuple[str, str]] = []
        for name, wanted in (("f", only), ("x", but), ("age", age), ("min", least), ("max", most), ("has", has)):
            for column, values in wanted.items():
                asked += [
                    (name, f"{table}/{column}:{v}") for v in (values if isinstance(values, (list, tuple)) else [values])
                ]
        asked += [("show", f"{table}/{c}") for c in show] + [("hide", f"{table}/{c}") for c in hide]
        if sort:
            asked.append(("sort", f"{table}/{sort.removeprefix('-')}:{'desc' if sort[0] == '-' else 'asc'}"))
        if top:
            asked.append(("top", f"{table}:{top}"))
        if count:
            asked.append(("count", f"{table}:{count}"))
        view = views.View.parse(asked)
        if len(view.params()) != len(asked):  # a value the view doesn't take is left out of it, and that's more rows
            raise ValueError(f"Specific report {key!r} asks for something a view can't: {asked}")
        needs = tuple(dict.fromkeys((*self.needs, *needs)))
        if not set(needs) <= permissions.BY_KEY.keys():
            raise ValueError(f"Specific report {key!r} needs a permission there isn't: {needs}")
        listed = tuple(dict.fromkeys((*self.also, *also)))
        if not set(listed) <= TOPICS.keys() - {self.topic.key}:
            raise ValueError(f"Specific report {key!r} is also under a topic there isn't, or its own: {listed}")
        entry = Entry(
            key,
            label,
            title,
            about,
            table,
            view.query(),
            self,
            words,
            needs,
            tuple(TOPICS[t] for t in listed),
            self.staff_only or staff_only,
        )
        ENTRIES[key] = entry
        self.entries.append(entry)
        return entry


@dataclass(eq=False)
class Topic:
    """Families under one heading on a category's page."""

    category: Category = field(repr=False)
    key: str
    title: str
    families: list[Family] = field(default_factory=list)

    def family(
        self,
        title: str,
        about: str,
        report: str,
        table: str,
        *,
        needs: tuple[str, ...] = (),
        staff_only: bool = False,
        also: tuple[str, ...] = (),
    ) -> Family:
        if any(f.title == title for t in self.category.topics for f in t.families):
            raise ValueError(f"{self.category.title} has {title!r} twice")
        self.families.append(Family(self, title, about, report, table, needs, staff_only, also))
        return self.families[-1]


@dataclass(eq=False)
class Category:
    """A place people look for a report. ``categories.py`` has them all."""

    key: str
    title: str
    about: str
    icon: str
    topics: list[Topic] = field(default_factory=list)

    def topic(self, key: str, title: str) -> Topic:
        if key in TOPICS or any(t.title == title for t in self.topics):
            raise ValueError(f"The topic {key!r} is there already, or {self.title} has another called {title!r}")
        if len(title) > TOPIC_MOST or len(self.topics) == TOPICS_MOST:
            raise ValueError(f"The topic {title!r} has too long a name, or is one too many for {self.title}")
        TOPICS[key] = Topic(self, key, title)
        self.topics.append(TOPICS[key])
        return TOPICS[key]

    @property
    def families(self) -> list[Family]:
        return [f for t in self.topics for f in t.families]
