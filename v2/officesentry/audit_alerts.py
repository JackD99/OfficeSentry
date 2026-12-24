"""Audit log alerts: what the audit log add-on read that needs a look, sent once each (``alerts.deliver``).

What's worth an alert waits in ``auditlog/ledger.py`` (``auditlog/watch.py`` says what and why). Those of a kind the
admin ticked under *Settings → Alerts* (``alerts.AUDIT_ALERTS``) go to the webhook, the team contacts' email when
ticked (``alert_email.py``) and Autotask, in one message per client each time:

* after the add-on's nightly collection, everything waiting (``after_run``);
* after a read by day (``auditlog/day.py``), what can't wait for the night, and whatever wasn't taken before.

Someone in a client's tenant can cause as many alerts as they like, to hide one among them. So a message says how
many there were, puts identical ones on one line with their number, and lists one of each kind before a second of
any. There's no daily limit, which could be used up on purpose.

What no destination takes is tried again, as the same message (``ledger.failed``). Nothing is sent during a lockdown,
and it waits. Nothing is kept for a client that is paused or archived, or when nobody would be told. Never raises into
the worker.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from itertools import groupby

from . import alerts, gate
from .auditlog import addon, ledger, reading, watch
from .db import audit
from .formatting import when
from .reports.file_activity import KEY
from .text import plural
from .times import ISO

log = logging.getLogger(__name__)

COLLECTOR = "audit_activity"
EVENT = "audit.activity"
MAX_ITEMS = 100  # in one message; the rest are counted
LABELS = {**watch.LABELS, ledger.STOPPED: "Audit log"}


def kinds_wanted(conn, s: dict) -> set[str]:
    """The kinds someone would be told about, with these settings; none when no destination is set up."""
    kinds = alerts.audit_kinds(s)
    return kinds if kinds and alerts.wanted(conn, s) else set()


def by_day(conn, s: dict) -> bool:
    """Whether a client with these settings is read through the day, and not only at night."""
    return s.get("alerts.audit_when") == "day" and bool(kinds_wanted(conn, s) & watch.URGENT)


# -- The message --------------------------------------------------------------------------------------------------


def _same(row) -> tuple:
    if row["kind"] == "malware" and row["about"]:
        return ("malware", row["about"])
    return (row["kind"], row["actor"].lower(), row["text"], row["detail"])


def lines(rows) -> list[dict]:
    """The alerts as a message lists them: identical ones on one line, and one of each kind, worst first, before a
    second of any."""
    together: dict[tuple, list] = {}
    for r in rows:
        together.setdefault(_same(r), []).append(r)
    found = []
    for same in together.values():
        last = max(same, key=lambda r: r["happened_at"])
        line = {**{k: last[k] for k in ("kind", "severity", "actor", "ip")}, "_id": same[0]["key"], "count": len(same)}
        line |= {"time": last["happened_at"], "text": last["text"], "detail": last["detail"]}
        if len(same) > 1 and last["kind"] == "malware":
            line["text"] = f"Malware found in {len(same):,} files on {last['about'].split('|', 1)[1]}"
        found.append(line)
    firsts, rest, had = [], [], set()
    for line in found:
        (rest if line["kind"] in had else firsts).append(line)
        had.add(line["kind"])
    return firsts + rest


def item(alert: dict) -> alerts.Item:
    kind = str(alert.get("kind") or "")
    count = alert.get("count") or 1
    if kind == ledger.STOPPED:
        by = str(alert.get("detail") or "")
    else:
        by = f"by {alert.get('actor') or 'someone'}, "
        by += (f"{count:,} times, last on " if count > 1 else "") + when(alert.get("time"))
        if alert.get("detail"):
            by += f"; {alert['detail']}"
    label = LABELS.get(kind, kind)
    return alerts.Item(
        str(alert.get("severity") or "medium"),
        label,
        str(alert.get("text") or ""),
        by,
        {
            "type": kind,
            "time": alert.get("time"),
            "actor": alert.get("actor") or None,
            "ip": alert.get("ip") or None,
            "detail": alert.get("detail") or None,
            "count": count,
        },
        label=label,
        key=f"audit:{alert['_id']}" if alert.get("_id") else "",
    )


def message(base_url: str, tenant, found: list[dict]) -> alerts.Message:
    n = len(found)
    home = alerts.tenant_link(base_url, tenant)
    title = f"{tenant['name']}: " + (
        str(found[0].get("text")) if n == 1 else f"{n:,} things to check in mail and files"
    )
    if all(f.get("kind") == ledger.STOPPED for f in found):
        text = "Nothing that happens there can be alerted on until it works again. Check with the client what changed."
        link, button = f"{home}/audit-addon", "Open the audit log add-on"
    else:
        text = (
            "Read from the client's Microsoft 365 audit log. If you didn't expect "
            + ("it" if n == 1 else "one")
            + ", check with the client who did it and why."
        )
        link, button = f"{home}/data/{KEY}", "Open Files and mailbox access"
    return alerts.Message(
        EVENT,
        title,
        text,
        link,
        dict(tenant),
        items=[item(a) for a in found[:MAX_ITEMS]],
        left_out=max(0, n - MAX_ITEMS),
        button=button,
        noun="event",
    )


# -- Sending ------------------------------------------------------------------------------------------------------


def send(conn, alerting: alerts.Alerting, tenant_id: int, due: datetime | None = None, run_id=None) -> bool | None:
    """Send the client's waiting alerts: all of them, or those ``due`` by then. Call it inside ``reading.only_one``,
    so that no two threads send the same one. Returns whether they were taken, None when
    there was nothing to send. Never raises."""
    if gate.quiet(conn):
        return None  # they wait
    try:
        return _send(conn, alerting, tenant_id, due, run_id)
    except Exception:  # one client's mustn't hold up everyone's
        log.exception("Sending the audit log alerts failed")
        ledger.failed(conn, ledger.waiting(conn, tenant_id, due), datetime.now(UTC))
        return False


def _send(conn, alerting: alerts.Alerting, tenant_id: int, due: datetime | None, run_id) -> bool | None:
    rows = ledger.waiting(conn, tenant_id, due)
    if not rows:
        return None
    tenant = alerts.alerted_tenant(conn, tenant_id)
    s = alerts.settings(conn, tenant_id)
    kinds = kinds_wanted(conn, s) if tenant is not None and addon.enabled(conn) else set()
    unwanted = [r for r in rows if not kinds or (r["kind"] not in kinds and r["kind"] != ledger.STOPPED)]
    ledger.forget(conn, unwanted)
    gone = {r["id"] for r in unwanted}
    rows = [r for r in rows if r["id"] not in gone]
    outcome = None
    if new := [r for r in rows if not r["batch"]]:
        outcome = _send_batch(conn, alerting, tenant, s, new, ledger.together(conn, new), run_id)
    before = sorted((r for r in rows if r["batch"]), key=lambda r: r["batch"])  # sorted keeps each one's own order
    for name, batch in groupby(before, key=lambda r: r["batch"]):
        took = _send_batch(conn, alerting, tenant, s, list(batch), name, run_id)
        outcome = took if outcome is None else outcome or took
    return outcome


def _send_batch(conn, alerting, tenant, s: dict, rows, name: str, run_id) -> bool | None:
    post = message(alerting.base_url, tenant, lines(rows))
    post.once = f"audit:{name}"
    took = alerts.deliver(conn, alerting, post, run_id, s)
    if took:
        ledger.sent(conn, rows)
    elif took is False:
        if dropped := ledger.failed(conn, rows, datetime.now(UTC)):
            days = plural(ledger.GIVE_UP_AFTER.days, "day")
            audit(
                conn,
                None,
                "alert_dropped",
                tenant["id"],
                f"{EVENT}: {plural(dropped, 'alert')} given up on after {days}. What happened is still in the client's "
                "Files and mailbox access report.",
            )
    elif not gate.quiet(conn):  # every destination leaves these out
        ledger.forget(conn, rows)
    return took


def after_run(conn, alerting: alerts.Alerting | None, run_id: int, status: str) -> bool | None:
    """Send everything waiting for the client whose nightly collection of the audit log just finished. Returns
    whether a message was taken, None if none was needed. Never raises."""
    try:
        if alerting is None or status not in ("succeeded", "partial"):
            return None  # what a failed one found is sent by the day's pass
        run = conn.execute("SELECT tenant_id, collector FROM runs WHERE id = ?", (run_id,)).fetchone()
        if run is None or run["collector"] != COLLECTOR:
            return None
        with reading.only_one(conn, run["tenant_id"]):
            return send(conn, alerting, run["tenant_id"], run_id=run_id)
    except Exception:
        log.exception("Sending the audit log alerts failed")
        return False


def sample_message(base_url: str) -> alerts.Message:
    """What an audit log alert looks like, for the settings page's test button. Names no real tenant."""
    at = datetime.now(UTC).strftime(ISO)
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
