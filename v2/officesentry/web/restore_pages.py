"""Settings > Backups > Restore: what a copy would bring back and take away, asking for it, and the list to finish
afterwards. The worker does all of it (``restoring.py``); these pages show what it says and take the request.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import (
    backup_copies,
    carry_over,
    delivery,
    domain_lookups,
    gate,
    outside_services,
    restoring,
    sso,
    system_health,
    tasks,
)
from ..autotask import DESK as AUTOTASK
from ..db import audit, latest_version, transaction, utcnow
from ..text import plural
from .access import needs
from .auth import start_again
from .confirm import confirm_first
from .current import app_config

bp = Blueprint("restore", __name__, url_prefix="/admin/backups")

WAY_IN = "restore_way_in"  # the cookie of the browser a restore was asked from
WAY_IN_FOR = timedelta(hours=1)  # after it's done
WORD = "restore"  # typed, so that nobody does this with a stray click


def copy_named(name: str) -> dict | None:
    """One of the copies the worker told of, with ``safety`` on what a restore replaced."""
    told = backup_copies.published(g.db) or {}
    for c in told.get("safety") or []:
        if c["name"] == name:
            return {**c, "safety": True}
    here = next((c for c in told["copies"] if c["name"] == name), None) if told else None
    there = next((c for c in (told.get("cloud") or {}).get("copies") or [] if c["name"] == name), None)
    if here and here.get("state") == backup_copies.OK:
        return here
    return {**there, "from_cloud": True} if there else None


def _copy_or_404(name: str) -> dict:
    copy = None if g.public_demo else copy_named(name)
    if copy is None:
        abort(404)
    return copy


def _look(name: str) -> tuple[object, dict | None]:
    """The worker's last look into the copy, when it's recent enough to go by: the task, and what it found."""
    task = tasks.latest(g.db, restoring.look_key(name))
    if task is None or (task["finished_at"] and _older(task["finished_at"], restoring.LOOK_COUNTS)):
        return None, None
    found = json.loads(task["result"]) if task["status"] == "succeeded" and task["result"] else None
    return task, found


def _older(stamp, than: timedelta) -> bool:
    """Whether ``stamp`` is longer ago than ``than``. One that isn't a time, in a file anyone on the server can
    write, is."""
    try:
        return datetime.now(UTC) - datetime.fromisoformat(stamp) > than
    except (TypeError, ValueError):
        return True


@bp.get("/restore/<name>")
@needs("system.manage", kind="admin")
def choose(name: str):
    copy = _copy_or_404(name)
    task, found = _look(name)
    return render_template(
        "backup_restore.html",
        copy=copy,
        looking=task is not None and task["status"] in tasks.PENDING,
        progress=task["progress"] if task else None,
        problem=task["error"] if task and task["status"] == "failed" else None,
        found=found,
        updating=restoring.updating(app_config().data_dir),
        db_version=latest_version(),
        worker=system_health.check_worker(g.db, app_config(), datetime.now(UTC)),
        size=system_health.size_text,
    )


@bp.post("/restore/<name>/look")
@needs("system.manage", kind="admin")
def look(name: str):
    copy = _copy_or_404(name)
    with transaction(g.db):
        restoring.look_into(g.db, name, _why(copy, carry_over.LOST), g.user["username"])
    return redirect(url_for("restore.choose", name=name))


@bp.get("/restore/<name>/progress")
@needs("system.manage", kind="admin")
def progress(name: str):
    return jsonify(done=tasks.pending(g.db, restoring.look_key(name)) is None)


def _why(copy: dict, chosen: str | None) -> str | None:
    if copy.get("safety"):
        return carry_over.UNDO
    return chosen if chosen in (carry_over.LOST, carry_over.BROKE_IN) else None


def _typed_right() -> bool:
    return request.form.get("word", "").strip().lower() == WORD


@bp.post("/restore/<name>")
@needs("system.manage", kind="admin")
@confirm_first("restore a backup", when=_typed_right)
def start(name: str):
    copy, cfg = _copy_or_404(name), app_config()
    back = redirect(url_for("restore.choose", name=name))
    why, (_, found) = _why(copy, request.form.get("why")), _look(name)
    if found is None:
        return back  # looked into too long ago: once more, so that what it says is still so
    if not _typed_right() or why is None:
        flash(f"Say why you're restoring, and type {WORD}.", "error")
        return back
    if system_health.check_worker(g.db, cfg, datetime.now(UTC)).status != "ok":
        flash("The background worker isn't running, and it's what restores a copy. Start it first.", "error")
        return back
    deleted = {c["id"] for c in found["deleted"]}
    bring_back = deleted & set(request.form.getlist("bring_back", type=int))
    try:
        way_in = secrets.token_urlsafe(32)
        restoring.ask(cfg, name, why, g.user["username"], bring_back, _digest(way_in))
    except restoring.Problem as exc:
        flash(str(exc), "error")
        return back
    audit(g.db, g.user["username"], "backup_restore_requested", detail=f"The copy from {copy['made_at']}")
    answer = redirect(url_for("restore.restoring_now"))
    answer.set_cookie(
        WAY_IN,
        way_in,
        max_age=6 * 3600,
        path=url_for("restore.restoring_now"),
        secure=cfg.secure_cookies,
        httponly=True,
        samesite="Strict",
    )
    return answer


def _digest(way_in: str) -> str:
    return hashlib.sha256(way_in.encode()).hexdigest()


@bp.get("/restoring")
def restoring_now():
    """Where the browser that asked waits: how far it is, then on to the list. It's open to anyone, since everyone is
    signed out meanwhile, and says nothing. After a break-in nobody's password works any more, so the browser that
    asked, and gave a password and code for it, gets to choose a new one here."""
    outcome = restoring.read(app_config().data_dir)
    if g.user is not None and g.user["role"] == "admin" and restoring.busy(app_config().data_dir):
        return render_template("backup_restoring.html", steps=steps(outcome))
    if (user := _comes_back(outcome)) is not None:
        return start_again(user["id"], url_for("restore.restored"))
    return redirect(url_for("restore.restored"))


def _comes_back(outcome: dict):
    """The Administrator who asked, when this is their browser and every password was reset."""
    kept = _digest(request.cookies.get(WAY_IN, ""))
    if (
        g.user is not None
        or outcome.get("state") != restoring.DONE
        or outcome.get("reset") is not True
        or _older(outcome.get("finished_at"), WAY_IN_FOR)
        or not hmac.compare_digest(kept.encode(), str(outcome.get("way_in")).encode("utf-8", "replace"))
    ):
        return None
    user = g.db.execute("SELECT * FROM users WHERE username = ?", (outcome.get("by"),)).fetchone()
    # Only while they have no password: once one is chosen, it's the only way in.
    chooses = user is not None and user["must_change_password"] and not sso.has_password(user) and not user["disabled"]
    return user if chooses else None


# -- Afterwards ----------------------------------------------------------------------------------------------------


def _connected() -> list[outside_services.Service]:
    """The services with a key, which send each client's details to the company it's matched to."""
    rows = g.db.execute("SELECT DISTINCT service FROM service_keys ORDER BY service").fetchall()
    return [outside_services.SERVICES[r["service"]] for r in rows if r["service"] in outside_services.SERVICES]


@bp.get("/restored")
@needs("system.manage", kind="admin")
def restored():
    cfg = app_config()
    # While emails are held back there's always a way to turn them on, even if the restore wasn't from here (the
    # command removes the outcome) or a later one failed.
    outcome, holding = restoring.read(cfg.data_dir), gate.holding(cfg.data_dir)
    if g.public_demo or not (outcome or holding):
        abort(404)
    if restoring.busy(cfg.data_dir):
        return redirect(url_for("restore.restoring_now"))
    worked = outcome.get("state") == restoring.DONE
    said = (outcome.get("said") or {}) if worked else {}  # one that failed changed nothing
    came_back = [
        u
        for name in said.get("disabled") or []
        if (u := g.db.execute("SELECT id, username, disabled FROM users WHERE username = ?", (name,)).fetchone())
    ]
    safety = copy_named(outcome.get("safety") or "")
    return render_template(
        "backup_restored.html",
        outcome=outcome,
        worked=worked,
        said=said,
        reset=worked and outcome.get("reset") is True,
        undone=outcome.get("why") == carry_over.UNDO,
        came_back=came_back,
        holding=holding,
        lookups=domain_lookups.enabled(g.db),
        sign_ins=_sign_ins(),
        due=delivery.came_due(g.db, cfg),
        safety=safety,
        services=_connected() if worked else [],
        autotask=AUTOTASK.connected(AUTOTASK.settings(g.db)),
    )


def _sign_ins() -> dict:
    task = tasks.latest(g.db, restoring.SIGN_INS)
    if task is None:
        return {}
    result = json.loads(task["result"]) if task["result"] else {}
    return {"pending": task["status"] in tasks.PENDING, "progress": task["progress"], "error": task["error"], **result}


@bp.get("/restored/progress")
@needs("system.manage", kind="admin")
def restored_progress():
    return jsonify(done=tasks.pending(g.db, restoring.SIGN_INS) is None)


@bp.post("/restored/finish")
@needs("system.manage", kind="admin")
@confirm_first("turn emails, alerts and tickets back on", when=lambda: request.form.get("access") == "1")
def finish():
    cfg = app_config()
    if g.public_demo or not gate.holding(cfg.data_dir):
        abort(404)
    if request.form.get("access") != "1":
        flash("Look over who has access first, and tick that you have.", "error")
        return redirect(url_for("restore.restored"))
    send = set(request.form.getlist("send", type=int))
    due = delivery.came_due(g.db, cfg)
    with transaction(g.db):
        for s in due:
            if s["id"] not in send:
                delivery.count_as_sent(g.db, s, cfg.timezone)
        sent = plural(len([s for s in due if s["id"] in send]), "report")
        audit(g.db, g.user["username"], "restore_looked_over", detail=f"{sent} that came due sent now")
    gate.let_go(cfg.data_dir)
    flash("Emails, alerts and tickets are back on.", "success")
    return redirect(url_for("backups.index"))


def steps(outcome: dict) -> dict:
    """How far a restore is, for the page everyone sees meanwhile. Nothing in it says who, or whose data."""
    # A new server has no data of its own to make a safety copy of (new_server.py).
    every = [s for s in restoring.STEPS if s[0] != "safety" or not outcome.get("new_server")]
    keys = [key for key, _ in every]
    at = keys.index(outcome["step"]) if outcome.get("step") in keys else -1
    return {
        "started_at": outcome.get("started_at") or outcome.get("asked_at"),
        "waiting": at < 0,
        "stuck": outcome.get("state") == restoring.RUNNING and _older(outcome.get("beat") or utcnow(), restoring.STALE),
        "list": [
            {"title": title, "state": "done" if n < at else "current" if n == at else ""}
            for n, (_, title) in enumerate(every)
        ],
    }
