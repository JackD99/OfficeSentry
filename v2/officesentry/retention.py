"""How long personal data is kept: the admin's retention settings and the worker's daily prune.

Settings live in the ``settings`` table under ``retention.*`` keys. A key that
isn't set means today's behaviour, so nothing changes on upgrade:

* snapshots: the last run of each of ``keep_daily`` days and ``keep_monthly``
  months per tenant and data source (defaults from ``OFFICESENTRY_KEEP_DAILY``
  and ``OFFICESENTRY_KEEP_MONTHLY``, 30 and 12);
* daily history (``state_history.py``, each object stored once per version):
  ``state_months``, 25 by default, the same as daily sign-in summaries below.
  It's backfilled from the snapshots above, so it holds no more than they did
  on the day of the upgrade and reaches 25 months as it grows. Each data
  source's latest state is always kept. Which Secure Score controls changed each
  day (``score_history.py``) goes with it;
* sign-in detail (accounts, addresses, countries and cities from the sign-in
  logs): as long as the snapshot it's in, unless a shorter period is set;
* resolved findings: forever. The earlier times a finding was open (``past_findings``)
  go by the same setting, each from the day it closed;
* run log info lines: 90 days (warnings and errors always stay);
* activity log: forever, and never less than ``AUDIT_FLOOR_DAYS``;
* phone call totals about people (``phone_calls.py``): this month and the two before
  it, only in the latest collection and never in the daily history;
* lists the report library needs only as they are now (``LATEST_ONLY``): which apps are on which computer, say. Only
  the latest collection keeps them, and never the daily history;
* lists nobody asks for by date (``SNAPSHOT_ONLY``): as long as their snapshots, and never in the daily history;
* who was counted in a recorded month of Seats to bill (``seats.py``): 25 months,
  then its names go and its figures stay;
* distributors' bills (``bills.py``): 25 months, counting this one. A file nobody finished adding goes after a day;
* issued reports (what clients were sent): forever, never less than
  ``ISSUED_FLOOR_DAYS``, and each tenant's latest file of each report is
  always kept, since month-end reporting compares against it;
* activity history (``events.py``, the monthly event files): raw sign-ins
  180 days, daily sign-in summaries 25 months, directory audit events
  7 years and the audit log's file and mailbox events 2 years, with
  its admin changes (``extra_data.py``).
  These are the plan's recommended defaults (decision D18), so they
  apply from the upgrade on; a month older than its period is deleted as a
  file, and rows of a tenant that no longer exists are swept away;
* the Intune, provisioning and Windows 365 logs (``adminlogs/``): 12 months for
  everybody, with no setting, because that's what clients are told.

A client can have its own period for anything kept about it (``client_settings.RETENTION_KEYS``: all of these
except run logs, the activity log and distributors' bills), one setting at a time; the rest follow the
default. ``Plan`` is every client's policy, and every step of the prune, and its dry run, takes each client's
period from it. A stored period that can't be read deletes nothing (``_parse``). ``losses`` is what a change
would delete that isn't due to go already, for the page that asks before saving it.

Metrics hold counts only (no names or addresses), so they're kept forever.
Every prune deletes in small batches, each in its own short transaction, so
the portal and collector threads aren't held up. Connections already use
``PRAGMA secure_delete = FAST`` (``db.connect``), so deleted rows are zeroed
when that costs no extra I/O.
"""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
from collections.abc import Iterable
from contextlib import nullcontext
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta

from . import (
    backup_copies,
    backup_signing,
    bills,
    client_settings,
    events,
    expected_changes,
    phone_calls,
    seats,
    store,
)
from .db import transaction
from .store import EVERYONE, Whose
from .text import plural

log = logging.getLogger(__name__)

PREFIX = "retention."
FOREVER = "forever"
SNAPSHOTS = "snapshots"  # sign-in detail: as long as its snapshot

# Activity log entries are the record of who changed what (and of every
# sign-in); security reviews and incident investigations look back at least a
# year, so the log can't be set shorter than this.
AUDIT_FLOOR_DAYS = 365
# A client may ask for last year's report again; month-end reporting also
# reads the latest issued file. Issued reports are never deleted sooner.
ISSUED_FLOOR_DAYS = 365

# Objects that hold sign-in detail: who signed in, from which address, country and city.
# The data sources that store them.
SIGNIN_COLLECTORS = ("sign_ins", "legacy_signins")
SIGNIN_KINDS = (
    "sign_in_status",
    "sign_in_account",
    "sign_in_location",
    "sign_in_country",
    "sign_in_app",
    "sign_in_failure",
    "sign_in_failure_ip",
    "risky_sign_in",
    "sign_in_policy_status",
    "sign_in_policy",
    "sign_in_policy_person",
    "past_policy_status",
    "past_policy_sign_in",
    "legacy_signin",
    "legacy_signin_status",
)
# Totals about one person's phone calls, or one number's. Only the latest collection keeps any.
CALL_KINDS = phone_calls.ABOUT_PEOPLE
# Lists kept as they are now and no further back. A name nothing stores yet does no harm, so add one here before its
# collector is written, never after: what was recorded meanwhile would stay.
LATEST_ONLY = frozenset(
    {
        "device_apps",  # which apps are on each company computer
        "device_app_name",  # the names those are given by number
        "protected_app",  # whose phone has which protected work app
        "weakness_cve",  # each known weakness, and how many devices have it
        "named_file",  # files whose names look like they hold a password
        "named_file_total",  # and how many each site has
        "noted_file",  # files worth a look: long paths, programs, old backups
        "noted_file_total",
        "site_editors",  # who last changed the files on each site
        "mail_flow_day",  # how much mail went each day: each collection holds all its own days
        "mail_rule_hit_day",  # how often each mail rule was used each day, in the same way
        "deleted_mailbox",
        "inactive_mailbox",
        "mail_contact",  # people outside the client
        "blocked_entry",  # what the client has blocked in email, and who blocked it
        "protected_person",  # whom an attacker is expected to pretend to be
        "spoofed_sender",  # who sends with a faked address
        "priority_person",  # whom Microsoft is asked to watch more closely
        "mail_extras_status",  # what was read of those four, and how many outsiders are on them
        "alert_item",  # the files, links, addresses and apps behind each alert
        "alert_item_status",  # that they were read
    }
)
# Lists kept in snapshots alone: big, or about people, and no report asks what they were on a day between.
SNAPSHOT_ONLY = frozenset(
    {
        "user_usage_detail",  # what each person did in each Microsoft 365 service
        "service_day",  # how many people used each service each day: Microsoft's 30 days move on every night
        "library_tally",  # each library's files by kind, age and size
    }
)
# What the daily history (``state_history.py``) never records.
UNRECORDED = frozenset((*SIGNIN_KINDS, *CALL_KINDS, *LATEST_ONLY, *SNAPSHOT_ONLY))

# key: (label, minimum, maximum, what "keep" means). None as a value means forever (or follow snapshots).
LIMITS = {
    "keep_daily": (1, 3650),
    "keep_monthly": (0, 1200),
    "signin_days": (30, 3650),
    "findings_days": (30, 3650),
    "run_log_days": (7, 3650),
    "audit_days": (AUDIT_FLOOR_DAYS, 36500),
    "issued_days": (ISSUED_FLOOR_DAYS, 36500),
    "history_signin_days": (30, 3650),
    "history_daily_months": (1, 120),
    "history_audit_years": (1, 100),
    "history_activity_months": (6, 84),
    "state_months": (1, 1200),
    "call_months": phone_calls.PEOPLE_LIMITS,
    "seat_months": (2, 120),  # the month before is what "added since last month" compares with
    "bill_months": (3, 120),  # the two before say which distributors' bills are still to come
}
# Which settings may be "keep forever" (or, for sign-in detail, "as long as the snapshot").
OPEN_ENDED = {
    "keep_monthly",
    "signin_days",
    "findings_days",
    "run_log_days",
    "audit_days",
    "issued_days",
    "history_daily_months",
    "history_audit_years",
    "history_activity_months",
    "state_months",
    "seat_months",
    "bill_months",
}
FOREVER_MONTHS = 10**6  # snapshots_to_keep's limit for "every month"


@dataclass(frozen=True)
class Policy:
    keep_daily: int = 30
    keep_monthly: int | None = 12  # None: the last run of every month, forever
    signin_days: int | None = None  # None: as long as the snapshot it's in
    findings_days: int | None = None  # None: resolved findings kept forever
    run_log_days: int | None = store.RUN_LOG_DAYS  # None: info lines kept forever
    audit_days: int | None = None  # None: activity log kept forever
    issued_days: int | None = None  # None: issued reports kept forever
    # Activity history: the plan's recommended defaults (D18). Raw sign-ins can't be kept forever.
    history_signin_days: int = 180
    history_daily_months: int | None = 25  # None: daily sign-in summaries kept forever
    history_audit_years: int | None = 7  # None: directory audit events kept forever
    history_activity_months: int | None = 24  # the audit log's file and mailbox events; None: forever
    state_months: int | None = 25  # daily history (state_history.py); None: kept forever
    call_months: int = phone_calls.PEOPLE_MONTHS  # calls per person, counting the month it is
    seat_months: int | None = 25  # names in recorded months of Seats to bill; None: kept forever
    bill_months: int | None = 25  # distributors' bills, counting this month's; None: kept forever


def defaults(cfg) -> Policy:
    """Today's behaviour: what applies when an admin hasn't changed anything."""
    return Policy(keep_daily=cfg.keep_daily, keep_monthly=cfg.keep_monthly)


def _parse(key: str, raw: str, whose: str):
    """A stored period. One that can't be read keeps as much as the setting can, rather than fall back to a period
    that may be shorter than the one that was chosen."""
    if raw in (FOREVER, SNAPSHOTS) and key in OPEN_ENDED:
        return None
    try:
        value = int(raw)
    except ValueError:
        log.warning("%s retention setting for %s can't be read, so nothing is deleted under it", whose, key)
        return None if key in OPEN_ENDED else LIMITS[key][1]
    low, high = LIMITS[key]
    return min(max(value, low), high)  # the floors hold even if the table was edited by hand


def read(key: str, raw: str) -> int | None:
    """A client's or a group's stored period."""
    return _parse(key, raw, "A client's own")


def load(conn, cfg, tenant_id: int | None = None) -> Policy:
    """The policy in force for one client, or (without one) the default for all clients."""
    default = _load_default(conn, cfg)
    if tenant_id is None:
        return default
    return _overlaid(tenant_id, default, client_settings.given(conn, tenant_id, client_settings.RETENTION_KEYS))


def _load_default(conn, cfg) -> Policy:
    base = defaults(cfg)
    stored = {
        r["key"][len(PREFIX) :]: r["value"]
        for r in conn.execute("SELECT key, value FROM settings WHERE key LIKE 'retention.%'")
    }
    known = {f.name for f in fields(Policy)}
    return replace(base, **{k: _parse(k, v, "The") for k, v in stored.items() if k in known})


def _overlaid(tenant_id: int, default: Policy, own: dict[str, str]) -> Policy:
    values = {k.removeprefix(PREFIX): v for k, v in own.items()}
    return replace(default, **{k: _parse(k, v, f"Client {tenant_id}'s own") for k, v in values.items()})


@dataclass(frozen=True)
class Plan:
    """Every client's policy: the default, and the policy of each client with a period of its own."""

    default: Policy
    own: dict[int, Policy] = field(default_factory=dict)

    def policy(self, tenant_id: int) -> Policy:
        return self.own.get(tenant_id, self.default)

    def groups(self, *keys: str) -> list[tuple[Policy, Whose]]:
        """The clients sharing each value of ``keys``: the default's first (also anything whose client is
        gone), then those that differ from it."""

        def values(p: Policy) -> tuple:
            return tuple(getattr(p, k) for k in keys)

        differ: dict[tuple, list[int]] = {}
        for tenant_id, policy in self.own.items():
            if values(policy) != values(self.default):
                differ.setdefault(values(policy), []).append(tenant_id)
        out = [(self.default, Whose.but(t for ids in differ.values() for t in ids))]
        return out + [(self.own[ids[0]], Whose.only(ids)) for ids in differ.values()]


def plan(conn, cfg, default: Policy | None = None, stored: dict[int, dict[str, str]] | None = None) -> Plan:
    """Every client's policy as stored, or as it would be with another ``default``. ``stored`` replaces what was chosen
    for clients and their groups."""
    default = default or _load_default(conn, cfg)
    if stored is None:
        stored = client_settings.given_every(conn, client_settings.RETENTION_KEYS)
    return Plan(default, {t: _overlaid(t, default, own) for t, own in stored.items()})


def validate_one(key: str, form) -> tuple[int | None, str | None]:
    """One setting from a form (``<key>`` = number, ``<key>_forever`` = "1"), or an error to show."""
    if key in OPEN_ENDED and form.get(f"{key}_forever") == "1":
        return None, None
    raw = (form.get(key) or "").strip()
    try:
        value = int(raw)
    except ValueError:
        return None, f"Enter a whole number for {LABELS[key].lower()}."
    low, high = LIMITS[key]
    if not low <= value <= high:
        return None, f"{LABELS[key]} must be between {low:,} and {high:,} {UNITS.get(key, 'day')}s."
    return value, None


def validate(form: dict) -> tuple[Policy | None, dict[str, str]]:
    """A Policy from the settings form, or the error to show at each setting that can't be used."""
    values, problems = {}, {}
    for f in fields(Policy):
        values[f.name], problem = validate_one(f.name, form)
        if problem:
            problems[f.name] = problem
    return (None if problems else Policy(**values)), problems


def stored_value(key: str, value: int | None) -> str:
    """A setting as the settings and client_settings tables keep it."""
    return str(value) if value is not None else (SNAPSHOTS if key == "signin_days" else FOREVER)


def save(conn, policy: Policy, was: Policy | None = None) -> None:
    """Store every setting, or only those that differ from ``was`` (in the caller's transaction)."""
    for key, value in asdict(policy).items():
        if was is not None and value == getattr(was, key):
            continue
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (PREFIX + key, stored_value(key, value)),
        )


LABELS = {
    "keep_daily": "Daily snapshots",
    "keep_monthly": "Monthly snapshots",
    "signin_days": "Sign-in detail",
    "findings_days": "Resolved findings",
    "run_log_days": "Run logs",
    "audit_days": "Activity log",
    "issued_days": "Issued reports",
    "history_signin_days": "Sign-in history",
    "history_daily_months": "Daily sign-in summaries",
    "history_audit_years": "Directory audit history",
    "history_activity_months": "Files and mailbox events",
    "state_months": "Daily history",
    "call_months": "Phone call totals per person",
    "seat_months": "Names in recorded months",
    "bill_months": "Distributors' bills",
}
UNITS = {
    "keep_daily": "day",
    "keep_monthly": "month",
    "history_daily_months": "month",
    "history_audit_years": "year",
    "history_activity_months": "month",
    "state_months": "month",
    "call_months": "month",
    "seat_months": "month",
    "bill_months": "month",
}


def describe(key: str, value) -> str:
    """One setting in words, for the audit log and the page ("30 days", "forever")."""
    if value is None:
        return "as long as its snapshot" if key == "signin_days" else "forever"
    return plural(value, UNITS.get(key, "day"))


def changed(old: Policy, new: Policy) -> list[tuple[str, str, str]]:
    """Each setting that differs: (key, what it was, what it would be), in words."""
    a, b = asdict(old), asdict(new)
    return [(k, describe(k, a[k]), describe(k, b[k])) for k in a if a[k] != b[k]]


def changes(old: Policy, new: Policy) -> list[str]:
    return [f"{LABELS[k]}: {was} → {now}" for k, was, now in changed(old, new)]


def _kept(value: int | None) -> float:
    """How long a setting keeps something, to compare two. None is the longest it can be kept."""
    return float("inf") if value is None else value


def longest(a: Policy, b: Policy) -> Policy:
    """Each setting as long as the longer of the two keeps it, for a restore. Phone call totals per person go by the
    shorter: they only ever run out, so a copy mustn't bring back what has."""
    a, b = asdict(a), asdict(b)
    return Policy(**{k: (min if k == "call_months" else max)(a[k], b[k], key=_kept) for k in a})


def lengthened(old: Policy, new: Policy) -> list[str]:
    """The ``changes`` that keep something for longer than before."""
    a, b = asdict(old), asdict(new)
    return [f"{LABELS[k]}: {describe(k, a[k])} → {describe(k, b[k])}" for k in a if _kept(b[k]) > _kept(a[k])]


def shortened(old: Policy, new: Policy) -> list[str]:
    """The ``changes`` that keep something for less time than before."""
    a, b = asdict(old), asdict(new)
    return [f"{LABELS[k]}: {describe(k, a[k])} → {describe(k, b[k])}" for k in a if _kept(b[k]) < _kept(a[k])]


# -- Pruning ---------------------------------------------------------------------------------------


def _cutoff(days: int, now: datetime | None) -> str:
    return ((now or datetime.now(UTC)) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def _months(policy: Policy) -> int:
    return FOREVER_MONTHS if policy.keep_monthly is None else policy.keep_monthly


def _delete_ids(conn, table: str, ids: list[int], batch: int) -> int:
    deleted = 0
    for i in range(0, len(ids), batch):
        chunk = ids[i : i + batch]
        with transaction(conn, immediate=True):
            deleted += conn.execute(f"DELETE FROM {table} WHERE id IN ({','.join('?' * len(chunk))})", chunk).rowcount
    return deleted


_SIGNIN_MARKS = ",".join("?" * len(SIGNIN_KINDS))
_SIGNIN_RUNS = (
    f"SELECT id FROM runs WHERE collector IN {SIGNIN_COLLECTORS} AND finished_at < ? AND {{whose}}"
    f" AND EXISTS (SELECT 1 FROM objects o WHERE o.run_id = runs.id AND o.kind IN ({_SIGNIN_MARKS})) ORDER BY id"
)


def prune_signin_detail(
    conn, days: int | None, batch: int = 100, now: datetime | None = None, whose: Whose = EVERYONE
) -> int:
    """Delete sign-in detail from runs that finished more than ``days`` ago. Returns objects deleted."""
    if days is None:
        return 0
    args = (_cutoff(days, now), *whose.args, *SIGNIN_KINDS)
    runs = [r["id"] for r in conn.execute(_SIGNIN_RUNS.format(whose=whose.sql), args)]
    deleted = 0
    for i in range(0, len(runs), batch):
        chunk = runs[i : i + batch]
        where = f"run_id IN ({','.join('?' * len(chunk))}) AND kind IN ({_SIGNIN_MARKS})"
        with transaction(conn, immediate=True):
            deleted += conn.execute(
                f"SELECT COALESCE(SUM(items), 0) FROM objects WHERE {where}", (*chunk, *SIGNIN_KINDS)
            ).fetchone()[0]
            conn.execute(f"DELETE FROM objects WHERE {where}", (*chunk, *SIGNIN_KINDS))
    # What a read by day held (``day_pictures.py``) goes with the next run, but a paused client has none.
    conn.execute(
        f"DELETE FROM day_pictures WHERE collector IN {SIGNIN_COLLECTORS} AND read_at < ? AND {whose.sql}",
        (_cutoff(days, now), *whose.args),
    )
    return deleted


def _signin_count(conn, days: int | None, now: datetime | None, whose: Whose = EVERYONE) -> int:
    if days is None:
        return 0
    return conn.execute(
        f"SELECT COALESCE(SUM(items), 0) FROM objects WHERE kind IN ({_SIGNIN_MARKS})"
        f" AND run_id IN ({_SIGNIN_RUNS.format(whose=whose.sql)})",
        (*SIGNIN_KINDS, _cutoff(days, now), *whose.args, *SIGNIN_KINDS),
    ).fetchone()[0]


# Each tenant's earliest findings are kept: alert emails leave out a tenant's first scan by
# comparing with MIN(first_seen) (delivery.alert_items), so that marker mustn't move. Accepted
# risks are kept too: findings.sync carries an acceptance over when the finding reopens, so
# deleting one would bring it back unaccepted and alert on it.
_FINDINGS = (
    "SELECT id FROM findings WHERE resolved_at IS NOT NULL AND resolved_at < ? AND accepted_at IS NULL"
    " AND first_seen > (SELECT MIN(f.first_seen) FROM findings f WHERE f.tenant_id = findings.tenant_id)"
    " AND {whose} ORDER BY id"
)


def _findings(conn, days: int | None, now: datetime | None, whose: Whose) -> list[int]:
    if days is None:
        return []
    return [r["id"] for r in conn.execute(_FINDINGS.format(whose=whose.sql), (_cutoff(days, now), *whose.args))]


def _past_findings(conn, days: int | None, now: datetime | None, whose: Whose, going: Iterable[int]) -> list[int]:
    """Earlier times a finding was open, closed more than ``days`` ago, but for the findings that are ``going`` too."""
    if days is None:
        return []
    going = set(going)
    rows = conn.execute(
        f"SELECT id, finding_id FROM past_findings WHERE resolved_at < ? AND {whose.sql} ORDER BY id",
        (_cutoff(days, now), *whose.args),
    )
    return [r["id"] for r in rows if r["finding_id"] not in going]


def _own_findings(conn, days: int | None, now: datetime | None, whose: Whose) -> list[int]:
    """What our own checks found that was fixed more than ``days`` ago (``own_checks.py``). One that comes back later is
    new, and its risk has to be accepted again whether it was kept or not."""
    if days is None:
        return []
    sql = f"SELECT id FROM own_findings WHERE resolved_at < ? AND {whose.sql} ORDER BY id"
    return [r["id"] for r in conn.execute(sql, (_cutoff(days, now), *whose.args))]


def _count_findings(conn, days: int | None, now: datetime | None, whose: Whose) -> int:
    going = _findings(conn, days, now, whose)
    own = _own_findings(conn, days, now, whose)
    return len(going) + len(_past_findings(conn, days, now, whose, going)) + len(own)


def prune_findings(
    conn, days: int | None, batch: int = 500, now: datetime | None = None, whose: Whose = EVERYONE
) -> int:
    """Delete findings resolved more than ``days`` ago. Open and accepted findings always stay, but not the earlier
    times they were open, once those closed that long ago."""
    going = _findings(conn, days, now, whose)
    past = _past_findings(conn, days, now, whose, going)
    own = _own_findings(conn, days, now, whose)
    deleted = _delete_ids(conn, "findings", going, batch) + _delete_ids(conn, "past_findings", past, batch)
    return deleted + _delete_ids(conn, "own_findings", own, batch)


def prune_audit_log(conn, days: int | None, batch: int = 1000, now: datetime | None = None) -> int:
    """Delete activity log entries older than ``days`` (never fewer than AUDIT_FLOOR_DAYS)."""
    if days is None:
        return 0
    cutoff = _cutoff(max(days, AUDIT_FLOOR_DAYS), now)
    deleted = 0
    while True:
        with transaction(conn, immediate=True):
            n = conn.execute(
                "DELETE FROM audit_log WHERE id IN (SELECT id FROM audit_log WHERE ts < ? LIMIT ?)", (cutoff, batch)
            ).rowcount
        deleted += n
        if n < batch:
            return deleted


# Every file of each tenant's latest send of each report is never deleted: month-end reporting
# reads it ("new findings since the last report", re-issuing the last approved files). One send
# stores its PDF and XLSX under the same kind and issued_at, so match on the send, not one row.
_ISSUED = (
    "SELECT id FROM issued_reports r WHERE issued_at < ?"
    " AND issued_at < (SELECT MAX(l.issued_at) FROM issued_reports l"
    " WHERE l.tenant_id = r.tenant_id AND l.kind = r.kind) AND {whose} ORDER BY id"
)


def _issued(conn, days: int | None, now: datetime | None, whose: Whose) -> list[int]:
    if days is None:
        return []
    cutoff = _cutoff(max(days, ISSUED_FLOOR_DAYS), now)
    return [r["id"] for r in conn.execute(_ISSUED.format(whose=whose.sql), (cutoff, *whose.args))]


def prune_issued(conn, days: int | None, batch: int = 50, now: datetime | None = None, whose: Whose = EVERYONE) -> int:
    """Delete issued reports older than ``days`` (never fewer than ISSUED_FLOOR_DAYS)."""
    return _delete_ids(conn, "issued_reports", _issued(conn, days, now, whose), batch)


def _months_ago(now: datetime, months: int) -> datetime:
    index = now.year * 12 + now.month - 1 - months
    year, month = divmod(index, 12)
    return now.replace(year=year, month=month + 1, day=min(now.day, calendar.monthrange(year, month + 1)[1]))


def history_cutoffs(policy: Policy, now: datetime | None = None) -> dict[str, datetime | None]:
    """Per activity history store, the time before which its rows go (None: kept forever)."""
    now = now or datetime.now(UTC)
    return {
        "history_signin_days": now - timedelta(days=policy.history_signin_days),
        "history_daily_months": None
        if policy.history_daily_months is None
        else _months_ago(now, policy.history_daily_months),
        "history_audit_years": None
        if policy.history_audit_years is None
        else _months_ago(now, 12 * policy.history_audit_years),
        "history_activity_months": None
        if policy.history_activity_months is None
        else _months_ago(now, policy.history_activity_months),
    }


HISTORY_STORES = {
    "history_signin_days": ("signins",),
    "history_daily_months": ("daily",),
    "history_audit_years": ("audits",),
    "history_activity_months": ("activity", "adminrecords"),  # both from the audit log
}
# Stores with no setting, and the months each keeps. Clients are told how long (``extra_data.ITEMS``), so a longer time
# would need them told again.
FIXED_MONTHS = {"intune": 12, "provisioning": 12, "cloudpcs": 12}
# Each log's history is the stores read from it: the sign-in log's is its sign-ins and their daily summaries.
# The audit log reads one log per content type (auditlog/feed.CONTENT_TYPES) into the activity store.
HISTORY_SOURCES = {
    "signins": ("history_signin_days", "history_daily_months"),
    "audits": ("history_audit_years",),
    "activity:Audit.SharePoint": ("history_activity_months",),
    "activity:Audit.Exchange": ("history_activity_months",),
}


def prune_state(
    conn, months: int | None, now: datetime | None = None, dry_run: bool = False, whose: Whose = EVERYONE
) -> int:
    """Forget (or count) the daily history from more than ``months`` ago. Returns recorded runs removed."""
    from . import score_history, state_history

    if months is None:
        return 0
    before = _months_ago(now or datetime.now(UTC), months).strftime("%Y-%m-%dT%H:%M:%SZ")
    if not dry_run:  # not counted: a day of these is a few numbers about the client, with nobody in them
        score_history.prune(conn, before[:10], whose)
    return state_history.prune(conn, before, dry_run=dry_run, whose=whose)


_CALL_MARKS = ",".join("?" * len(CALL_KINDS))


def prune_calls(conn, months: int, now: datetime | None = None, dry_run: bool = False, whose: Whose = EVERYONE) -> int:
    """Delete (or count) phone call totals about people: every one of a collection that isn't the client's latest, and
    those of months that have run out in the latest. It goes by the calendar, not by collections, so a paused client's
    go too. Returns totals deleted."""
    first = phone_calls.first_month(months, now)
    runs = conn.execute(
        f"SELECT id, tenant_id FROM runs WHERE collector = ? AND finished_at IS NOT NULL AND {whose.sql}"
        f" AND EXISTS (SELECT 1 FROM objects o WHERE o.run_id = runs.id AND o.kind IN ({_CALL_MARKS})) ORDER BY id",
        (phone_calls.COLLECTOR, *whose.args, *CALL_KINDS),
    ).fetchall()
    deleted = 0
    for run in runs:
        latest = store.latest_run(conn, run["tenant_id"], phone_calls.COLLECTOR)
        keeps = latest is not None and latest["id"] == run["id"]
        for kind in CALL_KINDS:
            with nullcontext() if dry_run else transaction(conn, immediate=True):
                lines = store.stored_lines(conn, run["id"], kind)
                kept = {k: v for k, v in lines.items() if keeps and not phone_calls.expired(k, first)}
                deleted += len(lines) - len(kept)
                if not dry_run and len(kept) < len(lines):
                    store.write_packs(conn, run["id"], kind, kept)
    return deleted


def prune_superseded(conn, dry_run: bool = False) -> int:
    """Delete (or count) the ``LATEST_ONLY`` lists in every collection but the client's latest good one. There's no
    setting for it, so it's the same for every client. Returns rows deleted."""
    kinds = sorted(LATEST_ONLY)
    marks = ",".join("?" * len(kinds))
    held = conn.execute(
        "SELECT o.run_id, o.kind, SUM(o.items) AS items, r.tenant_id, r.collector FROM objects o"
        f" JOIN runs r ON r.id = o.run_id WHERE o.kind IN ({marks}) AND r.finished_at IS NOT NULL"
        " GROUP BY o.run_id, o.kind ORDER BY o.run_id",
        kinds,
    ).fetchall()
    latest = {
        source: store.latest_run(conn, *source) for source in {(row["tenant_id"], row["collector"]) for row in held}
    }
    deleted = 0
    for row in held:
        newest = latest[row["tenant_id"], row["collector"]]
        if newest is None or row["run_id"] >= newest["id"]:
            continue
        deleted += row["items"]
        if not dry_run:
            with transaction(conn, immediate=True):
                conn.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (row["run_id"], row["kind"]))
    return deleted


def _as_plan(policy: Policy | Plan) -> Plan:
    return policy if isinstance(policy, Plan) else Plan(policy)


def prune_history(
    conn,
    policy: Policy | Plan,
    now: datetime | None = None,
    dry_run: bool = False,
    tenant_id: int | None = None,
    keep: Iterable[int] = (),
) -> dict[str, int]:
    """Delete (or count) activity history older than its period, per setting. A client's history then starts where
    the longest-kept of its stores does (``events.trim_coverage``). ``tenant_id`` limits it to one client. ``keep``
    is ``events.prune``'s."""
    p = _as_plan(policy)
    keep_all = dict.fromkeys(HISTORY_STORES)
    if tenant_id is None:
        cutoffs = history_cutoffs(p.default, now)
        own = {t: history_cutoffs(theirs, now) for t, theirs in p.own.items()}
        own = {t: theirs for t, theirs in own.items() if theirs != cutoffs}
    else:
        cutoffs, own = keep_all, {tenant_id: history_cutoffs(p.policy(tenant_id), now)}
    out = {
        key: sum(
            events.prune(
                conn,
                kept_in,
                cutoffs[key],
                dry_run=dry_run,
                own={t: theirs[key] for t, theirs in own.items()},
                keep=keep,
            )
            for kept_in in HISTORY_STORES[key]
        )
        for key in cutoffs
    }
    for source, keys in HISTORY_SOURCES.items():
        if not dry_run:
            starts = {t: _starts(theirs, keys) for t, theirs in own.items()}
            events.trim_coverage(conn, source, _starts(cutoffs, keys), starts)
    if not dry_run:  # what was said about a change goes when the change does
        whose = (
            p.groups("history_audit_years") if tenant_id is None else [(p.policy(tenant_id), Whose.only([tenant_id]))]
        )
        expected_changes.prune(conn, [(history_cutoffs(g, now)["history_audit_years"], w) for g, w in whose])
    return out


def prune_fixed(conn, now: datetime | None = None, keep: Iterable[int] = ()) -> int:
    """Delete what's older than it's ever kept from the logs in ``FIXED_MONTHS``, each of which then starts there.
    ``keep`` is ``events.prune``'s. Returns rows deleted."""
    now = now or datetime.now(UTC)
    deleted = 0
    for log_store, months in FIXED_MONTHS.items():
        cutoff = _months_ago(now, months)
        deleted += events.prune(conn, log_store, cutoff, keep=keep)
        events.trim_coverage(conn, log_store, cutoff)
    return deleted


def _starts(cutoffs: dict[str, datetime | None], keys) -> datetime | None:
    """Where a log's history starts: at the longest-kept of its stores, or None when one keeps everything."""
    kept_from = [cutoffs[key] for key in keys]
    return None if None in kept_from else min(kept_from)


def _snapshots(conn, groups, tz: str) -> set[int]:
    """The runs whose snapshots would go now."""
    return {
        run for p, whose in groups for run in store.snapshots_to_prune(conn, p.keep_daily, _months(p), tz, whose=whose)
    }


def dry_run(
    conn, policy: Policy | Plan, tz: str = "UTC", now: datetime | None = None, tenant_id: int | None = None
) -> dict[str, int]:
    """Roughly what the next daily prune would delete under ``policy``, per setting, for every client or just one.
    Deletes nothing."""
    p = _as_plan(policy)

    def groups(*keys: str) -> list[tuple[Policy, Whose]]:
        return p.groups(*keys) if tenant_id is None else [(p.policy(tenant_id), Whose.only([tenant_id]))]

    default = p.default
    count = {
        "snapshots": len(_snapshots(conn, groups("keep_daily", "keep_monthly"), tz)),
        "signin_days": sum(_signin_count(conn, g.signin_days, now, w) for g, w in groups("signin_days")),
        "findings_days": sum(_count_findings(conn, g.findings_days, now, w) for g, w in groups("findings_days")),
        "audit_days": 0,
        "issued_days": sum(len(_issued(conn, g.issued_days, now, w)) for g, w in groups("issued_days")),
        "state_months": sum(
            prune_state(conn, g.state_months, now, dry_run=True, whose=w) for g, w in groups("state_months")
        ),
        "run_log_days": 0,
        "bill_months": 0,
        "call_months": sum(
            prune_calls(conn, g.call_months, now, dry_run=True, whose=w) for g, w in groups("call_months")
        ),
        "seat_months": sum(
            seats.prune_names(conn, g.seat_months, now, dry_run=True, whose=w) for g, w in groups("seat_months")
        ),
        **prune_history(conn, p, now, dry_run=True, tenant_id=tenant_id),
    }
    if tenant_id is None:
        count["bill_months"] = bills.prune(conn, default.bill_months, now, dry_run=True)
    if tenant_id is None and default.run_log_days is not None:
        count["run_log_days"] = store.run_logs_to_prune(conn, default.run_log_days, now)
    if tenant_id is None and default.audit_days is not None:
        count["audit_days"] = conn.execute(
            "SELECT COUNT(*) FROM audit_log WHERE ts < ?", (_cutoff(max(default.audit_days, AUDIT_FLOOR_DAYS), now),)
        ).fetchone()[0]
    return count


# -- What a change would delete ------------------------------------------------------------------------


@dataclass(frozen=True)
class Loss:
    """One kind of data a change would delete at the next daily pass, that isn't due to go already."""

    label: str
    old: str
    new: str
    count: int
    noun: str
    before: datetime | None  # nothing from before then is left; None for snapshots, which are thinned out
    effect: str


NOUNS = {
    "snapshots": "older snapshot",
    "state_months": "older collection",
    "signin_days": "sign-in row",
    "history_signin_days": "sign-in",
    "history_daily_months": "daily summary",
    "history_audit_years": "audit event",
    "history_activity_months": "file or mailbox event",
    "findings_days": "resolved finding",
    "run_log_days": "log line",
    "audit_days": "entry",
    "issued_days": "issued report",
    "call_months": "monthly call total",
    "seat_months": "monthly name list",
    "bill_months": "distributor's bill",
}
EFFECTS = {
    "snapshots": "What changed can't compare with the days and months that go.",
    "state_months": "Reports and people's pages can't be opened as they were before then.",
    "signin_days": "Sign-in reports opened as they were before then have no names, addresses or places.",
    "history_signin_days": "Activity history can't list or download single sign-ins from before then.",
    "history_daily_months": "Activity history has no sign-in totals from before then.",
    "history_audit_years": "Admin changes from before then can't be looked up. Microsoft only keeps 30 days itself.",
    "history_activity_months": "Files, mailbox access and what admins changed in SharePoint and Exchange from before "
    "then can't be looked up.",
    "findings_days": "Reviews can't show what was fixed before then, and a problem that comes back shows as new.",
    "run_log_days": "Older collections no longer show their progress lines. Warnings and errors stay.",
    "audit_days": "Who did what in Office Sentry before then can't be looked up.",
    "issued_days": "Report history no longer has the files sent before then, except each report's latest.",
    "call_months": "Phone calls can't say who made calls, or on which number, before then. The client's own monthly "
    "totals stay.",
    "seat_months": "Seats to bill can't say who was counted in the months before then. What was billed stays.",
    "bill_months": "Bills from before then can't be opened, and licences paid for ahead on one no longer count.",
}


def begins(key: str, policy: Policy, now: datetime | None = None) -> datetime | None:
    """The day a setting keeps back to: nothing from before then is left. None when it's kept forever, or (sign-in
    detail) as long as its snapshot."""
    now = now or datetime.now(UTC)
    if key in HISTORY_STORES:
        return history_cutoffs(policy, now)[key]
    value = getattr(policy, key)
    if value is None:
        return None
    if key in ("state_months", "keep_monthly"):
        return _months_ago(now, value)
    if key == "seat_months":
        return datetime.fromisoformat(f"{seats.first_month_named(value, now)}-01").replace(tzinfo=UTC)
    if key == "bill_months":
        return datetime.fromisoformat(f"{bills.first_month_kept(value, now)}-01").replace(tzinfo=UTC)
    if key == "call_months":
        return datetime.fromisoformat(f"{phone_calls.first_month(value, now)}-01").replace(tzinfo=UTC)
    return now - timedelta(
        days=max(value, {"audit_days": AUDIT_FLOOR_DAYS, "issued_days": ISSUED_FLOOR_DAYS}.get(key, 0))
    )


def losses(conn, cfg, old: Plan, new: Plan, tenant_id: int | None = None, now: datetime | None = None) -> list[Loss]:
    """What going from ``old`` to ``new`` would delete at the next daily pass beyond what ``old`` deletes anyway:
    one client's data, or (changing the default) that of every client the change reaches."""
    now = now or datetime.now(UTC)
    a = old.default if tenant_id is None else old.policy(tenant_id)
    b = new.default if tenant_id is None else new.policy(tenant_id)
    changed = {k for k in LABELS if getattr(a, k) != getattr(b, k)}
    if not changed:
        return []
    out = []
    if changed & {"keep_daily", "keep_monthly"}:

        def runs(p: Plan) -> set[int]:
            pair = ("keep_daily", "keep_monthly")
            groups = p.groups(*pair) if tenant_id is None else [(p.policy(tenant_id), Whose.only([tenant_id]))]
            return _snapshots(conn, groups, cfg.timezone)

        if n := len(runs(new) - runs(old)):
            words = [f"{describe('keep_daily', p.keep_daily)} and {_monthly(p)}" for p in (a, b)]
            out.append(Loss("Snapshots", *words, n, NOUNS["snapshots"], None, EFFECTS["snapshots"]))
    was = dry_run(conn, old, cfg.timezone, now, tenant_id)
    will = dry_run(conn, new, cfg.timezone, now, tenant_id)
    for key in LABELS:
        if key in changed and key not in ("keep_daily", "keep_monthly") and will[key] > was[key]:
            out.append(
                Loss(
                    LABELS[key],
                    describe(key, getattr(a, key)),
                    describe(key, getattr(b, key)),
                    will[key] - was[key],
                    NOUNS[key],
                    begins(key, b, now),
                    EFFECTS[key],
                )
            )
    return out


def losses_among(conn, cfg, old: Plan, new: Plan, tenant_ids, now: datetime | None = None) -> list[Loss]:
    """``losses`` for a change to several clients at once, as one list. What some of them would keep for longer never
    makes up for what others would lose."""
    now = now or datetime.now(UTC)
    moved = {t: (old.policy(t), _shortest(old.policy(t), new.policy(t))) for t in tenant_ids}
    moved = {t: (a, b) for t, (a, b) in moved.items() if a != b}
    if not moved:
        return []
    less = replace(old, own={**old.own, **{t: b for t, (_, b) in moved.items()}})
    if len(moved) == 1:
        return losses(conn, cfg, old, less, next(iter(moved)), now)

    def words(key: str, which: int) -> str:
        values = {
            getattr(pair[which], key) for pair in moved.values() if getattr(pair[0], key) != getattr(pair[1], key)
        }
        return " or ".join(describe(key, v) for v in sorted(values, key=_kept))

    changed = {k for k in LABELS if any(getattr(a, k) != getattr(b, k) for a, b in moved.values())}
    out = []
    if snapshots := changed & {"keep_daily", "keep_monthly"}:
        pair = ("keep_daily", "keep_monthly")
        runs = [_snapshots(conn, p.groups(*pair), cfg.timezone) for p in (old, less)]
        if n := len(set(runs[1]) - set(runs[0])):
            both = [
                " and ".join(f"{words(k, i)} of {LABELS[k].lower()}" for k in pair if k in snapshots) for i in (0, 1)
            ]
            out.append(Loss("Snapshots", *both, n, NOUNS["snapshots"], None, EFFECTS["snapshots"]))
    was, will = (dry_run(conn, p, cfg.timezone, now) for p in (old, less))
    for key in LABELS:
        if key in changed - {"keep_daily", "keep_monthly"} and will[key] > was[key]:
            before = [begins(key, b, now) for a, b in moved.values() if getattr(a, key) != getattr(b, key)]
            latest = max((d for d in before if d), default=None)
            n = will[key] - was[key]
            out.append(Loss(LABELS[key], words(key, 0), words(key, 1), n, NOUNS[key], latest, EFFECTS[key]))
    return out


def _shortest(a: Policy, b: Policy) -> Policy:
    a, b = asdict(a), asdict(b)
    return Policy(**{k: min(a[k], b[k], key=_kept) for k in a})


def _monthly(p: Policy) -> str:
    return "every month" if p.keep_monthly is None else plural(p.keep_monthly, "monthly snapshot")


def change_token(old: Policy, new: Policy) -> str:
    """Names one change exactly, so agreeing to it can't save another: the page that asks sends it back, and it's
    different once either the default or the client's own value has moved."""
    text = json.dumps([asdict(old), asdict(new)], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:32]


def apply(conn, cfg, now: datetime | None = None) -> dict[str, int]:
    """The worker's daily prune under the stored policies. Returns what each step removed."""
    from . import share_links
    from .api import tokens
    from .auditlog import ledger
    from .reports import designs

    p = plan(conn, cfg)
    tokens.prune(conn, now)
    share_links.prune(conn, now)
    ledger.prune(conn, now)
    bills.clear_drafts(conn, now)
    designs.prune(conn, now)

    def each(step, *keys: str) -> int:
        return sum(step(policy, whose) for policy, whose in p.groups(*keys))

    done = {
        "snapshots": each(
            lambda g, w: store.prune_snapshots(conn, g.keep_daily, _months(g), cfg.timezone, whose=w),
            "keep_daily",
            "keep_monthly",
        )
    }
    if done["snapshots"]:
        log.info("Retention: removed the stored objects of %s", plural(done["snapshots"], "older run"))
    # These two, and bills, are never per client.
    run_log_days, audit_days = p.default.run_log_days, p.default.audit_days
    steps = (
        (
            "state_months",
            lambda: each(lambda g, w: prune_state(conn, g.state_months, now, whose=w), "state_months"),
            "collection from the daily history",
        ),
        (
            "signin_days",
            lambda: each(lambda g, w: prune_signin_detail(conn, g.signin_days, now=now, whose=w), "signin_days"),
            "sign-in detail row",
        ),
        (
            "findings_days",
            lambda: each(lambda g, w: prune_findings(conn, g.findings_days, now=now, whose=w), "findings_days"),
            "resolved finding",
        ),
        (
            "run_log_days",
            lambda: 0 if run_log_days is None else store.prune_run_logs(conn, run_log_days, now=now),
            "old run log line",
        ),
        ("audit_days", lambda: prune_audit_log(conn, audit_days, now=now), "old activity log entry"),
        (
            "call_months",
            lambda: each(lambda g, w: prune_calls(conn, g.call_months, now=now, whose=w), "call_months"),
            "phone call total",
        ),
        (
            "seat_months",
            lambda: each(lambda g, w: seats.prune_names(conn, g.seat_months, now=now, whose=w), "seat_months"),
            "monthly name list",
        ),
        ("superseded", lambda: prune_superseded(conn), "row only the latest collection keeps"),
        ("bill_months", lambda: bills.prune(conn, p.default.bill_months, now=now), "distributor's bill"),
        (
            "issued_days",
            lambda: each(lambda g, w: prune_issued(conn, g.issued_days, now=now, whose=w), "issued_days"),
            "old issued report",
        ),
    )
    for key, step, noun in steps:
        done[key] = step()
        if done[key]:
            log.info("Retention: removed %s", plural(done[key], noun))
    done |= dict.fromkeys((*HISTORY_STORES, "history_fixed", "history_orphans"), 0)
    try:
        keep = backup_copies.kept_history(conn, cfg)
    except backup_signing.SigningKeyError:  # said on the Backups page. What a restore left out can't be told apart
        log.warning("Retention: left the activity history as it is, since the list of backups can't be read")
        return done
    for key, n in prune_history(conn, p, now, keep=keep).items():
        done[key] = n
        if n:
            log.info("Retention: removed %s from the activity history (%s)", plural(n, "row"), LABELS[key].lower())
    done["history_fixed"] = prune_fixed(conn, now, keep)
    if done["history_fixed"]:
        log.info(
            "Retention: removed %s from the Intune, provisioning and Windows 365 logs",
            plural(done["history_fixed"], "change"),
        )
    done["history_orphans"] = events.sweep(conn, keep)
    if done["history_orphans"]:
        log.info(
            "Retention: removed %s of deleted tenants from the activity history", plural(done["history_orphans"], "row")
        )
    return done
