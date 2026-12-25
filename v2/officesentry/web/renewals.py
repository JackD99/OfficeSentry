"""Renewals to prepare: every renewal in the next 90 days, and one page for each with the number to renew and its cost
(``renewals.py``).

What a client pays, what the MSP suggests and who saved it are the MSP's own business. Both pages are for staff who hold
``billing.view`` and the tenant reports the numbers come from; saving needs ``billing.manage``. The one thing made for
a client is the PDF, whose template is given a ``renewals.ClientCopy`` and nothing else about the renewal. None of this
is offered to the client portal, the API, AI assistants or a scheduled email.
"""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import licences, renewals
from ..db import audit, transaction
from ..reports import precomputed, tables, views
from ..reports.data_reports import DataReport
from ..snapshot import TenantSnapshot
from ..text import listed, plural
from . import my_work
from .access import can, needs, tenant_or_404
from .groups import as_page, group_aware, scoped_tenants
from .printing import pdf_response

bp = Blueprint("renewals", __name__)

TITLE = "Renewals to prepare"
SHOWS = {"open": "To prepare", "done": "Prepared", "undated": "Date not known"}


def _now() -> datetime:
    return datetime.now(UTC)


# -- Every client ---------------------------------------------------------------------------------------


def _belongs(r: renewals.Renewal, show: str) -> bool:
    if show == "undated":
        return r.due is None
    return r.prepared if show == "done" else not r.prepared


@as_page("renewals.index")
def waiting() -> tuple[int, str] | None:
    """How many are still to prepare, or None while some client's are being worked out."""
    allowance = precomputed.Allowance(0)
    found = renewals.overview(g.db, scoped_tenants(), allowance)
    if allowance.late:
        precomputed.queue_missing(g.db, allowance.late)
        return None
    n = sum(_belongs(r, "open") for _, r in found.renewals)
    return n, f"{plural(n, 'renewal')} to prepare"


@bp.get("/renewals")
@needs("clients.compare", "reports.tenant", "billing.view", kind="staff")
@group_aware
def index():
    tenants = scoped_tenants()
    allowance = precomputed.Allowance(precomputed.ROWS_WAIT)
    found = renewals.overview(g.db, tenants, allowance)
    precomputed.queue_missing(g.db, allowance.late)
    show = request.args.get("show", "")
    show = show if show in SHOWS else ""
    every = [r for _, r in found.renewals]
    return render_template(
        "renewals.html",
        tenants=len(tenants),
        found=found,
        every=every,
        rows=[(t, r) for t, r in found.renewals if not show or _belongs(r, show)],
        show=show,
        shows=[(key, label, sum(_belongs(r, key) for r in every)) for key, label in SHOWS.items()],
        first=next((r for r in every if r.due and r.days >= 0 and not r.lapsed), None),
        currency=licences.currency(g.db),
        horizon=renewals.HORIZON,
        held=_held(found.renewals),
    )


def _held(found: list) -> dict[tuple[int, str], list[str]]:
    """Who has each renewal, by client and its date, and for which licences when that isn't all of them."""
    held = my_work.held_renewals({t["id"]: t for t, _ in found}.values())
    out = {}
    for t, r in found:
        by: dict[str, list[str]] = {}
        for line in r.lines:
            if who := held.get((t["id"], line.subscription)):
                by.setdefault(who, []).append(line.name)
        out[(t["id"], r.key)] = [
            f"Handed to {who}{'' if len(names) == len(r.lines) else f': {listed(names)}'}" for who, names in by.items()
        ]
    return out


# -- One client -----------------------------------------------------------------------------------------


class Page:
    """One client's renewals and the one asked for (``on``: its date, or ``renewals.NO_DATE``), the soonest without."""

    def __init__(self, tenant, start: str = ""):
        self.tenant, self.now = tenant, _now()
        self.snap = TenantSnapshot(g.db, tenant)
        self.found = renewals.read(g.db, [tenant])[tenant["id"]]
        self.saved = renewals.plans(g.db, [tenant["id"]])[tenant["id"]]
        self.book = licences.price_book(g.db, tenant)
        self.all = self._work_out()
        self.on = request.values.get("on", "")
        self.this = next((r for r in self.all if r.key == self.on), None) if self.on else next(iter(self.all), None)
        self.people, self.moves = None, []
        self.kept = self.this.saved if self.this else None  # who saved numbers for it and when, whichever are shown
        self.start = renewals.SUGGESTED
        if self.this is not None and self.this.saved:
            self.start = renewals.SAVED
        if start in (renewals.SUGGESTED, renewals.MOVES):
            self.start = start

    def _work_out(self, **how) -> list[renewals.Renewal]:
        return renewals.work_out(self.found, self.saved, self.book, self.now.date(), **how)

    def read_people(self) -> None:
        """Read who the renewal is about, and start from the numbers asked for."""
        self.people = renewals.people(g.db, self.tenant, self.this, self.now, self.snap)
        self.moves = self.people.usable(self.all, self.this)
        if self.start == renewals.MOVES and not self.moves:
            self.start = renewals.SAVED if self.this.saved else renewals.SUGGESTED
        self.this = self.starting_from(self.start)

    def starting_from(self, start: str) -> renewals.Renewal:
        if start == renewals.SAVED:
            return self.this
        moves = self.moves if start == renewals.MOVES else ()
        return next(r for r in self._work_out(numbers=(self.this.key, start), moves=moves) if r.key == self.this.key)


def _back(tenant_id: int, on: str = "", **args):
    return redirect(url_for("renewals.client", tenant_id=tenant_id, on=on or None, **args))


@bp.get("/tenants/<int:tenant_id>/renewals")
@needs("reports.tenant", "billing.view", kind="staff")
def client(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    page = Page(tenant, request.args.get("numbers", ""))
    if page.this is None and page.on:
        flash("That renewal isn't coming up any more. These are the ones that are.", "error")
        return _back(tenant_id)
    if page.this is None:
        return _render(page)
    page.read_people()
    return _render(page)


def _render(page: Page, typed: dict[str, tuple[str, str]] | None = None, status: int = 200):
    """The page. ``typed`` is what somebody entered that couldn't be saved, by line."""
    tid, this = page.tenant["id"], page.this
    view = views.View.parse(request.args)
    path = url_for("renewals.client", tenant_id=tid, on=this.key if this else None)
    shown, other = [], None
    if this is not None:
        report = DataReport(renewals.KIND, TITLE, "", dict(page.tenant), page.now, page.people.sections)
        shown = views.table_views(report, view, path)
        if page.moves and page.start != renewals.MOVES:
            other = page.starting_from(renewals.MOVES)
    return render_template(
        "renewal.html",
        tenant=page.tenant,
        found=page.found,
        every=page.all,
        this=this,
        start=page.start,
        kept=page.kept,
        with_moves=other,
        plain=page.starting_from(renewals.SUGGESTED) if page.start == renewals.MOVES else None,
        moving=len({m.who for m in page.moves}),
        people=page.people,
        tables=shown,
        typed=typed or {},
        lead=renewals.lead(this) if this else "",
        held=my_work.held_renewals([page.tenant]),
        changed=_changed(this) if this and page.start == renewals.SAVED else [],
        price_note=page.book.note(x.part for x in this.lines) if this else "",
        currency=page.book.currency,
        manage=can("billing.manage", tid) and not page.tenant["archived_at"],
        reason_max=renewals.REASON_MAX,
        horizon=renewals.HORIZON,
        lately=renewals.LATELY,
    ), status


def _changed(this: renewals.Renewal) -> list[str]:
    """What has moved since the numbers were saved, so nobody sends the client last month's."""
    out = []
    for x in this.lines:
        if x.saved is None:
            out.append(f"{x.name} has no saved number yet")
        elif x.added:
            continue
        elif x.was != x.saved.was:
            out.append(f"there are {_number(x.was)} {x.name}, and there were {_number(x.saved.was)}")
        elif x.suggested != x.saved.suggested:
            out.append(f"the suggestion for {x.name} is {_number(x.suggested)}, and was {_number(x.saved.suggested)}")
    return out


def _number(n: int | None) -> str:
    return "not known" if n is None else f"{n:,}"


@bp.post("/tenants/<int:tenant_id>/renewals")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def save(tenant_id: int):
    """Save how many of each licence to renew and why. The activity log says that it was saved, not the numbers."""
    tenant = tenant_or_404(tenant_id)
    page = Page(tenant, request.form.get("numbers", ""))
    if page.this is None:
        flash("Nothing was saved: that renewal isn't coming up any more.", "error")
        return _back(tenant_id)
    page.read_people()
    lines = page.this.lines
    typed = {x.key: (request.form[f"q:{x.key}"], request.form.get(f"why:{x.key}", "")) for x in lines if _sent(x)}
    if len(typed) < len(lines):
        flash("Nothing was saved, because the renewal changed since you opened it. Check it, then save again.", "error")
        return _back(tenant_id, page.this.key)
    checked = [renewals.check(x, *typed[x.key]) for x in lines]
    if problems := [problem for _, problem in checked if problem]:
        flash("Nothing was saved. " + " ".join(problems), "error")
        return _render(page, typed, 400)
    chosen = [plan for plan, _ in checked if plan.subscription or plan.quantity]
    with transaction(g.db):
        renewals.save(g.db, tenant_id, page.this.stored, chosen, g.user["username"])
        audit(g.db, g.user["username"], "renewal_saved", tenant_id, page.this.stored or "no date")
    flash("Saved. The page for the client has these numbers.", "success")
    return _back(tenant_id, page.this.key)


def _sent(line: renewals.Line) -> bool:
    return f"q:{line.key}" in request.form


@bp.post("/tenants/<int:tenant_id>/renewals/clear")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def clear(tenant_id: int):
    """Go back to the suggestion."""
    tenant_or_404(tenant_id)
    on = request.form.get("on", "")
    due = "" if on == renewals.NO_DATE else on
    with transaction(g.db):
        gone = bool(on) and renewals.clear(g.db, tenant_id, due)
        if gone:
            audit(g.db, g.user["username"], "renewal_cleared", tenant_id, due or "no date")
    flash(
        "The saved numbers are gone. This is the suggestion again." if gone else "Nothing was saved for it.", "success"
    )
    return _back(tenant_id, on)


@bp.get("/tenants/<int:tenant_id>/renewals.pdf")
@needs("reports.tenant", "billing.view", "export", kind="staff")
def download(tenant_id: int):
    """The page for the client to approve: the saved numbers and reasons, with no price and nobody's name."""
    tenant = tenant_or_404(tenant_id)
    page = Page(tenant)
    sheet = renewals.client_copy(tenant, page.this) if page.this else None
    if sheet is None:
        flash("Save the numbers first. The page for the client is made from them.", "error")
        return _back(tenant_id, page.this.key if page.this else "")
    name = tables.filename("renewal", tenant["name"], page.this.key)
    resp = pdf_response("reports/renewal.html", name, sheet=sheet)
    audit(g.db, g.user["username"], "report_downloaded", tenant_id, f"renewal.pdf, {page.this.stored or 'no date'}")
    return resp
