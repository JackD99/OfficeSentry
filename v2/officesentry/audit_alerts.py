"""Audit log alerts: what the audit log add-on read that needs a look, posted once each (``alerts.deliver``).

After each run of the add-on's collection (``collectors/audit_activity.py``), the alerts its new records call for
are the run's ``audit_alert`` objects (``auditlog/watch.py`` says which and why). Those of a kind the admin ticked
under *Settings → Alerts* (``alerts.AUDIT_ALERTS``) go in one message per client per run, to the webhook, the
team contacts' email when ticked (``alert_email.py``) and Autotask.

Nothing is sent while the add-on is switched off, for a failed run, or for a client that is paused or archived.
Never raises into the worker.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import alerts, store
from .auditlog import addon, watch
from .formatting import when
from .reports.file_activity import KEY

log = logging.getLogger(__name__)

COLLECTOR = "audit_activity"


def item(alert: dict) -> alerts.Item:
    kind = str(alert.get("kind") or "")
    by = f"by {alert.get('actor') or 'someone'}, {when(alert.get('time'))}"
    if alert.get("detail"):
        by += f"; {alert['detail']}"
    label = watch.LABELS.get(kind, kind)
    return alerts.Item(
        str(alert.get("severity") or "medium"),
        label,
        str(alert.get("text") or ""),
        by,
        {
            "type": kind,
            "time": alert.get("time"),
            "actor": alert.get("actor"),
            "ip": alert.get("ip") or None,
            "detail": alert.get("detail") or None,
        },
        label=label,
        key=f"audit:{alert['_id']}" if alert.get("_id") else "",
    )


def message(base_url: str, tenant, found: list[dict]) -> alerts.Message:
    n = len(found)
    title = f"{tenant['name']}: " + (str(found[0].get("text")) if n == 1 else f"{n} things to check in mail and files")
    return alerts.Message(
        "audit.activity",
        title,
        "Read from the client's Microsoft 365 audit log. If you didn't expect "
        + ("it" if n == 1 else "one")
        + ", check with the client who did it and why.",
        f"{alerts.tenant_link(base_url, tenant)}/data/{KEY}",
        dict(tenant),
        items=[item(a) for a in found],
        button="Open Files and mailbox access",
        noun="event",
    )


def chosen(conn, run_id: int, kinds: set[str]) -> list[dict]:
    """The run's alerts of the ``kinds`` chosen, worst and then oldest first, as the run stored them."""
    rank = {"high": 0, "medium": 1}
    found = [a for a in store.run_objects(conn, run_id, "audit_alert") if a.get("kind") in kinds]
    return sorted(found, key=lambda a: (rank.get(a.get("severity"), 2), str(a.get("time") or "")))


def after_run(conn, alerting: alerts.Alerting | None, run_id: int, status: str) -> bool | None:
    """Post the alerts one run of the add-on's collection found, when the admin chose any. Returns whether a
    message was sent, None if none was needed. Never raises."""
    try:
        if alerting is None or status not in ("succeeded", "partial"):
            return None
        run = conn.execute("SELECT * FROM runs WHERE id = ?", (run_id,)).fetchone()
        if run is None or run["collector"] != COLLECTOR or not addon.enabled(conn):
            return None
        s = alerts.settings(conn, run["tenant_id"])
        kinds = alerts.audit_kinds(s)
        if not kinds or not alerts.wanted(conn, s):
            return None
        tenant = alerts.alerted_tenant(conn, run["tenant_id"])
        if tenant is None:
            return None
        found = chosen(conn, run_id, kinds)
        if not found:
            return None
        post = message(alerting.base_url, tenant, found)
        post.once = alerts.run_once(run_id)
        return alerts.deliver(conn, alerting, post, run_id, s)
    except Exception:
        log.exception("Preparing an audit log alert failed")
        return False


def sample_message(base_url: str) -> alerts.Message:
    """What an audit log alert looks like, for the settings page's test button. Names no real tenant."""
    at = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    found = [
        {
            "_id": "record:example",
            "kind": "forwarding",
            "severity": "high",
            "text": "Mail forwarding changed on finance@contoso.example",
            "actor": "it.admin@contoso.example",
            "time": at,
            "detail": "ForwardingSmtpAddress smtp:someone@mailbox.example",
        }
    ]
    sample = message(base_url, {"id": 0, "name": "Contoso (example)", "tenant_ref": None}, found)
    sample.event, sample.link = "test", base_url.rstrip("/")
    return sample
