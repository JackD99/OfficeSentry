"""A client's own value, or its client groups', for a setting that otherwise applies to all clients (Settings, then
the client's Settings tab, *Defaults and overrides*, or a group's *Settings for this group*).

This is the one place that says which settings may differ (``KEYS``; ``GROUP_KEYS`` for a group) and reads and writes
the values (``client_settings``, migration 0063; ``group_settings``, 0135). One key at a time, the first of these that
has one wins: the client's own, then its groups' in the order an admin keeps them in (``ranked``), then the setting for
all clients. So a later change to the default still reaches everything nobody has set nearer the client. ``given`` is
what the first two say; ``own`` is only the client's, for a page that edits it. The module that owns a setting works
out the value in force from ``given``, and everything else asks that module, naming the client:

* ``retention.load(conn, cfg, tenant_id)``: how long the client's history is kept;
* ``alerts.settings(conn, tenant_id)``: which alerts about it go out, and whether by email too;
* ``ticketing.Desk.settings(conn, tenant_id)``: which of them make a ticket, and what's on it;
* ``documentation.settings.load(conn, tenant_id)``: what its record in Hudu or IT Glue says;
* ``laptops.price(conn, tenant_id)`` and ``laptops.replace_years(conn, tenant_id)``: its laptop replacement plan;
* ``phone_numbers.show_full(conn, tenant_id)``: whether its phone numbers show in full;
* ``share_links.allowed(conn, tenant_id)``: whether links for auditors work for it;
* ``reports.branding.load(conn, tenant_id)``: who its people contact for support;
* ``reports.stationery.load(conn, tenant_id)``: the letter, logo and wording its reports carry;
* ``daytime.choice(conn, tenant_id)``: whether its security data is read through the day as well;
* ``seats.rules(conn, tenant_id)``: which of its people and computers count towards its bill;
* ``standards.in_review(conn, tenant_id)``: which of its standards its monthly review shows.

``tests/test_client_settings.py`` fails when code that has a client in hand loads one without naming it.

What a client doesn't need set up in the MSP's own tools is kept here as well (``NOT_NEEDED_KEYS``).

Two settings differed per client before this and keep their own storage: the client portal's choices
(``client_portal.for_tenant``, which also has a layer for client groups) and the licence margin
(``licences.price_book``). So do the answers its forms give (``reports/evidence_answers.py``).
"""

from __future__ import annotations

from dataclasses import dataclass

from .db import utcnow

RETENTION = "retention."
# Everything kept about one client. Not here: run logs (Office Sentry's working notes) and the activity log (the
# record of who opened a client's data, which one client's terms mustn't shorten).
RETENTION_KEYS = (
    "retention.keep_daily",
    "retention.keep_monthly",
    "retention.state_months",
    "retention.signin_days",
    "retention.history_signin_days",
    "retention.history_daily_months",
    "retention.history_audit_years",
    "retention.history_activity_months",
    "retention.findings_days",
    "retention.issued_days",
    "retention.call_months",
    "retention.seat_months",
)
ALERT_KEYS = (
    "alerts.min_severity",
    "alerts.activity",
    "alerts.audit",
    "alerts.audit_when",
    "alerts.on_failures",
    "alerts.on_recovery",
    "alerts.on_reports",
    "alerts.email",
)
# What each PSA's tickets about a client can differ in (``ticketing.Desk.client_keys`` says the same from its fields).
_TICKET = ("min_severity", "events", "due_hours", "text")
_PRIORITIES = ("priority_critical", "priority_high", "priority_medium", "priority_low")
TICKET_KEYS = tuple(
    f"{desk}.{name}"
    for desk, fields in (
        ("autotask", ("status", "queue", "ticket_type", "source")),
        # Not the service board: its statuses, types and teams are only read for the one all clients use.
        ("connectwise", ("status", "ticket_type", "team", "source")),
        ("halopsa", ("ticket_type", "status", "team")),
    )
    for name in (*_TICKET, *_PRIORITIES, *fields)
)
# One value, not three: a client's own contact name must never sit beside the default contact's phone number.
SUPPORT_KEY = "support_contact"
# Its own letter, logo and wording on its reports, as one value (reports/stationery.py). Set on a page of its own.
STATIONERY_KEY = "report_stationery"
DAYTIME_KEY = "collect.daytime"  # whether its security data is read through the day too (daytime.py)
LOOKUP_KEY = "domain_lookups"  # "off" leaves the client out of domain lookups (domain_lookups.py)
SHARE_KEY = "share_links"  # "off": no link for auditors can be made or opened for it (share_links.py)
# What the last two say. A client can only say "in" to a group that leaves it out.
OUT, IN = "off", "on"
PARTS_KEY = "documentation.parts"  # what its record in Hudu or IT Glue says (documentation/settings.py)
LAPTOP_KEYS = ("laptops.price", "laptops.replace_years")
PHONE_KEY = "phone_numbers.full"  # "1" or "0": whether its phone numbers show in full (phone_numbers.py)
# The ones its reports are built from, which a kept copy of a report has to be checked against.
REPORT_KEYS = (*LAPTOP_KEYS, PHONE_KEY)
# What counts as a person or a computer to bill for. Set on the client's Seats to bill page.
SEAT_KEYS = (
    "seats.lines",
    "seats.people",
    "seats.blocked",
    "seats.guests",
    "seats.shared",
    "seats.services",
    "seats.names",
    "seats.computers",
    "seats.personal",
    "seats.servers",
    "seats.stale_days",
)
# "on" or "off": whether the client's monthly review says how it stands against its standard (standards.in_review). Set
# on the client's Our standard page.
STANDARD_KEY = "standard.in_review"
# Set on a client's setup checklist, not on its Defaults and overrides page, and there's no setting for all clients
# behind them: what this client doesn't need set up (client_tools.py).
NOT_NEEDED = "not_needed."
NOT_NEEDED_KEYS = tuple(NOT_NEEDED + tool for tool in ("autotask", "connectwise", "halopsa", "documentation", "seats"))
KEYS = frozenset(
    (
        *RETENTION_KEYS,
        *ALERT_KEYS,
        *TICKET_KEYS,
        SUPPORT_KEY,
        STATIONERY_KEY,
        LOOKUP_KEY,
        SHARE_KEY,
        PARTS_KEY,
        *REPORT_KEYS,
        DAYTIME_KEY,
        STANDARD_KEY,
        *SEAT_KEYS,
    )
)

MARGIN_KEY = "price_margin"  # a client's own is tenants.price_margin; a group's is kept here with the rest
# What a group may set. Not a letter and logo, which are one client's, nor whether a review shows the standard, which
# is given to groups as it is (standards.py).
GROUP_KEYS = KEYS - {STATIONERY_KEY, STANDARD_KEY} | {MARGIN_KEY}


@dataclass(frozen=True)
class InGroup:
    """Instead of a client's ID, in anything here and in the modules above: a client that's in this group, in no other
    and has nothing of its own. What it gets is what the group says, over the settings for all clients."""

    id: int


@dataclass(frozen=True)
class Inherits:
    """Instead of a client's ID: this client if it had nothing of its own, so what its groups say."""

    tenant_id: int


Who = int | InGroup | Inherits


@dataclass(frozen=True)
class FromGroup:
    """What one of a client's groups says about one setting."""

    group_id: int
    name: str
    value: str


# Every client's values as given (``given``), for a query that reads many clients at once. ``{db}`` is the schema.
_GIVEN = """SELECT tenant_id, key, value FROM {db}.client_settings
 UNION ALL SELECT tenant_id, key, value FROM (
  SELECT m.tenant_id, s.key, s.value,
   ROW_NUMBER() OVER (PARTITION BY m.tenant_id, s.key ORDER BY gr.settings_rank, gr.id) AS place
  FROM {db}.group_settings s JOIN {db}.tenant_groups gr ON gr.id = s.group_id
  JOIN {db}.tenant_group_members m ON m.group_id = s.group_id) f
 WHERE place = 1 AND NOT EXISTS
  (SELECT 1 FROM {db}.client_settings c WHERE c.tenant_id = f.tenant_id AND c.key = f.key)"""


def given_sql(db: str = "main") -> str:
    return _GIVEN.format(db=db)


def not_needed_key(tool: str) -> str:
    return NOT_NEEDED + tool


def given(conn, who: Who, keys) -> dict[str, str]:
    """What was chosen for the client among ``keys``, by it or by its groups. A key neither says anything about, which
    follows the setting for all clients, is left out."""
    if isinstance(who, InGroup):
        return own(conn, who, keys)
    tenant_id = who.tenant_id if isinstance(who, Inherits) else who
    found = {key: said[0].value for key, said in from_groups(conn, tenant_id, keys).items()}
    return found if isinstance(who, Inherits) else found | own(conn, who, keys)


def layers(conn, who: Who, keys) -> list[dict[str, str]]:
    """``given`` before one is put over the other: what the client's groups say, then its own values."""
    inherited = [given(conn, Inherits(who), keys)] if isinstance(who, int) else []
    return [*inherited, given(conn, who, keys) if inherited == [] else own(conn, who, keys)]


def given_every(conn, keys) -> dict[int, dict[str, str]]:
    """``given`` for every client anything was chosen for."""
    keys = tuple(keys)
    sql = f"SELECT tenant_id, key, value FROM ({given_sql()}) WHERE key IN ({','.join('?' * len(keys))})"
    out: dict[int, dict[str, str]] = {}
    for r in conn.execute(sql, keys):
        out.setdefault(r["tenant_id"], {})[r["key"]] = r["value"]
    return out


def from_groups(conn, tenant_id: int, keys) -> dict[str, list[FromGroup]]:
    """What the client's groups say about ``keys``, the one that wins first."""
    keys = tuple(keys)
    out: dict[str, list[FromGroup]] = {}
    for r in conn.execute(
        "SELECT s.key, s.value, gr.id, gr.name FROM group_settings s JOIN tenant_groups gr ON gr.id = s.group_id"
        " JOIN tenant_group_members m ON m.group_id = s.group_id AND m.tenant_id = ?"
        f" WHERE s.key IN ({','.join('?' * len(keys))}) ORDER BY gr.settings_rank, gr.id",
        (tenant_id, *keys),
    ):
        out.setdefault(r["key"], []).append(FromGroup(r["id"], r["name"], r["value"]))
    return out


def ranked(conn) -> list:
    """The groups that set anything (id, name, how many settings), the one that wins over the others first."""
    return conn.execute(
        "SELECT gr.id, gr.name, COUNT(*) AS settings FROM tenant_groups gr JOIN group_settings s ON s.group_id = gr.id"
        " GROUP BY gr.id ORDER BY gr.settings_rank, gr.id"
    ).fetchall()


def move_up(conn, group_id: int) -> bool:
    """Put a group one place higher in ``ranked``. Returns whether it moved. Call it in a transaction."""
    ids = [r["id"] for r in ranked(conn)]
    at = ids.index(group_id) if group_id in ids else 0
    if at == 0:
        return False
    ids[at - 1], ids[at] = ids[at], ids[at - 1]
    # Those that set nothing any more go last, and get a new rank when they do again.
    conn.execute("UPDATE tenant_groups SET settings_rank = NULL")
    conn.executemany("UPDATE tenant_groups SET settings_rank = ? WHERE id = ?", [(n, i) for n, i in enumerate(ids, 1)])
    return True


def every_groups(conn, keys) -> dict[int, dict[str, str]]:
    """The stored values among ``keys`` of every group that has any."""
    keys = tuple(keys)
    out: dict[int, dict[str, str]] = {}
    for r in conn.execute(
        f"SELECT group_id, key, value FROM group_settings WHERE key IN ({','.join('?' * len(keys))})", keys
    ):
        out.setdefault(r["group_id"], {})[r["key"]] = r["value"]
    return out


def own(conn, who: Who, keys) -> dict[str, str]:
    """Only the client's own stored values among ``keys`` (or the group's), for a page that edits them."""
    if isinstance(who, InGroup):
        return every_groups(conn, keys).get(who.id, {})
    return every(conn, keys, who).get(who, {})


def every(conn, keys, tenant_id: int | None = None) -> dict[int, dict[str, str]]:
    """The stored values among ``keys`` of every client that has any (or of just one)."""
    keys = tuple(keys)
    sql = f"SELECT tenant_id, key, value FROM client_settings WHERE key IN ({','.join('?' * len(keys))})"
    args: tuple = keys
    if tenant_id is not None:
        sql, args = sql + " AND tenant_id = ?", (*keys, tenant_id)
    out: dict[int, dict[str, str]] = {}
    for r in conn.execute(sql, args):
        out.setdefault(r["tenant_id"], {})[r["key"]] = r["value"]
    return out


def _table(who: Who) -> tuple[str, str, int]:
    """Where its own values are kept: the table, the column that says whose, and the ID in it."""
    if isinstance(who, InGroup):
        return "group_settings", "group_id", who.id
    if isinstance(who, Inherits):
        raise TypeError("what a client inherits is its groups' to change")
    return "client_settings", "tenant_id", who


def changed(conn, who: Who) -> dict[str, tuple[str, str]]:
    """Who set each of its own values, and when: key -> (username, time)."""
    table, column, i = _table(who)
    rows = conn.execute(f"SELECT key, updated_by, updated_at FROM {table} WHERE {column} = ?", (i,))
    return {r["key"]: (r["updated_by"] or "", r["updated_at"]) for r in rows}


def save(conn, who: Who, key: str, value: str, user: str) -> None:
    """Give the client, or the group, its own value (the caller checks and audits it)."""
    table, column, i = _table(who)
    if key not in (GROUP_KEYS if isinstance(who, InGroup) else KEYS | set(NOT_NEEDED_KEYS)):
        raise KeyError(key)
    if isinstance(who, InGroup) and not own(conn, who, GROUP_KEYS):  # its first: below every group that has some
        conn.execute(
            "UPDATE tenant_groups SET settings_rank = (SELECT 1 + IFNULL(MAX(settings_rank), 0) FROM tenant_groups)"
            " WHERE id = ?",
            (i,),
        )
    conn.execute(
        f"INSERT INTO {table} ({column}, key, value, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
        f" ON CONFLICT({column}, key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        (i, key, value, user, utcnow()),
    )


def clear(conn, who: Who, key: str) -> bool:
    """Forget its own value, so a client follows its groups or the setting for all clients again."""
    table, column, i = _table(who)
    return conn.execute(f"DELETE FROM {table} WHERE {column} = ? AND key = ?", (i, key)).rowcount > 0
