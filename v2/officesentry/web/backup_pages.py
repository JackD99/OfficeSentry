"""Settings > Backups: are they working, which copies are there, back up now, and when and how many to keep.

The page shows what the worker published (``backup_copies.published``) and queues work for it: the portal never
makes, reads or offers a copy for download itself, because a backup holds every client's data.
"""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .. import backup_copies, backups, nightly_backup, schedule, system_health
from ..db import audit, transaction
from ..text import plural
from .access import needs
from .auth import confirm_password

bp = Blueprint("backups", __name__, url_prefix="/admin")

EVERY = {1: "Every night", 2: "Twice a day", 4: "Four times a day"}
WHY = {"scheduled": "", "asked": "Made by hand", "command": "Made by a command on the server"}
STATES = {
    backup_copies.OK: ("ok", "Good"),
    backup_copies.CHANGED: ("bad", "Changed since it was made"),
    backup_copies.MISSING: ("bad", "Gone from the server"),
}


def _cfg():
    return current_app.extensions["officesentry.config"]


def _waiting() -> bool:
    return (
        g.db.execute("SELECT 1 FROM tasks WHERE kind = 'backup' AND status IN ('queued', 'running')").fetchone()
        is not None
    )


def _chosen(expr: str) -> tuple[int | None, str]:
    """A schedule as the form has it: how many times a day (None for one the form can't make) and the first."""
    if not backup_copies.EVERY_DAY.fullmatch(expr or ""):
        return None, "03:30"
    minute, hours = expr.split()[:2]
    hours = sorted(int(h) for h in hours.split(","))
    first = f"{hours[0]:02}:{int(minute):02}"
    return (len(hours) if _expression(len(hours), first) == _tidy(expr) else None), first


def _tidy(expr: str) -> str:
    minute, hours, *rest = expr.split()
    return " ".join([str(int(minute)), ",".join(str(h) for h in sorted(int(h) for h in hours.split(","))), *rest])


def _expression(times: int, first: str) -> str | None:
    """``times`` a day from ``first`` (HH:MM), as cron, or None when that isn't what the form sends."""
    try:
        at = datetime.strptime(first, "%H:%M")
    except ValueError:
        return None
    if times not in EVERY:
        return None
    hours = sorted((at.hour + n * 24 // times) % 24 for n in range(times))
    return f"{at.minute} {','.join(map(str, hours))} * * *"


@bp.get("/backups")
@needs("system.manage")
def index():
    cfg, now = _cfg(), datetime.now(UTC)
    told = backup_copies.published(g.db) or {"copies": [], "others": [], "last": {}, "signed": False}
    expr, keep = backup_copies.cron(g.db, cfg), backup_copies.keep(g.db, cfg)
    times, first = _chosen(expr)
    jobs = {k: j for k, j in backups.read_status(cfg.data_dir).items() if not j.get("off")}
    alive = system_health.check_worker(g.db, cfg, now)
    return render_template(
        "backups.html",
        check=system_health.check_backup(g.db, cfg, now),
        worker=alive,
        copies=sorted(told["copies"], key=lambda c: c.get("made_at") or "", reverse=True),
        others=told.get("others") or [],
        signed=told.get("signed"),
        newest=next(iter(backup_copies.good(told)), None),
        offsite=jobs.get("offsite"),
        tested=jobs.get("restore_check"),
        next_at=schedule.iso(schedule.next_fire(expr, cfg.timezone, now)) if expr else None,
        expr=expr,
        when=backup_copies.when(expr) if expr else None,
        times=times,
        first=first,
        keep=keep,
        keep_asked=backup_copies.KEEP_ASKED,
        keep_choices=sorted({*backup_copies.KEEP_CHOICES, keep}),
        every=EVERY,
        states=STATES,
        why=WHY,
        waiting=_waiting(),
        size=system_health.size_text,
        timezone=cfg.timezone,
    )


@bp.post("/backups/now")
@needs("system.manage")
def now():
    with transaction(g.db):
        if not _waiting():
            nightly_backup.back_up_now(g.db, g.user["username"])
            audit(g.db, g.user["username"], "backup_requested")
    return redirect(url_for("backups.index"))


@bp.get("/backups/progress")
@needs("system.manage")
def progress():
    """Asked by the page while a backup is being made, to show the new copy when it's there."""
    return jsonify(done=not _waiting())


@bp.post("/backups/schedule")
@needs("system.manage", kind="admin")
def save():
    if g.public_demo:
        abort(404)
    expr = _expression(request.form.get("times", type=int), request.form.get("first", ""))
    keep = request.form.get("keep", type=int)
    old_expr, old_keep = backup_copies.cron(g.db, _cfg()), backup_copies.keep(g.db, _cfg())
    if keep != old_keep and keep not in backup_copies.KEEP_CHOICES:
        keep = None
    if expr is None or keep is None:
        flash("Choose how often, a time and how many copies to keep.", "error")
        return redirect(url_for("backups.index"))
    if not confirm_password():
        return redirect(url_for("backups.index") if g.user else url_for("auth.login"))
    changed = []
    if not old_expr or expr != _tidy_or(old_expr):
        changed.append(f"backs up {backup_copies.when(expr)}")
    if keep != old_keep:
        changed.append(f"keeps {plural(keep, 'copy', 'copies')} (was {old_keep})")
    with transaction(g.db):
        backup_copies.store_setting(g.db, backup_copies.CRON, expr)
        backup_copies.store_setting(g.db, backup_copies.KEEP, str(keep))
        if changed:
            audit(g.db, g.user["username"], "backup_schedule_updated", detail="; ".join(changed))
    flash("Backup schedule saved." if changed else "Nothing changed.", "success")
    return redirect(url_for("backups.index"))


def _tidy_or(expr: str) -> str:
    return _tidy(expr) if backup_copies.EVERY_DAY.fullmatch(expr) else expr
