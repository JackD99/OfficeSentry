"""Month-end reporting pages: report plans, the review queue, the review screen and approval.

Admin and analyst review, comment, assign and curate recommendations and notes; only admins edit
plans and approve, send or re-issue. Clients never reach these pages; on their report they see the
commentary, recommendations and client-visible notes (``report_extras``). See ``month_end.py``.

Approving queues a background task per client (``month_end.queue_approval``); the worker renders and
sends, and the queue and review pages show its progress (``progress``). No request renders the files.
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import UTC, datetime

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import (
    client_portal,
    delivery,
    emergency,
    first_reports,
    mailer,
    month_end,
    review_questions,
    standards,
    tasks,
    worker,
)
from ..db import audit, transaction, utcnow
from ..findings import finding_key
from ..reports import (
    branding,
    designs,
    glance,
    monthly_review,
    pdf_choice,
    precomputed,
    said_once,
    stationery,
    summary,
    ticket_text,
)
from ..reports.data_reports import grouped as report_groups
from ..reports.data_reports import hidden
from ..reports.month_changes import CHANGE_REPORTS, FIGURE_REPORTS
from ..reports.views import slug
from ..snapshot import TenantSnapshot
from ..text import plural, verb
from . import saving
from .access import (
    can,
    can_open,
    is_staff,
    needs,
    opens_on,
    report_capability,
    sees_behind,
    tenant_or_404,
    visible_tenants,
)
from .current import app_config
from .designs import PREVIEW_CSP
from .grade import story
from .groups import as_page, group_aware, scoped_tenants

bp = Blueprint("reporting", __name__)


def period_now() -> str:
    return month_end.current_period(app_config().timezone)


def _period_or_404(period: str) -> str:
    if not month_end.valid_period(period):
        abort(404)
    return period


def report_extras(tenant, *, page: bool) -> dict:
    """Template context for the monthly review page (``page``) or its PDF: this month's commentary,
    recommendations and notes. Staff-only notes only reach staff on the page; clients and PDFs never get them.
    Clients see none of it until the month is approved (or an automatic plan sent it), and then what was
    approved: a change made since waits for a new version (``month_end.approved_copy``)."""
    staff = is_staff() and can("month_end.review", tenant["id"])
    period = period_now()
    extras = month_end.report_context(g.db, tenant["id"], period, staff=staff and page, approved_only=not staff)
    if staff and page:
        extras["review_href"] = url_for("reporting.review", period=period, tenant_id=tenant["id"])
    return extras


def left_out_checks(tenant_id: int) -> frozenset[str]:
    """The checks a client account doesn't see on its Findings and What changed pages, or on the pages and lists of
    its people, mailboxes, groups and sites: those left out of the client's copy of this month, by its reviewer or
    because their report wasn't picked for the client, so they agree with the portal home and the review. None for
    staff."""
    if is_staff():
        return frozenset()
    return month_end.left_out_for_client(g.db, tenant_id, period_now())


def findings_seen(tenant_id: int) -> dict:
    """What a person's, mailbox's, group's or site's page, and the lists of them, may say about open findings:
    nothing for someone who can't open findings on this client."""
    return {"findings": can("reports.security", tenant_id), "without": left_out_checks(tenant_id)}


def page_seen(tenant_id: int) -> dict:
    """What a person's, mailbox's, group's or site's own page may say to the signed-in person: findings, and what it
    repeats from the logs and shared files, each only with the report it's from."""
    return {**findings_seen(tenant_id), "opens": opens_on(tenant_id)}


def answer_first(page, at_a_glance: glance.Glance) -> dict:
    """What a person's or a device's template needs besides the page itself."""
    shown, empty = glance.folded(page)
    return {"glance": at_a_glance, "shown": shown, "empty": empty, "checked": glance.checked(page.followed)}


def ticket_for(page) -> str:
    """What *Copy for a ticket* copies on a device's, mailbox's, group's or site's page, from the page as built for the
    signed-in person."""
    return ticket_text.thing(g.db, page, request.host_url.rstrip("/") + page.path)


def counted(rows: list, tiles: list, key: str = "id") -> dict:
    """A list of people, mailboxes, groups or sites, with only the ones a figure above it counts when ``?only=`` names
    the figure. ``key`` is the rows' ID."""
    names = [(h, slug(h.label) if h.ids else "") for h in tiles]  # a figure of 0 has nothing to show
    only = request.args.get("only", "")
    chosen = next((h for h, name in names if name and name == only), None)
    kept = rows if chosen is None else [r for r in rows if getattr(r, key) in chosen.ids]
    return {"rows": kept, "all_rows": len(rows), "tiles": names, "only": only if chosen else "", "chosen": chosen}


# -- Plans --------------------------------------------------------------------------------------


def _blank_plan() -> dict:
    return {
        "id": None,
        "name": "Monthly security report",
        "reports": ["review"],
        "include_xlsx": 1,
        "pdf": "",
        "day_of_month": 1,
        "hour": 8,
        "timezone": "",
        "subject": "",
        "message": "",
        "mode": "approval",
        "delivery": "email",
        "bcc_team": 0,
    }


def _plan_catalog() -> list:
    """The reports a plan may send: an add-on's report only while the add-on is on."""
    hide = {f"data:{key}" for key in hidden(g.db)}
    return [o for o in delivery.catalog(g.db) if o.key not in hide]


def _plan_values() -> dict:
    f = request.form
    valid = {o.key for o in _plan_catalog()}
    values = {
        "name": f.get("name", "").strip()[:100],
        "reports": [k for k in dict.fromkeys(f.getlist("reports")) if k in valid],
        "include_xlsx": 1 if f.get("include_xlsx") else 0,
        "pdf": pdf_choice.from_form(f, stationery.load(g.db)),
        "day_of_month": f.get("day_of_month", type=int, default=0),
        "hour": f.get("hour", type=int, default=-1),
        "timezone": f.get("timezone", "").strip(),
        "subject": f.get("subject", "").strip()[:200],
        "message": f.get("message", "").strip()[:1000],
        "mode": f.get("mode", ""),
        "delivery": f.get("delivery", ""),
        "bcc_team": 1 if f.get("bcc_team") else 0,
    }
    if (
        not 1 <= values["day_of_month"] <= 28
        or not 0 <= values["hour"] <= 23
        or values["mode"] not in month_end.MODES
        or values["delivery"] not in month_end.DELIVERIES
    ):
        abort(400)
    if values["timezone"] and not delivery.valid_timezone(values["timezone"]):
        abort(400)
    return values


def _render_plan(values: dict, chosen: set[int]):
    cfg = app_config()
    zones = list(
        dict.fromkeys([cfg.timezone, *delivery.COMMON_TIMEZONES] + ([values["timezone"]] if values["timezone"] else []))
    )
    tenants = [t for t in visible_tenants(g.db, g.user)]
    on_plan = {
        r["tenant_id"]: r["name"]
        for r in g.db.execute(
            "SELECT pt.tenant_id, p.name FROM report_plan_tenants pt JOIN report_plans p ON p.id = pt.plan_id"
            " WHERE p.id IS NOT ?",
            (values["id"],),
        )
    }
    contacts = {t["id"]: len(delivery.tenant_contacts(g.db, t["id"])) for t in tenants}
    return render_template(
        "report_plan_form.html",
        usual_subject=month_end.DEFAULT_SUBJECT,
        p=values,
        chosen=chosen,
        tenants=tenants,
        on_plan=on_plan,
        contacts=contacts,
        catalog=_plan_catalog(),
        report_groups=report_groups(hidden(g.db), parts=True),
        zones=zones,
        default_tz=cfg.timezone,
        ordinal=delivery.ordinal,
        modes=month_end.MODES,
        deliveries=month_end.DELIVERIES,
        pdf_available=delivery.export.pdf_available(),
        pdf=pdf_choice.question(values["pdf"], stationery.load(g.db), saved=bool(values["id"])),
        recipients_limit=delivery.mailer.MAX_RECIPIENTS,
    )


def _save_plan(existing=None):
    values = _plan_values()
    allowed = {t["id"] for t in visible_tenants(g.db, g.user)}
    chosen = [int(i) for i in request.form.getlist("tenants") if i.isdigit() and int(i) in allowed]
    errors = []
    if not values["name"]:
        errors.append("Give the plan a name.")
    if not values["reports"]:
        errors.append("Choose at least one report.")
    if errors:
        for e in errors:
            flash(e, "error")
        values["id"] = existing["id"] if existing else None
        return _render_plan(values, set(chosen))
    user = g.user["username"]
    with transaction(g.db):
        plan_id = month_end.save_plan(g.db, values, user, existing["id"] if existing else None)
        plan = month_end.get_plan(g.db, plan_id)
        on_plan = month_end.plan_tenant_ids(g.db, plan_id)
        dropped = [t for t in on_plan if t not in chosen and t in allowed]
        for tenant_id in dropped:
            month_end.remove_from_plan(g.db, tenant_id)
        # Clients the form doesn't list (archived ones) stay on the plan, so they take its new settings too:
        # otherwise a restored client went back to the plan's old ones, say sending without approval.
        kept = [t for t in on_plan if t not in allowed]
        applied = month_end.apply_plan(g.db, plan, chosen + kept, user, app_config().timezone) - len(kept)
        audit(
            g.db,
            user,
            "report_plan_saved" if existing else "report_plan_created",
            detail=f"{values['name']}: {month_end.MODES[values['mode']].lower()}, applied to"
            f" {plural(applied, 'tenant')}" + (f", {len(dropped)} removed" if dropped else ""),
        )
    flash(f"Saved. {plural(applied, 'client')} on “{values['name']}”.", "success")
    return redirect(url_for("reporting.plans"))


@bp.get("/reporting/plans")
@needs("settings.manage")
def plans():
    tenants = visible_tenants(g.db, g.user)
    return render_template(
        "report_plans.html",
        plans=month_end.plans(g.db),
        modes=month_end.MODES,
        deliveries=month_end.DELIVERIES,
        coverage=month_end.coverage(g.db, tenants),
        describe=lambda p: (
            f"Monthly on the {delivery.ordinal(p['day_of_month'])} at "
            f"{p['hour']:02d}:00 ({p['timezone'] or app_config().timezone})"
        ),
        titles=lambda p: delivery.report_titles(p["reports"], g.db),
    )


@bp.route("/reporting/plans/new", methods=["GET", "POST"])
@needs("settings.manage")
def new_plan():
    if request.method == "POST":
        return _save_plan()
    chosen = {int(i) for i in request.args.getlist("tenant") if i.isdigit()}
    return _render_plan(_blank_plan(), chosen)


@bp.route("/reporting/plans/<int:plan_id>", methods=["GET", "POST"])
@needs("settings.manage")
def edit_plan(plan_id: int):
    plan = month_end.get_plan(g.db, plan_id)
    if plan is None:
        abort(404)
    if request.method == "POST":
        return _save_plan(plan)
    values = dict(plan)
    values["reports"] = json.loads(plan["reports"] or "[]")
    return _render_plan(values, set(month_end.plan_tenant_ids(g.db, plan_id)))


@bp.post("/reporting/plans/<int:plan_id>/delete")
@needs("settings.manage")
def delete_plan(plan_id: int):
    plan = month_end.get_plan(g.db, plan_id)
    if plan is None:
        abort(404)
    with transaction(g.db):
        month_end.delete_plan(g.db, plan_id)
        audit(g.db, g.user["username"], "report_plan_deleted", detail=plan["name"])
    flash(f"Removed “{plan['name']}” and its scheduled emails. Reports already sent are kept.", "success")
    return redirect(url_for("reporting.plans"))


# -- Queue ----------------------------------------------------------------------------------------


FILTERS = {"": "All", "mine": "Mine", "review": "Needs review", "ready": "Ready", "same": "Nothing new"}


@bp.get("/reporting")
@needs("month_end.review")
def index():
    return redirect(url_for("reporting.queue", period=period_now()))


@bp.get("/reporting/<period>")
@needs("month_end.review")
@group_aware
def queue(period: str):
    period = _period_or_404(period)
    show = _show(request.args)
    every = month_end.queue(g.db, scoped_tenants(), period, wait=precomputed.ROWS_WAIT, whats_new=True)
    for r in every:
        r.going = month_end.going(g.db, r.tenant, app_config().timezone)
    paused = [r for r in every if _waits_for_resume(r)]
    rows = [r for r in every if not _waits_for_resume(r)]
    if period == period_now():
        g.this_month = rows  # for the link to this page
    counts = {key: sum(_in_list(r, key) for r in rows) for key in FILTERS}
    shown = [r for r in rows if _in_list(r, show)]
    return render_template(
        "reporting_queue.html",
        period=period,
        label=month_end.issued.period_label(period),
        period_label=month_end.issued.period_label,
        rows=shown,
        all_rows=rows,
        paused=paused,
        show=show,
        filters=FILTERS,
        counts=counts,
        states=month_end.STATES,
        prev=month_end.shift_period(period, -1),
        next=month_end.shift_period(period, 1),
        current=period_now(),
        admin=can("month_end.approve"),
        bulk=_bulk_progress(period, every),
        pending=sum(r.pending for r in rows),
        worker_running=worker.is_alive(g.db),
        lead=_lead(rows, period),
    )


def _show(args) -> str:
    """Which of the list's filters is on (``FILTERS``), from a page's address or a form."""
    show = args.get("show", "")
    return show if show in FILTERS else ""


def _in_list(row: month_end.QueueRow, show: str) -> bool:
    """Whether the Reviews list has the client's month under a filter."""
    return {
        "": True,
        "mine": row.reviewer == g.user["username"],
        "review": needs_review(row),
        "ready": row.ready,
        "same": row.quiet,
    }[show]


def _next_client(period: str, tenant_id: int, show: str) -> dict | None:
    """The review to open after this one, in the order of the list the person came from, and where this one is among
    those still to do (``at`` of ``of``; 0 when it's done). Those already on their way out are done."""

    def to_do(r) -> bool:
        return needs_review(r) and not _waits_for_resume(r) and not r.approving and _in_list(r, show)

    rows = month_end.queue(g.db, scoped_tenants(), period, wait=0, ask=False, whats_new=True)
    rows = sorted((r for r in rows if r.tenant["id"] == tenant_id or to_do(r)), key=lambda r: r.place)
    after = month_end.next_to_review(rows, tenant_id)
    if after is None:
        return None
    left = [r for r in rows if to_do(r)]
    at = next((n for n, r in enumerate(left, 1) if r.tenant["id"] == tenant_id), 0)
    return {"tenant": after.tenant, "at": at, "of": len(left)}


def _lead(rows, period: str) -> str:
    """The Reviews page's first line: what's left to do this month, or why nothing is and when the next one goes."""
    label = month_end.issued.period_label(period)
    left = [r for r in rows if needs_review(r)]
    queued = sum(r.approving for r in rows)
    failed = [r for r in rows if r.error or r.approval_failed]
    timed = sorted(r.going.next for r in rows if r.going and r.going.next)
    text = []
    if left:
        own = [at for r in left if r.going and (at := r.going.next) and f"{at:%Y-%m}" == period]
        need = "needs" if len(left) == 1 else "need"
        text.append(f"{len(left)} of {plural(len(rows), 'review')} still {need} a look.")
        if own:
            n = len(own)
            text.append(f"{n} {'goes' if n == 1 else 'go'} out without approval, the first on {_when(min(own))}.")
        elif timed:
            text.append(f"The next one that goes out by itself is on {_when(timed[0])}.")
    else:
        text.append(f"Nothing is due: every review for {label} has been approved.")
        if timed:
            text.append(f"The next one goes out on {_when(timed[0])}.")
        elif period == period_now():
            text.append("Next month's drafts appear here on the 1st.")
    if queued:
        text.append(f"{queued} {'is' if queued == 1 else 'are'} waiting to be sent.")
    if failed:
        text.append(f"{len(failed)} didn't go out as expected: see State.")
    return " ".join(text)


def _when(at: datetime) -> str:
    return f"{at.day} {at:%B %Y at %H:%M} {at.tzname()}"


def needs_review(row: month_end.QueueRow) -> bool:
    """Not issued yet, or changed since it was approved (the client still has the approved copy)."""
    return row.state in ("draft", "in_review") or row.edited


def _waits_for_resume(row: month_end.QueueRow) -> bool:
    """Nothing goes out for a paused client, or one whose reports somebody stopped, so a month nobody
    has acted on isn't one to review: it's named under the queue rather than listed with flags that don't matter until
    the client is resumed."""
    return (row.paused or row.stopped) and row.state in ("draft", "in_review") and not row.approving


@as_page("reporting.queue")
def _this_month() -> list[month_end.QueueRow]:
    """The rows Reviews opens on, with only their states, for the counts other pages give. Worked out once a request."""
    if "this_month" not in g:
        rows = month_end.queue(g.db, scoped_tenants(), period_now(), states_only=True)
        g.this_month = [r for r in rows if not _waits_for_resume(r)]
    return g.this_month


def this_months() -> dict[int, month_end.QueueRow]:
    """This month's reviews by client, with only their states, for the list of what's sent."""
    return {r.tenant["id"]: r for r in _this_month()}


def waiting() -> tuple[int, str]:
    """How many of this month's reviews still need a look."""
    n = sum(map(needs_review, _this_month()))
    return n, f"{plural(n, 'review')} still {verb(n, 'needs', 'need')} a look"


def first_waiting() -> dict | None:
    """This month's reviews somebody could approve now: how many, and the first to open, one of the person's own before
    anybody else's. For whoever approves them; None when none waits."""
    left = [
        r for r in _this_month() if needs_review(r) and not r.approving and can("month_end.approve", r.tenant["id"])
    ]
    if not left:
        return None
    first = min(left, key=lambda r: (not _in_list(r, "mine"), r.tenant["name"].lower()))
    period = period_now()
    show = "mine" if _in_list(first, "mine") else None
    return {
        "n": len(left),
        "month": month_end.issued.period_label(period),
        "name": first.tenant["name"],
        "first": url_for("reporting.review", period=period, tenant_id=first.tenant["id"], show=show),
        "all": url_for("reporting.queue", period=period),
    }


def handed_to_me() -> dict | None:
    """This month's reviews the person signed in was given, for My work: how many, how many still need a look, and the
    page that lists them. None when they all are done."""
    mine = [r for r in _this_month() if _in_list(r, "mine")]
    left = sum(map(needs_review, mine))
    if not left:
        return None
    period = period_now()
    return {
        "all": len(mine),
        "left": left,
        "month": month_end.issued.period_label(period),
        "href": url_for("reporting.queue", period=period, show="mine"),
    }


def _bulk_progress(period: str, rows) -> dict | None:
    """The latest bulk approval for the month: while it runs, and afterwards when the page was opened from it."""
    batch = month_end.latest_batch(g.db, period)
    if batch is None:
        return None
    progress = tasks.batch_progress(g.db, batch, [t["id"] for t in visible_tenants(g.db, g.user)])
    if not progress.total or not (progress.pending or request.args.get("batch") == batch):
        return None
    names = {r.tenant["id"]: r.tenant["name"] for r in rows}
    failures = [(tenant_id, names.get(tenant_id, "A client"), error) for tenant_id, error in progress.failures]
    return {
        "batch": batch,
        "p": progress,
        "failures": failures,
        "url": url_for("reporting.progress", period=period, batch=batch),
    }


@bp.post("/reporting/<period>/approve")
@needs("month_end.approve")
def approve_many(period: str):
    """Queue an approval for each ticked client; the worker freezes and sends them, and the queue shows progress.
    A ticked month that was approved but whose email failed is sent again, the same frozen files, as the review
    screen's Send again does (after a mail outage that's every failed client at once)."""
    period = _period_or_404(period)
    visible = {t["id"]: t for t in visible_tenants(g.db, g.user)}
    ids = [int(i) for i in request.form.getlist("tenants") if i.isdigit() and int(i) in visible]
    if not ids:
        flash("Tick the clients to approve first.", "error")
        return redirect(url_for("reporting.queue", period=period, show=request.form.get("show", "")))
    batch = month_end.new_batch(period)
    queued, skipped, busy, empty, first, changed, undecided = 0, 0, 0, 0, 0, [], []
    with transaction(g.db, immediate=True):
        for tenant_id in ids:
            t = visible[tenant_id]
            r = month_end.review(g.db, tenant_id, period)
            state = month_end.state_of(g.db, tenant_id, period, r)
            # One that may have arrived is for a person to look at first, on its review.
            failed = state == "approved" and r is not None and bool(r["error"])
            send_again = failed and not mailer.not_confirmed(r["error"])
            plan = month_end.plan_for(g.db, tenant_id)[0]
            if (state in ("approved", "sent") and not send_again) or not t["enabled"] or not plan:
                skipped += 1  # bulk approval never re-issues; that needs a reason, one client at a time
            elif tasks.pending(g.db, month_end.approval_key(tenant_id, period)):
                busy += 1
            elif not send_again and month_end.nothing_to_send(g.db, t, plan):
                empty += 1
            elif not send_again and first_reports.is_first(g.db, tenant_id):
                first += 1  # somebody looks at what a client gets before its first one goes
            elif not send_again and month_end.undecided(g.db, tenant_id, period):
                undecided.append(t["name"])
            elif not send_again and month_end.changed_since_seen(g.db, t, period, seen := _seen(tenant_id)):
                changed.append(t["name"])
            else:
                month_end.queue_approval(
                    g.db,
                    t,
                    period,
                    g.user["username"],
                    send_only=send_again,
                    batch=batch,
                    seen=None if send_again else seen,
                )
                queued += 1
    if changed:
        flash(
            f"Not sent, because something changed after you opened the list: {', '.join(changed)}."
            " See what's new for each, then approve again.",
            "warning",
        )
    if undecided:
        flash(
            f"Not sent, because there are serious problems the client won't see: {', '.join(undecided)}."
            " Open each one and decide about them, then approve it.",
            "warning",
        )
    if busy:
        flash(f"{plural(busy, 'client')} {'was' if busy == 1 else 'were'} already being approved.", "warning")
    if skipped:
        flash(f"Skipped {skipped}: already approved or sent, or the client is paused.", "warning")
    if empty:
        flash(
            f"Skipped {empty} with no report to send: reports stopped for the client, nothing collected yet, a first "
            "report that isn't ready, or no reports on the plan.",
            "warning",
        )
    if first:
        flash(
            f"{plural(first, 'first report')} {'was' if first == 1 else 'were'} left for you to look at. Open "
            f"{'it' if first == 1 else 'each one'}, see what the client will get, and approve it there.",
            "warning",
        )
    return redirect(
        url_for(
            "reporting.queue", period=period, show=request.form.get("show", "") or None, batch=batch if queued else None
        )
    )


def _seen(tenant_id: int | None = None) -> str | None:
    """What the page the approval came from was showing (``month_end.looked_at``)."""
    return request.form.get("seen" if tenant_id is None else f"seen-{tenant_id}", "")[:100] or None


def _approve(tenant, period: str, reason: str | None = None) -> str | None:
    """Queue approving one client's month (``month_end.queue_approval``). Returns an error to show, or None."""
    undecided = month_end.undecided(
        g.db, tenant["id"], period, monthly_review.build(g.db, tenant, period=period).results
    )
    # Checked inside the write lock, and one task per client and month, so a double click or two admins
    # at once approve the month once.
    with transaction(g.db, immediate=True):
        if tasks.pending(g.db, month_end.approval_key(tenant["id"], period)):
            return "It's already being approved."
        if not tenant["enabled"]:
            return "The client is paused, so nothing is sent. Resume it first."
        if month_end.state_of(g.db, tenant["id"], period) in ("approved", "sent") and not reason:
            return "It's already been issued. Say why it's being issued again."
        plan, _ = month_end.plan_for(g.db, tenant["id"])
        if plan is not None and (why := month_end.nothing_to_send(g.db, tenant, plan)):
            return why
        if not _seen():
            return "Nothing was sent: this page was opened before an update. This is how it is now."
        if month_end.changed_since_seen(g.db, tenant, period, _seen()):
            return "Nothing was sent: something changed after you opened this page. This is how it is now."
        if undecided:
            return f"Nothing was sent. {month_end.DECIDE}"
        month_end.queue_approval(g.db, tenant, period, g.user["username"], reason=reason, seen=_seen())
    return None


@bp.get("/reporting/<period>/progress")
@needs("month_end.review")
def progress(period: str):
    """How far approvals have got, for the page waiting on them: ``?batch=`` (a bulk approval, counted over the
    clients this person can see) or ``?tenant=`` (one client's month)."""
    period = _period_or_404(period)
    tenant_id = request.args.get("tenant", type=int)
    if tenant_id is not None:
        t = tenant_or_404(tenant_id)
        task = month_end.approval_task(g.db, t["id"], period)
        pending = bool(task and task["status"] in tasks.PENDING)
        return jsonify(pending=int(pending), finished=not pending, text=_task_text(task) if pending else "")
    batch = request.args.get("batch", "")
    if not batch.startswith(f"approve:{period}:"):
        abort(404)
    p = tasks.batch_progress(g.db, batch, [t["id"] for t in visible_tenants(g.db, g.user)])
    return jsonify(p.as_dict())


def _task_text(task) -> str:
    if task["status"] == "queued":
        return "Waiting for the background worker"
    return (task["progress"] or "Working on it") + "…"


# -- Review screen ---------------------------------------------------------------------------------


ON_THE_REVIEW = ("approve", "decide", "questions", "words")  # the parts of a month on its short page


def _review_url(tenant_id: int, period: str, anchor: str = ""):
    """Back to a client's review, or to its evidence for what's there and what was done from there (``on``), still going
    through the list the person came from (``show``)."""
    there = anchor not in ON_THE_REVIEW if anchor else request.form.get("on") == "evidence"
    url = url_for(
        "reporting.evidence" if there else "reporting.review",
        period=period,
        tenant_id=tenant_id,
        show=_show(request.form) or None,
    )
    return redirect(url + (f"#{anchor}" if anchor else ""))


def _reviewers(tenant_id: int) -> list[str]:
    """Who a client's month can be given to: staff who can open its review."""
    from . import finding  # it reads this module through reports

    return [u["username"] for u in finding.holders(tenant_id, "month_end.review")]


def _planned_tenant(tenant_id: int):
    t = tenant_or_404(tenant_id)
    plan, _ = month_end.plan_for(g.db, t["id"])
    return t, plan


def _screen(period: str, tenant_id: int) -> dict:
    """What a client's review and its evidence page both show of the month."""
    period = _period_or_404(period)
    t, plan = _planned_tenant(tenant_id)
    seen = month_end.looked_at(g.db, t, period)  # before anything the page shows is read
    report = monthly_review.seen_by(monthly_review.build(g.db, t, period=period), opens_on(t["id"]))
    r = month_end.review(g.db, t["id"], period)
    state = month_end.state_of(g.db, t["id"], period, r)
    problems = month_end.unseen(g.db, t["id"], period, report.results)
    facts, now = month_end.facts_of(report), datetime.now(UTC)
    _, flags = month_end.flags_for(g.db, t, facts, period, now)
    news = month_end.news_for(g.db, t, facts, period, now)
    show = _show(request.args)
    reviewers = _reviewers(t["id"])
    if r and r["reviewer"] and r["reviewer"] not in reviewers:
        reviewers.append(r["reviewer"])  # still theirs until someone changes it
    return dict(
        tenant=t,
        plan=plan,
        period=period,
        label=month_end.issued.period_label(period),
        report=report,
        verdict=summary.monthly(report, framed=False).verdict,
        steps=month_end.steps(g.db, t, period, state=state),
        going=month_end.going(g.db, t, app_config().timezone),
        review=r,
        state=state,
        edited=month_end.changed_since_approval(g.db, t["id"], period, r, state),
        states=month_end.STATES,
        news=news,
        seen=seen,
        show=show,
        filters=FILTERS,
        flags=flags,
        actions=month_end.actions(g.db, t["id"]),
        statuses=month_end.ACTION_STATUSES,
        reviewers=reviewers,
        task=month_end.approval_task(g.db, t["id"], period),
        pending=tasks.PENDING,
        emailed=month_end.emailed(plan, g.db, t["id"]) if plan else False,
        admin=can("month_end.approve"),
        period_label=month_end.issued.period_label,
        left_out=month_end.hidden(g.db, t["id"], period),
        first=first_reports.is_first(g.db, t["id"]),
        problems=problems,
        undecided=[p for p in problems if not p.decided],
        contents=_contents(plan),
        fixes_out=_fixes_left_out(t, report, period),
    )


@bp.get("/reporting/<period>/<int:tenant_id>")
@needs("month_end.review")
@group_aware
def review(period: str, tenant_id: int):
    """One client's month, short enough to approve from: what's changed, what the client will read, what they won't see,
    and who gets it. The rest is on ``evidence``."""
    page = _screen(period, tenant_id)
    period, t, plan, show = page["period"], page["tenant"], page["plan"], page["show"]
    left_out = page["left_out"]
    page["flags"] = [f for f in page["flags"] if not f.endswith("the client won't see")]  # it asks about those itself
    return render_template(
        "reporting_review.html",
        **page,
        next_client=_next_client(period, t["id"], show) if plan else None,
        frozen=month_end.frozen_files(g.db, t["id"], period),
        sees=month_end.client_sees(g.db, t["id"], period),
        task_text=_task_text,
        worker_running=worker.is_alive(g.db),
        blocked=month_end.nothing_to_send(g.db, t, plan) if plan else None,
        named=first_reports.named(g.db),
        stamp=_problem_stamp,
        reason_max=month_end.REASON_MAX,
        reasons=month_end.REASONS,
        asks=[a for a in page["actions"] if a["status"] == "waiting" and f"action:{a['id']}" not in left_out],
        questions=review_questions.of_month(g.db, t["id"], period),
        question_max=review_questions.MAX,
        engineers=_engineers(t["id"]),
    )


@bp.get("/reporting/<period>/<int:tenant_id>/evidence")
@needs("month_end.review")
@group_aware
def evidence(period: str, tenant_id: int):
    """Everything behind a client's month: each check with what it found and its notes, the wording, what's recommended
    and what's in the report."""
    page = _screen(period, tenant_id)
    period, t, report, news = page["period"], page["tenant"], page["report"], page["news"]
    taken = {a["rule_key"] for a in page["actions"] if a["rule_key"]}
    return render_template(
        "reporting_evidence.html",
        **page,
        story=story(t, report),
        evidence=_evidence,
        changed_checks=_checks_with_news(report, news),
        suggestions=[s for s in month_end.suggestions(g.db, t) if s["rule_key"] not in taken],
        notes=month_end.notes(g.db, t["id"], staff=True),
        visibility=month_end.VISIBILITY,
        months=[month_end.shift_period(period, i) for i in range(0, 7)],
        first_plan=month_end.first_plan(g.db, t, period) if first_reports.is_first(g.db, t["id"]) else [],
        held_back=client_portal.checks_held_back(g.db, t["id"]),
        emergency=[(a, _still_asked(t["id"], a)) for a in _look_alikes(t, report)] if _may_confirm(t["id"]) else [],
        # The standard is only in the reviews it was switched on for.
        parts={k: v for k, v in month_end.PARTS.items() if k != "standard" or standards.in_review(g.db, t["id"])},
        happened=_happened(t, report, period),
    )


def _engineers(tenant_id: int) -> list:
    """Who a question about a client's month can go to: anybody else who can open its review."""
    from . import finding  # it reads this module through reports

    return [u for u in finding.holders(tenant_id, "month_end.review") if u["id"] != g.user["id"]]


@bp.post("/reporting/<period>/<int:tenant_id>/ask")
@needs("month_end.review", kind="staff")
def ask(period: str, tenant_id: int):
    """Ask a colleague about the month before approving it (``review_questions``)."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    text = request.form.get("question", "").strip()[: review_questions.MAX]
    who = next((u for u in _engineers(t["id"]) if str(u["id"]) == request.form.get("of", "")), None)
    if who is None:
        flash("Pick somebody who can open this client's review.", "error")
    elif not text:
        flash("Write your question first.", "error")
    else:
        with transaction(g.db):
            review_questions.ask(g.db, t["id"], period, text, g.user["username"], who["id"])
            # The question can name the client's people, so the log says only who was asked.
            audit(g.db, g.user["username"], "report_question_asked", t["id"], f"{period}: {who['username']}")
        flash(f"Asked {who['username']}. It's on their My work, and the answer comes back here.", "success")
    return _review_url(t["id"], period, "questions")


@bp.post("/review-questions/<int:question_id>")
@needs("month_end.review", kind="staff")
def answer(question_id: int):
    """Answer a question about a client's month: whoever was asked, or anybody else who can open that review."""
    q = review_questions.get(g.db, question_id)
    if q is None:
        abort(404)
    t = tenant_or_404(q["tenant_id"])
    text = request.form.get("answer", "").strip()[: review_questions.MAX]
    if not text:
        flash("Write your answer first.", "error")
    else:
        with transaction(g.db):
            answered = review_questions.answer(g.db, q["id"], text, g.user["username"])
            if answered:
                audit(g.db, g.user["username"], "report_question_answered", t["id"], q["period"])
        flash(
            f"Answered. {q['asked_by']} sees it on the review." if answered else "Somebody has answered it.", "success"
        )
    return _review_url(t["id"], q["period"], "questions")


def questions_for_me() -> list[dict]:
    """The questions waiting for the person signed in, for My work, at the clients whose review they can open."""
    names = {t["id"]: t["name"] for t in visible_tenants(g.db, g.user) if can("month_end.review", t["id"])}
    return [
        {
            "client": names[q["tenant_id"]],
            "by": q["asked_by"],
            "text": q["question"],
            "at": q["created_at"],
            "month": month_end.issued.period_label(q["period"]),
            "href": url_for(
                "reporting.review", period=q["period"], tenant_id=q["tenant_id"], _anchor=f"question-{q['id']}"
            ),
        }
        for q in review_questions.waiting_for(g.db, g.user["id"], names)
    ]


def _fixes_left_out(tenant, report, period: str) -> list:
    """What was fixed that the client's copy doesn't say, by check, so that its number of fixes can be told from the
    one on What changed and the timeline. For the team: the client is never told."""
    month = month_end.report_context(g.db, tenant["id"], period, staff=False)["month_end"]
    theirs = {group.key for group in monthly_review.client_copy(report, month).fixed}
    return [group for group in report.fixed if group.key not in theirs]


def _happened(tenant, report, period: str) -> list[str]:
    """What happened there in the last month, in the client's words, to add to the commentary or send to them. Only from
    what the reviewer opens, and without the checks and figures left out of the client's copy."""
    opens = opens_on(tenant["id"])
    if not can("reports.changes", tenant["id"]):
        return []
    held = {f"check:{key}" for key in client_portal.checks_held_back(g.db, tenant["id"])}
    theirs = monthly_review.leave_out(report, held | set(month_end.hidden(g.db, tenant["id"], period)))
    seen = [c for c in theirs.changes if c.area in CHANGE_REPORTS and opens(CHANGE_REPORTS[c.area])]
    return said_once.month(theirs, seen, opens("findings"), opens(FIGURE_REPORTS["mfa.registered_pct"]))


def _checks_with_news(report, news) -> list:
    """The results of the checks with something new, in that order: also one that couldn't run on the latest data,
    whose findings are still open."""
    by_key = {r.key: r for r in report.results}
    return [by_key[i.key] for i in news.items if i.key in by_key]


def _evidence(result, item=None) -> list[tuple]:
    """A check's findings with why each is news, if it is (``month_end_news.REASONS``): those first."""
    marks = item.marks if item else {}
    found = [(f, marks.get(finding_key(f))) for f in result.findings]
    return [x for x in found if x[1]] + [x for x in found if not x[1]]


def _may_confirm(tenant_id: int) -> bool:
    """Whether the signed-in person says which of a client's accounts are its emergency accounts: like accepting a
    risk, and only for whoever opens the report that lists them."""
    return is_staff() and can("findings.manage", tenant_id) and opens_on(tenant_id)("admins")


def _look_alikes(tenant, report) -> list[emergency.Candidate]:
    uncovered = next((r for r in report.failing if r.key == "admins_ca_mfa" and not r.unconfirmed), None)
    if uncovered is None:
        return []
    left_out = [f for f in uncovered.findings if not f.seen]
    return emergency.candidates(g.db, TenantSnapshot(g.db, tenant), left_out)


def _still_asked(tenant_id: int, account: emergency.Candidate) -> str:
    """Why the client is asked about an account even once it's confirmed, or "" when it isn't (``known.py``)."""
    if account.second_step is False:
        return "a password alone gets into it"
    if not client_portal.for_tenant(g.db, tenant_id).shows_report("admins"):
        return "its portal doesn't include Admins and roles"
    return ""


@bp.post("/reporting/<period>/<int:tenant_id>/emergency-account")
@needs("month_end.review", "findings.manage", "reports.identity", kind="staff")
def emergency_account(period: str, tenant_id: int):
    """Say that an account is the client's emergency account, or take that back. Only one that looks like it now can
    be confirmed. Nothing changes at Microsoft, and the finding stays open."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    if not _may_confirm(t["id"]):
        abort(403)
    account, op = request.form.get("account", ""), request.form.get("op", "")
    who = g.user["username"]
    if op == "undo":
        with transaction(g.db):
            if not emergency.undo(g.db, t["id"], account):
                abort(404)
            audit(g.db, who, "emergency_account_unconfirmed", t["id"], account)
        flash("Taken back. The client is asked about this account again.", "success")
    elif op == "confirm":
        found = {c.object_id: c for c in _look_alikes(t, monthly_review.build(g.db, t))}
        if account not in found:
            abort(404)
        with transaction(g.db):
            if emergency.confirm(g.db, t["id"], account, who):
                audit(g.db, who, "emergency_account_confirmed", t["id"], f"{found[account].name} ({account})")
        if why := _still_asked(t["id"], found[account]):
            flash(f"Confirmed. The client is still asked about this account, because {why}.", "success")
        else:
            flash("Confirmed. The client isn't asked about this account any more.", "success")
    else:
        abort(400)
    return _review_url(t["id"], period, "check-admins_ca_mfa")


def _contents(plan) -> list[dict]:
    """The plan's reports the review screen previews and lists the parts of: the monthly review (or its
    summary) and report designs. Other files (the evidence pack, spreadsheets) aren't drawn here."""
    known = delivery.catalog_map(g.db)
    out = []
    for key in json.loads(plan["reports"] or "[]") if plan else []:
        if key in ("review", monthly_review.SUMMARY_KEY):
            out.append({"key": key, "title": known[key].title, "review": True})
        elif (design_id := designs.id_of(key)) is not None and (row := designs.get(g.db, design_id)) is not None:
            doc = designs.document(row)
            blocks = [
                (designs.block_item(row["id"], b["id"]), designs.WIDGETS[b["kind"]].title, b["settings"].get("heading"))
                for b in doc["blocks"]
                if b["kind"] != "page_break"
            ]
            out.append(
                {
                    "key": key,
                    "title": row["name"],
                    "design": row["id"],
                    "blocks": blocks,
                    "notes": doc["settings"]["notes"],
                }
            )
    return out or [{"key": "review", "title": known["review"].title, "review": True}]


@bp.post("/reporting/<period>/<int:tenant_id>/leave-out")
@needs("month_end.review")
def leave_out(period: str, tenant_id: int):
    """Leave things out of this client's copy of the month, or put them back. ``op`` is ``out`` or ``back``
    with an ``item``, ``set`` with every ``scope`` item of a list and the ones still ``shown``, or ``all`` to put
    everything back. The shared design and other months stay as they are. Answers JSON to the page's script."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    op = request.form.get("op", "")
    if op not in ("out", "back", "set", "all"):
        abort(400)
    items = request.form.getlist("scope" if op == "set" else "item")[:200]
    if op != "all" and (not items or not all(month_end.valid_item(g.db, t["id"], i) for i in items)):
        abort(400)
    shown = set(request.form.getlist("shown"))
    with transaction(g.db):
        seen = month_end.copy_seen(g.db, t, period)
        before = month_end.hidden(g.db, t["id"], period)
        if op == "all":
            month_end.put_back(g.db, t["id"], period)
        for item in items if op != "all" else ():
            if op == "out" or (op == "set" and item not in shown):
                month_end.leave_out(g.db, t["id"], period, item, g.user["username"])
            else:
                month_end.put_back(g.db, t["id"], period, item)
        after = month_end.hidden(g.db, t["id"], period)
        if after != before:
            month_end.start_review(g.db, t["id"], period, g.user["username"])
            # Item keys name checks, parts and blocks, never anything the client's people wrote.
            for item in sorted(after - before):
                audit(g.db, g.user["username"], "report_item_left_out", t["id"], f"{period}: {item}")
            for item in sorted(before - after):
                audit(g.db, g.user["username"], "report_item_put_back", t["id"], f"{period}: {item}")
    if request.accept_mimetypes.best == "application/json":
        # The page may still approve what it shows, with this change in it and nobody else's.
        # What has to be decided about is on the page, which is drawn again when that changes.
        unseen = " ".join(p.key for p in month_end.unseen(g.db, t["id"], period))
        return jsonify(left_out=sorted(after), was=seen, now=month_end.copy_seen(g.db, t, period), unseen=unseen)
    anchor = request.form.get("anchor", "")
    return _review_url(t["id"], period, anchor if re.fullmatch(r"[a-z0-9_-]{1,100}", anchor) else "")


def _problem_stamp(problem: month_end.Unseen) -> str:
    """What a decision is about, so one made on a page left open never covers more than that page showed."""
    return hashlib.sha256(json.dumps([problem.severity, sorted(problem.about)]).encode()).hexdigest()[:20]


@bp.post("/reporting/<period>/<int:tenant_id>/decide")
@needs("month_end.review")
def decide(period: str, tenant_id: int):
    """For each serious problem the client's copy leaves out, say whether it goes in (``do-<check>`` is ``in``) or stays
    out (``out``, with a ``reason-<check>``). A problem whose report nobody picked for the client only goes in with the
    right to approve, since that shows the client something the portal wouldn't. They're left out one at a time, so each
    gets a reason of its own, picked (``why-<check>``), written or both."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    if sum(k.startswith("do-") and v == "out" for k, v in request.form.items()) > 1:
        flash("Leave them out one at a time, each with its own reason.", "error")
        return _review_url(t["id"], period, "decide")
    who, saved, no_reason, changed, refused = g.user["username"], 0, 0, 0, 0
    results = monthly_review.build(g.db, t, period=period).results
    with transaction(g.db, immediate=True):
        for p in month_end.unseen(g.db, t["id"], period, results):
            op = request.form.get(f"do-{p.key}", "")
            why, own = request.form.get(f"why-{p.key}", ""), request.form.get(f"reason-{p.key}", "").strip()
            reason = ": ".join(filter(None, (why if why in month_end.REASONS else "", own)))[: month_end.REASON_MAX]
            if op not in ("in", "out"):
                continue
            if request.form.get(f"about-{p.key}") != _problem_stamp(p):
                changed += 1
                continue
            if op == "in" and p.included or op == "out" and p.decided and p.row and p.row["reason"] == reason:
                continue  # as it was
            if op == "in" and p.held_back and not can("month_end.approve", t["id"]):
                refused += 1
                continue
            if op == "out" and not reason:
                no_reason += 1
                continue
            month_end.decide(g.db, t["id"], period, p, who, include=op == "in", reason=reason)
            # The reason can name the client's people, so the log says only which check.
            audit(
                g.db, who, f"report_problem_{'included' if op == 'in' else 'kept_out'}", t["id"], f"{period}: {p.key}"
            )
            saved += 1
        if saved:
            month_end.start_review(g.db, t["id"], period, who)
    if no_reason:
        flash(f"Say why for {plural(no_reason, 'problem')} you're leaving out.", "error")
    if changed:
        flash("Something changed after you opened this page. Look again, then decide.", "error")
    if refused:
        flash("Somebody who approves reviews has to put that in, because its report wasn't picked for them.", "error")
    if saved:
        flash("Saved.", "success")
    return _review_url(t["id"], period, "decide")


@bp.get("/reporting/<period>/<int:tenant_id>/preview")
@needs("month_end.review")
def preview(period: str, tenant_id: int):
    """One of the plan's reports as the client would get it if the month were approved now (client-visible
    notes only, less what's left out), for the review screen's preview pane. ``?report=`` is ``review``,
    ``review-summary`` or ``design:<id>``."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    from . import client_review  # imports this module

    key = request.args.get("report", "review")
    me = month_end.report_context(g.db, t["id"], period, staff=False)["month_end"]
    page = {"pdf": False, "paper": True, "css_href": url_for("static", filename="report.css")}
    g.csp_override = PREVIEW_CSP
    if key in ("review", monthly_review.SUMMARY_KEY):
        report = monthly_review.client_copy(monthly_review.build(g.db, t, period=period), me)
        report = monthly_review.seen_by(report, opens_on(t["id"]))
        return render_template(
            "reports/monthly_review.html",
            report=report,
            top=client_review.top(t, report, me),
            appendix=key == "review",
            preview=True,
            month_end=me,
            **page,
        )
    row = designs.get(g.db, designs.id_of(key) or 0)
    if row is None:
        abort(404)
    context = designs.context(
        g.db,
        t,
        row,
        brand=branding.load(g.db),
        month_end=me,
        preview=True,
        client_copy=True,
        opens=lambda report: can(report_capability(report), t["id"]),
        sees=sees_behind(),
    )
    return render_template("reports/design.html", **page, **context)


@bp.post("/reporting/<period>/<int:tenant_id>/commentary")
@needs("month_end.review")
def save_commentary(period: str, tenant_id: int):
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    text = request.form.get("commentary", "").replace("\r\n", "\n").strip()[:4000]
    with transaction(g.db):
        month_end.start_review(g.db, t["id"], period, g.user["username"])
        month_end.update_review(g.db, t["id"], period, g.user["username"], commentary=text)
        audit(g.db, g.user["username"], "report_commentary_saved", t["id"], f"{period}, {len(text)} characters")
    if month_end.changed_since_approval(g.db, t["id"], period):
        flash(f"Commentary saved. {t['name']} sees it once the month is issued again.", "success")
    else:
        flash("Commentary saved.", "success")
    return _review_url(t["id"], period, "words" if request.form.get("on") == "review" else "commentary")


@bp.post("/reporting/<period>/<int:tenant_id>/assign")
@needs("month_end.review")
def assign(period: str, tenant_id: int):
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    who = request.form.get("reviewer", "").strip()
    if who == "me":
        who = g.user["username"]
    if who and who not in _reviewers(t["id"]):
        said = "Pick someone who can review this client's reports."
        return saving.answer(said, _review_url(t["id"], period), ok=False)
    with transaction(g.db):
        month_end.update_review(g.db, t["id"], period, g.user["username"], reviewer=who or None)
        audit(g.db, g.user["username"], "report_reviewer_assigned", t["id"], f"{period}: {who or 'nobody'}")
    back = _review_url(t["id"], period)
    if request.form.get("from") == "queue":
        back = redirect(url_for("reporting.queue", period=period, show=request.form.get("show", "")))
    return saving.answer(f"Assigned to {who}." if who else "Nobody is reviewing it now.", back)


@bp.post("/reporting/<period>/<int:tenant_id>/state")
@needs("month_end.review")
def set_state(period: str, tenant_id: int):
    """Staff move a month between Draft and In review; approval has its own (admin) route."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    state = request.form.get("state", "")
    if state not in ("draft", "in_review"):
        abort(400)
    if month_end.state_of(g.db, t["id"], period) not in ("draft", "in_review"):
        flash("It's already approved. Re-issue it to change what the client gets.", "error")
        return _review_url(t["id"], period)
    with transaction(g.db):
        month_end.update_review(g.db, t["id"], period, g.user["username"], state=state)
        audit(g.db, g.user["username"], "report_review_state", t["id"], f"{period}: {state}")
    return _review_url(t["id"], period)


@bp.post("/reporting/<period>/<int:tenant_id>/approve")
@needs("month_end.approve")
def approve(period: str, tenant_id: int):
    period = _period_or_404(period)
    t, plan = _planned_tenant(tenant_id)
    if plan is None:
        abort(404)
    reason = request.form.get("reason", "").strip()[:500] or None
    error = _approve(t, period, reason)
    if error:
        flash(error, "error")
    return _review_url(t["id"], period, "approve")


@bp.post("/reporting/<period>/<int:tenant_id>/send")
@needs("month_end.approve")
def send_again(period: str, tenant_id: int):
    """Send the frozen files again after a failed send, in the background. Nothing is rebuilt."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    if refused := delivery.not_sending_to(t):
        flash(refused, "error")
        return _review_url(t["id"], period, "approve")
    with transaction(g.db, immediate=True):
        if month_end.state_of(g.db, t["id"], period) != "approved":
            abort(400)
        month_end.queue_approval(g.db, t, period, g.user["username"], send_only=True)
    return _review_url(t["id"], period, "approve")


@bp.post("/reporting/<period>/<int:tenant_id>/arrived")
@needs("month_end.approve")
def arrived(period: str, tenant_id: int):
    """The email that couldn't be confirmed did arrive: the month is Sent, and nothing is sent again."""
    period = _period_or_404(period)
    t = tenant_or_404(tenant_id)
    if tasks.pending(g.db, month_end.approval_key(t["id"], period)):
        flash("It's being sent again right now.", "error")
    elif month_end.arrived(g.db, t, period, g.user["username"]):
        flash("Marked as sent.", "success")
    return _review_url(t["id"], period, "approve")


# -- Recommendations and notes ----------------------------------------------------------------------


def _back_to_review(tenant_id: int, anchor: str):
    period = request.form.get("period", "")
    return _review_url(tenant_id, period if month_end.valid_period(period) else period_now(), anchor)


def _target(value: str) -> str | None:
    value = (value or "").strip()
    if value and not month_end.valid_period(value):
        abort(400)
    return value or None


@bp.post("/tenants/<int:tenant_id>/report-actions")
@needs("month_end.review")
def add_action(tenant_id: int):
    t = tenant_or_404(tenant_id)
    title = request.form.get("title", "").strip()[:300]
    detail = request.form.get("detail", "").strip()[:1000]
    rule_key = request.form.get("rule_key", "").strip()[:100] or None
    if rule_key and not title:  # picked from the suggested projects and quick fixes: their wording
        found = next((s for s in month_end.suggestions(g.db, t) if s["rule_key"] == rule_key), None)
        if found is None:
            abort(400)
        title, detail = found["title"], detail or found["detail"]
    if not title:
        flash("Write the recommendation first.", "error")
        return _back_to_review(t["id"], "actions")
    with transaction(g.db):
        month_end.add_action(
            g.db,
            t["id"],
            title,
            detail,
            g.user["username"],
            rule_key=rule_key,
            target_month=_target(request.form.get("target_month", "")),
        )
        audit(g.db, g.user["username"], "report_action_added", t["id"], rule_key or "custom")
    return _back_to_review(t["id"], "actions")


@bp.post("/tenants/<int:tenant_id>/first-report/plan")
@needs("month_end.review", "reports.security")
def plan_first_steps(tenant_id: int):
    """When the MSP plans to do the first things in the client's first report: one recommendation for each with a month
    picked, in the report's own words. Goes back to the review (``period``) or the email (``schedule``) it came from."""
    t = tenant_or_404(tenant_id)
    period = request.form.get("period", "")
    period = period if month_end.valid_period(period) else period_now()
    added = 0
    with transaction(g.db, immediate=True):  # so a second press finds the first one's plans
        for step in month_end.first_plan(g.db, t, period):
            target = _target(request.form.get(f"when-{step['check']}", ""))
            if target and step["check"] and not step["planned"]:
                month_end.add_action(
                    g.db, t["id"], step["title"], "", g.user["username"], rule_key=step["check"], target_month=target
                )
                audit(g.db, g.user["username"], "report_action_added", t["id"], step["check"])
                added += 1
    flash(
        "Added to the report." if added else "Pick a month for at least one of them.", "success" if added else "error"
    )
    schedule_id = request.form.get("schedule", "")
    if schedule_id.isdigit() and can_open("email.preview_schedule", schedule_id=int(schedule_id), tenant=t["id"]):
        return redirect(url_for("email.preview_schedule", schedule_id=int(schedule_id)))
    return _review_url(t["id"], period, "first-report")


def _action_or_404(action_id: int):
    a = g.db.execute("SELECT * FROM report_actions WHERE id = ?", (action_id,)).fetchone()
    if a is None:
        abort(404)
    tenant_or_404(a["tenant_id"])
    return a


@bp.post("/report-actions/<int:action_id>")
@needs("month_end.review")
def update_action(action_id: int):
    a = _action_or_404(action_id)
    op = request.form.get("op", "save")
    with transaction(g.db):
        if op in ("up", "down"):
            month_end.move_action(g.db, a, -1 if op == "up" else 1)
        elif op == "delete":
            g.db.execute("DELETE FROM report_actions WHERE id = ?", (a["id"],))
        else:
            status = request.form.get("status", "")
            if status not in month_end.ACTION_STATUSES:
                abort(400)
            month_end.update_action(g.db, a, status, _target(request.form.get("target_month", "")))
        audit(
            g.db,
            g.user["username"],
            f"report_action_{'moved' if op in ('up', 'down') else op + 'd'}"
            if op != "save"
            else "report_action_updated",
            a["tenant_id"],
            str(a["id"]),
        )
    return _back_to_review(a["tenant_id"], "actions")


@bp.post("/tenants/<int:tenant_id>/finding-notes")
@needs("month_end.review")
def add_note(tenant_id: int):
    t = tenant_or_404(tenant_id)
    rule_key = request.form.get("rule_key", "").strip()[:100]
    body = request.form.get("body", "").strip()[:2000]
    visibility = request.form.get("visibility", "")
    if not rule_key or visibility not in month_end.VISIBILITY:
        abort(400)
    if not body:
        flash("Write the note first.", "error")
        return _back_to_review(t["id"], f"check-{rule_key}")
    with transaction(g.db):
        g.db.execute(
            "INSERT INTO finding_notes (tenant_id, rule_key, subject, body, visibility, created_by,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                t["id"],
                rule_key,
                request.form.get("subject", "").strip()[:300],
                body,
                visibility,
                g.user["username"],
                utcnow(),
            ),
        )
        # The note itself can name the client's people, so the log says only where and who can see it.
        audit(g.db, g.user["username"], "finding_note_added", t["id"], f"{rule_key} ({visibility})")
    return _back_to_review(t["id"], f"check-{rule_key}")


@bp.post("/finding-notes/<int:note_id>/delete")
@needs("month_end.review")
def delete_note(note_id: int):
    n = g.db.execute("SELECT * FROM finding_notes WHERE id = ?", (note_id,)).fetchone()
    if n is None:
        abort(404)
    tenant_or_404(n["tenant_id"])
    with transaction(g.db):
        g.db.execute("DELETE FROM finding_notes WHERE id = ?", (n["id"],))
        audit(g.db, g.user["username"], "finding_note_removed", n["tenant_id"], f"{n['rule_key']} ({n['visibility']})")
    return _back_to_review(n["tenant_id"], f"check-{n['rule_key']}")
