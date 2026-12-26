"""The rows behind the activity reports: who changed what in the directory, from the activity history (``events.py``).

Each table is a year of changes, or 90 days where Microsoft writes far more of them, and says which. What was tried and
didn't work is in a table of its own, so a report that counts blocked accounts never counts a failed try.
``directory_changes.py`` has the words the tables use, and which of Microsoft's events each stands for.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import UTC, datetime, timedelta
from statistics import median

from ... import adminactivity, events
from ... import directory_access as access
from ... import directory_changes as changes
from ... import directory_objects as objects
from ...devices import parse_ts
from ...directory_changes import Change
from ...snapshot import TenantSnapshot
from ...text import plural
from ..ca_history import IGNORE, _fields, _label, _names, _normal, _show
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
    span = f"The last {days} days"
    if first - start > timedelta(days=1):
        span = f"The last {plural(max((end - first).days, 1), 'day')}, as far back as this client's log was read"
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


def _table(
    title: str, columns: list[str], span: str, about: str, rows: Iterable[list], extra: tuple[str, ...] = ()
) -> Section:
    table = Section(
        title,
        ["When (UTC)", "Change", *columns, *BY],
        intro=f"{span}. {about}",
        empty="None in this time.",
        compare=False,
        optional=("IP address", *extra),
        ask="Change",
        needs=("admin_activity",),
    )
    for row in rows:
        table.add(row)
    return table


def _start(c: Change) -> list:
    return [_when(c.at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")), c.change, c.subject]


def _lines(text: str) -> list[str]:
    return text.split("\n") if text else []


def _failed(title: str, span: str, found: list[Change], what: str = "", subject: str = "Account") -> Section:
    """What was tried and didn't work. It isn't in the table of changes."""
    return _table(
        title,
        [subject, *([what] if what else []), "Why it didn't work"],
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
    dated=False,
)
def accounts(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(changes.ACCOUNTS))
    if report.unavailable:
        return
    found = changes.accounts(logged, _types(snap))
    short = Section(
        "Accounts that didn't last",
        ["Account", "Account type", "Created (UTC)", "Created by", "Deleted (UTC)", "Deleted by", "Lasted"],
        intro=f"{span}. Created and deleted again within {changes.SHORT_LIVED.days} days.",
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
    dated=False,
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
    dated=False,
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
    dated=False,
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


# -- Everything else in the directory: ``directory_objects.py`` has the words ----------------------


@source(
    "log-conditional-access",
    "Conditional Access changes",
    "Policies and named locations added, changed, switched off and deleted, and who did it.",
    (*READS, "conditional_access", "groups"),
    needs=NEEDS,
    dated=False,
)
def conditional_access(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(objects.CONDITIONAL_ACCESS))
    if report.unavailable:
        return
    names, found = _names(snap), objects.conditional_access(logged)

    def row(c: Change, kinds: list[str], old: dict, new: dict) -> list:
        before, after = (_normal({k: v for k, v in p.items() if k not in IGNORE}) for p in (old, new))
        fields = list(_fields(before, after)) if old and new else []
        said = [[f"{_label(f)}: {_show(v[side], f, names)}" for f, *v in fields] for side in (0, 1)]
        return [_start(c)[0], kinds, c.subject, *said, *_by(c)]

    off = Section(
        "Times a policy was off",
        ["Policy", "Off since (UTC)", "Turned off by", "Back on (UTC)", "Turned on by", "Off for"],
        intro=f"{span}. Switched off, deleted or set to report-only after being on.",
        empty="None in this time.",
        compare=False,
        needs=("admin_activity",),
    )
    for began, ended in _times_off(found):
        back = [_start(ended)[0], ended.by, _lasted(ended.at - began.at)] if ended else ["", "", objects.STILL_OFF]
        off.add([began.subject, _start(began)[0], began.by, *back])
    report.sections = [
        _table(
            "Conditional Access changes",
            ["Policy or place", "Before", "After"],
            span,
            "Every policy and named location added, changed or deleted.",
            (row(*f) for f in found if not f[0].failed),
        ),
        off,
        _failed("Policy changes that failed", span, [c for c, *_ in found], subject="Policy or place"),
    ]


def _times_off(found: list) -> list[tuple[Change, Change | None]]:
    """Each time a policy stopped being on, and when it was next on, if it has been. Latest first."""
    out: list[tuple[Change, Change | None]] = []
    open_: dict[str, int] = {}
    for c, kinds, old, new in reversed(found):
        if c.failed or not c.change.startswith("Policy"):
            continue
        if old.get("state") == "enabled" and new.get("state") != "enabled":
            open_[c.who] = len(out)
            out.append((c, None))
        elif objects.ON in kinds and c.who in open_:
            place = open_.pop(c.who)
            out[place] = (out[place][0], c)
    return out[::-1]


@source(
    "log-settings",
    "Settings changed for everybody",
    "Sign-in rules, admin role rules, domains and settings for the whole client that changed, and who did it.",
    READS,
    needs=NEEDS,
    dated=False,
)
def settings(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(*objects.SETTINGS.values()))
    if report.unavailable:
        return
    found = objects.settings(logged)
    report.sections = [
        _table(
            "Settings changed",
            ["What was done", "On", "Details changed", "Before", "After"],
            span,
            "A value is only shown where it's a number, on or off, or a few plain words.",
            (
                [*_start(c)[:2], c.what, c.subject, c.notes, _lines(c.before), _lines(c.after), *_by(c)]
                for c in found
                if not c.failed
            ),
            ("Details changed",),
        ),
        _failed("Setting changes that failed", span, found, subject="On"),
    ]


@source(
    "log-apps",
    "App changes",
    "Apps approved, registered, given secrets and removed, and who did it.",
    (*READS, "app_consents", "admin_roles"),
    needs=("reports.tenant", "reports.devices"),
    dated=False,
)
def apps(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(objects.APPS, objects.APP_PEOPLE, access.APP_SYNC))
    if report.unavailable:
        return
    end = parse_ts(snap.as_of) or now
    # Read as Admin activity reads them, so an approval is one here as it is there, with the app named.
    read = adminactivity.from_history(snap.conn, snap.tenant["id"], end - timedelta(days=YEAR), end, objects.APPROVALS)
    approved = objects.approvals(adminactivity.actions(read[0] if read else []))
    found = [(c, [c.change], [c.what] if c.what else []) for c in objects.apps(logged)] + approved
    found.sort(key=lambda f: f[0].at, reverse=True)
    people = objects.app_people(logged, _types(snap))
    copied = access.of_kind(logged, access.APP_SYNC, {})
    report.sections = [
        _table(
            "App changes",
            ["App", "Detail", "Stands out", "Before", "After"],
            span,
            "Every app approved, registered, changed or removed.",
            (
                [_start(c)[0], kinds, c.subject, said, c.notes, _lines(c.before), _lines(c.after), *_by(c)]
                for c, kinds, said in found
                if not c.failed
            ),
            ("Before", "After"),
        ),
        _table(
            "People given apps",
            ["Person or group", "App"],
            span,
            "Who was given an app, or had it taken away.",
            ([*_start(c), c.what, *_by(c)] for c in people if not c.failed),
        ),
        _failed("App changes that failed", span, [c for c, *_ in found] + people, subject="App or person"),
        _table(
            "Account sync and remote access",
            ["App or connector"],
            span,
            "Accounts copied to and from other apps, and apps on the client's own servers opened to the internet.",
            ([*_start(c)[:2], _lines(c.what), *_by(c)] for c in copied if not c.failed),
        ),
    ]


@source(
    "log-groups",
    "Group changes",
    "Groups created, deleted and changed, and who did it.",
    READS,
    needs=("reports.tenant", "reports.files", "reports.identity"),
    dated=False,
)
def groups(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(objects.GROUPS, access.JOIN_REQUESTS))
    if report.unavailable:
        return
    found, asked = objects.groups(logged), access.of_kind(logged, access.JOIN_REQUESTS, _types(snap))
    report.sections = [
        _table(
            "Group changes",
            ["Group", "Owner", "Before", "After"],
            span,
            "Every group created, deleted or changed. Who joined and left has a report of its own.",
            ([*_start(c), c.what, c.before, c.after, *_by(c)] for c in found if not c.failed),
        ),
        _failed("Group changes that failed", span, found, subject="Group"),
        _table(
            "Requests to join groups",
            ["Account", "Group"],
            span,
            "Who asked to join a group, and what its owner said.",
            ([*_start(c), _lines(c.what), *_by(c)] for c in asked if not c.failed),
        ),
    ]


def _gives(snap: TenantSnapshot) -> dict[str, list[str]]:
    """What being in a group gives somebody besides the group, by the group's ID, from the latest reads."""
    out: dict[str, set[str]] = {}
    for r in snap.objects("admin_roles", "role_assignment") or []:
        if isinstance(r.get("principalId"), str):
            out.setdefault(r["principalId"], set()).add(objects.ADMIN_ROLE)
    for p in snap.objects("conditional_access", "ca_policy") or []:
        users = (p.get("conditions") or {}).get("users") if isinstance(p.get("conditions"), dict) else None
        excluded = users.get("excludeGroups") if isinstance(users, dict) else None
        for g in excluded if isinstance(excluded, list) and p.get("state") == "enabled" else ():
            if isinstance(g, str):
                out.setdefault(g, set()).add(objects.NO_POLICY)
    for g in snap.objects("groups", "group") or []:
        if g.get("licenceSkuIds") and isinstance(g.get("_id"), str):
            out.setdefault(g["_id"], set()).add(objects.LICENCES)
    return {k: sorted(v) for k, v in out.items()}


@source(
    "log-group-members",
    "Who joined and left groups",
    "People put in groups and taken out, and who did it.",
    (*READS, "groups", "admin_roles", "conditional_access"),
    needs=("reports.tenant", "reports.files", "reports.identity"),
    dated=False,
)
def group_members(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, BUSY, changes.wants(objects.MEMBERS))
    if report.unavailable:
        return
    gives, found = _gives(snap), objects.members(logged, _types(snap))
    report.sections = [
        _table(
            "Who joined and left groups",
            ["Account", "Account type", "Group", "Gives"],
            span,
            "Gives is what the group gives today besides itself.",
            ([*_start(c), c.kind, c.what, gives.get(g, []), *_by(c)] for c, g in found if not c.failed),
        ),
        _failed("Members that failed", span, [c for c, _ in found], "Group"),
    ]


@source(
    "log-guests",
    "Guests invited and accepted",
    "Who invited each guest, where they're from, and when they accepted.",
    READS,
    needs=NEEDS,
    dated=False,
)
def guests(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(objects.GUESTS))
    if report.unavailable:
        return
    since: dict[str, datetime] = {}
    for u in snap.objects("users", "user") or []:
        made, name = parse_ts(u.get("createdDateTime")), u.get("userPrincipalName")
        if made and u.get("userType") == "Guest" and isinstance(name, str) and (home := objects.organisation(name)):
            since[home] = min(made, since.get(home, made))
    found = objects.guests(logged, _types(snap), since)
    report.sections = [
        _table(
            "Guests invited and accepted",
            ["Guest", "Organisation", "Stands out"],
            span,
            "Invitations sent and accepted, and who answers for each guest.",
            ([*_start(c), home, c.notes, *_by(c)] for c, home in found if not c.failed),
        ),
        _failed("Invitations that failed", span, [c for c, _ in found], subject="Guest"),
        _organisations(found, span),
    ]


def _organisations(found: list[tuple[Change, str]], span: str) -> Section:
    table = Section(
        "Organisations invited",
        [
            "Organisation",
            "Guests invited",
            "Accepted",
            "New",
            "First invited (UTC)",
            "Last invited (UTC)",
            "Usual wait",
        ],
        intro=f"{span}. Each organisation guests were invited from, the newest first. Accepted counts those guests who "
        "have accepted since, and the usual wait is how long half of them took.",
        empty="None in this time.",
        compare=False,
        needs=("admin_activity",),
    )
    invited: dict[str, dict[str, datetime]] = defaultdict(dict)
    accepted: dict[str, datetime] = {}
    new = set()
    for c, home in found:  # newest first, so the first invitation is the one that stays
        if c.failed or not home:
            continue
        if c.change == "Invited":
            invited[home][c.who] = c.at
            if objects.FIRST_ONE in c.notes:
                new.add(home)
        elif c.change == "Accepted":
            accepted[c.who] = c.at
    for home, guests in sorted(invited.items(), key=lambda h: min(h[1].values()), reverse=True):
        waits = [accepted[g] - at for g, at in guests.items() if g in accepted and accepted[g] >= at]
        first, last = (
            _when(at.astimezone(UTC).strftime("%Y-%m-%dT%H:%M")) for at in (min(guests.values()), max(guests.values()))
        )
        wait = median(waits).days if waits else None
        said = "" if wait is None else plural(wait, "day") if wait else "Under a day"
        table.add([home, len(guests), len(waits), "Yes" if home in new else "No", first, last, said])
    return table


@source(
    "log-devices",
    "Device changes in the directory",
    "Devices joined, removed and handed on, and who read a recovery key or a local admin password.",
    READS,
    needs=("reports.tenant", "reports.devices"),
    dated=False,
)
def devices(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    logged, span = _logged(snap, now, report, YEAR, changes.wants(objects.DEVICES))
    if report.unavailable:
        return
    found = objects.devices(logged)
    report.sections = [
        _table(
            "Device changes",
            ["Device", "Person"],
            span,
            "Every device added, removed or handed on, and each key or password read.",
            ([*_start(c), c.what, *_by(c)] for c in found if not c.failed),
        ),
        _failed("Device changes that failed", span, found, subject="Device"),
    ]
