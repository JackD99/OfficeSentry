"""Settings → System status → Ready for real clients (``officesentry.real_clients``). Administrators only."""

from __future__ import annotations

import logging

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from .. import real_clients
from .access import can_open, needs
from .current import app_config

log = logging.getLogger(__name__)

bp = Blueprint("real_clients", __name__, url_prefix="/admin/real-clients")


@bp.app_context_processor
def _reminder():
    """``real_clients_left()`` for the home pages' one quiet line (``_real_clients_left.html``)."""

    def left() -> tuple[int, int] | None:
        try:
            return real_clients.left(g.db, app_config()) if can_open("real_clients.index") else None
        except Exception:  # a reminder never takes someone's home page away
            log.exception("Working out what's left on Ready for real clients failed")
            return None

    return {"real_clients_left": left}


@bp.get("")
@needs("settings.manage", kind="admin")
def index():
    lines = real_clients.lines(g.db, app_config())
    states = {x.item.key: x.state for x in lines}
    return render_template(
        "real_clients.html",
        lines=lines,
        done=sum(x.state == real_clients.DONE for x in lines),
        open=sum(x.state == real_clients.OPEN for x in lines),
        left_out=sum(x.state == real_clients.LEFT_OUT for x in lines),
        missing=[k for k in real_clients.SURVIVAL if states[k] != real_clients.DONE],
    )


@bp.post("/answer")
@needs("settings.manage", kind="admin")
def answer():
    key = request.form.get("item", "")
    try:
        real_clients.answer(g.db, app_config(), key, request.form.get("state", ""), g.user["username"])
    except real_clients.AnswerError as exc:
        flash(str(exc), "error")
        key = ""
    return redirect(url_for("real_clients.index", _anchor=f"step-{key}" if key else None))
