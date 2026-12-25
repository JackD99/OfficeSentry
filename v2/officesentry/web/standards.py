"""Our own standards: the settings pages, and one client's page against its own (``standards.py``,
``reports/our_standard.py``). Every client side by side is in ``across.py``.

Who may do what: a standard is given to client groups and says what every client in them is judged by, so only
somebody who manages client groups (``access.manages_groups``) makes, changes or deletes one. Everybody on the team
who sees a client's findings sees how it stands. Clients never open these pages.
"""

from __future__ import annotations

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import capabilities, grades, own_checks, standards, tenant_groups
from ..db import audit, transaction
from ..reports import our_standard
from ..reports.summary import possessive
from ..text import plural
from .access import manages_groups, needs, opens_on, refused, tenant_or_404
from .own_checks import can_make

bp = Blueprint("standards", __name__)


def _manages_or_403() -> None:
    if not manages_groups():
        refused("our standards")
        abort(403)


def _standard_or_404(standard_id: int) -> standards.Standard:
    _manages_or_403()
    found = standards.get(g.db, standard_id)
    if found is None:
        abort(404)
    return found


@bp.get("/admin/standards")
@needs("clients.manage")
def index():
    _manages_or_403()
    kept = standards.every(g.db)
    held_to = standards.of_clients(g.db, [r["id"] for r in _clients()])
    return render_template(
        "standards.html",
        standards=kept,
        clients={s.id: sum(1 for held in held_to.values() if s in held) for s in kept},
        without=len(_clients()) - len(held_to),
        starter=len(standards.STARTER),
    )


def _clients() -> list:
    return g.db.execute("SELECT id FROM tenants WHERE archived_at IS NULL").fetchall()


def _areas() -> list[tuple[str, list]]:
    """Every check by its area, each with the licences it needs, in words."""
    out: dict[str, list] = {}
    for rule in standards.RULES:
        out.setdefault(rule.category, []).append((rule, " and ".join(capabilities.label(n) for n in rule.needs)))
    if ours := [(c, "") for c in _ours() if can_make(c.report)]:
        out[our_standard.OWN_AREA] = ours
    return list(out.items())


def _ours() -> list:
    return own_checks.every(g.db)


def _ticked(standard: standards.Standard | None) -> list[str]:
    """The checks ticked on the form. One of our own that the person can't open isn't on it, so it stays as it was."""
    closed = {c.key for c in _ours() if not can_make(c.report)}
    kept = closed & standard.checks if standard else set()
    return [*(k for k in request.form.getlist("checks") if k not in closed), *kept]


def _form(
    name: str, checks, groups, in_reviews: bool = False, standard: standards.Standard | None = None, problem: str = ""
):
    """The one page a standard is made and changed on. Nothing is kept until it's saved."""
    every = standards.every(g.db)
    page = render_template(
        "standard_edit.html",
        standard=standard,
        name=name,
        checks=checks,
        groups=groups,
        in_reviews=in_reviews,
        areas=_areas(),
        starter=standards.STARTER,
        closed=sum(not can_make(c.report) for c in _ours() if c.key in checks),
        all_groups=tenant_groups.all_groups(g.db),
        elsewhere={gid: s.name for s in every if s != standard for gid, _ in s.groups},
        problem=problem,
    )
    return page, 400 if problem else 200


@bp.route("/admin/standards/new", methods=["GET", "POST"])
@needs("clients.manage")
def new():
    """Starts from the suggestion, from another standard (``?copy=``) or, with ``?empty=1``, from nothing."""
    _manages_or_403()
    if request.method == "POST":
        return _save(None)
    copied = standards.get(g.db, request.args.get("copy", 0, type=int))
    if copied:
        return _form("", copied.checks, set())
    if request.args.get("empty"):
        return _form("", set(), set())
    return _form("" if standards.any_kept(g.db) else standards.STARTER_NAME, set(standards.STARTER), set())


@bp.route("/admin/standards/<int:standard_id>", methods=["GET", "POST"])
@needs("clients.manage")
def edit(standard_id: int):
    found = _standard_or_404(standard_id)
    if request.method == "POST":
        return _save(found)
    return _form(found.name, found.checks, {gid for gid, _ in found.groups}, found.in_reviews, found)


def _save(standard: standards.Standard | None):
    chosen = {int(x) for x in request.form.getlist("groups") if x.isdecimal()}
    in_reviews = request.form.get("in_reviews") == "1"
    standard_id = standard.id if standard else None
    with transaction(g.db):
        name, checks, problem = standards.clean(g.db, request.form.get("name", ""), _ticked(standard), standard_id)
        if not problem:
            _, said = standards.save(g.db, standard_id, name, checks, chosen, g.user["username"], in_reviews)
            if said:
                audit(g.db, g.user["username"], "standard_updated" if standard else "standard_created", detail=said)
    if problem:
        return _form(name, checks, chosen, in_reviews, standard, problem)
    text = f"Saved “{name}” with {plural(len(checks), 'check')}."
    flash(text + ("" if chosen else " It isn't for any client group yet, so no client is held to it."), "success")
    return redirect(url_for("standards.index"))


@bp.post("/admin/standards/<int:standard_id>/delete")
@needs("clients.manage")
def delete(standard_id: int):
    found = _standard_or_404(standard_id)
    with transaction(g.db):
        standards.remove(g.db, found.id)
        audit(g.db, g.user["username"], "standard_deleted", detail=found.name)
    flash(f"Deleted “{found.name}”. Its clients, their findings and their accepted risks are as they were.", "success")
    return redirect(url_for("standards.index"))


@bp.get("/tenants/<int:tenant_id>/standard")
@needs("reports.security", kind="staff")
def client(tenant_id: int):
    """One client against what it was promised."""
    tenant = tenant_or_404(tenant_id)
    found = our_standard.build(g.db, [tenant], opens=opens_on)
    graded = grades.assess(g.db, tenant)
    return render_template(
        "tenant_standard.html",
        tenant=tenant,
        row=found.rows[0],
        story=grades.story(graded, tenant["name"], found.rows[0]) if graded.letter else "",
        since=found.since,
        manages=manages_groups(),
        in_review=bool(standards.in_review(g.db, tenant_id)),
    )


@bp.post("/tenants/<int:tenant_id>/standard/review")
@needs("reports.security", "month_end.review", kind="staff")
def in_review(tenant_id: int):
    """Put this one client's result in its monthly review, or take it out, whatever its standard says."""
    tenant = tenant_or_404(tenant_id)
    show = request.form.get("show") == "1"
    with transaction(g.db):
        if standards.show_in_review(g.db, tenant_id, show, g.user["username"]):
            said = "shown" if show else "not shown"
            audit(g.db, g.user["username"], "client_standard_in_review", tenant_id, f"Our standard: {said}")
    flash(
        f"{possessive(tenant['name'])} monthly review now says how it stands against what you promised."
        if show
        else f"{possessive(tenant['name'])} monthly review doesn't mention its standard.",
        "success",
    )
    return redirect(url_for("standards.client", tenant_id=tenant_id))
