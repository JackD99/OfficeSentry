"""The rows behind the activity reports: who changed what in the directory, from the activity history (``events.py``).

Each table is a year of changes, or 90 days where Microsoft writes far more of them, and says which. What was tried and
didn't work is in a table of its own, so a report that counts blocked accounts never counts a failed try.
``directory_changes.py`` has the words the tables use, and which of Microsoft's events each stands for.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta

from ... import adminactivity, events
from ... import directory_changes as changes
from ...devices import parse_ts
from ...directory_changes import Change
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section, _when
from ..registry import source

YEAR = adminactivity.HISTORY_DAYS
BUSY = 90  # days, for what a synced client has thousands of
NEEDS = ("reports.tenant", "reports.identity")  # Admin activity's, and Accounts' for the names and types
READS = ("admin_activity", "users")


def _logged(
    snap: TenantSnapshot, now: datetime, report: DataReport, days: int, keep: Callable
) -> tuple[list[dict], str]:
    """The events ``keep`` picks from the last ``days``, and how far back that is in words, which is less where the log
    hasn't been read for as long. The report says so then, as it does of gaps: nothing found isn't an answer for a time
    nobody read. Without a history to read there are none."""
    window = (snap.objects("admin_activity", "audit_window") or [{}])[0]
    if not window.get("available", True):
        report.unavailable = f"The client's directory audit log couldn't be read: {window.get('reason') or ''}"
        return [], ""
    cov = events.so_far(snap.conn, snap.tenant["id"], "audits")
    if cov.detailed_from is None:
        report.unavailable = "The client's directory audit log hasn't been read yet."
        return [], ""
    end = parse_ts(snap.as_of) or now
    start = end - timedelta(days=days)
    first = max(start, datetime.fromtimestamp(cov.detailed_from, UTC))
    through = min(end, datetime.fromtimestamp(cov.read_to, UTC))  # what's since the last collection isn't missing yet
    report.notes.append(f"Read from {first:%d %b %Y} to {through:%d %b %Y}.")
    span = f"In the last {days} days"
    if first - start > timedelta(days=1):
        span = f"In the last {plural(max((end - first).days, 1), 'day')}, as far back as this client's log was read"
        report.notes.append(f"Changes before {first:%d %b %Y} weren't read, so older ones aren't here.")
    if first < through and cov.missing(int(first.timestamp()), int(through.timestamp())):
        report.notes.append("There are gaps in what was read, so some changes may be missing.")
        report.parts["history"] = "partial"
    return list(events.audits_between(snap.conn, snap.tenant["id"], start, end, keep=keep)), span


def _types(snap: TenantSnapshot) -> dict[str, str]:
    """Member or Guest, for each account there is now."""
    users = snap.objects("users", "user") or []
    return {
        u["_id"]: changes.GUEST if u.get("userType") == "Guest" else changes.MEMBER
        for u in users
        if isinstance(u.get("_id"), str)
    }


def _by(c: Change) -> list:
    return [c.by, c.by_type, c.ip]


BY = ["By", "Done by", "IP address"]


def _table(title: str, columns: list[str], span: str, about: str, rows: Iterable[list]) -> Section:
    table = Section(
        title,
        ["When (UTC)", "Change", *columns, *BY],
        intro=f"{about} {span}, newest first.",
        empty="None in this time.",
        compare=False,
        optional=("IP address",),
        ask="Change",
        needs=("admin_activity",),
    )
    for row in rows:
        table.add(row)
    return table


def _start(c: Change) -> list:
    return [_when(c.at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")), c.change, c.subject]


def _failed(title: str, span: str, found: list[Change], what: str = "") -> Section:
    """What was tried and didn't work. It isn't in the table of changes."""
    return _table(
        title,
        ["Account", *([what] if what else []), "Why it didn't work"],
        span,
        "What somebody tried and Microsoft refused.",
        ([*_start(c), *([c.what] if what else []), c.failed, *_by(c)] for c in found if c.failed),
    )


@source(
    "log-accounts",
    "Accounts added and removed",
    "Accounts created, deleted, restored, blocked and unblocked, and who did it.",
    READS,
    needs=NEEDS,
)
def accounts(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(changes.ACCOUNTS))
    if report.unavailable:
        return
    found = changes.accounts(logged, _types(snap))
    short = Section(
        "Accounts that didn't last",
        ["Account", "Account type", "Created (UTC)", "Created by", "Deleted (UTC)", "Deleted by", "Lasted"],
        intro=f"Created and deleted again within {changes.SHORT_LIVED.days} days. {span}, latest first.",
        empty="None in this time.",
        compare=False,
        needs=("admin_activity",),
    )
    for made, gone in changes.short_lived(found):
        short.add(
            [made.subject, made.kind, _start(made)[0], made.by, _start(gone)[0], gone.by, _lasted(gone.at - made.at)]
        )
    report.sections = [
        _table(
            "Accounts added and removed",
            ["Account", "Account type"],
            span,
            "Every account created, deleted, restored, blocked or unblocked.",
            ([*_start(c), c.kind, *_by(c)] for c in found if not c.failed),
        ),
        short,
        _failed("Account changes that failed", span, found),
    ]


def _lasted(time: timedelta) -> str:
    minutes = int(time.total_seconds()) // 60
    if minutes < 60:
        return plural(minutes, "minute")
    return plural(minutes // 60, "hour") if minutes < 48 * 60 else plural(minutes // 1440, "day")


@source(
    "log-account-details",
    "Account details changed",
    "Sign-in names, names, jobs, addresses and account types that were changed, and who did it.",
    READS,
    needs=NEEDS,
)
def account_details(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, BUSY, changes.wants((changes.UPDATED, changes.MANAGER)))
    if report.unavailable:
        return
    report.sections = [
        _table(
            "Account details changed",
            ["Account", "Detail", "Before", "After"],
            span,
            "A row for each detail. Phone numbers and private addresses are never shown, only that they changed.",
            (
                [*_start(c), c.what, c.before, c.after, *_by(c)]
                for c in changes.details(logged, _types(snap))
                if not c.failed
            ),
        )
    ]


@source(
    "log-sign-in",
    "Passwords and sign-in methods changed",
    "Passwords reset, and sign-in methods added to and taken off accounts, and who did it.",
    READS,
    needs=NEEDS,
)
def sign_in(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(changes.PASSWORDS, changes.METHODS))
    if report.unavailable:
        return
    types = _types(snap)
    passwords, methods = changes.passwords(logged, types), changes.methods(logged, types)
    report.sections = [
        _table(
            "Password changes",
            ["Account"],
            span,
            "Passwords reset and changed, app passwords, and people signed out of everything.",
            ([*_start(c), *_by(c)] for c in passwords if not c.failed),
        ),
        _table(
            "Sign-in method changes",
            ["Account", "Method", "Stands out"],
            span,
            "Every way of proving who you are that was added, removed or changed.",
            ([*_start(c), c.what, c.notes, *_by(c)] for c in methods if not c.failed),
        ),
        _failed("Password changes that failed", span, passwords),
    ]


@source(
    "log-roles",
    "Admin role changes",
    "Admin roles given, taken away and activated, and who did it.",
    READS,
    needs=NEEDS,
)
def roles(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(changes.ROLES, category="rolemanagement"))
    if report.unavailable:
        return
    found = changes.roles(logged, _types(snap))
    report.sections = [
        _table(
            "Admin role changes",
            ["Account", "Account type", "Role", "Stands out"],
            span,
            "A row for each role given, taken away or activated.",
            ([*_start(c), c.kind, c.what, c.notes, *_by(c)] for c in found if not c.failed),
        ),
        _failed("Role changes that failed", span, found, "Role"),
    ]
