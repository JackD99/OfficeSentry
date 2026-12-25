"""Downloads of an evidence pack: plain text and Word to paste from, XLSX and CSV rows.

The PDF is ``templates/reports/scheme_pack.html`` through ``web/printing``.
"""

from __future__ import annotations

from datetime import datetime

from . import questionnaires
from .docx_writer import Document
from .evidence_base import OLD
from .schemes import FAIL, MANUAL, PARTLY, UNKNOWN, VERDICTS, ControlResult, SchemeResult
from .workbook import Book, Cover

COLUMNS = [
    "Ref",
    "Theme",
    "Control",
    "Verdict",
    "What we found",
    "Gaps",
    "Fix",
    "Text to paste",
    "What Microsoft 365 can't show",
    "Decided by",
    "Data date",
]
# A scheme that lists what isn't read has nothing to paste, and says who each setting is about.
SETTING_COLUMNS = [
    "Area",
    "Setting",
    "Result",
    "What we found",
    "What's missing",
    "What to change",
    "Not covered yet",
    "Who would be affected",
    "Worth knowing",
    "Where to check",
    "Data date",
]
DOESNT_APPLY = "Doesn't apply"


def columns(r: SchemeResult) -> list[str]:
    return SETTING_COLUMNS if r.scheme.unread else COLUMNS


ALL_YEAR = "Were these policies on all year?"


def _day(value: str | None) -> str:
    if not value:
        return ""
    when = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return f"{when.day} {when:%b %Y}"


def decided_by(c: ControlResult) -> str:
    if c.set_by:
        return c.answer.override.cell(_day)
    if c.verdict == MANUAL:
        return "Needs your evidence"
    if c.verdict == UNKNOWN:
        return "Not collected"
    return "Microsoft 365 data"


def _figures(c: ControlResult) -> str:
    return "; ".join(f"{label}: {value}" for label, value in c.figures)


def _who(who) -> str:
    return "\n".join((who.said, *who.names)) if who else ""


def _setting_rows(r: SchemeResult) -> list[list[str]]:
    """Every setting on the list once, the ones nobody read included."""
    say, out = r.scheme.say, []
    for t in r.themes:
        for c in t.controls:
            found, day = " ".join(c.evidence) or c.reason, "" if c.verdict == UNKNOWN else _day(r.oldest_data)
            who = (_who(c.missed), _who(c.reach))
            row = [t.theme.title, c.control.title, say(c.verdict), found, "\n".join(c.gaps), c.fix, *who]
            out.append([*row, c.control.scope, "", day])
    area = {c.key: t.title for t in r.scheme.themes for c in t.controls}
    for c in r.nothing_here:
        out.append([area[c.control.key], c.control.title, DOESNT_APPLY, c.reason, *[""] * 7])
    for s in r.scheme.unread:
        out.append([s.area, s.title, say(UNKNOWN), s.why, *[""] * 5, s.where, ""])
    return out


def rows(r: SchemeResult) -> list[list[str]]:
    if r.scheme.unread:
        return _setting_rows(r)
    out = []
    for t in r.themes:
        for c in t.controls:
            found = " ".join(c.evidence)
            if c.figures:
                found = (found + " " if found else "") + _figures(c) + "."
            out.append(
                [
                    c.control.ref,
                    t.theme.title,
                    c.control.title,
                    c.verdict,
                    found or c.reason,
                    "\n".join(g.strip() for g in c.gaps),
                    c.fix,
                    c.text,
                    c.control.scope,
                    decided_by(c),
                    _day(c.answer.override.set_at)
                    if c.set_by
                    else ("" if c.verdict == MANUAL else _day(r.oldest_data)),
                ]
            )
    return out


def _cover(r: SchemeResult, brand) -> Cover:
    n, settings = r.counts, bool(r.scheme.unread)
    facts = [(word, count, "") for _, word, count in r.tally] if settings else [(v, n[v], "") for v in VERDICTS]
    notes = [
        ("Verdict", r.headline.headline),
        ("List" if settings else "Requirements", r.scheme.version),
        (
            "How to read it",
            "Not read marks a setting nobody has checked, so it may or may not be on. It never counts as met."
            if settings
            else "Pass and Fail are judged from Microsoft 365 data alone; Your evidence marks what it can't show, "
            "with a text to complete, and Not collected what hasn't been read yet.",
        ),
    ]
    if r.oldest_data:
        notes.append(("Oldest data used", _day(r.oldest_data)))
    return Cover(
        f"{r.scheme.title} evidence",
        r.tenant["name"],
        r.generated_at,
        brand.display_name if brand else "",
        r.tenant["tenant_ref"],
        brand.accent if brand else "",
        r.scheme.intro,
        facts,
        notes,
    )


def to_xlsx(r: SchemeResult, brand=None) -> bytes:
    book = Book(brand.accent if brand else "")
    noun, result = r.scheme.noun, "result" if r.scheme.unread else "verdict"
    said = f"{r.scheme.title}: every {noun} with its {result}"
    book.table(f"{noun.capitalize()}s", columns(r), rows(r), description=said)
    if r.all_year:
        found = [[p.name, p.words] for p in r.all_year.policies]
        book.table(
            "In place all year", ["Policy", "Last 12 months"], found, description=f"{ALL_YEAR} {r.all_year.read}"
        )
    if r.sheet is not None:
        for name, sheet_rows, description in questionnaires.to_xlsx_tables([r.sheet]):
            book.table(name, questionnaires.COLUMNS, sheet_rows, description=description)
    return book.save(_cover(r, brand))


def _unread_lines(r: SchemeResult) -> list[tuple[str, str]]:
    out = [
        ("h1", "Settings not read"),
        ("p", "Office Sentry hasn't checked these, so they may or may not be on. They don't count as met."),
    ]
    if r.not_read:
        out.append(("h2", "Couldn't be read this time"))
        out += [("bullet", f"{c.control.title}. {c.reason}") for c in r.not_read]
    for why, where, found in r.scheme.unread_by_reason:
        out.append(("h2", why))
        out.append(("label", f"Where to check: {where}"))
        out += [("bullet", s.title) for s in found]
    if r.nothing_here:
        out.append(("h1", "Doesn't apply here"))
        out += [("bullet", f"{c.control.title}. {c.reason}") for c in r.nothing_here]
    return out


def _lines(r: SchemeResult, brand_name: str) -> list[tuple[str, str]]:
    """The pack as (kind, text) lines shared by the text and Word files: kinds title, h1, h2, h3, p, muted,
    label (a "Label: value" line) and bullet."""
    out: list[tuple[str, str]] = [
        ("title", f"{r.scheme.title}: {r.tenant['name']}"),
        (
            "muted",
            f"Prepared {r.generated_at.day} {r.generated_at:%B %Y}"
            + (f" by {brand_name}" if brand_name else "")
            + (
                f". The oldest Microsoft 365 data it uses is from {_day(r.oldest_data)}."
                if r.oldest_data
                else ". No Microsoft 365 data has been collected yet."
            ),
        ),
        ("p", f"{r.headline.label}. {r.headline.headline} {r.headline.detail}".strip()),
    ]
    say, settings, noun = r.scheme.say, bool(r.scheme.unread), r.scheme.noun
    result = "result" if settings else "verdict"
    out.append(("label", f"{noun.capitalize()}s: " + ", ".join(f"{count} {word}" for _, word, count in r.tally)))
    if r.since is not None:
        out.append(("h1", f"Since {r.since.since.day} {r.since.since:%B %Y}"))
        if not r.since.available:
            out.append(("p", r.since.note))
        elif not r.since.changes:
            out.append(("p", f"No {noun}'s {result} has changed."))
        else:
            for ch in r.since.changes:
                out.append(
                    (
                        "bullet",
                        f"{ch.control.ref} {ch.control.title}".strip()
                        + f": {say(ch.before)} then, {say(ch.after)} now.",
                    )
                )
        if r.since.caveat:
            out.append(("muted", r.since.caveat))
    if r.all_year:
        out.append(("h1", ALL_YEAR))
        out += [("bullet", f"{p.name}: {p.words}.") for p in r.all_year.policies]
        out.append(("muted", r.all_year.read))
    if r.to_fix:
        out.append(("h1", r.scheme.fix_heading))
        for c in r.to_fix:
            out.append(
                ("h3", f"{c.control.ref} {c.control.title}".strip() + (" (auto-fail)" if c.control.autofail else ""))
            )
            for g in c.gaps:
                out.append(("bullet", g.strip()))
            if c.fix:
                out.append(("label", f"Fix: {c.fix_detail or c.fix}"))
    for t in r.themes:
        out.append(("h1", f"{t.theme.title} ({say(t.verdict)})"))
        for c in t.controls:
            out.append(("h2", f"{c.control.ref} {c.control.title}".strip()))
            out.append(
                (
                    "label",
                    f"{result.capitalize()}: {say(c.verdict)}" + (f" (decided by {c.set_by})" if c.set_by else ""),
                )
            )
            if c.set_by and c.answer.override.old:
                out.append(("muted", f"{c.answer.override.who('Answered', _day)}. {OLD}"))
            out.append(("muted", f"{'What it means' if settings else 'Requirement'}: {c.control.requirement}"))
            for e in c.evidence:
                out.append(("bullet", e))
            for label, value in c.figures:
                out.append(("bullet", f"{label}: {value}"))
            for g in c.gaps:
                out.append(("bullet", g.strip()))
            if c.fix and c.verdict in (FAIL, PARTLY):
                out.append(("label", f"Fix: {c.fix_detail or c.fix}"))
            if settings and c.reason:
                out.append(("p", c.reason))
            for heading, who in c.people:
                out.append(("label", f"{heading}: {who.said}"))
                out += [("bullet", name) for name in who.names]
            if c.text and not settings and c.text != " ".join(c.evidence):
                out.append(("label", f"Text to paste: {c.text}"))
            cant = "Worth knowing" if settings else "What Microsoft 365 can't show"
            out.append(("muted", f"{cant}: {c.control.scope}"))
    if settings:
        out += _unread_lines(r)
    if r.scheme.audit:
        out.append(("h1", "What the assessor checks"))
        for a in r.scheme.audit:
            out.append(("h2", a.title))
            out.append(("p", a.what))
            out.append(("label", f"What Microsoft 365 shows: {a.m365}"))
            verdicts = ", ".join(
                f"{r.by_key[k].control.ref or r.by_key[k].control.title} {r.by_key[k].verdict}"
                for k in a.controls
                if k in r.by_key
            )
            if verdicts:
                out.append(("label", f"Today: {verdicts}"))
    if r.sheet is not None:
        out.append(("h1", f"Answers for the form: {r.sheet.qset.title}"))
        for part, part_rows in r.sheet.parts:
            out.append(("h2", part))
            for row in part_rows:
                a = row.answer
                out.append(("h3", row.label + (" (auto-fail)" if row.item.autofail else "")))
                out.append(("label", f"Answer: {row.state}"))
                out.append(("p", a.text))
                if a.override:
                    said = a.override.who("Answered", _day)
                    out.append(("muted", f"{said}. {OLD}" if a.override.old else said))
                if row.based_on and not a.override:
                    out.append(("muted", f"{'Why' if a.needs_input else 'Based on'}: {row.based_on}"))
                if row.beyond:
                    out.append(("muted", f"Still to check: {row.beyond}"))
    out.append(("h1", "About this evidence"))
    for note in r.scheme.notes:
        out.append(("p", note))
    out.append(("p", f"{'List' if settings else 'Requirements'}: {r.scheme.version}. {r.scheme.source}"))
    out.append(
        (
            "p",
            ("Results" if settings else "Pass and Fail")
            + " are judged from Microsoft 365 settings and accounts read with read-only access; nothing was changed."
            + ("" if settings else " Answers marked [in brackets] still need completing."),
        )
    )
    return out


def to_text(r: SchemeResult, brand_name: str = "") -> str:
    lines = []
    for kind, text in _lines(r, brand_name):
        if kind == "title":
            lines += [text, "=" * len(text), ""]
        elif kind == "h1":
            lines += ["", text.upper(), ""]
        elif kind == "h2":
            lines += ["", text]
        elif kind == "h3":
            lines += ["", text]
        elif kind == "bullet":
            lines.append(f"- {text}")
        else:
            lines.append(text)
    return "\n".join(lines).rstrip() + "\n"


def to_docx(r: SchemeResult, brand_name: str = "") -> bytes:
    doc = Document(f"{r.scheme.title}: {r.tenant['name']}", brand_name)
    for kind, text in _lines(r, brand_name):
        if kind == "title":
            doc.heading(text, 0)
        elif kind in ("h1", "h2", "h3"):
            doc.heading(text, int(kind[1]))
        elif kind == "bullet":
            doc.bullets([text])
        elif kind == "label":
            label, _, value = text.partition(": ")
            doc.paragraph(value, lead=f"{label}: ")
        elif kind == "muted":
            doc.paragraph(text, muted=True)
        else:
            doc.paragraph(text)
    return doc.save()
