"""Ready for real clients: what keeps an MSP safe once Office Sentry holds its clients' data.

The setup steps (``first_run.py``) end when the first collection has finished. These start there: would losing the
server tomorrow lose anything, and would anybody hear of it. Settings → System status → Ready for real clients.

**Office Sentry ticks what it can see for itself** (``Seen.done``), every time the page is opened, so a cloud backup
that stops working takes its tick away. Where it can't see, an Administrator answers ``Item.ask``, and the page says
who did. An answer doesn't outlast what it was about: new keys want saving again (``_keys_changed``), a restore tried
by hand counts for a year, a monitor that stops asking is asked about, and what was said of one server isn't
carried to another (``SERVERS_OWN`` in ``carry_over.py``, and ``after_restore`` for the command line).

Nothing here shows, reads or stores a key: ``_marks`` is made from public halves only. The answers, and
when a monitor last asked ``/health/ready`` with its token, are two rows of ``settings``.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import backup_copies, cloud_backups, first_run, reach, system_alerts, system_health, tenant_keys
from .config import SECRETS_FILE
from .db import audit, transaction, try_write, utcnow
from .devices import parse_ts
from .text import plural

log = logging.getLogger(__name__)

ANSWERS = "real_clients.answers"  # {item: {"state", "by", "at", "marks"}}
ASKED = "real_clients.asked"  # {"hours": those in which a monitor asked with its token}, for a day
UPSERT = "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value"

DONE, LEFT_OUT, OPEN = "done", "left_out", "open"
ACTIONS = {DONE: "real_clients_confirmed", LEFT_OUT: "real_clients_left_out", OPEN: "real_clients_reopened"}

TRIED_COUNTS = timedelta(days=365)  # a restore somebody tried by hand
HOUR = "%Y-%m-%dT%H"
REGULAR = 3  # different hours of a day in which a monitor asked: more than somebody trying it
LATELY = timedelta(hours=3)
DAY = timedelta(days=1)

# What was said about this server itself, so a restore on another one doesn't bring the answer along.
OF_THE_SERVER = ("elsewhere", "disk", "watching")
# With either of these missing, losing the server loses something.
SURVIVAL = ("keys", "elsewhere")

IN_DOCKER = Path("/keys") / SECRETS_FILE  # where docker-compose.yml puts it


@dataclass(frozen=True)
class Seen:
    """What Office Sentry can tell about an item by itself."""

    done: bool = False
    text: str = ""
    blocks: bool = False  # it can see that this isn't so, so nobody can say it is


@dataclass(frozen=True)
class Item:
    key: str
    title: str
    why: str
    how: tuple[str, ...] = ()
    ask: str = ""  # what an Administrator says by ticking it; "" when only Office Sentry can tell
    commands: str = ""
    links: tuple[tuple[str, str, str], ...] = ()  # (endpoint, its anchor, the button's words)
    seen: Seen = field(default_factory=Seen)


@dataclass(frozen=True)
class Line:
    """An item and where it stands: ``state`` is DONE, LEFT_OUT or OPEN."""

    item: Item
    state: str
    by: str = ""  # "" when Office Sentry saw it for itself
    at: str = ""
    note: str = ""  # why an answer given before no longer counts


class AnswerError(ValueError):
    """Why an answer can't be taken, in words for the person."""


def _stored(conn, key: str) -> dict:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    try:
        found = json.loads(row["value"]) if row else {}
    except ValueError:
        return {}
    return found if isinstance(found, dict) else {}


def answers(conn) -> dict[str, dict]:
    return {k: v for k, v in _stored(conn, ANSWERS).items() if isinstance(v, dict)}


# -- What Office Sentry can see -----------------------------------------------------------------------------------


def _when(stamp: str) -> str:
    at = parse_ts(stamp)
    return f"{at.day} {at:%B %Y}" if at else "a day that wasn't recorded"


def _short(value) -> str:
    return hashlib.sha256(str(value).encode()).hexdigest()[:16] if value else ""


def _marks(conn) -> dict[str, str]:
    """What tells today's keys from later ones: fingerprints of the public halves of the worker's key and of the one
    that signs backups, and of the recovery key's."""
    public = tenant_keys.published(conn)
    cloud = cloud_backups.destination(conn)
    return {
        "worker": tenant_keys.key_id(public) if public else "",
        "signer": _short((backup_copies.published(conn) or {}).get("signer")),
        "recovery": _short(cloud["recovery_public"]) if cloud else "",
    }


def _keys_changed(conn, answer: dict) -> bool:
    """Whether there's a key now that there wasn't when somebody said they were all saved. One that's gone (cloud
    backups turned off) needs no saving."""
    then = answer.get("marks") or {}
    if any(now and now != then.get(name) for name, now in _marks(conn).items()):
        return True
    return (
        conn.execute(
            "SELECT 1 FROM audit_log WHERE action = 'keys_rotated' AND ts > ? LIMIT 1", (answer.get("at") or "",)
        ).fetchone()
        is not None
    )


def _keys(conn, cfg) -> Item:
    own = tenant_keys.published(conn) is not None  # the worker has a file of its own
    cloud = cloud_backups.destination(conn) is not None
    commands = ""
    if os.environ.get("OFFICESENTRY_ENCRYPTION_KEYS"):
        how = [
            "Your keys are in environment variables, not a file. Save the values of OFFICESENTRY_SECRET_KEY, "
            "OFFICESENTRY_ENCRYPTION_KEYS and any other OFFICESENTRY_ setting that ends in KEY or KEYS."
        ]
        if own and not os.environ.get("KUBERNETES_SERVICE_HOST"):
            how.append(f"If the worker keeps a {tenant_keys.FILE_NAME} as well, save that too.")
    elif cfg.secrets_file == IN_DOCKER:
        commands = f"docker compose exec web cat {IN_DOCKER.as_posix()}"
        if own:
            commands += f"\ndocker compose exec worker cat {tenant_keys.DOCKER_FILE.as_posix()}"
        how = [
            f"Run {'these' if own else 'this'} on the server, in the folder with docker-compose.yml. "
            f"{'Each prints one key file' if own else 'It prints the key file'}."
        ]
    else:
        how = [f"The key file on this server is {cfg.secrets_file or cfg.data_dir / SECRETS_FILE}. Copy what's in it."]
    how.append(
        "Save what you get in your password manager, not beside the backups. Office Sentry never shows a key itself."
    )
    if cloud:
        how.append(
            "Save the recovery key for your cloud backups there too. Nothing opens those copies without it. Backups "
            "has a box that checks you still have the right one."
        )
    files = "Both key files" if own else "The key file"
    return Item(
        "keys",
        "The keys are saved somewhere else",
        "A backup is no use on a new server without them.",
        tuple(how),
        f"{files} and the recovery key are saved" if cloud else f"{files} {'are' if own else 'is'} saved",
        commands,
        links=(("backups.index", "", "Open Backups"),) if cloud else (),
    )


def _job(jobs: dict, conn, cfg, now, *names: str) -> tuple[str, dict, bool] | None:
    """The first of these backup jobs that works, else the first there is: (name, job, whether it works)."""
    found = []
    for name in names:
        if job := jobs.get(name):
            done = parse_ts(job.get("last_success"))
            late = done is None or now - done > system_health.stale_after(conn, cfg, name, now)
            found.append((name, job, job.get("ok") is not False and not late))
    return next((f for f in found if f[2]), found[0] if found else None)


def _elsewhere(conn, cfg, jobs: dict, now) -> Item:
    connected = cloud_backups.destination(conn) is not None
    seen = Seen()
    if job := _job(jobs, conn, cfg, now, "cloud", "offsite"):
        name, facts, works = job
        where = "your cloud storage" if name == "cloud" else "your off-site storage"
        last = facts.get("last_success")
        if works:
            seen = Seen(True, f"The newest copy in {where} is from {_when(last)}")
        elif facts.get("ok") is False:
            seen = Seen(text=f"The last try to send a copy to {where} failed", blocks=True)
        else:
            text = f"Nothing has gone to {where} since {_when(last)}" if last else f"No copy is in {where} yet"
            seen = Seen(text=text, blocks=True)
    elif connected:
        seen = Seen(text="Cloud storage is connected. The first copy goes there a day later")
    return Item(
        "elsewhere",
        "A backup is kept somewhere else",
        "The nightly backups are on this server. If it's lost, so are they.",
        (
            "Connect cloud storage under Backups. Every backup then goes there too, encrypted so that only you can "
            "open it. Use a different company from the one that runs this server.",
            "If you copy the backups folder to another place yourself, say so here. Office Sentry can't see that.",
        ),
        "We copy the backups somewhere else ourselves",
        links=(("backups.index", "", "Open Backups") if connected else ("backups.cloud", "", "Connect cloud storage"),),
        seen=seen,
    )


def _restore(conn, cfg, jobs: dict, now) -> Item:
    seen = Seen()
    if job := _job(jobs, conn, cfg, now, "cloud_test", "restore_check"):
        _, facts, works = job
        last = facts.get("last_success")
        if works:
            seen = Seen(True, f"A copy from off this server was opened and checked on {_when(last)}. It's done weekly")
        elif facts.get("ok") is False:
            seen = Seen(text="The last test of a copy failed", blocks=True)
        elif last:
            seen = Seen(text=f"No copy has been tested since {_when(last)}")
    if not seen.done:
        row = conn.execute("SELECT MAX(ts) FROM audit_log WHERE action = 'backup_restored'").fetchone()
        at = parse_ts(row[0])
        if at and now - at < TRIED_COUNTS and not seen.blocks:
            seen = Seen(True, f"A backup was restored on {_when(row[0])}")
    return Item(
        "restore",
        "A backup has been tried",
        "Until one has been opened, you don't know that it works.",
        (
            "With cloud storage connected, Office Sentry downloads a copy every week, opens it and checks it. Test the "
            "newest copy, under Backups, does it now.",
            "If you copy them yourself, open one on another computer with the check-backup command. It only reads the "
            "copy, so nothing is collected or sent from there.",
        ),
        "We've opened one and it was fine",
        links=(("backups.index", "", "Open Backups"),),
        seen=seen,
    )


def _dm_encrypted(device: Path, depth: int = 0) -> bool:
    """Whether everything a Linux block device is made of is under dm-crypt (LUKS): itself, or each disk below it."""
    try:
        if (device / "dm" / "uuid").read_text(encoding="utf-8").startswith("CRYPT-"):
            return True
    except OSError:
        pass
    if depth > 8:
        return False
    if (device / "partition").exists():  # a part of a disk: what the whole disk is made of
        device = device.resolve().parent
    try:
        below = list((device / "slaves").iterdir())
    except OSError:
        return False
    return bool(below) and all(_dm_encrypted(d.resolve(), depth + 1) for d in below)


def disk_encrypted(path: Path, devices: Path = Path("/sys/dev/block")) -> bool:
    """Whether the disk ``path`` is on is encrypted by this server's own Linux. False only means it can't be seen: a
    hosting company that encrypts its disks, BitLocker and some file systems don't show here."""
    try:
        number = os.stat(path).st_dev
        return _dm_encrypted((devices / f"{os.major(number)}:{os.minor(number)}").resolve(strict=True))
    except (OSError, AttributeError):  # not Linux, or nothing there by that number
        return False


def _disk(cfg) -> Item:
    return Item(
        "disk",
        "The server's disk is encrypted",
        "Without it, whoever gets the disk or an old copy of it can read your clients' data.",
        (
            "Office Sentry can't see this from inside, so look at your hosting account. Azure and Google Cloud encrypt "
            "every disk. On AWS it's a choice made for each one. Elsewhere, ask them.",
            "On your own machine, look for BitLocker on Windows. On Linux, lsblk shows crypt beside an encrypted disk.",
            "If it isn't encrypted, the usual way is to move to a new server that is, by restoring a backup there.",
        ),
        "The disk is encrypted",
        seen=Seen(True, "This server encrypts the disk the data is on") if disk_encrypted(cfg.data_dir) else Seen(),
    )


def _second_admin(conn) -> Item:
    rows = conn.execute(
        "SELECT username, last_login_at FROM users WHERE role = 'admin' AND disabled = 0 ORDER BY id"
    ).fetchall()
    been = [r for r in rows if r["last_login_at"]]
    waiting = [r["username"] for r in rows if not r["last_login_at"]]
    if len(been) > 1:
        seen = Seen(True, f"{plural(len(been), 'Administrator')} can sign in")
    elif waiting:
        who = waiting[0] if len(waiting) == 1 else plural(len(waiting), "other Administrator")
        seen = Seen(text=f"{who} {'has' if len(waiting) == 1 else 'have'} never signed in")
    else:
        seen = Seen(text="There's one Administrator")
    return Item(
        "admin",
        "A second person can get in",
        "If the only Administrator is away or loses their phone, nobody can change anything here.",
        (
            "Add somebody you trust as an Administrator, and ask them to sign in once. It's ticked when they have.",
            "If you work alone, leave this out. Whoever can open the server can still make an Administrator there.",
        ),
        links=(("admin.users", "", "Open Users"),),
        seen=seen,
    )


def _warnings(conn) -> Item:
    found = system_alerts.channels(conn)
    ways = [plural(found["email"], "team contact") + " by email"] if found["email"] else []
    ways += [f"your {found['webhook']} webhook"] if found["webhook"] else []
    link = ("email.overview", "team", "Add your team")
    if not found["on"]:
        seen, link = Seen(text="Turned off under Alerts"), ("alerts.settings", "", "Open Alerts")
    elif ways and found["email"] and not found["webhook"] and found["email_failed"]:
        seen = Seen(text="The last email Office Sentry tried to send failed")
        link = ("email.settings", "", "Open Email delivery")
    elif ways:
        seen = Seen(True, f"They go to {' and '.join(ways)}")
    elif found["all_gone"]:
        seen = Seen(text="The account of every team contact is disabled or deleted")
    elif not found["mail_ready"]:
        seen, link = Seen(text="Email delivery isn't set up"), ("email.settings", "", "Set up email delivery")
    else:
        seen = Seen(text="Email works, but there are no team contacts")
    return Item(
        "warnings",
        "Someone gets the warnings",
        "Office Sentry tells your team when a backup fails, the disk fills up or collection stops.",
        (
            "Set up Email delivery, then add your team under Planning, To send. A Teams or Slack webhook "
            "under Alerts does as well.",
        ),
        links=(link,),
        seen=seen,
    )


def _asked(conn) -> list[datetime]:
    """The hours of a day in which ``/health/ready`` was last asked with the monitoring token, in order."""
    hours = _stored(conn, ASKED).get("hours")
    found = []
    for hour in hours if isinstance(hours, list) else []:
        try:
            found.append(datetime.strptime(hour, HOUR).replace(tzinfo=UTC))
        except (TypeError, ValueError):
            continue
    return sorted(found)


def note_asked(conn, now: datetime | None = None) -> None:
    """A monitor asked ``/health/ready`` with the monitoring token. Only then: anybody may ask without one, and a
    stranger's visit stores nothing and says nothing of whether anyone is watching. One small write an hour at most,
    which never fails the answer."""
    this = (now or datetime.now(UTC)).replace(minute=0, second=0, microsecond=0)
    try:
        hours = _asked(conn)
        if this in hours:
            return
        kept = [at.strftime(HOUR) for at in (*hours, this) if this - DAY < at <= this]
        try_write(conn, UPSERT, (ASKED, json.dumps({"hours": kept})))
    except Exception:
        log.debug("Noting that a monitor asked failed", exc_info=True)


def _watching(conn, cfg, now) -> Item:
    hours = _asked(conn)
    address = f"{cfg.base_url.rstrip('/')}/health/ready"
    seen = Seen()
    if len(hours) >= REGULAR:  # not somebody trying the token by hand
        if now - hours[-1] < LATELY:
            seen = Seen(True, "A monitor with your token asks regularly")
        else:
            seen = Seen(text=f"The monitor with your token last asked on {_when(hours[-1].isoformat())}")
    where = "such as UptimeRobot, Better Stack or Uptime Kuma on another machine"
    if reach.of(conn, cfg).closed:
        where = (
            "such as Uptime Kuma, on another machine in your own network, because this one is closed to the internet"
        )
    return Item(
        "watching",
        "Something watches the server",
        "When the whole server is down, it can't tell you so itself.",
        (
            f"Add this address to a free uptime monitor, {where}. Have it check every 5 minutes and tell you when the "
            "answer isn't 200.",
            "If you give it a monitoring token from System status, this is ticked by itself after a few hours.",
        ),
        "Our monitor is set up",
        address,
        links=(("system.status", "monitoring", "Open System status"),),
        seen=seen,
    )


# -- The list -----------------------------------------------------------------------------------------------------


def items(conn, cfg, now: datetime | None = None) -> list[Item]:
    """Every item, in the order to do them. One that can't be worked out stays open and says so."""
    now = now or datetime.now(UTC)
    jobs = system_health.assess(conn, cfg, now, only=("backup",)).checks[0].data.get("jobs") or {}
    return [
        _keys(conn, cfg),
        _elsewhere(conn, cfg, jobs, now),
        _restore(conn, cfg, jobs, now),
        _disk(cfg),
        _second_admin(conn),
        _warnings(conn),
        _watching(conn, cfg, now),
    ]


def _outlived(conn, item: Item, answer: dict, now: datetime) -> str:
    """Why what somebody said no longer counts, or ""."""
    at = parse_ts(answer.get("at"))
    if at is None:
        return "It isn't known when this was said"
    if item.key == "keys" and _keys_changed(conn, answer):
        return f"The keys have changed since {answer.get('by')} saved them on {_when(answer['at'])}. Save them again"
    if item.key == "restore" and now - at > TRIED_COUNTS:
        return f"The last try was on {_when(answer['at'])}, over a year ago"
    if item.key == "watching" and len(hours := _asked(conn)) >= REGULAR and hours[-1] > at:
        return item.seen.text  # a monitor was seen after this was said, and has stopped
    return ""


def lines(conn, cfg, now: datetime | None = None) -> list[Line]:
    now = now or datetime.now(UTC)
    said, found = answers(conn), []
    for item in items(conn, cfg, now):
        answer = said.get(item.key) or {}
        state, by, at, note = OPEN, "", "", ""
        if item.seen.done:
            state = DONE
        elif answer.get("state") == LEFT_OUT:
            state, by, at = LEFT_OUT, answer.get("by") or "", answer.get("at") or ""
        elif answer.get("state") == DONE and item.ask and not item.seen.blocks:
            note = _outlived(conn, item, answer, now)
            if not note:
                state, by, at = DONE, answer.get("by") or "", answer.get("at") or ""
        found.append(Line(item, state, by, at, note))
    return found


def answer(conn, cfg, key: str, state: str, by: str) -> None:
    """Say an item is so (DONE), leave it out (LEFT_OUT), or take either back (OPEN)."""
    item = next((i for i in items(conn, cfg) if i.key == key), None)
    if item is None or state not in ACTIONS:
        raise AnswerError("That isn't on the list.")
    if state == DONE and (item.seen.blocks or not item.ask):
        raise AnswerError(f"{item.title}: {item.seen.text or 'Office Sentry ticks this one itself'}.")
    with transaction(conn):
        said = answers(conn)
        said.pop(key, None)
        if state != OPEN:
            said[key] = {"state": state, "by": by, "at": utcnow()}
        if state == DONE and key == "keys":
            said[key]["marks"] = _marks(conn)
        conn.execute(UPSERT, (ANSWERS, json.dumps(said)))
        audit(conn, by, ACTIONS[state], detail=item.title)


def kept_elsewhere(conn) -> bool:
    """Whether an Administrator said they copy the backups somewhere else themselves."""
    return (answers(conn).get("elsewhere") or {}).get("state") == DONE


def after_restore(conn) -> None:
    """After a restore on the command line, where there's nothing to say whether it's the same server: ask again about
    the server itself. (A restore from the portal keeps today's answers, ``carry_over.SERVERS_OWN``.)"""
    said = answers(conn)
    left = {k: v for k, v in said.items() if k not in OF_THE_SERVER}
    if left != said:
        conn.execute(UPSERT, (ANSWERS, json.dumps(left)))
    conn.execute("DELETE FROM settings WHERE key = ?", (ASKED,))


def left(conn, cfg) -> tuple[int, int] | None:
    """(still open, all) for the reminder on the home pages, or None when there's nothing to say: the setup steps are
    still showing, or nothing is open."""
    if first_run.pending(conn) is not None:
        return None
    found = lines(conn, cfg)
    still = sum(x.state == OPEN for x in found)
    return (still, len(found)) if still else None
