"""Changes and audit log alerts by email, to the team contacts: an alert destination (``alerts.register``) for a
team without Teams, Slack or a webhook, or that wants both.

Only the alerts in ``alerts.EMAILED`` go this way: risky changes in a client's tenant (``activity_alerts.py``) and
what the audit log add-on read that needs a look (``audit_alerts.py``). New findings have their own alert emails
(``delivery.after_sync``) and problems with Office Sentry itself already go to the team (``system_alerts.py``), so
this destination leaves every other message out. On while the admin ticks it under *Settings → Alerts*
(``alerts.email``), email is set up and there is a team contact. The team contacts are the MSP's own people,
never a client's, and the delivery is recorded as an ``alert``, which a client's Emails tab never lists.
"""

from __future__ import annotations

from . import alerts, delivery, mailer

NAME = "email"


def ready(conn, s: dict) -> bool:
    return (
        s.get("alerts.email") == "1"
        and bool(delivery.team_contacts(conn))
        and mailer.is_configured(mailer.mail_settings(conn))
    )


def subject(message: alerts.Message) -> str:
    return ("Alert: " if message.severity == "high" else "Check: ") + message.title


def send(conn, alerting: alerts.Alerting, message: alerts.Message, s: dict) -> bool:
    """Email one alert to the team contacts. Raises ``alerts.AlertError`` when it can't be sent; returns False for
    a message this destination doesn't take."""
    if message.event not in alerts.EMAILED or alerting.app is None:
        return False
    team = [c["email"] for c in delivery.team_contacts(conn)]
    if not team:
        return False
    look, inline = delivery.email_brand(conn)
    title = subject(message)
    html = delivery.render(
        alerting.app,
        "emails/changes.html",
        subject=title,
        message=message,
        tenant=message.tenant,
        **look,
    )
    lines = [f"- {i.label}: {i.subject} ({i.detail})" for i in message.items]
    if message.left_out:
        lines.append(f"- and {message.left_out:,} more")
    email = mailer.Email(
        to=team,
        subject=title,
        html=html,
        inline=inline,
        text="\n".join([message.title, "", message.text, "", *lines, "", message.link]),
    )
    try:
        used, error = mailer.send(conn, alerting.vault, email), None
    except mailer.MailError as exc:
        used, error = None, str(exc)
    delivery.record(
        conn,
        kind="alert",
        email=email,
        subject=title,
        error=error,
        transport=used,
        trigger="schedule",
        user=None,
        tenant_id=message.tenant["id"] if message.tenant and message.tenant.get("id") else None,
    )
    if error:
        raise alerts.AlertError(f"The email wasn't sent: {error}"[:300])
    return True


alerts.register(alerts.Destination(NAME, ready, send))
