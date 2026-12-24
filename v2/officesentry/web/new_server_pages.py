"""Setup > Restore from a backup: a new, empty server brings everything back from cloud storage (``new_server.py``).

Nobody can sign in here yet. These pages open as the first-admin page does: to the browser that gave the setup code
from this server's own output, while there's no account and no client. They take the storage's key and the recovery
key, so they also want a connection nobody can listen in on. What's typed goes to the worker, sealed, and never back
to the browser.

Once the copy is in place the accounts are the copy's, and people sign in as they did. After a break-in nobody's
password works. Then ``now`` asks the browser that did all this, known by a cookie of its own for an hour, which
Administrator it is. That account chooses a password, once.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from flask import Blueprint, current_app, flash, g, jsonify, redirect, render_template, request, session, url_for

from .. import address_check, backup_signing, cloud_backups, new_server, restoring, sso, system_health, tasks
from ..config import setup_token
from ..db import audit, latest_version, transaction
from .auth import start_again
from .restore_pages import _older, steps

bp = Blueprint("new_server", __name__, url_prefix="/setup/restore")

WAY_IN = "new_server_way_in"
WAY_IN_FOR = timedelta(hours=1)  # after it's done
FIELDS = ("endpoint", "bucket", "region", "key_id", "check")


def _cfg():
    return current_app.extensions["officesentry.config"]


def _vault():
    return current_app.extensions["officesentry.vault"]


@bp.before_request
def _only_for_setup():
    """Before every page here but ``now``, which outlives the setup code."""
    g.private = _nobody_listens()
    if request.endpoint == "new_server.now":
        return None
    if g.public_demo or new_server.used(g.db):
        return redirect(url_for("auth.login"))
    if not _has_code():
        return redirect(url_for("auth.setup"))  # which asks for it
    if not g.private and request.method == "POST":
        return redirect(url_for("new_server.storage"))
    return None


def _has_code() -> bool:
    return hmac.compare_digest(session.get("setup_token", "").encode(), setup_token(_cfg().data_dir).encode())


def _nobody_listens() -> bool:
    """Whether what's typed here is safe on its way: over https (the session's cookie only comes back over that, unless
    somebody turned it off), or on this very computer."""
    return _cfg().secure_cookies or request.is_secure or request.host.rsplit(":", 1)[0] in address_check.LOCAL


# -- The storage, and what's in it ---------------------------------------------------------------------------------


@bp.get("/")
def storage():
    return _storage_page({k: "" for k in FIELDS})


def _storage_page(form: dict) -> str:
    form = {**form, "endpoint": form["endpoint"].partition("?")[0]}  # a SAS token pasted with it isn't sent back
    return render_template("new_server.html", form=form, private=g.private)


@bp.post("/")
def look():
    typed = {k: request.form.get(k, "").strip() for k in FIELDS}
    fields, secret = cloud_backups.filled_in(typed, request.form.get("secret", "").strip())
    check = typed["check"].removeprefix("Signature check:").strip()
    problem = cloud_backups.storage_problem(fields, secret, reading=True)
    if not problem and check:
        try:
            backup_signing.Checker([check])
        except backup_signing.SigningKeyError:
            problem = "That isn't a signature check. It's 44 letters, numbers and dashes, ending in =."
    if problem:
        flash(problem, "error")
        return _storage_page(typed), 400
    with transaction(g.db):
        new_server.enter(g.db, _cfg(), _vault(), fields, secret, check)
    return redirect(url_for("new_server.copies"))


@bp.get("/copies")
def copies():
    found = new_server.read(_cfg())
    if not found:
        return redirect(url_for("new_server.storage"))
    if restoring.busy(_cfg().data_dir):
        return redirect(url_for("new_server.now"))
    task, result = new_server.looked(g.db, found)
    last = restoring.read(_cfg().data_dir)
    return render_template(
        "new_server_copies.html",
        storage=found,
        looking=task is not None and task["status"] in tasks.PENDING,
        progress=task["progress"] if task else None,
        problem=task["error"] if task else None,
        result=result,
        failed=last.get("error") if last.get("state") == restoring.FAILED else None,
        worker=system_health.check_worker(g.db, _cfg(), datetime.now(UTC)),
        size=system_health.size_text,
        db_version=latest_version(),
    )


@bp.get("/progress")
def progress():
    task, _ = new_server.looked(g.db, new_server.read(_cfg()) or {"id": ""})
    return jsonify(done=task is None or task["status"] not in tasks.PENDING)


@bp.post("/copies")
def start():
    cfg = _cfg()
    back = redirect(url_for("new_server.copies"))
    found = new_server.read(cfg)
    _, result = new_server.looked(g.db, found) if found else (None, None)
    number = request.form.get("copy", type=int)
    offered = (result or {}).get("copies") or []
    copy = offered[number] if number is not None and 0 <= number < len(offered) else None
    why = request.form.get("why")
    identity = new_server.recovery_key(request.form.get("recovery", ""))
    if copy is None or why not in new_server.REASONS:
        problem = "Choose a copy, and say what happened to the old server."
    elif copy["unchecked"] and request.form.get("unchecked") != "1":
        problem = "Tick that you know this copy can't be checked, or choose another."
    elif identity is None:
        problem = "That isn't a whole recovery key. It starts with AGE-SECRET-KEY-1."
    elif system_health.check_worker(g.db, cfg, datetime.now(UTC)).status != "ok":
        problem = "The background worker isn't running, and it's what restores a copy. Start it first."
    else:
        problem = None
    if problem:
        flash(problem, "error")
        return back
    way_in = secrets.token_urlsafe(32)
    try:
        new_server.ask(g.db, cfg, _vault(), copy, identity, why, _digest(way_in))
    except restoring.Problem as exc:
        flash(str(exc), "error")
        return back
    audit(g.db, new_server.BY, "backup_restore_requested", detail=f"The copy from {copy['made_at']} onto a new server")
    answer = redirect(url_for("new_server.now"))
    answer.set_cookie(
        WAY_IN,
        way_in,
        max_age=6 * 3600,
        path=url_for("new_server.now"),
        secure=cfg.secure_cookies,
        httponly=True,
        samesite="Strict",
    )
    return answer


def _digest(way_in: str) -> str:
    return hashlib.sha256(way_in.encode()).hexdigest()


# -- While it's restored, and after --------------------------------------------------------------------------------


@bp.route("/now", methods=["GET", "POST"])
def now():
    """Where the browser that asked waits. It's open to anyone, since the setup code is gone afterwards, and tells
    only that browser anything."""
    outcome = restoring.read(_cfg().data_dir)
    if not _asked_here(outcome):
        return redirect(url_for("auth.login"))  # or on to setup, while there's no account
    if restoring.busy(_cfg().data_dir):
        return render_template("new_server_now.html", steps=steps(outcome))
    if outcome.get("state") != restoring.DONE:
        return redirect(url_for("new_server.copies"))  # which says why
    looked_over = url_for("restore.restored")
    if g.user is not None or not _nobody_can_sign_in(outcome):
        if g.user is None:
            flash("Everything is back. Sign in as you did on the old server.", "success")
        return redirect(looked_over if g.user is not None else url_for("auth.login", next=looked_over))
    admins = g.db.execute(
        "SELECT id, username, last_login_at FROM users WHERE role = 'admin' AND disabled = 0"
        " ORDER BY username COLLATE NOCASE"
    ).fetchall()
    chosen = request.form.get("user", type=int) if request.method == "POST" else None
    if chosen in {a["id"] for a in admins}:
        with transaction(g.db):
            g.db.execute("UPDATE users SET must_change_password = (id = ?)", (chosen,))
            name = next(a["username"] for a in admins if a["id"] == chosen)
            audit(g.db, new_server.BY, "new_server_admin_chosen", detail=name)
        return start_again(chosen, looked_over)
    return render_template("new_server_now.html", steps=None, admins=admins, made_at=outcome.get("made_at"))


def _asked_here(outcome: dict) -> bool:
    kept = _digest(request.cookies.get(WAY_IN, ""))
    return (
        bool(outcome.get("new_server"))
        and hmac.compare_digest(kept.encode(), str(outcome.get("way_in")).encode("utf-8", "replace"))
        and (outcome.get("state") != restoring.DONE or not _older(outcome.get("finished_at"), WAY_IN_FOR))
    )


def _nobody_can_sign_in(outcome: dict) -> bool:
    """After a break-in, until an Administrator has a password again: from then on, that's the only way in."""
    return outcome.get("reset") is True and not any(
        sso.has_password(u) for u in g.db.execute("SELECT password_hash FROM users WHERE role = 'admin'")
    )
