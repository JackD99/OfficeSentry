"""The Summary PDF's contents (``papers.model.Owner``), for the person who runs the business.

A report's paper writes them. Without one, or when the paper's rule gives up, they're its own first sentence, its
figures and the jobs its Detailed PDF has: less than a written one says, and never more than the report does.
"""

from __future__ import annotations

import logging
import re

from ..checks.base import SEVERITY_RANK
from .cells import display
from .data_reports import DataReport
from .papers import PAPERS
from .papers.model import Ask, Owner, Paper, Read, Story, Table, blank
from .set_aside import NoLicence

log = logging.getLogger(__name__)
WIDE, FIGURES = 3, 4
NOT_LICENSED = re.compile(
    r"\bneeds? (Microsoft|Entra|Defender|Intune|Azure|Exchange|a )[^.]*\. .*(doesn't have it|has neither)", re.S
)


def of(report: DataReport) -> Owner:
    paper = PAPERS.get(report.key, Paper())
    if report.unavailable:
        return _nothing(report, paper)
    whole = not report.filtered and not report.following
    made = trying(paper.owner, report) if paper.owner and whole else None
    return made or _plain(report, paper)


def _why_not(said: str) -> str:
    if isinstance(said, NoLicence) or NOT_LICENSED.search(said):
        return "It needs a Microsoft licence you don't have, at extra cost."
    return "It isn't switched on." if "isn't switched on" in said else "It couldn't be read this time."


def would_show(report: DataReport) -> str:
    """What a report with nothing to show is for, as a sentence and why there's nothing: its covering letter's too."""
    about = PAPERS.get(report.key, Paper()).letter
    shows = about.replace("It shows ", "This report would show ", 1) if about.startswith("It shows ") else ""
    return f"{shows} {_why_not(report.unavailable)}".strip()


def _nothing(report: DataReport, paper: Paper) -> Owner:
    why = _why_not(report.unavailable)
    if "licence" in why:
        then = "There's nothing wrong, and nothing you need to do. If you'd like to have it, ask us what it costs."
    elif "switched on" in why:
        then = "If you'd like to have it, ask us what switching it on involves."
    else:
        then = "There's nothing you need to do. We'll look into it, and send you the report again."
    return Owner(Story(report.title, why.replace("It ", "This report ", 1)), would_show(report), [then])


def trying(rule, report: DataReport):
    """What a paper's rule writes. One that can't cope with what Microsoft sent leaves the plain version, not no PDF."""
    try:
        return rule(Read(report))
    except Exception:
        log.exception("The paper for %s couldn't write about this client", report.key)
        return None


def _plain(report: DataReport, paper: Paper) -> Owner:
    figures = [(str(f.value), f.label, f.foot or "") for f in (*report.tiles, *report.highlights)][:FIGURES]
    asks = []
    for block in paper.blocks:
        section = Read(report).section(block.table)
        if block.do and section and section.rows and len(asks) < 3:
            asks.append(Ask(block.do))
    return Owner(Story(report.title, report.summary), "", [], figures, [], asks, _table(report))


def _table(report: DataReport) -> Table | None:
    """The report's most serious rows, by name and the next two things it says of them."""
    mine = [s.uncut or s for s in report.sections if s.rows and not s.folded and not s.part]
    best = max(mine, key=lambda s: s.flagged, default=None)
    if best is None:
        return None
    flags = [*best.flags, *[None] * (len(best.rows) - len(best.flags))]
    order = sorted(range(len(best.rows)), key=lambda i: SEVERITY_RANK.get(flags[i], 9))
    wide = [n for n, c in enumerate(best.columns) if c not in best.optional]
    wide = [n for n in wide if not all(blank(best.rows[i][n]) for i in order)][:WIDE]
    rows = [tuple(display(best.rows[i][n]) or "–" for n in wide) for i in order]
    return Table(
        best.title, tuple(best.columns[n] for n in wide), rows, "{shown} of {all}. The detailed report has the rest."
    )
