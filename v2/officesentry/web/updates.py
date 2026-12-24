"""Settings → Updates: what's new in Office Sentry, and the Update button (``updates.py``).

The page never touches Docker: pressing Update writes a request for the updater container
(``updater.py``) and the page follows the updater's progress until the new version answers.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .. import __version__, updates
from ..db import audit, transaction
from ..formatting import parse as parse_time
from .access import needs
from .confirm import confirm_first
from .release_notes import render

bp = Blueprint("updates", __name__, url_prefix="/admin")

DEPLOY_UPDATING = f"{updates.DEPLOY_DOCS}#updating"
DEPLOY_BUTTON = f"{updates.DEPLOY_DOCS}#the-update-button"
DEPLOY_ROLLBACK = f"{updates.DEPLOY_DOCS}#rolling-back-an-update"
DEPLOY_GUIDES = "https://officesentry.co.uk/docs/deploy/"  # docs/deploy/README.md on the website
RECENT = timedelta(days=1)  # how long the page leads with an update's outcome, or a request never picked up


@dataclass
class Offer:
    """The release the page offers, every release it brings, and why there's no Update button when there
    isn't one."""

    target: updates.Release | None
    brings: list[updates.Release] = field(default_factory=list)  # newest first, the target included
    reason: str = ""  # "" when the button is offered
    cut: bool = False  # it brings older releases than the check read, whose notes only GitHub shows
    major: bool = False  # it's a new major version, so the page asks for its changes to be read whatever they are
    next_major: updates.Release | None = None  # out too, and offered once ``target`` is installed
    left_out: updates.Release | None = None  # the newest one that following the long-term version leaves out
    # A higher number that came out before the one running, or before ``target`` (``before_ours``).
    held: updates.Release | None = None

    @property
    def button(self) -> bool:
        return self.target is not None and not self.reason

    @property
    def asks(self) -> bool:
        """Whether any release it brings asks something of people under Action required (or might: one the
        check didn't read)."""
        return self.cut or any(r.asks for r in self.brings)

    @property
    def must_read(self) -> bool:
        """Whether Update waits for the tick that says the notes were read."""
        return self.asks or self.major

    @property
    def upgrades_database(self) -> bool:
        return any(r.upgrades_database for r in self.brings)


def _cfg():
    return current_app.extensions["officesentry.config"]


def offer(
    current: updates.Version | None,
    known: list[updates.Release],
    state: updates.Status,
    waiting: updates.Request | None,
    public_demo: bool = False,
    docker: bool = True,
    cut: bool = False,
    follow: str = "long_term",
) -> Offer:
    """``known``: the releases from the last check, newest first, with the one running among them."""
    if current is None:
        return Offer(None, reason="development")
    newer = [r for r in known if r.parsed > current]
    ours = next((r for r in known if r.parsed == current), None)
    target = updates.pick(known, current, follow)
    # What else is out, as it will look from the release offered: a lower number is part of that one.
    base = target.parsed if target else current
    later = [r for r in newer if r.parsed > base]
    followed = [
        r
        for r in later
        if updates.fits(r, current, follow) or (r.parsed.major > base.major and updates.fits(r, base, follow))
    ]
    left_out = next((r for r in later if r not in followed and r.parsed.major <= base.major + 1), None)
    held = next((r for r in followed if updates.before_ours(r, base, target or ours)), None)
    if target is None:
        return Offer(None, reason="current", left_out=left_out, held=held)
    # A fix to the long-term version that came out after a later version isn't in it.
    brings = [r for r in newer if r.parsed <= target.parsed and not updates.before_ours(target, r.parsed, r)]
    plan = Offer(target, brings, cut=cut, major=target.parsed.major != current.major, left_out=left_out, held=held)
    plan.next_major = updates.pick([target, *(r for r in later if r.parsed.major > base.major)], base, follow)
    if held and plan.next_major and held.parsed < plan.next_major.parsed:
        plan.held = None  # what comes next has what it brought
    if public_demo:
        plan.reason = "demo"
    elif target.parsed.major > current.major + 1:
        plan.reason = "major"
    elif waiting or state.running_job:
        plan.reason = "running"
    elif not state.connected:
        plan.reason = "updater_gone" if state.seen_at else ("updater_off" if docker else "no_docker")
    elif not state.ready:
        plan.reason = "not_ready"
    elif plan.major and not state.next_major:
        plan.reason = "old_updater"
    return plan


def _signature(state: updates.Status, waiting: updates.Request | None) -> str:
    """Changes whenever the progress shown does, so the page knows to redraw."""
    job = state.job
    if waiting and not (job and job.id == waiting.id):
        return f"waiting:{waiting.id}"
    if not job:
        return "none"
    steps = ",".join(f"{s.key}={s.state}:{len(s.detail)}" for s in job.steps)
    return f"{job.id}:{job.state}:{job.restarted_updater}:{steps}"


@bp.get("/updates")
@needs("system.update")
def index():
    cfg = _cfg()
    now = datetime.now(UTC)
    current = updates.running()
    state = updates.status(cfg.data_dir, now)
    waiting = updates.waiting(cfg.data_dir, state, now)
    follow = updates.following(g.db)
    docker = g.public_demo or in_docker()  # the demo says how most portals run, not how it does
    check = updates.check_state(g.db)
    known = updates.releases(g.db)
    plan = offer(
        current, known, state, waiting, public_demo=cfg.public_demo, docker=docker, cut=check.cut, follow=follow
    )
    job = state.job
    # A request from the last day that the updater never picked up (it isn't running, say).
    asked = updates.read_request(cfg.data_dir)
    at = parse_time(asked.at) if asked else None
    missed = asked if at and now - at < RECENT and not waiting and not (job and job.id == asked.id) else None
    ended = parse_time(job.finished_at) if job and job.finished else None
    busy = bool(waiting or state.running_job)
    return render_template(
        "updates.html",
        version=__version__,
        state=state,
        job=job,
        busy=busy,
        update_running=busy,  # base.html: the worker is restarting, which the steps already say
        just_finished=bool(ended and now - ended < RECENT),
        waiting=waiting,
        missed=missed,
        plan=plan,
        follow=follow,
        long_term=_long_term(current),
        notes=lambda text, release: render(text, release.version),
        check=check,
        signature=_signature(state, waiting),
        docker=docker,
        releases_page=updates.RELEASES_PAGE,
        deploy_updating=DEPLOY_UPDATING,
        deploy_button=DEPLOY_BUTTON,
        deploy_rollback=DEPLOY_ROLLBACK,
        deploy_guides=DEPLOY_GUIDES,
    )


def _long_term(current: updates.Version | None) -> dict:
    """The long-term version, for the card that asks what to follow. ``past``: this server runs a later one."""
    line = updates.long_term_line(current) if current else None
    major, minor = line or max(updates.LONG_TERM)
    return {
        "name": f"{major}.{minor}",
        "next": f"{major}.{minor + 1}",
        "on_it": bool(current and current.line == line),
        "past": bool(current and line is None),
    }


def in_docker() -> bool:
    """Whether the portal runs in a container: Docker, Podman (``/run/.containerenv``) or Kubernetes. Outside
    one, the page gives the steps for updating by hand on Windows."""
    return (
        Path("/.dockerenv").exists()
        or Path("/run/.containerenv").exists()
        or bool(os.environ.get("KUBERNETES_SERVICE_HOST"))
    )


@bp.get("/updates/progress")
@needs("system.update")
def progress():
    """For the page's script: whether what it shows is still current. Answered by whichever portal is
    running, so it carries on across the restart."""
    cfg = _cfg()
    now = datetime.now(UTC)
    state = updates.status(cfg.data_dir, now)
    waiting = updates.waiting(cfg.data_dir, state, now)
    return jsonify(
        signature=_signature(state, waiting),
        version=__version__,
        busy=bool(waiting or state.running_job),
    )


@bp.post("/updates/start")
@needs("system.update")
@confirm_first("install an update")
def start():
    cfg = _cfg()
    now = datetime.now(UTC)
    current = updates.running()
    state = updates.status(cfg.data_dir, now)
    waiting = updates.waiting(cfg.data_dir, state, now)
    cut, follow = updates.check_state(g.db).cut, updates.following(g.db)
    plan = offer(current, updates.releases(g.db), state, waiting, cfg.public_demo, in_docker(), cut, follow)
    wanted = updates.Version.parse(request.form.get("version"))
    if wanted is None:
        abort(400)
    if not plan.button or plan.target.parsed != wanted:
        flash("That update can't be started now; this page says why.", "error")
        return redirect(url_for("updates.index"))
    if plan.must_read and request.form.get("read") != "1":
        flash(f"Tick that you've read {'what changes' if plan.major else 'Action required'} first.", "error")
        return redirect(url_for("updates.index"))
    updates.request_update(cfg.data_dir, wanted, g.user["username"], now)
    with transaction(g.db):
        audit(g.db, g.user["username"], "update_requested", detail=f"{current} to {wanted}")
    return redirect(url_for("updates.index"))


@bp.post("/updates/check")
@needs("system.update")
def check_now():
    try:
        found = updates.check(g.db)
    except updates.CheckFailed as exc:
        flash(f"Couldn't check for new releases: {exc}", "error")
    else:
        latest = updates.available(g.db)
        if latest:
            flash(f"Office Sentry {latest.version} is available.", "success")
        elif found:
            flash(f"Office Sentry {__version__} is the newest release.", "success")
        else:
            flash("GitHub lists no releases yet.", "success")
    return redirect(url_for("updates.index"))


@bp.post("/updates/follow")
@needs("system.update")
def follow():
    choice = request.form.get("follow")
    if choice not in updates.FOLLOWS:
        abort(400)
    with transaction(g.db):
        if updates.following(g.db) != choice:
            updates.follow(g.db, choice)
            detail = "every release" if choice == "every" else "the long-term version"
            audit(g.db, g.user["username"], "update_follow_changed", detail=detail)
    flash("This page shows every release." if choice == "every" else "This page stays with the long-term version.")
    return redirect(url_for("updates.index"))


@bp.post("/updates/settings")
@needs("system.update")
def settings():
    on = request.form.get("check") == "on"
    with transaction(g.db):
        if updates.checking(g.db) != on:
            updates.set_checking(g.db, on)
            audit(g.db, g.user["username"], "update_check_changed", detail="on" if on else "off")
    flash("Office Sentry checks for new releases once a day." if on else "The daily check for releases is off.")
    return redirect(url_for("updates.index"))
