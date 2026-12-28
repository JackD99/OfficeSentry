"""The rows behind the reports on Intune's, Windows 365's and the provisioning log, and on the admin changes in the
audit log's feed (``adminlogs/``).

They're kept unless switched off for the client, so before any row there's an answer to why there might be none: not
kept, not read yet, not something this client has, or nothing happened.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from urllib.parse import unquote

from ... import events, extra_data
from ...adminlogs import addon_records, devices, entries, read, words
from ...adminlogs.entries import FAILED, MICROSOFT, SKIPPED, WORKED, Entry
from ...auditlog import addon, feed
from ...devices import parse_ts
from ...snapshot import TenantSnapshot
from ...text import plural
from ..data_reports import DataReport, Section, _when
from ..registry import source

READS = ("admin_logs",)
YEAR = 365
HAS = {
    read.INTUNE.store: "This client doesn't have Intune, or its licences don't include this log.",
    read.PROVISIONING.store: "This client doesn't have this log. It needs Entra ID P1.",
    read.CLOUD_PCS.store: "This client doesn't have Windows 365, or Microsoft doesn't offer this log there.",
}
_NOT_READ = "Microsoft didn't answer the last time this log was asked for. It's asked again with the next collection."


def _found(snap: TenantSnapshot, now: datetime, report: DataReport, log: read.Log) -> tuple[list[Entry], str]:
    """The year's entries, and how far back that is in words. With none to show, the report says why."""
    conn, tenant_id = snap.conn, snap.tenant["id"]
    keeps, last = extra_data.keeps(conn, tenant_id, log.item), extra_data.last_for(conn, tenant_id)
    cov = events.coverage(conn, tenant_id, log.store)
    going = not keeps and last is not None and last["forget_at"] is not None
    if cov.detailed_from is None or going:
        status = {s["_id"]: s for s in snap.objects("admin_logs", "admin_log_status") or []}.get(log.store, {})
        report.unavailable = {
            "waiting": f"The client hasn't approved {log.permission} yet, which this log needs.",
            "unavailable": HAS[log.store],
            "failed": _NOT_READ,
        }.get(status.get("state"), extra_data.NEXT)
        if not keeps:
            report.unavailable = extra_data.OFF
        return [], ""
    start = now - timedelta(days=YEAR)
    first = max(start, datetime.fromtimestamp(cov.detailed_from, UTC))
    through = min(now, datetime.fromtimestamp(cov.read_to, UTC))
    report.notes.append(f"Read from {first:%d %b %Y} to {through:%d %b %Y}.")
    if not keeps:
        report.notes.append(f"It isn't kept for this client any more, so nothing after {through:%d %b %Y} is here.")
    span = "The last year"
    if first - start > timedelta(days=1):
        span = f"The last {plural(max((now - first).days, 1), 'day')}, as far back as this client's log was read"
    if first < through and cov.missing(int(first.timestamp()), int(through.timestamp())):
        report.notes.append("There are gaps in what was read, so some changes may be missing.")
        report.parts["history"] = "partial"
    return list(entries.between(conn, tenant_id, log.store, start, now)), span


def _table(title: str, columns: list[str], span: str, about: str, optional: tuple[str, ...] = (), ask="Change"):
    return Section(
        title,
        ["When (UTC)", *columns],
        intro=f"{span}. {about}",
        empty="None in this time.",
        compare=False,
        optional=optional,
        ask=ask,
    )


def _time(e: Entry) -> str:
    return _when(e.at.strftime("%Y-%m-%dT%H:%M"))


def _by(e: Entry) -> list:
    return [e.who or "Not known", e.by]


BY = ["By", "Done by"]


def _called(e: Entry, setting: str) -> str:
    """A compliance rule in words, and any other setting as Microsoft wrote it."""
    return (words.kind(e) == words.COMPLIANCE and devices.rule(setting)) or setting


def _names(e: Entry) -> list[str]:
    return [_called(e, c.name) for c in e.changes]


def _values(e: Entry, new: bool) -> list[str]:
    said = ((c.name, c.new if new else c.old) for c in e.changes if c.kept)
    return [f"{_called(e, name)}: {value}" for name, value in said if value]


def _add(table: Section, rows: Iterable[list]) -> Section:
    for row in rows:
        table.add(row)
    return table


def _as_written(e: Entry) -> str:
    return words.parts(e)[4]


@source(
    "intune-log-devices",
    "What was done to devices in Intune",
    "Computers and phones wiped, retired, locked and restarted from Intune, and who did it.",
    READS,
    needs=("reports.devices", "reports.tenant"),
    dated=False,
    staff_only=True,
)
def intune_devices(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _found(snap, now, report, read.INTUNE)
    if report.unavailable:
        return
    found = [(did, e) for e in logged if (did := words.on_device(e))]
    many = Section(
        "Many devices at once",
        ["Started (UTC)", "Devices", "Mostly", "Took", *BY],
        intro=f"{span}. {words.MANY_IS} or more devices wiped, retired or deleted within an hour by the same person or "
        "app.",
        empty="None in this time.",
        compare=False,
    )
    for run in sorted(words.many_gone(e for _, e in found if e.result == WORKED), key=lambda r: -r[0].ts):
        took = (run[-1].ts - run[0].ts) // 60
        mostly = Counter(words.on_device(e) for e in run).most_common(1)[0][0]
        count = len({t.lower() for e in run for t in e.targets})
        many.add([_time(run[0]), count, mostly, plural(took, "minute") if took else "Under a minute", *_by(run[0])])
    columns = ["Change", "Device", "In Microsoft's words", *BY]
    report.sections = [
        _add(
            _table(
                "Device actions",
                columns,
                span,
                "What was asked for in Intune. What people do themselves in Company Portal isn't in Microsoft's log.",
                ("In Microsoft's words",),
            ),
            ([_time(e), did, list(e.targets), _as_written(e), *_by(e)] for did, e in found if e.result == WORKED),
        ),
        many,
        _add(
            _table("Device actions that failed", columns, span, "What somebody asked for and Intune refused."),
            ([_time(e), did, list(e.targets), _as_written(e), *_by(e)] for did, e in found if e.result != WORKED),
        ),
    ]


@source(
    "intune-log",
    "Changes made in Intune",
    "Policies, apps, scripts, roles and settings that were added, changed or deleted in Intune, and who did it.",
    READS,
    needs=("reports.devices", "reports.tenant"),
    dated=False,
    staff_only=True,
)
def intune(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _found(snap, now, report, read.INTUNE)
    if report.unavailable:
        return
    found = [e for e in logged if not words.on_device(e)]
    columns = ["Change", "Name", "Part of Intune", "Settings changed", "Before", "After", "In Microsoft's words", *BY]

    def row(e: Entry) -> list:
        return [
            *(_time(e), words.change(e), list(e.targets), words.kind(e)),
            *(_names(e), _values(e, new=False), _values(e, new=True), _as_written(e)),
            *_by(e),
        ]

    beside = ("In Microsoft's words",)
    report.sections = [
        _add(
            _table(
                "Intune changes",
                columns,
                span,
                "Every policy, app and setting changed. Values are only kept for the compliance rules: anywhere else "
                "one could be a password or a key.",
                beside,
                ask="Part of Intune",
            ),
            (row(e) for e in found if e.result == WORKED),
        ),
        _add(
            _table("Intune changes that failed", columns, span, "What somebody tried and Intune refused.", beside),
            (row(e) for e in found if e.result != WORKED),
        ),
    ]


@source(
    "provisioning-log",
    "Accounts in other systems",
    "Accounts Entra created, switched off and removed in other apps by itself, and the ones it couldn't.",
    READS,
    needs=("reports.identity", "reports.tenant"),
    dated=False,
    staff_only=True,
)
def provisioning(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found, span = _found(snap, now, report, read.PROVISIONING)
    if report.unavailable:
        return
    report.sections = [
        _add(
            _table(
                "Accounts in other systems",
                ["Change", "Account", "App", "What it is", "Details sent"],
                span,
                "Every account and group Entra created, switched off or removed. Other changes aren't kept.",
                ("Details sent",),
            ),
            (
                [_time(e), words.provisioned(e), e.target, e.app, words.plain(e.area), _names(e)]
                for e in found
                if e.result == WORKED
            ),
        ),
        _add(
            _table(
                "Accounts that didn't get there",
                ["What happened", "Account", "App", "Why", "What was tried", "What it is"],
                span,
                "Entra tries again by itself, so the same one is listed once a month.",
                ("What it is",),
                ask="What happened",
            ),
            (
                [
                    *(_time(e), {FAILED: "Failed", SKIPPED: "Left out"}[e.result], e.target, e.app, words.why(e)),
                    *("" if (did := words.provisioned(e)) == words.OTHER else did, words.plain(e.area)),
                ]
                for e in found
                if e.result in (FAILED, SKIPPED)
            ),
        ),
    ]


@source(
    "cloud-pc-log",
    "Changes to Cloud PCs",
    "What was done to Windows 365 Cloud PCs and their settings, and who did it.",
    READS,
    needs=("reports.devices", "reports.tenant"),
    dated=False,
    staff_only=True,
)
def cloud_pcs(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _found(snap, now, report, read.CLOUD_PCS)
    if report.unavailable:
        return
    settings = [(kind, e) for e in logged if (kind := words.cloud_pc_setting(e))]
    done = [e for e in logged if not words.cloud_pc_setting(e)]
    result = {WORKED: "Worked"}
    beside = ("In Microsoft's words",)
    report.sections = [
        _add(
            _table(
                "Cloud PC actions",
                ["Change", "Cloud PC", "Result", "In Microsoft's words", *BY],
                span,
                "What somebody did to a Cloud PC.",
                beside,
            ),
            (
                [
                    _time(e),
                    words.on_cloud_pc(e),
                    list(e.targets),
                    result.get(e.result, "Failed"),
                    _as_written(e),
                    *_by(e),
                ]
                for e in done
            ),
        ),
        _add(
            _table(
                "Cloud PC settings changed",
                ["Change", "Name", "What it is", "Settings changed", "Result", "In Microsoft's words", *BY],
                span,
                "Who gets a Cloud PC, how it's set up and what people may do with it.",
                beside,
            ),
            (
                [
                    *(_time(e), words.change(e), list(e.targets), kind, _names(e), result.get(e.result, "Failed")),
                    *(_as_written(e), *_by(e)),
                ]
                for kind, e in settings
            ),
        ),
    ]


# -- The audit log's --------------------------------------------------------------------------------------


def _addon_shown(conn, tenant) -> bool:
    return addon.enabled(conn) if tenant is None else addon.shown(conn, tenant["id"])


def _from_addon(snap: TenantSnapshot, now: datetime, report: DataReport, site: bool) -> tuple[list[Entry], str]:
    """The year's admin changes from the add-on's feed, SharePoint's or Exchange's, and how far back that is. They're
    only kept from when the client was told: Microsoft lists nothing from before."""
    conn, tenant_id = snap.conn, snap.tenant["id"]
    keeps, last = extra_data.keeps(conn, tenant_id, addon_records.ITEM), extra_data.last_for(conn, tenant_id)
    since = parse_ts(extra_data.since(conn, tenant_id, addon_records.ITEM))
    if not _addon_shown(conn, snap.tenant):
        report.unavailable = "The audit log isn't read for this client."
        return [], ""
    cov = events.coverage(conn, tenant_id, f"activity:{feed.CONTENT_TYPES[0 if site else 1]}")
    read_to = datetime.fromtimestamp(cov.read_to, UTC) if cov.read_to is not None else None
    found: list[Entry] = []
    if since is not None or (last is not None and last["forget_at"] is None):
        start = now - timedelta(days=YEAR)
        wanted = "SharePoint" if site else "Exchange"
        found = list(
            entries.between(conn, tenant_id, addon_records.STORE, start, now, lambda area, action: area == wanted)
        )
    later = "Not collected yet. It comes with the next reading of the client's audit log."
    if since is None:
        if keeps:
            report.unavailable = later
            return [], ""
        if not found:
            report.unavailable = extra_data.OFF
            return [], ""
        report.notes.append("It isn't kept for this client any more, so nothing since then is here.")
        return found, "Everything that was kept"
    if read_to is None or read_to <= since:
        report.unavailable = later
        return [], ""
    # Told before the add-on's first reading, it starts with that: what came before it was never there to read.
    began = datetime.fromtimestamp(cov.detailed_from, UTC) if cov.detailed_from is not None else since
    first = max(since, began, now - timedelta(days=YEAR))
    report.notes.append(f"Read from {first:%d %b %Y} to {read_to:%d %b %Y}.")
    if cov.missing(int(first.timestamp()), int(read_to.timestamp())):
        report.notes.append("There are gaps in what was read, so some changes may be missing.")
        report.parts["history"] = "partial"
    days = max((now - first).days, 1)
    why = "since it was first kept" if first == since else "as far back as the audit log was read"
    return found, "The last year" if days >= YEAR - 1 else f"The last {plural(days, 'day')}, {why}"


_LEFT = "Microsoft's own changes and apps' are a sample: 20 of a kind a day at the most."


@source(
    "site-admin-log",
    "Changes to sites, lists and labels",
    "Sites, site groups, lists, labels and old versions that were changed, and who did it, from the audit log.",
    ("audit_activity", "data_protection"),
    needs=("reports.files", "reports.tenant"),
    shown=_addon_shown,
    comes_from="the audit log",
    dated=False,
    staff_only=True,
)
def site_changes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found, span = _from_addon(snap, now, report, site=True)
    if report.unavailable:
        return
    names = {r["_id"].lower(): r.get("name") for r in snap.objects("data_protection", "sensitivity_label") or []}

    def label(e: Entry, new: bool) -> str:
        value = next((c.new if new else c.old for c in e.changes if c.name == addon_records.LABEL), "")
        return (names.get(value.lower()) or "A label that's gone") if value else ""

    labels = (addon_records.FILE_LABELS, addon_records.SITE_LABELS, addon_records.RECORDS)
    report.sections = [
        _add(
            _table(
                "Site changes",
                ["Change", "Part", "Site or item", "Who or what", *BY],
                span,
                _LEFT,
                ask="Part",
            ),
            (
                [_time(e), addon_records.label(e), addon_records.part(e), unquote(e.target), list(e.others), *_by(e)]
                for e in found
                if addon_records.part(e) not in labels
            ),
        ),
        _add(
            _table(
                "Labels and records",
                ["Change", "Part", "File or site", "Label before", "Label after", *BY],
                span,
                _LEFT,
                ask="Part",
            ),
            (
                [
                    *(_time(e), addon_records.label(e), addon_records.part(e), unquote(e.target)),
                    *(label(e, new=False), label(e, new=True)),
                    *_by(e),
                ]
                for e in found
                if addon_records.part(e) in labels
            ),
        ),
    ]


def _whose(e: Entry, people: dict[str, str]) -> str:
    """Whether a mailbox is that of whoever changed it. Exchange names it by its address, its alias or its name."""
    who, what = e.who.lower(), e.target.lower()
    if e.by != entries.PERSON or not what:
        return "Not known"
    own = {who, who.split("@")[0], people.get(who, "")}
    return "Their own" if what in own else "Somebody else's" if "@" in what or what in people.values() else "Not known"


@source(
    "exchange-admin-log",
    "Changes to mailboxes and Exchange",
    "Mailboxes, lists, email protection and Exchange settings that were changed, and who did it, from the audit log "
    "log.",
    ("audit_activity", "users"),
    needs=("reports.files", "reports.email", "reports.tenant"),
    shown=_addon_shown,
    comes_from="the audit log",
    dated=False,
    staff_only=True,
)
def exchange_changes(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    found, span = _from_addon(snap, now, report, site=False)
    if report.unavailable:
        return
    people = {
        u["userPrincipalName"].lower(): (u.get("displayName") or "").lower()
        for u in snap.objects("users", "user") or []
        if isinstance(u.get("userPrincipalName"), str)
    }
    columns = ["Change", "Part", "On", "Who or what", "Settings changed", "Set to", "Command", *BY]

    def row(e: Entry) -> list:
        return [
            *(_time(e), addon_records.label(e), addon_records.part(e), e.target, list(e.others)),
            *([c.name for c in e.changes], [f"{c.name}: {c.new}" for c in e.changes if c.kept], e.action),
            *_by(e),
        ]

    ours = [e for e in found if e.by != MICROSOFT]
    about = "What a setting became is only kept where it can't be a password, a message or somebody's address."
    replies = Section(
        "Automatic replies set",
        ["When (UTC)", "Mailbox", "Whose", "Set to", *BY],
        intro=f"{span}. What a reply says is never kept.",
        empty="None in this time.",
        compare=False,
        ask="Whose",
    )
    for e in ours:
        if addon_records.part(e) == addon_records.REPLIES and e.result == WORKED:
            state = [f"{c.name}: {c.new}" for c in e.changes if c.kept]
            replies.add([_time(e), e.target, _whose(e, people), state, *_by(e)])
    report.sections = [
        _add(
            _table("Exchange changes", columns, span, about, ("Command",), ask="Part"),
            (row(e) for e in ours if e.result == WORKED and addon_records.part(e) != addon_records.REPLIES),
        ),
        replies,
        _add(
            _table("Exchange changes that failed", columns, span, "What somebody tried and Exchange refused.",
                   ("Command",), ask="Part"),
            (row(e) for e in ours if e.result != WORKED),
        ),
        _add(
            _table("What Microsoft changed", columns, span, "Changes Microsoft's own accounts made. A sample: 20 of a "
                   "kind a day at the most.", ("Command", "Done by"), ask="Part"),
            (row(e) for e in found if e.by == MICROSOFT),
        ),
    ]  # fmt: skip
