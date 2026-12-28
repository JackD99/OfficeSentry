"""The row of choices above a report's rows (data_report.html): its tables, and the figures that count some of a
table's rows, as one row of filters with how many each opens.

A figure used to be a tile that repeated what a link and a heading below it said. Here each number is said once, on
what it opens: "Not protected 13" is the table, "No MFA at all 1" the same table filtered. A figure that isn't a count
of rows ("74.6%") is a fact beside them, and every figure with what it counts is still listed under the rows.
One table shows at a time (static/strip.js). Without script, and on paper, they all do.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import urlsplit

from ..reports import views


@dataclass(frozen=True)
class Choice:
    label: str
    n: str  # how many rows, as the figure says it; "" for a part that couldn't be read
    href: str
    on: bool = False
    loads: bool = (
        False  # the link changes the rows, so the page is asked for again (data-view); else it only shows a table
    )
    tone: str = ""  # bad or warn, for a figure somebody should act on
    about: str = ""


@dataclass(frozen=True)
class Fact:
    """A figure that isn't a count of rows."""

    item: object
    href: str
    part: str = ""


@dataclass
class Table:
    """A table in the order the page shows them, with its choices."""

    tv: object
    number: int  # its place in its own report, which its CSV download asks for
    choices: list[Choice] = field(default_factory=list)


@dataclass
class Strip:
    tables: list[Table]
    facts: list[Fact]
    first: str  # the table that shows until another is chosen

    def choices(self, slug: str) -> list[Choice]:
        """Every choice, as they are while ``slug`` shows. "On" is one choice: the table's own, or the figure whose
        filter it has."""
        out = []
        for table in self.tables:
            here = table.tv.slug == slug
            filtered = any(c.on for c in table.choices[1:])
            for at, choice in enumerate(table.choices):
                on = here and (choice.on if at else not filtered)
                out.append(Choice(choice.label, choice.n, choice.href, on, choice.loads, choice.tone, choice.about))
        return out


def _count(value) -> int | None:
    """The number a figure is, when it's a whole number and nothing else ("1,204"), so it can count rows."""
    text = str(value).replace(",", "")
    return int(text) if text.isdigit() else None


def _is_whole(value, total: int) -> bool:
    """Whether a figure is a table's rows out of something larger ("41 of 54")."""
    first, of, _ = str(value).partition(" of ")
    return bool(of) and _count(first) == total


def _narrowing(view: views.View, table: str) -> tuple:
    """What a view leaves of one table's rows, to tell whether two leave the same."""
    kept = [{k: v for k, v in part.items() if k[0] == table} for part in (view.filters, view.ages, view.excluded)]
    return (*kept, {k: v for k, v in view.limits.items() if k[0] == table}, view.tops.get(table))


def _nothing(narrowing: tuple) -> bool:
    return not any(narrowing)


def _order(table: Table) -> int:
    """What's all to be looked at, then the rest, then the settings behind it, then what's empty. Otherwise as the
    report has them."""
    section = table.tv.section
    if not table.tv.total:
        return 2
    if section.review and section.flags and all(f in views.REVIEW for f in section.flags):
        return -1
    columns = section.columns
    return 1 if columns and str(columns[0]) in ("Setting", "Policy setting") else 0


def build(report, tables, links: dict, view: views.View) -> Strip:
    """``tables``: the page's TableViews; ``links``: ``views.headline_links``; ``view``: what it's filtered to."""
    numbers: dict[str, int] = {}
    found = []
    for tv in tables:
        part = tv.section.part
        numbers[part] = numbers.get(part, 0) + 1
        found.append(Table(tv, numbers[part]))
    parts = [("", report, links), *((p.key, p, links[p.key]) for p in report.joined if not p.unavailable)]
    places = [key for key, _, _ in parts]
    found = [t for t in found if t.tv.section.part in places]
    found.sort(key=lambda t: (places.index(t.tv.section.part), _order(t)))
    by_slug = {t.tv.slug: t for t in found}
    for table in found:
        tv = table.tv
        filtered = not _nothing(_narrowing(view, tv.slug))
        place = f"#{views.anchor(tv.slug)}"
        table.choices.append(
            Choice(tv.section.title, f"{tv.total:,}", tv.clear_href if filtered else place, loads=filtered)
        )

    facts = []
    for key, part, hrefs in parts:
        figures = [
            *zip(part.tiles, hrefs["tiles"], strict=True),
            *zip(part.highlights, hrefs["highlights"], strict=True),
        ]
        for item, href in figures:
            address = urlsplit(href)
            table = by_slug.get(address.fragment.removeprefix("t-"))
            n = _count(item.value)
            if (
                table
                and _is_whole(item.value, table.tv.total)
                and _nothing(_narrowing(views.View.parse(address.query), table.tv.slug))
            ):
                continue  # "41 of 54", above a table of 41
            if table is None or n is None or (item.rows and item.rows.by):
                facts.append(Fact(item, href, key))
                continue
            narrowed = _narrowing(views.View.parse(address.query), table.tv.slug)
            if _nothing(narrowed):
                if n != table.tv.total:
                    facts.append(Fact(item, href, key))
                continue  # the table's own choice already says it
            on = narrowed == _narrowing(view, table.tv.slug)
            tone = {"high": "bad", "critical": "bad"}.get(item.tone, item.tone) if n else ""
            table.choices.append(
                Choice(item.label, f"{n:,}", href, on, True, tone if tone in ("bad", "warn") else "", item.foot)
            )
    asked = [t for t in found if not _nothing(_narrowing(view, t.tv.slug))]
    first = (asked or [t for t in found if t.tv.total] or found or [None])[0]
    return Strip(found, facts, first.tv.slug if first else "")
