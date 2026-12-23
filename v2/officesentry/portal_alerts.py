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

The state between passes is one ``settings`` row (``STATE_KEY``). It holds account names and IDs, the addresses told
and alerts still to send, never a secret. Admins choose the kinds under *Settings → Alerts* (``alerts.portal``).
"""

from __future__ import annotations

import ipaddress
import json
import logging
import re
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

from . import alerts, delivery, download_limits, mailer, own_app, roles
from .db import audit, transaction
from .devices import parse_ts
from .schedule import iso, periodic
from .text import plural

log = logging.getLogger(__name__)

EVENT = "security.portal"
STATE_KEY = "portal_alerts.state"
HELP_PATH = "/admin/trouble"
STOP_PAGE = re.compile(r"/admin/backups/stop/[0-9a-f]{40}")  # web.backup_pages.stop_from_alert
APP_PATH = "/admin/trouble/our-app"
KNOWN_FOR = timedelta(days=90)  # an address someone signed in from this recently is theirs
RETRY = timedelta(minutes=15)  # after a message no channel took
MAX_PENDING = 100
MAX_ROWS = 2000  # activity log rows read in one pass; the next pass reads on from there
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
}
ALWAYS = frozenset({"lockdown", "restore", "backups"})  # sent whatever is ticked: every Administrator has to know


def item(kind: str, severity: str, subject: str, detail: str, key: str) -> alerts.Item:
    return alerts.Item(severity, LABELS[kind], subject, detail, {"kind": kind}, LABELS[kind], f"portal:{key}")


# -- Who is told --------------------------------------------------------------------------------------------


def address_of(user) -> str | None:
    """Where a person's own alerts go: the address they gave, or the Microsoft account they sign in with."""
    return user["alert_email"] or (user["entra_upn"] if mailer.valid_email(user["entra_upn"] or "") else None)


def administrators(conn) -> list:
    """Every Administrator who can sign in."""
    return conn.execute(
        "SELECT * FROM users WHERE role = 'admin' AND disabled = 0 ORDER BY username COLLATE NOCASE"
    ).fetchall()


def _told(conn) -> dict[str, str]:
    """Each address told, and whose it is: every Administrator with one, or the team contacts ("") while none has."""
    found: dict[str, tuple[str, str]] = {}
    for u in administrators(conn):
        if address := address_of(u):
            found[address.lower()] = (address, u["username"])
    return dict(found.values()) or {c["email"]: "" for c in delivery.team_contacts(conn)}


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


def _load(conn) -> dict | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (STATE_KEY,)).fetchone()
    try:
        state = json.loads(row["value"]) if row else None
    except ValueError:
        return None
    return state if isinstance(state, dict) else None


def _save(conn, state: dict) -> None:
    conn.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (STATE_KEY, json.dumps(state)),
    )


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
    when = parse_ts(row["ts"]) or datetime.now(UTC)
    earlier = conn.execute(
        "SELECT DISTINCT ip FROM audit_log WHERE username = ? COLLATE NOCASE AND action = 'login' AND id < ?"
        " AND ts >= ? AND ip IS NOT NULL",
        (row["username"], row["id"], iso(when - KNOWN_FOR)),
    ).fetchall()
    if not earlier or _network(row["ip"]) in {_network(r["ip"]) for r in earlier}:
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
            who = row["username"] if row["username"] not in (None, "cli") else "Someone"
            subject = text.format(who=who, detail=row["detail"] or "")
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
    for user in conn.execute("SELECT * FROM users WHERE disabled = 0 AND role != 'client'"):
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
        name = conn.execute("SELECT username FROM users WHERE id = ?", (int(user_id),)).fetchone()["username"]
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
    row = conn.execute(
        "SELECT username, ip FROM audit_log WHERE id > ? AND action LIKE 'user\\_%' ESCAPE '\\'"
        " AND (detail = ? OR substr(detail, 1, ?) IN (?, ?)) ORDER BY id DESC LIMIT 1",
        (since, name, len(name) + 1, f"{name}:", f"{name} "),
    ).fetchone()
    if row is None:
        role = conn.execute(
            "SELECT username, ip FROM audit_log WHERE id > ? AND action LIKE 'role\\_%' ESCAPE '\\'"
            " ORDER BY id DESC LIMIT 1",
            (since,),
        ).fetchone()
        if role is None:
            return "the activity log doesn't say who did it"
        return f"after {role['username']} changed a role, {_from(role['ip'])}"
    if row["username"] == name:
        return "through Microsoft sign-in"
    return f"by {row['username'] if row['username'] != 'cli' else 'someone'}, {_from(row['ip'])}"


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
    told = {int(i) for i in state.get("refused", [])}
    found, keep = [], []
    for row in conn.execute(
        "SELECT * FROM audit_log WHERE action = 'access_refused' AND ts >= ? ORDER BY id", (since,)
    ).fetchall():
        head = (row["detail"] or "").split(" ", 1)[0]
        if not head.isdigit() or int(head) < REFUSED_AT:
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
        f"SELECT username, COUNT(*) AS n, COUNT(DISTINCT tenant_id) AS clients FROM audit_log"
        f" WHERE ts >= ? AND {_IS_DOWNLOAD} AND username IS NOT NULL GROUP BY username HAVING n >= ?",
        (day, DOWNLOADS_AT),
    ).fetchall():
        if row["username"] in told:
            continue
        busiest = conn.execute(
            f"SELECT MAX(n) FROM (SELECT COUNT(*) AS n FROM audit_log WHERE username = ? AND ts >= ? AND ts < ?"
            f" AND {_IS_DOWNLOAD} GROUP BY substr(ts, 1, 10))",
            (row["username"], iso(now - DOWNLOADS_PAST), day),
        ).fetchone()[0]
        if row["n"] < DOWNLOADS_TIMES * (busiest or 0):
            continue
        told[row["username"]] = iso(now)
        across = f" across {plural(row['clients'], 'client')}" if row["clients"] else ""
        found.append(
            item(
                "downloads",
                "high",
                f"{row['username']} downloaded {row['n']} files in 24 hours{across}",
                f"their busiest day before was {busiest}"
                if busiest
                else "they had downloaded nothing in the 60 days before",
                f"downloads:{row['username']}:{iso(now)}",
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


def tell(conn, kind: str, severity: str, what: str, detail: str, key: str, stop: str = "") -> None:
    """Add something the worker noticed itself to what is waiting, for ``send_pending``. The caller holds the
    transaction. ``stop`` is the path of a page that stops it, which the message's button then opens."""
    state, one = _load(conn) or {}, item(kind, severity, what, detail, key)
    if stop:
        one.data["stop"] = stop
    _queue(state, [one])
    _save(conn, state)


# -- A pass ---------------------------------------------------------------------------------------------------------


def look(conn, now: datetime) -> list[alerts.Item]:
    """What is new since the last pass, added to the state's pending list in the same write transaction, so it's
    sent once whatever happens next. The first pass of all only notes where things stand."""
    with transaction(conn, immediate=True):
        state = _load(conn)
        last = conn.execute("SELECT COALESCE(MAX(id), 0) FROM audit_log").fetchone()[0]
        if state is None or "cursor" not in state:
            state = {**(state or {}), "cursor": last, "holders": _holders(conn)}
            _dropped(conn, state, set(), last, now)
            _save(conn, state)
            return []
        before = dict(state)
        since = min(int(state["cursor"]), last)
        rows = conn.execute("SELECT * FROM audit_log WHERE id > ? ORDER BY id LIMIT ?", (since, MAX_ROWS)).fetchall()
        wanted = alerts.portal_kinds(alerts.settings(conn)) | ALWAYS
        found = _from_log(conn, rows, wanted)
        admins = {str(u["id"]) for u in administrators(conn)}
        known = {i for i, powers in state.get("holders", {}).items() if powers == "admin"}
        if admins != known or any(r["action"].startswith(_ACCESS_ACTIONS) for r in rows):
            holders = _holders(conn)
            if "powers" in wanted:
                found += _gained(conn, state.get("holders", {}), holders, since)
            state["holders"] = holders
        found += _dropped(conn, state, wanted, since, now)
        for t in own_app.to_tell(conn, now):  # marked told whatever is ticked, as the counts below are
            if "our_app" in wanted:
                found.append(item("our_app", t.severity, t.subject, t.detail, t.key))
        refused = _refusals(conn, state, now)
        downloads = _downloads(conn, state, now) + _tokens(conn, state, now)
        found += (refused if "refused" in wanted else []) + (downloads if "downloads" in wanted else [])
        state["cursor"] = rows[-1]["id"] if rows else since
        if found:
            _queue(state, found)
        if not state.get("pending"):
            state.pop("also", None)  # nothing goes out now, and the next alert, weeks later perhaps, isn't theirs
        if state != before:
            _save(conn, state)
        return found


def send_pending(app, conn, vault, cfg, now: datetime) -> bool | None:
    """Send what is waiting. True when a channel took it, False when none did (it stays, for ``RETRY``), and None
    with nothing to send or nowhere to send it."""
    state = _load(conn) or {}
    waiting = state.get("pending", [])
    retry = parse_ts(state.get("retry_at"))
    if not waiting or (retry and now < retry):
        return None
    also = state.get("also", [])
    took = send(app, conn, vault, cfg.base_url, [alerts.Item(**i) for i in waiting], also)
    with transaction(conn, immediate=True):
        state = _load(conn) or {}
        if took is False:
            state["retry_at"] = iso(now + RETRY)
        else:
            sent = {i["key"] for i in waiting}
            state["pending"] = [i for i in state.get("pending", []) if i["key"] not in sent]
            state["also"] = [a for a in state.get("also", []) if a not in also]
            state.pop("retry_at", None)
        _save(conn, state)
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
    # What's waiting is kept in settings, which the portal can write: the button only ever opens the stop page.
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
        mailed = _email(app, conn, vault, m, also)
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
    subject = "Security alert: " + m.title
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
        used, error = mailer.send(conn, vault, email), None
    except mailer.MailError as exc:
        used, error = None, str(exc)
    delivery.record(
        conn, kind="alert", email=email, subject=subject, error=error, transport=used, trigger="schedule", user=None
    )
    audit(
        conn,
        None,
        "alert_failed" if error else "alert_sent",
        detail=f"{EVENT} via email{': ' + error if error else ''}"[:500],
    )
    return not error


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
    look(ctx.conn, ctx.now)
    send_pending(ctx.app, ctx.conn, ctx.vault, ctx.cfg, ctx.now)
