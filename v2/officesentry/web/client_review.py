"""The monthly review as the signed-in person sees it, for every page and file made from it: the client's home page,
the review itself, its PDFs, workbook and CSV.

The team sees the review as it is now. A client whose reviews wait for approval sees the last one that was approved,
whatever has changed since, and nothing of one that hasn't been (``month_end.client_sees``). Everything a client's
people open goes through ``shown``, so no way in is ahead of another.
"""

from __future__ import annotations

from dataclasses import dataclass

from flask import g, render_template

from .. import first_reports, issued, month_end
from ..reports import branding, kept_review, paper_names, review_papers
from ..reports.monthly_review import Report, build, client_copy, seen_by
from .access import can_open, is_staff, opens_on
from .reporting import period_now, report_extras


@dataclass
class Shown:
    report: Report  # less what's left out of the client's copy
    month: dict  # month_end.report_context's
    extras: dict  # the rest of what the review's template needs
    whole: Report  # before anything was left out: for what the team is told about that
    sees: month_end.ClientSees  # what the client's own people see, also when it's the team looking


def shown(tenant, *, page: bool) -> Shown | None:
    """The review for whoever is signed in, for a page or a file. None when they have none to see yet."""
    sees = month_end.client_sees(g.db, tenant["id"], period_now())
    if is_staff():
        extras, report = report_extras(tenant, page=page), build(g.db, tenant)
    else:
        if sees.nothing:
            return None
        report = kept_review.load(g.db, tenant) if sees.kept else build(g.db, tenant)
        if report is None or not report.ran:  # nothing has been read, so a review would only be dashes
            return None
        extras = month_end.report_context(g.db, tenant["id"], sees.period, staff=False, approved_only=True)
    month = extras["month_end"]
    return Shown(seen_by(client_copy(report, month), opens_on(tenant["id"])), month, extras, report, sees)


def top(tenant, report: Report, month: dict) -> review_papers.Page:
    """The first screen of the review, in the Summary PDF's words."""
    people = paper_names.of(g.db, tenant)()
    return review_papers.page(report, month, branding.load(g.db).display_name, people)


def _sent_before(tenant_id: int) -> bool:
    """Whether they have earlier reports to open in Report history."""
    return can_open("email.report_history", tenant=tenant_id, tenant_id=tenant_id) and bool(
        issued.history(g.db, tenant_id)
    )


def unread(tenant_id: int) -> bool:
    """Whether they have no review because nothing has been read, rather than because nobody has approved it."""
    return not month_end.client_sees(g.db, tenant_id, period_now()).waits


def waiting_page(tenant, *, file: bool = False):
    """What a client opens instead of a review nobody has approved yet: a page, or the answer to a download."""
    page = render_template(
        "review_waits.html",
        tenant=tenant,
        collecting=first_reports.collecting(g.db, tenant["id"]) is not None,
        unread=unread(tenant["id"]),
        file=file,
        support=branding.load(g.db, tenant["id"]),
        earlier="history" if _sent_before(tenant["id"]) else "",
    )
    return (page, 409) if file else page
