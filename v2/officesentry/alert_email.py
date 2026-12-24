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

from . import alerts, delivery, mail_access, mailer, once, store
from .mail_text import mail_detail, mail_name
from .report_access import report_capability
from .reports.file_activity import KEY as FILE_ACTIVITY

NAME = "email"


def ready(conn, s: dict) -> bool:
    return (
        s.get("alerts.email") == "1"
        and bool(delivery.team_contacts(conn))
        and mailer.is_configured(mailer.mail_settings(conn))
    )


def subject(message: alerts.Message) -> str:
    return ("Alert: " if message.severity == "high" else "Check: ") + message.title


REPORTS = {"activity.changes": "admin-activity", "audit.activity": FILE_ACTIVITY}  # each links to its report


def needs(tenant, events=alerts.EMAILED) -> mail_access.Needs:
    """What an alert about a change on this client shows: rows of the report it links to."""
    caps = frozenset(report_capability(REPORTS[e]) for e in events)
    return mail_access.Needs({tenant["id"]: caps}, {tenant["id"]: tenant["name"]})


def who_gets(conn, message: alerts.Message) -> tuple[list, list[mail_access.LeftOut]]:
    """The team contacts who may see it (``mail_access``)."""
    team = delivery.team_contacts(conn)
    asks = needs(message.tenant, (message.event,)) if message.tenant else mail_access.Needs()
    return mail_access.sort_out(conn, team, asks, mail_access.About())


def send(conn, alerting: alerts.Alerting, message: alerts.Message, s: dict) -> bool:
    """Email one alert to the team contacts. Raises ``alerts.AlertError`` when it can't be sent; returns False for
    a message this destination doesn't take."""
    if message.event not in alerts.EMAILED or alerting.app is None:
        return False
    contacts, left = who_gets(conn, message)
    key = message.step(f"{NAME}:sent")  # apart from the destination's own, which deliver settles afterwards
    if not contacts:
        if left and once.state(conn, key) != once.DONE:
            with store.atomic(conn):
                delivery.record(
                    conn,
                    kind="alert",
                    email=None,
                    subject=subject(message),
                    error=mail_access.nobody_left(left),
                    transport=None,
                    trigger="schedule",
                    user=None,
                    tenant_id=message.tenant["id"],
                    left=left,
                )
                once.done(conn, key, message.tenant["id"])
        return False
    team = [c["email"] for c in contacts]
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
    lines = [f"- {i.label}: {mail_name(i.subject)} ({mail_detail(i.detail)})" for i in message.items]
    if message.left_out:
        lines.append(f"- and {message.left_out:,} more")
    email = mailer.Email(
        to=team,
        subject=title,
        html=html,
        inline=inline,
        text="\n".join([message.title, "", message.text, "", *lines, "", message.link]),
    )
    tenant_id = message.tenant["id"] if message.tenant and message.tenant.get("id") else None
    if error := delivery.send_team(conn, alerting.vault, email, key, tenant_id, left=left):
        raise alerts.AlertError(f"The email wasn't sent: {error}"[:300])
    return True


alerts.register(alerts.Destination(NAME, ready, send))
