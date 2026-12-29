"""The Detailed PDF's contents: the answer on one page, then one job at a time, for whoever does the work.

``of`` makes them from a report and its paper (``papers``). Without one, or for a table its paper doesn't name, the
report's own tables are drawn across the page as they are. Every figure is the report's own, and rows that aren't
printed are counted, with the spreadsheet named as the place that has them.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from markupsafe import Markup

from ..checks.base import SEVERITY_RANK
from ..countries import named as country
from ..text import plural
from . import unsure
from .cells import display, in_print, parse_date
from .data_reports import DataReport, Many, Section
from .owner import trying
from .paper_links import SITE_PAGES, Links
from .papers import PAPERS
from .papers.model import COLOURS, SEVERITIES, Answer, Bit, Block, Paper, Read, Where, amount, blank
from .views import shares

JOB_ROWS, OTHER_ROWS = 160, 60  # printed of one table
SPARE = 6  # so 62 rows aren't cut to 60
FEW = 9  # rows kept together on a page
SLIM = 3  # rows: a job this small has a thin heading, so the heading is never larger than the work
COLUMNS = 9  # what fits across a landscape page
NAMES = 6  # of a list in one cell
SHADES = 5  # strengths of a colour behind a figure
HEADED = {"Can": "Access", "All": "In all"}  # a column whose name says little over figures by themselves
COUNTRY = ("Country", "Countries", "From", "Location", "Locations", "Usage location")
PLACES = ("Location", "Library")  # "Marketing / Documents": a site, then a place in it
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
SLOT = re.compile(r"\{([^}:>]+)(?::(name|folder)|>([^}]+))?\}")  # {File:name}, or {App>App ID}: the second's link
WORST = {k: colour for k, _, colour in SEVERITIES}
SAID = {k: said for k, said, _ in SEVERITIES}


@dataclass(frozen=True)
class Piece:
    text: str
    href: str = ""

    def __post_init__(self):
        object.__setattr__(self, "text", in_print(self.text))


@dataclass
class Row:
    flag: str
    name: list[Piece] = field(default_factory=list)
    under: list[Piece] = field(default_factory=list)
    when: str = ""
    figure: str = ""
    share: float = 0.0
    cells: list[list[Piece]] = field(default_factory=list)


@dataclass
class Group:
    name: list[Piece]
    note: str
    opens: list[Piece]
    rows: list[Row]
    more: int = 0
    same: list[tuple[str, str]] = field(default_factory=list)  # what every row in it says, said once
    do: str = ""  # under its heading: what to do, why, and what was found
    why: str = ""
    say: str = ""
    key: str = ""  # for a link to it


@dataclass
class Sheet:
    """One table, as it's printed."""

    key: str  # its place in the PDF, for the links to it
    table: str  # its title in the report
    title: str
    short: str
    how: list[Piece]
    total: int
    colour: str
    job: bool
    worth: str = ""
    groups: list[Group] = field(default_factory=list)
    columns: list[str] = field(default_factory=list)
    numeric: set[int] = field(default_factory=set)
    widths: tuple[int, ...] = ()
    same: list[tuple[str, str]] = field(default_factory=list)  # columns that say one thing on every row
    figure_named: str = ""
    when_named: str = ""
    bars: bool = False
    room: str = ""  # "small" is kept on one page
    whole: bool = True
    count: str = ""  # "7 accounts", for a card with no figure

    @property
    def printed(self) -> int:
        return sum(len(g.rows) for g in self.groups)


@dataclass
class Shaded:
    value: str
    href: str = ""
    back: str = ""


@dataclass
class Grid:
    title: str
    heads: list[str]
    rows: list[tuple[Piece, list[Shaded]]]
    more: int = 0


@dataclass
class Part:
    title: str
    about: str
    unavailable: str
    notes: list[str]
    figures: list
    sheets: list[Sheet]
    chart: str = ""


@dataclass
class Detailed:
    answer: Answer | None = None
    figures: list = field(default_factory=list)
    grid: Grid | None = None
    jobs: list[Sheet] = field(default_factory=list)
    sheets: list[Sheet] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    clear: list[tuple[str, str]] = field(default_factory=list)  # tables with nothing in them, and what that means
    unknown: list[tuple[str, str]] = field(default_factory=list)  # and those nobody could look at, and why
    beside: list[tuple[str, int]] = field(default_factory=list)  # tables only the spreadsheet has
    before: list[Piece] = field(default_factory=list)
    chart: bool = True

    @property
    def pages(self) -> list[Sheet]:
        return [*self.jobs, *self.others]

    @property
    def others(self) -> list[Sheet]:
        return [*self.sheets, *(s for p in self.parts for s in p.sheets)]

    @property
    def nav(self) -> list[tuple[str, str]]:
        """The links at the top of every page, as many as fit in a line or two; the first page has them all."""
        out, long = [], 0
        for s in self.pages:
            long += len(s.short) + 5
            if long > 150:
                break
            out.append((s.key, s.short))
        return out

    def one_line(self, words: str) -> list[tuple[str, str]]:
        """``nav``, as much of it as fits in one line with ``words`` at the end of it."""
        out, room = [], 158 - len(words)
        for key, short in self.nav:
            room -= len(short) + 4
            if room < 0:
                break
            out.append((key, short))
        return out

    @property
    def cards(self) -> list[Sheet]:
        """The jobs, as cards on the first page. One job isn't: its own heading is just below, in the same words."""
        return self.jobs if len(self.jobs) > 1 else []

    @property
    def linked(self) -> bool:
        return any(p.href for s in self.pages for g in s.groups for r in g.rows for p in (*r.name, *sum(r.cells, [])))

    @property
    def cut(self) -> bool:
        """Whether anything here is only whole in the spreadsheet."""
        return bool(self.beside) or any(not s.whole for s in self.pages)


def pieces(words: str, links: Links) -> list[Piece]:
    """Words with "[links](to somewhere)" in them."""
    out, at = [], 0
    for found in LINK.finditer(words):
        out += [Piece(words[at : found.start()]), Piece(found[1], links.place(found[2]))]
        at = found.end()
    return [p for p in (*out, Piece(words[at:])) if p.text]


def _half(said: str, which: str) -> str:
    head, slash, tail = said.rpartition("/")
    return tail if which == "name" else head if slash else ""


def _places(value) -> str:
    """ "Ireland, United States" for "IE, US", or "" when they aren't all codes of countries."""
    codes = [str(c).strip() for c in (value.parts if isinstance(value, Many) else str(value).split(","))]
    names = [country(c).removeprefix("the ") if len(c) == 2 else "" for c in codes]
    return ", ".join(names) if names and all(names) else ""


def _cell(value, column: str, links: Links, half: str = "", kind: str = "") -> list[Piece]:
    if blank(value):
        return []
    if column in COUNTRY and (said := _places(value)):
        return [Piece(said)]
    if column == "Place" and isinstance(value, str) and (said := _places(value.rpartition(", ")[2])):
        return [Piece(", ".join(x for x in (value.rpartition(", ")[0], said) if x))]
    if isinstance(value, Many) and len(value.parts) > 1:
        shown = value.parts if len(value.parts) <= NAMES + 1 else value.parts[:NAMES]
        out = []
        for i, said in enumerate(shown):
            out += [Piece(", ")] if i else []
            out.append(Piece(display(said), links.cell(said, column)))
        if rest := len(value.parts) - len(shown):
            out.append(Piece(f" and {rest:,} more"))
        return out
    href, said = links.cell(value, column) or links.of_kind(value, kind), display(value)
    if half:
        said = _half(said, half)
        href = href.rsplit("/", 1)[0] if half == "folder" and href.count("/") > 4 else href
        if not said:
            return []
    return [Piece(said, href)]


def _kind(row: dict) -> str:
    return str(row.get("Kind") or "")


def _line(part: str, row: dict, links: Links) -> list[Piece]:
    """One part of the small line under a name: a column, or words with columns in them."""
    slots = SLOT.findall(part)
    if not slots:
        return _cell(row.get(part), part, links, kind=_kind(row))
    if any(column not in row for column, _, _ in slots):
        return []
    out, at = [], 0
    for found in SLOT.finditer(part):
        said = _cell(row[found[1]], found[1], links, found[2] or "", _kind(row))
        if found[3] and (href := links.cell(row.get(found[3], ""), found[3])):
            said = [Piece("".join(p.text for p in said), href)]
        if not said:
            return []
        out += [Piece(part[at : found.start()]), *said]
        at = found.end()
    return [p for p in (*out, Piece(part[at:])) if p.text]


def _numeric(values: list) -> bool:
    said = [str(v) for v in values if not blank(v)]
    return bool(said) and all(amount(v) is not None for v in said)


def _which(value) -> tuple[str, str]:
    """What a cell says and where it goes: "Read it" on every row can open a different page on each."""
    return str(value or ""), getattr(value, "safe_href", None) or getattr(value, "page_href", None) or ""


def _useful(section: Section) -> tuple[list[str], list[tuple[str, str]]]:
    """The columns worth printing, and those that say one thing on every row, said once."""
    kept, same = [], []
    for at, name in enumerate(section.columns):
        values = [row[at] for row in section.rows]
        if name in section.optional or all(blank(v) for v in values):
            continue
        if at and len(values) > 3 and len({_which(v) for v in values}) == 1:
            same.append((name, display(values[0])))
        else:
            kept.append(name)
    return kept, same


def _place(value, column: str) -> str:
    return str(value).split(" / ")[0] if column in PLACES else display(value)


def _grouped(block: Block, rows: list[tuple[str, dict]], sites: dict) -> list[tuple[str, object, list]]:
    """Its rows under their headings, the one with most to do first: (heading, the cell it's from, rows)."""
    if block.ungrouped:
        return [("", None, rows)]
    if block.group:
        found: dict[str, list] = {}
        for flag, row in rows:
            found.setdefault(_place(row.get(block.group), block.group) or f"No {block.group.lower()}", []).append(
                (flag, row)
            )
        weigh = lambda name: sum(amount(r.get(block.figure)) or 0 for _, r in found[name])  # noqa: E731
        worst = lambda name: min(SEVERITY_RANK.get(f, 9) for f, _ in found[name])  # noqa: E731
        order = sorted(
            found, key=lambda n: (-weigh(n), worst(n), -len(found[n])) if block.figure else (worst(n), -len(found[n]))
        )
        return [(n, sites.get(n) or next(iter(found[n]))[1].get(block.group), found[n]) for n in order]
    if len({f for f, _ in rows if f}) + any(not f for f, _ in rows) < 2 or len(rows) < 5:
        return [("", None, rows)]
    out = [(SAID[k], None, [r for r in rows if r[0] == k]) for k in SAID]
    return [g for g in (*out, ("Nothing to fix", None, [r for r in rows if not r[0]])) if g[2]]


def _sites(report: DataReport) -> dict:
    """The report's cells that name a site and hold its address, for a group's heading."""
    out = {}
    for s in report.sections:
        for at, name in enumerate(s.columns):
            if name == "Site":
                out |= {str(r[at]): r[at] for r in s.rows if getattr(r[at], "safe_href", None)}
    return out


def _worst(flags: list) -> str:
    found = min((f for f in flags if f), key=lambda f: SEVERITY_RANK.get(f, 9), default="")
    return WORST.get(found, "")


def sheet(key: str, section: Section, block: Block, links: Links, report: DataReport, sites: dict) -> Sheet | None:
    flags = [*section.flags, *[None] * (len(section.rows) - len(section.flags))]
    rows = [(f or "", dict(zip(section.columns, r, strict=True))) for f, r in zip(flags, section.rows, strict=True)]
    if block.only:
        rows = [(f, r) for f, r in rows if block.only(r | {"flag": f or None})]
    if not rows:
        return None
    job = bool(block.do)
    total = len(rows) if block.only else section.matched or len((section.uncut or section).rows)
    title = block.do or block.title or section.title
    how = pieces(block.how or section.intro, links)
    colour = block.colour or _worst([f for f, _ in rows]) or "blue"
    made = Sheet(key, section.title, title, block.short or title, how, total, colour, job)
    made.worth, made.count = _worth(block, report) if job else "", plural(total, block.noun)
    kept, same = _useful(replace(section, rows=[[r[c] for c in section.columns] for _, r in rows]))
    if any(f for f, _ in rows):
        rows.sort(key=lambda x: SEVERITY_RANK.get(x[0], 9))
    groups = _grouped(block, rows, sites)
    wanted = [c for c in block.columns if c in kept] or kept
    lifted = [] if block.name or block.columns else _lifted(groups, wanted[1:], block.group)
    wanted = [c for c in wanted if c not in lifted and not (c == block.group and len(groups) > 1)]
    if not block.name and not block.columns and not block.every and len(wanted) <= 3:
        block = _plain_rows(block, wanted, [r for _, r in rows])
    if block.name:
        made.figure_named, made.when_named = HEADED.get(block.figure, block.figure), block.when
    else:
        made.columns = wanted if block.every else wanted[:COLUMNS]
        made.widths = block.widths if len(block.widths) == len(made.columns) else ()
        made.numeric = {n for n, c in enumerate(made.columns) if _numeric([r[c] for _, r in rows])}
    made.same = [x for x in same if not block.name or x[0] not in " ".join((block.name, *block.under))]
    made.same = [x for x in made.same if not block.columns or x[0] in block.columns] if not block.name else []
    most = block.most or (JOB_ROWS if job else OTHER_ROWS)
    counts = [len(g[2]) for g in groups]
    room = counts if sum(counts) <= most + SPARE else shares(counts, most) if block.group else _first(counts, most)
    if block.each:
        room = [n if n <= block.each + 2 else min(n, block.each) for n in room]
    largest = max((amount(r.get(block.figure)) or 0 for _, r in rows), default=0) if block.figure else 0
    made.bars = bool(largest) and len(rows) > 1 and not made.columns
    for (name, cell, mine), n in zip(groups, room, strict=True):
        if not n:
            continue
        known = _places(name) if block.group in COUNTRY else ""
        head = [Piece(known or name, links.cell(cell, block.group) if cell is not None else "")] if name else []
        opens = [Piece(words, links.beside(cell, kind)) for words, kind in block.opens if links.beside(cell, kind)]
        drawn = [_row(flag, row, block, made, links, largest) for flag, row in mine[:n]]
        said = [(c, display(mine[0][1][c])) for c in lifted if not blank(mine[0][1][c])]
        made.groups.append(
            Group(head, f"{len(mine):,}" if name and not block.facts else "", opens, drawn, len(mine) - n, said)
        )
    left_out = len(rows) - sum(len(g.rows) + g.more for g in made.groups) + total - len(rows)
    if left_out and made.groups:
        made.groups[-1].more += left_out
    made.whole = not any(g.more for g in made.groups) and not section.cut and set(made.columns) >= set(block.columns)
    printed = sum(len(g.rows) for g in made.groups)
    # A few rows can still be long: kept together, they'd leave the page before them half empty.
    letters = sum(len(p.text) for g in made.groups for r in g.rows for cell in r.cells for p in cell)
    made.room = ("small slim" if printed <= SLIM else "small") if printed <= FEW and letters < 1200 else ""
    made.room += " facts" if block.facts else ""
    return made


def _lifted(groups: list, columns: list[str], group: str) -> list[str]:
    """The columns that say one thing in each group, so they're said once in its heading rather than on every row."""
    if len(groups) < 2 or sum(len(g[2]) for g in groups) < 8:
        return []
    one = lambda c, rows: len({_which(r.get(c)) for _, r in rows}) == 1  # noqa: E731
    return [c for c in columns if c != group and all(one(c, rows) for _, _, rows in groups)]


def _plain_rows(block: Block, kept: list[str], rows: list[dict]) -> Block:
    """A narrow table as rows: a number on the right, a date beside it, and words under the name."""
    figure = next((c for c in reversed(kept[1:]) if _numeric([r[c] for r in rows])), "")
    dated = lambda c: all(blank(r[c]) or parse_date(str(r[c])) or str(r[c]) == "Never" for r in rows)  # noqa: E731
    when = next((c for c in kept[1:] if c != figure and dated(c)), "")
    return replace(
        block, name=kept[0], under=tuple(c for c in kept[1:] if c not in (figure, when)), figure=figure, when=when
    )


def _first(counts: list[int], most: int) -> list[int]:
    """The most serious in full before any of the next."""
    out = []
    for n in counts:
        out.append(min(n, max(most - sum(out), 0)))
    return out


def _row(flag: str, row: dict, block: Block, made: Sheet, links: Links, largest: float) -> Row:
    if made.columns:
        # "None" is an answer in a column of its own, where a dash would say it isn't known.
        cells = [
            _cell(row.get(c), c, links, kind=_kind(row)) or [Piece("None")] * (str(row.get(c)) == "None")
            for c in made.columns
        ]
        return Row(flag, cells=cells)
    under: list[Piece] = []
    for part in block.under:
        if said := _line(part, row, links):
            under += [*([Piece(" · ")] if under else []), *said]
    if block.facts and under and str(row.get(block.name)) in COUNTRY and (said := _places(under[0].text)):
        under = [Piece(said)]
    if block.facts and not under:
        under = [Piece(display(row[block.under[0]]) or "–")]
    name = _line(block.name, row, links) or [Piece("No name")]
    value = row.get(block.figure)
    share = (amount(value) or 0) / largest if largest else 0.0
    when = display(row.get(block.when)) if block.when else ""
    return Row(flag, name, under, when, "" if blank(value) else in_print(display(value)), share)


def _worth(block: Block, report: DataReport) -> str:
    if callable(block.worth):
        return block.worth(report)
    return Read(report).said(block.worth) if block.worth else ""


def _grid(where: Where, report: DataReport, links: Links, made: Detailed) -> Grid | None:
    section = Read(report).section(where.table)
    if section is None or not section.rows or where.name not in section.columns:
        return None
    rows = [dict(zip(section.columns, r, strict=True)) for r in section.rows]
    to = {s.table: f"#{s.key}" for s in made.jobs}
    plain = [c for c in where.plain if c[0] in section.columns]
    shaded = [c for c in where.shaded if c[0] in section.columns]
    top = {c: max((amount(r[c]) or 0 for r in rows), default=0) for c, *_ in shaded}
    out = []
    for r in rows[: where.most]:
        cells = [Shaded(display(r[c]) or "–") for c, _ in plain]
        for c, _, colour, opens in shaded:
            n = amount(r[c]) or 0
            href = links.beside(r[where.name], opens) if opens in SITE_PAGES else to.get(opens, "")
            back = shade(colour, n / top[c]) if n and top[c] else ""
            cells.append(Shaded(display(r[c]) or "–", href if n else "", back))
        out.append((Piece(display(r[where.name]), links.cell(r[where.name], where.name)), cells))
    heads = [where.name, *(h for _, h in plain), *(h for _, h, *_ in shaded)]
    return Grid(where.title, heads, out, max(len(section.rows) - where.most, 0))


def shade(colour: str, share: float) -> str:
    """The class (``styles.css``) that puts a colour behind a figure, stronger for a larger share."""
    return f"h-{colour}-{1 + round(min(share, 1) * (SHADES - 1))}"


def strip(bits: list[Bit], high: float = 5.0) -> Markup:
    """The main figure as one bar, each part to scale."""
    whole, x, out = sum(b.amount for b in bits), 0.0, ""
    for b in bits:
        wide = b.amount / whole * 100 if whole else 0
        if b.colour != "free":
            out += f'<rect x="{x:.2f}" width="{wide:.2f}" height="{high}" fill="{COLOURS[b.colour][1]}"/>'
        x += wide
    return Markup(  # noqa: S704 - only numbers and our own colours
        f'<svg class="bar" viewBox="0 0 100 {high}" preserveAspectRatio="none" aria-hidden="true">'
        f'<rect width="100" height="{high}" fill="#e3e9ee"/>{out}</svg>'
    )


def bar(share: float, colour: str) -> Markup:
    return Markup(  # noqa: S704 - a number and our own colour
        '<svg class="bar" viewBox="0 0 100 4" preserveAspectRatio="none" aria-hidden="true">'
        f'<rect width="{max(share * 100, 0.8):.1f}" height="4" fill="{COLOURS[colour][1]}"/></svg>'
    )


def _flagged(report: DataReport) -> Answer | None:
    """For a report whose paper has no answer of its own: how many rows of its main table need attention, by how
    serious they are."""
    mine = [s for s in report.sections if s.review and not s.part and not s.matched]
    best = max(mine, key=lambda s: s.flagged, default=None)
    if best is None or not best.flagged or report.filtered or report.following:
        return None
    rows = best.uncut or best
    found = Counter(f for f in rows.flags if f)
    bits = [Bit(said, f"{found[k]:,}", found[k], colour) for k, said, colour in SEVERITIES if found[k]]
    if rest := len(rows.rows) - sum(found.values()):
        bits.append(Bit("Nothing to fix", f"{rest:,}", rest, "slate"))
    say = best.title if rows.flagged == len(rows.rows) else f"{best.title}: {plural(len(rows.rows), 'row')} in all"
    return Answer(f"{rows.flagged:,} to look at", f"{say}.", bits)


def _neither(section: Section, blocks: list[Block]) -> int:
    """How many of a table's rows none of its blocks are about."""
    flags = [*section.flags, *[None] * (len(section.rows) - len(section.flags))]
    rows = [dict(zip(section.columns, r, strict=True)) | {"flag": f} for r, f in zip(section.rows, flags, strict=True)]
    return sum(not any(b.only(r) for b in blocks) for r in rows)


def _tables(report: DataReport, paper: Paper, part: str, links: Links, start: int, made: Detailed) -> list[Sheet]:
    """The sheets of one report's own tables, its paper's first and in its paper's order."""
    left, out, sites = [s for s in report.sections if s.part == part], [], _sites(report)
    named = []
    for block in paper.blocks:
        if section := next((s for s in left if s.title == block.table), None):
            named.append((section, block))
    seen = {id(s) for s, _ in named}
    named += [(s, Block(s.title)) for s in left if id(s) not in seen]
    for section in {id(s): s for s, _ in named}.values():
        mine = [b for s, b in named if s is section]
        said = section.title in (*paper.beside, *paper.elsewhere)
        if not said and all(b.only for b in mine) and (rest := _neither(section, mine)):
            some = rest < len((section.uncut or section).rows)  # none of its rows is shown otherwise
            made.beside.append((f"{section.title}, the rest" if some else section.title, rest))
    for section, block in named:
        if section.title in paper.beside or (section.folded and not block.do):
            said = (section.title, section.matched or len((section.uncut or section).rows))
            if section.rows and said not in made.beside:
                made.beside.append(said)
        elif not section.rows:
            said = (section.title, section.empty)
            to = made.unknown if unsure.UNTOLD.search(section.empty) or section.unread else made.clear
            if said not in to:
                to.append(said)
        elif drawn := sheet(f"s{start + len(out)}", section, block, links, report, sites):
            out.append(drawn)
    return out


def of(report: DataReport, links: Links) -> Detailed:
    made, paper = Detailed(), PAPERS.get(report.key, Paper())
    if report.unavailable:
        return made
    sheets = _tables(report, paper, "", links, 1, made)
    made.jobs, made.sheets = [s for s in sheets if s.job], [s for s in sheets if not s.job]
    made.answer = trying(paper.answer, report) if paper.answer else None
    made.answer = made.answer or _flagged(report)
    made.grid = _grid(paper.where, report, links, made) if paper.where else None
    said = made.answer.said if made.answer else ()
    for f in (*report.tiles, *report.highlights):
        if f.label not in said and (paper.figures is None or f.label in paper.figures):
            made.figures.append(f)
    made.chart = paper.chart
    made.before = pieces(paper.before, links) if made.jobs else []
    for other in report.joined:
        part = Part(other.heading, other.description, other.unavailable or "", [], [], [])
        if not other.unavailable:
            mine, count = PAPERS.get(other.key, Paper()), len(made.pages) + 1
            part.sheets = _tables(report, mine, other.key, links, count, made)
            part.notes = [n for n in (other.notice, *other.notes, other.footnote) if n]
            part.figures, part.chart = [*other.tiles, *other.highlights], other.chart
        made.parts.append(part)
    return made
