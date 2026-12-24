"""Security alerts about Office Sentry itself: signs that someone has got into an account or the portal.

Four ways of noticing, all in the worker's once-a-minute ``portal_alerts`` job:

* the activity log, read from where the last pass stopped (``_from_log``): a team member signing in from an address
  they haven't used in ``KNOWN_FOR``, two-step sign-in reset or turned off, the API turned on or a token made, data
  set to be kept for less time;
* who holds an Administrator's powers (``_holders``), compared with the last pass, so it's noticed whichever way
  they got them: the user pages, a role, Microsoft sign-in, the command line or the database itself;
* what the nightly look at Office Sentry's own Microsoft app found (``own_app.to_tell``);
* counts (``_refusals``, ``_downloads``): many refused pages in an hour, or far more downloads in a day than that
  person's own busiest day.

They go to every Administrator with an address (``recipients``; the team contacts while none has one) and to each
alert destination set up (``alerts.deliver``). One pass is one message. What no channel took is kept and tried again
after ``RETRY``.

Changing where alerts go would let an intruder silence them, so ``warn_first`` sends that warning during the
request, through the settings as they were *before* the change. When the old way doesn't work (often why it's being
changed), the worker sends it through the new one. There are many ways to stop being told (an account disabled,
demoted or deleted, a Microsoft account connected), so each pass also compares who is told with the last one
(``_dropped``): whoever fell off the list gets that pass's message too, and it says so.

The state between passes holds account names and IDs, the addresses told and alerts still to send, never a secret. The
worker keeps it in a file beside its keys (``OWN``), which the portal can't write. A ``settings`` row
(``STATE_KEY``) has what the portal needs of it, and is where the portal leaves its own warnings. Where the worker has
no folder of its own, that row is all there is. While the file can't be written, on a full disk say, the worker has the
state in memory (``_held``) and alerts still go out. Each value is checked when it's read (``_load``). The parts of a
pass don't depend on each other: one that fails is told once, and stays on System status until it works again
(``trouble``). Admins choose the kinds under *Settings → Alerts*
(``alerts.portal``).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
import time
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime, timedelta
from pathlib import Path

from . import activity_log, alerts, backup_copies, delivery, download_limits, mailer, own_app, plainfile, roles
from .db import AUDIT_NOISE_DAYS, audit, transaction
from .devices import parse_ts
from .schedule import iso, periodic
from .text import one_line, plural, readable

log = logging.getLogger(__name__)

EVENT = "security.portal"
STATE_KEY = "portal_alerts.state"
OWN = "alerts-record.json"
HELP_PATH = "/admin/trouble"
STOP_PAGE = re.compile(r"/admin/backups/stop/[0-9a-f]{40}")  # web.backup_pages.stop_from_alert
APP_PATH = "/admin/trouble/our-app"
KNOWN_FOR = timedelta(days=90)  # an address someone signed in from this recently is theirs
RETRY = timedelta(minutes=15)  # after a message no channel took
ONE_BY_ONE = 60  # seconds to spend on each address by itself, once an email to all of them failed
MAX_PENDING = 100
MAX_TAKEN = 500  # keys of those warnings, remembered
MAX_LEFT = 10  # of the portal's own warnings, taken in at a time
MAX_ROWS = 2000  # activity log rows read in one pass; the next pass reads on from there
MAX_FAR = 5000  # entries with numbers Office Sentry never gives that are read (``activity_log.new``)
AGAIN = timedelta(days=1)  # how far back the activity log is read when the state couldn't be
REFUSED_AT = 25  # refused pages in one hour's activity log row
DOWNLOADS_AT = 40  # downloads in 24 hours: never alerted below this
DOWNLOADS_TIMES = 3  # nor below this many times the person's busiest day in DOWNLOADS_PAST
DOWNLOADS_PAST = timedelta(days=60)
POWERS = ("users.manage", "settings.manage")  # what makes an account as good as an Administrator's to an intruder

LABELS = {
    "new_address": "New sign-in address",
    "powers": "Administrator powers",
    "sign_in": "Two-step sign-in",
    "tokens": "API and auditor links",
    "channels": "Alert settings",
    "retention": "Data kept",
    "refused": "Refused pages",
    "downloads": "Downloads",
    "our_app": "Our Microsoft app",
    "lockdown": "Lockdown",
    "restore": "Restore",
    "backups": "Cloud backups",
    "services": "Connected services",
    "alerts": "Security alerts",
}
ALWAYS = frozenset(
    {"lockdown", "restore", "backups", "services", "alerts"}
)  # sent whatever is ticked: every Administrator has to know


def item(kind: str, severity: str, subject: str, detail: str, key: str) -> alerts.Item:
    return alerts.Item(severity, LABELS[kind], subject, detail, {"kind": kind}, LABELS[kind], f"portal:{key}")


# -- Who is told --------------------------------------------------------------------------------------------


def address_of(user) -> str | None:
    """Where a person's own alerts go: the address they gave, or the Microsoft account they sign in with."""
    return user["alert_email"] or (user["entra_upn"] if mailer.valid_email(user["entra_upn"] or "") else None)


def administrators(conn) -> list[dict]:
    """Every Administrator who can sign in."""
    rows = conn.execute(
        "SELECT id, CAST(username AS BLOB) AS username, CAST(alert_email AS BLOB) AS alert_email,"
        " CAST(entra_upn AS BLOB) AS entra_upn FROM users WHERE role = 'admin' AND disabled = 0"
        " ORDER BY users.username COLLATE NOCASE"
    )
    return [{"id": r["id"]} | {c: readable(r[c], 320) for c in ("username", "alert_email", "entra_upn")} for r in rows]


def _name(conn, user_id: int) -> str:
    return readable(
        conn.execute("SELECT CAST(username AS BLOB) FROM users WHERE id = ?", (user_id,)).fetchone()[0], 320
    )


def _told(conn) -> dict[str, str]:
    """Each address told, and whose it is: every Administrator with one, or the team contacts ("") while none has."""
    found: dict[str, tuple[str, str]] = {}
    for u in administrators(conn):
        if (address := address_of(u)) and mailer.valid_email(address):
            found[address.lower()] = (address, u["username"])
    if found:
        return dict(found.values())
    contacts = conn.execute(
        "SELECT CAST(email AS BLOB) FROM contacts WHERE tenant_id IS NULL ORDER BY name COLLATE NOCASE, email"
    )
    return {email: "" for r in contacts if mailer.valid_email(email := readable(r[0], 320))}


def recipients(conn) -> list[str]:
    """Every Administrator's address, or the team contacts while no Administrator has one."""
    return list(_told(conn))


def _no_longer(addresses, now) -> list[str]:
    still = {a.lower() for a in now}
    return [a for a in addresses if a.lower() not in still]


def leaves_with(conn, user) -> list[str]:
    """The addresses told now that a change to ``user``'s own address takes off the list: theirs, or the team
    contacts while no Administrator has one."""
    return [address for address, name in _told(conn).items() if name in ("", user["username"])]


def email_ready(conn) -> bool:
    return bool(recipients(conn)) and mailer.is_configured(mailer.mail_settings(conn))


# -- State ----------------------------------------------------------------------------------------------------


def _is_text(v) -> bool:
    try:
        return isinstance(v, str) and v.encode() is not None
    except UnicodeEncodeError:  # half a character, which nothing could send
        return False


def _is_number(v) -> bool:
    return type(v) is int and abs(v) <= activity_log.HIGHEST


def _is_list(v, of) -> bool:
    return isinstance(v, list) and all(of(i) for i in v)


def _is_names(v) -> bool:
    return isinstance(v, dict) and all(_is_text(k) and _is_text(i) for k, i in v.items())


def _is_accounts(v) -> bool:
    return _is_names(v) and all(re.fullmatch("[0-9]{1,18}", k) for k in v)


def _is_item(v) -> bool:
    return (
        isinstance(v, dict)
        and set(v) == {"severity", "title", "subject", "detail", "data", "label", "key"}
        and all(_is_text(v[k]) for k in v if k != "data")
        and _is_names(v["data"])
    )


# What each value of the state has to be. One that isn't is left out.
_STATE = {
    "cursor": _is_number,
    "far": lambda v: _is_list(v, _is_number) and len(v) <= MAX_FAR,
    "far_told": _is_number,
    "holders": _is_accounts,
    "admins": _is_accounts,
    "told": _is_names,
    "also": lambda v: _is_list(v, lambda a: _is_text(a) and mailer.valid_email(a)),
    "warned": lambda v: _is_list(v, _is_text),
    "refused": lambda v: _is_list(v, _is_number),
    "downloads": _is_names,
    "api_reads": lambda v: isinstance(v, dict) and all(_is_text(k) and _is_number(n) for k, n in v.items()),
    "retry_at": lambda v: parse_ts(v) is not None,
    "broke": lambda v: _is_list(v, _is_text),
    "mark": _is_text,
    "taken": lambda v: _is_list(v, _is_text),
    "ours": lambda v: _is_list(v, _is_text),
    "unsaved_at": lambda v: parse_ts(v) is not None,
}


@dataclass
class _Held:
    """The state while the worker can't write its file."""

    text: bytes
    told: dict[str, datetime]  # what ``tell`` was given meanwhile, by its words, and when


# By the file's path, and only ever in this process, never in the database. It's lost when the worker stops,
# and what happened since the file was last written is then told again.
_held: dict[Path, _Held] = {}


def _own(cfg) -> Path | None:
    """The worker's own file for the state, beside its keys, or None where it has no folder of its own. Once it's there
    nothing else will do, even when the worker can't read it or write to its folder any more."""
    if cfg is None:
        return None
    if cfg.tenant_keys_file:
        there = cfg.tenant_keys_file.with_name(OWN)
        try:
            there.lstat()
            return there
        except FileNotFoundError:
            pass
        except OSError:
            return there
    path, shared = backup_copies.record_path(cfg, OWN)
    return None if shared else path


def _load(conn, cfg=None) -> dict | None:
    """The state, or None before the first pass. What isn't as Office Sentry writes it is left out, and ``damaged`` then
    has the next pass start over and say so. In the worker (``cfg``) it's its own, with what the portal left for it."""
    row = conn.execute("SELECT CAST(value AS BLOB) FROM settings WHERE key = ?", (STATE_KEY,)).fetchone()
    there = _checked(row[0] or b"") if row else None
    path = _own(cfg)
    if path is None:
        return there
    try:
        state = _checked(_kept(path))
    except FileNotFoundError:  # kept in the database until now
        return there and _believed(there)
    except OSError:
        log.exception("Couldn't read what the security alerts keep")
        state = {"damaged": True}
    if there and "cursor" not in there:  # one with it is a whole state, from a backup
        _take_in(state, there)
    return state


def _kept(path: Path) -> bytes:
    held = _held.get(path)
    return held.text if held else path.read_bytes()


def _checked(text: bytes) -> dict:
    try:
        kept = json.loads(text.decode())
    except (ValueError, RecursionError):
        kept = None
    if not isinstance(kept, dict):
        return {"damaged": True}
    known = {k: v for k, v in kept.items() if k in _STATE or k == "pending"}
    state = {k: v for k, v in known.items() if k in _STATE and _STATE[k](v)}
    if "pending" in known:
        waiting = known["pending"] if isinstance(known["pending"], list) else []
        state["pending"] = [i for i in waiting if _is_item(i)]
    if state != known or kept.get("damaged"):
        state["damaged"] = True
    return state


def _plain(items: list[dict]) -> list[dict]:
    """Alerts from the database, with only their kind left of ``data``: the button's page is the worker's to give."""
    return [i | {"data": {"kind": i["data"].get("kind", "")}} for i in items]


def _believed(state: dict) -> dict:
    """A whole state from the database, without what's only believed where there's no other: who was told already, and
    a page for the button (``_plain``)."""
    return {k: v for k, v in state.items() if k not in ("warned", "ours")} | {
        "pending": _plain(state.get("pending", []))
    }


def _take_in(state: dict, left: dict) -> None:
    """Add the warnings the portal left, which no channel took: a few at a time, and never in place of
    what the worker noticed. Each is taken once (``taken``), even when it couldn't be removed from there. Whom the
    worker has told is its own to say (not ``warned``), so somebody may hear twice."""
    taken = state.get("taken", [])
    new = [i for i in left.get("pending", []) if i["key"] not in taken][:MAX_LEFT]
    if new and len(state.get("pending", [])) + len(new) <= MAX_PENDING // 2:
        state["pending"] = [*state.get("pending", []), *_plain(new)]
        state["taken"] = [*taken, *(i["key"] for i in new)][-MAX_TAKEN:]


def _save(conn, state: dict, cfg=None) -> None:
    """Keep the state: in the worker's own file, or in ``settings`` where it has none.
    When the file can't be written it's kept in memory, everyone is told, and each next save tries the file again."""
    if (path := _own(cfg)) is None:
        _store(conn, state)
        return
    try:
        plainfile.replace(path, json.dumps(state))
        _held.pop(path, None)
    except OSError:
        now, held = datetime.now(UTC), _held.get(path) or _Held(b"", {})
        if not held.text:
            log.exception("Couldn't write what the security alerts keep. It's in memory until that works")
            if _long_ago(parse_ts(state.get("unsaved_at")), now):  # not each time a disk that's nearly full fills up
                _queue(state, [item("alerts", "critical", *_UNSAVED, f"unsaved:{iso(now)}")])
                state["unsaved_at"] = iso(now)
        held.text = json.dumps(state).encode()
        _held[path] = held


def _long_ago(when: datetime | None, now: datetime) -> bool:
    return when is None or not now - AGAIN < when <= now


def _store(conn, state: dict) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (STATE_KEY, json.dumps(state)),
    )


def _publish(conn, cfg) -> None:
    """Leave the portal what it needs of the worker's own state, and take away what was taken in from there. In a
    transaction of its own, and never raises: the database may refuse it."""
    try:
        with transaction(conn, immediate=True):
            row = conn.execute("SELECT CAST(value AS BLOB) FROM settings WHERE key = ?", (STATE_KEY,)).fetchone()
            path = _own(cfg)
            state, there = _checked(_kept(path)), _checked(row[0] or b"") if row else {}
            shown = {k: state[k] for k in ("told", "also", "broke", "far_told") if k in state}
            if path in _held:
                shown["broke"] = [*shown.get("broke", []), UNSAVED]
            if "cursor" not in there and (
                left := [i for i in there.get("pending", []) if i["key"] not in state.get("taken", [])]
            ):
                shown["pending"] = left[:MAX_PENDING]
            if row is None or row[0] != json.dumps(shown).encode():
                _store(conn, shown)
    except Exception:
        log.exception("Couldn't leave the portal how the security alerts are doing")


# -- Noticing: the activity log ----------------------------------------------------------------------------------


def _network(ip: str) -> str:
    """The address as sign-ins are compared: an IPv6 device changes its own half, so only its network counts."""
    try:
        parsed = ipaddress.ip_address(ip)
    except ValueError:
        return ip
    if isinstance(parsed, ipaddress.IPv6Address):
        if parsed.ipv4_mapped:
            return str(parsed.ipv4_mapped)
        return str(ipaddress.ip_network((parsed, 64), strict=False))
    return str(parsed)


def _new_address(conn, row) -> alerts.Item | None:
    """A team member's sign-in from an address they haven't signed in from in ``KNOWN_FOR``. Their first sign-in
    of all isn't one: every address is new then, and an account someone made is its own alert when it matters."""
    user = conn.execute("SELECT role FROM users WHERE username = ?", (row["username"],)).fetchone()
    if user is None or user["role"] == "client" or not row["ip"]:
        return None
    when = max(parse_ts(row["ts"]) or datetime.now(UTC), datetime(2000, 1, 1, tzinfo=UTC))
    earlier = conn.execute(
        "SELECT DISTINCT substr(CAST(ip AS BLOB), 1, 128) AS ip FROM audit_log"
        " WHERE username = ? COLLATE NOCASE AND action = 'login' AND id < ?"
        " AND ts >= ? AND ip IS NOT NULL",
        (row["username"], row["id"], iso(when - KNOWN_FOR)),
    ).fetchall()
    if not earlier or _network(row["ip"]) in {_network(readable(r["ip"], 128)) for r in earlier}:
        return None
    severity = "high" if user["role"] == "admin" else "medium"
    return item(
        "new_address",
        severity,
        f"{row['username']} signed in from {row['ip']}",
        "an address they haven't used in the last 90 days",
        f"log:{row['id']}",
    )


# An activity log action, and what it means: (kind, severity, what happened). {who} did it, {detail} is the row's.
_ACTIONS = {
    "user_two_step_reset": ("sign_in", "high", "{who} reset two-step sign-in for {detail}"),
    "two_step_disabled": ("sign_in", "high", "{who} turned off their two-step sign-in"),
    "password_changed": ("sign_in", "medium", "{who} changed their password"),
    "user_password_reset": ("sign_in", "medium", "{who} set a new password for {detail}"),
    "recovery_code_used": ("sign_in", "medium", "{who} signed in with a recovery code"),
    "api_turned_on": ("tokens", "high", "{who} turned the API on"),
    "api_assistants_turned_on": ("tokens", "high", "{who} let AI assistants read through the API"),
    "assistants_new_clients_allowed": ("tokens", "medium", "{who} let AI assistants read clients added from now on"),
    "api_token_created": ("tokens", "medium", "{who} made an API token: {detail}"),
    "assistant_connection_created": ("tokens", "medium", "{who} connected an AI assistant of their own: {detail}"),
    "assistant_team_connection_created": (
        "tokens",
        "high",
        "{who} made a connection for AI assistants that a whole team shares: {detail}",
    ),
    "assistant_team_connection_widened": (
        "tokens",
        "high",
        "{who} let a team's connection for AI assistants read more: {detail}",
    ),
    "assistant_team_connection_replaced": (
        "tokens",
        "medium",
        "{who} gave a team's connection for AI assistants a new token: {detail}",
    ),
    "share_links_turned_on": ("tokens", "high", "{who} turned links for auditors on"),
    "share_link_created": ("tokens", "medium", "{who} made a link that opens evidence without signing in: {detail}"),
    "locked_down": ("lockdown", "critical", "{who} locked Office Sentry down: {detail}"),
    "lockdown_lifted": ("lockdown", "high", "{who} lifted the lockdown"),
    "every_sign_in_reset": ("lockdown", "critical", "{who} reset every sign-in: {detail}"),
    "backup_cloud_wait_skipped": ("backups", "high", "{who} had cloud backups sent without the day's wait: {detail}"),
    "backup_restored": ("restore", "critical", "{who} restored a backup: {detail}"),
    "backup_restore_failed": ("restore", "medium", "Restoring a backup didn't work: {detail}"),
    "downloads_stopped": ("downloads", "high", "{who}'s downloads were stopped after {detail}"),
    "download_limits_loosened": ("downloads", "high", "{who} changed how much one person can download: {detail}"),
    "own_app_sign_known": ("our_app", "high", "{who} said they know about this: {detail}"),
    "own_app_address_confirmed": ("our_app", "high", "{who} said {detail} is this server's own address"),
    "own_app_address_forgotten": ("our_app", "high", "{who} said {detail} isn't this server's address any more"),
    "retention_shortened": ("retention", "high", "{who} set data to be kept for less time: {detail}"),
}
# Actions that can change what someone may do: they make the pass compare who holds POWERS.
_ACCESS_ACTIONS = ("user_", "role_", "setup_", "microsoft_", "staff_sign_in_")


def _from_log(conn, rows, wanted: set[str]) -> list[alerts.Item]:
    found = []
    let_in: dict[str, list] = {}  # who let AI assistants read clients: one alert each, however many they ticked
    for row in rows:
        if row["action"] == "assistants_client_allowed":
            let_in.setdefault(row["username"] or "Someone", []).append(row)
            continue
        if row["action"] == "login":
            if "new_address" in wanted and (new := _new_address(conn, row)):
                found.append(new)
            continue
        if row["action"] == "password_changed" and not _by_choice(conn, row):
            continue
        kind, severity, text = _ACTIONS.get(row["action"], (None, "", ""))
        if kind in wanted:
            who = row["username"] if row["username"] not in ("", "cli") else "Someone"
            subject = text.format(who=who, detail=row["detail"])
            found.append(item(kind, severity, subject, _from(row["ip"]), f"log:{row['id']}"))
    if "tokens" in wanted:
        for who, theirs in let_in.items():
            what = theirs[0]["detail"] if len(theirs) == 1 else plural(len(theirs), "client")
            last = theirs[-1]
            subject = f"{who} let AI assistants read {what}"
            found.append(item("tokens", "medium", subject, _from(last["ip"]), f"log:{last['id']}"))
    return found


def _by_choice(conn, row) -> bool:
    """A team member changing their own password, rather than replacing one they were given (``detail`` says so)."""
    user = conn.execute("SELECT role FROM users WHERE username = ?", (row["username"],)).fetchone()
    return not row["detail"] and (user is None or user["role"] != "client")


def _from(ip: str | None) -> str:
    return f"from {ip}" if ip else "on the server's command line"


# -- Noticing: who can do what an Administrator can ---------------------------------------------------------------


def _holders(conn) -> dict[str, str]:
    """Account ID to what it holds, for every account that can sign in and manage people or settings."""
    held = {}
    for user in conn.execute(
        "SELECT id, role, role_id, all_tenants FROM users WHERE disabled = 0 AND role != 'client'"
    ).fetchall():
        access = roles.access_for(conn, user)
        if access.is_admin:
            held[str(user["id"])] = "admin"
        elif powers := [p for p in POWERS if p in access.anywhere()]:
            held[str(user["id"])] = ",".join(powers)
    return held


_HOLDS = {
    "admin": "is now an Administrator",
    "users.manage": "can now manage users",
    "settings.manage": "can now change settings",
    "users.manage,settings.manage": "can now manage users and change settings",
}


def _gained(conn, before: dict[str, str], now: dict[str, str], since: int) -> list[alerts.Item]:
    found = []
    for user_id, powers in now.items():
        old = before.get(user_id, "")
        if old == "admin" or powers == old or (powers != "admin" and set(powers.split(",")) <= set(old.split(","))):
            continue
        name = _name(conn, int(user_id))
        found.append(
            item(
                "powers",
                "critical" if powers == "admin" else "high",
                f"{name} {_HOLDS[powers]}",
                _who_changed(conn, name, since),
                f"powers:{user_id}:{powers}:{since}",
            )
        )
    return found


def _who_changed(conn, name: str, since: int) -> str:
    """Who gave it, from the activity log rows about that account (their detail starts with its name)."""
    found = activity_log.find(
        conn,
        "WHERE id > ? AND action LIKE 'user\\_%' ESCAPE '\\'"
        " AND (detail = ? OR substr(detail, 1, ?) IN (?, ?)) ORDER BY id DESC LIMIT 1",
        (since, name, len(name) + 1, f"{name}:", f"{name} "),
    )
    if not found:
        found = activity_log.find(
            conn, "WHERE id > ? AND action LIKE 'role\\_%' ESCAPE '\\' ORDER BY id DESC LIMIT 1", (since,)
        )
        if not found:
            return "the activity log doesn't say who did it"
        return f"after {found[0]['username'] or 'someone'} changed a role, {_from(found[0]['ip'])}"
    row = found[0]
    if row["username"] == name:
        return "through Microsoft sign-in"
    return f"by {row['username'] if row['username'] not in ('', 'cli') else 'someone'}, {_from(row['ip'])}"


# -- Noticing: who is no longer told ---------------------------------------------------------------------------


def _dropped(conn, state: dict, wanted: set[str], since: int, now: datetime) -> list[alerts.Item]:
    """Administrators who no longer are, and addresses that no longer get these alerts, since the last pass. Those
    addresses go on ``state["also"]``, so they get what is waiting too."""
    admins = {str(u["id"]): u["username"] for u in administrators(conn)}
    told = _told(conn)
    lost = {i: name for i, name in state.get("admins", admins).items() if i not in admins}
    before = state.get("told", told)
    # Someone whose own change to their address ``warn_first`` has told them about doesn't hear twice.
    warned = [a for a in state.get("warned", []) if before.get(a) not in lost.values()]
    gone = _no_longer(_no_longer(before, told), warned)
    state |= {"admins": admins, "told": told}
    state.pop("warned", None)
    if gone:
        state["also"] = state.get("also", []) + gone
    found, said = [], set()
    if "powers" in wanted:
        for user_id, name in lost.items():
            said.add(name)
            user = conn.execute("SELECT disabled FROM users WHERE id = ?", (int(user_id),)).fetchone()
            what = (
                f"{name}'s account was deleted"
                if user is None
                else f"{name}'s account was disabled"
                if user["disabled"]
                else f"{name} is no longer an Administrator"
            )
            by = _who_changed(conn, name, since)
            found.append(item("powers", "high", what, by, f"lost:{user_id}:{iso(now)}"))
    if "channels" in wanted:
        for address in gone:
            if (who := before[address]) in said:
                continue
            what = (
                f"{who}'s security alerts no longer go to {address}"
                if who
                else f"{address} no longer gets these alerts"
            )
            detail = "" if who else _why_not_contacts(told)
            found.append(
                item("channels", "high", what, detail or "the address was changed", f"told:{address}:{iso(now)}")
            )
    return found


def _why_not_contacts(told: dict[str, str]) -> str:
    names = [name for name in told.values() if name]
    if not names:
        return "they were removed from the team contacts"
    return f"they go to {', '.join(names)} now, instead of the team contacts"


# -- Noticing: counts --------------------------------------------------------------------------------------------


def _refusals(conn, state: dict, now: datetime) -> list[alerts.Item]:
    """``access_refused`` rows (one per person, address and hour, ``db.audit_counted``) that reached REFUSED_AT."""
    since = iso(now - timedelta(hours=2))
    told = set(state.get("refused", []))
    found, keep = [], []
    for row in activity_log.find(conn, "WHERE action = 'access_refused' AND ts >= ? ORDER BY id", (since,)):
        head = row["detail"].split(" ", 1)[0]
        if not re.fullmatch("[0-9]{1,9}", head) or int(head) < REFUSED_AT:
            continue
        keep.append(row["id"])
        if row["id"] not in told:
            found.append(
                item(
                    "refused",
                    "high",
                    f"{row['username']} was refused {head} pages within an hour",
                    _from(row["ip"]),
                    f"refused:{row['id']}",
                )
            )
    state["refused"] = keep
    return found


_IS_DOWNLOAD = "action LIKE '%\\_downloaded' ESCAPE '\\'"


def _downloads(conn, state: dict, now: datetime) -> list[alerts.Item]:
    """People whose downloads in the last 24 hours are far above their own busiest day."""
    day = iso(now - timedelta(hours=24))
    told = {who: when for who, when in state.get("downloads", {}).items() if when >= day}
    found = []
    for row in conn.execute(
        f"SELECT CAST(username AS BLOB) AS username, COUNT(*) AS n, COUNT(DISTINCT tenant_id) AS clients FROM audit_log"
        f" WHERE ts >= ? AND {_IS_DOWNLOAD} AND username IS NOT NULL GROUP BY audit_log.username HAVING n >= ?",
        (day, DOWNLOADS_AT),
    ).fetchall():
        who = readable(row["username"], 256)
        if who in told:
            continue
        busiest = conn.execute(
            "SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM audit_log WHERE username = CAST(? AS TEXT)"
            f" AND ts >= ? AND ts < ?"
            f" AND {_IS_DOWNLOAD} GROUP BY substr(ts, 1, 10))",
            (row["username"], iso(now - DOWNLOADS_PAST), day),
        ).fetchone()[0]
        if row["n"] < DOWNLOADS_TIMES * (busiest or 0):
            continue
        told[who] = iso(now)
        across = f" across {plural(row['clients'], 'client')}" if row["clients"] else ""
        found.append(
            item(
                "downloads",
                "high",
                f"{who} downloaded {row['n']} files in 24 hours{across}",
                f"their busiest day before was {busiest}"
                if busiest
                else "they had downloaded nothing in the 60 days before",
                f"downloads:{who}:{iso(now)}",
            )
        )
    state["downloads"] = told
    return found


def _tokens(conn, state: dict, now: datetime) -> list[alerts.Item]:
    """API tokens reading far more clients in an hour than usual. One already told of is told of again only at twice
    as many, so a new token that takes every client nightly is one alert, not one a night until it's a week old."""
    told, found = state.get("api_reads", {}), []
    for t in download_limits.unusual_tokens(conn, now):
        if t.clients < 2 * told.get(str(t.token_id), 0):
            continue
        told = {**told, str(t.token_id): t.clients}
        found.append(
            item(
                "downloads",
                "high",
                f"The API token {t.name} read {plural(t.clients, 'client')} in an hour",
                f"it belongs to {t.username} and "
                + (f"its busiest hour before was {t.busiest}" if t.busiest is not None else "is less than a week old"),
                f"api_reads:{t.token_id}:{iso(now)}",
            )
        )
    if told:
        state["api_reads"] = told
    return found


def _queue(state: dict, found: list[alerts.Item]) -> None:
    """Add to what is waiting to be sent. Over ``MAX_PENDING`` the least severe go first, then the oldest, so many
    small alerts can't push out a serious one."""
    waiting = state.get("pending", []) + [asdict(i) for i in found]
    worst = sorted(range(len(waiting)), key=lambda n: (alerts.SEVERITY_RANK.get(waiting[n]["severity"], 9), -n))
    state["pending"] = [waiting[n] for n in sorted(worst[:MAX_PENDING])]


def tell(conn, cfg, kind: str, severity: str, what: str, detail: str, key: str, stop: str = "") -> None:
    """Add something the worker noticed itself to what is waiting, for ``send_pending``. The caller holds the
    transaction. ``stop`` is the path of a page that stops it, which the message's button then opens.

    While the worker can't write its files, what it noticed isn't in its other record either, so it notices the same
    again every minute. That's told once a day then, and the newest of those still waiting takes the others' place."""
    state, one, now = _load(conn, cfg) or {}, item(kind, severity, what, detail, key), datetime.now(UTC)
    if stop:
        one.data["stop"] = stop
    path = _own(cfg)
    if path in _held:
        waiting = state.get("pending", [])
        state["pending"] = [i for i in waiting if i["subject"] != what]
        if len(state["pending"]) == len(waiting) and not _long_ago(_held[path].told.get(what), now):  # it has gone out
            _save(conn, state, cfg)
            if path in _held:
                return
    _queue(state, [one])
    _save(conn, state, cfg)
    if path in _held:
        _held[path].told[what] = now


# -- A pass ---------------------------------------------------------------------------------------------------------


PARTS = {
    "kinds": "which alerts are ticked",
    "log": "what's in the activity log",
    "powers": "who can do what an Administrator can",
    "told": "who gets these alerts",
    "refused": "refused pages",
    "downloads": "downloads",
    "our_app": "what was found about Office Sentry's own Microsoft app",
    "pass": "any of it",
}
_UNSAVED = (
    "The worker can't write down which security alerts it has sent",
    "they still go out, and the same ones may come again when it restarts. Check that the server's disk isn't full and "
    "that the worker's account owns the folder its keys are in",
)
UNSAVED = "unsaved"  # in ``broke``, for System status: the worker can't write its own file


def look(conn, now: datetime, cfg=None) -> list[alerts.Item]:
    """What is new since the last pass, added to the state's pending list in the same write transaction, so it's
    sent once whatever happens next. The first pass of all only notes where things stand."""
    marks = []
    with transaction(conn, immediate=True):
        state = _load(conn, cfg)
        if state is None or ("cursor" not in state and not state.get("damaged")):
            state = {**(state or {}), "cursor": activity_log.place(conn), "holders": _holders(conn)}
            _dropped(conn, state, set(), state["cursor"], now)
            _note_place(conn, state, now)
            _save(conn, state, cfg)
            return []
        before, found, failed = deepcopy(state), [], []
        if state.pop("damaged", False):
            _start_over(conn, state, now)
            found.append(item("alerts", "critical", *_DAMAGED, f"damaged:{iso(now)}"))
        elif _another_log(conn, state, now):
            _start_over(conn, state, now)
            found.append(item("alerts", "critical", *_ANOTHER_LOG, f"another_log:{iso(now)}"))

        def part(name: str, do, otherwise):
            """What ``do`` returns, or ``otherwise`` when it fails, with nothing it did kept."""
            kept = deepcopy(state)
            conn.execute("SAVEPOINT part")
            try:
                result = do()
            except Exception:
                log.exception("A part of the security alerts failed: %s", name)
                conn.execute("ROLLBACK TO part")
                state.clear()
                state.update(kept)
                failed.append(name)
                result = otherwise
            conn.execute("RELEASE part")
            return result

        wanted = part("kinds", lambda: alerts.portal_kinds(alerts.settings(conn)), set(LABELS)) | ALWAYS
        since = state["cursor"]
        new, access = part("log", lambda: _new_entries(conn, state, wanted, now), ([], True))
        found += new
        found += part("powers", lambda: _powers(conn, state, wanted, since, access), [])
        found += part("told", lambda: _dropped(conn, state, wanted, since, now), [])
        refused = part("refused", lambda: _refusals(conn, state, now), [])
        downloads = part("downloads", lambda: _downloads(conn, state, now) + _tokens(conn, state, now), [])
        # Marked told whatever is ticked, as counts are.
        ours, marks = part("our_app", lambda: _our_app(conn, state, now), ([], []))
        found += ours if "our_app" in wanted else []
        found += (refused if "refused" in wanted else []) + (downloads if "downloads" in wanted else [])
        found += _failed(state, failed, now)
        if found:
            _queue(state, found)
        if not state.get("pending"):
            state.pop("also", None)  # nothing goes out now, and the next alert, weeks later perhaps, isn't theirs
        if state != before or _own(cfg):  # (what the portal left is in ``before`` already)
            _save(conn, state, cfg)
    if marks:
        try:
            with transaction(conn, immediate=True):
                own_app.told(conn, now, marks)
        except Exception:  # what was found is kept all the same, and isn't told again (``ours``)
            log.exception("Couldn't mark what was found about our own app as told")
    return found


def _new_entries(conn, state: dict, wanted: set[str], now: datetime) -> tuple[list[alerts.Item], bool]:
    """What the entries since the last pass say, and whether one can have changed what someone may do."""
    last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
    state["cursor"] = min(state["cursor"], last)
    far = activity_log.still_there(conn, state.get("far", []))
    numbers, near = activity_log.new(conn, state["cursor"], MAX_ROWS, far, MAX_FAR)
    if near:
        state["cursor"] = numbers[near - 1]
    far += numbers[near:]
    rows = [activity_log.entry(conn, n) for n in numbers]
    found = _from_log(conn, rows, wanted)
    how, told = bool(far) + (len(far) >= MAX_FAR), state.get("far_told", 0)
    if how > told:
        found.append(item("alerts", "critical", *_far_words(far, how), f"far:{how}:{iso(now)}"))
    state |= {"far": far, "far_told": max(how, told) if far else 0}
    if not far:
        del state["far"], state["far_told"]
    _note_place(conn, state, now)
    return found, any(r["action"].startswith(_ACCESS_ACTIONS) for r in rows)


def _note_place(conn, state: dict, now: datetime) -> None:
    """Remember the entry the log was read up to: its time and what of it never changes. With none, the time it is."""
    last = activity_log.entry(conn, state["cursor"])
    state["mark"] = f"{last['ts']} {activity_log.mark(last)}" if last else iso(now)


def _another_log(conn, state: dict, now: datetime) -> bool:
    """Whether the log isn't the one that was read: after a restore on the command line or onto a new server, whose
    database comes with its own, or because somebody took the last entry out or changed it."""
    at, _, mark = state.get("mark", "").partition(" ")
    if not at:
        return False
    if not mark:
        return conn.execute("SELECT 1 FROM audit_log WHERE id > 0 AND ts < ? LIMIT 1", (at,)).fetchone() is not None
    last = activity_log.entry(conn, state["cursor"])
    if last is None:
        return at >= iso(now - timedelta(days=AUDIT_NOISE_DAYS - 1))  # or it was deleted for its age
    return activity_log.mark(last) != mark


def _powers(conn, state: dict, wanted: set[str], since: int, access: bool) -> list[alerts.Item]:
    admins = {str(u["id"]) for u in administrators(conn)}
    before = state.get("holders", {})
    if not access and admins == {i for i, powers in before.items() if powers == "admin"}:
        return []
    state["holders"] = _holders(conn)
    return _gained(conn, before, state["holders"], since) if "powers" in wanted else []


def _our_app(conn, state: dict, now: datetime) -> tuple[list[alerts.Item], list[int]]:
    """What to tell, and what the database should then mark told. What the last pass told and couldn't mark is left
    out."""
    found, marks = own_app.to_tell(conn, now)
    before = state.pop("ours", [])
    if found:
        state["ours"] = [f"{t.key} {t.subject}" for t in found]
    new = [t for t in found if f"{t.key} {t.subject}" not in before]
    return [item("our_app", t.severity, t.subject, t.detail, t.key) for t in new], marks


def _start_over(conn, state: dict, now: datetime) -> None:
    """Nothing the state says of who had which powers, or how far the log was read, is believed."""
    first = conn.execute("SELECT MIN(id) FROM audit_log WHERE id > 0 AND ts >= ?", (iso(now - AGAIN),)).fetchone()[0]
    place = activity_log.place(conn)
    state |= {"holders": {}, "cursor": place if first is None else min(place, first - 1)}
    for key in ("far", "far_told", "broke"):
        state.pop(key, None)


def _failed(state: dict, failed: list[str], now: datetime) -> list[alerts.Item]:
    """Note which parts of this pass failed. Each is told once, until it has worked again."""
    new = [name for name in failed if name not in state.get("broke", [])]
    state["broke"] = failed
    if not failed:
        del state["broke"]
    if not new:
        return []
    return [
        item(
            "alerts",
            "critical",
            "Some of Office Sentry's security alerts aren't working",
            f"it couldn't look at {', '.join(PARTS[name] for name in new)}. The worker's log says why. If nothing was "
            "updated or repaired just now, somebody may have changed the database",
            f"broke:{','.join(new)}:{iso(now)}",
        )
    ]


_DAMAGED = (
    "What Office Sentry keeps for its security alerts couldn't be read, so it started over",
    "alerts that were waiting may be lost. Everyone who can do what an Administrator can is listed again, and so is "
    "what the activity log says of the last day. Somebody may have changed the database",
)


_ANOTHER_LOG = (
    "The activity log on this server was replaced, or its last entry was changed",
    "that's expected after a restore on the command line or onto a new server. Otherwise somebody has changed the "
    "database. Everyone who can do what an Administrator can is listed again, and so is what the log says of the last "
    "day",
)


def _far_words(far: list[int], how: int) -> tuple[str, str]:
    more = "what comes after them is still looked at"
    if how > 1:
        more = f"there are more than {MAX_FAR:,}, and nothing after them is looked at until they're gone"
    return (
        "The activity log has entries with numbers Office Sentry never gives",
        f"from {min(far)} to {max(far)}: {more}. Somebody may have changed the database",
    )


def trouble(conn) -> str:
    """What isn't working about these alerts, for System status, or ""."""
    state = _load(conn) or {}
    if UNSAVED in state.get("broke", []):
        return (
            f"The worker can't write {OWN}, beside its own keys, where it keeps what these alerts still have to send. "
            "They still go out, and may come again when the worker restarts. Check that the server's disk isn't full "
            "and that the worker's account owns the folder. The worker's log says more."
        )
    if broke := [PARTS[name] for name in state.get("broke", []) if name in PARTS]:
        return f"Office Sentry couldn't look at {', '.join(broke)}. The worker's log says why."
    if state.get("far_told", 0) > 1:
        return "The activity log has too many entries with numbers Office Sentry never gives, so new ones aren't read."
    return ""


def send_pending(app, conn, vault, cfg, now: datetime) -> bool | None:
    """Send what is waiting. True when a channel took it, False when none did (it stays, for ``RETRY``), and None
    with nothing to send or nowhere to send it."""
    state = _load(conn, cfg) or {}
    waiting = state.get("pending", [])
    retry = parse_ts(state.get("retry_at"))
    if not waiting or (retry and now < retry <= now + RETRY):
        return None
    also = state.get("also", [])
    took = send(app, conn, vault, cfg.base_url, [alerts.Item(**i) for i in waiting], also)
    with transaction(conn, immediate=True):
        state = _load(conn, cfg) or {}
        if took is False:
            state["retry_at"] = iso(now + RETRY)
        else:
            sent = {i["key"] for i in waiting}
            state["pending"] = [i for i in state.get("pending", []) if i["key"] not in sent]
            state["also"] = [a for a in state.get("also", []) if a not in also]
            state.pop("retry_at", None)
        _save(conn, state, cfg)
    return took


# -- Sending ----------------------------------------------------------------------------------------------------------


def message(base_url: str, items: list[alerts.Item]) -> alerts.Message:
    ranked = sorted(items, key=lambda i: alerts.SEVERITY_RANK.get(i.severity, 9))
    title = ranked[0].subject if len(ranked) == 1 else f"{len(ranked)} security alerts from Office Sentry"
    if all(i.data.get("kind") == "our_app" for i in ranked):
        return alerts.Message(
            EVENT,
            title,
            "Office Sentry reads every client as one Microsoft app, so somebody else signing in as it could read them "
            "too. Our app, under Something's wrong, has every client it was seen in and what to do.",
            base_url.rstrip("/") + APP_PATH,
            items=ranked,
            button="Open Our app",
            noun="alert",
        )
    # The newest change to cloud backups: only its button still works.
    # Where the worker has no folder of its own, what's waiting is in ``settings``. So this
    # only ever opens the stop page, and ``_plain`` drops it from what comes from there otherwise.
    stop = next((i.data["stop"] for i in reversed(items) if STOP_PAGE.fullmatch(str(i.data.get("stop") or ""))), None)
    before = (
        "If it wasn't one of you who changed cloud backups, stop them with this button within a day, before your "
        "clients' data goes there. You don't need to sign in. "
        if stop
        else ""
    )
    return alerts.Message(
        EVENT,
        title,
        f"{before}If you don't recognise this, someone may be using one of your accounts. Something's wrong, under "
        "Settings, has the steps to take and a button that locks Office Sentry down.",
        base_url.rstrip("/") + (stop or HELP_PATH),
        items=ranked,
        button="Stop cloud backups" if stop else "Open Something's wrong",
        noun="alert",
    )


def send(app, conn, vault, base_url: str, items: list[alerts.Item], also=()) -> bool | None:
    """Send ``items`` as one message by email and to each alert destination, as things are set up now, and to the
    addresses in ``also``, which were told until just now. Never raises.
    True when a channel took it, False when every one set up failed, None when none is set up."""
    try:
        m = message(base_url, items)
        try:
            mailed = _email(app, conn, vault, m, also)
        except Exception:  # never why the others don't get it
            log.exception("Emailing a security alert failed")
            mailed = False
        posted = alerts.deliver(conn, alerts.Alerting(base_url, vault, app), m)
        outcomes = [o for o in (mailed, posted) if o is not None]
        return any(outcomes) if outcomes else None
    except Exception:
        log.exception("Sending a security alert failed")
        return False


def _email(app, conn, vault, m: alerts.Message, also) -> bool | None:
    told = recipients(conn)
    to = told + _no_longer(dict.fromkeys(also), told)
    if app is None or not to or not mailer.is_configured(mailer.mail_settings(conn)):
        return None
    look_, inline = delivery.email_brand(conn)
    subject = one_line("Security alert: " + m.title)
    lines = [f"- {i.label}: {i.subject} ({i.detail})" for i in m.items]
    email = mailer.Email(
        to=to,
        subject=subject,
        html=delivery.render(app, "emails/portal_alert.html", subject=subject, message=m, **look_),
        inline=inline,
        text="\n".join([m.title, "", *lines, "", m.text, "", m.link]),
        urgent=True,
    )

    try:
        used, missed = _to_each(conn, vault, email)
    except mailer.MailError as exc:
        outcomes, said, ok = [(to, str(exc), None)], f": {exc}", False
    else:
        outcomes = [([address], why, None) for address, why in missed.items()]
        outcomes.append(([a for a in to if a not in missed], None, used))
        of = plural(len(to), "address", "addresses")
        said, ok = f", but {len(missed)} of {of} didn't get it" if missed else "", True
    try:
        for addresses, error, transport in outcomes:
            delivery.record(
                conn,
                kind="alert",
                email=replace(email, to=addresses),
                subject=subject,
                error=error,
                transport=transport,
                trigger="schedule",
                user=None,
            )
        audit(conn, None, "alert_sent" if ok else "alert_failed", detail=f"{EVENT} via email{said}"[:500])
    except Exception:  # it went, or it didn't, whatever the database says
        log.exception("Couldn't note how a security alert's email went")
    return ok


def _to_each(conn, vault, email: mailer.Email) -> tuple[str, dict[str, str]]:
    """Send to everyone at once or, when that fails, to each by themselves: one address the mail service refuses mustn't
    keep it from the others. Returns what sent it, and each address that didn't get it with why. Raises
    ``mailer.MailError`` when nobody got it."""
    try:
        return mailer.send(conn, vault, email), {}
    except mailer.MailError as exc:
        if len(email.to) < 2:
            raise
        failed, used, missed, until = exc, None, {}, time.monotonic() + ONE_BY_ONE
        for address in email.to:
            if time.monotonic() > until:
                missed[address] = f"Not tried by itself, as the others took too long. To everyone at once: {failed}"
                continue
            try:
                used = mailer.send(conn, vault, replace(email, to=[address]))
            except mailer.MailError as why:
                missed[address] = str(why)
        if used is None:
            raise failed from None
        return used, missed


def warn_first(app, conn, vault, base_url: str, who: str, ip: str | None, change: str, leaving=()) -> None:
    """Say ``change`` ("changed where alerts are posted") through the channels as they are now. Call it before
    saving anything that decides where alerts go, so an intruder can't make that change quietly. Never raises, and
    never stops the change: what no channel took waits for the worker, which sends it the new way. ``leaving`` is
    the addresses the change takes off the list of who is told: having heard now, they aren't told again."""
    try:
        if "channels" not in alerts.portal_kinds(alerts.settings(conn)):
            return
        now = datetime.now(UTC)
        one = item("channels", "high", f"{who} {change}", _from(ip), f"channels:{now.timestamp()}")
        state = _load(conn) or {}
        # Someone taken off the list since the worker's last pass hears about this change too.
        took = send(app, conn, vault, base_url, [one], state.get("also", []) + list(state.get("told", [])))
        if took is False or leaving:
            with transaction(conn, immediate=True):
                state = _load(conn) or {}
                if took is False:
                    _queue(state, [one])
                else:
                    state["warned"] = state.get("warned", []) + list(leaving)
                _save(conn, state)
    except Exception:
        log.exception("Warning about a change to the alert settings failed")


def sample_message(base_url: str) -> alerts.Message:
    """What one looks like, for the settings page's test button."""
    m = message(
        base_url,
        [
            item(
                "new_address",
                "high",
                "alex (example) signed in from 203.0.113.7",
                "an address they haven't used in the last 90 days",
                "sample",
            )
        ],
    )
    m.event = "test"
    return m


@periodic("portal_alerts")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``."""
    try:
        look(ctx.conn, ctx.now, ctx.cfg)
    except Exception as exc:
        log.exception("Looking for security alerts failed")
        if "locked" not in str(exc):  # the next pass is a minute away
            with transaction(ctx.conn):
                state = _load(ctx.conn, ctx.cfg) or {}
                _queue(state, _failed(state, ["pass"], ctx.now))
                _save(ctx.conn, state, ctx.cfg)
    if _own(ctx.cfg):
        _publish(ctx.conn, ctx.cfg)
    send_pending(ctx.app, ctx.conn, ctx.vault, ctx.cfg, ctx.now)
