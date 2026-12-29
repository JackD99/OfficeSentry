"""Admin page for alerts to Teams, Slack or a webhook."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import (
    activity_alerts,
    alert_email,
    alerts,
    audit_alerts,
    client_settings,
    daytime,
    delivery,
    download_limits,
    mailer,
    portal_alerts,
)
from ..auditlog import addon, watch
from ..db import audit, transaction
from ..desks import DESKS
from ..text import plural
from ..ticketing import EVENTS, Desk
from . import client_overrides
from .access import needs
from .confirm import confirm_first
from .current import app_vault
from .warn import warn_first

bp = Blueprint("alerts", __name__, url_prefix="/admin")

# The shortest signing secret accepted. Every signed request is a known body and timestamp with its HMAC, so a
# short secret can be found by trying them all, and then anyone can sign a request.
MIN_SECRET = 16


@dataclass(frozen=True)
class Place:
    """Somewhere alerts go, and what it's sent."""

    name: str
    where: str
    on: bool
    gets: list[str]
    href: str = ""
    waiting: int = 0  # tickets that wait for a person

    @property
    def sent(self) -> str:
        """What it's sent, as one line."""
        said = ", ".join(self.gets)
        return said[:1].upper() + said[1:]


def _places(s: dict, team: int, mail_ready: bool, administrators: list[tuple[str, str]]) -> list[Place]:
    """Every place alerts go, with what each is sent as things are saved now."""
    found = [f"new findings, {s['alerts.min_severity']}{'' if s['alerts.min_severity'] == 'critical' else ' or worse'}"]
    ticks = (
        ("alerts.on_failures", "collections that fail"),
        ("alerts.on_recovery", "collections that work again"),
        ("alerts.on_reports", "reports that are ready"),
    )
    found += [words for key, words in ticks if s[key] == "1"]
    changes = []
    if kinds := alerts.activity_kinds(s):
        changes.append(f"{plural(len(kinds), 'kind')} of change in a client's tenant")
    if addon.enabled(g.db) and (kinds := alerts.audit_kinds(s)):
        changes.append(f"{plural(len(kinds), 'kind')} of file and mailbox activity")
    signs = [f"{plural(len(kinds), 'sign')} of a break-in"] if (kinds := alerts.portal_kinds(s)) else []
    system = ["problems with Office Sentry"] if s["alerts.system"] == "1" else []
    url = alerts.masked_url(app_vault(), s)
    reached = [address for _, address in administrators if address]
    return [
        Place(
            alerts.FORMATS[s["alerts.format"]],
            url or "No webhook URL yet",
            s["alerts.enabled"] == "1" and bool(url),
            found + changes + signs + system,
            "#webhook",
        ),
        Place(
            "Email to your team contacts",
            plural(team, "team contact") if team else "No team contacts yet",
            bool(team) and mail_ready,
            (changes if s["alerts.email"] == "1" else []) + system + (signs if not reached else []),
            url_for("email.overview") + "#team",
        ),
        Place(
            "Email to Administrators",
            ", ".join(reached) or "No Administrator has added an address yet",
            bool(reached) and mail_ready,
            signs,
            url_for("auth.account") + "#security-alerts",
        ),
        *(_tickets(desk) for desk in DESKS),
    ]


def _tickets(desk: Desk) -> Place:
    s = desk.settings(g.db)
    chosen = desk.chosen_events(s)
    return Place(
        f"Tickets in {desk.title}",
        "In each client's company" if desk.company == "company" else f"For each {desk.company}",
        desk.ready(s),
        [words[0].lower() + words[1:] for k, words in EVENTS.items() if k in chosen],
        url_for(desk.endpoint),
        desk.waiting(g.db),
    )


def _previews() -> list[tuple[str, str, alerts.Message, list[tuple[str, str]]]]:
    """Each kind of alert with made-up names, as it would be sent: (key, what it's for, the message, its lines)."""
    base_url = current_app.extensions["officesentry.config"].base_url
    built = [(key, title, build(base_url)) for key, (title, _, build) in _samples().items()]
    return [(key, title, message, alerts.described(message)) for key, title, message in built]


def _samples() -> dict[str, tuple[str, str, Callable[[str], alerts.Message]]]:
    """The made-up alerts: (what it's for, what the message after a test calls it, how it's built)."""
    found = {
        "activity": ("A risky change", "Sample change", activity_alerts.sample_message),
        "report": ("A report that's ready", "Sample report message", alerts.sample_report_message),
        "portal": ("A sign of a break-in", "Sample security alert", portal_alerts.sample_message),
    }
    if addon.enabled(g.db):
        found["audit"] = ("File and mailbox activity", "Sample audit log alert", audit_alerts.sample_message)
    return found


@bp.get("/alerts")
@needs("settings.manage")
def settings():
    s = alerts.settings(g.db)
    recent = g.db.execute(
        "SELECT a.*, t.name AS tenant_name FROM audit_log a LEFT JOIN tenants t ON t.id = a.tenant_id"
        " WHERE a.action IN ('alert_sent', 'alert_failed', 'alert_dropped') ORDER BY a.id DESC LIMIT 10"
    ).fetchall()
    email_alerts = g.db.execute("SELECT COUNT(*) FROM email_alerts WHERE enabled = 1").fetchone()[0]
    team, mail_ready = len(delivery.team_contacts(g.db)), mailer.is_configured(mailer.mail_settings(g.db))
    administrators = [(u["username"], portal_alerts.address_of(u)) for u in portal_alerts.administrators(g.db)]
    return render_template(
        "alerts.html",
        by_day=daytime.setting(g.db) == daytime.STANDARD,
        destinations=_places(s, team, mail_ready, administrators),
        previews=_previews(),
        s=s,
        url_hint=alerts.masked_url(app_vault(), s),
        formats=alerts.FORMATS,
        severities=alerts.ALERT_SEVERITIES,
        activity=alerts.ACTIVITY_ALERTS,
        chosen=alerts.activity_kinds(s),
        portal=alerts.PORTAL_ALERTS,
        portal_chosen=alerts.portal_kinds(s),
        administrators=administrators,
        audit=alerts.AUDIT_ALERTS,
        audit_chosen=alerts.audit_kinds(s),
        audit_urgent=watch.URGENT,
        audit_when=alerts.AUDIT_WHEN,
        addon_on=addon.enabled(g.db),
        team=team,
        mail_ready=mail_ready,
        recent=recent,
        email_alerts=email_alerts,
        differing=client_overrides.differing(*client_settings.ALERT_KEYS),
        download_limits=download_limits.limits(g.db),
        download_choices=download_limits.CHOICES,
    )


@bp.post("/alerts")
@needs("settings.manage")
@confirm_first("change where alerts go", secrets={"url": "Webhook URL, again", "secret": "Signing secret, again"})
def save():
    vault = app_vault()
    current = alerts.settings(g.db)
    fmt = request.form.get("format", "")
    severity = request.form.get("min_severity", "")
    if fmt not in alerts.FORMATS or severity not in alerts.ALERT_SEVERITIES:
        abort(400)
    values = {
        "alerts.enabled": "1" if request.form.get("enabled") == "1" else "0",
        "alerts.format": fmt,
        "alerts.min_severity": severity,
        "alerts.on_failures": "1" if request.form.get("on_failures") == "1" else "0",
        "alerts.on_recovery": "1" if request.form.get("on_recovery") == "1" else "0",
        "alerts.on_reports": "1" if request.form.get("on_reports") == "1" else "0",
        "alerts.system": "1" if request.form.get("system") == "1" else "0",
        "alerts.activity": ",".join(k for k in alerts.ACTIVITY_ALERTS if k in request.form.getlist("activity")),
        "alerts.email": "1" if request.form.get("email") == "1" else "0",
        "alerts.portal": ",".join(k for k in alerts.PORTAL_ALERTS if k in request.form.getlist("portal")),
    }
    if addon.enabled(g.db):  # both offered only while the add-on is on; otherwise the choice is kept as it is
        values["alerts.audit"] = ",".join(k for k in alerts.AUDIT_ALERTS if k in request.form.getlist("audit"))
        values["alerts.audit_when"] = request.form.get("audit_when", current["alerts.audit_when"])
        if values["alerts.audit_when"] not in alerts.AUDIT_WHEN:
            abort(400)
    url = request.form.get("url", "").strip()
    url_change = "kept"
    if url:
        if problem := alerts.url_problem(url):
            flash(problem, "error")
            return redirect(url_for("alerts.settings"))
        values["alerts.url_enc"] = vault.encrypt(url)
        url_change = "changed"
    elif request.form.get("clear_url") == "1" and current["alerts.url_enc"]:
        values["alerts.url_enc"] = ""
        url_change = "removed"
    secret = request.form.get("secret", "")
    signing_state = "kept"
    if secret:
        if not MIN_SECRET <= len(secret) <= 256:
            flash(
                f"Use a signing secret of {MIN_SECRET} to 256 characters. A short one can be guessed from a single "
                "signed request, and then anyone can sign their own.",
                "error",
            )
            return redirect(url_for("alerts.settings"))
        values["alerts.secret_enc"] = vault.encrypt(secret)
        signing_state = "changed"
    elif request.form.get("clear_secret") == "1" and current["alerts.secret_enc"]:
        values["alerts.secret_enc"] = ""
        signing_state = "removed"
    has_url = bool(values.get("alerts.url_enc", current["alerts.url_enc"]))
    if values["alerts.enabled"] == "1" and not has_url:
        flash("Enter the webhook URL to turn alerts on.", "error")
        return redirect(url_for("alerts.settings"))
    if change := _quieter(current, values, url_change, signing_state):
        warn_first(change)
    with transaction(g.db):
        alerts.save_settings(g.db, values)
        # Never the URL or the secret: the URL usually carries its own access key.
        audit(
            g.db,
            g.user["username"],
            "alert_settings_updated",
            detail=f"enabled={values['alerts.enabled']} format={fmt} severity={severity} "
            f"failures={values['alerts.on_failures']} recovery={values['alerts.on_recovery']} "
            f"reports={values['alerts.on_reports']} system={values['alerts.system']} "
            f"activity={values['alerts.activity'] or 'none'} "
            f"audit={values.get('alerts.audit', current['alerts.audit']) or 'none'} "
            f"audit_when={values.get('alerts.audit_when', current['alerts.audit_when'])} "
            f"email={values['alerts.email']} "
            f"security={values['alerts.portal'] or 'none'} "
            f"url={url_change} secret={signing_state}",
        )
    flash("Alert settings saved.", "success")
    return redirect(url_for("alerts.settings"))


def _quieter(old: dict, new: dict, url_change: str, signing_state: str) -> str | None:
    """What a save changes about where Office Sentry's own security alerts go, in words, or None."""
    said = []
    if old["alerts.enabled"] == "1" and old["alerts.url_enc"]:
        if new["alerts.enabled"] != "1":
            said.append("turned off alerts to the webhook")
        elif url_change == "changed":
            said.append("changed the webhook alerts are posted to")
        else:  # either can make what receives them refuse every post
            if new["alerts.format"] != old["alerts.format"]:
                said.append("changed the format alerts are posted in")
            if signing_state != "kept":
                said.append(f"{signing_state} the secret alerts are signed with")
    if off := alerts.portal_kinds(old) - alerts.portal_kinds(new):
        said.append(
            "turned off security alerts for: " + "; ".join(v for k, v in alerts.PORTAL_ALERTS.items() if k in off)
        )
    return " and ".join(said) or None


def _asked_limits() -> download_limits.Limits | None:
    """The limits in the form, or None when either isn't one that's offered (or the one that's set)."""
    now = download_limits.limits(g.db)
    asked = [request.form.get(k, "") for k in ("ask", "stop")]
    offered = ({*c, held} for c, held in zip(download_limits.CHOICES.values(), (now.ask, now.stop), strict=True))
    if not all(a.isdecimal() and int(a) in o for a, o in zip(asked, offered, strict=True)):
        return None
    return download_limits.Limits(*map(int, asked))


def _loosens() -> bool:
    asked = _asked_limits()
    return asked is not None and download_limits.looser(download_limits.limits(g.db), asked)


@bp.post("/alerts/downloads")
@needs("settings.manage")
@confirm_first("let people download more", when=_loosens)
def save_download_limits():
    asked, before = _asked_limits(), download_limits.limits(g.db)
    if asked is None:
        abort(400)
    if asked != before:
        action = "download_limits_loosened" if download_limits.looser(before, asked) else "download_limits_changed"
        with transaction(g.db):
            download_limits.save(g.db, asked)
            detail = f"{download_limits.described(asked)} (before: {download_limits.described(before)})"
            audit(g.db, g.user["username"], action, detail=detail)
        flash("Download limits saved.", "success")
    return redirect(url_for("alerts.settings", _anchor="downloads"))


@bp.post("/alerts/test")
@needs("settings.manage")
def send_test():
    s = alerts.settings(g.db)
    base_url = current_app.extensions["officesentry.config"].base_url
    samples = _samples()
    sample = request.form.get("sample")
    if sample == "email":
        return _email_test(s, base_url)
    _, what, build = samples.get(sample, ("", "Test alert", alerts.test_message))
    try:
        alerts.send(g.db, app_vault(), build(base_url), s)
    except alerts.AlertError as exc:
        audit(g.db, g.user["username"], "alert_test_failed", detail=str(exc)[:500])
        flash(f"Test failed: {exc}", "error")
    else:
        detail = s["alerts.format"] + (f" {sample}" if sample in samples else "")
        audit(g.db, g.user["username"], "alert_test_sent", detail=detail)
        flash(f"{what} sent to {alerts.masked_url(app_vault(), s)}", "success")
    return redirect(url_for("alerts.settings"))


@bp.post("/alerts/address")
@needs("settings.manage", kind="admin")
@confirm_first("change where your security alerts go")
def set_address():
    """Where this Administrator's own security alerts go. Only their own: nobody can point someone else's away."""
    back = redirect(url_for("auth.account") + "#security-alerts")
    address = request.form.get("address", "").strip()
    if address and not mailer.valid_email(address):
        flash("Enter a valid email address.", "error")
        return back
    if address == (g.user["alert_email"] or ""):
        flash("Nothing changed.", "success")
        return back
    warn_first(
        "changed the address their security alerts go to" if address else "removed their security alert address",
        leaving=portal_alerts.leaves_with(g.db, g.user),
    )
    with transaction(g.db):
        g.db.execute("UPDATE users SET alert_email = ? WHERE id = ?", (address or None, g.user["id"]))
        audit(g.db, g.user["username"], "alert_address_changed", detail=address or "removed")
    flash(f"Security alerts go to {address} from now on." if address else "Address removed.", "success")
    return back


def _email_test(s: dict, base_url: str):
    """Email a sample change to the team contacts, as alert_email.py would."""
    message = activity_alerts.sample_message(base_url)
    message.event = "activity.changes"  # what the email destination takes
    alerting = alerts.Alerting(base_url, app_vault(), current_app._get_current_object())
    try:
        if not alert_email.send(g.db, alerting, message, s):
            raise alerts.AlertError("Add a team contact first, under Planning, To send.")
    except alerts.AlertError as exc:
        audit(g.db, g.user["username"], "alert_test_failed", detail=f"email: {exc}"[:500])
        flash(f"Test failed: {exc}", "error")
    else:
        audit(g.db, g.user["username"], "alert_test_sent", detail="email activity")
        flash("Sample change emailed to the team contacts.", "success")
    return redirect(url_for("alerts.settings"))
