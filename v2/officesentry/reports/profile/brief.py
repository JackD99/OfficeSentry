"""One person's page as a short document, for the PDF: what needs attention and what to do about it first, then
everything else in as little room as it takes.

It reads the finished ``Profile``, so a new part of the page is in it without a line here. Nothing goes missing
quietly: a table that's cut or whose repeats are joined says how many rows there were (``Section.cut``), and
``Brief.shortened`` lists them all. The spreadsheet (``Profile.as_report``) has every row.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field, replace

from ...severity import SEVERITY_RANK
from ...text import plural
from ..data_reports import Many, Section
from .base import FINDINGS_CLOSED, Attention, Part, Profile

ROWS = 8  # of a table, before it says how many more there are
EVENTS = 8  # of the timeline
NAMED = 3  # of a list in one cell
NARROW = 4  # columns, for a table that fits beside another
IN_THE_HEADING = ("Name", "Sign-in name")
ADMIN_CHANGES = "Admin changes in "  # how that table's title starts (``sign_ins.py``)


@dataclass
class Block:
    """One part of the page, small enough to sit beside another."""

    title: str
    summary: str = ""
    tone: str | None = None
    facts: list[tuple[str, object]] = field(default_factory=list)
    tables: list[Section] = field(default_factory=list)
    note: str = ""  # what isn't known


@dataclass
class Brief:
    attention: list[Attention]
    lately: Section | None  # the timeline
    blocks: list[Block]
    wide: list[Section]  # tables that need the page's width
    nothing: list[tuple[str, str]]  # parts with nothing in them: title, and what was found instead
    unchecked: list[tuple[str, str]]  # and the ones that couldn't be read or opened: title and why
    shortened: list[str]  # "Timeline (12 of 50 rows)"


def _few(value):
    """A long list in a cell as its first names and how many more."""
    if isinstance(value, Many) and len(value.parts) > NAMED + 1:
        return f"{', '.join(value.parts[:NAMED])} and {len(value.parts) - NAMED} more"
    return value


def _rank(flag: str | None) -> int:
    return SEVERITY_RANK.get(flag, len(SEVERITY_RANK))


def _worst(flags) -> str | None:
    return min(flags, key=_rank)


def _table(source: Section, columns: list[str], rows: list[tuple[list, str | None]], cut: str = "") -> Section:
    """``source`` with other rows, keeping what it says about itself. Joined lists are shortened here."""
    return replace(
        source,
        columns=columns,
        rows=[[_few(v) for v in row] for row, _ in rows],
        flags=[flag for _, flag in rows],
        uncut=source,
        cut=cut,
    )


def _capped(source: Section, limit: int = ROWS) -> Section:
    """The worst ``limit`` rows of a table, in the order it has them."""
    rows = list(zip(source.rows, source.flags, strict=True))
    if len(rows) <= limit:
        return _table(source, source.columns, rows)
    worst = sorted(sorted(range(len(rows)), key=lambda i: _rank(rows[i][1]))[:limit])
    which = "the ones to review first" if any(source.flags) else "the first ones"
    return _table(source, source.columns, [rows[i] for i in worst], f"{limit} of {len(rows):,} shown, {which}.")


def _joined(source: Section, key: Callable[[dict], tuple]) -> list[tuple[list[dict], str | None]]:
    """A table's rows as groups that say the same thing (``key``), each group's rows in order, with its worst flag."""
    groups: dict[tuple, list[tuple[dict, str | None]]] = {}
    for row, flag in zip(source.rows, source.flags, strict=True):
        cells = dict(zip(source.columns, row, strict=True))
        groups.setdefault(key(cells), []).append((cells, flag))
    return [([c for c, _ in group], _worst(f for _, f in group)) for group in groups.values()]


def _names(rows: list[dict], column: str) -> Many:
    return Many(dict.fromkeys(str(r[column]) for r in rows if r[column]))


def _admin_changes(source: Section) -> Section:
    """One line for each kind of change and who made it: an app set up in one go is dozens of the same."""
    groups = _joined(source, lambda c: (c["Change"], str(c["By"]).lower()))
    groups.sort(key=lambda g: _rank(g[1]))  # newest first already
    rows = [
        (
            [rows[0]["Change"], rows[0]["By"], len(rows), rows[0]["When (UTC)"], _names(rows, "Target")]
            + [_names(rows, "Detail")],
            flag,
        )
        for rows, flag in groups
    ]
    total, kept = len(source.rows), rows[:ROWS]
    shown = sum(row[2] for row, _ in kept)
    cut = ""
    if shown < total:
        cut = f"{total:,} changes in all. These are {shown:,} of them, with the same change by the same person joined."
    elif len(kept) < total:
        cut = f"All {total:,} changes, with the same change by the same person joined."
    return _table(source, ["Change", "By", "Times", "Latest (UTC)", "To", "Detail"], kept, cut)


def _timeline(source: Section) -> Section:
    """What's worth a look, newest first, with repeats joined. Without anything flagged, the newest events."""
    events = _joined(source, lambda c: (c["Area"], c["What happened"]))
    flagged = [e for e in events if e[1] and _rank(e[1]) <= SEVERITY_RANK["medium"]]
    chosen = flagged or events
    place = {id(rows[-1]): n for n, (rows, _) in enumerate(events)}
    last = {tuple(row): n for n, row in enumerate(source.rows)}  # the table is oldest first
    chosen.sort(key=lambda e: -last.get(tuple(e[0][-1].values()), place[id(e[0][-1])]))
    found = len(chosen)
    if len(chosen) > EVENTS:  # the worst are never pushed out by newer, milder ones
        worst = {id(e) for e in sorted(chosen, key=lambda e: _rank(e[1]))[:EVENTS]}
        chosen = [e for e in chosen if id(e) in worst]
    rows = [
        (
            [
                rows[-1]["When"],
                rows[0]["Area"],
                rows[0]["What happened"] + (f" ({len(rows)} times, this is the latest)" if len(rows) > 1 else ""),
            ],
            flag,
        )
        for rows, flag in chosen
    ]
    total, shown = len(source.rows), sum(len(rows) for rows, _ in chosen)
    cut = ""
    if shown < total or len(rows) < total:
        if flagged and found > len(chosen):
            which = f"the {len(chosen)} to look at first, of {found:,} worth a look"
        else:
            which = "the ones worth a look" if flagged else "the newest"
        cut = f"{plural(total, 'event')} in all. {'These are' if len(chosen) > 1 else 'This is'} {which}, newest first."
    return _table(source, source.columns, rows, cut)


def _short(table: Section) -> Section:
    if table.title.startswith(ADMIN_CHANGES) and {"Change", "By", "Target", "Detail"} <= set(table.columns):
        return _admin_changes(table)
    if table.title == "Timeline":
        return _timeline(table)
    return _capped(table)


def _facts(part: Part) -> list[tuple[str, object]]:
    """What's on the page as label and value, without the links to other pages, which paper can't open, or what the
    part's heading says already."""
    return [(label, _few(value)) for label, value in part.facts if label != "More" and value != part.summary]


def brief(profile: Profile) -> Brief:
    account = [(label, value) for label, value in profile.account if label not in IN_THE_HEADING]
    blocks, wide, nothing, unchecked, lately = [Block("Account", facts=account)], [], [], [], None
    for part in profile.parts:
        if part.unavailable:
            unchecked.append((part.title, part.unavailable))
            continue
        # A part that comes from a report says in its note what isn't known, so a copy has it too (``as_report``).
        note = part.note if part.reports else ""
        tables = [_short(t) for t in part.tables if t.rows]
        if not part.facts and not tables:
            said = " ".join(s for s in (f"{part.summary}." if part.summary else "", part.empty, note) if s)
            nothing.append((part.title, said))
            continue
        if part.key == "timeline" and tables:
            lately = tables[0]
            continue
        beside = [t for t in tables if len(t.columns) <= NARROW]
        wide += [t for t in tables if len(t.columns) > NARROW]
        if part.facts or beside or note:
            blocks.append(Block(part.title, part.summary, part.tone, _facts(part), beside, note))
    if profile.findings is None:
        unchecked.append(("Open findings", FINDINGS_CLOSED))
    elif profile.findings:
        found = Section("Open findings", ["Check", "Detail", "First seen"])
        for f in profile.findings:
            found.add([f["title"], f["detail"], (f["first_seen"] or "")[:10]], f["severity"])
        blocks.append(Block("Open findings", str(len(profile.findings)), None, tables=[_capped(found)]))
    if profile.history_unavailable:
        unchecked.append(("History", profile.history_unavailable))
    elif profile.history:
        seen = Section("History", ["Seen", "Area", "Change"])
        for e in profile.history:
            seen.add([e.dates, e.area, e.text])
        blocks.append(Block("What changed on the account", plural(len(profile.history), "change"), None, tables=[]))
        blocks[-1].tables = [_capped(seen)]
    else:
        nothing.append(("History", "No changes recorded yet."))
    if profile.left_out:
        unchecked.append(("Reports", profile.left_out))
    tables = [*([lately] if lately else []), *(t for b in blocks for t in b.tables), *wide]
    shortened = [f"{t.title} ({len(t.uncut.rows):,} rows)" for t in tables if t.cut and t.uncut]
    return Brief(profile.attention, lately, blocks, wide, nothing, unchecked, shortened)
