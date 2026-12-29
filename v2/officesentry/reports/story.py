"""How long something has been the way it is, read from every night's copy of it.

``past`` follows one thing (a device, an account, a Conditional Access policy) through the nights it was read on and
gives its ``Spell``s: how it was, from when, and how exactly that's known. A nightly read can only say that something
changed between two reads. For policies the audit log says when, so its entries are put among them for a reader who can
open Admin activity.

What a row's details, the strip on Conditional Access coverage and evidence packs say is made here, so they always
agree. The rules: a night that wasn't read says nothing, something that's missing from a read that wasn't complete
hasn't gone, and how far back the reads go is said wherever it matters.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from urllib.parse import unquote

from .. import devices, dnscheck, state_history
from .. import formatting as fmt
from ..checks.groups import group_owner_problem
from ..devices import parse_ts
from ..happenings import DEFAULTS, Logged, days, held_role, switches
from ..mailflow import mailbox_forwarding
from ..snapshot import TenantSnapshot
from ..text import plural
from . import all_users
from .data_reports import COMPLIANCE, DataReport, Section
from .views import values_of

YEAR = timedelta(days=365)
A_NIGHT = timedelta(days=2)  # reads further apart than this left a night out
GONE = ""  # it wasn't there


@dataclass
class Spell:
    """A stretch when something was one way."""

    state: str
    at: datetime  # when it became so, or the first read that found it so
    since: datetime | None  # the last read that found it otherwise; None when it was so from the first read
    exact: bool = False  # ``at`` is when it happened, from the audit log
    by: str = ""  # and who did it


@dataclass
class Past:
    spells: list[Spell] = field(default_factory=list)  # oldest first, each until the next one starts
    reads: list[datetime] = field(default_factory=list)  # the reads that said how it was

    @property
    def now(self) -> Spell:
        return self.spells[-1]

    def end(self, spell: Spell) -> Spell | None:
        """The spell after this one."""
        at = next(i for i, s in enumerate(self.spells) if s is spell)
        return self.spells[at + 1] if at + 1 < len(self.spells) else None


def past(
    conn,
    tenant_id: int,
    collector: str,
    kind: str,
    value: str,
    read: Callable[[Sequence[dict]], str | None],
    *,
    field: str = "",
    until: datetime,
    logged: Iterable[Logged] = (),
    states: dict[str | None, str] | None = None,
    reads: _Reads | None = None,
) -> Past:
    """The past of the object whose ID is ``value``, or of those whose ``field`` is. ``read`` says how it was from what
    a read held of it (never nothing: that's ``GONE``), None when that read didn't know. ``logged`` with ``states``, the
    words for what the log says, puts the audit log's times among the reads."""
    reads = reads or _Reads(conn, tenant_id, collector, kind)
    seen: list[tuple[datetime, str, bool, str]] = []
    logged = [e for e in logged if e.at <= until]
    for run_id, finished, held in state_history.over_time(conn, tenant_id, collector, kind, field, value):
        at = parse_ts(finished)
        if at is None or at > until:
            continue
        started = reads.started.get(run_id, at)
        if any(started <= e.at <= at for e in logged):
            continue  # it changed while this was being read, so which of the two it found isn't known
        if held:
            state = read([{"_id": oid} | data for oid, data in held.items()])
        else:
            state = GONE if reads.complete(run_id) else None
        if state is not None:
            seen.append((at, state, False, ""))
    if not seen:
        return Past()
    out = Past(reads=[at for at, *_ in seen])
    seen += [(e.at, (states or {}).get(e.state, GONE), True, e.by) for e in logged if e.at > seen[0][0]]
    before = None
    for at, state, exact, by in sorted(seen, key=lambda s: s[0]):
        if not out.spells or out.now.state != state:
            out.spells.append(Spell(state, at, before, exact, by))
        before = at
    return out


class _Reads:
    """A data source's reads: when each started, and which held every object of a kind there was."""

    def __init__(self, conn, tenant_id: int, collector: str, kind: str):
        self.conn, self.tenant_id, self.collector, self.kind = conn, tenant_id, collector, kind
        self.started: dict[int, datetime] = {}
        self.whole: set[int] = set()
        self.known: dict[int, bool] = {}
        sql = (
            "SELECT id, started_at, finished_at, status = 'succeeded' AND NOT truncated AS whole FROM runs"
            " WHERE tenant_id = ? AND collector = ? AND finished_at IS NOT NULL"
        )
        for r in conn.execute(sql, (tenant_id, collector)):
            if at := parse_ts(r["started_at"]) or parse_ts(r["finished_at"]):
                self.started[r["id"]] = at
            if r["whole"]:
                self.whole.add(r["id"])

    def complete(self, run_id: int) -> bool:
        """Whether something this read doesn't have wasn't there. A read with none of its kind at all may be one that
        couldn't be made (no licence, no permission), except where the count that goes with it says there were none."""
        if run_id not in self.known:
            self.known[run_id] = run_id in self.whole and (self._any(run_id) or self._none(run_id))
        return self.known[run_id]

    def _any(self, run_id: int) -> bool:
        kept = self.conn.execute(
            "SELECT 1 FROM state_versions v JOIN state_series s ON s.id = v.series_id WHERE s.tenant_id = ?"
            " AND s.collector = ? AND s.kind = ? AND v.from_run <= ? AND (v.to_run IS NULL OR v.to_run > ?) LIMIT 1",
            (self.tenant_id, self.collector, self.kind, run_id, run_id),
        ).fetchone()
        sql = "SELECT 1 FROM objects WHERE run_id = ? AND kind = ? LIMIT 1"
        return kept is not None or self.conn.execute(sql, (run_id, self.kind)).fetchone() is not None

    def _none(self, run_id: int) -> bool:
        if self.kind != "ca_policy":
            return False
        sql = "SELECT 1 FROM metrics WHERE tenant_id = ? AND run_id = ? AND key = 'ca.policies_total' AND value = 0"
        return self.conn.execute(sql, (self.tenant_id, run_id)).fetchone() is not None


def nights(reads: list[datetime], start: datetime, end: datetime) -> tuple[int, int]:
    """(how many days it was read on, of how many) from ``start``, or from the first read if that's later."""
    read = {at.date() for at in reads if at >= start}
    if not read:
        return 0, 0
    first = max(min(reads).date(), start.date())
    return len(read), (end.date() - first).days + 1


def long(start: datetime, end: datetime) -> str:
    """How long that is: "7 days", "11 months"."""
    n = round((end - start) / timedelta(days=1))
    if n < 1:
        return "less than a day"
    return plural(n, "day") if n < 61 else plural(int(n / 30.44), "month")


# -- A fact in a row -------------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Fact:
    """Something a report's row says that has a history: which cell says it, and how to read it from a night's copy.
    ``read`` gives the cell's own words, so a row that says something else isn't given another thing's past."""

    tables: tuple[tuple[str, str], ...]  # (report, table)
    column: str
    collector: str
    kind: str
    read: Callable[[Sequence[dict]], str | None]
    label: str = ""  # what it's called, when that isn't the column's name
    by: str = "key"  # where its ID is: the row's "key", the "page" its first cell opens, its "name" or its "person"
    field: str = ""  # the stored field that has the ID, when it isn't the object's own


def _one(read: Callable[[dict], object]) -> Callable[[Sequence[dict]], str | None]:
    def words(held: Sequence[dict]) -> str | None:
        said = read(held[0])
        return ("Yes" if said else "No") if isinstance(said, bool) else said or None

    return words


def _domain(area: str) -> Callable[[Sequence[dict]], str | None]:
    def words(held: Sequence[dict]) -> str | None:
        said = dnscheck.summary(dnscheck.DomainHealth.from_dict(held[0]))[area]
        return None if said == dnscheck.UNKNOWN else said

    return words


def _is(field_: str, yes: str, no: str) -> Callable[[Sequence[dict]], str | None]:
    return _one(lambda d: {True: yes, False: no}.get(d.get(field_)) if isinstance(d.get(field_), bool) else None)


_UNKNOWN_COMPLIANCE = frozenset({None, "", "unknown", "configManager"})


def _compliance(d: dict) -> str | None:
    state = d.get("complianceState")
    return None if state in _UNKNOWN_COMPLIANCE else COMPLIANCE.get(state, state)


def _disk(yes: str, no: str) -> Callable[[Sequence[dict]], str | None]:
    encrypted = _is("isEncrypted", yes, no)
    return lambda held: encrypted(held) if devices.is_computer(held[0]) else None


_mfa = _is("isMfaRegistered", "Yes", "No")
_allowed = _is("accountEnabled", all_users.ALLOWED, all_users.BLOCKED)
_forwards_to = _one(lambda m: mailbox_forwarding(m) or "Nowhere")
_DEVICE = ("devices", "managed_device")
_ANTIVIRUS = (("laptop-protection", "Every computer"),), ("device_health", "antivirus_state")
_SHARED = (("shared-mailboxes", "Shared and resource mailboxes"),)

FACTS = (
    Fact((("devices", "Managed devices"),), "Compliance", *_DEVICE, _one(_compliance)),
    Fact((("devices", "Managed devices"),), "Encrypted", *_DEVICE, _disk("Yes", "No")),
    Fact((("devices", "Needs attention"),), "Problems", *_DEVICE, _one(_compliance), "Compliance"),
    Fact((("devices", "Needs attention"),), "Problems", *_DEVICE, _disk("Encrypted", "Not encrypted"), "Disk"),
    Fact(_ANTIVIRUS[0], "Antivirus on", *_ANTIVIRUS[1], _is("enabled", "Yes", "No")),
    Fact(_ANTIVIRUS[0], "Real-time protection", *_ANTIVIRUS[1], _is("realTime", "On", "Off")),
    Fact(_ANTIVIRUS[0], "Tamper protection", *_ANTIVIRUS[1], _is("tamper", "On", "Off")),
    Fact((("mfa", "Accounts with a gap"),), "MFA set up", "mfa_registration", "mfa_registration", _mfa),
    Fact((("all-users", all_users.EVERY),), "Sign-in", "users", "user", _allowed),
    Fact(_SHARED, "Sign-in allowed", "users", "user", _is("accountEnabled", "Yes", "No"), by="page"),
    Fact(
        (("mailboxes", "Forwarding"),),
        "Forwards to",
        "mailboxes",
        "mailbox",
        _forwards_to,
        by="name",
        field="PrimarySmtpAddress",
    ),
    Fact((("groups", "Needs attention"),), "Problem", "groups", "group", _one(group_owner_problem), by="page"),
    *(
        Fact((("domains", "Domains"),), area, "domain_health", "domain", _domain(area), by="name")
        for area in ("SPF", "DMARC", "DKIM")
    ),
)
# What the page of a person, device, mailbox or group says the same about: their rows open that page, not details.
# Each with the report it's from, which the reader has to be able to open.
ON_PAGES: dict[str, tuple[tuple[str, str, str, str, Callable[[Sequence[dict]], str | None]], ...]] = {
    "device": (
        ("devices", "Compliance", *_DEVICE, _one(_compliance)),
        ("devices", "Encrypted", *_DEVICE, _disk("Yes", "No")),
        ("laptop-protection", "Antivirus on", *_ANTIVIRUS[1], _is("enabled", "Yes", "No")),
        ("laptop-protection", "Real-time protection", *_ANTIVIRUS[1], _is("realTime", "On", "Off")),
    ),
    "person": (
        ("all-users", "Sign-in", "users", "user", _allowed),
        ("mfa", "MFA set up", "mfa_registration", "mfa_registration", _mfa),
    ),
    "mailbox": (("mailboxes", "Forwards to", "mailboxes", "mailbox", _forwards_to),),
    "group": (("groups", "Owners", "groups", "group", _one(group_owner_problem)),),
}
ADMINS = (("admins", "Privileged role holders"), ("admins", "Other roles"))
POLICIES = ("conditional-access", "Policies")


@dataclass
class HowLong:
    label: str
    words: str  # "Not compliant since 24 Dec 2026 (7 days)"
    note: str = ""  # what it was before, and how exactly that's known


def _lead(row: list) -> object:
    return row[0] if row else ""


def _id_of(fact: Fact, section: Section, at: int) -> str:
    row = section.rows[at]
    if fact.by == "key":
        return str(section.keys[at]) if len(section.keys) == len(section.rows) else ""
    if fact.by == "page":
        href = getattr(_lead(row), "page_href", "") or ""
        return unquote(href.split("?")[0].rsplit("/", 1)[-1])
    return str(_lead(row))


def _cell(section: Section, at: int, column: str) -> list[str]:
    if column not in section.columns:
        return []
    return [str(v) for v in values_of(section.rows[at][section.columns.index(column)])]


def how_long(snap: TenantSnapshot, report: str, section: Section, at: int, until: datetime) -> list[HowLong]:
    """How long the row at ``at`` has been saying what it says, for each thing it says that has a history."""
    out = []
    tid = snap.tenant["id"]
    for fact in FACTS:
        said = _cell(section, at, fact.column) if (report, section.title) in fact.tables else []
        value = _id_of(fact, section, at) if said else ""
        if not value:
            continue
        found = past(
            snap.conn, tid, fact.collector, fact.kind, value, fact.read, field=fact.field, until=_read_by(snap, until)
        )
        if found.spells and found.now.state in said:
            out.append(_how_long(fact.label or fact.column, found, until))
    if (report, section.title) in ADMINS:
        out += _roles(snap, section, at, until)
    return out


def _read_by(snap: TenantSnapshot, until: datetime) -> datetime:
    """A past day's page holds what had been read by then."""
    return parse_ts(snap.as_of) or until


def lasting(
    snap: TenantSnapshot, opens: Callable[[str], bool], kind: str, object_id: str, until: datetime
) -> list[HowLong]:
    """The same for the page of a person, device, mailbox or group."""
    out = []
    for report, label, collector, stored, read in ON_PAGES.get(kind, ()):
        latest = parse_ts(run["finished_at"]) if (run := snap.runs.get(collector)) else None
        if latest is None or not opens(report):
            continue
        found = past(snap.conn, snap.tenant["id"], collector, stored, object_id, read, until=_read_by(snap, until))
        # Only what's known now: a page doesn't say how long for something the last read couldn't tell.
        if found.reads and found.reads[-1] == latest and found.now.state not in (GONE, "Nowhere"):
            out.append(_how_long(label, found, until))
    if kind == "person" and opens("admins"):
        held = {held_role(r) for r in snap.objects("admin_roles", "role_assignment") or [] if _whose(r) == object_id}
        out += [h for role in sorted(held) if (h := _role(snap, object_id, role, until))]
    return out


def _whose(assignment: dict) -> object:
    return assignment.get("principalId")


def _roles(snap: TenantSnapshot, section: Section, at: int, until: datetime) -> list[HowLong]:
    """How long somebody has held each of their admin roles."""
    who = str(section.keys[at]) if len(section.keys) == len(section.rows) else ""
    roles = _cell(section, at, "Roles") if who else []
    return [h for role in roles if (h := _role(snap, who, role, until))]


def _role(snap: TenantSnapshot, who: str, role: str, until: datetime) -> HowLong | None:
    def holds(held: Sequence[dict]) -> str:
        return "Held" if any(held_role(r) == role for r in held) else GONE

    source, tid, to = ("admin_roles", "role_assignment"), snap.tenant["id"], _read_by(snap, until)
    found = past(snap.conn, tid, *source, who, holds, field="principalId", until=to)
    return _how_long(role, found, until, gone="Not held") if found.spells and found.now.state else None


def _how_long(label: str, found: Past, until: datetime, gone: str = "Not there") -> HowLong:
    now = found.now
    words = {GONE: gone}
    first, for_ = now.since is None, long(now.at, until)
    since = f"since {fmt.day(now.at)} or earlier" if first else _since(now)
    said = f"{words.get(now.state, now.state)} {since}"
    if not since.endswith("earlier"):
        said += f" ({for_})"
    elif until - now.at >= timedelta(days=1):  # "at least less than a day" says nothing
        said += f" (at least {for_})"
    if first:
        return HowLong(label, said, f"It was already like this when Office Sentry first looked.{_kept(found, until)}")
    notes = []
    before = found.spells[-2].state
    notes.append(f"{words.get(before, before)} before that.")
    if not now.exact:
        notes.append(f"It changed between {_read_days(now.since, now.at)}.")
    earlier = [s for s in found.spells[:-1] if s.state == now.state]
    if earlier:
        then = earlier[-1]
        more = f", and {plural(len(earlier) - 1, 'other time')} before that" if len(earlier) > 1 else ""
        notes.append(f"It was also like this from {days(then.at, found.end(then).at)}{more}.")
    return HowLong(label, said, " ".join(notes) + _kept(found, until))


def _kept(found: Past, until: datetime) -> str:
    """How many of the days since were read, when some weren't."""
    read, of = nights(found.reads, found.now.at, until)
    return f" Read on {read:,} of the {of:,} days since." if of - read > 1 else ""


def _read_days(first: datetime, last: datetime) -> str:
    if fmt.local(first).date() == fmt.local(last).date():
        return f"{fmt.when(first)} and {fmt.when(last)}"
    return days(first, last, "and")


def _since(spell: Spell) -> str:
    """ "since 24 Dec 2026"; "or earlier" when the nights before it weren't read."""
    wide = not spell.exact and spell.since is not None and spell.at - spell.since > A_NIGHT
    return f"since {fmt.day(spell.at)}" + (" or earlier" if wide else "")


# -- In place, the last 12 months ------------------------------------------------------------------------------------

SOURCE = "conditional_access"
ON, REPORT_ONLY, OFF = "On", "Report-only", "Off"
STATES: dict[str | None, str] = {
    "enabled": ON,
    "enabledForReportingButNotEnforced": REPORT_ONLY,
    "disabled": OFF,
    None: GONE,
}
COLUMN = "In place, last 12 months"
KEY = "In the strips, solid is on, faint is report-only, empty is off or not there yet, and grey wasn't read."
SHORT = timedelta(days=31)  # off for longer than this and it wasn't on "except" for that


class Strip(str):
    """What a policy's last 12 months were, in words, with them drawn (``bar``) for a page."""

    bar: str  # an SVG made of numbers alone

    def __new__(cls, words: str, bar: str):
        made = super().__new__(cls, words)
        made.bar = bar
        return made


def _state(held: Sequence[dict]) -> str | None:
    return STATES.get(held[0].get("state"))


def policies(snap: TenantSnapshot, ids: Iterable[str], until: datetime, logged: dict[str, list[Logged]]) -> dict:
    """The past of each policy, by ID."""
    conn, tid, to = snap.conn, snap.tenant["id"], _read_by(snap, until)
    reads = _Reads(conn, tid, SOURCE, "ca_policy")
    same = {"until": to, "states": STATES, "reads": reads}
    return {i: past(conn, tid, SOURCE, "ca_policy", i, _state, logged=logged.get(i, ()), **same) for i in ids}


def security_defaults(snap: TenantSnapshot, until: datetime, logged: Iterable[Logged] = ()) -> Past:
    """The past of security defaults."""
    on = lambda held: {True: ON, False: OFF}.get(held[0].get("isEnabled"))  # noqa: E731
    kind = "security_defaults"  # and the ID of the one there is
    to = _read_by(snap, until)
    return past(snap.conn, snap.tenant["id"], SOURCE, kind, kind, on, until=to, logged=logged, states=STATES)


def policy_then(snap: TenantSnapshot, policy_id: str, at: datetime) -> dict | None:
    """A policy as it was last read by then."""
    copies = state_history.over_time(snap.conn, snap.tenant["id"], SOURCE, "ca_policy", "", policy_id)
    held = [d[policy_id] for _, read, d in copies if policy_id in d and (when := parse_ts(read)) and when <= at]
    return held[-1] if held else None


def logged(snap: TenantSnapshot, opens: Callable[[str], bool] | None, until: datetime) -> dict[str, list[Logged]]:
    """When the audit log says each policy was turned on and off, for whoever can open Admin activity. ``opens`` None:
    a copy that's sent, which goes by the nightly reads."""
    if opens is None or not opens("admin-activity"):
        return {}
    return switches(snap, until - YEAR - A_NIGHT, until)


def _breaks(found: Past, start: datetime) -> tuple[Spell, list[Spell]]:
    """Where the time it has been on began, and the times since that it wasn't, when they were short."""
    began, gaps = found.now, []
    spells = found.spells
    i = len(spells) - 1
    while i >= 2 and spells[i - 2].state == ON and began.at > start:
        gap = spells[i - 1]
        if (gap.since or gap.at) < start or began.at - gap.at > SHORT:
            break
        gaps.insert(0, gap)
        i -= 2
        began = spells[i]
    return began, gaps


def _gap(found: Past, gap: Spell) -> str:
    """When it was off: "3 to 10 Dec 2026" from the log, "some or all of 4 to 9 Dec 2026" from nightly reads."""
    back = found.end(gap)
    first = gap.at if gap.exact else gap.since or gap.at
    said = days(first, back.at)
    whole = gap.exact and back.exact and fmt.local(first).date() != fmt.local(back.at).date()
    return (said if whole else f"some or all of {said}") + (" (report-only)" if gap.state == REPORT_ONLY else "")


def in_place(found: Past, until: datetime) -> str:
    """A policy's last 12 months in words: "On since 7 Jun 2026, except 3 to 10 Dec 2026"."""
    if not found.spells:
        return ""
    start, now = until - YEAR, found.now
    if now.state != ON:
        said = {REPORT_ONLY: REPORT_ONLY, OFF: OFF}.get(now.state, "Not there")
        words = f"{said} {_from(now, start)}"
        if len(found.spells) > 1 and found.spells[-2].state == ON and now.at > start:
            words += ", on before that"
        return words
    began, gaps = _breaks(found, start)
    words = f"On {_from(began, start)}"
    if len(gaps) > 2:
        return f"{words}, except {len(gaps)} times, the last {_gap(found, gaps[-1])}"
    return words + (f", except {' and '.join(_gap(found, g) for g in gaps)}" if gaps else "")


def _from(spell: Spell, start: datetime) -> str:
    if spell.at <= start:
        return "for all of the last 12 months"
    if spell.since is None:
        return f"since our records began, {fmt.day(spell.at)}"
    return _since(spell)


def bar(found: Past, until: datetime) -> str:
    """The 12 months drawn, a unit a day: how it was, and grey where nothing was read for more than a night."""
    start, total = until - YEAR, YEAR / timedelta(days=1)
    names = {ON: "on", REPORT_ONLY: "report"}
    # In the drawing for a PDF, which report.css doesn't reach inside; a browser uses the stylesheet's.
    paint = {"on": 'fill="#2a78d6"', "report": 'fill="#2a78d6" fill-opacity=".35"', "unread": 'fill="#dfe3e9"'}
    parts: list[str] = []

    def draw(first: datetime, last: datetime, name: str) -> None:
        x = max((first - start) / timedelta(days=1), 0)
        wide = min((last - start) / timedelta(days=1), total) - x
        if wide > 0:
            parts.append(
                f'<rect class="{name}" x="{x:.1f}" y="0" width="{max(wide, 1.5):.1f}" height="8" {paint[name]}/>'
            )

    if found.reads:
        draw(start, found.reads[0], "unread")
    for spell in found.spells:
        after = found.end(spell)
        if name := names.get(spell.state):
            draw(spell.at, after.at if after else until, name)
    for one, two in zip(found.reads, [*found.reads[1:], until], strict=True):
        if two - one > A_NIGHT:
            draw(one, two, "unread")
    return (
        f'<svg class="in-place" viewBox="0 0 {total:.0f} 8" preserveAspectRatio="none" aria-hidden="true"'
        f' xmlns="http://www.w3.org/2000/svg">{"".join(parts)}</svg>'
    )


def read_on(found: Iterable[Past], until: datetime) -> str:
    """ "Read on 351 of the last 365 days.", from the policy with the longest past."""
    reads = max((p.reads for p in found), key=len, default=[])
    read, of = nights(reads, until - YEAR + timedelta(days=1), until)
    if not read:
        return ""
    if of >= YEAR.days:
        return f"The policies were read on {'each' if read >= of else f'{read:,}'} of the last {YEAR.days} days."
    since = f"since our records began, {fmt.day(min(reads))}"
    return f"The policies were read {'every day' if read >= of else f'on {read:,} of the {of:,} days'} {since}."


def add_strips(report: DataReport, snap: TenantSnapshot, opens: Callable[[str], bool] | None, drawn: bool) -> None:
    """Give the Policies table of Conditional Access coverage its last 12 months. ``drawn``: for a page."""
    section = next((s for s in report.sections if (report.key, s.title) == POLICIES), None)
    if section is None or not section.rows or len(section.keys) != len(section.rows) or COLUMN in section.columns:
        return
    until = parse_ts(snap.as_of) or report.generated_at
    found = policies(snap, section.keys, until, logged(snap, opens, until))
    place = section.columns.index("State") + 1  # beside how it is now, and among the first few a phone shows
    section.columns = [*section.columns[:place], COLUMN, *section.columns[place:]]
    section.was = [{i + (i >= place): v for i, v in was.items()} for was in section.was]
    for key, row in zip(section.keys, section.rows, strict=True):
        words = in_place(found[key], until)
        row.insert(place, Strip(words, bar(found[key], until)) if words else "Not known")
    said = [section.intro, read_on(found.values(), until), KEY if drawn else ""]
    section.intro = " ".join(s for s in said if s)


@dataclass
class InPlace:
    """One policy's 12 months, for an evidence pack."""

    name: str
    words: str
    bar: str


@dataclass
class AllYear:
    policies: list[InPlace]
    read: str
    key: str = KEY


def all_year(snap: TenantSnapshot, until: datetime, wanted: Callable[[dict], bool]) -> AllYear | None:
    """The 12 months of the policies ``wanted`` picks, and of security defaults when they're on. From the nightly
    reads alone, so the pack says the same to everyone it's given to."""
    found = [p for p in snap.objects(SOURCE, "ca_policy") or [] if wanted(p)]
    pasts = policies(snap, [p["_id"] for p in found], until, {})
    out = []
    for p in sorted(found, key=lambda p: str(p.get("displayName") or "").lower()):
        one = pasts[p["_id"]]
        was_on = any(s.state == ON and ((e := one.end(s)) is None or e.at > until - YEAR) for s in one.spells)
        if was_on and (words := in_place(one, until)):
            out.append(InPlace(p.get("displayName") or "A policy", words, bar(one, until)))
    for d in snap.objects(SOURCE, "security_defaults") or []:
        if d.get("isEnabled") is True:
            one = pasts[DEFAULTS] = security_defaults(snap, until)
            if words := in_place(one, until):
                out.append(InPlace(DEFAULTS, words, bar(one, until)))
    note = " Each date is when a change was first read, which can be the day after it was made."
    return AllYear(out, read_on(pasts.values(), until) + note) if out else None


def ended(found: Past, start: datetime) -> list[Spell]:
    """The times since ``start`` that something was off after having been on, newest first."""
    out = [s for a, s in zip(found.spells, found.spells[1:], strict=False) if a.state == ON and s.state != ON]
    return [s for s in reversed(out) if (e := back(found, s)) is None or e.at >= start]


def back(found: Past, gap: Spell) -> Spell | None:
    """When it was on again, whatever it was in between."""
    at = next(i for i, s in enumerate(found.spells) if s is gap)
    return next((s for s in found.spells[at + 1 :] if s.state == ON), None)
