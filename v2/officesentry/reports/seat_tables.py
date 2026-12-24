"""Seats to bill as tables: a client's month on its page and in the files made from it, and every client's month.

Not a ``@report``: a declared report joins the client portal, scheduled emails, the API and AI assistants, and this is
the MSP's own. The one client's file has counts, names and reasons and never what was agreed, so an MSP can send it to
the client it's about; what someone on the team wrote about an account stays out of it too (``private``). The file of
every client has the agreed numbers and prices, and is the team's.
"""

from __future__ import annotations

from datetime import UTC, datetime

from .. import devices, seats
from ..formatting import day
from ..seat_records import Figure, Names, Row
from ..text import plural
from .data_reports import DataReport, PageLink, Section, Tile, UserLink, user_path
from .tables import Table

KEY = "seats-to-bill"
TITLE = "Seats to bill"
DETAIL = {seats.PEOPLE: "Sign-in name", seats.COMPUTERS: "System", seats.MAILBOXES: "Address"}
SEEN = {seats.PEOPLE: "Account made", seats.COMPUTERS: "Last seen", seats.MAILBOXES: "Made"}
NOT_KNOWN = "Not known"
# What a client's file says about a move that was kept without words for a client
MOVED = {"Added": "Wasn't counted the month before", "No longer counted": "Was counted the month before"}


def title(line: str, counted: bool) -> str:
    return f"{seats.TITLES[line]} {'counted' if counted else 'left out'}"


def client_report(
    tenant, month: str, figures: dict[str, Figure], names: Names | None, rules: dict[str, str], *, private: bool
) -> DataReport:
    """One client's month: a tile for each line, what moved since the month before, then who counts and who doesn't."""
    out = DataReport(
        KEY,
        TITLE,
        f"Who and what is counted for {seats.month_words(month)}, what's left out, and why.",
        dict(tenant),
        datetime.now(UTC),
    )
    for line, f in figures.items():
        known = f.count is not None
        foot = f"As of {day(f.as_of)}" if known else f.problem
        out.tiles.append(Tile(seats.TITLES[line], f.count if known else NOT_KNOWN, foot, None if known else "warn"))
        if not known:
            out.notes.append(f"{seats.TITLES[line]}: not known. {f.problem}")
    out.notes += [f"{seats.TITLES[line]}: {text}" for line, text in rules.items()]
    if names is None:
        out.unavailable = "The names in this month are no longer kept, only its figures."
        return out
    if moved := _moved(tenant["id"], month, names, private):
        out.sections.append(moved)
    for line, items in names.items.items():
        for counted in (True, False):
            some = [i for i in items if i.counted is counted]
            if some or counted:
                out.sections.append(_section(tenant["id"], line, some, counted, private))
    return out


def _name(tenant_id: int, line: str, item: seats.Item):
    """A counted person's or computer's name, which opens their page."""
    if line == seats.PEOPLE:
        return UserLink(item.name, user_path(tenant_id, item.key))
    if line == seats.COMPUTERS:  # its key is one of its IDs, marked with whose it is when that isn't its device ID
        return PageLink(item.name, devices.page_path(tenant_id, item.key.split(":", 1)[-1]))
    return item.name


def _moved(tenant_id: int, month: str, names: Names, private: bool) -> Section | None:
    before = seats.month_words(seats.shift(month, -1))
    out = Section(
        f"Changed since {before}",
        ["Name", "Change", "Counts as", "Why"],
        filter_columns=("Change", "Counts as"),
    )
    for line in seats.LINES:
        for label, moves in (("Added", names.added.get(line, [])), ("No longer counted", names.gone.get(line, []))):
            for m in moves:
                said = m.why if private else m.for_client or MOVED[label]
                out.add([_name(tenant_id, line, m.item), label, seats.ONE[line].capitalize(), said])
    return out if out.rows else None


def _section(tenant_id: int, line: str, items: list[seats.Item], counted: bool, private: bool) -> Section:
    columns = [seats.ONE[line].capitalize(), DETAIL[line], "Why", SEEN[line]]
    if not counted:
        columns.insert(2, "Reason")
    out = Section(
        title(line, counted),
        columns,
        empty=f"No {seats.noun(line, 2)} are counted.",
        group="" if counted else "Reason",
        filter_columns=() if counted else ("Reason",),
        review=False,
    )
    order = {reason: n for n, reason in enumerate(seats.REASONS)}
    for i in items if counted else sorted(items, key=lambda i: order.get(i.reason, len(order))):
        row = [_name(tenant_id, line, i), i.detail, seats.why(i, private), i.seen]
        if not counted:
            row.insert(2, seats.REASONS[i.reason][0])
        out.add(row, key=f"{line}|{i.key}")
    return out


def client_table(report: DataReport, figures: dict[str, Figure], names: Names | None) -> Table:
    """A client's month as one CSV table: everyone and everything, counted or not. A line that isn't known says so in
    a row of its own, so nobody adds the file up without seeing it."""
    out = Table(TITLE, ["Counts as", "Name", "Sign-in name, system or address", "Counted", "Reason", "Why"])
    for line, f in figures.items():
        one = seats.ONE[line].capitalize()
        if f.count is None:
            out.rows.append([one, "", "", NOT_KNOWN, "", f.problem])
        elif names is None:
            out.rows.append([one, "", "", f.count, "", report.unavailable])
        for i in names.items.get(line, []) if names else []:
            out.rows.append([one, i.name, i.detail, i.counted, seats.REASONS[i.reason][0], seats.why(i, False)])
    return out


def lines_in(rows: list[Row]) -> list[str]:
    """The lines any of these clients is charged for."""
    return [line for line in seats.LINES if any(line in r.figures for r in rows)]


def across(rows: list[Row], month: str, currency: str) -> Table:
    """Every client's month beside what was agreed. For the team."""
    lines = lines_in(rows)
    columns = ["Client", "Month"]
    for line in lines:
        t = seats.TITLES[line]
        columns += [t, f"{t} agreed", f"{t} over agreed", f"{t} price a month", f"{t} added", f"{t} no longer counted"]
    columns += ["Comes to a month", "Currency", "Recorded", "Not known because"]
    out = Table(f"{TITLE} {seats.month_words(month)}", columns)
    for r in rows:
        row = [r.tenant["name"], month]
        said = []
        for line in lines:
            f = r.figures.get(line)
            if f is None:
                row += ["Still being counted" if r.late else "Not charged for", "", "", "", "", ""]
                continue
            if f.count is None:
                said.append(f"{seats.TITLES[line]}: {f.problem}")
            row += [NOT_KNOWN if f.count is None else f.count, f.agreed, f.difference, f.price, f.added, f.gone]
        total = comes_to(r)
        done = f"{day(r.recorded.at)} by {r.recorded.by}, version {r.recorded.version}" if r.recorded else "No"
        row += [
            total,
            r.recorded.currency if r.recorded else currency,
            done,
            " ".join(said),
        ]
        out.rows.append(row)
    return out


def comes_to(r: Row) -> float | None:
    """What a client's lines come to a month at the agreed prices; None when one with a price isn't known, or none has
    a price."""
    priced = [f for f in r.figures.values() if f.price_minor is not None]
    return sum(f.total for f in priced) if priced and all(f.count is not None for f in priced) else None


def lead(rows: list[Row]) -> tuple[str, str]:
    """The answer in a sentence, and its tone: who has more than was agreed, then what isn't known."""
    over = [r for r in rows if any((f.difference or 0) > 0 for f in r.figures.values())]
    unknown = [r for r in rows if r.unknown]
    compared = [r for r in rows if any(f.difference is not None for f in r.figures.values())]
    if over:
        text = f"{plural(len(over), 'client')} {'has' if len(over) == 1 else 'have'} more than was agreed."
    elif compared:
        text = "No client has more than was agreed."
    else:
        text = "Nothing to compare with yet: no agreed numbers have been entered."
    if unknown:
        text += f" {plural(len(unknown), 'client')} can't be counted in full."
    return text, "warn" if over or unknown else "ok" if compared else ""


def client_lead(figures: dict[str, Figure]) -> tuple[str, str]:
    """The same answer for one client: what isn't known, then what differs from what was agreed."""
    unknown = [f for f in figures.values() if f.count is None]
    over = [f"{f.difference:,} more {seats.noun(f.line, f.difference)}" for f in _differing(figures, 1)]
    under = [f"{-f.difference:,} fewer {seats.noun(f.line, -f.difference)}" for f in _differing(figures, -1)]
    known = [f"{f.count:,} {seats.noun(f.line, f.count)}" for f in figures.values() if f.count is not None]
    compared = [f for f in figures.values() if f.difference is not None]
    said = []
    if unknown:
        said.append(f"The number of {seats.listed([seats.noun(f.line, 2) for f in unknown])} isn't known.")
    if over or under:
        said.append(f"{seats.listed(over + under)} than agreed.")
    elif compared:
        said.append(f"{seats.listed([f'{f.count:,} {seats.noun(f.line, f.count)}' for f in compared])}, as agreed.")
    elif known:
        said.append(f"{seats.listed(known)}.")
    return " ".join(said), "warn" if unknown or over else "ok" if compared and not under else ""


def _differing(figures: dict[str, Figure], sign: int) -> list[Figure]:
    return [f for f in figures.values() if (f.difference or 0) * sign > 0]
