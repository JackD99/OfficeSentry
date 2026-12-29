"""System alerts: tell the MSP's team when Office Sentry itself needs attention.

Sent through the channels Office Sentry already uses: an email to the team contacts
(when email delivery is set up) and each alert destination set up (``alerts.deliver``: the Teams, Slack or
webhook alert, when it's on),
for these problems found by ``system_health``:

* **worker**: the background worker has stopped (down for ``WORKER_GRACE``, so a restart
  during an update doesn't alert). The worker can't report its own absence, so the
  portal watches it: ``start_watchdog`` runs a thread in each web process;
* **backup**: a backup job's last attempt failed, or one is overdue (26 hours for the
  nightly copies, 8 days for the weekly restore check), once backups are set up at all;
* **disk**: the data folder's disk is over 85% full (cleared under 80%, so it doesn't
  flap around the line), or so full that reading has paused (``gate.room``). It goes even when
  the disk can't take a record of it;
* **collection**: most tenants failed the last scheduled collection, or nothing has
  been collected for longer than the schedule allows while the worker runs;
* **shared**: a source stopped the same way at most clients (``shared_faults.py``), so it's
  probably Microsoft. It's sent once for them all, in place of an alert for each client
  (``alerts.after_run``), again when another source joins it, and repeated weekly at most:
  there's nothing for anyone to do;
* **erase**: what a deleted tenant left on disk couldn't be erased (``lifecycle.erase``).

The worker checks all but the first once a minute (the ``system_alerts`` periodic job).
Certificate expiry has its own warnings at 60, 30 and 7 days (``cert_lifecycle``).

Each problem alerts once when it starts, again every ``REMIND`` (``REMINDERS``) while it lasts, and once
when it clears. An alert that reached none of the channels set up (the mail server or the
webhook refused it) isn't counted as sent: it's tried again after ``RETRY``. Its state is a
``settings`` row (``system_alert.<key>``) changed in a write transaction before anything is
sent, so two web processes never both send.
The admin turns these on or off with ``alerts.system`` on the Alerts page.
"""

from __future__ import annotations

import json
import logging
import os
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from . import alerts, mailer, system_health
from .db import audit, connect, is_full, transaction
from .devices import parse_ts
from .schedule import periodic
from .text import duration
from .times import ISO

log = logging.getLogger(__name__)

WORKER_GRACE = timedelta(minutes=10)
REMIND = timedelta(hours=24)
REMINDERS = {"shared": timedelta(days=7)}  # the others: ``REMIND``
RETRY = timedelta(minutes=15)  # after an alert no channel took
DISK_CLEAR = 80  # percent: a disk alert clears below this
STATE_PREFIX = "system_alert."
WORKER_KEYS = ("backup", "disk", "collection", "shared", "erase")  # checked by the worker
WEB_KEYS = ("worker",)  # checked by the portal
STATUS_PATH = "/admin/status"


@dataclass
class Problem:
    key: str
    title: str  # "Office Sentry's background worker has stopped"
    text: str  # what is happening and what it stops
    fix: str  # what to do
    since: datetime | None = None  # when it started, when known better than "now"
    data: dict = field(default_factory=dict)


RESOLVED = {
    "worker": "Office Sentry's background worker is running again",
    "backup": "Office Sentry's backups are working again",
    "disk": f"Office Sentry's disk is under {DISK_CLEAR}% full again",
    "collection": "Collection is working again",
    "shared": "What had stopped at most clients is being read again",
    "erase": "Deleted client data is now erased from the server",
}
LABELS = {
    "worker": "Worker stopped",
    "backup": "Backup failed",
    "disk": f"Disk over {system_health.DISK_WARN}% full",
    "collection": "Most clients failed to collect",
    "shared": "Stopped at most clients",
    "erase": "Deleted client data not erased",
}


# -- Detecting ---------------------------------------------------------------------------------


def detect(key: str, health: system_health.Health, state: dict | None, now: datetime) -> Problem | None:
    check = health.check(key)
    if check is None:
        return None
    if key == "worker":
        if check.status == system_health.OK:
            return None
        seen = parse_ts(check.data.get("last_seen"))
        text = (
            f"It last checked in {duration((now - seen).total_seconds())} ago." if seen else "It isn't checking in."
        ) + (
            " Until it runs again, no client is collected and no scheduled "
            "report, email alert or certificate warning goes out."
        )
        return Problem(
            key,
            "Office Sentry's background worker has stopped",
            text,
            system_health.WORKER_FIX,
            since=seen,
            data=check.data,
        )
    if key == "disk":
        used = check.data.get("used_percent") or 0
        paused = check.data.get("reading_paused")
        if used < system_health.DISK_WARN and not paused and not (state and used >= DISK_CLEAR):
            return None
        title = f"Office Sentry's disk is {used:.0f}% full"
        text = f"{check.summary}. When it fills, collections, backups and database upgrades fail."
        if paused:
            title, text = "Office Sentry has stopped reading clients because its disk is full", check.summary
        return Problem(
            key,
            title,
            text,
            system_health.DISK_FIX,
            data=check.data,
        )
    if key == "backup":
        if check.status == system_health.OK or not check.data.get("configured"):
            return None  # an install that never set up backups sees it on the page, not in a nightly alert
        return Problem(
            key,
            "Office Sentry's backup needs attention: " + check.summary[0].lower() + check.summary[1:],
            "Without a recent backup, a failed disk or a bad update loses data.",
            check.fix,
            data=check.data,
        )
    if key == "erase":
        if check.status == system_health.OK:
            return None
        return Problem(
            key,
            check.summary,
            "Until it is, the deleted client's data can still be read from the database files on the server.",
            check.fix,
            data=check.data,
        )
    if key == "collection":
        if check.status == system_health.OK or check.data.get("last_success") is None:
            return None  # nothing ever collected is onboarding, not an outage
        running = health.check("worker")
        if running is not None and running.status != system_health.OK:
            return None  # the worker alert already says why
        if check.data.get("shared"):
            return None  # so does the one about what stopped at most clients
        return Problem(
            key,
            check.summary,
            "Reports and checks show older data until collection works again.",
            check.fix,
            data=check.data,
        )
    if key == "shared":
        if not check.data.get("sources"):
            return None
        return Problem(
            key,
            f"{check.data['whose']}: {check.data['what']}",
            check.data["works"],
            check.fix,
            data={"sources": check.data["sources"]},
        )
    return None


# -- State ---------------------------------------------------------------------------------------


def _load(conn, key: str) -> dict | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (STATE_PREFIX + key,)).fetchone()
    try:
        return json.loads(row["value"]) if row else None
    except ValueError:
        return None


def _save(conn, key: str, state: dict) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (STATE_PREFIX + key, json.dumps(state)),
    )


def states(conn) -> dict[str, dict]:
    """Every problem being tracked now, by key: {"since", "sent_at", "title"} (for the System status page)."""
    out = {}
    for row in conn.execute("SELECT key, value FROM settings WHERE key LIKE ?", (STATE_PREFIX + "%",)):
        try:
            out[row["key"][len(STATE_PREFIX) :]] = json.loads(row["value"])
        except ValueError:
            continue
    return out


def _decide(conn, key: str, health, now: datetime) -> tuple[str, Problem | None, dict | None] | None:
    """Update ``key``'s state in one write transaction. Returns (action, problem, old state) to send, or None."""
    stamp = now.strftime(ISO)
    with transaction(conn, immediate=True):
        state = _load(conn, key)
        if state is None and key in _unsaved:
            told = _unsaved[key].strftime(ISO)
            state = {"since": told, "sent_at": told, "title": LABELS[key]}
        problem = detect(key, health, state, now)
        if problem is None:
            if state is None:
                return None
            conn.execute("DELETE FROM settings WHERE key = ?", (STATE_PREFIX + key,))
            return ("resolved", None, state) if state.get("sent_at") and key in RESOLVED else None
        if state is None:
            state = {"since": (problem.since or now).strftime(ISO), "sent_at": None}
        state["title"] = problem.title
        sent = parse_ts(state.get("sent_at"))
        since = parse_ts(state.get("since")) or now
        retry = parse_ts(state.get("retry_at"))
        action = None
        news = set(problem.data.get("sources") or ()) - set(state.get("sources") or ()) if key == "shared" else set()
        if retry and now < retry:
            pass  # the last try reached nobody; wait before the next
        elif sent is None and (key != "worker" or now - since >= WORKER_GRACE):
            action = "start"
        elif sent is not None and news:
            action = "start"
        elif sent is not None and now - sent >= REMINDERS.get(key, REMIND):
            action = "reminder"
        if action:
            if key == "shared":
                state["sources"] = sorted({*(state.get("sources") or ()), *problem.data["sources"]})
            state["previous_sent_at"] = state.get("sent_at")
            state["sent_at"] = stamp
            state.pop("retry_at", None)
        _save(conn, key, state)
        return (action, problem, state) if action else None


def update(app, conn, vault, cfg, keys, now: datetime | None = None) -> list[tuple[str, str]]:
    """Check ``keys`` and send what's due. Returns [(key, action)] for each alert decided on."""
    now = now or datetime.now(UTC)
    also = ["worker"] if "collection" in keys else []
    health = system_health.assess(conn, cfg, now, only=(*keys, *also))
    done = []
    for key in keys:
        try:
            decided = _decide(conn, key, health, now)
        except Exception as exc:
            if key == "disk" and is_full(exc):
                if _tell_unsaved(app, conn, vault, cfg, health, now):
                    done.append((key, "start"))
                continue
            log.exception("Checking for a %s system alert failed", key)
            continue
        if decided:
            action, problem, state = decided
            told = _send(app, conn, vault, cfg, key, action, problem, state, now)
            if told is False and action != "resolved":
                _not_sent(conn, key, state, now)
            elif key == "shared" and action != "resolved":
                _went_nowhere(conn, key, told is None)
            done.append((key, action))
        _unsaved.pop(key, None)  # it's in the database now, or over
    return done


# When an alert about the disk went that couldn't be kept in the database, because the disk was full. Remembered by
# this process, so it goes once a day like any other, and kept once there's room (``_decide``).
_unsaved: dict[str, datetime] = {}


def _tell_unsaved(app, conn, vault, cfg, health, now: datetime) -> bool:
    problem = detect("disk", health, None, now)
    last = _unsaved.get("disk")
    if problem is None or (last and now - last < REMIND):
        return False
    _unsaved["disk"] = now
    if _send(app, conn, vault, cfg, "disk", "start", problem, None, now) is False:
        _unsaved["disk"] = now - REMIND + RETRY
    return True


def _went_nowhere(conn, key: str, nowhere: bool) -> None:
    """Keep whether nothing that's set up takes an alert like this one."""
    with transaction(conn, immediate=True):
        current = _load(conn, key)
        if current is not None and bool(current.get("nowhere")) != nowhere:
            _save(conn, key, {**current, "nowhere": nowhere})


def nowhere(conn, key: str) -> bool:
    """Whether the alert about ``key`` had nothing to go through, so whoever counts on it has to tell people another
    way."""
    return bool((_load(conn, key) or {}).get("nowhere"))


def _not_sent(conn, key: str, state: dict, now: datetime) -> None:
    """Every channel set up refused the alert: undo "sent", so it goes again after ``RETRY``."""
    try:
        with transaction(conn, immediate=True):
            current = _load(conn, key)
            if current is None or current.get("sent_at") != state.get("sent_at"):
                return  # cleared, or another process sent it since
            current["sent_at"] = current.pop("previous_sent_at", None)
            current["retry_at"] = (now + RETRY).strftime(ISO)
            _save(conn, key, current)
    except Exception:
        log.exception("Recording that a %s system alert wasn't sent failed", key)


def channels(conn) -> dict:
    """Who hears about these problems now: ``email`` is how many team contacts, ``webhook`` its kind or None. On the
    System status page and in ``real_clients``."""
    from . import delivery

    s = alerts.settings(conn)
    ready = mailer.is_configured(mailer.mail_settings(conn))
    gets, gone = delivery.system_contacts(conn)
    last = conn.execute("SELECT status FROM email_deliveries ORDER BY id DESC LIMIT 1").fetchone()
    return {
        "on": s["alerts.system"] == "1",
        "mail_ready": ready,
        "email": len(gets) if ready else 0,
        "email_failed": bool(last and last["status"] == "failed"),
        "all_gone": bool(ready and gone and not gets),
        "webhook": alerts.FORMATS.get(s["alerts.format"])
        if s["alerts.enabled"] == "1" and s["alerts.url_enc"]
        else None,
    }


# -- Sending -------------------------------------------------------------------------------------


def _message(cfg, key: str, action: str, problem: Problem | None, state: dict | None, now: datetime) -> alerts.Message:
    link = cfg.base_url.rstrip("/") + STATUS_PATH
    if action == "resolved":
        since = parse_ts((state or {}).get("since"))
        lasted = f" It lasted about {duration((now - since).total_seconds())}." if since else ""
        return alerts.Message(
            f"system.{key}.resolved",
            RESOLVED[key],
            f"Resolved: {(state or {}).get('title') or LABELS[key]}.{lasted}",
            link,
            extra={"system": {"problem": key, "state": "resolved"}},
            key=f"system:{key}",
            resolves=True,
        )
    title = ("Still not fixed: " if action == "reminder" else "") + problem.title
    return alerts.Message(
        f"system.{key}",
        title,
        f"{problem.text} {problem.fix}",
        link,
        extra={"system": {"problem": key, "state": action, **problem.data}},
        severity="high",
        key=f"system:{key}",
    )


def _email(app, conn, vault, cfg, key: str, action: str, problem: Problem | None, message: alerts.Message) -> str:
    """Email the team contacts. Returns what happened, for the audit log."""
    from . import delivery

    contacts, left = delivery.system_contacts(conn)
    team = [c["email"] for c in contacts]
    if app is None or not team or not mailer.is_configured(mailer.mail_settings(conn)):
        return "email not set up"
    look, inline = delivery.email_brand(conn)
    asks = key != "shared"  # nothing to do about that one
    subject = ("Resolved: " if action == "resolved" else "Action needed: " if asks else "") + message.title
    html = delivery.render(
        app,
        "emails/system.html",
        subject=subject,
        action=action,
        title=message.title,
        text=problem.text if problem else message.text,
        fix=problem.fix if problem else "",
        href=message.link,
        opens="Open System status" if key in LABELS else message.button,
        lasts=key in LABELS,
        asks=asks,
        reminds="weekly" if key in REMINDERS else "daily",
        **look,
    )
    email = mailer.Email(
        to=team,
        subject=subject,
        html=html,
        inline=inline,
        text=f"{message.title}\n\n{message.text}\n\n{message.link}",
        urgent=True,
    )
    try:
        used, error = mailer.send(conn, vault, email), None
    except mailer.MailError as exc:
        used, error = None, str(exc)
    try:
        delivery.record(
            conn,
            kind="alert",
            email=email,
            subject=subject,
            error=error,
            transport=used,
            trigger="schedule",
            user=None,
            left=left,
        )
    except sqlite3.OperationalError as exc:
        if not is_full(exc):
            raise
        log.warning("The disk is too full to keep a record of the alert about it")
    return f"email failed: {error}"[:200] if error else "email sent"


def _send(
    app, conn, vault, cfg, key: str, action: str, problem: Problem | None, state: dict | None, now: datetime
) -> bool | None:
    """Send one system alert by email and ``alerts.deliver``. Never raises. Returns True when a channel took it, False
    when every channel set up failed (or sending broke), and None when there was nothing to send it through."""
    try:
        s = alerts.settings(conn)
        if s.get("alerts.system") != "1":
            return None
        return _through(app, conn, vault, cfg, key, action, problem, _message(cfg, key, action, problem, state, now), s)
    except Exception:
        log.exception("Sending a %s system alert failed", key)
        return False


def tell_once(app, conn, vault, cfg, problem: Problem, link: str, button: str) -> bool | None:
    """Tell the team about something that isn't checked again here (``left_out.py``), through the same channels and
    under the same switch. Never raises; returns what ``_send`` does."""
    try:
        s = alerts.settings(conn)
        if s.get("alerts.system") != "1":
            return None
        message = alerts.Message(
            f"system.{problem.key}",
            problem.title,
            f"{problem.text} {problem.fix}",
            link,
            extra={"system": {"problem": problem.key, "state": "start", **problem.data}},
            button=button,
            severity="high",
        )
        return _through(app, conn, vault, cfg, problem.key, "start", problem, message, s)
    except Exception:
        log.exception("Sending a %s system alert failed", problem.key)
        return False


def _through(app, conn, vault, cfg, key: str, action: str, problem, message: alerts.Message, s: dict) -> bool | None:
    try:
        mailed = _email(app, conn, vault, cfg, key, action, problem, message)
        outcome, tried, took = [mailed], mailed != "email not set up", mailed == "email sent"
        hooked = alerts.deliver(conn, alerts.Alerting(cfg.base_url, vault, app), message, s=s)
        if hooked is not None:
            outcome.append(f"alert {'posted' if hooked else 'not posted'}")
            tried, took = True, took or bool(hooked)
        if tried and not took:
            outcome.append(f"trying again in {duration(RETRY.total_seconds())}")
        what = LABELS.get(key) or problem.title
        try:
            audit(conn, None, "system_alert", detail=f"{what}, {action}: {'; '.join(outcome)}"[:500])
        except sqlite3.OperationalError as exc:
            if not is_full(exc):
                raise
        return took if tried else None
    except Exception:
        log.exception("Sending a %s system alert failed", key)
        return False


@periodic("system_alerts")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    update(ctx.app, ctx.conn, ctx.vault, ctx.cfg, WORKER_KEYS, ctx.now)


# -- Watching the worker from the portal -----------------------------------------------------------

WATCH_EVERY = 60  # seconds
_watching: dict[str, int | None] = {"pid": None}
_watch_lock = threading.Lock()


def start_watchdog(app, cfg) -> bool:
    """Start this web process's worker watchdog, once per process (gunicorn forks after loading the app,
    so it starts on the first request each process serves). Returns whether it started one now."""
    if cfg.testing:
        return False
    pid = os.getpid()
    if _watching["pid"] == pid:
        return False
    with _watch_lock:
        if _watching["pid"] == pid:
            return False
        _watching["pid"] = pid
    threading.Thread(target=_watch, args=(app, cfg), name="system-watchdog", daemon=True).start()
    return True


def _watch(app, cfg) -> None:
    vault = app.extensions["officesentry.vault"]
    while True:
        time.sleep(WATCH_EVERY)
        try:
            conn = connect(cfg.db_path)
            try:
                update(app, conn, vault, cfg, WEB_KEYS)
            finally:
                conn.close()
        except Exception:  # say "database is locked": try again next minute
            log.exception("Watching the worker failed; trying again in a minute")
