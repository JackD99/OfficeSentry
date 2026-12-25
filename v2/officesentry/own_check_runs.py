"""Looking at clients with our own checks (``own_checks.py``): what a filter finds on a report, and what that says.

A look builds the check's report from stored data, as whoever opens all of it sees it, and applies the filter to its
table. Any row left is a finding. No row left is only a pass when nothing was missing: ``look`` says it couldn't run
when the report isn't there or wasn't read in full, when its table or a column the filter reads has gone, and when a
row that may have matched says "Unknown" where the filter looks.

``keep`` stores a look. A row that has gone is fixed only when everything was read, by the version of the check that
found it and with its rows named as they were: otherwise it stays, or is removed without a word when what the check
looks for has changed. What the first look finds was there already, so nobody is alerted.
"""

from __future__ import annotations

import json
import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime

from . import clouds, own_checks, store, tasks
from .collectors import REGISTRY, for_tenant
from .db import transaction
from .new_rows import can_compare, cell_id, cell_text, without_licence
from .new_rows import sources_of as read_for
from .own_checks import FAIL, PASS, UNAVAILABLE, Check
from .reports import data_reports, registry, views
from .reports.data_reports import DataReport, Section
from .snapshot import TenantSnapshot
from .text import listed, plural, verb
from .times import ISO

log = logging.getLogger(__name__)

TASK = "own_checks"
MAX_ROWS = 1_000  # rows one look keeps at a client: a filter that leaves more isn't a list anybody works through
SAID_LENGTH = 300
# What a cell says when it couldn't be told, not that there's nothing.
_NOT_KNOWN = re.compile(
    r"^(unknown|not (known|collected|read|checked|reported|available|compared|assessed|worked out|looked at|listed|sure"
    r"|all checked|everything)|couldn't)\b"
    r"|^(hidden|not given|not in microsoft's report yet|needs (a permission|entra id p[12]))$",
    re.IGNORECASE,
)
# A note under a report that says part of it wasn't looked at.
_MISSING = re.compile(
    r"\b(couldn't|can't|wasn't|weren't|hasn't|haven't|isn't known|aren't known|not known|not checked|not read"
    r"|until .* (collected|read|approve[sd]?)|the first \d[\d,]*|cut short|are missing|may be missing)\b",
    re.IGNORECASE,
)
_NOT_HAD = frozenset({"unlicensed", "not_offered"})  # what a report's part says when the client doesn't have it
_BLANK = frozenset({"", "–", "-"})


@dataclass
class Row:
    """One row that shouldn't be there."""

    item: list[list[str]]  # [id, name] of each column that names it
    subject: str
    detail: str


@dataclass
class Look:
    status: str
    reason: str = ""
    rows: list[Row] = field(default_factory=list)
    whole: bool = False  # everything was read, so a row that isn't here has gone
    named_by: tuple[str, ...] = ()
    read_at: str = ""


# -- What can be a check ----------------------------------------------------------------------------


def only_filter(query: str, table: str) -> views.View:
    """The part of a view that decides which rows of one table are on it: all a check keeps."""
    view = views.View.parse(query)
    return views.View(
        filters={k: v for k, v in view.filters.items() if k[0] == table},
        excluded={k: v for k, v in view.excluded.items() if k[0] == table},
        ages={k: v for k, v in view.ages.items() if k[0] == table},
    )


def _reads(view: views.View) -> list[str]:
    """The columns a filter reads, by slug."""
    return list(dict.fromkeys(c for _, c in (*view.filters, *view.excluded, *view.ages)))


def filtered_tables(query: str) -> list[str]:
    """The tables a view filters, by slug."""
    view = views.View.parse(query)
    return list(dict.fromkeys(t for t, _ in (*view.filters, *view.excluded, *view.ages)))


def why_not(report: DataReport, query: str, table: str) -> str:
    """Why what a report page shows can't be a check, in words for whoever is making it, or ""."""
    view = views.View.parse(query)
    if report.unavailable:
        return (
            f"This report can't be read for this client, so there's nothing to check it against. {report.unavailable}"
        )
    section = _table(report, table)
    if section is None:
        return "Filter one of the report's tables first."
    read = _reads(only_filter(query, table))
    if not read:
        return f"Filter {section.title} first, so that only the rows that shouldn't be there are left."
    if table in view.tops:
        return (
            "It shows only the first rows, and a row can move in or out of those because another one changed. Show "
            "every row first."
        )
    if set(read) & {views.WHO, views.MOVED}:
        return (
            "It filters on who matters or on what changed, which is only true of one client at one time. Take that "
            "filter off first."
        )
    if set(read) & set(view.lent(table)):
        return "It filters on a column from another report. A check reads one report, so take that filter off first."
    if any(len(preset) == 10 for preset in only_filter(query, table).ages.values()):
        return (
            "It's filtered to one day, and a check looks every night. Choose an age such as “Older than 90 days” "
            "instead."
        )
    if not can_compare(section):
        return (
            f"{section.title} is a log, a total or a list of settings, so its rows have no name to know them by the "
            "next day. Choose a table that lists people or things."
        )
    slugs = views.column_slugs(section)
    if gone := [views.column_words(c) for c in read if c != views.FLAG and c not in slugs]:
        return (
            f"{section.title} has no column called {listed(gone)} when it's read by itself. Take that filter off first."
        )
    rows = views.on_it(section, table, only_filter(query, table), report.generated_at.date())
    if len(rows) > MAX_ROWS:
        return f"This leaves {len(rows):,} rows here, and a check can hold {MAX_ROWS:,}. Filter it further first."
    return ""


def columns_of(report: DataReport, query: str, table: str) -> dict[str, str]:
    """What the columns a filter reads are called now, by slug, to say so if one goes."""
    section = _table(report, table)
    names = dict(zip(views.column_slugs(section), section.columns, strict=True))
    return {c: names[c] for c in _reads(only_filter(query, table)) if c in names}


def table_title(report: DataReport, table: str) -> str:
    return _table(report, table).title


def words(query: str) -> list[str]:
    """The filter in words ("MFA: No")."""
    return views.filter_words(views.View.parse(query))


def _table(report: DataReport, table: str) -> Section | None:
    return dict(zip(views.table_slugs(report), report.sections, strict=True)).get(table)


# -- One look -------------------------------------------------------------------------------------


@dataclass
class Built:
    """A client's report, as every check of it reads it."""

    report: DataReport | None
    problem: str = ""  # why it's no good to judge by
    missing: str = ""  # what wasn't read, when something was: a row that isn't here may only be missing
    lacking: bool = False  # the client's licences leave some of it empty, every night
    partly: bool = False  # they leave out a whole source of it, so an empty table may not be empty
    read_at: str = ""


def build(conn, tenant, key: str, now: datetime) -> Built:
    """The report as a check reads it: all of it, for a reader who opens the reports it draws on and nothing more."""
    if key not in data_reports.REPORTS:
        return Built(None, "Its report isn't in this version of Office Sentry")
    if key in registry.hidden(conn, tenant):
        return Built(None, "Its report isn't switched on for this client")
    drawn = {key, *registry.DECLARED[key].draws_on}
    snap = TenantSnapshot(conn, tenant)
    if not snap.runs:
        return Built(None, "Nothing has been collected yet")
    report = data_reports.build(conn, tenant, key, now, snap=snap, opens=drawn.__contains__, links=False)
    sources = read_for(conn, tenant, key, snap, report)  # before linking, which reads sources of its own
    asked = set(snap.asked) | set(data_reports.REPORTS[key][2])
    if not sources.problem:
        data_reports.link(snap, report.sections)
    needed = [snap.read_at(c, now) for c in data_reports.REPORTS[key][2] if snap.has(c)]
    built = Built(report, sources.problem, read_at=min(needed).strftime(ISO) if needed else "")
    if built.problem:
        return built
    # A part of a report says in a word how reading it went. "shown" is that Microsoft gave the names in it.
    gaps = {g: plain or g[1] in _NOT_HAD for g, plain in sources.gaps().items() if g[1] != "shown"}
    if any(state == "hidden" for _, state in gaps):
        built.problem = "Microsoft hides the names in this report's data, so its rows can't be told apart"
        return built
    built.lacking = any(gaps.values())
    built.partly = any(plain and (g[0].startswith("part ") or g[1] == "never read") for g, plain in gaps.items())
    if never := [c for c in _never_read(conn, tenant, snap) if c in asked]:
        titles = listed(sorted(REGISTRY[c].title for c in never))
        built.missing = f"{titles} {verb(len(never), 'has', 'have')}n't been read yet"
    elif not all(gaps.values()):
        built.missing = "Part of its report couldn't be read"
    elif report.notice or report.gaps:
        built.missing = (report.notice or report.gaps).rstrip(".")
    elif note := next((n for n in report.notes if _MISSING.search(n)), ""):
        built.missing = note.rstrip(".")
    return built


def _never_read(conn, tenant, snap: TenantSnapshot) -> list[str]:
    """The data sources that could have been read for this client and never were. One that its licence or its cloud
    lacks isn't missing."""
    failed = {
        r["collector"]: r["error"] or ""
        for r in conn.execute(store.latest_runs_sql("status = 'failed'"), {"tenant": tenant["id"]})
    }
    cloud = clouds.of(tenant)
    return [
        c
        for c in for_tenant(conn, tenant)
        if c not in snap.runs and clouds.missing(cloud, c) is None and not without_licence(failed.get(c, ""))
    ]


def look(check: Check, built: Built, snap_has: Callable[[str], bool]) -> Look:
    """What a check says of a client's report. ``snap_has`` is whether a data source was ever read there."""

    def cannot(reason: str) -> Look:
        return Look(UNAVAILABLE, reason[:SAID_LENGTH], read_at=built.read_at)

    if built.problem:
        return cannot(built.problem)
    report = built.report
    if report is None:
        return cannot("Its report couldn't be built")
    section = _table(report, check.table)
    if section is None:
        why = (
            report.notes[0].rstrip(".")
            if report.notes
            else "It may have nothing to list, or have been renamed by an update"
        )
        return cannot(f"The report has no table called “{check.table_title}” here. {why}")
    if unread := [REGISTRY[c].title for c in section.needs if not snap_has(c)]:
        return cannot(f"{listed(unread)} {verb(len(unread), 'has', 'have')}n't been read")
    if not can_compare(section):
        return cannot(f"The rows of {section.title} have no names to know them by any more, since an update")
    view = only_filter(check.query, check.table)
    slugs = views.column_slugs(section)
    at = {c: slugs.index(c) for c in _reads(view) if c in slugs}
    if none := [c for c in section.absent if views.slug(c) in _reads(view) and views.slug(c) not in at]:
        return cannot(f"This client has nothing to put in {listed(none)}, which the filter looks at")
    if gone := [check.columns.get(c) or views.column_words(c) for c in _reads(view) if c != views.FLAG and c not in at]:
        return cannot(
            f"{section.title} has no column called {listed([f'“{c}”' for c in gone])} here any more. Open the check "
            "and choose its filter again"
        )
    if not _reads(view):
        return cannot("Its filter can't be read. Open the check and choose it again")
    if lost := [section.columns[i] for i in at.values() if section.columns[i] in section.unread]:
        return cannot(f"What fills {listed(lost)} couldn't be read")
    if built.lacking or built.missing:
        for i in at.values():
            if section.rows and all(str(row[i]).strip() in _BLANK for row in section.rows):
                return cannot(
                    f"{section.columns[i]} is empty for everything here: this client's licences or data lack it"
                )
    if built.partly and not section.rows:
        return cannot(f"{section.title} is empty here, and this client's licences lack part of what the report reads")
    found, unsure = _on_it(section, check.table, view, at, report)
    if len(found) > MAX_ROWS:
        return cannot(f"Over {MAX_ROWS:,} rows match, too many to follow. Narrow the check's filter")
    reason = built.missing
    if unsure:
        reads = listed([section.columns[i] for i in at.values()])
        reason = (
            f"{plural(unsure, 'row')} couldn't be judged, since {reads} isn't known for {verb(unsure, 'it', 'them')}"
        )
    if not found and reason:
        return cannot(reason)
    return Look(
        FAIL if found else PASS,
        reason[:SAID_LENGTH],
        [_row(section, r, at) for r in found],
        whole=not reason,
        named_by=section.named_by,
        read_at=built.read_at,
    )


def _on_it(section: Section, table: str, view: views.View, at: dict[str, int], report) -> tuple[list[int], int]:
    """The rows the filter leaves, and how many more it might if every cell it reads were known."""
    today = report.generated_at.date()
    found = views.on_it(section, table, view, today)
    maybe = set(range(len(section.rows)))
    for column in _reads(view):
        key = (table, column)
        alone = views.View(
            filters={k: v for k, v in view.filters.items() if k == key},
            excluded={k: v for k, v in view.excluded.items() if k == key},
            ages={k: v for k, v in view.ages.items() if k == key},
        )
        fits = set(views.on_it(section, table, alone, today))
        if (i := at.get(column)) is not None:
            named = {*view.filters.get(key, ()), *view.excluded.get(key, ())}  # the filter says what it makes of it
            fits |= {
                r
                for r, row in enumerate(section.rows)
                if any(_NOT_KNOWN.match(v) and v not in named for v in views.values_of(row[i]))
            }
        maybe &= fits
    return found, len(maybe - set(found))


def _row(section: Section, r: int, at: dict[str, int]) -> Row:
    cells = section.rows[r]
    names = [section.columns.index(c) for c in section.named_by]
    subject = " · ".join(t for i in names if (t := " ".join(str(cells[i]).split())))
    said = [f"{section.columns[i]}: {str(cells[i]).strip() or 'blank'}" for i in at.values() if i not in names]
    return Row(
        [[cell_id(cells[i]), cell_text(cells[i])] for i in names],
        subject[:SAID_LENGTH] or "A row without a name",
        "; ".join(said)[:SAID_LENGTH],
    )


# -- Keeping what it found ---------------------------------------------------------------------------


def _same(a: list, b: list) -> bool:
    """Whether two rows are about the same thing: by id where both have one, else by name."""
    return len(a) == len(b) and all(
        (x[0] == y[0]) if x[0] and y[0] else x[1] == y[1] for x, y in zip(a, b, strict=True)
    )


def _pairs(stored: list, rows: list[Row]) -> dict[int, int]:
    """Which stored finding each row is, by their places: each is one other at most, so a second John Smith is new.
    Those with the same ids first, so one with only its name in common can't take the place of the real match."""
    items = [json.loads(f["item"]) for f in stored]
    # An open finding before one that was fixed, where both could be it.
    places = sorted(range(len(stored)), key=lambda i: stored[i]["resolved_at"] is not None)
    out: dict[int, int] = {}
    used: set[int] = set()
    for key in (lambda item: tuple(i or n for i, n in item), lambda item: tuple(n for _, n in item)):
        known: dict[tuple, list[int]] = {}
        for i in places:
            if i not in used:
                known.setdefault(key(items[i]), []).append(i)
        for n, row in enumerate(rows):
            if n in out:
                continue
            match = next((i for i in known.get(key(row.item), ()) if i not in used and _same(items[i], row.item)), None)
            if match is not None:
                out[n] = match
                used.add(match)
    return out


def keep(conn, tenant, check: Check, found: Look, now: datetime, alert: bool = False) -> Counter:
    """Store a look, unless the check was changed, deleted or taken off this client while it was being made. Returns how
    many findings are new, back and fixed. With ``alert``, what's new waits until somebody has been told."""
    ts, stats = now.strftime(ISO), Counter()
    with transaction(conn, immediate=True):
        kept = own_checks.get(conn, check.id)
        if kept is None or kept.version != check.version or tenant["id"] not in own_checks.covered(conn, kept):
            return stats
        place = (check.id, tenant["id"])
        last = conn.execute("SELECT * FROM own_check_results WHERE check_id = ? AND tenant_id = ?", place).fetchone()
        judged_as = last["judged_as"] if last else None
        if found.status != UNAVAILABLE:
            now_as = json.dumps([check.version, *found.named_by], ensure_ascii=False)
            _keep_rows(conn, place, check, found, ts, stats, start=judged_as != now_as, due=alert and kept.alerts)
            judged_as = now_as
        conn.execute(
            "INSERT INTO own_check_results (check_id, tenant_id, version, status, reason, judged_at, read_at,"
            " judged_as) VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (check_id, tenant_id) DO UPDATE SET"
            " version = excluded.version, status = excluded.status, reason = excluded.reason,"
            " judged_at = excluded.judged_at, read_at = excluded.read_at, judged_as = excluded.judged_as",
            (*place, check.version, found.status, found.reason, ts, found.read_at or None, judged_as),
        )
    return stats


def _keep_rows(conn, place, check: Check, found: Look, ts: str, stats: Counter, *, start: bool, due: bool) -> None:
    """Bring the findings in line with a look that worked. ``start``: it's the first of this version, or the first since
    an update changed what names the rows, so what it finds isn't news and what it doesn't isn't fixed."""
    stored = conn.execute("SELECT * FROM own_findings WHERE check_id = ? AND tenant_id = ?", place).fetchall()
    pairs = _pairs(stored, found.rows)
    news = int(due and not start)
    for n, row in enumerate(found.rows):
        said = (check.version, json.dumps(row.item, ensure_ascii=False), row.subject, row.detail, ts)
        if n not in pairs:
            conn.execute(
                "INSERT INTO own_findings (check_id, tenant_id, version, item, subject, detail, last_seen, first_seen,"
                " opened_at, post_due, mail_due) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*place, *said, ts, None if start else ts, news, news),
            )
            stats["new"] += 1
            continue
        old = stored[pairs[n]]
        conn.execute(
            "UPDATE own_findings SET version = ?, item = ?, subject = ?, detail = ?, last_seen = ? WHERE id = ?",
            (*said, old["id"]),
        )
        if old["resolved_at"] is not None:  # it was fixed, so a risk accepted then has to be accepted again
            conn.execute(
                f"UPDATE own_findings SET resolved_at = NULL, opened_at = ?, post_due = ?, mail_due = ?,"
                f" {own_checks.UNACCEPT} WHERE id = ?",
                (None if start else ts, news, news, old["id"]),
            )
            stats["back"] += 1
    gone = [stored[i] for i in range(len(stored)) if i not in set(pairs.values())]
    if start:
        conn.executemany("DELETE FROM own_findings WHERE id = ?", [(f["id"],) for f in gone])
    elif found.whole:
        fixed = [f["id"] for f in gone if f["resolved_at"] is None]
        conn.executemany(
            "UPDATE own_findings SET resolved_at = ?, post_due = 0, mail_due = 0 WHERE id = ?",
            [(ts, i) for i in fixed],
        )
        stats["fixed"] += len(fixed)


def judge(conn, tenant, checks: Iterable[Check], now: datetime | None = None, alert: bool = False) -> Counter:
    """Look at one client with these checks and keep what's found. Each report is built once. A check or a report that
    breaks says it couldn't run, and never stops the others."""
    now, stats = now or datetime.now(UTC), Counter()
    reports: dict[str, Built] = {}
    snap = TenantSnapshot(conn, tenant)
    for check in checks:
        try:
            if check.report not in reports:
                reports[check.report] = build(conn, tenant, check.report, now)
            found = look(check, reports[check.report], snap.has)
        except Exception as exc:
            log.exception("Own check %s couldn't look at client %s", check.id, tenant["id"])
            found = Look(UNAVAILABLE, f"This check couldn't run: {type(exc).__name__}")
        stats += keep(conn, tenant, check, found, now, alert)
    return stats


def after_collection(conn, tenant, now: datetime | None = None, alert: bool = False) -> Counter:
    """Look at a client with every check it's judged by, and drop what's kept of checks it no longer is."""
    checks = own_checks.for_clients(conn, [tenant["id"]]).get(tenant["id"], [])
    held = conn.execute(
        "SELECT check_id FROM own_check_results WHERE tenant_id = :t"
        " UNION SELECT check_id FROM own_findings WHERE tenant_id = :t",
        {"t": tenant["id"]},
    ).fetchall()
    if {r["check_id"] for r in held} - {c.id for c in checks}:
        with transaction(conn, immediate=True):
            for check in own_checks.every(conn):
                own_checks.forget(conn, check)
    return judge(conn, tenant, checks, now, alert) if checks else Counter()


# -- Right after a check is made or changed -----------------------------------------------------------


def queue(conn, check_id: int, user: str | None) -> None:
    """Have the worker look at every client the check is for, from what's stored. Call it in the transaction that kept
    the check. One queued for an earlier version may be under way, so the version is in its name."""
    check = own_checks.get(conn, check_id)
    tasks.enqueue(
        conn,
        TASK,
        key=f"{TASK}:{check.id}:{check.version}",
        payload={"check": check.id},
        priority=tasks.PRIORITY_WAITING,
        user=user,
    )


@tasks.handler(TASK)
def _look_everywhere(ctx: tasks.TaskContext) -> dict:
    check = own_checks.get(ctx.conn, ctx.payload["check"])
    if check is None:  # deleted since
        return {"clients": 0}
    clients = [
        t
        for t in ctx.conn.execute("SELECT * FROM tenants WHERE enabled = 1 AND archived_at IS NULL").fetchall()
        if t["id"] in own_checks.covered(ctx.conn, check)
    ]
    for tenant in clients:
        judge(ctx.conn, tenant, [check])
    return {"clients": len(clients)}
