"""Settings → Who can reach it: whether the portal is kept off the internet, whether that setup works, and what it
stops (``officesentry/reach.py``). How it's reached is set where it's deployed, so the page changes nothing: it reads
what the settings say and what the worker's last check found, and its button asks for a new one."""

from __future__ import annotations

from flask import Blueprint, g, make_response, redirect, render_template, url_for

from .. import reach
from .access import needs
from .current import app_config

bp = Blueprint("reach", __name__, url_prefix="/admin")


def _affected() -> dict[str, int]:
    """How many people and links a closed portal stops now, so the page can say whether it matters here."""
    one = g.db.execute(
        "SELECT (SELECT COUNT(*) FROM users WHERE role = 'client' AND disabled = 0) AS accounts,"
        " (SELECT COUNT(*) FROM share_links WHERE revoked_at IS NULL AND expires_at > strftime('%Y-%m-%dT%H:%M:%SZ',"
        " 'now')) AS links"
    ).fetchone()
    return dict(one)


@bp.get("/reach")
@needs("system.manage")
def index():
    cfg = app_config()
    now = reach.of(g.db, cfg)
    checking = reach.checking(g.db)
    resp = make_response(
        render_template(
            "reach.html",
            reach=now,
            fares=reach.fares(now.key if now.closed else reach.PRIVATE),
            affected=_affected(),
            last=reach.last(g.db, cfg),
            checking=checking,
            address=cfg.base_url,
            guide=reach.GUIDE,
        )
    )
    if checking:
        resp.headers["Refresh"] = "5"  # the answer comes from the worker
    return resp


@bp.post("/reach/check")
@needs("system.manage")
def check():
    reach.queue(g.db, g.user["username"])
    return redirect(url_for("reach.index", _anchor="check"))
