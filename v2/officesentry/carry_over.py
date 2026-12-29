"""What a restore from the app doesn't put back to how it was, because that would reopen what has been closed since,
or because the world outside moved on: ``carry`` changes the copy, before it goes in place.

* The activity log is today's, always. So is what's true of Microsoft and other services today: each app's
  certificate, which app a client uses, where its activity log was read to, tickets already made, which company in a
  PSA is each client's, and which record in Hudu or IT Glue is. (After a break-in those two are the copy's, where
  today says the same: other matches are dropped, and other records come back switched off.)
* Someone deleted since the copy comes back disabled, and someone disabled since stays disabled. A client deleted
  since stays deleted unless it's asked for; one paused, archived or cut off since stays that way.
* After something was lost (``LOST``), how each person signs in, what they may see and which ways in are switched on
  are today's too. After a break-in (``BROKE_IN``) today's may be the intruder's, so they're the copy's, and so is
  which organisation each client is.
* Undoing a restore (``UNDO``) brings back who may do what, but everyone signs in as they do today, and what's
  switched off or stricter today stays so. When that restore was for a break-in, or every sign-in was reset since,
  the copy may be as an intruder left it: then who may do what is today's too, and an account that's back is
  disabled (``Asked.over_break_in``).
* A client left out of AI assistants stays out. A connection for assistants that a team shares is ended: the copy
  may have it reading more than it was later left with (``_team_connections``).
* Phone numbers are shown in full only if the copy and today both say so.
* Registries are asked about domain names only if the copy and today both say so, and a client left out today stays out.
* An address kept on emails that its account can't open stays on them only if the copy and today both say so.
* What's kept is kept for the longer of the copy's time and today's (``keep_longer``): the activity log is today's, and
  a shorter time that came back would cut it, and the activity history no copy holds, the next night. Phone call
  totals per person are kept for the shorter, and what has run out goes from the copy at once.
* The watch for a break-in (``_watch``) trusts nothing from before. No address counts as this server's until it's proven
  again, since the old server may still be running in someone else's hands. (Undoing a restore keeps the ones the copy
  and today both have.) What was found out about our own Microsoft app is kept from both, and explained only where both
  say so. A download limit is the lower of the two.
* Nothing that was waiting to run, or to be sent, when the copy was made is done again.
* What was on the lists of an email that goes only when there's something new is today's, for the emails both have
  (``_last_looks``), so what was already sent isn't sent again as new. After a break-in it's the copy's.
* A client that has had its first report since the copy was made doesn't get another (``_first_reports``).
* The copy of the activity log in cloud storage stays on if the backup or today has it on. Which entries went is in the
  worker's record, and the log is today's, so it goes on from there.
* No id is handed out twice: a new client must never be given what's left on disk of one the copy doesn't know.
* A new, empty server (``onto_new_server``) has no today to go by. What a backup can't know was closed since is closed:
  every browser, API token and auditor link. Who left, or lost access, since then is for an Administrator to look over.

``losses`` says what a restore takes away, for the page that asks. ``regained`` compares who can see and do what,
by asking the same code that decides it, so whatever the rules above miss is still shown to an Administrator.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from . import (
    backup_copies,
    client_settings,
    cloud_log,
    domain_lookups,
    download_limits,
    new_rows,
    own_app,
    phone_numbers,
    retention,
    share_links,
    sso,
)
from .api import assistants, tokens
from .client_portal import for_tenant
from .db import transaction, utcnow
from .delivery import period_done
from .desks import DESKS
from .documentation import settings as documentation
from .events import LAST_KEY, last_key
from .store import LAST_TENANT_ID
from .text import plural

LOST, BROKE_IN, UNDO = "lost", "broke_in", "undo"
REASONS = (LOST, BROKE_IN, UNDO)

# How someone signs in, and what they may see.
SIGN_IN = (
    "username password_hash disabled failed_logins locked_until totp_secret_enc totp_pending_enc totp_enabled_at"
    " totp_last_step must_change_password entra_oid entra_upn entra_linked_at entra_tid alert_email last_login_at"
).split()
ACCESS = ("role", "role_id", "all_tenants")
# Settings that say how this server is doing, not what somebody chose.
SERVERS_OWN = (
    "tenant_keys.",
    "outside_services.",  # what administrators were told: a connection that a copy brings back is told again
    "updates.",
    "worker_seen_at",
    "erase.state",
    "backup.copies",
    "backup.mine",
    "backup.made",
    "backup.left_out",
    "portal_alerts.",
    "system_alert.",
    "real_clients.",  # what was said and seen of this server: a new one is asked about again
)
# Who gets in and how, and where backups go: closed or tightened since, so they stay so.
MFA = "require_mfa"
WAYS_IN = (MFA, *sso.KEYS, tokens.SETTING, tokens.ASSISTANTS, share_links.SETTING, "backup.", "cloud_backup.")
# On with '1', and off without a value.
SWITCHES = (tokens.SETTING, tokens.ASSISTANTS, share_links.SETTING, "sso_enabled")
MFA_ORDER = ("off", "staff", "all")

SAME_USER = "t.id = main.users.id AND t.created_at = main.users.created_at"
SAME_GROUPS = (
    "SELECT g.id FROM main.tenant_groups g JOIN today.tenant_groups n ON n.id = g.id AND n.created_at = g.created_at"
)


@dataclass(frozen=True)
class Asked:
    why: str
    by: str  # the Administrator who asked, by name
    bring_back: tuple[int, ...] = ()  # deleted clients to have back
    over_break_in: bool = False  # undoing a restore, and the copy may be as an intruder left it
    unchecked: bool = False  # nothing shows that the copy came from a server of ours (``new_server.py``)

    @property
    def resets(self) -> bool:
        """Whether every sign-in is reset (``reset_access``)."""
        return self.why == BROKE_IN or self.over_break_in or self.unchecked

    @property
    def access_is_todays(self) -> bool:
        return self.why == LOST or self.over_break_in


@dataclass
class Carried:
    disabled: list[str] = field(default_factory=list)  # accounts that came back, and are disabled
    asked_by: int = 0  # whoever asked, in the restored database


@contextmanager
def beside(copy: sqlite3.Connection, live: Path):
    """``copy`` with today's database attached as ``today``."""
    copy.execute("ATTACH DATABASE ? AS today", (str(live),))
    try:
        yield copy
    finally:
        copy.execute("DETACH DATABASE today")


def _columns(conn, table: str) -> list[str]:
    return [r[1] for r in conn.execute(f"PRAGMA main.table_info({table})")]


def _names(conn, sql: str, *params) -> list[str]:
    return [r[0] for r in conn.execute(sql, params)]


# -- What a restore takes away -----------------------------------------------------------------------------------


def deleted_since(conn) -> list[dict]:
    """The clients the copy has and today doesn't."""
    return [
        {"id": r["id"], "name": r["name"]}
        for r in conn.execute(
            "SELECT id, name FROM main.tenants WHERE id NOT IN (SELECT id FROM today.tenants)"
            " ORDER BY name COLLATE NOCASE"
        )
    ]


def losses(conn, made_at: str) -> list[str]:
    """What was added or changed since the copy, in words. The database may hold far more than anyone wants listed,
    so it's counts, and names only of clients."""

    def count(sql: str) -> int:
        return conn.execute(f"SELECT COUNT(*) FROM {sql}", {"at": made_at, "now": utcnow()}).fetchone()[0]

    said = []
    added = _names(conn, "SELECT name FROM today.tenants WHERE id NOT IN (SELECT id FROM main.tenants) ORDER BY name")
    if added:
        named = ", ".join(added[:3]) + (f" and {len(added) - 3} more" if len(added) > 3 else "")
        said.append(f"{plural(len(added), 'client')} added: {named}")
    changed = _changed_schedules(conn)
    notes = (
        count(
            "today.findings f WHERE note_at > :at OR accepted_at > :at OR outside_at > :at OR EXISTS"
            " (SELECT 1 FROM today.finding_acceptances WHERE finding_id = f.id AND ended_at > :at)"
        )
        + count("today.finding_notes WHERE created_at > :at")
        + count("today.expected_changes WHERE said_at > :at")
        + count("today.leaving_dates WHERE said_at > :at")
        + count("today.report_actions WHERE created_at > :at OR updated_at > :at")
        + count("today.emergency_accounts WHERE confirmed_at > :at")
        + count("today.allowed_ai_tools WHERE allowed_at > :at")
    )
    nights = conn.execute(
        "SELECT COUNT(DISTINCT substr(finished_at, 1, 10)) FROM today.runs WHERE status IN ('succeeded', 'partial')"
        " AND finished_at > ?",
        (made_at,),
    ).fetchone()[0]
    for number, one, many in (
        (count("today.users t WHERE NOT EXISTS (SELECT 1 FROM main.users WHERE " + SAME_USER + ")"), "account", None),
        (
            notes,
            "note, action, accepted risk, confirmed change or leaving date",
            "notes, actions, accepted risks, confirmed changes and leaving dates",
        ),
        (
            count("today.report_reviews WHERE updated_at > :at"),
            "change to a month-end report",
            "changes to month-end reports",
        ),
        (
            count("today.issued_reports WHERE issued_at > :at"),
            "saved copy of a sent report",
            "saved copies of sent reports",
        ),
        (count("today.client_replies WHERE created_at > :at"), "reply from a client", "replies from clients"),
        (changed, "new or changed report schedule", None),
        (
            count("today.saved_views WHERE created_at > :at") + count("today.report_designs WHERE updated_at > :at"),
            "saved view or report design",
            "saved views and report designs",
        ),
        (
            count("today.api_tokens WHERE created_at > :at") + count("today.share_links WHERE created_at > :at"),
            "API token or auditor link",
            "API tokens and auditor links",
        ),
    ):
        if number:
            said.append(plural(number, one, many or one + "s"))
    if teams := count(f"today.api_tokens WHERE purpose = '{tokens.TEAM}' AND revoked_at IS NULL AND expires_at > :now"):
        said.append(
            f"{plural(teams, 'team connection')} for AI assistants, turned off until an Administrator makes "
            f"{'it' if teams == 1 else 'them'} again"
        )
    if nights:
        said.append(
            f"{plural(nights, 'day')} of collected data. Sign-ins and admin activity already read from Microsoft stay."
        )
    said.append("Any other setting changed since then" if said else "Any setting changed since then")
    return said


SCHEDULE = (
    "kind tenant_id reports include_xlsx message frequency day_of_week day_of_month hour timezone enabled plan_id"
    " subject on_approval group_id pdf"
).split()


def _changed_schedules(conn) -> int:
    same = " AND ".join(f"m.{c} IS t.{c}" for c in ("id", *SCHEDULE))
    return conn.execute(
        "SELECT COUNT(*) FROM today.email_schedules t WHERE NOT EXISTS"
        f" (SELECT 1 FROM main.email_schedules m WHERE {same})"
    ).fetchone()[0]


# -- Changing the copy -------------------------------------------------------------------------------------------


def carry(conn, asked: Asked) -> Carried:
    """Make the changes this module describes to the copy (``main``), from today's database (``today``)."""
    with transaction(conn, immediate=False):  # an immediate one would hold up today's database as well
        return _carry(conn, asked)


@contextmanager
def tried(conn, asked: Asked):
    """The copy as ``carry`` would make it, for as long as the block lasts."""
    conn.execute("BEGIN")
    try:
        yield _carry(conn, asked)
    finally:
        conn.execute("ROLLBACK")


def _carry(conn, asked: Asked) -> Carried:
    conn.execute("PRAGMA defer_foreign_keys = ON")
    done = Carried()
    _connections(conn)
    _clients(conn, asked)
    _people(conn, asked, done)
    _ways_in(conn, asked)
    _settings(conn, asked)
    _assistants(conn, asked)
    _domain_lookups(conn)
    _watch(conn, asked)
    _replace(conn, "audit_log", "1")
    _team_connections(conn, asked)
    _tickets(conn, asked)
    if asked.why != BROKE_IN:
        _documentation(conn)
    else:  # today's may say where an intruder had them sent
        _documentation_looked_at(conn)
    _nothing_twice(conn)
    if asked.why != BROKE_IN:  # what was on a list may have been changed to hide what an intruder added
        _last_looks(conn)
    _no_id_twice(conn)
    return done


def onto_new_server(conn, by: str, why: str) -> None:
    """Change the copy (``main``) for a server that was empty until now (``today``: ``new_server.py``). The server it
    comes from may still be running, in somebody else's hands."""
    asked = Asked(why, by)
    with transaction(conn, immediate=False):
        conn.execute("PRAGMA defer_foreign_keys = ON")
        _signed_out(conn)
        _team_connections(conn, asked)
        for user in conn.execute("SELECT id FROM main.users").fetchall():
            tokens.revoke_all(conn, user["id"], by, "restored onto a new server")
        share_links.revoke_every(conn, by)
        # Which of the security alerts were sent goes by the activity log, and that's the copy's here.
        _take_settings(conn, tuple(k for k in SERVERS_OWN if k != "portal_alerts."))
        conn.execute("DELETE FROM main.settings WHERE key = ?", (phone_numbers.FULL_KEY,))
        if _columns(conn, "client_settings"):
            shown = "DELETE FROM main.client_settings WHERE key = ? AND value = '1'"
            conn.execute(shown, (phone_numbers.FULL_KEY,))
        if _columns(conn, "group_settings"):
            conn.execute(
                "DELETE FROM main.group_settings WHERE key = ? AND value = '1'",
                (phone_numbers.FULL_KEY,),
            )
        _watch(conn, asked)
        conn.execute("DELETE FROM main.held_run_alerts")  # the old server may have told of them since
        _store(conn, own_app.RESTORED, utcnow())  # so each client's sign-ins are read as far back as there are any
        _nothing_twice(conn)
        _no_id_twice(conn)


def _replace(conn, table: str, where: str) -> None:
    columns = ", ".join(_columns(conn, table))
    conn.execute(f"DELETE FROM main.{table}")
    conn.execute(f"INSERT INTO main.{table} ({columns}) SELECT {columns} FROM today.{table} WHERE {where}")


def _take(conn, table: str, columns, where: str) -> None:
    """Today's ``columns`` for the rows of ``main.<table>`` that are in both, joined by ``where`` (today's is ``t``)."""
    chosen = ", ".join(columns)
    conn.execute(
        f"UPDATE main.{table} SET ({chosen}) = (SELECT {chosen} FROM today.{table} t WHERE {where})"
        f" WHERE EXISTS (SELECT 1 FROM today.{table} t WHERE {where})"
    )


def _connections(conn) -> None:
    """Today's app connections: a certificate replaced since the copy is no longer in Entra. One deleted since
    comes back only for a client that does too (``_clients``)."""
    columns = _columns(conn, "app_connections")
    kept = [r["id"] for r in conn.execute("SELECT id FROM today.app_connections")]
    same = "t.id = main.app_connections.id"
    # Its number may have gone to another one since, which a client coming back never used.
    conn.execute(
        "UPDATE main.tenants SET connection_id = NULL WHERE connection_id IN (SELECT m.id FROM main.app_connections m"
        " JOIN today.app_connections t ON t.id = m.id AND t.created_at <> m.created_at)"
    )
    _take(conn, "app_connections", [c for c in columns if c != "id"], same)
    chosen = ", ".join(columns)
    conn.execute(
        f"INSERT INTO main.app_connections ({chosen}) SELECT {chosen} FROM today.app_connections"
        " WHERE id NOT IN (SELECT id FROM main.app_connections)"
    )
    marks = ",".join("?" * len(kept)) or "NULL"
    conn.execute(
        f"DELETE FROM main.app_connections WHERE id NOT IN ({marks}) AND id NOT IN (SELECT connection_id FROM"
        " main.tenants WHERE connection_id IS NOT NULL AND id NOT IN (SELECT id FROM today.tenants))",
        kept,
    )


def _clients(conn, asked: Asked) -> None:
    gone = {c["id"] for c in deleted_since(conn)}
    if asked.why == UNDO:  # what's missing today is what the restore took away, unless somebody deleted it after
        gone &= {
            r[0]
            for r in conn.execute(
                "SELECT tenant_id FROM today.audit_log WHERE action = 'tenant_deleted' AND tenant_id IS NOT NULL"
            )
        }
    for tenant_id in sorted(gone - set(asked.bring_back)):
        conn.execute("DELETE FROM main.tenants WHERE id = ?", (tenant_id,))
    same = "t.id = main.tenants.id"
    # After a break-in, which organisation each client is comes from the copy: today's may be the intruder's.
    which = () if asked.why == BROKE_IN else ("tenant_ref", "cloud")
    if which:  # out of the way first: two clients may have swapped theirs, and an organisation is only ever one's
        conn.execute(
            "UPDATE main.tenants SET tenant_ref = 'restoring ' || id WHERE id IN (SELECT id FROM today.tenants)"
        )
    _take(conn, "tenants", (*which, "connection_id", "consented_at", "capabilities", "sign_in_approved_at"), same)
    _take(
        conn,
        "tenants",
        ("enabled", "paused_at", "archived_at"),
        same + " AND (t.enabled = 0 OR t.paused_at IS NOT NULL OR t.archived_at IS NOT NULL)",
    )
    here = "tenant_id IN (SELECT id FROM main.tenants)"
    # What's switched on at Microsoft, and how far the history on disk goes: a client that's back starts again.
    # What was read and not yet alerted on goes with it, since it won't be read again, and what was isn't said twice.
    for table in (
        "azure_access",
        "defender_approvals",
        "event_cursors",
        "audit_alerts",
        "change_alerts",
        "held_run_alerts",
    ):
        _replace(conn, table, here)
    # Except what somebody switched off for a client that's back: these are on unless somebody did.
    conn.execute("DELETE FROM main.audit_feeds WHERE stopped_at IS NULL OR tenant_id IN (SELECT id FROM today.tenants)")
    columns = ", ".join(_columns(conn, "audit_feeds"))
    conn.execute(f"INSERT INTO main.audit_feeds ({columns}) SELECT {columns} FROM today.audit_feeds WHERE {here}")
    conn.execute("DELETE FROM main.extra_data_told WHERE tenant_id IN (SELECT id FROM today.tenants)")
    columns = ", ".join(c for c in _columns(conn, "extra_data_told") if c != "id")
    conn.execute(
        f"INSERT INTO main.extra_data_told ({columns}) SELECT {columns} FROM today.extra_data_told WHERE {here}"
        " ORDER BY id"
    )
    # The copy can hold what was deleted since: it goes again (``extra_data_delete.py``).
    conn.execute("UPDATE main.extra_data_told SET forgotten_at = NULL WHERE forget_at IS NOT NULL")
    columns = ", ".join(_columns(conn, "event_tenants"))
    conn.execute(
        f"INSERT INTO main.event_tenants ({columns}) SELECT {columns} FROM today.event_tenants WHERE {here}"
        " AND tenant_id NOT IN (SELECT tenant_id FROM main.event_tenants)"
    )


def _people(conn, asked: Asked, done: Carried) -> None:
    _those_deleted(conn, asked, done)
    if asked.access_is_todays:
        _sign_in_as_today(conn, "1")
        _roles_as_today(conn)
        _access_as_today(conn)
        _client_portal_as_today(conn)
        if asked.over_break_in:
            _groups_as_today(conn)
    else:
        if asked.why == UNDO:  # a password or two-step code changed since the restore was changed for a reason
            _sign_in_as_today(conn, "1")
        conn.execute(
            f"UPDATE main.users SET disabled = 1 WHERE EXISTS (SELECT 1 FROM today.users t WHERE {SAME_USER}"
            " AND t.disabled = 1)"
        )
    _addresses(conn)
    done.asked_by = _whoever_asked(conn, asked.by)
    conn.execute(
        "UPDATE main.users SET session_version = 1 + MAX(session_version, COALESCE((SELECT t.session_version"
        f" FROM today.users t WHERE {SAME_USER}), 0))"
    )
    _signed_out(conn)


def _addresses(conn) -> None:
    """An address whose account was deleted since stays marked as such, and one kept on although its account can't open
    the emails is kept on only if today says so too: the copy may have it from before somebody changed their mind."""
    same = "t.id = main.contacts.id AND t.created_at = main.contacts.created_at"
    conn.execute(
        "UPDATE main.contacts SET account_gone_at = (SELECT t.account_gone_at FROM today.contacts t"
        f" WHERE {same}) WHERE account_gone_at IS NULL AND EXISTS (SELECT 1 FROM today.contacts t WHERE {same})"
    )
    # Its contact may have been removed with the account, and the copy brings that back.
    conn.execute(
        "UPDATE main.contacts SET account_gone_at = ? WHERE account_gone_at IS NULL"
        f" AND NOT EXISTS (SELECT 1 FROM today.contacts t WHERE {same})"
        " AND EXISTS (SELECT 1 FROM today.audit_log a WHERE a.action = 'user_deleted'"
        " AND a.detail = main.contacts.email COLLATE NOCASE AND a.ts >= main.contacts.created_at)",
        (utcnow(),),
    )
    conn.execute(
        "DELETE FROM main.contact_choices WHERE NOT EXISTS (SELECT 1 FROM today.contact_choices t WHERE"
        " t.contact_id = main.contact_choices.contact_id AND t.reason = main.contact_choices.reason"
        " AND t.schedule_id IS main.contact_choices.schedule_id AND t.alert_id IS main.contact_choices.alert_id"
        " AND t.choice = main.contact_choices.choice)"
    )


def _signed_out(conn) -> None:
    """End signed-in browsers and half-finished sign-ins to Microsoft."""
    for table in ("sessions", "consent_requests", "setup_sign_ins"):
        conn.execute(f"DELETE FROM main.{table}")


def _those_deleted(conn, asked: Asked, done: Carried) -> None:
    """Accounts in the copy that are gone today. A client's own person stays gone, unless their client is back."""
    missing = f"NOT EXISTS (SELECT 1 FROM today.users t WHERE {SAME_USER})"
    if asked.over_break_in:  # the restore took them away, and any of them may be the intruder's
        pass
    elif asked.why == UNDO:  # gone because of the restore, unless somebody deleted them after
        missing += (
            " AND EXISTS (SELECT 1 FROM today.audit_log a WHERE a.action = 'user_deleted'"
            " AND a.detail = main.users.username)"
        )
    else:
        conn.execute(
            f"DELETE FROM main.users WHERE role = 'client' AND {missing} AND NOT EXISTS (SELECT 1 FROM"
            " main.user_tenants g WHERE g.user_id = main.users.id"
            " AND g.tenant_id NOT IN (SELECT id FROM today.tenants))"
        )
    taken = {n.casefold() for n in _names(conn, "SELECT username FROM today.users")}
    for user in conn.execute(f"SELECT id, username FROM main.users WHERE {missing}").fetchall():
        name = user["username"]
        if name.casefold() in taken:
            name = f"{name} (restored {user['id']})"
        conn.execute("UPDATE main.users SET disabled = 1, username = ? WHERE id = ?", (name, user["id"]))
        done.disabled.append(name)


def _sign_in_as_today(conn, who: str) -> None:
    here = f"{SAME_USER} AND {who}"
    # Out of the way first: two people may have swapped names, and a name or a Microsoft account is only ever one's.
    conn.execute(
        "UPDATE main.users SET username = 'restoring ' || id, entra_oid = NULL"
        f" WHERE EXISTS (SELECT 1 FROM today.users t WHERE {here})"
    )
    conn.execute(
        "UPDATE main.users SET entra_oid = NULL WHERE entra_oid IN (SELECT t.entra_oid FROM today.users t WHERE"
        f" t.entra_oid IS NOT NULL AND {who})"
    )
    _take(conn, "users", SIGN_IN, here)
    matched = f"SELECT main.users.id FROM main.users JOIN today.users t ON {here}"
    conn.execute(f"DELETE FROM main.user_recovery_codes WHERE user_id IN ({matched})")
    conn.execute(
        "INSERT INTO main.user_recovery_codes (user_id, code_hash, used_at)"
        f" SELECT user_id, code_hash, used_at FROM today.user_recovery_codes WHERE user_id IN ({matched})"
    )


def _roles_as_today(conn) -> None:
    """Today's roles, so that one cut down since stays so. Someone who's back, and whose role isn't, has the
    built-in one for their kind; they're disabled until an Administrator decides."""
    kept = conn.execute(
        "SELECT u.role_id, u.id FROM main.users u JOIN main.roles r ON r.id = u.role_id"
        " JOIN today.roles t ON t.id = r.id AND (t.created_at = r.created_at OR t.key = r.key)"
    ).fetchall()
    _replace(conn, "roles", "1")  # which takes everyone's away
    conn.executemany("UPDATE main.users SET role_id = ? WHERE id = ?", [tuple(k) for k in kept])


def _client_portal_as_today(conn) -> None:
    """What clients' own people see. One that's back has the copy's choice, since today has none for it."""
    conn.execute(
        "DELETE FROM main.client_portal WHERE tenant_id IS NULL OR tenant_id IN (SELECT id FROM today.tenants)"
    )
    chosen = ", ".join(c for c in _columns(conn, "client_portal") if c != "id")
    conn.execute(
        f"INSERT INTO main.client_portal ({chosen}) SELECT {chosen} FROM today.client_portal"
        " WHERE (tenant_id IS NULL OR tenant_id IN (SELECT id FROM main.tenants))"
        f" AND (group_id IS NULL OR group_id IN ({SAME_GROUPS}))"
    )
    # One of our own checks is only shared with them if it still is, and is for no more clients than it is today.
    conn.execute(
        "UPDATE main.own_checks SET shared = 0 WHERE NOT EXISTS (SELECT 1 FROM today.own_checks t"
        " WHERE t.id = main.own_checks.id AND t.created_at = main.own_checks.created_at AND t.shared = 1"
        " AND (t.everyone = 1 OR (main.own_checks.everyone = 0 AND NOT EXISTS (SELECT 1 FROM main.own_check_groups m"
        " WHERE m.check_id = main.own_checks.id AND NOT EXISTS (SELECT 1 FROM today.own_check_groups g"
        f" WHERE g.check_id = m.check_id AND g.group_id = m.group_id AND g.group_id IN ({SAME_GROUPS}))))))"
    )


def _groups_as_today(conn) -> None:
    """Which clients are in the groups that both have, since people see clients through them."""
    conn.execute(
        f"DELETE FROM main.tenant_group_members WHERE group_id IN ({SAME_GROUPS})"
        " AND tenant_id IN (SELECT id FROM today.tenants)"
    )
    conn.execute(
        "INSERT INTO main.tenant_group_members (group_id, tenant_id) SELECT group_id, tenant_id"
        f" FROM today.tenant_group_members WHERE group_id IN ({SAME_GROUPS})"
        " AND tenant_id IN (SELECT id FROM main.tenants)"
    )


def _access_as_today(conn) -> None:
    """What each person may see and do, where the copy still has it: the client and the group."""
    _take(conn, "users", ACCESS, SAME_USER)
    matched = f"SELECT main.users.id FROM main.users JOIN today.users t ON {SAME_USER}"
    known = "SELECT id FROM today.tenants"
    here = "SELECT id FROM main.tenants"
    for table, gone, stays in (
        # What they had on a client that's back stays theirs: nobody took it away.
        ("user_tenants", f"tenant_id IN ({known})", f"tenant_id IN ({here})"),
        (
            "user_access",
            f"(tenant_id IS NULL OR tenant_id IN ({known}))",
            f"(tenant_id IS NULL OR tenant_id IN ({here}))",
        ),
        ("user_tenant_groups", "1", f"group_id IN ({SAME_GROUPS})"),
    ):
        columns = [c for c in _columns(conn, table) if c != "id"]
        chosen = ", ".join(columns)
        conn.execute(f"DELETE FROM main.{table} WHERE user_id IN ({matched}) AND {gone}")
        conn.execute(
            f"INSERT INTO main.{table} ({chosen}) SELECT {chosen} FROM today.{table}"
            f" WHERE user_id IN ({matched}) AND {stays}"
        )


def _whoever_asked(conn, name: str) -> int:
    """The Administrator who asked signs in as they did a minute ago, whatever the copy says of them. Otherwise a
    restore could leave nobody who can get in to look things over."""
    me = conn.execute(
        "SELECT id, created_at FROM today.users WHERE username = ? AND role = 'admin' AND disabled = 0", (name,)
    ).fetchone()
    if me is None:
        raise LookupError(name)
    if conn.execute("SELECT 1 FROM main.users WHERE id = ? AND created_at = ?", tuple(me)).fetchone():
        _no_other(conn, name, me["id"])
        _sign_in_as_today(conn, f"t.id = {int(me['id'])}")
        mine = me["id"]
    else:
        _no_other(conn, name, None)
        chosen = ", ".join(SIGN_IN)
        conn.execute("UPDATE main.users SET entra_oid = NULL WHERE entra_oid = (SELECT entra_oid FROM today.users"
                     " WHERE id = ?)", (me["id"],))  # fmt: skip
        mine = conn.execute(
            f"INSERT INTO main.users (created_at, role, {chosen}) SELECT created_at, 'admin', {chosen}"
            " FROM today.users WHERE id = ?",
            (me["id"],),
        ).lastrowid
    conn.execute(
        "UPDATE main.users SET role = 'admin', role_id = NULL, disabled = 0, failed_logins = 0, locked_until = NULL"
        " WHERE id = ?",
        (mine,),
    )
    return mine


def _no_other(conn, name: str, mine: int | None) -> None:
    conn.execute(
        "UPDATE main.users SET username = username || ' (restored ' || id || ')', disabled = 1"
        " WHERE username = ? COLLATE NOCASE AND id IS NOT ?",
        (name, mine),
    )


def _ways_in(conn, asked: Asked) -> None:
    """API tokens and auditor links: one ended since stays ended, and one that's gone today isn't brought back.
    After a break-in all of them are ended anyway (``reset_access``)."""
    for table in ("api_tokens", "share_links"):
        known = f"SELECT 1 FROM today.{table} t WHERE t.token_hash = main.{table}.token_hash"
        if asked.why != UNDO or asked.over_break_in:
            conn.execute(f"DELETE FROM main.{table} WHERE NOT EXISTS ({known})")
        _take(
            conn,
            table,
            ("revoked_at", "revoked_by"),
            f"t.token_hash = main.{table}.token_hash AND t.revoked_at IS NOT NULL",
        )


def _settings(conn, asked: Asked) -> None:
    _take_settings(conn, SERVERS_OWN + (WAYS_IN if asked.access_is_todays else ()))
    if asked.access_is_todays:  # after a break-in, the storage from before it: today's may be the intruder's
        _replace(conn, "backup_destinations", "1")
        _replace(conn, "service_keys", "1")
    else:
        # The keys from before the break-in, but nothing that was disconnected since is connected again.
        conn.execute("DELETE FROM main.service_keys WHERE service NOT IN (SELECT service FROM today.service_keys)")
        _no_looser(conn, asked.why)
        _log_copy_stays_on(conn)
    shown = "SELECT 1 FROM {}.settings WHERE key = ? AND value = '1'"
    if not all(conn.execute(shown.format(db), (phone_numbers.FULL_KEY,)).fetchone() for db in ("main", "today")):
        conn.execute("DELETE FROM main.settings WHERE key = ?", (phone_numbers.FULL_KEY,))
    if _columns(conn, "client_settings"):
        _hidden_numbers(conn)


def _hidden_numbers(conn) -> None:
    """A client whose phone numbers are part-hidden today has them part-hidden in the copy."""
    key = phone_numbers.FULL_KEY
    conn.execute(
        "DELETE FROM main.client_settings WHERE key = :key AND value = '1' AND COALESCE("
        "(SELECT value FROM today.client_settings t"
        " WHERE t.key = :key AND t.tenant_id = main.client_settings.tenant_id),"
        " (SELECT value FROM today.settings WHERE key = :key), '0') <> '1'",
        {"key": key},
    )
    conn.execute(
        "INSERT INTO main.client_settings (tenant_id, key, value, updated_by, updated_at)"
        " SELECT tenant_id, key, value, updated_by, updated_at FROM today.client_settings"
        " WHERE key = ? AND value = '0' AND tenant_id IN (SELECT id FROM main.tenants)"
        " ON CONFLICT (tenant_id, key) DO UPDATE SET value = excluded.value",
        (key,),
    )
    # Its groups may say otherwise than they do today, or it's in others.
    now, was = _given(conn, "today", key), _given(conn, "main", key)
    for_all = {
        db: bool(conn.execute(f"SELECT 1 FROM {db}.settings WHERE key = ? AND value = '1'", (key,)).fetchone())
        for db in ("main", "today")
    }
    for (tenant_id,) in conn.execute("SELECT id FROM main.tenants").fetchall():
        shows = was[tenant_id] == "1" if tenant_id in was else for_all["main"]
        may = now[tenant_id] == "1" if tenant_id in now else for_all["today"]
        if shows and not may:
            client_settings.save(conn, tenant_id, key, "0", "a restore")


def _given(conn, db: str, key: str) -> dict[int, str]:
    """What was chosen for each client about one setting, by it or by its groups. A copy from before groups had
    settings only has the first."""
    there = conn.execute(f"SELECT 1 FROM {db}.sqlite_master WHERE name = 'group_settings'").fetchone()
    source = client_settings.given_sql(db) if there else f"SELECT tenant_id, key, value FROM {db}.client_settings"
    return dict(conn.execute(f"SELECT tenant_id, value FROM ({source}) WHERE key = ?", (key,)).fetchall())


def _documentation(conn) -> None:
    """Today's connection to Hudu or IT Glue, and which record there is each client's: made since the copy, one would
    be made a second time."""
    _take_settings(conn, ("documentation.",))
    # What was left out of a record since isn't sent again.
    _clients_own(conn, (client_settings.PARTS_KEY,), documentation.DEFAULTS)
    _replace(conn, "documentation_companies", "1")
    _replace(conn, "documentation_clients", "tenant_id IN (SELECT id FROM main.tenants)")
    _replace(conn, "documentation_leftovers", "1")
    _replace(conn, "documentation_emptied", "tenant_id IN (SELECT id FROM main.tenants)")


def _documentation_looked_at(conn) -> None:
    """After a break-in it's the copy's connection and matches, but a client stays on only where today says the same:
    its match may have been corrected since."""
    was = {r["tenant_id"]: r for r in conn.execute("SELECT * FROM main.documentation_clients WHERE on_at IS NOT NULL")}
    now = {r["tenant_id"]: r for r in conn.execute("SELECT * FROM today.documentation_clients")}
    for tenant_id, row in was.items():
        t = now.get(tenant_id)
        if t is not None and t["on_at"] and t["company_id"] == row["company_id"]:
            continue
        if t is None:
            since = "It was matched to no company just before the restore."
        elif t["company_id"] == row["company_id"]:
            since = "It was switched off just before the restore."
        else:
            since = f"It was matched to {t['company_name']} just before the restore."
        conn.execute(
            "UPDATE main.documentation_clients SET on_at = NULL, on_by = NULL, stopped = NULL, problem = ?"
            " WHERE tenant_id = ?",
            (f"{since} The backup says {row['company_name']}.", tenant_id),
        )
    _still_to_empty(conn)


def _still_to_empty(conn) -> None:
    """Today's records in a company they shouldn't be in stay on the list after a break-in, or nobody would know of one
    matched since the copy. An intruder may have put one there, so each waits for a person. With another connection
    today they're in another tool, and nothing here can reach them."""
    connected = "SELECT key, value FROM {}.settings WHERE key IN ('documentation.tool', 'documentation.address')"
    now, was = (dict(conn.execute(connected.format(db)).fetchall()) for db in ("today", "main"))
    if now != was:
        return
    # The copy's own row for the same record goes. One with no ID is found by its reference.
    conn.execute(
        "DELETE FROM main.documentation_leftovers AS m WHERE EXISTS (SELECT 1 FROM today.documentation_leftovers t"
        " WHERE t.what = 'empty' AND (t.record_id = m.record_id OR ((t.record_id IS NULL OR m.record_id IS NULL)"
        " AND t.reference = m.reference AND t.company_id = m.company_id)))"
    )
    columns = ", ".join(c for c in _columns(conn, "documentation_leftovers") if c not in ("id", "problem", "retry_at"))
    conn.execute(
        f"INSERT INTO main.documentation_leftovers ({columns}, problem) SELECT {columns},"
        " CASE WHEN retry_at IS NULL AND problem IS NOT NULL THEN problem ELSE ? END"
        " FROM today.documentation_leftovers WHERE what = 'empty' ORDER BY id",
        ("It was still waiting to be emptied just before the restore. Press Try again to empty it.",),
    )


def _tickets(conn, asked: Asked) -> None:
    """The tickets made in each PSA, and which company there is each client's. A match that was wrong and put right
    since must not come back: the wrong company may still have the same name, so nothing would hold the tickets."""
    here = "tenant_id IN (SELECT id FROM main.tenants)"
    for desk in DESKS:
        _replace(conn, f"{desk.key}_tickets", f"tenant_id IS NULL OR {here}")
        if asked.why != BROKE_IN:
            _take_settings(conn, (f"{desk.key}.",))
            _replace(conn, f"{desk.key}_company_list", "1")
            _replace(conn, f"{desk.key}_companies", here)
            _clients_own(conn, desk.client_keys, desk.defaults)  # the copy's can hold another account's IDs
            continue
        # Today's may be the intruder's, so it's the copy's, but only where both say the same. The others' tickets go to
        # the MSP's own company, or aren't made, until somebody matches them again.
        accounts = [
            tuple(r[0] if (r := conn.execute(f"SELECT value FROM {db}.settings WHERE key = ?", (k,)).fetchone()) else ""
                  for k in desk.account_settings)
            for db in ("main", "today")
        ]  # fmt: skip
        moved = accounts[0] != accounts[1]
        if moved:  # today's tickets are from another account than the one that comes back
            desk.leave_tickets(conn)
        same = "t.tenant_id = m.tenant_id AND t.company_id = m.company_id"
        conn.execute(
            f"DELETE FROM main.{desk.key}_companies AS m WHERE ? OR NOT EXISTS"
            f" (SELECT 1 FROM today.{desk.key}_companies t WHERE {same})",
            (moved and any(accounts[1]),),
        )


def _clients_own(conn, keys, defaults: dict) -> None:
    """Today's choices of ``keys`` for one client or a group, and none where today has none: they go with a
    connection's. ``defaults`` is what each comes to for all clients until somebody saves it."""
    if not _columns(conn, "client_settings"):
        return
    marks = ",".join("?" * len(keys))
    conn.execute(f"DELETE FROM main.client_settings WHERE key IN ({marks})", keys)
    conn.execute(
        "INSERT INTO main.client_settings (tenant_id, key, value, updated_by, updated_at)"
        " SELECT tenant_id, key, value, updated_by, updated_at FROM today.client_settings"
        f" WHERE key IN ({marks}) AND tenant_id IN (SELECT id FROM main.tenants)",
        keys,
    )
    if _columns(conn, "group_settings"):
        conn.execute(f"DELETE FROM main.group_settings WHERE key IN ({marks})", keys)
        conn.execute(
            "INSERT INTO main.group_settings (group_id, key, value, updated_by, updated_at)"
            " SELECT group_id, key, value, updated_by, updated_at FROM today.group_settings"
            f" WHERE key IN ({marks}) AND group_id IN ({SAME_GROUPS})",
            keys,
        )
        _rank_groups(conn)
    # A client in other groups than today still gets what it gets today, as its own.
    both = [r[0] for r in conn.execute("SELECT id FROM main.tenants WHERE id IN (SELECT id FROM today.tenants)")]
    for key in keys:
        now, was = _given(conn, "today", key), _given(conn, "main", key)
        row = conn.execute("SELECT value FROM today.settings WHERE key = ?", (key,)).fetchone()
        for_all = row["value"] if row else defaults[key]
        for tenant_id in both:
            if now.get(tenant_id) != was.get(tenant_id):
                client_settings.save(conn, tenant_id, key, now.get(tenant_id, for_all), "a restore")


def _rank_groups(conn) -> None:
    """Today's order for the groups both have, and the copy's others after them."""
    conn.execute(
        "UPDATE main.tenant_groups SET settings_rank = COALESCE((SELECT t.settings_rank FROM today.tenant_groups t"
        " WHERE t.id = main.tenant_groups.id AND t.created_at = main.tenant_groups.created_at),"
        " settings_rank + (SELECT IFNULL(MAX(settings_rank), 0) FROM today.tenant_groups))"
        " WHERE EXISTS (SELECT 1 FROM main.group_settings s WHERE s.group_id = main.tenant_groups.id)"
    )


def _take_settings(conn, keys: tuple[str, ...]) -> None:
    """Today's settings for ``keys``, and none where today has none. One that ends in a dot is all that start so."""
    where = " OR ".join("substr(key, 1, ?) = ?" if k.endswith(".") else "key = ?" for k in keys)
    params = [v for k in keys for v in ((len(k), k) if k.endswith(".") else (k,))]
    conn.execute(f"DELETE FROM main.settings WHERE {where}", params)
    conn.execute(f"INSERT INTO main.settings (key, value) SELECT key, value FROM today.settings WHERE {where}", params)


def _store(conn, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO main.settings (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


def _no_looser(conn, why: str) -> None:
    """Two-step sign-in is as strict as the stricter of the two and, undoing a restore, a way in that's off today
    stays off."""

    def both(key: str) -> list[str | None]:
        return [
            r[0] if (r := conn.execute(f"SELECT value FROM {db}.settings WHERE key = ?", (key,)).fetchone()) else None
            for db in ("main", "today")
        ]

    was, now = (MFA_ORDER.index(v) if v in MFA_ORDER else MFA_ORDER.index("staff") for v in both(MFA))
    if now > was:
        _store(conn, MFA, MFA_ORDER[now])
    for key in SWITCHES if why == UNDO else ():
        was, now = both(key)
        if was == "1" and now != "1":
            _store(conn, key, "0")


def _log_copy_stays_on(conn) -> None:
    """The activity log goes on being copied to the storage if the backup or today says so, unless the backup has no
    storage: storage connected later is asked about on its own."""
    on = any(cloud_log.wanted(conn, f"{db}.settings") for db in ("main", "today"))
    storage = conn.execute("SELECT 1 FROM main.backup_destinations").fetchone() is not None
    conn.execute("DELETE FROM main.settings WHERE key = ?", (cloud_log.SETTING,))
    if on and storage:
        _store(conn, cloud_log.SETTING, "1")


def _assistants(conn, asked: Asked) -> None:
    """Which clients AI assistants may read. One that's left out today stays out, whatever the reason."""
    was, now = (assistants.choice(conn, f"{db}.settings") for db in ("main", "today"))
    if not (was.own or was.new or now.own or now.new):
        return
    new = now.new if asked.access_is_todays or now.new != assistants.ALLOWED else was.new
    today = {r[0] for r in conn.execute("SELECT id FROM today.tenants")}
    for (tenant_id,) in conn.execute("SELECT id FROM main.tenants").fetchall():
        reads = tenant_id not in today or now.reads(tenant_id)
        if tenant_id not in today or not asked.access_is_todays:
            reads = reads and was.reads(tenant_id)
        value = assistants.ALLOWED if reads else assistants.LEFT_OUT
        _store(conn, f"{assistants.SETTING}.{tenant_id}", value)
    if new is None:
        conn.execute("DELETE FROM main.settings WHERE key = ?", (assistants.SETTING,))
    else:
        _store(conn, assistants.SETTING, new)


def _domain_lookups(conn) -> None:
    """A name a registry was asked about can't be taken back, so a restore never starts lookups that are off today. Nor
    does it open links for auditors to a client that's left out of them today."""
    on = "SELECT 1 FROM {}.settings WHERE key = ? AND value = '1'"
    if not all(conn.execute(on.format(db), (domain_lookups.SETTING,)).fetchone() for db in ("main", "today")):
        conn.execute("DELETE FROM main.settings WHERE key = ?", (domain_lookups.SETTING,))
    if _columns(conn, "client_settings"):  # not in a copy from before 2.10 that isn't upgraded yet
        conn.execute(
            "INSERT INTO main.client_settings (tenant_id, key, value, updated_by, updated_at)"
            " SELECT tenant_id, key, value, updated_by, updated_at FROM today.client_settings"
            " WHERE key IN (?, ?) AND value = ? AND tenant_id IN (SELECT id FROM main.tenants)"
            " ON CONFLICT (tenant_id, key) DO UPDATE SET value = excluded.value",
            (client_settings.LOOKUP_KEY, client_settings.SHARE_KEY, client_settings.OUT),
        )
        here = {r[0] for r in conn.execute("SELECT id FROM main.tenants")}
        for key in (client_settings.LOOKUP_KEY, client_settings.SHARE_KEY):  # or by a group it's in today
            was = _given(conn, "main", key)
            for tenant_id, value in _given(conn, "today", key).items():
                if tenant_id in here and value == client_settings.OUT != was.get(tenant_id):
                    client_settings.save(conn, tenant_id, key, value, "a restore")


def _team_connections(conn, asked: Asked) -> None:
    """End every connection for AI assistants that a team shares (``api/connections.py``). One reads the reports and
    clients an Administrator ticked for it, for everyone who has its token, and the copy may hold more of either
    than it was later left with, or one whose holder has changed. An Administrator makes it again, which asks who
    they are. ``backups.restore`` does the same for a restore by command."""
    if "purpose" not in _columns(conn, "api_tokens"):
        return  # a copy from before there were any, not upgraded yet
    now = utcnow()
    ended = conn.execute(
        "UPDATE main.api_tokens SET revoked_at = ?, revoked_by = 'restore' WHERE purpose = ? AND revoked_at IS NULL",
        (now, tokens.TEAM),
    ).rowcount
    if ended:
        conn.execute(
            "INSERT INTO main.audit_log (ts, username, action, detail) VALUES (?, ?, ?, ?)",
            (now, asked.by, "assistant_team_connections_ended", f"{ended}, by restoring a backup"),
        )


def _watch(conn, asked: Asked) -> None:
    """The watch for a break-in (``own_app``, ``key_checklist``, ``download_limits``): a restore never quiets it."""
    if asked.why == UNDO:
        both = (
            "EXISTS (SELECT 1 FROM temp.held m WHERE m.address = today.own_app_addresses.address AND m.{} IS NOT NULL)"
        )
        conn.execute("CREATE TEMP TABLE held AS SELECT * FROM main.own_app_addresses")
        conn.execute("DELETE FROM main.own_app_addresses")
        proven, confirmed = both.format("proven_at"), both.format("confirmed_at")
        conn.execute(
            "INSERT INTO main.own_app_addresses (address, first_seen, last_seen, proven_at, confirmed_at, confirmed_by)"
            f" SELECT address, first_seen, last_seen, IIF({proven}, proven_at, NULL),"
            f" IIF({confirmed}, confirmed_at, NULL), IIF({confirmed}, confirmed_by, NULL) FROM today.own_app_addresses"
        )
        conn.execute("DELETE FROM main.own_app_addresses WHERE proven_at IS NULL AND confirmed_at IS NULL")
        conn.execute("DROP TABLE temp.held")
        _replace(conn, "own_app_tokens", "1")
    else:
        own_app.start_again(conn)
    _signs(conn)
    _key_checklist(conn, asked)
    _replace(
        conn,
        "download_claims",
        "(tenant_id IS NULL OR tenant_id IN (SELECT id FROM main.tenants)) AND user_id IN"
        f" (SELECT main.users.id FROM main.users JOIN today.users t ON {SAME_USER})",
    )
    for key in download_limits.KEYS:
        now = [
            int(r[0]) if r and r[0].isdecimal() else download_limits.DEFAULTS[key]
            for db in ("main", "today")
            for r in [conn.execute(f"SELECT value FROM {db}.settings WHERE key = ?", (key,)).fetchone()]
        ]
        _store(conn, key, str(min((n for n in now if n), default=0)))  # 0 is no limit at all


def _signs(conn) -> None:
    """What was found out about our app, by the copy or today. One counts as explained only where both say so. One
    that's gone today but wasn't in the copy is looked at again: the next night says whether it is."""
    chosen = ", ".join(c for c in _columns(conn, "own_app_signs") if c != "id")
    same = "(tenant_id, client_id, kind, subject)"
    conn.execute("CREATE TEMP TABLE held AS SELECT * FROM main.own_app_signs")
    conn.execute("DELETE FROM main.own_app_signs")
    conn.execute(
        f"INSERT INTO main.own_app_signs ({chosen}) SELECT {chosen} FROM today.own_app_signs"
        " WHERE tenant_id IN (SELECT id FROM main.tenants)"
    )
    conn.execute(f"INSERT OR IGNORE INTO main.own_app_signs ({chosen}) SELECT {chosen} FROM temp.held")
    explained = " AND ".join(
        f"{same} IN (SELECT tenant_id, client_id, kind, subject FROM {t} WHERE known_at IS NOT NULL)"
        for t in ("temp.held", "today.own_app_signs")
    )
    conn.execute(f"UPDATE main.own_app_signs SET known_at = NULL, known_by = NULL, note = NULL WHERE NOT ({explained})")
    conn.execute(
        f"UPDATE main.own_app_signs SET gone_at = NULL WHERE {same} IN (SELECT tenant_id, client_id, kind, subject"
        " FROM temp.held WHERE gone_at IS NULL)"
    )
    conn.execute("DROP TABLE temp.held")


def _key_checklist(conn, asked: Asked) -> None:
    """Today's, and the copy's when it has one under way that today knows nothing of. (``key_checklist`` itself leaves
    out what was done before a restore that brought it back.)"""
    kept = None
    if (
        asked.why != UNDO
        and not conn.execute("SELECT 1 FROM today.key_replacements WHERE finished_at IS NULL").fetchone()
    ):
        kept = conn.execute(
            "SELECT * FROM main.key_replacements m WHERE finished_at IS NULL AND NOT EXISTS (SELECT 1 FROM"
            " today.key_replacements t WHERE t.started_at = m.started_at)"
        ).fetchone()
    steps = conn.execute(
        "SELECT * FROM main.key_replacement_steps WHERE replacement_id = ?", (kept["id"] if kept else None,)
    ).fetchall()
    conn.execute("DELETE FROM main.key_replacement_steps")
    for table in ("key_replacements", "key_replacement_steps"):
        _replace(conn, table, "1")
    if kept is None:
        return
    again = {k: kept[k] for k in kept.keys() if k != "id"}  # noqa: SIM118 (a row, not a dict)
    marks = ", ".join("?" * len(again))
    ident = conn.execute(
        f"INSERT INTO main.key_replacements ({', '.join(again)}) VALUES ({marks})", tuple(again.values())
    ).lastrowid
    conn.executemany(
        "INSERT INTO main.key_replacement_steps (replacement_id, step, state, done_at, done_by) VALUES (?, ?, ?, ?, ?)",
        [(ident, s["step"], s["state"], s["done_at"], s["done_by"]) for s in steps],
    )


def _nothing_twice(conn) -> None:
    said = "It was waiting when the backup that was restored was made."
    for table in ("tasks", "runs"):
        conn.execute(
            f"UPDATE main.{table} SET status = 'failed', error = ?, finished_at = ?, lease_until = NULL"
            " WHERE status IN ('queued', 'running')",
            (said, utcnow()),
        )
    conn.execute("UPDATE main.runs SET retry_at = NULL")
    # What followed the copy's last collections was done, and its alerts sent, after the copy was made. Only alerts
    # still waiting today, because nothing could be sent since, are kept, for what isn't over by now. One that had gone
    # to some of its destinations only goes to the rest.
    conn.execute("UPDATE main.runs SET follow_up = 0, lease_until = NULL WHERE follow_up > 0")
    conn.execute(
        "DELETE FROM main.finding_alerts AS m WHERE NOT EXISTS (SELECT 1 FROM today.finding_alerts t WHERE t.id = m.id"
        " AND t.tenant_id = m.tenant_id AND t.created_at = m.created_at AND t.finding_ids = m.finding_ids"
        " AND t.try_at IS NULL)"
    )
    conn.execute(
        "UPDATE main.finding_alerts SET finding_ids = (SELECT json_group_array(j.value) FROM json_each(finding_ids) j"
        " WHERE NOT EXISTS (SELECT 1 FROM today.findings t WHERE t.id = j.value"
        " AND t.tenant_id = main.finding_alerts.tenant_id AND t.resolved_at IS NOT NULL))"
    )
    conn.execute("DELETE FROM main.once")
    for alert in conn.execute("SELECT id FROM main.finding_alerts").fetchall():
        conn.execute(
            "INSERT INTO main.once (key, tenant_id, state, at) SELECT key, tenant_id, state, at FROM today.once"
            " WHERE key GLOB ?",
            (f"findings:{alert['id']}:*",),
        )
    conn.execute("DELETE FROM main.report_drafts")  # looked at when the copy was made, and maybe sent since
    conn.execute("UPDATE main.email_deliveries SET retry_at = NULL")
    conn.execute("UPDATE main.email_schedules SET retry_at = NULL, attempts = 0")
    # A report that went out since the copy was made isn't due again.
    for s in conn.execute(
        "SELECT m.id, m.last_period AS was, t.last_period, t.last_sent_at, t.last_status FROM main.email_schedules m"
        " JOIN today.email_schedules t ON t.id = m.id AND t.created_at = m.created_at"
    ).fetchall():
        if s["last_period"] and not period_done(s["was"], s["last_period"]):
            conn.execute(
                "UPDATE main.email_schedules SET last_period = ?, last_sent_at = ?, last_status = ? WHERE id = ?",
                (s["last_period"], s["last_sent_at"], s["last_status"], s["id"]),
            )
    _first_reports(conn)


def _first_reports(conn) -> None:
    """A client that has had its first report since the copy was made (``first_reports.py``) mustn't get another."""
    columns = ", ".join(_columns(conn, "first_reports"))
    conn.execute(
        f"INSERT OR REPLACE INTO main.first_reports ({columns}) SELECT {columns} FROM today.first_reports"
        " WHERE tenant_id IN (SELECT m.id FROM main.tenants m JOIN today.tenants t"
        " ON t.id = m.id AND t.created_at = m.created_at)"
    )


def _last_looks(conn) -> None:
    """Today's starting points (``new_rows``) for the lists both have the same, and none for one only the copy has: its
    next check starts from what's there. They're no use without today's key, which made their codes."""
    conn.execute("DELETE FROM main.view_checks")  # and view_check_rows with it
    same = (
        "SELECT t.id FROM today.view_checks t"
        " JOIN today.email_schedule_views tv ON tv.id = t.view_id"
        " JOIN today.email_schedules ts ON ts.id = tv.schedule_id"
        " JOIN main.email_schedule_views mv ON mv.id = tv.id AND mv.schedule_id = tv.schedule_id"
        " AND mv.report_key = tv.report_key AND mv.query = tv.query"
        " JOIN main.email_schedules ms ON ms.id = ts.id AND ms.created_at = ts.created_at AND ms.only_new = 1"
        " JOIN main.tenants mt ON mt.id = t.tenant_id"
    )
    for table, column in (("view_checks", "id"), ("view_check_rows", "check_id")):
        columns = ", ".join(_columns(conn, table))
        conn.execute(
            f"INSERT INTO main.{table} ({columns}) SELECT {columns} FROM today.{table} WHERE {column} IN ({same})"
        )
    _take_settings(conn, (new_rows.KEY_SETTING,))


@dataclass(frozen=True)
class KeptFor:
    """How long a database says to keep each kind of data, for all clients and for each with a time of its own, and
    how many backups."""

    plan: retention.Plan
    clients: frozenset[int]
    backups: int


def kept_for(conn, cfg) -> KeptFor:
    if not _has(conn, "client_settings"):
        plan = retention.Plan(retention.load(conn, cfg))
    elif not _has(conn, "group_settings"):
        plan = retention.plan(conn, cfg, stored=client_settings.every(conn, client_settings.RETENTION_KEYS))
    else:
        plan = retention.plan(conn, cfg)
    clients = frozenset(r[0] for r in conn.execute("SELECT id FROM tenants"))
    return KeptFor(plan, clients, backup_copies.keep(conn, cfg))


def _has(conn, table: str) -> bool:
    """Clients have times of their own since 2.10, and groups since 2.32. On the server's command line, a restored
    database isn't upgraded yet."""
    return conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (table,)).fetchone() is not None


@dataclass(frozen=True)
class Longer:
    """How long data is kept after a restore, where that isn't what both said, in words."""

    than_copy: list[str] = field(default_factory=list)
    than_today: list[str] = field(default_factory=list)  # for some clients, a shorter time may have been agreed


def keep_longer(copy, cfg, today: KeptFor) -> Longer:
    """Keep each kind of data, and backups, as long as the longer of the two says, client by client. By what applies,
    so a time that isn't set counts as the default. Phone call totals per person go by the shorter
    (``retention.longest``), and those that ran out since the copy are deleted from it here."""
    was = kept_for(copy, cfg)
    if today.backups > was.backups:
        backup_copies.store_setting(copy, backup_copies.KEEP, str(today.backups))
    names = {t: name for t, name in copy.execute("SELECT id, name FROM tenants ORDER BY name, id")}
    both = [t for t in names if t in today.clients]
    theirs = {t: retention.longest(was.plan.policy(t), today.plan.policy(t)) for t in both}
    default = retention.longest(was.plan.default, today.plan.default)
    per_client = _has(copy, "client_settings")
    if not per_client:  # nowhere to say it for one, so as long for all as for the longest
        for policy in theirs.values():
            default = retention.longest(default, policy)
        theirs = dict.fromkeys(theirs, default)
    retention.save(copy, default, was.plan.default)
    if per_client:
        now = kept_for(copy, cfg).plan
        for t, policy in theirs.items():
            for key in client_settings.RETENTION_KEYS:
                name = key.removeprefix(client_settings.RETENTION)
                if getattr(policy, name) != getattr(now.policy(t), name):
                    value = retention.stored_value(name, getattr(policy, name))
                    client_settings.save(copy, t, key, value, "a restore")
    for policy, whose in kept_for(copy, cfg).plan.groups("call_months"):
        retention.prune_calls(copy, policy.call_months, whose=whose)
    if "items" in _columns(copy, "objects"):  # a copy from before then is older than those lists
        retention.prune_superseded(copy)

    def than(before: retention.Plan) -> list[str]:
        for_all = retention.lengthened(before.default, default)
        said = list(for_all)
        for t, policy in theirs.items():
            if own := [w for w in retention.lengthened(before.policy(t), policy) if w not in for_all]:
                said.append(f"{names[t]}: " + ", ".join(own))
        return said

    return Longer(than(was.plan), than(today.plan))


def history_left_out(conn) -> list[int]:
    """The activity history keys of clients that today has and the copy, as it is now, doesn't."""
    return [r[0] for r in conn.execute("SELECT id FROM today.event_tenants EXCEPT SELECT id FROM main.event_tenants")]


def _no_id_twice(conn) -> None:
    highest = conn.execute(
        "SELECT MAX(COALESCE((SELECT MAX(id) FROM today.tenants), 0), COALESCE((SELECT MAX(id) FROM main.tenants), 0),"
        " COALESCE((SELECT CAST(value AS INTEGER) FROM today.settings WHERE key = :key), 0),"
        " COALESCE((SELECT CAST(value AS INTEGER) FROM main.settings WHERE key = :key), 0))",
        {"key": LAST_TENANT_ID},
    ).fetchone()[0]
    _store(conn, LAST_TENANT_ID, str(highest))
    for name, seq in conn.execute("SELECT name, seq FROM today.sqlite_sequence").fetchall():
        if conn.execute("UPDATE main.sqlite_sequence SET seq = MAX(seq, ?) WHERE name = ?", (seq, name)).rowcount == 0:
            conn.execute("INSERT INTO main.sqlite_sequence (name, seq) VALUES (?, ?)", (name, seq))
    key = conn.execute("SELECT MAX(CAST(value AS INTEGER)) FROM today.settings WHERE key = ?", (LAST_KEY,)).fetchone()
    if (key[0] or 0) > last_key(conn):  # from a restore on the command line (``restore_command.py``)
        _store(conn, LAST_KEY, str(key[0]))


# -- Who can do more than before ----------------------------------------------------------------------------------


def regained(copy, live) -> list[dict]:
    """Accounts that will see a client, may do something on one, or see more of their own organisation's portal, that
    they can't today. Asks the code that decides it on both databases. Clients that only the copy has aren't counted
    (``came_back`` has those): nobody could see them today."""
    from . import permissions, roles
    from .web.access import tenant_ids

    names = {r["id"]: r["name"] for r in copy.execute("SELECT id, name FROM tenants")}
    today = {r["id"] for r in live.execute("SELECT id FROM tenants")}
    wider: dict[int, bool] = {}
    found = []
    for user in copy.execute("SELECT * FROM users WHERE disabled = 0 ORDER BY username COLLATE NOCASE").fetchall():
        was = live.execute(
            "SELECT * FROM users WHERE id = ? AND created_at = ? AND disabled = 0", (user["id"], user["created_at"])
        ).fetchone()
        now_access = roles.access_for(copy, user)
        now_sees = _seen(tenant_ids(copy, user), names) & today
        may, sees, on, portal = now_access.anywhere(), now_sees, set(), set()
        if was is not None:
            before, saw = roles.access_for(live, was), _seen(tenant_ids(live, was), today)
            sees = now_sees - saw
            may, on = _may_more(now_access, before, now_sees & saw)
            if now_access.kind == permissions.CLIENT:
                for t in now_sees & saw:
                    if t not in wider:
                        wider[t] = _shows_more(for_tenant(copy, t).choice, for_tenant(live, t).choice)
                    if wider[t]:
                        portal.add(t)
        if may or sees or portal:
            found.append(
                {
                    "username": user["username"],
                    "admin": now_access.is_admin,
                    "clients": sorted(names[i] for i in sees),
                    "more": len(may),
                    "on": sorted(names[i] for i in on),  # when it's only on some of the clients they see
                    "portal": sorted(names[i] for i in portal),
                }
            )
    return found


def came_back(copy, live) -> list[dict]:
    """The clients only the copy has, each with the accounts that see it there without seeing every client."""
    from .web.access import tenant_ids

    today = {r["id"] for r in live.execute("SELECT id FROM tenants")}
    back = {
        r["id"]: {"client": r["name"], "people": []}
        for r in copy.execute("SELECT id, name FROM tenants ORDER BY name COLLATE NOCASE")
        if r["id"] not in today
    }
    if back:
        for user in copy.execute("SELECT * FROM users WHERE disabled = 0 ORDER BY username COLLATE NOCASE").fetchall():
            for t in back.keys() & (tenant_ids(copy, user) or set()):
                back[t]["people"].append(user["username"])
    return list(back.values())


def _may_more(now, before, clients: set[int]) -> tuple[set[str], set[int]]:
    """What someone may do that they couldn't: anywhere, or on one of ``clients``, which they saw before too. And
    those clients, when it's nothing they may do on all of them."""
    everywhere = set(now.anywhere() - before.anywhere()) | set(now.capabilities - before.capabilities)
    # Someone's permissions are the same on every client but those with an exception of their own.
    special = clients & (now.allows.keys() | now.denies.keys() | before.allows.keys() | before.denies.keys())
    more, on = set(), set()
    for t in special:
        gained = {c for c in now.anywhere() if now.can(c, t) and not before.can(c, t)}
        if gained:
            more |= gained
            on.add(t)
    return everywhere | more, on if not everywhere else set()


def _shows_more(now, before) -> bool:
    return now.narrowed(before) != now


# -- Who gets emails -------------------------------------------------------------------------------------------------

SENDS_TO = (
    ("email_schedule_recipients", "schedule_id", "email_schedules"),
    ("email_alert_recipients", "alert_id", "email_alerts"),
)


def emailed_again(conn) -> list[dict]:
    """The people reports and alerts go to in the copy, as it is now, who don't get the same ones today."""
    found = set()
    for table, column, owner in SENDS_TO:

        def sent(db: str, table=table, column=column, owner=owner) -> str:
            return (
                f"SELECT c.email, c.tenant_id, o.id, o.created_at FROM {db}.{table} r"
                f" JOIN {db}.contacts c ON c.id = r.contact_id JOIN {db}.{owner} o ON o.id = r.{column}"
                " WHERE o.enabled = 1"
            )

        found |= {(r[0], r[1]) for r in conn.execute(f"{sent('main')} EXCEPT {sent('today')}")}
    names = {r[0]: r[1] for r in conn.execute("SELECT id, name FROM main.tenants")}
    people = [{"email": email, "client": names.get(tenant_id, "")} for email, tenant_id in found]
    return sorted(people, key=lambda p: (p["client"].casefold(), p["email"].casefold()))


def _seen(ids, every) -> set[int]:
    return set(every) if ids is None else set(ids)
