"""Following one thing through the reports, for whoever is signed in (``reports/about.py`` has what the reports say).

For the team only. A client's own people see what their reports say on the pages they're given: an account of theirs is
never told which reports name somebody, ``?about=`` does nothing for it, and nothing here compares one client with
another for it.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from flask import g, request

from ..reports import about, defaults, precomputed
from ..reports.data_reports import DataReport
from ..reports.rows import Details
from ..snapshot import TenantSnapshot
from .access import can, can_open, hidden_reports, is_staff, opens_on, visible_tenants


def _found(tenant, what: str) -> about.Followed:
    """What the reports this person can open say about ``what``."""
    if (data := about.read(g.db, tenant)) is None:
        precomputed.queue_missing(g.db, [tenant["id"]])
        return about.Followed(what, waiting=True)
    return about.followed(data, tenant["id"], what, opens=opens_on(tenant["id"]), hide=hidden_reports(tenant["id"]))


def add_to(tenant, page, path: str, addresses: tuple[str, ...] = ()) -> None:
    """The lines on a person's, device's, group's or site's page. ``path`` is the page's own, and ``addresses`` a
    person's, by which other clients may have them as a guest."""
    if not is_staff():
        return
    found = _found(tenant, about.about_of(path))
    if marks := about.guest_marks(addresses):
        found.elsewhere = about.elsewhere(g.db, marks, _others(tenant), opens_on, hidden_reports)
    about.add_to(page, found)


@dataclass
class Strip:
    """What the page of a report says while it follows something: who, and the ways on, back and out."""

    href: str  # its own page
    query: dict  # what its links carry: {"about": "users/..."}
    name: str  # what it's called, or "" when this person can't be told
    kind: str
    rows: int
    page: str  # its page, or "" when they can't open it
    next: about.Mention | None = None

    @property
    def who(self) -> str:
        return self.name or f"this {self.kind}"

    @property
    def first(self) -> str:
        """Who the way back goes to: a person by their first name, when what they're called has two."""
        words = self.name.split()
        return words[0] if self.kind == "person" and len(words) == 2 and "@" not in self.name else self.who


def asked(tenant) -> str:
    """The page of what this request follows, or "" when it follows nothing."""
    return about.asked(tenant["id"], request.args.get(about.PARAM, "")) if is_staff() else ""


def view_args(tenant):
    """The view this request names (``defaults.chosen``). Following somebody, the team default isn't used: it would
    leave out rows that their own page has counted."""
    if asked(tenant) and not defaults.names_a_view(request.args):
        return {defaults.OFF: "off"}
    return request.args


def only(tenant, report: DataReport, href: str, day=None) -> DataReport:
    """``report`` with only what's about the thing at ``href``. On a past day its names have to be linked first."""
    if day is not None and day.on and not report.unavailable:
        about.link_past(TenantSnapshot(g.db, tenant, as_of=day.as_of), report)
    return about.only(report, href)


def download(tenant, report: DataReport, day=None) -> DataReport:
    """The report as a download has it: as its page does, saying who it's only about."""
    if not (href := asked(tenant)):
        return report
    kept = only(tenant, report, href, day)
    return replace(kept, following=strip(tenant, kept, href).who)


def strip(tenant, report: DataReport, href: str) -> Strip:
    """``report`` has been through ``only``. The name is one the person already sees: in the rows here, or on the
    thing's own page when they can open it. Otherwise it isn't given, since an address can name anyone."""
    what = about.about_of(href)
    said, page = about.called(report, href), href if can_open(href) else ""
    found = _found(tenant, what)
    return Strip(
        href=href,
        query={about.PARAM: what},
        name=(found.name if page and found.name else said),
        kind=about.KINDS[about.kind_of(what)],
        rows=sum(len(s.rows) for s in report.sections),
        page=page,
        next=found.after([report.key, *(p.key for p in report.joined)]),
    )


def _others(tenant) -> list:
    """This person's other clients, or none when they may not set clients side by side."""
    if not is_staff() or not can("clients.compare"):
        return []
    return [t for t in visible_tenants(g.db, g.user) if t["id"] != tenant["id"]]


def elsewhere(tenant, report: DataReport, row: Details) -> about.Elsewhere | None:
    """The other clients of this person's that have exactly the same thing as an open row."""
    if not (others := _others(tenant)):
        return None
    marks = about.marks_of(report, row.section, row.cells, TenantSnapshot(g.db, tenant))
    return about.elsewhere(g.db, marks, others, opens_on, hidden_reports)
