"""Settings → Support: how to get help, and the support package to attach to a bug report (``support.py``)."""

from __future__ import annotations

from pathlib import Path
from urllib.parse import urlencode

from flask import Blueprint, Response, current_app, g, render_template, request, url_for

from .. import __version__, support, system_health
from ..db import audit, transaction
from . import access, public_demo, shared_faults
from .access import current, needs

bp = Blueprint("support", __name__, url_prefix="/admin")

ISSUE_URL = "https://github.com/JackD99/OfficeSentry/issues/new?template=bug.yml"
SECURITY_URL = "https://github.com/JackD99/OfficeSentry/security/advisories/new"
TROUBLESHOOTING_URL = "https://officesentry.co.uk/docs/troubleshooting/"
HELP_URL = "https://officesentry.co.uk/docs/getting-help/"


@bp.get("/support")
@needs("system.manage")
def index():
    """Starts with what's wrong, then the package and how to report it."""
    cfg = current_app.extensions["officesentry.config"]
    demo = g.public_demo  # nothing about the server it runs on (public_demo.py)
    to_post = shared_faults.to_post(cfg, __version__)
    health = public_demo.health() if demo else system_health.assess(g.db, cfg)
    return render_template(
        "support.html",
        version=__version__,
        health=health,
        figures=public_demo.figures() if demo else support.preview(g.db, cfg),
        parts=support.PARTS,
        problems=_problems(),
        failure_days=support.FAILURE_DAYS,
        issue_url=ISSUE_URL,
        security_url=SECURITY_URL,
        troubleshooting_url=TROUBLESHOOTING_URL,
        help_url=HELP_URL,
        log_dir="/data/logs" if demo else cfg.data_dir / "logs",
        docker=demo or Path("/.dockerenv").exists(),
        can_identify=current().sees_all,
        to_post=to_post,
        post_url=_filled_in(*to_post) if to_post else "",
        known_url=shared_faults.KNOWN_URL,
    )


def _filled_in(title: str, text: str) -> str:
    """The bug form with the report in it, to check and post: opening it posts nothing. GitHub refuses an address much
    longer than this, so a very long report is left to be pasted."""
    url = f"{ISSUE_URL}&{urlencode({'title': title, 'version': __version__, 'what': text})}"
    return url if len(url) < 7000 else f"{ISSUE_URL}&{urlencode({'title': title, 'version': __version__})}"


def _problems() -> list[tuple[str, str, str]]:
    """What people come here with, and the page that sorts each out: (problem, what to do, address). A page this
    person can't open is left out."""
    found = [
        ("A client isn't collecting", "See what Microsoft refused, client by client", "tenant_admin.clients"),
        ("An email didn't arrive", "Every email sent or failed, and why", "email.overview"),
        ("Someone can't sign in", "Unlock them, or reset their password or two-step sign-in", "admin.users"),
        ("Office Sentry is slow or stopped", "The worker, disk, backups and collection", "system.status"),
        ("Somebody may have got in", "Shut them out and see what they did", "trouble.index"),
    ]
    listed = [(title, detail, url_for(page)) for title, detail, page in found if access.can_open(page)]
    return [
        *listed,
        ("A page shows an error or a wrong number", "Make a support package, then report the bug", "#package"),
        ("I found a security hole", "Tell the maintainer in private, never in a public issue", "#private"),
    ]


@bp.post("/support/package")
@needs("system.manage")
def package():
    """Build the package now and send it; nothing is kept on the server."""
    cfg = current_app.extensions["officesentry.config"]
    # Client names are for whoever sees every client: the package covers them all, not one person's scope.
    identifiers = request.form.get("identifiers") == "1" and current().sees_all
    pkg = support.build(g.db, cfg, include_identifiers=identifiers)
    with transaction(g.db):
        audit(
            g.db,
            g.user["username"],
            "support_package_created",
            detail="with client identifiers" if identifiers else "clients as numbers",
        )
    data = support.as_zip(pkg)
    return Response(
        data,
        mimetype="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{pkg.filename}"',
            "Content-Length": str(len(data)),
        },
    )
