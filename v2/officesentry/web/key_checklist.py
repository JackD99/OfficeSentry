"""Settings → Something's wrong → Replace every key (``officesentry.key_checklist``). Administrators only."""

from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import key_checklist
from .access import needs

bp = Blueprint("key_checklist", __name__, url_prefix="/admin/trouble/keys")


@bp.get("")
@needs("settings.manage", kind="admin")
def index():
    checklist = key_checklist.current(g.db)
    lines = key_checklist.lines(g.db, checklist) if checklist else []
    return render_template(
        "key_checklist.html",
        checklist=checklist,
        reasons=key_checklist.REASONS,
        groups=[(*key_checklist.GROUPS[k], [x for x in lines if x.step.group == k]) for k in key_checklist.GROUPS],
        left=sum(x.state == "open" for x in lines),
        total=len(lines),
        past=key_checklist.past(g.db),
    )


def _back(key: str = ""):
    return redirect(url_for("key_checklist.index", _anchor=key or None))


@bp.post("/start")
@needs("settings.manage", kind="admin")
def start():
    try:
        key_checklist.start(g.db, request.form.get("reason", ""), g.user["username"])
    except key_checklist.ChecklistError as exc:
        flash(str(exc), "error")
    return _back()


@bp.post("/mark")
@needs("settings.manage", kind="admin")
def mark():
    key = request.form.get("step", "")
    try:
        key_checklist.mark(g.db, key, request.form.get("state", ""), g.user["username"])
    except key_checklist.ChecklistError as exc:
        flash(str(exc), "error")
        return _back()
    return _back(key)


@bp.post("/finish")
@needs("settings.manage", kind="admin")
def finish():
    try:
        whole = key_checklist.finish(g.db, g.user["username"])
    except key_checklist.ChecklistError as exc:
        flash(str(exc), "error")
    else:
        flash("Every key is replaced." if whole else "Closed, with some keys not replaced.", "success")
    return _back()
