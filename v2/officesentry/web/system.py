"""System status: is Office Sentry itself working, the monitoring link for an uptime checker, and system alerts."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from flask import Blueprint, current_app, flash, g, redirect, render_template, url_for

from .. import alerts, daytime, delivery, mailer, system_alerts, system_health
from ..db import audit, transaction
from . import public_demo, shared_faults
from .access import needs

bp = Blueprint("system", __name__, url_prefix="/admin")

# Where each problem is fixed in the portal, when it is.
FIX_LINKS = {
    "backup": ("backups.index", "Open Backups"),
    "certificates": ("admin.connections", "Open App connection"),
    "collection": ("tenants.dashboard", "Open Clients"),
}


def _page(new_token: str | None = None, status: int = 200):
    cfg = current_app.extensions["officesentry.config"]
    health = public_demo.health() if g.public_demo else system_health.assess(g.db, cfg)
    s = alerts.settings(g.db)
    recent = g.db.execute("SELECT * FROM audit_log WHERE action = 'system_alert' ORDER BY id DESC LIMIT 8").fetchall()
    mail_ready = mailer.is_configured(mailer.mail_settings(g.db))
    gets, gone = delivery.system_contacts(g.db)
    channels = {
        "email": len(gets) if mail_ready else 0,
        "all_gone": mail_ready and gone and not gets,
        "webhook": alerts.FORMATS.get(s["alerts.format"])
        if s["alerts.enabled"] == "1" and s["alerts.url_enc"]
        else None,
    }
    base = cfg.base_url.rstrip("/")
    # A client's failure isn't the server's, so it's said apart from the checks.
    # What stopped at most clients isn't those clients' either: the checks say it.
    failed = g.db.execute(
        "SELECT DISTINCT r.tenant_id, r.collector FROM runs r JOIN tenants t ON t.id = r.tenant_id"
        " WHERE r.status = 'failed' AND r.created_at >= ? AND t.archived_at IS NULL",
        ((datetime.now(UTC) - timedelta(days=2)).strftime(system_health.ISO),),
    ).fetchall()
    shared = shared_faults.everywhere()
    failing = len({r["tenant_id"] for r in failed if not shared.covers(r["tenant_id"], r["collector"])})
    return render_template(
        "system_status.html",
        health=health,
        clients_failing=failing,
        by_day=daytime.status(g.db),
        day_every=int(daytime.EVERY.total_seconds() // 60),
        checks={c.key: c for c in health.checks},
        fix_links=FIX_LINKS,
        system_on=s["alerts.system"] == "1",
        channels=channels,
        tracked=system_alerts.states(g.db),
        labels=system_alerts.LABELS,
        recent=recent,
        has_token=system_health.has_token(g.db),
        new_token=new_token,
        size=system_health.size_text,
        ready_url=f"{base}/health/ready",
        alive_url=f"{base}/health",
    ), status


@bp.get("/status")
@needs("system.manage")
def status():
    return _page()


@bp.post("/status/token")
@needs("system.manage")
def create_token():
    with transaction(g.db):
        replaced = system_health.has_token(g.db)
        token = system_health.new_token(g.db)
        audit(g.db, g.user["username"], "health_token_created", detail="replaced the old one" if replaced else None)
    # Shown on this response only: just its hash is stored.
    return _page(new_token=token)


@bp.post("/status/token/remove")
@needs("system.manage")
def remove_token():
    with transaction(g.db):
        system_health.remove_token(g.db)
        audit(g.db, g.user["username"], "health_token_removed")
    flash("Monitoring token removed. Uptime monitors now only see whether Office Sentry is ready.", "success")
    return redirect(url_for("system.status"))
