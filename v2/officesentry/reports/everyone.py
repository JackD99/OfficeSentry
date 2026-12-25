"""Everybody at one client in a short document: the overall picture, who needs attention and why, then a line for each
person. It's to a client what the person's report (``profile/``) is to one of its people, and downloads from People.

Nothing is worked out here that another page works out differently. The figures and what a line says are the People
tab's (``profile.directory``), and who needs attention is People to look at first (``people_first``), as whoever is
reading would see it. Building every person's page instead would take minutes at a client of 2,000.

The PDF stays short at any size. Up to ``LIST_ALL`` accounts everybody is in it; above that, only the ``LINES`` that
most need a look, with how many there are in all. The spreadsheet always has everybody.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import UTC, datetime

from .. import devices, laptops, outsiders
from ..collectors import REGISTRY
from ..licences import load_prices
from ..snapshot import TenantSnapshot
from ..text import fold
from . import data_reports, people_first
from .data_reports import DataReport, Highlight, Many, Opens, Section, _device_issues, everything
from .identity_reports import Money
from .monthly_review import setting
from .profile import directory
from .profile.base import COSTS_IN
from .profile.directory import DirectoryRow
from .profile.licences import _held, _skus

LIST_ALL = 150  # accounts the PDF lists in full
LINES = 100  # and how many it lists at a bigger client
FIRST = 25  # people to look at first that the PDF names
FIRST_FIGURE = "People to look at first"
RECENT_DAYS = (7, 30, 90)
SOURCES = ("users", "mfa_registration", "conditional_access", "admin_roles", "devices")
# What isn't on People for everybody already comes only with a report that has it for everybody, as costs do.
DEVICES_IN = "devices"
SHARED = "This covers the reports that are shared with you."

# How each thing the MFA column says is drawn in the picture, best first.
MFA_STATES = (
    ("Protected", "ok"),
    ("Not the kind required", "low"),
    ("Not set up", "medium"),
    ("Not required", "high"),
    ("No MFA", "critical"),
    ("Unknown", "none"),
)


@dataclass
class Line:
    """One account."""

    row: DirectoryRow
    licences: Many
    cost: Money | None  # a month, of the licences that have a price
    devices: int | None  # None: which devices are whose isn't known
    device_problems: int
    first: str = ""  # why they're among the people to look at first
    flag: str | None = None
    department: str = ""
    address: str = ""  # for a guest, and for somebody who shares their name with another account

    @property
    def worth_a_look(self) -> bool:
        return self.rank < NOTHING

    @property
    def rank(self) -> tuple:
        """Where a line comes when there's no room for everybody: whoever most needs a look first."""
        r = self.row
        return (
            {"critical": 0, "high": 0, "medium": 1}.get(self.flag, 2),
            {"bad": 0, "warn": 1}.get(r.mfa_tone, 2),
            -(r.findings or 0),
            not self.device_problems,
            not r.roles,
        )


NOTHING = (2, 2, 0, True, True)  # the rank of somebody nothing stands out about


@dataclass
class Everyone:
    tenant: dict
    generated_at: datetime
    lines: list[Line]  # by name, those who can sign in first
    tiles: list[Highlight]
    mfa: list[tuple[str, int, str]]  # members who can sign in, by how MFA covers them: words, how many, colour
    seen: list[tuple[str, int, str]]  # accounts that can sign in, by when they last did
    first: Section | None = None  # the people to look at first, or None when that can't be read or opened
    todo: Section | None = None  # and what each reason means doing
    notes: list[str] = field(default_factory=list)  # what couldn't be looked at
    sources: list[tuple[str, str | None]] = field(default_factory=list)
    shows_findings: bool = True
    shows_costs: bool = True

    @property
    def can_sign_in(self) -> int:
        return sum(line.row.enabled for line in self.lines)

    @property
    def everybody(self) -> bool:
        """Whether the PDF has a line for every account."""
        return len(self.lines) <= LIST_ALL

    @property
    def named(self) -> Section | None:
        """The people to look at first that the PDF names, saying how many it leaves out."""
        if self.first is None or len(self.first.rows) <= FIRST:
            return self.first
        rows, flags = self.first.rows[:FIRST], self.first.flags[:FIRST]
        cut = f"The first {FIRST} of {len(self.first.rows):,}, in the order to look."
        return Section(self.first.title, self.first.columns, rows, flags, cut=cut, uncut=self.first)

    @property
    def listed(self) -> list[Line]:
        """The lines the PDF has room for: everybody by name, or at a bigger client whoever most needs a look."""
        if self.everybody:
            return self.lines
        return sorted((line for line in self.lines if line.worth_a_look), key=lambda line: line.rank)[:LINES]

    @property
    def listed_note(self) -> str:
        if self.everybody:
            return ""
        worth = sum(line.worth_a_look for line in self.lines)
        rest = len(self.lines) - worth
        which = f"the {LINES} to look at first of {worth:,}" if worth > LINES else f"the {worth:,}"
        them = "account" if worth == 1 else "accounts"
        return (
            f"{len(self.lines):,} accounts are too many to list here. These are {which} {them} with something to look "
            f"at. Nothing stands out about the other {rest:,}. The spreadsheet (XLSX) has a line for everybody."
        )

    def as_report(self) -> DataReport:
        """All of it as tables, for the spreadsheet."""
        report = DataReport(
            "everyone",
            "Everyone",
            "Every account, who needs attention and what to do about it.",
            self.tenant,
            self.generated_at,
            sources=self.sources,
            highlights=self.tiles,
            notes=self.notes,
        )
        known = any(line.devices is not None for line in self.lines)
        columns = ["Name", "Sign-in name", "Department", "Type", "Sign-in", "Last sign-in", "MFA", "Admin roles"]
        columns += ["Licences", *(("Licences / month",) if self.shows_costs else ())]
        columns += [*(("Devices", "Devices with problems") if known else ())]
        columns += [*(("Open findings",) if self.shows_findings else ()), "Why look first"]
        if not any(line.department for line in self.lines):
            columns.remove("Department")
        table = Section("Everyone", columns, compare=False)
        for line in self.lines:
            r = line.row
            cells = {
                "Name": r.name,
                "Sign-in name": r.upn,
                "Department": line.department,
                "Type": r.kind,
                "Sign-in": "Allowed" if r.enabled else "Blocked",
                "Last sign-in": r.last_sign_in,
                "MFA": r.mfa,
                "Admin roles": r.roles,
                "Licences": line.licences,
                "Licences / month": line.cost if line.cost is not None else "",
                "Devices": line.devices if line.devices is not None else "Not known",
                "Devices with problems": line.device_problems,
                "Open findings": r.findings,
                "Why look first": line.first,
            }
            table.add([cells[c] for c in columns], line.flag)
        report.sections = [t for t in (self.first, self.todo) if t is not None] + [table]
        return report


def _address(row: DirectoryRow, user: dict) -> str:
    """Which address tells an account from another. A guest's sign-in name here is their own address in disguise."""
    mail = user.get("mail")
    return mail if row.kind == outsiders.GUEST and isinstance(mail, str) and mail else row.upn


def _seen(rows: list[DirectoryRow], read: datetime) -> list[tuple[str, int, str]]:
    """How long ago the accounts that can sign in last did, or nothing when Microsoft doesn't say."""
    week, month, quarter = RECENT_DAYS
    labels = {
        week: (f"In the last {week} days", "ok"),
        month: (f"{week + 1} to {month} days ago", "low"),
        quarter: (f"{month + 1} to {quarter} days ago", "medium"),
        None: ("Longer ago", "high"),
        "never": ("Not on record", "none"),
    }
    counts: Counter = Counter()
    for r in rows:
        if not r.enabled:
            continue
        last = devices.parse_ts(r.last_sign_in_sort)
        if last is None:
            counts["never"] += 1
        else:
            counts[next((d for d in RECENT_DAYS if (read - last).days <= d), None)] += 1
    if set(counts) <= {"never"}:
        return []
    return [(words, counts[key], tone) for key, (words, tone) in labels.items() if counts[key]]


def _devices(snap: TenantSnapshot, now: datetime) -> dict[str, list[bool]] | None:
    """Whether each of somebody's devices has a problem, by their sign-in name, as their own page counts it. None when
    which device is whose isn't known."""
    status = devices.objects(snap, "intune_status") or []
    if devices.objects(snap, "entra_device") is None or not (status and status[0].get("available")):
        return None
    read, out = snap.read_at("devices", now), {}
    for d in laptops.managed(snap):
        if isinstance(d.get("userPrincipalName"), str):
            issues, _ = _device_issues(d, now, read=read)
            out.setdefault(d["userPrincipalName"].lower(), []).append(bool(issues))
    return out


def _look_first(everyone: Everyone, snap: TenantSnapshot, now: datetime, opens: Opens, staff: bool) -> Highlight:
    """Adds who needs attention, as People to look at first says it, and gives its figure."""
    if not opens("people-first"):
        # First, because the PDF says it where the list would be.
        why = f"Who needs attention is left out, because you can't open {FIRST_FIGURE}."
        everyone.notes.insert(0, why if staff else SHARED)
        return Highlight(FIRST_FIGURE, "Not included")
    report = data_reports.build(snap.conn, snap.tenant, "people-first", now, snap=snap, opens=opens, links=False)
    everyone.sources += [s for s in report.sources if s not in everyone.sources]
    if report.unavailable:
        everyone.notes.insert(0, report.unavailable)
        return Highlight(FIRST_FIGURE, "Not checked")
    tables = {s.title: s for s in report.sections}
    people, todo, looked = (tables[t] for t in (people_first.PEOPLE, people_first.TODO, people_first.LOOKED))
    lines = {line.row.id: line for line in everyone.lines}
    at = {c: i for i, c in enumerate(people.columns)}
    for uid, row, flag in zip(people.keys, people.rows, people.flags, strict=True):
        if uid in lines:
            lines[uid].first, lines[uid].flag = row[at["Why first"]], flag
    everyone.first = Section(
        FIRST_FIGURE,
        ["Name", "Sign-in name", "Why first", "What stands out"],
        [[row[at[c]] for c in ("Name", "Account", "Why first", "What stands out")] for row in people.rows],
        list(people.flags),
        empty=people.empty,
        compare=False,
    )
    rows = [row[:3] for row in todo.rows]
    everyone.todo = Section(
        people_first.TODO, ["Reason", "People", "What to do"], rows, [None] * len(rows), compare=False
    )
    if not staff and not report.sees_all:  # they aren't told which reports there are (``Profile.left_out``)
        everyone.notes.append(SHARED)
    else:
        looks = zip(looked.rows, looked.flags, strict=True)
        if gaps := [f"{what} ({how[:1].lower()}{how[1:]})" for (what, how, _), flag in looks if flag]:
            said = "Somebody could be missing, because not everything was looked at"
            everyone.notes.append(f"{said}: {', '.join(gaps)}.")
    figure = next(t for t in report.tiles if t.label == FIRST_FIGURE)
    return Highlight(FIRST_FIGURE, figure.value, figure.foot, figure.tone)


def build(
    conn,
    tenant,
    now: datetime | None = None,
    without: Collection[str] = (),
    findings: bool = True,
    opens: Opens = everything,
    staff: bool = True,
) -> Everyone | None:
    """None before Users is collected. ``without``, ``findings`` and ``opens`` are what whoever is reading may see, as
    for one person's page (``profile.build``). ``staff`` is False for a client's own people."""
    now = now or datetime.now(UTC)
    found = directory(conn, tenant, now, without, findings)
    if found is None:
        return None
    rows, tiles = found
    snap = TenantSnapshot(conn, tenant)
    users = {u["_id"]: u for u in snap.objects("users", "user") or []}
    skus, prices, currency = _skus(snap), load_prices(conn, snap.tenant), setting(conn, "currency", "GBP")
    costs, sees_devices = any(opens(key) for key in COSTS_IN), opens(DEVICES_IN)
    owned = _devices(snap, now) if sees_devices else None
    departments = {}
    if opens("all-users"):  # only that report says where people work
        departments = {d["_id"]: d.get("department") for d in snap.objects("user_details", "person") or []}
    called = Counter(fold(r.name) for r in rows)
    lines = []
    for r in sorted(rows, key=lambda r: (not r.enabled, fold(r.name))):
        user = users[r.id]
        held = _held(user, skus, prices)
        cost = sum(price for _, _, price in held if price) if costs else 0
        names = {v.lower() for v in (user.get("userPrincipalName"), user.get("mail")) if isinstance(v, str) and v}
        mine = None if owned is None else [bad for name in names for bad in owned.get(name, ())]
        department = departments.get(r.id)
        lines.append(
            Line(
                r,
                Many(name for _, name, _ in held),
                Money(cost, currency) if cost else None,
                None if mine is None else len(mine),
                sum(mine or ()),
                department=department if isinstance(department, str) else "",
                address=_address(r, user) if r.kind != outsiders.MEMBER or called[fold(r.name)] > 1 else "",
            )
        )
    asked = Counter(r.mfa for r in rows if r.enabled and r.kind != outsiders.GUEST)
    sources = [(REGISTRY[c].title, snap.last_read(c)) for c in SOURCES if sees_devices or c != "devices"]
    out = Everyone(
        dict(tenant),
        now,
        lines,
        tiles,
        [(words, asked[words], tone) for words, tone in MFA_STATES if asked[words]],
        _seen(rows, snap.read_at("users", now)),
        sources=sources,
        shows_findings=findings,
        shows_costs=costs,
    )
    if set(asked) <= {"Unknown"}:
        out.mfa = []
        out.notes.append("Whether people are asked for MFA isn't known.")
    if sees_devices and owned is None:
        out.notes.append("Which device is whose isn't known, because this client has no Intune data.")
    out.tiles = [_look_first(out, snap, now, opens, staff), *tiles]
    left = [what for what, seen in (("Licence costs", costs), ("Devices", sees_devices)) if not seen]
    if left and staff:
        out.notes.append(
            f"{' and '.join(left).capitalize()} are left out, because you can't open the reports they're from."
        )
    elif left and SHARED not in out.notes:
        out.notes.append(SHARED)
    return out


def few(names: Collection[str]) -> str:
    """A person's licences or roles in one line of the PDF."""
    names = list(names)
    return ", ".join(names) if len(names) <= 2 else f"{names[0]} and {len(names) - 1} more"
