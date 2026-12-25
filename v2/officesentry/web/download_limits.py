"""The portal's side of ``officesentry.download_limits``: every file one person downloads is counted before it's made,
and past the limits they confirm it's them, or wait.

``check`` runs before every request for a view that needs *Download files*, so one added later is covered. ``late``
catches a file that some other view sends: it's counted before it leaves. ``UNCOUNTED`` names the ones that aren't, and
why; ``tests/test_download_limits.py`` opens every route to check.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from urllib.parse import urlencode

from flask import Blueprint, current_app, g, make_response, redirect, render_template, request, url_for

from .. import download_limits as rules
from ..db import audit, iso
from ..formatting import clock, local
from ..text import plural
from . import sessions
from .access import login_required, safe_next, visible_tenants
from .confirm import ask_to_confirm, confirmed
from .gate import KEPT_DOWNLOADS

bp = Blueprint("downloads", __name__)
MINUTES = 60  # confirming it's them counts for this long here

# Need *Download files*, and send none. The email goes to people already on the client's or the team's list.
PAGES = (
    "share.manage",
    "share.create",
    "share.revoke",
    "one_off.compose",
    "one_off.preview",
    "one_off.body",
    "one_off.send",
)
ONE_CLIENT = ("prospects.pdf",)  # no client in the address, but it's about one
UNCOUNTED = {
    **dict.fromkeys(KEPT_DOWNLOADS, "an Administrator needs it to put things right, and no client's report is in it"),
    "onboarding.template": "an empty file to fill in",
    "styleguide.report_components_pdf": "a sample with made-up data",
}


def check():
    """``before_request``, once the signed-in person is known and the portal is open."""
    view = current_app.view_functions.get(request.endpoint)
    if "export" not in getattr(view, "needs", ()) or request.endpoint in PAGES or _outside():
        return None
    return _count()


def late(resp):
    """``after_request``: note which clients a token was given, give back what turned out to be no file, and count a
    file ``check`` didn't know about."""
    if (given := g.pop("api_given", None)) and resp.status_code == 200:
        rules.note_api(g.db, g.api_token["id"], given, datetime.now(UTC))
    claim = g.pop("download_claim", None)
    if claim is not None:
        if not _is_file(resp):
            rules.give_back(g.db, claim)
        return resp
    if _is_file(resp) and request.endpoint not in UNCOUNTED and not g.get("downloads_checked") and not _outside():
        if (instead := _count()) is not None:
            return instead
        g.pop("download_claim", None)
    return resp


def _outside() -> bool:
    """Nobody signed in (an auditor's link, say), a token, or the demo's visitors, who share one account."""
    return g.get("user") is None or g.get("api_token") is not None or bool(g.get("public_demo"))


def _is_file(resp) -> bool:
    return resp.status_code in (200, 206) and (
        resp.headers.get("Content-Disposition", "").startswith("attachment") or resp.mimetype == "application/pdf"
    )


def _count():
    """Count this download, or what the person gets instead of it."""
    g.downloads_checked = True
    limits, now = rules.limits(g.db), datetime.now(UTC)
    if not limits.ask and not limits.stop:
        return None
    tenant_id = (request.view_args or {}).get("tenant_id")
    if tenant_id and all(t["id"] != tenant_id for t in visible_tenants(g.db, g.user, archived=True)):
        return None  # the view refuses it, the same way whether or not there is such a client
    covers = 0 if tenant_id or request.endpoint in ONE_CLIENT else len(visible_tenants(g.db, g.user))
    claim = rules.claim(g.db, g.user["id"], now, limits.stop, tenant_id, covers)
    if claim.id is None:
        return _stopped(limits, now, rules.ACROSS if covers else 1)
    if limits.ask and claim.clients > limits.ask and not _asked_lately():
        rules.give_back(g.db, claim.id)
        return redirect(url_for("downloads.ask", next=request.full_path.rstrip("?")))
    g.download_claim = claim.id
    return None


def _asked_lately() -> bool:
    return bool(current_app.extensions["officesentry.config"].extra.get("disable_confirm")) or (
        sessions.recently_confirmed(g.session_row, MINUTES)
    )


def _stopped(limits: rules.Limits, now: datetime, files: int):
    if not rules.told_lately(g.db, g.user["username"], now):
        audit(g.db, g.user["username"], "downloads_stopped", detail=f"{plural(limits.stop, 'file')} in an hour")
    free = rules.free_at(g.db, g.user["id"], now, limits.stop, files)
    page = render_template(
        "error.html",
        code=429,
        message="That's a lot of downloads.",
        detail=f"You've reached {limits.stop} files in an hour. You can download again at "
        f"{clock(local(iso(free + timedelta(minutes=1))))}. Reports sent by email aren't affected, and an "
        "Administrator can change the limit under Settings, Alerts.",
    )
    wait = max(1, int((free - now).total_seconds()) + 1)
    return make_response(page, 429, {"Retry-After": str(wait)})


# -- Asking ---------------------------------------------------------------------------------------------------------


@bp.route("/downloads/confirm", methods=["GET", "POST"])
@login_required
def ask():
    """Where a download goes when it's time to confirm it's them. Answering goes on to the file."""
    wanted = safe_next(request.values.get("next"))
    if request.method == "POST" and confirmed(MINUTES):
        return redirect(url_for("downloads.ready", next=wanted))
    if g.user is None:  # signed out after too many wrong answers
        return redirect(url_for("auth.login"))
    limits = rules.limits(g.db)
    return ask_to_confirm(
        "download more",
        lead=f"That's reports about more than {plural(limits.ask, 'client')} in an hour, so this makes sure it's "
        "still you, and not someone with your browser.",
        fields=[("next", wanted)],
        microsoft_back=url_for("downloads.ready") + "?" + urlencode({"next": wanted}),
        minutes=MINUTES,
    )


@bp.get("/downloads/ready")
@login_required
def ready():
    """Starts the file, and stays on screen: a download on its own would leave the question there."""
    wanted = safe_next(request.args.get("next"))
    return make_response(render_template("download_ready.html", wanted=wanted), {"Refresh": f"0; url={wanted}"})
