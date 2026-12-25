"""A year's plan for one client (``year_plan.py``): the staff page, what can be changed on it, and the client's PDF.

The page holds costs, which are the MSP's own business, so it's for staff who hold ``billing.view`` and the tenant
reports the lines come from. Laptops also need device reports and projects need ``projects.view``: without them those
lines are left out, and the page says so. Saving needs ``billing.manage``, and a project's status ``projects.manage`` as
well. The one thing made for a client is the PDF, whose template is given a ``year_plan.ClientPlan`` and nothing else
about the plan. None of this is offered to the client portal, the API, AI assistants or a scheduled email.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import projects, year_plan
from ..db import audit, transaction, utcnow
from ..reports import tables
from ..text import plural
from ..year_plan import CHANGE, LAPTOP, OWN, PROJECT, RENEWAL, Line, Plan, Quarter, Said
from . import my_work
from .access import can, needs, tenant_or_404
from .held import held_on
from .printing import pdf_response

bp = Blueprint("year_plan", __name__)

NEEDS = {LAPTOP: "reports.devices", RENEWAL: "reports.tenant", CHANGE: "reports.tenant", PROJECT: "projects.view"}
LEAVE, WHEN_DUE, NO_QUARTER = "leave", "due", "none"  # what the quarter box can say besides a quarter
MOVED_ON = "Nothing was saved, because the plan changed since you opened it. Check it, then save again."


def _plan(tenant, start: Quarter | None = None) -> Plan:
    opens = [source for source, need in NEEDS.items() if can(need, tenant["id"])]
    return year_plan.build(g.db, tenant, opens=opens, start=start or _start())


def _start() -> Quarter | None:
    """The quarter asked for, when a plan can start from it."""
    asked = Quarter.parse(request.values.get("from", ""))
    return asked if asked in year_plan.starts(datetime.now(UTC).date()) else None


def _back(tenant_id: int, anchor: str = ""):
    start = _start()
    where = url_for("year_plan.client", tenant_id=tenant_id, **({"from": start.key} if start else {}))
    return redirect(where + anchor)


@bp.get("/tenants/<int:tenant_id>/year-plan")
@needs("reports.tenant", "billing.view", kind="staff")
def client(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    return _render(tenant, _plan(tenant))


def _render(tenant, plan: Plan, typed: dict | None = None, status: int = 200):
    """The page. ``typed`` is what somebody entered that couldn't be saved, with the ``id`` of its line or "add"."""
    tid = tenant["id"]
    return render_template(
        "year_plan.html",
        tenant=tenant,
        plan=plan,
        lead=year_plan.lead(plan),
        copy=year_plan.client_copy(tenant, plan),
        sources=year_plan.SOURCES,
        closed=[year_plan.SOURCES[s] for s in plan.closed],
        starts=[q for q in year_plan.starts(plan.today) if q >= year_plan.default_start(plan.today) or q == plan.start],
        places=year_plan.places(plan.today),
        held=_held(tenant, plan),
        typed=typed or {},
        manage=can("billing.manage", tid) and not tenant["archived_at"],
        may_agree=can("projects.manage", tid),
        one_page=year_plan.ONE_PAGE,
        title_max=year_plan.TITLE_MAX,
        detail_max=year_plan.DETAIL_MAX,
    ), status


def _held(tenant, plan: Plan) -> dict[str, str]:
    """Who has each renewal and each of Microsoft's changes, by the line's token."""
    lines = [x for e in plan.everything for x in e.lines]
    renewing = my_work.held_renewals([tenant]) if any(x.source == RENEWAL for x in lines) else {}
    out = {f"{RENEWAL}:{ref}": who for (_, ref), who in renewing.items()}
    items = {x.token: x.item for x in lines if x.item is not None}
    handed = held_on(items.values())
    return out | {token: handed[i.place] for token, i in items.items() if i.place in handed}


# -- Changing it -------------------------------------------------------------------------------------------------


def _quarter(plan: Plan, raw: str, now: str) -> str:
    """The quarter to keep: as it was, back to the record's own, or one of those offered."""
    if raw == LEAVE:
        return now
    if raw in (WHEN_DUE, NO_QUARTER):
        return ""
    asked = Quarter.parse(raw)
    if asked not in year_plan.places(plan.today):
        abort(400)
    return asked.key


def _agree(line: Line, agreed: bool) -> dict:
    if agreed == line.agreed:
        return {}
    return {"agreed_by": g.user["username"], "agreed_at": utcnow()} if agreed else {"agreed_by": "", "agreed_at": ""}


@bp.post("/tenants/<int:tenant_id>/year-plan")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def save(tenant_id: int):
    """Save a line's quarter, the client's price and whether they agreed. The activity log has no price."""
    tenant = tenant_or_404(tenant_id)
    plan, form = _plan(tenant), request.form
    lines = [plan.find(token) for token in dict.fromkeys(form.getlist("line"))]
    if not lines:
        flash("Nothing was saved: tick at least one laptop.", "error")
        return _back(tenant_id, "#plan")
    if None in lines or len({x.source for x in lines}) > 1:
        flash(MOVED_ON, "error")
        return _back(tenant_id)
    first, agreed = lines[0], form.get("agreed") == "1"
    if first.source == OWN and form.get("remove") == "1":
        return _remove(tenant_id, [first.token])
    price, problem = year_plan.parse_price(form.get("price", ""))
    words = {}
    if first.source == OWN and not problem:
        title, detail, problem = year_plan.check_own(form.get("title", ""), form.get("detail", ""), price)
        words = {"title": title, "detail": detail}
    if problem:
        flash(f"Nothing was saved. {problem}", "error")
        return _render(tenant, plan, {**form.to_dict(), "id": form.get("id", "")}, 400)
    rows, statuses = [], []
    for x in lines:
        quarter = _quarter(plan, form.get("quarter", LEAVE), x.said.quarter if x.said else "")
        said = {"quarter": quarter, "price": price, "basis": x.quantity if price is not None else None}
        if price is None:
            said["price_shown"] = False  # so one typed later isn't shown until it's ticked
        if x.source != PROJECT:
            said |= _agree(x, agreed)
        elif agreed != x.agreed and can("projects.manage", tenant_id):
            statuses.append((x.ref, "agreed" if agreed else "proposed"))
        rows.append(x.saying(**said, **words))
    with transaction(g.db):
        year_plan.keep(g.db, tenant_id, rows, g.user["username"])
        for key, status in statuses:  # the project's own status, so the two can't disagree
            note = projects.statuses(g.db, tenant_id).get(key, {}).get("note") or ""
            projects.set_status(g.db, tenant_id, key, status, note, g.user["username"])
            audit(g.db, g.user["username"], "project_status_changed", tenant_id, f"{key}: {status}")
        audit(g.db, g.user["username"], "year_plan_saved", tenant_id, f"{first.source}, {plural(len(rows), 'line')}")
    flash("Saved.", "success")
    return _back(tenant_id, "#plan")


@bp.post("/tenants/<int:tenant_id>/year-plan/add")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def add(tenant_id: int):
    """Add a line of the MSP's own."""
    tenant = tenant_or_404(tenant_id)
    plan, form = _plan(tenant), request.form
    price, problem = year_plan.parse_price(form.get("price", ""))
    title, detail, wrong = year_plan.check_own(form.get("title", ""), form.get("detail", ""), price)
    if problem := problem or wrong:
        flash(f"Nothing was added. {problem}", "error")
        return _render(tenant, plan, {**form.to_dict(), "id": "add"}, 400)
    quarter = _quarter(plan, form.get("quarter", NO_QUARTER), "")
    row = Said(OWN, year_plan.new_ref(), title, detail, quarter=quarter, price=price)
    with transaction(g.db):
        year_plan.keep(g.db, tenant_id, [row], g.user["username"])
        audit(g.db, g.user["username"], "year_plan_saved", tenant_id, "own, 1 line added")
    flash("Added. The client's version doesn't have it until you tick it.", "success")
    return _back(tenant_id, "#plan")


@bp.post("/tenants/<int:tenant_id>/year-plan/client")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def choose(tenant_id: int):
    """Choose which lines, and which of their prices, the client's version has. Only lines that were on the page."""
    tenant = tenant_or_404(tenant_id)
    plan = _plan(tenant)
    shown, priced = set(request.form.getlist("shown")), set(request.form.getlist("priced"))
    rows = []
    for raw in request.form.getlist("entry"):
        tokens = _tokens(raw)
        lines = [plan.find(t) for t in tokens]
        if None in lines:
            flash(MOVED_ON, "error")
            return _back(tenant_id)
        on = tokens[0] in shown
        # A price is only ever ticked beside one that was typed, so it can't start showing one typed later.
        rows += [x.saying(shown=on, price_shown=on and tokens[0] in priced and x.price is not None) for x in lines]
    with transaction(g.db):
        year_plan.keep(g.db, tenant_id, rows, g.user["username"])
        count = sum(r.shown for r in rows)
        audit(g.db, g.user["username"], "year_plan_saved", tenant_id, f"{plural(count, 'record')} for the client")
    flash("Saved. The PDF for the client has what you ticked.", "success")
    return _back(tenant_id, "#plan")


def _tokens(raw: str) -> list[str]:
    try:
        found = json.loads(raw)
    except ValueError:
        abort(400)
    if not isinstance(found, list) or not found or not all(isinstance(t, str) for t in found):
        abort(400)
    return found


@bp.post("/tenants/<int:tenant_id>/year-plan/clear")
@needs("reports.tenant", "billing.view", "billing.manage", kind="staff")
def clear(tenant_id: int):
    """Forget lines whose record is no longer in its report."""
    tenant = tenant_or_404(tenant_id)
    gone = {r.token for r in _plan(tenant).gone}
    return _remove(tenant_id, [t for t in request.form.getlist("line") if t in gone])


def _remove(tenant_id: int, tokens: list[str]):
    with transaction(g.db):
        n = year_plan.forget(g.db, tenant_id, tokens)
        if n:
            audit(g.db, g.user["username"], "year_plan_saved", tenant_id, f"{plural(n, 'line')} removed")
    flash(f"{plural(n, 'line')} removed." if n else "Nothing was removed.", "success")
    return _back(tenant_id, "#plan")


@bp.get("/tenants/<int:tenant_id>/year-plan.pdf")
@needs("reports.tenant", "billing.view", "export", kind="staff")
def download(tenant_id: int):
    """The client's version: the lines and prices ticked for them."""
    tenant = tenant_or_404(tenant_id)
    plan = _plan(tenant)
    sheet = year_plan.client_copy(tenant, plan)
    if plan.hidden_shown:
        flash("The client's version has lines you can't open, so somebody who can needs to download it.", "error")
        return _back(tenant_id)
    if sheet is None:
        flash("Tick what the client sees first. Their version is made from that.", "error")
        return _back(tenant_id, "#plan")
    name = tables.filename("year-plan", tenant["name"], plan.start.key)
    resp = pdf_response("reports/year_plan.html", name, sheet=sheet)
    audit(g.db, g.user["username"], "report_downloaded", tenant_id, f"year-plan.pdf, from {plan.start.key}")
    return resp
