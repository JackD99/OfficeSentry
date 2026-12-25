"""A client's grade: the letter, how it's worked out, what was done about it, what else is said about the client,
twelve months of history and the comparison with the other clients this person sees (``grades.py``). And, on an install
from before grades counted more (``grade_rules.py``), which clients' grades that changes, and the button that starts it.
Staff only; a client reads its grade in the monthly review."""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, flash, g, redirect, render_template, url_for

from .. import grade_rules, grades, standards
from ..checks import RULES
from ..db import audit, transaction
from ..findings import may_miss
from ..reports import our_standard, precomputed, summary
from ..reports.monthly_review import build, rollup_row, setting
from ..severity import PROBLEMS
from .access import can, needs, opens_on, tenant_or_404, visible_tenants

bp = Blueprint("grade", __name__)

# Which report area each comparison figure belongs to: a figure the person can't open on this client stays out.
FIGURE_AREAS = {"grade": "reports.security", "severe": "reports.security", "score": "reports.tenant"}
FIGURE_AREAS |= {"waste": "reports.tenant", "mfa": "reports.identity"}


@bp.app_context_processor
def _notice() -> dict:
    """``grades_waiting()`` for the one line that asks whoever may start it to look first (``_grades_waiting.html``)."""
    return {"grades_waiting": lambda: can("settings.manage") and grade_rules.waiting(g.db)}


def held_to(tenant):
    """How a client stands against our standard, or None when it isn't held to one."""
    if not standards.of_clients(g.db, [tenant["id"]]):
        return None
    return our_standard.build(g.db, [tenant], opens=opens_on).rows[0]


def story(tenant, report) -> str:
    """The client in one sentence, from its monthly review: its grade and what holds it there, and our standard. ""
    before anything was checked, or for someone who doesn't see its findings."""
    if not report.ran or not can("reports.security", tenant["id"]):
        return ""
    return grades.story(report.graded, tenant["name"], held_to(tenant))


@bp.get("/tenants/<int:tenant_id>/grade")
@needs("reports.security", kind="staff")
def page(tenant_id: int):
    t = tenant_or_404(tenant_id)
    now = datetime.now(UTC)
    report = build(g.db, t, now)
    graded = report.graded if report.ran else grades.assess(g.db, t, now)
    standard = held_to(t)
    months = grades.history(g.db, t["id"], graded, now)
    first = next((m for m in months if m.letter and not m.current), None)
    grades.rows(g.db, [t], graded={t["id"]: graded})  # keeps the stored row (the header's badge) current
    rollup_row(g.db, t, cached=True)  # this client's figures for the comparison, as the lists show them
    others = [o["id"] for o in visible_tenants(g.db, g.user) if o["id"] != t["id"] and o["enabled"]]
    comparison = grades.comparison(g.db, t["id"], graded.letter, others, can)
    if comparison:
        comparison.figures = [f for f in comparison.figures if can(FIGURE_AREAS[f.key], t["id"])]
    score = {k.key: k for k in report.kpis}.get("secure_score.pct") if can("reports.tenant", t["id"]) else None
    return render_template(
        "tenant_grade.html",
        tenant=t,
        graded=graded,
        story=grades.story(graded, t["name"], standard),
        progress=report.progress,
        standard=standard,
        verdict=summary.monthly(report, framed=False).verdict if report.ran else None,
        score=score,
        months=months,
        caveat=may_miss(g.db, grades.month_end(first.month)) if first else "",
        trend=grades.trend(months, graded, now),
        comparison=comparison,
        currency=setting(g.db, "currency", "GBP"),
        others=len(others),
        min_peers=grades.MIN_PEERS,
        parts=grades.PARTS,
        ungraded=sorted(grades.UNGRADED),
        titles={r.key: r.title for r in RULES},
        grade_of={s: grades.SEVERITY_GRADE[s] for s in PROBLEMS},
    )


@bp.get("/grades/change")
@needs("reports.security", kind="staff")
def change():
    """Every client this person sees whose grade changes once grades count more, and why, before any client sees it."""
    since = grade_rules.since(g.db)
    if since is None:
        return redirect(url_for("tenants.dashboard"))  # an install that never graded by the old rules
    tenants = [t for t in visible_tenants(g.db, g.user) if can("reports.security", t["id"])]
    found, pending = precomputed.ready(g.db, tenants, (grades.KIND,), precomputed.ROWS_WAIT)
    rows = list(grades.rows(g.db, found).values())
    changes = [r for r in rows if r.changes]
    changes.sort(key=lambda r: (r.before_and_now[0] or "", r.tenant["name"].lower()))
    return render_template(
        "grades_change.html",
        since=since,
        changes=changes,
        graded=sum(1 for r in rows if r.letter),
        pending=len(pending),
        shown=grades.shown_to_clients(g.db),
        starts=can("settings.manage"),
    )


@bp.post("/grades/change")
@needs("settings.manage", kind="staff")
def start():
    with transaction(g.db):
        started = grade_rules.start(g.db)
        if started:
            audit(g.db, g.user["username"], "grades_count_more", detail="Every client is graded by the new rules")
    flash("Grades now count every serious security problem. Months you already approved stay as they are.", "success")
    return redirect(url_for("grade.change"))
