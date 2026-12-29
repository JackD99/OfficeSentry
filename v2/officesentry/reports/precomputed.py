"""Precomputed cross-tenant rows: each tenant's line on the pages that show one row per tenant.

Working a tenant's row out is the slow part of those pages: a change summary builds every detail
report twice, a check-matrix row evaluates every check, and so on for each tenant on the page. At
200 tenants What changed took about 30 seconds and the Clients home page 5 seconds. So each
tenant's rows are kept in ``summary_cache``, one per kind:

* ``changes:7``, ``changes:30``, ``changes:90``: What changed (``month_changes.across``);
* ``changes-detail:7``, ``:30``, ``:90``: one client's What changed page (``month_changes.report_for``);
* ``checks``: the check matrix (``rollups.check_matrix``);
* ``checks-before``: what each check was a month ago (``our_standard.before``), for clients held to a standard;
* ``evidence``: the insurance evidence rollup (``rollups.evidence_rollup``);
* ``baseline``: Microsoft's security baseline (``baseline_across.build``);
* ``rollup:<report key>``: a detail report's rollup (``rollups.data_rollup``);
* ``review``: the month-end queue's verdict and flags (``month_end.review_facts``), also on Clients;
* ``projects``: recommended projects and quick fixes (``projects.pipeline``), also on Clients;
* ``grade``: the client's A to E grade, its parts and how it moved (``grades.rows``), on Clients and in
  every client header;
* ``upcoming``: what its collections say is coming up (``upcoming.COLLECTED``), on Today, Accounts and Coming up;
* ``microsoft``: what each change Microsoft has dated affects there (``change_plan.py``), on Microsoft's changes;
* ``seats:<month>``: how many people and computers it has to bill for (``seat_records.overview``);
* ``about``: which reports name each person, device, group and site (``about.Index``), for their pages; and
  ``about:marks``, what other clients could have too. They say what every report holds, so a page narrows them to
  what its reader opens before it counts anything;
* ``renewals``: how many of each licence renews soon and how many are in use (``renewals.facts``), never what anybody
  decided to renew;
* ``specific:<report key>``: how many rows each specific report from that report has (``specific/counts.py``, which also
  adds what a report reads from the settings to the fingerprint);
* ``places``: which of its reports have nothing to say, for its menus (``set_aside.py``, which says how old one may be);
* ``lines``: what each report says in one line, for the list on the client's Reports page (``report_lines.py``);
* ``search``: the fingerprint of the tenant's rows in ``search_index`` (``search_index.py``).

The rows of every report are kept beside these, in tables of their own, for "Every row" (``kept_rows.py``).

``peers`` rows share the table but not these rules: the range of a client's others for the month (``benchmark.py``).

The worker builds them after the tenant's collection (``queue``) and once a day (``queue_all``),
as ``precompute`` tasks (``refresh``), and the pages read them. The daily pass, which also follows an
upgrade, first builds every tenant's quick rows (``warm``), so that the home pages don't wait for What
changed to be worked out for every client.

A stored row is used only while its fingerprint matches what the row would be built from now:

* every kind: the code, the day (checks and ages move with time), the tenant's latest finished
  run and what reads by day found since (``day_pictures.py``), licence flags and cloud, licence prices,
  currency, the laptop price and age, and Office Sentry's own app IDs;
* ``changes:<days>`` and ``changes-detail:<days>``: the tenant's latest run finished by the
  start of the period, the data the period is compared with; ``checks-before`` the same, a month ago;
* ``checks``, ``evidence``, ``review``, ``projects`` and ``grade``: the tenant's open findings and which
  of them are accepted risks now; ``projects`` also what the account manager set on each project,
  and ``evidence`` the answers an engineer saved on the client's forms;
* ``grade`` and ``review``: the rules grades are worked out by (``grade_rules.py``);
* ``rollup:files-and-mailboxes``, ``about`` and ``about:marks``: the last read by day that found something new;
* ``rollup:admin-activity``, ``changes``, ``about`` and ``about:marks``: which admin changes somebody has said were
  expected;
* ``rollup:ai-tools``: the AI tools an engineer allowed the client;
* ``lines``: all of those, since it says what every report holds and how the evidence stands, with which findings were
  put off or handed on;
* ``seats:<month>``: the rules for what counts, what was decided by hand, the month before as recorded, and the
  time zone and style its dates are in. Never what was agreed: that's read as it is.

When it doesn't match, the page builds that tenant's row as before and stores it, so nobody ever
sees a figure built from older data than the live page would use. The pages over every client stop building
after a few seconds, say which clients are still being worked out and leave them to the worker (``ready``,
``Allowance``, ``queue_missing``). New and fixed findings and the key figures on What changed are always read live:
they're cheap, and they move as findings sync.
The daily retention pass can remove a period's starting data, so after it removes anything every
row is built again.

Rows are per tenant, never per person: pages read them only for the tenants ``scoped_tenants()``
gives the person (and the group they picked), so a stored row never shows anyone a tenant they
couldn't open.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections.abc import Callable
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from time import monotonic

from .. import (
    ai_tools,
    azure,
    client_portal,
    client_settings,
    day_pictures,
    emergency,
    expected_changes,
    extra_data,
    formatting,
    grade_rules,
    laptops,
    leaving,
    licences,
    our_name,
    phone_numbers,
    tasks,
)
from ..codeversion import code_version as _code_version
from ..db import is_locked, try_write, utcnow
from . import standard_answers

log = logging.getLogger(__name__)

KIND = "precompute"  # the task kind
PRIORITY = tasks.PRIORITY_BACKGROUND - 1  # after approvals and emails, which people wait for
PRIORITY_BIG = PRIORITY - 1  # one takes minutes, and every other client's figures would wait for it
ISO = "%Y-%m-%dT%H:%M:%SZ"
PENDING = "Still being worked out"  # why a client has no figures on a page that ran out of time


def _last_run(conn, tenant_id: int, before: str | None = None) -> list:
    """The tenant's latest finished run (by ``before``, when given): one lookup on idx_runs_finished."""
    cutoff = " AND finished_at <= ?" if before else ""
    row = conn.execute(
        f"SELECT finished_at, id FROM runs WHERE tenant_id = ? AND finished_at IS NOT NULL{cutoff}"
        " ORDER BY finished_at DESC, id DESC LIMIT 1",
        (tenant_id, *((before,) if before else ())),
    ).fetchone()
    return list(row or ())


def _open_findings(conn, tenant_id: int, now: datetime) -> list:
    """The open findings and the accepted risks among them, as ``lifecycle_map`` sees them at ``now``."""
    row = conn.execute(
        "SELECT COUNT(*), MAX(first_seen), MAX(last_seen), MAX(reopened_at), MAX(accepted_at), MAX(accepted_until),"
        " TOTAL(accepted_at IS NOT NULL AND (accepted_until IS NULL OR accepted_until > ?))"
        " FROM findings WHERE tenant_id = ? AND resolved_at IS NULL",
        (now.strftime(ISO), tenant_id),
    ).fetchone()
    return list(row)


# Rows built from the audit log's events, which are read between runs too (auditlog/day.py).
DAY_KINDS = ("rollup:files-and-mailboxes", "about", "about:marks", "lines")
# And with What changed's, those that say which admin changes are still to review, which confirming one alters.
CONFIRMED_KINDS = ("rollup:admin-activity", "about", "about:marks", "lines")


def _saved_answers(conn, tenant_id: int, now: datetime) -> list:
    """The engineer's saved answers to the forms' questions and the standard ones used for the client, which decide
    what the insurance evidence says."""
    rows = conn.execute(
        "SELECT question_key, answer, note != '', set_at FROM evidence_answer_overrides WHERE tenant_id = ?"
        " ORDER BY question_key",
        (tenant_id,),
    )
    return [[list(r) for r in rows], standard_answers.cache_facts(conn, tenant_id, now)]


def _last_found(conn, tenant_id: int) -> str | None:
    """The last read by day that stored something new."""
    row = conn.execute("SELECT found_at FROM audit_feeds WHERE tenant_id = ?", (tenant_id,)).fetchone()
    return row["found_at"] if row else None


# Kinds whose rows depend on the tenant's open findings and accepted risks.
AI_TOOLS = "rollup:ai-tools"
FINDINGS_KINDS = ("checks", "evidence", "review", "projects", "grade", "lines")


def _set_aside_findings(conn, tenant_id: int, now: datetime) -> list:
    """Which open findings are put off or handed to somebody at ``now``: a report's sentence doesn't lead with those."""
    rows = conn.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL"
        " AND (snoozed_until > ? OR handed_to IS NOT NULL) ORDER BY id",
        (tenant_id, now.strftime(ISO)),
    )
    return [r["id"] for r in rows]


MONTH_AGO = "checks-before"
MONTH = timedelta(days=30)  # how far back that is: the period of the monthly review


def _project_statuses(conn, tenant_id: int) -> list:
    """What the account manager set on the tenant's projects, as ``projects.statuses`` reads it."""
    row = conn.execute(
        "SELECT COUNT(*), MAX(updated_at), GROUP_CONCAT(project_key || ':' || status || ':' || IFNULL(note, ''), ';')"
        " FROM (SELECT * FROM project_status WHERE tenant_id = ? ORDER BY project_key)",
        (tenant_id,),
    ).fetchone()
    return list(row)


def _emergency_accounts(conn, tenant_id: int) -> list:
    """What decides whether an admin without MFA is named as the client's most urgent item (``known.py``)."""
    said = sorted(emergency.confirmed(conn, tenant_id))
    return [said, client_portal.for_tenant(conn, tenant_id).shows_report("admins")] if said else []


def _allowed_ai_tools(conn, tenant_id: int) -> list:
    """Which AI tools an engineer allowed the client, and what each could reach then (``ai_tools.py``)."""
    return [[name, said.at] for name, said in ai_tools.allowed(conn, tenant_id).items()]


def _own_settings(conn, tenant_id: int) -> list:
    """The values chosen for the client or its groups for what reports read from the settings."""
    return sorted(client_settings.given(conn, tenant_id, client_settings.REPORT_KEYS).items())


SEATS = "seats:"  # and the month
SPECIFIC = "specific:"  # and the detail report's key


def _seat_inputs(conn, tenant_id: int, month: str) -> list:
    """What a client's seats are counted by, besides its data (``seats.py``, ``seat_records.py``)."""
    rules = conn.execute("SELECT key, value FROM settings WHERE key LIKE 'seats.%' ORDER BY 1").fetchall()
    own = sorted(client_settings.given(conn, tenant_id, client_settings.SEAT_KEYS).items())
    chosen = conn.execute(
        "SELECT line, object_id, counts, set_at FROM seat_choices WHERE tenant_id = ? ORDER BY id", (tenant_id,)
    ).fetchall()
    before = conn.execute(
        "SELECT MAX(id), TOTAL(items IS NOT NULL) FROM seat_months WHERE tenant_id = ? AND month < ?",
        (tenant_id, month),
    ).fetchone()
    shown = formatting.current()
    return [[list(r) for r in rules], own, [list(r) for r in chosen], list(before), shown.zone, shown.style]


def stored_rows(conn, kind: str, tenants, now: datetime | None, rebuild: bool = False):
    """The ``Rows`` a page reads when it shows the present (``now`` is None), else None.

    Rollups and rows of a past moment (``now`` given) are always built live, so a stored row is
    never shown as something it isn't.
    """
    return Rows(conn, kind, tenants, now or datetime.now(UTC), rebuild) if now is None else None


ROWS_WAIT = 3  # the seconds a page over every client may spend building rows the worker hasn't yet


class Allowance:
    """How long one page may spend building rows the worker hasn't yet, in seconds. After an update every client's is
    out of date, and building hundreds takes far longer than anyone waits. Only the building counts, so each visit
    gets some further even where reading the stored rows takes a while. With ``conn``, a very large client is always
    left to the worker: one alone can take a minute on a busy night, and nobody else's page is quicker for it."""

    def __init__(self, seconds: float, conn=None):
        self.left, self.conn = seconds, conn
        self.late: list[int] = []  # the clients it didn't get to: the caller queues them for the worker

    def build(self, tenant, make: Callable[[], dict]) -> dict | None:
        """What ``make`` builds for ``tenant``, or None when the time has gone."""
        if self.left <= 0 or (self.conn is not None and _is_big(self.conn, tenant["id"])):
            self.late.append(tenant["id"])
            return None
        started = monotonic()
        try:
            return make()
        finally:
            self.left -= monotonic() - started


def ready(conn, tenants, kinds: tuple[str, ...], wait: float, ask: bool = True) -> tuple[list, list]:
    """``tenants`` in two lists: those whose rows of every one of ``kinds`` are current, and those left for the
    worker, which is asked for them. It builds what's missing for ``wait`` seconds, a whole client at a time, so a
    page that needs several kinds has some clients to show and not half of each. Without ``ask`` the worker isn't
    asked: for a page that can do without them."""
    behind: dict[int, list[str]] = {}
    now, facts = datetime.now(UTC), _shared.get()
    facts = {} if facts is None else facts
    for kind in kinds:
        stored = Rows(conn, kind, tenants, now, facts=facts)
        for t in tenants:
            if not stored.current(t):
                behind.setdefault(t["id"], []).append(kind)
    allowance = Allowance(wait, conn if ask and len(tenants) > 1 else None)
    for t in tenants:
        if t["id"] in behind:
            allowance.build(t, lambda t=t: [_build(conn, t, kind) for kind in behind[t["id"]]])
    late = set(allowance.late)
    if ask:
        queue_missing(conn, allowance.late)
    return [t for t in tenants if t["id"] not in late], [t for t in tenants if t["id"] in late]


def _build(conn, tenant, kind: str) -> None:
    """Build and store one tenant's row of a kind the pages over every client read."""
    from .. import change_plan, grades, month_end, projects, upcoming
    from . import our_standard, rollups  # they import this module

    make = {
        "checks": rollups.check_matrix,
        MONTH_AGO: our_standard.before,
        "projects": projects.pipeline,
        "review": month_end.review_facts,  # and the monthly review's rollup row with it
        "upcoming": upcoming.collect,
        "microsoft": change_plan.found,
        "grade": grades.rows,
    }
    make[kind](conn, [tenant])


# What the ``Rows`` of one page have read about each client. A page over every client looks at several kinds of row, and
# its menu at more. The portal sets it while it answers a GET: a row is only ever stored as older than it is.
_shared: ContextVar[dict | None] = ContextVar("facts", default=None)


def share_facts(on: bool) -> None:
    """Have the ``Rows`` made from here on read each client's last run and findings once between them, or stop."""
    _shared.set({} if on else None)


class Rows:
    """One kind's stored rows for a list of tenants, read in one query.

    ``fingerprint(tenant, since)`` is what the tenant's row would be built from now; ``get`` returns
    the stored data only when it was built from the same, and ``save`` stores a row just built.
    ``rebuild`` ignores what's stored (the daily refresh after retention removed something). ``facts`` is shared
    by the ``Rows`` of several kinds looked at together, so each reads a tenant's last run and findings once.
    """

    def __init__(self, conn, kind: str, tenants, now: datetime, rebuild: bool = False, facts: dict | None = None):
        self.conn, self.kind, self.now = conn, kind, now
        self.facts = _shared.get() if facts is None else facts
        self.like = f"rollup:{kind.removeprefix(SPECIFIC)}" if kind.startswith(SPECIFIC) else kind  # reads the same
        self.busy = False  # a write waited its turn and didn't get it
        prices = licences.price_fingerprint(conn)
        apps = conn.execute("SELECT GROUP_CONCAT(client_id) FROM app_connections").fetchone()[0]
        # What reports read from the settings: the currency, Office Sentry's own test app, the laptop price and age, and
        # whether phone numbers show in full.
        settings = conn.execute(
            "SELECT key, value FROM settings WHERE key IN ('currency', 'live_test_client_id', ?, ?, ?) ORDER BY key",
            (*laptops.SETTINGS, phone_numbers.FULL_KEY),
        ).fetchall()
        self.shared = [_code_version(), now.date().isoformat(), prices, apps, [list(r) for r in settings]]
        self.ours = our_name.ours(conn) if kind == "upcoming" else ""  # what its accepted risks say
        ids = [t["id"] for t in tenants]
        self.stored: dict[int, tuple[str, str]] = {}
        if ids and not rebuild:
            rows = conn.execute(
                f"SELECT tenant_id, fingerprint, data FROM summary_cache WHERE kind = ?"
                f" AND tenant_id IN ({','.join('?' * len(ids))})",
                (kind, *ids),
            )
            self.stored = {r["tenant_id"]: (r["fingerprint"], r["data"]) for r in rows}

    def _fact(self, tenant, read: Callable, *args):
        if self.facts is None:
            return read(self.conn, tenant["id"], *args)
        key = (read, tenant["id"])
        if key not in self.facts:
            self.facts[key] = read(self.conn, tenant["id"], *args)
        return self.facts[key]

    def fingerprint(self, tenant, since: datetime | None = None) -> str:
        if self.facts is None or since is not None or not self.kind.startswith(SPECIFIC):
            return self._fingerprint(tenant, since)
        # What a detail report's counts are made from is the same for nearly all of them, and the library asks about
        # hundreds of reports at every client: each answer is worked out once.
        kinds = (self.like in DAY_KINDS, self.like in CONFIRMED_KINDS, self.like == AI_TOOLS)
        key = ("counts", tenant["id"], *kinds)
        if key not in self.facts:
            self.facts[key] = self._fingerprint(tenant)
        return self.facts[key]

    def _fingerprint(self, tenant, since: datetime | None = None) -> str:
        parts = [*self.shared, tenant["capabilities"], tenant["cloud"], self._fact(tenant, _last_run)]
        parts.append([licences.own_margin(tenant), self._fact(tenant, licences.groups_margin)])
        parts.append(self._fact(tenant, _own_settings))
        parts.append(self._fact(tenant, day_pictures.stamp))
        parts.append(self._fact(tenant, extra_data.stamp))
        if since is not None:
            parts.append(_last_run(self.conn, tenant["id"], since.strftime(ISO)))
        if self.kind == MONTH_AGO:
            parts.append(_last_run(self.conn, tenant["id"], (self.now - MONTH).strftime(ISO)))
        if self.like in DAY_KINDS:
            parts.append(_last_found(self.conn, tenant["id"]))
        if self.like in CONFIRMED_KINDS or self.kind.startswith("changes"):
            parts.append(self._fact(tenant, expected_changes.stamp))
        if self.kind in FINDINGS_KINDS:
            parts.append(self._fact(tenant, _open_findings, self.now))
        if self.kind in ("grade", "review"):
            parts.append(grade_rules.since(self.conn))
        if self.kind in ("evidence", "lines"):
            parts.append(_saved_answers(self.conn, tenant["id"], self.now))
        if self.kind in ("upcoming", "microsoft"):  # what's switched off in Azure goes with Azure
            parts.append(azure.shown(self.conn, tenant))
        if self.kind == "upcoming":
            parts += [self._fact(tenant, leaving.stamp), self.ours]
        if self.kind == "projects":
            parts.append(_project_statuses(self.conn, tenant["id"]))
        if self.kind == "review":
            parts.append(_emergency_accounts(self.conn, tenant["id"]))
        if self.kind == "lines":
            parts.append(_set_aside_findings(self.conn, tenant["id"], self.now))
        if self.like in (AI_TOOLS, "lines"):
            parts.append(_allowed_ai_tools(self.conn, tenant["id"]))
        if self.kind.startswith(SEATS):
            parts.append(_seat_inputs(self.conn, tenant["id"], self.kind.removeprefix(SEATS)))
        return json.dumps(parts)

    def get(self, tenant, fingerprint: str):
        hit = self.stored.get(tenant["id"])
        return json.loads(hit[1]) if hit and hit[0] == fingerprint else None

    def current(self, tenant) -> bool:
        hit = self.stored.get(tenant["id"])
        return hit is not None and hit[0] == self.fingerprint(tenant)

    def save(self, tenant, fingerprint: str, data) -> None:
        """Store a row just built. A busy database only costs the next page view a rebuild, and while it's
        ``busy`` a row hardly waits for it: a page may have hundreds to store."""
        sql = (
            "INSERT INTO summary_cache (tenant_id, kind, fingerprint, data, built_at) VALUES (?, ?, ?, ?, ?)"
            " ON CONFLICT(tenant_id, kind) DO UPDATE SET fingerprint = excluded.fingerprint,"
            " data = excluded.data, built_at = excluded.built_at"
        )
        args = (tenant["id"], self.kind, fingerprint, json.dumps(data), utcnow())
        try:
            if self.busy:
                try_write(self.conn, sql, args)
            else:
                self.conn.execute(sql, args)
        except sqlite3.OperationalError as exc:
            self.busy = is_locked(exc)
            log.warning("Couldn't store the %s row for tenant %s", self.kind, tenant["id"], exc_info=True)


# -- Worker ------------------------------------------------------------------------------------


def refresh(conn, tenant, rebuild: bool = False, quick: bool = False) -> None:
    """Build the tenant's rows that are out of date (every row with ``rebuild``), and its search index.
    ``quick`` leaves out What changed, the reports' rollups and their kept rows: they need every detail report built,
    which takes several times as long as all the others together."""
    from .. import (
        change_plan,
        grades,
        jobs,
        month_end,
        projects,
        renewals,
        search_index,
        seat_records,
        standards,
        upcoming,
    )
    from ..snapshot import TenantSnapshot
    from . import (
        about,
        baseline_across,
        data_reports,
        kept_rows,
        month_changes,
        monthly_review,
        our_standard,
        report_lines,
        rollups,
        set_aside,
    )  # they import this module
    from .registry import DECLARED, SOURCES
    from .specific import counts

    # One read of each collector's data as it stands, and each report built from it once: the three periods of
    # What changed compare with the same present, and every report's rollup reads the same reports.
    current = month_changes.Current(TenantSnapshot(conn, tenant))

    # Who and what every report names, read from the same reports.
    names = None
    if not quick and about.wanted(conn, tenant, datetime.now(UTC), rebuild):
        names = about.Index(current.snap, datetime.now(UTC))

    def built_report(key: str) -> data_reports.DataReport:
        if key not in current.reports:
            current.reports[key] = data_reports.build(
                conn, tenant, key, datetime.now(UTC), snap=current.snap, opens=data_reports.everything
            )
        return current.reports[key]

    def read_names(key: str) -> None:
        if names is not None:
            names.add(built_report(key))

    def keep_rows(key: str) -> None:
        kept_rows.refresh(conn, tenant, key, current.snap, lambda: built_report(key), rebuild)
        counts.refresh(conn, tenant, key, lambda: built_report(key), rebuild)

    said = None if quick else report_lines.Making(conn, tenant, current.snap, rebuild)

    def say(key: str) -> None:
        """Last of all for a report: making its sentence marks its rows."""
        try:
            made = key in said.lines or key == report_lines.EVIDENCE
            said.add(key, None if made else built_report(key))
        except Exception:  # a sentence that can't be made mustn't take the client's other rows with it
            log.exception("The line of report %s failed for tenant %s", key, tenant["id"])

    judged: dict[str, str] = {}  # where each report belongs in the client's menus

    def rollup(key: str) -> str:
        """Build and store one report's row. Returns why the report can't be built, or ""."""
        built = rollups.data_rollup(
            conn,
            [tenant],
            key,
            rebuild=rebuild,
            snap=current.snap,
            reports=current.reports,
            opens=lambda _tenant_id: data_reports.everything,
        )
        judged[key] = built.rows[0].place
        return built.rows[0].note

    # What changed compares nothing in these (a year of admin changes, a month of file activity), and they're the
    # largest reports there are: each is built once and let go, and only whether it could be built is kept.
    logs = () if quick else [key for key in data_reports.REPORTS if not DECLARED[key].compared]
    for key in logs:
        title, description, *_ = data_reports.REPORTS[key]
        read_names(key)
        keep_rows(key)
        why = rollup(key)
        say(key)
        current.reports[key] = data_reports.DataReport(
            key, title, description, dict(tenant), datetime.now(UTC), unavailable=why
        )
    current.snap.memo.clear()  # the past runs they read
    for days in () if quick else month_changes.PERIODS:
        month_changes.across(conn, [tenant], days, rebuild=rebuild, current=current)
    rollups.check_matrix(conn, [tenant], rebuild=rebuild)
    if standards.of_clients(conn, [tenant["id"]]):
        our_standard.before(conn, [tenant], rebuild=rebuild)
    rollups.evidence_rollup(conn, [tenant], rebuild=rebuild)
    baseline_across.build(conn, [tenant], rebuild=rebuild)
    monthly_review.rollup_row(conn, tenant, cached=True)  # which stores the queue's facts too, when it builds one
    month_end.review_facts(conn, [tenant], rebuild=rebuild)
    projects.pipeline(conn, [tenant], rebuild=rebuild)
    grades.rows(conn, [tenant], rebuild=rebuild)
    jobs.join(conn, tenant, upcoming.collect(conn, [tenant], rebuild=rebuild, snap=current.snap).items)
    change_plan.found(conn, [tenant], rebuild=rebuild, snap=current.snap)
    seat_records.refresh(conn, tenant, rebuild=rebuild)
    renewals.read(conn, [tenant], rebuild=rebuild)
    for key in () if quick else data_reports.REPORTS:
        if key not in logs:
            read_names(key)
            rollup(key)
            keep_rows(key)
            say(key)
            current.reports.pop(key, None)  # nothing else reads it
    for key, made in () if quick else SOURCES.items():  # what only the report library reads
        if made.shown is None or made.shown(conn, tenant):
            keep_rows(key)
            current.reports.pop(key, None)
    if not quick:
        set_aside.keep(conn, tenant, judged, current.snap.runs)
        say(report_lines.EVIDENCE)
        said.keep()
    if names is not None:
        about.keep(conn, tenant, names)
    search_index.refresh(conn, tenant, snap=current.snap, rebuild=rebuild)


def warm(conn, tenants) -> None:
    """Build the ``quick`` rows that are out of date for all of ``tenants``, before the tasks that build the slow
    ones a tenant at a time."""
    for tenant in tenants:
        try:
            refresh(conn, tenant, quick=True)
        except Exception:  # its own task tries again, and the pages build what's missing
            log.exception("Building the precomputed rows of tenant %s failed", tenant["id"])


def _is_big(conn, tenant_id: int) -> bool:
    from . import month_changes  # it imports this module

    return month_changes.is_big(conn, tenant_id)


def queue(conn, tenant_id: int, rebuild: bool = False) -> int:
    """Queue a refresh of one tenant's rows (once: a refresh already queued is reused, and made a rebuild if
    this one is). A rebuild asked for while the tenant's refresh is already running is queued behind it under
    its own key, since the running one read its payload when it started and would finish without rebuilding. Every
    one that's running is told as well (``_refresh_task``): it may end last, and would store rows built from what it
    read before, such as data deleted since. A very large client goes after the others."""
    key = f"{KIND}:{tenant_id}"
    if rebuild:
        conn.execute(
            "UPDATE tasks SET payload = ? WHERE kind = ? AND tenant_id = ? AND status = 'running'",
            (json.dumps({"rebuild": True, "asked": uuid.uuid4().hex}), KIND, tenant_id),
        )
    if rebuild and (running := tasks.pending(conn, key)) and running["status"] == "running":
        key = f"{key}:again"
    task_id = tasks.enqueue(
        conn,
        KIND,
        key=key,
        tenant_id=tenant_id,
        priority=PRIORITY_BIG if _is_big(conn, tenant_id) else PRIORITY,
        payload={"rebuild": True} if rebuild else None,
    )
    if rebuild:
        conn.execute(
            "UPDATE tasks SET payload = ? WHERE id = ? AND status = 'queued'", (json.dumps({"rebuild": True}), task_id)
        )
    return task_id


def queue_missing(conn, tenant_ids: list[int]) -> None:
    """Ask the worker for the rows a page left out, unless the client is being read just now: each data source that
    finishes puts its rows out of date, and the worker works them out once the last one has. A busy database only
    means the next page view asks."""
    try:
        reading = {r["tenant_id"] for r in conn.execute("SELECT tenant_id FROM runs WHERE status = 'running'")}
        for tenant_id in tenant_ids:
            if tenant_id not in reading:
                queue(conn, tenant_id)
    except sqlite3.OperationalError:
        log.warning("Couldn't queue the rows a page left out", exc_info=True)


def queue_all(conn, rebuild: bool = False) -> int:
    """Queue a refresh for every tenant that isn't archived (archived tenants are on no list), and drop kept rows too
    old to show, which are mostly those tenants'."""
    from . import kept_rows  # it imports this module

    kept_rows.forget_old(conn)
    ids = [r["id"] for r in conn.execute("SELECT id FROM tenants WHERE archived_at IS NULL ORDER BY id")]
    for tenant_id in ids:
        queue(conn, tenant_id, rebuild)
    return len(ids)


# One client at a time: two at once take as long as one after the other, since both are work for the same Python
# process, and hold twice the memory. A client of 6,000 accounts takes over 1 GB, and its collection and the daily pass
# can each ask for it.
@tasks.handler(KIND, one_at_a_time=True)
def _refresh_task(ctx: tasks.TaskContext) -> None:
    tenant = ctx.tenant
    if tenant is None or tenant["archived_at"] is not None:
        return
    payload = ctx.payload
    refresh(ctx.conn, tenant, rebuild=bool(payload.get("rebuild")))
    while (asked := _payload(ctx)) != payload:  # a rebuild was asked for meanwhile: what this one read may be gone
        payload = asked
        refresh(ctx.conn, tenant, rebuild=True)


def _payload(ctx: tasks.TaskContext) -> dict:
    row = ctx.conn.execute("SELECT payload FROM tasks WHERE id = ?", (ctx.id,)).fetchone()
    return json.loads(row["payload"]) if row else ctx.payload
