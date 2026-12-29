"""Month-over-month change report: what changed in a tenant between two dates.

It has four parts:

* **Key figures**: tracked metrics then and now.
* **Findings**: new and fixed findings from the findings history.
* **Key changes**: the curated feeds in ``changes.all_changes`` (admins,
  Conditional Access, accounts, MFA, forwarding, apps, devices, groups).
* **Changes by report**: every detail report in ``data_reports.REPORTS`` is
  built twice, from the data held at the start of the period and from the
  latest data, and its tables are compared row by row. New reports are
  compared automatically. A table opts out with ``Section(compare=False)``
  (event logs, time series), and columns that only move with time
  (``Last ...``, ``... (UTC)``, ``30-day change``) are ignored.

``across`` is one summary line per tenant for What changed across tenants; the
worker stores each tenant's line (``precomputed``) so the page doesn't build
every tenant's report. Nothing here calls Microsoft.
"""

from __future__ import annotations

import json
import logging
import re
import zlib
from base64 import b64decode, b64encode
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import cached_property
from time import monotonic

from .. import usage
from ..changes import Change, all_changes
from ..checks import PROBLEM_NAMES
from ..checks.apps import app_risks
from ..collectors import REGISTRY
from ..findings import CLOSED, ENDED, IS_NEWS, OPENED, count_resolved, resolved_since, said_fixed
from ..snapshot import TenantSnapshot
from ..text import listed, plural, verb
from . import data_reports, said_once
from .precomputed import Rows, queue_missing
from .registry import DECLARED, main_of
from .rollups import to_review
from .tables import Table

PERIODS = (7, 30, 90)  # days the report can look back
DEFAULT_DAYS = 30
ISO = "%Y-%m-%dT%H:%M:%SZ"
SEV_RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3, "info": 4}
NO_START = "No data from the start of the period to compare with."

APPS = "apps.third_party"  # counted from every app collected, so only for one client at a time
# Tracked numbers shown as "then → now". (metric key, label, unit, which direction is good)
FIGURES = (
    ("secure_score.pct", "Secure Score", "%", "up"),
    ("mfa.registered_pct", "Users with MFA", "%", "up"),
    ("admins.privileged_principals", "Privileged accounts", "", "down"),
    ("admins.global_admins", "Global admins", "", "down"),
    ("users.licensed", "Licensed users", "", None),
    ("licences.unassigned_paid", "Unassigned paid licences", "", "down"),
    (APPS, "Third-party apps", "", None),
    ("mailboxes.forwarding", "Mailboxes that send on all their mail", "", "down"),
    ("ca.policies_enabled", "Conditional Access policies switched on, licensed or not", "", None),
    ("devices.noncompliant", "Non-compliant devices", "", "down"),
    ("groups.ownerless", "Groups without an owner", "", "down"),
)

# The report each key change (by its area) and key figure comes from. What changed only shows someone the
# parts whose report they open on that client (``only``, ``narrowed``); a part named nowhere here is left out,
# so a new feed or figure names its report too (test_report_areas_everywhere.py checks).
CHANGE_REPORTS = {
    "Admins": "admins",
    "Conditional Access": "conditional-access",
    "Accounts": "all-users",
    "MFA": "mfa",
    "Licences": "licences",
    "Mail": "mailboxes",
    "Apps": "apps",
    "Devices": "devices",
    "Teams and groups": "groups",
    "Admin activity": "admin-activity",
}
FIGURE_REPORTS = {
    "secure_score.pct": "secure-score",
    "mfa.registered_pct": "mfa",
    "admins.privileged_principals": "admins",
    "admins.global_admins": "admins",
    "users.licensed": "licences",
    "licences.unassigned_paid": "licences",
    "apps.third_party": "apps",
    "mailboxes.forwarding": "mailboxes",
    "ca.policies_enabled": "conditional-access",
    "devices.noncompliant": "devices",
    "groups.ownerless": "groups",
}
FINDINGS = "findings"  # what ``opens`` is asked for new and fixed findings: the Findings tab's key


@dataclass
class Figure:
    key: str
    label: str
    unit: str
    better: str | None
    before: float | None
    after: float | None

    @property
    def delta(self) -> float | None:
        if self.before is None or self.after is None:
            return None
        return round(self.after - self.before, 1)

    @property
    def trend(self) -> str:
        d = self.delta
        if not d or self.better is None:
            return "flat"
        return "better" if (d > 0) == (self.better == "up") else "worse"


@dataclass
class RowChange:
    kind: str  # added | removed | changed
    row: list
    diffs: list[tuple[str, object, object]] = field(default_factory=list)  # (column, before, after)
    columns: list[str] = field(default_factory=list)  # the table's columns, to describe added and removed rows

    @property
    def subject(self) -> str:
        return str(self.row[0]) if self.row else ""

    @property
    def detail(self) -> str:
        if self.kind != "changed":
            return "; ".join(
                f"{c}: {v}" for c, v in zip(self.columns[1:], self.row[1:], strict=False) if v not in ("", None)
            )
        return "; ".join(f"{c}: {_text(a)} → {_text(b)}" for c, a, b in self.diffs)


@dataclass
class KeptChange:
    """A ``RowChange`` as the pages and downloads show it, read back from the stored report (``report_for``)."""

    kind: str
    subject: str
    detail: str


@dataclass
class SectionChanges:
    title: str
    columns: list[str]
    changes: list[RowChange | KeptChange] = field(default_factory=list)


@dataclass
class ReportChanges:
    key: str
    title: str
    sections: list[SectionChanges] = field(default_factory=list)
    note: str = ""  # why it couldn't be compared
    review: tuple[int, int] | None = None  # how many it had to review then and has now, when both were built

    @property
    def count(self) -> int:
        return sum(len(s.changes) for s in self.sections)


@dataclass
class TenantChanges:
    tenant: dict
    since: datetime
    until: datetime
    figures: list[Figure]
    new_findings: list
    fixed_findings: list
    key_changes: list[Change]
    reports: list[ReportChanges]
    baseline: str | None  # when the oldest data used as the starting point was collected
    notes: list[str] = field(default_factory=list)
    chosen_end: bool = False  # ``until`` is the end of a day asked for, not the latest data
    findings_shown: bool = True  # False when the person can't open findings on this client (``only``)
    score_shown: bool = True  # and when they can't open the Secure Score trend, whose figure the tiles lead with
    collected: str | None = None  # when the newest data compared was collected
    # The new findings about things that weren't there at the start (``said_once.on_new_things``), for the team's own
    # pages and downloads, which then say how each was fixed too. None on the client's.
    on_new: frozenset[int] | None = None

    @property
    def report_changes(self) -> int:
        return sum(r.count for r in self.reports)

    @property
    def total(self) -> int:
        return len(self.key_changes) + self.report_changes

    @property
    def has_baseline(self) -> bool:
        return self.baseline is not None


def _text(value) -> str:
    return "blank" if value in ("", None) else str(value)


# Columns that count days from now: an account inactive for 170 days then is 200 days now, with nothing changed.
DAY_COUNT_COLUMNS = frozenset({"Days", "Days waiting", "Days left", "Ends within"})
# Day counts inside text cells (the problems with devices, mobile devices and distribution lists), compared
# without the number.
DAY_COUNT_TEXT = re.compile(r"((?:No check-in|Not synced) for |No mail in )\d+( days?)")
# Buckets worked out from a date and the clock ("6 to 12 months", "30 to 90 days ago"), by the date's column:
# they count as changed only when that date did, not when time alone moved them on.
CLOCK_BUCKETS = {"Inactive for": "Last sign-in", "Activity": "Last sign-in"}


def _volatile(column: str) -> bool:
    """Columns that change with the passing of time rather than with the tenant."""
    return (
        column.startswith("Last ")
        or column.endswith("(UTC)")
        or "change" in column.lower()
        or column in DAY_COUNT_COLUMNS
    )


def _same(value) -> str:
    """A cell as compared: text, with day counts that only move with the clock taken out, and for one that says it
    was read too long ago, what it said then. A list is compared whatever order it's in: Microsoft gives the same
    methods or members in another order from one night to the next."""
    if isinstance(value, data_reports.Many):
        text = ", ".join(sorted(value.parts))
    else:
        text = value.was if isinstance(value, data_reports.Lapsed) else str(value)
    return DAY_COUNT_TEXT.sub(r"\1N\2", text) if "No" in text else text  # every pattern has it; few cells do


def _key(row: list, width: int) -> tuple:
    return tuple(", ".join(sorted(v.parts)) if isinstance(v, data_reports.Many) else str(v) for v in row[:width])


def _key_width(old_rows: list, new_rows: list) -> tuple[int, set]:
    """How many leading columns match rows then and now (the first, or the first two when that leaves fewer
    rows sharing a key), and the keys more than one row has on either side."""
    best = None
    for width in (1, 2):
        counts = [Counter(_key(r, width) for r in rows) for rows in (old_rows, new_rows)]
        shared = {k for c in counts for k, n in c.items() if n > 1}
        loose = sum(c[k] for c in counts for k in shared)
        if best is None or loose < best[2]:
            best = (width, shared, loose)
    return best[0], best[1]


def _ids(section: data_reports.Section | None) -> list | None:
    """Each row's id (``Section.keys``), or None when the table hasn't one of its own for every row."""
    if section is None:
        return []
    ids = section.keys
    return ids if len(ids) == len(section.rows) == len(set(ids)) else None


def compare_sections(old: data_reports.Section | None, new: data_reports.Section | None) -> SectionChanges | None:
    """Row-level differences between one table then and now.

    Rows are matched on Microsoft's id when the table keeps one for each
    (``Section.keys``), so one that's renamed is still the same row. Else on
    their first column, or the first two when the first isn't unique. Rows whose
    key isn't unique then or now fall back to whole rows, which only produces
    added and removed rows; the rest of the table is still matched on its key.
    """
    ref = new or old
    if ref is None or not ref.compare:
        return None
    columns = ref.columns
    unread = {*(old.unread if old else ()), *(new.unread if new else ())}
    # Read on one day only: what those columns say, and which rows are listed because of it, can't be compared.
    half_read = old is not None and new is not None and old.unread != new.unread
    skip = {*ref.drifts, *(unread if half_read else ())}
    keep = [i for i, c in enumerate(columns) if not _volatile(c) and c not in skip]
    dated = {i: columns.index(CLOCK_BUCKETS[c]) for i, c in enumerate(columns) if CLOCK_BUCKETS.get(c) in columns}

    def cell(row, i):
        return row[i] if i < len(row) else ""

    def stable(row):
        # A whole row can't show whether a bucket's date moved, so buckets are left out.
        return tuple(_same(row[i]) for i in keep if i < len(row) and i not in dated)

    old_rows, new_rows = (old.rows if old else []), (new.rows if new else [])
    out = SectionChanges(ref.title, columns)
    old_ids, new_ids = _ids(old), _ids(new)
    if old_ids is not None and new_ids is not None:
        width, shared = 0, set()
        before, after = dict(zip(old_ids, old_rows, strict=True)), dict(zip(new_ids, new_rows, strict=True))
    else:
        width, shared = _key_width(old_rows, new_rows)
        before = {k: r for r in old_rows if (k := _key(r, width)) not in shared}
        after = {k: r for r in new_rows if (k := _key(r, width)) not in shared}
    for key, row in after.items():
        if key not in before:
            out.changes.append(RowChange("added", row))
            continue
        was = before[key]
        diffs = [
            (columns[i], cell(was, i), cell(row, i))
            for i in keep
            if _same(cell(was, i)) != _same(cell(row, i))
            and (i not in dated or str(cell(was, dated[i])) != str(cell(row, dated[i])))
        ]
        if diffs:
            out.changes.append(RowChange("changed", row, diffs))
    # Rows whose key another row shares: compared whole (ignoring volatile columns), as multisets.
    old_loose = [r for r in old_rows if _key(r, width) in shared]
    new_loose = [r for r in new_rows if _key(r, width) in shared]
    for kind, rows, others in (("added", new_loose, old_loose), ("removed", old_loose, new_loose)):
        left = Counter(stable(r) for r in others)
        for row in rows:
            if left[s := stable(row)] > 0:
                left[s] -= 1
            else:
                out.changes.append(RowChange(kind, row))
    out.changes += [RowChange("removed", row) for key, row in before.items() if key not in after]
    if half_read:
        out.changes = [c for c in out.changes if c.kind == "changed"]
    for change in out.changes:
        change.columns = columns
    return out


def _parts_note(then: dict[str, str], now: dict[str, str]) -> str:
    """Why a report that read different parts then and now isn't compared."""
    if then.get(usage.NAMES) != now.get(usage.NAMES):
        return (
            "Microsoft hid names in its usage reports at the start of the period and doesn't now, so who's who can't "
            "be matched."
            if now.get(usage.NAMES) == "shown"
            else "Microsoft hides names in its usage reports now and didn't at the start of the period, so who's who "
            "can't be matched."
        )
    if "waiting" in now.values():
        return (
            "Parts of it are waiting for the client to approve a new permission, so they can't be compared with "
            "the start of the period."
        )
    if "failed" in now.values():
        return "Parts of it couldn't be read at the end of the period, so they can't be compared."
    if "waiting" in then.values():
        return (
            "The client approved the permission it needs during the period, so there's nothing from the start of "
            "the period to compare with."
        )
    return "Parts of it couldn't be read at the start of the period, so there's nothing to compare them with."


def _no_start(conn, key: str, old_snap: TenantSnapshot, new_snap: TenantSnapshot) -> str:
    """Why there's nothing from the start of the period to compare a report with, from what was collected, or ""."""
    collectors = data_reports.REPORTS[key][2]
    then = [old_snap.runs.get(c) for c in collectors]
    if not any(then):
        return NO_START
    missing = [REGISTRY[c].title for c, run in zip(collectors, then, strict=True) if new_snap.runs.get(c) and not run]
    if missing:  # compared with nothing, everything it adds to the report would look new
        return (
            f"{' and '.join(missing)} hadn't been collected by the start of the period, so there's nothing to "
            "compare with."
        )
    gone = [
        REGISTRY[c].title
        for c, r in zip(collectors, then, strict=True)
        if r and data_reports.detail_removed(conn, c, r)
    ]
    if gone:  # an empty sign-in log then would show every sign-in now as new
        return (
            f"{' and '.join(gone)} from the start of the period {verb(len(gone), 'is', 'are')} no longer held: "
            f"the retention policy keeps {'it' if len(gone) == 1 else 'them'} for less time than the daily history."
        )
    return ""


def _same_runs(key: str, old_snap: TenantSnapshot, new_snap: TenantSnapshot) -> bool:
    """Whether nothing a report is made from was collected since, by night or by day, so nothing in it can have
    changed."""
    sources = data_reports.REPORTS[key][2]
    if any(c in new_snap.pictures for c in sources):
        return False
    ids = [[r["id"] if (r := snap.runs.get(c)) else None for c in sources] for snap in (old_snap, new_snap)]
    return ids[0] == ids[1]


def _not_alike(old: data_reports.DataReport, new: data_reports.DataReport) -> str:
    """Why a report as it was built for two days can't be compared, or ""."""
    if old.unavailable or new.unavailable:
        # Why it can't be built now still holds; why it couldn't be then (waiting for a permission the client
        # has since approved, say) doesn't.
        return new.unavailable or NO_START
    if old.parts != new.parts:  # a part read on one day only would show all it holds as added or removed
        return _parts_note(old.parts, new.parts)
    return ""


def then(
    conn, tenant, new: data_reports.DataReport, since: datetime, new_snap: TenantSnapshot
) -> tuple[data_reports.DataReport | None, str]:
    """A report as it stood at ``since``, to compare ``new`` with, or None and why it can't be. What Microsoft didn't
    answer for at the last collection would look gone, so then it isn't compared at all."""
    sources = data_reports.REPORTS[new.key][2]
    full = new_snap.read_in_full()
    if full is not None and any(
        (new_snap.runs.get(c) or {"id": None})["id"] != (full.runs.get(c) or {"id": None})["id"] for c in sources
    ):
        return None, "Some of it couldn't be read at the last collection."
    old_snap = TenantSnapshot(conn, tenant, as_of=since, whole=True)
    old_snap.memo, old_snap.beside = new_snap.memo, new_snap  # both read the same history
    if note := _no_start(conn, new.key, old_snap, new_snap):
        return None, note
    if _same_runs(new.key, old_snap, new_snap):
        return new, ""
    old = data_reports.build(conn, tenant, new.key, as_of=since, snap=old_snap, opens=data_reports.everything)
    note = _not_alike(old, new)
    return (None, note) if note else (old, "")


def compare_report(
    conn,
    tenant,
    key: str,
    since: datetime,
    now: datetime,
    old_snap: TenantSnapshot,
    new_snap: TenantSnapshot,
    built: dict | None = None,
) -> ReportChanges:
    """``built`` holds reports already built from ``new_snap`` by key, and gets the ones built here. Both sides are
    the whole report, whoever reads the comparison: a report that draws on others leaves its tables out of it
    (``Section.compare``), since What changed shows each of those reports to whoever can open it."""
    result = ReportChanges(key, data_reports.REPORTS[key][0])
    if any(old_snap.runs.get(c) for c in data_reports.REPORTS[key][2]) and _same_runs(key, old_snap, new_snap):
        return result
    if note := _no_start(conn, key, old_snap, new_snap):
        result.note = note
        return result
    new = built.get(key) if built is not None else None
    if new is None:
        new = data_reports.build(conn, tenant, key, now=now, snap=new_snap, opens=data_reports.everything)
        if built is not None:
            built[key] = new
    if not DECLARED[key].compared:  # nothing in it is, so how it stood then would only be built to be thrown away
        result.note = new.unavailable or ""
        return result
    old = data_reports.build(conn, tenant, key, as_of=since, snap=old_snap, opens=data_reports.everything)
    if note := _not_alike(old, new):
        result.note = note
        return result
    result.review = len(to_review(old)), len(to_review(new))
    old_by_title = {s.title: s for s in old.sections}
    new_by_title = {s.title: s for s in new.sections}
    for title in list(dict.fromkeys([*new_by_title, *old_by_title])):
        diff = compare_sections(old_by_title.get(title), new_by_title.get(title))
        if diff and diff.changes:
            result.sections.append(diff)
    return result


def _third_party_apps(snap: TenantSnapshot) -> int | None:
    """Third-party apps with access, as the Apps report counts them (not Office Sentry's own, nor one that holds
    nothing), from what was collected: the stored metric counts those too."""
    risks = app_risks(snap)
    return None if risks is None else len(risks)


def _figures(conn, tenant_id: int, since: str, until: str | None = None, apps: bool = True) -> list[Figure]:
    """The key figures then and now. Without ``apps``, the one read from every app collected is left out."""
    tenant = conn.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()
    if tenant is None:
        return []
    until_at = datetime.fromisoformat(until.replace("Z", "+00:00")) if until else None
    since_at = datetime.fromisoformat(since.replace("Z", "+00:00"))
    now_snap = TenantSnapshot(conn, tenant, as_of=until_at, whole=True)
    then_snap = TenantSnapshot(conn, tenant, as_of=since_at, whole=True)
    out = []
    for key, label, unit, better in FIGURES:
        if key == APPS:
            if not apps:
                continue
            latest, before = _third_party_apps(now_snap), _third_party_apps(then_snap)
        else:
            latest, before = now_snap.metric(key), then_snap.metric(key)
        if latest is None:
            continue
        out.append(Figure(key, label, unit, better, before, latest))
    return out


STILL_NEW = f"tenant_id = ? AND resolved_at IS NULL AND {IS_NEWS} AND (first_seen >= ? OR reopened_at >= ?)"


def _count_new(conn, tenant_id: int, since: str) -> tuple[int, int]:
    """How many ``_new_findings`` there are, and how many of them are critical or high."""
    row = conn.execute(
        f"SELECT COUNT(*), IFNULL(SUM(severity IN ('critical', 'high')), 0) FROM findings WHERE {STILL_NEW}",
        (tenant_id, since, since),
    ).fetchone()
    return row[0], row[1]


def _new_findings(conn, tenant_id: int, since: str, until: str | None = None) -> list:
    """Findings opened or reopened since ``since`` that are still open (or, with ``until``, that were opened
    or reopened between the two and still open at ``until``)."""
    if until is None:
        return conn.execute(f"SELECT * FROM findings WHERE {STILL_NEW}", (tenant_id, since, since)).fetchall()
    return conn.execute(
        f"SELECT * FROM findings WHERE tenant_id = ? AND (resolved_at IS NULL OR resolved_at > ?) AND {IS_NEWS}"
        " AND ((first_seen >= ? AND first_seen <= ?) OR (reopened_at >= ? AND reopened_at <= ?))",
        (tenant_id, until, since, until, since, until),
    ).fetchall()


def _fixed(conn, tenant_id: int, since: str, until: str | None) -> list:
    rows = resolved_since(conn, tenant_id, since)
    return [r for r in rows if r["resolved_at"] <= until] if until else list(rows)


UPDATED_CHECKS = "Office Sentry's checks changed: "


def _updated_checks(conn, tenant_id: int, since: str, until: str | None) -> str:
    """What the period's changed checks opened and closed, as a note, since it isn't counted as new or fixed."""
    end = until or datetime.now(UTC).strftime(ISO)
    opened, closed = conn.execute(
        "SELECT SUM(check_update = ? AND resolved_at IS NULL AND first_seen BETWEEN ? AND ?),"
        " SUM(check_update = ? AND resolved_at BETWEEN ? AND ?) FROM findings WHERE tenant_id = ?",
        (OPENED, since, end, CLOSED, since, end, tenant_id),
    ).fetchone()
    did = [f"opened {plural(opened, 'finding')}"] if opened else []
    did += [f"closed {plural(closed, 'finding')}"] if closed else []
    if not did:
        return ""
    return (
        f"{UPDATED_CHECKS}an update, or switching one on or off, {' and '.join(did)} here without anything "
        "changing at the client, so they aren't counted as new or fixed."
    )


ENDED_ACCESS = "Links and access that ended: "


def _ended_access(conn, tenant_id: int, since: str, until: str) -> str:
    """The period's findings that closed because a link or access ended, as a note, since nobody fixed them."""
    n = conn.execute(
        "SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND check_update = ? AND resolved_at BETWEEN ? AND ?",
        (tenant_id, ENDED, since, until),
    ).fetchone()[0]
    if not n:
        return ""
    return (
        f"{ENDED_ACCESS}{plural(n, 'finding')} closed because a link or somebody's access reached its end date. "
        f"Nobody fixed {'it, so it isn' if n == 1 else 'them, so they aren'}'t counted as fixed."
    )


def build(
    conn,
    tenant,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    current: Current | None = None,
    kept: list[ReportChanges] | None = None,
) -> TenantChanges:
    """What changed over the last ``days``, or between ``since`` and ``until``: any two dates, the end one read
    as the data stood then (``TenantSnapshot(as_of=until)``). ``current`` shares the tenant's data as it stands
    now, and every report built from it, between calls (``precomputed.refresh``). ``kept`` is the reports'
    changes when they're stored (``report_for``): comparing them is nearly all of the work."""
    now = until or now or datetime.now(UTC)
    since = since or now - timedelta(days=days)
    since_iso = since.strftime(ISO)
    until_iso = until.strftime(ISO) if until else None
    tenant = dict(tenant)
    notes = []

    old_snap = TenantSnapshot(conn, tenant, as_of=since, whole=True)
    shared = current if until is None else None
    new_snap = TenantSnapshot(conn, tenant, as_of=until, whole=True)
    latest = shared.snap if shared else TenantSnapshot(conn, tenant, as_of=until)
    ids = {collector: run["id"] for collector, run in latest.runs.items()}
    # A data source read for the first time between the two looks isn't in ``ids`` yet.
    if part := sorted(c for c, run in new_snap.runs.items() if run["id"] != ids.get(c, run["id"])):
        if shared:  # what it built is from what was read in part
            shared.whole = shared.whole or Current(new_snap)
            shared = shared.whole
            new_snap = shared.snap
        titles = [REGISTRY[c].title for c in part if c in REGISTRY]
        notes.append(
            f"{listed(titles)} couldn't be read in full at the last collection, so the one before is compared here."
        )
    elif shared:
        new_snap = shared.snap
    old_snap.memo, old_snap.beside = new_snap.memo, new_snap  # both read the same history
    finished = [r["finished_at"] for r in old_snap.runs.values() if r["finished_at"]]
    baseline = min(finished) if finished else None

    new_findings = _new_findings(conn, tenant["id"], since_iso, until_iso)
    fixed = _fixed(conn, tenant["id"], since_iso, until_iso)
    if baseline is None:
        # Collection started inside the period: everything it found is a first look, not a change.
        new_findings = []
        if any(new_snap.runs.values()):
            notes.append(
                "Collection for this client started during this period, so its findings are on the "
                "Findings tab rather than counted as new here."
            )
    elif updated := _updated_checks(conn, tenant["id"], since_iso, until_iso):
        notes.append(updated)
    if ended := _ended_access(conn, tenant["id"], since_iso, now.strftime(ISO)):
        notes.append(ended)
    order = lambda r: (SEV_RANK.get(r["severity"], 9), r["rule_key"], r["subject"])  # noqa: E731

    try:
        key_changes = all_changes(conn, tenant["id"], since_iso, until_iso)
    except Exception as exc:  # a curated feed that breaks on odd data mustn't blank the report
        logging.getLogger(__name__).exception("Change feeds failed for tenant %s", tenant["id"])
        key_changes = []
        notes.append(f"Key changes couldn't be worked out ({type(exc).__name__}).")

    reports = []
    hide = data_reports.hidden(conn, tenant)  # an add-on's report where the add-on isn't on
    if kept is not None:
        reports = [r for r in kept if r.key not in hide]
    for key in data_reports.REPORTS if kept is None else ():
        if key in hide:
            continue
        try:
            reports.append(
                compare_report(conn, tenant, key, since, now, old_snap, new_snap, shared.reports if shared else None)
            )
        except Exception as exc:
            logging.getLogger(__name__).exception("Comparing %s failed for tenant %s", key, tenant["id"])
            reports.append(
                ReportChanges(key, data_reports.REPORTS[key][0], note=f"Couldn't be compared ({type(exc).__name__}).")
            )

    figures = _figures(conn, tenant["id"], since_iso, until_iso)
    figures.sort(key=lambda f: not f.delta)  # what moved first
    return TenantChanges(
        tenant,
        since,
        now,
        figures,
        sorted(new_findings, key=order),
        sorted(fixed, key=order),
        key_changes,
        reports,
        baseline,
        notes,
        until is not None,
        collected=max(new_snap.last_reads(), default=None),
    )


def _detail_rows(conn, tenant, days: int, now: datetime) -> tuple[Rows, str]:
    rows = Rows(conn, f"changes-detail:{days}", [tenant], now)
    return rows, rows.fingerprint(tenant, now - timedelta(days=days))


def _keep(rows: Rows, fingerprint: str, tenant, reports: list[ReportChanges]) -> None:
    """Store the reports' changes as text, compressed: tens of thousands for a very large client."""
    data = [
        [
            r.key,
            r.title,
            r.note,
            [[s.title, s.columns, [[c.kind, c.subject, c.detail] for c in s.changes]] for s in r.sections],
        ]
        for r in reports
    ]
    rows.save(tenant, fingerprint, _pack(data))


def _pack(data: list) -> str:
    return b64encode(zlib.compress(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode())).decode()


def _unpack(packed: str) -> list:
    return json.loads(zlib.decompress(b64decode(packed)))


def _kept(packed: str) -> list[ReportChanges]:
    return [
        ReportChanges(
            key, title, [SectionChanges(t, cols, [KeptChange(*c) for c in changes]) for t, cols, changes in s], note
        )
        for key, title, note, s in _unpack(packed)
    ]


def report_for(conn, tenant, days: int = DEFAULT_DAYS) -> TenantChanges:
    """One client's change report as it stands now, for the page and its downloads. The changes in its reports
    come from the row the worker stored (``precomputed``) while that's current, and are worked out and stored
    when it isn't. Findings, key changes and figures are always read live."""
    now = datetime.now(UTC)
    rows, fingerprint = _detail_rows(conn, tenant, days, now)
    packed = rows.get(tenant, fingerprint)
    tc = build(conn, tenant, days, now, kept=None if packed is None else _kept(packed))
    if packed is None:
        _keep(rows, fingerprint, tenant, tc.reports)
    return tc


def _all_open(opens: Callable[[str], bool]) -> bool:
    return opens(FINDINGS) and all(opens(key) for key in data_reports.REPORTS)


def _left_out(opens: Callable[[str], bool]) -> list[str]:
    """What ``opens`` leaves out, in words: findings, then each report area with a report it doesn't open. One with a
    capability of its own (Phone calls) is running totals, which are never compared, so it isn't worth a mention."""
    out = [] if opens(FINDINGS) else ["Findings"]
    return out + [
        g.title
        for g in data_reports.by_area()
        if not all(opens(key) for key, *_ in g.reports if not DECLARED[key].capability)
    ]


def without_checks(tc: TenantChanges, checks: frozenset[str]) -> TenantChanges:
    """``tc`` without the new and fixed findings of ``checks``: those left out of the client's copy of the month
    (``web/reporting.left_out_checks``)."""
    if not checks:
        return tc
    return replace(
        tc,
        new_findings=[f for f in tc.new_findings if f["rule_key"] not in checks],
        fixed_findings=[f for f in tc.fixed_findings if f["rule_key"] not in checks],
        notes=[n for n in tc.notes if not n.startswith(ENDED_ACCESS)],  # it may count findings of these checks
    )


def only(tc: TenantChanges, opens: Callable[[str], bool]) -> TenantChanges:
    """``tc`` with only what ``opens`` allows: ``opens(<report key>)`` for each report's changes and the key
    changes and figures that come from it, and ``opens(FINDINGS)`` for new and fixed findings. Someone who
    can't open a report area on this client doesn't see what changed in it either."""
    if _all_open(opens):
        return tc
    findings = opens(FINDINGS)
    left_out = _left_out(opens)
    why = [f"Left out, since you can't open them for this client: {', '.join(left_out)}."] if left_out else []
    return replace(
        tc,
        figures=[f for f in tc.figures if f.key in FIGURE_REPORTS and opens(FIGURE_REPORTS[f.key])],
        new_findings=tc.new_findings if findings else [],
        fixed_findings=tc.fixed_findings if findings else [],
        key_changes=[c for c in tc.key_changes if c.area in CHANGE_REPORTS and opens(CHANGE_REPORTS[c.area])],
        reports=[r for r in tc.reports if opens(r.key)],
        notes=[n for n in tc.notes if findings or not n.startswith((UPDATED_CHECKS, ENDED_ACCESS))] + why,
        findings_shown=findings,
        score_shown=opens(FIGURE_REPORTS["secure_score.pct"]),
    )


def by_page(reports: list[ReportChanges]) -> list[ReportChanges]:
    """The reports' changes as people find those reports: what changed in one shown on another's page
    (``registry.part_of``) under that report, when it's in ``reports`` too. After ``only``, which asks about each."""
    listed = {r.key: replace(r, sections=[*r.sections]) for r in reports}
    out = []
    for r in reports:
        main = listed.get(main_of(r.key), listed[r.key])
        if main.key == r.key:
            out.append(main)
        elif r.note and r.note != main.note:  # why this part couldn't be compared, though the rest could
            out.append(r)
        else:
            main.sections += r.sections
    return out


NOT_COMPARED = "Not compared"  # what the downloads say of a report with nothing to compare, with the reason


def to_tables(tc: TenantChanges) -> list[Table]:
    team = tc.on_new is not None
    period = f"{tc.since.day} {tc.since:%b %Y} to {tc.until.day} {tc.until:%b %Y}"
    tables = [
        Table(
            "Key figures",
            [
                "Measure",
                f"On {tc.since.day} {tc.since:%b %Y}",
                f"On {tc.until.day} {tc.until:%b %Y}" if tc.chosen_end else "Now",
                "Change",
            ],
            [[f.label, f.before, f.after, f.delta] for f in tc.figures],
        ),
        Table(
            "New findings",
            ["Severity", "Check", "Subject", "Detail", "First seen", *(["Added in this period"] if team else [])],
            [
                [
                    r["severity"],
                    PROBLEM_NAMES.get(r["rule_key"], r["rule_key"]),
                    r["subject"],
                    r["detail"],
                    (r["reopened_at"] or r["first_seen"])[:10],
                    *(["Yes" if r["id"] in tc.on_new else ""] if team else []),
                ]
                for r in tc.new_findings
            ],
        ),
        Table(
            "Fixed findings",
            ["Severity", "Check", "Subject", "What was found", "Fixed on", *(["How"] if team else [])],
            [
                [
                    r["severity"],
                    PROBLEM_NAMES.get(r["rule_key"], r["rule_key"]),
                    r["subject"],
                    said_fixed(r["rule_key"], r["subject"], r["detail"]),
                    r["resolved_at"][:10],
                    *([said_once.how(r)] if team else []),
                ]
                for r in tc.fixed_findings
            ],
        ),
        Table(
            "Key changes",
            ["Area", "Change", "Subject", "Detail"],
            [[c.area, c.kind.capitalize(), c.subject, c.detail] for c in tc.key_changes],
        ),
        Table(
            "Changes by report",
            ["Report", "Table", "Change", "Subject", "Detail"],
            [
                [r.title, s.title, c.kind.capitalize(), c.subject, c.detail]
                for r in tc.reports
                for s in r.sections
                for c in s.changes
            ]
            + [[r.title, "", NOT_COMPARED, "", r.note] for r in tc.reports if r.note],
        ),
    ]
    if not tc.findings_shown:
        tables = [t for t in tables if t.title not in ("New findings", "Fixed findings")]
    tables.append(
        Table(
            "About",
            ["Item", "Value"],
            [
                ["Client", tc.tenant["name"]],
                ["Tenant ID", tc.tenant["tenant_ref"]],
                ["Period", period],
                ["Starting data collected (UTC)", (tc.baseline or "none")[:16].replace("T", " ")],
                *[["Note", n] for n in tc.notes],
            ],
        )
    )
    return tables


def all_changes_table(tc: TenantChanges) -> Table:
    """Key changes and report changes in one flat table, for CSV."""
    rows = [[c.area, "", c.kind.capitalize(), c.subject, c.detail] for c in tc.key_changes]
    rows += [
        [r.title, s.title, c.kind.capitalize(), c.subject, c.detail]
        for r in tc.reports
        for s in r.sections
        for c in s.changes
    ]
    rows += [[r.title, "", NOT_COMPARED, "", r.note] for r in tc.reports if r.note]
    rows += [["", "", "Note", "", n] for n in tc.notes]
    return Table("Changes", ["Area or report", "Table", "Change", "Subject", "Detail"], rows)


# -- Across tenants ------------------------------------------------------------------


@dataclass
class Summary:
    tenant: dict
    changes: int
    new_findings: int
    new_severe: int
    fixed: int
    figures: dict[str, Figure]
    has_baseline: bool
    areas: list[str]
    error: str = ""
    area_reports: list[str] = field(default_factory=list)  # the report each of ``areas`` comes from
    by_report: dict[str, int] = field(default_factory=dict)  # changes per report, key changes under theirs
    pending: bool = False  # the worker is still working out its changes, so ``changes`` and ``areas`` are empty
    collected: str | None = None  # when its newest data was collected
    since: str = ""  # the start of the period (ISO)
    key: list[Change] = field(default_factory=list)  # its key changes, to say in a sentence (``said_once``)
    review: dict[str, tuple[int, int]] = field(default_factory=dict)  # ``ReportChanges.review`` by report

    @cached_property
    def said(self) -> list[list[said_once.Said]]:
        """What changed there, in words. Empty when only the detail reports have anything."""
        return said_once.sentences(self.key)

    @cached_property
    def lines(self) -> list:
        return said_once.parts(self.said)

    @property
    def gap(self) -> str:
        """Why the client couldn't be compared over the period, after its name, or "": no change is then a finding,
        not a gap."""
        if self.error:
            return f"couldn't be worked out ({self.error})"
        if self.pending:
            return "is still being worked out"
        if not self.collected:
            return "has no data yet"
        if not self.has_baseline:
            return "has no data from the start of the period yet"
        return "has no new data in this period" if self.collected < self.since else ""


def summarise(tc: TenantChanges) -> Summary:
    named: dict[str, str] = {}  # each area and report with changes, in order, with the report it comes from
    for c in tc.key_changes:
        named.setdefault(c.area, CHANGE_REPORTS.get(c.area, ""))
    for r in tc.reports:
        if r.count:
            named.setdefault(r.title, r.key)
    by_report = Counter(CHANGE_REPORTS.get(c.area, "") for c in tc.key_changes)
    by_report.update({r.key: r.count for r in tc.reports if r.count})
    return Summary(
        tc.tenant,
        tc.total,
        len(tc.new_findings),
        sum(1 for r in tc.new_findings if r["severity"] in ("critical", "high")),
        len(tc.fixed_findings),
        {f.key: f for f in tc.figures if f.key != APPS},  # the page across clients doesn't show apps
        tc.has_baseline,
        list(named),
        area_reports=list(named.values()),
        by_report=dict(by_report),
        key=tc.key_changes,
        review={r.key: r.review for r in tc.reports if r.review},
    )


def narrowed(s: Summary, opens: Callable[[str], bool]) -> Summary:
    """``s`` with only what ``opens`` allows, as ``only`` does for one client's report."""
    if _all_open(opens):
        return s
    findings = opens(FINDINGS)
    kept = [(a, key) for a, key in zip(s.areas, s.area_reports, strict=False) if key and opens(key)]
    by_report = {key: n for key, n in s.by_report.items() if key and opens(key)}
    return replace(
        s,
        changes=sum(by_report.values()),
        new_findings=s.new_findings if findings else 0,
        new_severe=s.new_severe if findings else 0,
        fixed=s.fixed if findings else 0,
        figures={k: f for k, f in s.figures.items() if k in FIGURE_REPORTS and opens(FIGURE_REPORTS[k])},
        areas=[a for a, _ in kept],
        area_reports=[key for _, key in kept],
        by_report=by_report,
        key=[c for c in s.key if c.area in CHANGE_REPORTS and opens(CHANGE_REPORTS[c.area])],
        review={key: counts for key, counts in s.review.items() if opens(key)},
    )


@dataclass
class Current:
    """One tenant's data as it stands now (``snap``) and the reports built from it so far, by key: the worker
    builds the three periods' rows and every rollup's from one of each (``precomputed.refresh``)."""

    snap: TenantSnapshot
    reports: dict = field(default_factory=dict)
    whole: Current | None = None  # the same with the last data read in full, when some of it was only read in part


BIG = 500  # accounts


def _accounts(conn, tenant_id: int) -> int:
    """How many objects the client's latest Users collection stored: near enough its accounts, for one lookup."""
    row = conn.execute(
        "SELECT object_count FROM runs WHERE tenant_id = ? AND collector = 'users' AND status = 'succeeded'"
        " ORDER BY finished_at DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    return row["object_count"] if row else 0


def is_big(conn, tenant_id: int) -> bool:
    """Whether working out this client's figures takes minutes rather than seconds."""
    return _accounts(conn, tenant_id) > BIG


def across(
    conn,
    tenants,
    days: int = DEFAULT_DAYS,
    now: datetime | None = None,
    rebuild: bool = False,
    opens: Callable[[int], Callable[[str], bool]] | None = None,
    current: Current | None = None,
    wait: float | None = None,
) -> list[Summary]:
    """Every tenant's summary, most important first.

    Without ``now`` (the pages, which show the present), each tenant's change count and areas come
    from its stored row (``precomputed``) while that's current, and are built and stored when it
    isn't (always, with ``rebuild``), with the key figures. New and fixed findings are read live.
    ``opens(tenant id)`` says what the person opens on each client (``narrowed``); stored rows hold every
    area's counts, never one person's.

    ``wait`` is how many seconds a page may spend before it stops building rows: after an upgrade every
    client's is out of date, and building hundreds takes minutes. A client of over ``BIG`` accounts is never
    built then, since one can take half a minute. The clients left are ``pending``, and queued for the worker.
    """
    live = now is None
    stop = monotonic() + wait if wait is not None else None
    now = now or datetime.now(UTC)
    stored = Rows(conn, f"changes:{days}", tenants, now, rebuild) if live else None
    out = []
    for t in tenants:
        try:
            late = stop is not None and (monotonic() > stop or is_big(conn, t["id"]))
            summary = _summary(conn, t, days, now, stored, current if len(tenants) == 1 else None, late)
        except Exception as exc:
            logging.getLogger(__name__).exception("Change report failed for tenant %s", t["id"])
            summary = Summary(dict(t), 0, 0, 0, 0, {}, False, [], error=type(exc).__name__)
        summary.collected, summary.since = _collected(conn, t["id"]), (now - timedelta(days=days)).strftime(ISO)
        out.append(narrowed(summary, opens(t["id"])) if opens else summary)
    queue_missing(conn, [s.tenant["id"] for s in out if s.pending])
    out.sort(key=lambda s: (-s.new_severe, -s.changes - s.new_findings, s.tenant["name"].lower()))
    return out


def _collected(conn, tenant_id: int) -> str | None:
    row = conn.execute(
        "SELECT finished_at FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial')"
        " AND finished_at IS NOT NULL ORDER BY finished_at DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()
    return row["finished_at"] if row else None


def _summary(
    conn,
    tenant,
    days: int,
    now: datetime,
    stored: Rows | None,
    current: Current | None = None,
    late: bool = False,
) -> Summary:
    """One tenant's summary. ``late`` leaves its changes to the worker when they aren't stored."""
    if stored is None:
        return summarise(build(conn, tenant, days, now))
    since = now - timedelta(days=days)
    fingerprint = stored.fingerprint(tenant, since)
    data = stored.get(tenant, fingerprint)
    pending = data is None and late
    if pending:
        started = any(r["finished_at"] for r in TenantSnapshot(conn, tenant, as_of=since).runs.values())
        data = {"changes": 0, "areas": [], "has_baseline": started}
    if data is None:
        detail = _detail_rows(conn, tenant, days, now)
        tc = build(conn, tenant, days, now, current=current)
        _keep(*detail, tenant, tc.reports)
        summary = summarise(tc)
        stored.save(
            tenant,
            fingerprint,
            {
                "changes": summary.changes,
                "areas": summary.areas,
                "area_reports": summary.area_reports,
                "by_report": summary.by_report,
                "has_baseline": summary.has_baseline,
                "key": _pack(said_once.pack(summary.key)),
                "review": summary.review,
                "figures": [asdict(f) for f in summary.figures.values()],
            },
        )
        return summary
    since_iso = since.strftime(ISO)
    new, severe = _count_new(conn, tenant["id"], since_iso) if data["has_baseline"] else (0, 0)
    return Summary(
        dict(tenant),
        data["changes"],
        new,
        severe,
        count_resolved(conn, tenant["id"], since_iso),
        {f["key"]: Figure(**f) for f in data["figures"]}
        if "figures" in data
        else {f.key: f for f in _figures(conn, tenant["id"], since_iso, apps=False)},
        data["has_baseline"],
        data["areas"],
        area_reports=data.get("area_reports", []),
        by_report=data.get("by_report", {}),
        key=said_once.unpack(_unpack(data["key"])) if data.get("key") else [],
        review={key: (then, now) for key, (then, now) in data.get("review", {}).items()},
        pending=pending,
    )


def reviewed(conn, tenants, days: int = DEFAULT_DAYS, wait: float = 0) -> dict[int, dict[str, tuple[int, int]]]:
    """How many each report had to review ``days`` ago and has now, by client, from the rows the worker stored. A
    client whose row isn't current is worked out while there's ``wait`` left, in seconds, and isn't in it after that."""
    now = datetime.now(UTC)
    stored = Rows(conn, f"changes:{days}", tenants, now)
    out = {}
    for t in tenants:
        data = stored.get(t, stored.fingerprint(t, now - timedelta(days=days)))
        if data is not None:
            out[t["id"]] = data.get("review", {})
    if wait and (late := [t for t in tenants if t["id"] not in out]):
        out |= {s.tenant["id"]: s.review for s in across(conn, late, days, wait=wait) if not s.pending}
    return out


PENDING = "Changes are still being worked out. Download this again in a few minutes."


def across_table(summaries: list[Summary], days: int) -> Table:
    rows = []
    for s in summaries:
        score, mfa = s.figures.get("secure_score.pct"), s.figures.get("mfa.registered_pct")
        rows.append(
            [
                s.tenant["name"],
                s.tenant["tenant_ref"],
                None if s.pending else s.changes,
                s.new_findings,
                s.new_severe,
                s.fixed,
                score.after if score else None,
                score.delta if score else None,
                mfa.after if mfa else None,
                mfa.delta if mfa else None,
                said_once.text(s.said),
                ", ".join(s.areas),
                PENDING if s.pending else f"Not compared: {s.gap}" if s.gap else "",
            ]
        )
    return Table(
        f"Changes, last {days} days",
        [
            "Client",
            "Tenant ID",
            "Changes",
            "New findings",
            "New critical or high",
            "Fixed findings",
            "Secure Score %",
            "Secure Score change",
            "Users with MFA %",
            "MFA change",
            "What changed",
            "Areas",
            "Note",
        ],
        rows,
    )
