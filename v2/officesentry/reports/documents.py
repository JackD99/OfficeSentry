"""Pages that aren't reports, as reports (``DataReport``), so their PDFs come in the same styles as every other: what
changed at a client or at all of them, a client's timeline, a comparison of clients, and what the team got done.

Each says what its page does and counts nothing itself. ``papers/documents.py`` has the words of their PDFs.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from ..checks import PROBLEM_NAMES
from ..text import plural
from . import said_once
from .data_reports import DataReport, Highlight, Section
from .everyone import Everyone
from .identity_reports import Money
from .month_changes import Summary, TenantChanges, said_fixed
from .object_page import ObjectPage
from .our_work import FIGURES, Moved, OurWork
from .profile import Profile, brief
from .rollups import SEVERITIES, Column, Rollup, RollupRow
from .since import Line
from .timeline import GROUP_TITLES, Timeline

UNKNOWN = "–"
SOURCE = "Something that changed and was put back in between doesn't show."


def _all(label: str, clients: int) -> dict:
    """The "client" a document about several is for. ``clients`` keeps its letter and its legal wording off."""
    return {"id": 0, "name": label, "tenant_ref": plural(clients, "client"), "clients": clients}


def _date(value: datetime) -> str:
    return f"{value.day} {value:%b %Y}"


def _figure(value, unit: str) -> str:
    return UNKNOWN if value is None else f"{value:,g}{unit}"


def _moved(delta, unit: str) -> str:
    return f"{delta:+g}{' pts' if unit == '%' else ''}" if delta else "No change"


def changes(tc: TenantChanges, title: str) -> DataReport:
    """One client's changes over a period (``month_changes``)."""
    known = tc.has_baseline or tc.total
    out = DataReport(
        "changes",
        title,
        f"What is different at {tc.tenant['name']} between {_date(tc.since)} and {_date(tc.until)}.",
        tc.tenant,
        tc.until,
        notes=list(tc.notes),
        footnote=SOURCE,
        facts={"changes": tc},
    )
    if not tc.collected:
        out.notice = "Nothing has been collected for this client yet. This fills in once it has been, on two days."
    elif not tc.has_baseline:
        out.notice = (
            f"There's no data from {_date(tc.since)}, so there's nothing to compare with yet. New and fixed findings "
            "still show."
        )
    foot = f"{len(tc.key_changes):,} that matter most" if known else f"No data from {_date(tc.since)}"
    out.highlights = [Highlight("Changes", tc.total if known else UNKNOWN, foot)]
    if tc.findings_shown:
        out.highlights += [
            Highlight("New findings", len(tc.new_findings) if tc.collected else UNKNOWN, "New, or come back"),
            Highlight("Fixed findings", len(tc.fixed_findings) if tc.collected else UNKNOWN, "No longer found"),
        ]
    score = next((f for f in tc.figures if f.key == "secure_score.pct"), None)
    if tc.score_shown and score and score.after is not None:
        out.highlights.append(Highlight("Secure Score", f"{score.after:g}%", _moved(score.delta, "%")))
    then, now = _date(tc.since), _date(tc.until) if tc.chosen_end else "Now"
    figures = Section("Key figures", ["Measure", then, now, "Change"], compare=False, review=False)
    for f in tc.figures:
        change = UNKNOWN if f.delta is None else _moved(f.delta, f.unit)
        figures.add([f.label, _figure(f.before, f.unit), _figure(f.after, f.unit), change])
    matter = Section(
        "Key changes",
        ["Area", "What", "Change", "Detail"],
        empty="Nothing that matters most changed." if known else "Not compared yet.",
        compare=False,
    )
    for c in tc.key_changes:
        matter.add([c.area, c.subject, c.kind.capitalize(), c.detail])
    out.sections = [figures, matter] if tc.figures else [matter]
    if tc.findings_shown:
        found = Section("New findings", ["Check", "What", "Detail", "First seen"], empty="None.", compare=False)
        for r in tc.new_findings:
            check = PROBLEM_NAMES.get(r["rule_key"], r["rule_key"])
            found.add([check, r["subject"], r["detail"], (r["reopened_at"] or r["first_seen"])[:10]], r["severity"])
        fixed = Section("Fixed findings", ["Check", "What", "What was found", "Fixed on"], empty="None.", compare=False)
        team = tc.on_new is not None
        if team:
            fixed.columns.append("How")
        for r in tc.fixed_findings:
            check, said = (
                PROBLEM_NAMES.get(r["rule_key"], r["rule_key"]),
                said_fixed(r["rule_key"], r["subject"], r["detail"]),
            )
            fixed.add([check, r["subject"], said, r["resolved_at"][:10], *([said_once.how(r)] if team else [])])
        out.sections += [found, fixed]
    rest = Section(
        "Changes in each report",
        ["Report", "What", "Change", "Detail"],
        empty="None." if known else "Not compared yet.",
        compare=False,
    )
    for r in tc.reports:
        for s in r.sections:
            for c in s.changes:
                rest.add([r.title, c.subject, c.kind.capitalize(), c.detail])
    out.sections.append(rest)
    if missed := [(r.title, r.note) for r in tc.reports if r.note]:
        out.sections.append(Section("Not compared", ["Report", "Why"], [list(m) for m in missed], compare=False))
    return out


def timeline(tl: Timeline, period: str) -> DataReport:
    """What happened at one client, month by month."""
    out = DataReport(
        "timeline",
        "Timeline",
        f"What happened at {tl.tenant['name']}, month by month. Period: {period[:1].lower()}{period[1:]}.",
        tl.tenant,
        tl.now,
        footnote=tl.sources,
        facts={"timeline": tl},
    )
    if tl.left_out:
        out.notes.append(f"Left out, because you can't open them for this client: {', '.join(tl.left_out)}.")
    if tl.truncated:
        out.notes.append(f"The oldest {tl.truncated:,} entries aren't here. The spreadsheet has them all.")
    if tl.quiet:
        out.notes.append(f"Nothing was recorded in {tl.quiet_text}.")
    for m in tl.measures:
        moved = f"{_moved(m.delta, m.unit)} since {m.since}" if m.delta is not None else "Not enough history yet"
        out.highlights.append(Highlight(m.label, m.text(m.latest), moved))
    events = Section(
        "What happened",
        ["Month", "Date", "Kind", "What", "Detail"],
        empty="Nothing recorded yet. It fills as this client's data is collected.",
        compare=False,
    )
    months = Section("Month by month", ["Month", "What it came to"], compare=False)
    for m in tl.months:
        if m.summary:
            months.add([m.label, ". ".join(s[:1].upper() + s[1:] for s in m.summary) + "."])
        for e in m.entries:
            events.add([m.label, e.dates, e.label, e.title, e.detail], e.level if e.level in SEVERITIES else None)
    out.sections = [*([months] if months.rows else []), events]
    if tl.show:
        out.filtered = [f"Only {GROUP_TITLES.get(tl.show, tl.show).lower()}."]
    return out


def _cell(row: RollupRow, column: Column, currency: str):
    """A comparison's figure in words, with how far it has moved."""
    value = row.values.get(column.key)
    if value in (None, ""):
        return UNKNOWN
    if column.kind == "sev":
        return ", ".join(f"{value[s]:,} {s}" for s in SEVERITIES if value.get(s)) or "None"
    if isinstance(value, str) or column.kind in ("status", "text"):
        return value
    if column.kind == "money":
        return Money(value, currency)
    said = f"{value:g}%" if column.kind == "pct" else f"{value:+g}" if column.kind == "change" else f"{value:,g}"
    delta = row.deltas.get(column.key)
    return f"{said} ({_moved(delta, '%' if column.kind == 'pct' else '')})" if delta else said


def rollup(data: Rollup, label: str, since: Line | None = None) -> DataReport:
    """Every client compared on one thing (``rollups``)."""
    out = DataReport(
        "rollup", data.title, data.description, _all(label, len(data.rows)), data.generated_at, footnote=data.footnote
    )
    look = {"review": "With critical or high findings", "evidence": "With controls not fully in place"}
    out.highlights = [
        Highlight("Clients", len(data.rows)),
        Highlight("Clients to review", data.with_attention, look.get(data.key, "With something flagged")),
        Highlight("Clients with no data", data.without_data),
    ]
    if since and since.shown:
        out.filtered = [f"{len(data.rows):,} of {plural(since.of, 'client')}, {since.heading}."]
    elif since and since.moves:
        moves = ", ".join(words for _, words in since.moves)
        out.notes.append(f"Since {_date(since.since)}: {moves}{', and ' + since.cant if since.cant else ''}.")
    table = Section("Clients", ["Client", *(c.label for c in data.columns)], empty="No clients.", compare=False)
    unread = Section("No data", ["Client", "Why"], compare=False)
    for r in data.rows:
        if r.note:
            unread.add([r.tenant["name"], r.note])
        else:
            cells = [_cell(r, c, data.currency) for c in data.columns]
            table.add([r.tenant["name"], *cells], "high" if r.attention else None)
        if r.partly:
            out.notes.append(f"{r.tenant['name']}: {r.partly}")
    out.sections = [table]
    if total := data.total_row():
        added = [[c.label, _cell(total, c, data.currency)] for c in data.columns if c.key in total.values]
        out.sections.append(Section("All of them together", ["Figure", "Total"], added, compare=False))
    if unread.rows:
        out.sections.append(unread)
    return out


def all_changes(summaries: list[Summary], totals: dict, days: int, label: str, now: datetime) -> DataReport:
    """What changed at every client over the last ``days``."""
    out = DataReport(
        "all-changes",
        "What changed",
        f"What changed at every client over the last {days} days, most important first.",
        _all(label, len(summaries)),
        now,
        footnote=f"Each client's data from {days} days ago is compared with its latest. {SOURCE}",
        facts={"totals": totals, "days": days},
    )
    if totals["pending"]:
        out.notice = (
            f"{plural(totals['pending'], 'client')} still being worked out, and not counted here. Download this again "
            "in a few minutes."
        )
    score = totals["score"]
    out.highlights = [
        Highlight("Clients with changes", totals["changed"], f"Of {totals['compared']:,} compared"),
        Highlight("New critical or high findings", totals["new_severe"], f"{totals['new']:,} new findings in all"),
        Highlight("Findings fixed", totals["fixed"], "Across all clients"),
        Highlight("Average Secure Score change", UNKNOWN if score is None else _moved(score, "%")),
    ]
    columns = ["Client", "Changes", "New", "Critical or high", "Fixed", "Secure Score", "MFA", "What changed"]
    table = Section("Clients", columns, empty="No clients.", compare=False)
    unread = Section("Not compared", ["Client", "Why"], compare=False)
    for s in summaries:
        if s.gap:
            unread.add([s.tenant["name"], s.gap[:1].upper() + s.gap[1:]])
            continue
        measured = []
        for key in ("secure_score.pct", "mfa.registered_pct"):
            f = s.figures.get(key)
            known = f is not None and f.after is not None
            measured.append(
                _figure(f.after, f.unit) + (f" ({_moved(f.delta, f.unit)})" if f.delta else "") if known else UNKNOWN
            )
        said = " ".join("".join(words for words, _ in line) for line in s.lines)
        said = said or (f"Only in detail: {', '.join(s.areas)}" if s.areas else "No net change")
        counts = [s.changes, s.new_findings, s.new_severe, s.fixed]
        table.add([s.tenant["name"], *counts, *measured, said], "high" if s.new_severe else None)
    out.sections = [table, *([unread] if unread.rows else [])]
    return out


def our_work(work: OurWork, named: bool, label: str, now: datetime) -> DataReport:
    """What the team got done in a quarter. Without ``named``, to show a prospect, no client or person is."""
    out = DataReport(
        "our-work",
        f"Our work, {work.label}",
        f"What we got done for our clients from {work.label}{' so far' if work.so_far else ''}.",
        _all(label if named else "Our clients", len(work.clients)),
        now,
        footnote="A finding counts as fixed in the month it was no longer found, and not at all if it has come back. "
        "Figures are the last reading before the quarter began, or its first in the quarter, and the last in it.",
        facts={"work": work},
    )
    keys = {f.key for f in work.figures}
    out.highlights = [
        Highlight("Findings fixed", work.fixed, f"{work.severe:,} critical or high"),
        Highlight("Risks accepted", work.accepted, "Decided with the client"),
    ]
    if "secure_score.pct" in keys:
        up = len(work.improved("secure_score.pct"))
        out.highlights.append(
            Highlight("Secure Score up", up, f"{'Client' if up == 1 else 'Clients'} higher than before")
        )
    if "licences.unassigned_paid" in keys:
        out.highlights.append(Highlight("Unused licences cut", work.unused_removed, "Paid licences nobody had"))
    clients = Section("By client", ["Client", "Fixed", "Critical and high", "Risks accepted"], compare=False)
    clients.columns += [f.label for f in FIGURES if f.key in keys]
    for n, c in enumerate(work.clients, 1):
        cells = [_ended(c.figures.get(f.key), f.unit) for f in FIGURES if f.key in keys]
        clients.add([c.tenant["name"] if named else f"Client {n}", c.fixed, c.severe, c.accepted, *cells])
    checks = Section("What was fixed", ["Check", "Worst severity", "Fixed", "Clients"], empty="Nothing.", compare=False)
    for k in work.checks:
        checks.add([k.title, k.severity.capitalize(), k.fixed, len(k.clients)])
    months = Section("Month by month", ["Month", "Fixed", "Critical and high", "Risks accepted"], compare=False)
    for m in work.months:
        months.add([f"{m.month:%B %Y}", m.fixed, m.severe, m.accepted])
    how = Section("How it was fixed", ["How", "Fixed"], [list(row) for row in work.how], compare=False)
    out.sections = [clients, checks, months, how]
    if named and work.people:
        people = Section("Who fixed it", ["Person", "Fixed", "Critical and high", "Clients"], compare=False)
        for p in work.people:
            people.add([p.name, p.fixed, p.severe, len(p.clients)])
        out.sections.append(people)
    return out


def _ended(m: Moved | None, unit: str) -> str:
    if m is None or m.end is None:
        return UNKNOWN
    said = _figure(round(m.end, 1), unit)
    return f"{said} ({_moved(round(m.change, 1), unit)})" if m.change else said


def everyone(people: Everyone) -> DataReport:
    """Everybody at a client, and when they last signed in."""
    whole = people.as_report()
    seen = Section("When people last signed in", ["Last sign-in", "Accounts"], compare=False)
    for when, n, _ in people.seen:
        seen.add([when, n])
    return replace(whole, sections=[*whole.sections, *([seen] if seen.rows else [])], facts={"mfa": people.mfa})


def _details(parts) -> Section:
    """Facts from several parts as one table, so a PDF isn't a page for every few lines."""
    rows = [[t, name, "0" if value == 0 else value or UNKNOWN] for t, facts in parts for name, value in facts]
    return Section("Details", ["Part", "Detail", "Value"], rows, compare=False)


def _bare(title: str, said: str, unread: bool = False) -> Section:
    """A part with nothing to list, or that couldn't be read, and what it says about that."""
    return Section(title, ["Note"], empty=said, unread=("Note",) if unread else (), compare=False)


def person(profile: Profile) -> DataReport:
    """One person's page, in short (``profile/brief.py``): the spreadsheet has every row."""
    whole, short = profile.as_report(), brief(profile)
    unsure = [f"{b.title}: {b.note}" for b in short.blocks if b.note]
    out = replace(whole, notes=unsure, sections=[whole.sections[0]])
    if short.lately:
        out.sections.append(replace(short.lately, title="What happened lately"))
    out.sections.append(_details((b.title, b.facts) for b in short.blocks if b.facts))
    out.sections += [t for b in short.blocks for t in b.tables] + list(short.wide)
    out.sections += [_bare(title, said) for title, said in short.nothing]
    out.sections += [_bare(title, said, unread=True) for title, said in short.unchecked]
    return out


def thing(page: ObjectPage) -> DataReport:
    """One computer, mailbox, group or site, from its page."""
    whole = page.as_report()
    parts = {p.title: p for p in page.parts}
    out = replace(whole, sections=[whole.sections[0]])
    facts, tables, bare = [], [], []
    for s in whole.sections[1:]:
        if s.columns == ["Detail", "Value"]:
            facts.append((s.title, s.rows))
        elif s.columns == ["Note"]:
            part = parts.get(s.title)
            unread = part is None or bool(part.unavailable) or part.partly
            bare += [_bare(s.title, str(note), unread) for (note,) in s.rows]
        else:
            tables.append(s)
    out.sections += [_details(facts), *tables, *bare]
    return out
