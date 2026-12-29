"""The portal's side of being closed (``officesentry.gate``): one check before every request, whatever it's for.

Everything is refused unless it's named here, so a page added later is closed without anyone remembering to. During a
lockdown an Administrator who ``may_enter`` still gets every page but no downloads (``KEPT_DOWNLOADS`` aside).
"""

from __future__ import annotations

from flask import current_app, g, make_response, render_template, request

from .. import gate, restoring
from . import bearer, sessions

# What answers whoever asks: health checks, what the sign-in page is drawn with, and signing in and out.
ALWAYS = ("static", "health", "health_ready", "branding.brand_css", "branding.logo")
SIGN_IN = (
    "auth.login",
    "auth.login_code",
    "auth.new_password",
    "auth.two_step_setup",
    "auth.logout",
    "sso.start",
    "sso.callback",
    "restore.restoring_now",  # the way back in after a break-in: a lockdown is often on by then
)
# Downloads an Administrator needs to put things right, none of them a client's data.
KEPT_DOWNLOADS = (
    "activity.export",
    "admin.download_certificate",
    "email.mail_certificate",
    "sso.download_certificate",
    "support.package",
    "trouble.sheet",
)
# Files drawn for someone who manages clients rather than for the "export" permission: refused before they're made
# and written down as downloaded.
OTHER_DOWNLOADS = (
    "audit_addon.pack",
    "onboarding.export",
    "onboarding.pack",
    "onboarding.whats_new_pack",
    "stationery.client_sample",
    "stationery.sample",
)
TURNED_AWAY = "turned away: locked down"


def check():
    """``before_request``, straight after the signed-in person is known."""
    g.closed = found = gate.closed(current_app.extensions["officesentry.config"].data_dir)
    if not found or request.endpoint in ALWAYS:
        return None
    if bearer.is_token_path(request.path):
        from . import api

        return api.problem(503, "closed", "Office Sentry is closed for now. Ask an admin.", {"Retry-After": "600"})
    if bearer.is_link_path(request.path):  # sent to an auditor or a client: a page that says to try later
        from . import share

        return share.closed(503, {"Retry-After": "600"})
    if g.get("user") is not None:
        if gate.may_enter(g.db, found, g.user):
            view = current_app.view_functions.get(request.endpoint)
            file = "export" in getattr(view, "needs", ()) or request.endpoint in OTHER_DOWNLOADS
            return _no_downloads() if file else None
        sessions.end()
        g.user = g.session_row = None
    elif gate.RESTORE not in found and request.endpoint in SIGN_IN:
        return None
    return _closed()


def hold_downloads(resp):
    """``after_request``: a file that isn't one of ``KEPT_DOWNLOADS`` doesn't leave, whichever page made it."""
    if (
        g.get("closed")
        and request.endpoint not in ALWAYS + KEPT_DOWNLOADS
        and resp.headers.get("Content-Disposition", "").startswith("attachment")
    ):
        return _no_downloads()
    return resp


def sign_in_detail(user, method: str = "") -> str | None:
    """What the activity log says beside a sign-in: how, and that a lockdown turned them away all the same."""
    let_in = gate.may_enter(g.db, g.get("closed") or {}, user)
    return ", ".join(x for x in (method, "" if let_in else TURNED_AWAY) if x) or None


def paused() -> bool:
    """Whether emails, alerts and tickets are held back after a restore."""
    return gate.holding(current_app.extensions["officesentry.config"].data_dir)


def _closed():
    from .restore_pages import steps

    restoring_now = gate.RESTORE in g.closed
    outcome = restoring.read(current_app.extensions["officesentry.config"].data_dir) if restoring_now else None
    page = render_template("closed.html", restoring=restoring_now, steps=steps(outcome) if outcome else None)
    return make_response(page, 503, {"Retry-After": "600"})


def _no_downloads():
    page = render_template(
        "error.html",
        code=503,
        message="Downloads are off.",
        detail="Office Sentry is locked down, so files can't be downloaded until an Administrator lifts it.",
    )
    return make_response(page, 503)
