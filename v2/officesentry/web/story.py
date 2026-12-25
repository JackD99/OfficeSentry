"""The story of one row, in its details: how long it has been like this, what happened while a policy was off, what came
before and after for the person it's about, and whose network its address is on. And, on a graph, everything else that
happened on the day somebody picked.

For the team only, and read for whoever is asking: ``opens_on`` is asked about every report before it's read, and a
sentence that joins two reports needs both. A report that's closed to them isn't read or counted, beyond a line
that says some of what happened may be in reports they can't open.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from urllib.parse import unquote

from flask import g, url_for

from .. import coverage, events, happenings, networks
from .. import formatting as fmt
from ..collectors.mail_usage import LEGACY_CLIENTS
from ..devices import parse_ts
from ..happenings import DEFAULTS, Found, Happening
from ..reports import rows, story, views
from ..reports.data_reports import DataReport
from ..snapshot import TenantSnapshot
from ..values import as_text
from .access import can, is_staff, opens_on

log = logging.getLogger(__name__)

EACH_SIDE = 6  # events listed before the row, and after it
ON_A_DAY = 12  # and on a day picked on a graph
MOST_GAPS = 3  # times a policy was off
MOST_PEOPLE = 6
LONGEST = timedelta(days=31)  # how much of a time a policy was off is looked through for who got in
MOST_ADDRESSES = 5
# How many days back some reports go: what Microsoft lists, or what's kept of it.
REACH = {"legacy-auth": 30, "quarantine": 30, "security-alerts": 30, "email-threats": 90, "risk-detections": 90}
A_TIME = re.compile(r"\d{4}-\d\d-\d\d[ T]\d\d:\d\d")
ADDRESS = ("IP address", "IP addresses")
CHANGES = "admin-activity"


@dataclass
class Off:
    """A time a policy was off."""

    words: str  # "Off from 3 to 10 Dec 2026 (6 days). It's back on."
    by: str = ""
    got_in: str = ""  # "One person signed in 3 times with an old protocol meanwhile."
    people: list[str] = field(default_factory=list)
    note: str = ""


@dataclass
class Around:
    """What happened to a person in the days either side of the row."""

    at: str
    before: list[Happening]
    meanwhile: list[Happening]  # known to the day or the night, so before the row or after it
    after: list[Happening]
    more: int  # how many of both aren't listed
    looked: Looked
    page: str = ""  # the person's page, which lists 90 days


@dataclass
class Story:
    how_long: list[story.HowLong] = field(default_factory=list)
    note: str = ""  # said once, when it's the same for each of them
    off: list[Off] = field(default_factory=list)
    policy: str = ""
    networks: list[tuple[str, str]] = field(default_factory=list)  # an address and whose network it's on
    around: Around | None = None


@dataclass
class OtherEvents:
    """What else happened on a day."""

    events: list[Happening]
    more: int
    looked: Looked


def strips(tenant, report: DataReport, as_of, drawn: bool = False) -> DataReport:
    """The report with a year of each policy on Conditional Access coverage, for one of the team."""
    if is_staff() and report.key == story.POLICIES[0] and not report.unavailable:
        snap = TenantSnapshot(g.db, tenant, as_of=as_of)
        try:
            story.add_strips(report, snap, opens_on(tenant["id"]), drawn)
        except Exception:  # the policies as they are now are the report; their past mustn't take it away
            log.exception("The last 12 months of the policies of tenant %s can't be read", tenant["id"])
    return report


def tell(tenant, row: rows.Details | None, as_of=None) -> None:
    """Give a row its story, for its details (``_story.html``)."""
    if row is not None:
        row.story = shown(tenant, row, as_of)


def shown(tenant, row: rows.Details | None, as_of=None) -> Story | None:
    """What a row's details add for the team, or None when there's nothing to say."""
    if row is None or row.section is None or not is_staff():
        return None
    tid = tenant["id"]
    snap, opens = TenantSnapshot(g.db, tenant, as_of=as_of), opens_on(tid)
    until = parse_ts(snap.as_of) or datetime.now(UTC)
    at = next((i for i, cells in enumerate(row.section.rows) if cells is row.cells), None)
    if at is None:
        return None
    report = row.section.part or row.report
    out = Story()
    for part in (_how_long, _off, _around, _networks):
        try:
            part(out, snap, opens, until, report, row, at)
        except Exception:  # one part's odd data doesn't take the details away
            log.exception("%s of a row of %s for tenant %s failed", part.__name__, report, tid)
    return out if out.how_long or out.off or out.around or out.networks else None


def lasting(tenant, kind: str, object_id: str) -> Story | None:
    """How long the thing a page is about has been the way it is, for the team."""
    if not is_staff():
        return None
    snap, out = TenantSnapshot(g.db, tenant), Story()
    try:
        out.how_long = story.lasting(snap, opens_on(tenant["id"]), kind, object_id, datetime.now(UTC))
    except Exception:
        log.exception("How long a %s of tenant %s has been like this can't be read", kind, tenant["id"])
    _once(out)
    return out if out.how_long else None


def _how_long(out: Story, snap, opens, until, report, row, at) -> None:
    out.how_long = story.how_long(snap, report, row.section, at, until)
    _once(out)


def _once(out: Story) -> None:
    """Say what's the same for each of them once."""
    notes = {h.note for h in out.how_long}
    if len(out.how_long) > 1 and len(notes) == 1:
        out.note = notes.pop()
        for h in out.how_long:
            h.note = ""


# -- While it was off ------------------------------------------------------------------------------------------------


def _off(out: Story, snap, opens, until, report, row, at) -> None:
    which = _policy_of(snap, opens, until, report, row)
    if which is None:
        return
    policy_id, name, changed = which
    logged = story.logged(snap, opens, until).get(policy_id, [])
    if policy_id == DEFAULTS:
        past = story.security_defaults(snap, until, logged)
    else:
        past = story.policies(snap, [policy_id], until, {policy_id: logged})[policy_id]
    gaps = story.ended(past, until - story.YEAR)
    if changed is not None:  # a change on Admin activity: the time it started or ended
        gaps = [s for s in gaps if changed in (s.at, getattr(story.back(past, s), "at", None))]
    out.policy = name
    out.off = [_gap(snap, opens, until, policy_id, past, s) for s in gaps[:MOST_GAPS]]


def _policy_of(snap, opens, until, report, row) -> tuple[str, str, datetime | None] | None:
    """(a policy's ID, its name, when it was changed) for a row that is a policy or a change that turned one on or off,
    for whoever can open both reports."""
    if (report, row.section.title) == story.POLICIES:
        return (str(row.key), str(row.cells[0]), None) if row.key else None
    if report != CHANGES or not opens(CHANGES) or not opens(story.POLICIES[0]):
        return None
    cells = dict(zip(row.section.columns, row.cells, strict=False))
    when, target = str(cells.get("When (UTC)", ""))[:16], str(cells.get("Target", ""))
    for policy_id, changes in story.logged(snap, opens, until).items():
        for c in changes:
            if f"{c.at:%Y-%m-%d %H:%M}" == when.replace("T", " ") and (policy_id == DEFAULTS or c.name in target):
                return policy_id, c.name or DEFAULTS, c.at
    return None


def _gap(snap, opens, until: datetime, policy_id: str, past: story.Past, gap: story.Spell) -> Off:
    back = story.back(past, gap)
    end = back.at if back else until
    state = {story.REPORT_ONLY: "Report-only", story.OFF: "Off"}.get(gap.state, "Deleted")
    now = "It's back on." if past.now.state == story.ON else "It came back on, but isn't on now."
    if back is None:
        words = f"{state} since {_moment(gap)} ({story.long(gap.at, until)}). It isn't back on."
    elif gap.exact and back.exact:
        words = f"{state} from {_moment(gap)} to {_moment(back)} ({story.long(gap.at, end)}). {now}"
    else:  # a nightly read only shows which days it can have been
        words = f"{state} for some or all of {happenings.days(gap.since, back.at)}. {now}"
    who = [f"Turned off by {gap.by}" if gap.by else "", f"back on by {back.by}" if back and back.by else ""]
    by = ", ".join(w for w in who if w)
    out = Off(words, f"{by[:1].upper()}{by[1:]}." if by else "")
    if policy_id != DEFAULTS:
        # Only while it's known to have been off: from the first read that found it so, to the last.
        last = end if back is None or back.exact else back.since
        _who_got_in(out, snap, opens, story.policy_then(snap, policy_id, gap.since or gap.at), gap.at, last)
    return out


def _times(n: int) -> str:
    return {1: "once", 2: "twice"}.get(n, f"{n:,} times")


def _moment(spell: story.Spell) -> str:
    return fmt.when(spell.at) if spell.exact else fmt.day(spell.at)


def _who_got_in(out: Off, snap, opens, policy: dict | None, start: datetime, end: datetime) -> None:
    """Who the policy covers and signed in the way it stops, where that's exact: one that blocks the old protocols
    outright, or asks for MFA in every app."""
    if policy is None or end <= start:
        return
    if coverage.blocks_legacy(policy):
        report, how, ask = "legacy-auth", "with an old protocol", {"clients": LEGACY_CLIENTS}
    elif coverage.requires_mfa_everywhere(policy) and not coverage.excluded_apps(policy):
        report, how, ask = "sign-ins", "without being asked for MFA", {"no_mfa": True}
    else:
        return
    if not opens(report):
        return
    tid, directory = snap.tenant["id"], coverage.directory(snap)
    if directory is None:
        return
    begin = max(start, end - LONGEST)
    lost = events.coverage(snap.conn, tid, "signins").missing(int(begin.timestamp()), int(end.timestamp()))
    unread = sum(hi - lo for lo, hi in lost)
    if unread >= int(end.timestamp()) - int(begin.timestamp()):
        out.note = "There's no sign-in log for then, so who signed in isn't known."
        return
    types = {u["_id"]: u.get("userType") for u in snap.objects("users", "user") or []}
    people: dict[str, list[events.Entrance]] = {}
    for one in events.entrances(snap.conn, tid, begin, end, **ask):
        guest = "#EXT#" in one.user.upper()
        kind = types.get(one.user_id) or ("Guest" if guest else "Member")
        if coverage.applies(policy, one.user_id or "", kind, directory):
            people.setdefault(one.user or one.user_id or "", []).append(one)
    when = "meanwhile" if begin == start else f"in the last {LONGEST.days} days of it"
    total = sum(o.count for found in people.values() for o in found)
    if not people:
        out.got_in = f"Nobody it covers signed in {how} {when}, in the sign-in log."
    else:
        who = "One person" if len(people) == 1 else f"{len(people):,} people"
        out.got_in = f"{who} it covers signed in {_times(total)} {how} {when}."
        # Each person's sign-ins are the Activity history's to show; the legacy report names them itself.
        named = report == "legacy-auth" or can("reports.activity", tid)
        order = sorted(people.items() if named else [], key=lambda p: -sum(o.count for o in p[1]))
        for name, found in order[:MOST_PEOPLE]:
            by = ", ".join(dict.fromkeys(o.by for o in found if o.by))
            out.people.append(f"{name}: {_times(sum(o.count for o in found))}" + (f", {by}" if by else ""))
        if len(order) > MOST_PEOPLE:
            out.people.append(f"and {len(order) - MOST_PEOPLE:,} more")
    notes = []
    if unread:
        notes.append("Some of the sign-in log for then is missing, so there may be more.")
    if people and "no_mfa" in ask:
        notes.append("Microsoft doesn't ask for MFA in a few of its own apps, whatever a policy says.")
    out.note = " ".join(notes)


# -- Before and after ------------------------------------------------------------------------------------------------


def _moment_of(row: rows.Details) -> datetime | None:
    """When the row happened: the first of its columns with a date and a time."""
    for name, v in zip(row.section.columns, row.cells, strict=False):
        if name.endswith("(UTC)") and A_TIME.match(str(v)):
            return parse_ts(str(v)[:19].replace(" ", "T") + "Z") or parse_ts(str(v)[:16].replace(" ", "T") + ":00Z")
    return None


def _person_of(row: rows.Details, at: int) -> str:
    """The ID of the one person the row is about, "" when it names nobody or several."""
    people = row.section.people
    if len(people) == len(row.section.rows) and people[at]:
        return people[at]
    named = {
        unquote(href.split("?")[0].rsplit("/", 1)[-1])
        for v in row.cells
        if rows.page_kind(href := getattr(v, "page_href", "") or "") == "person"
    }
    return named.pop() if len(named) == 1 else ""


def _around(out: Story, snap, opens, until, report, row, at) -> None:
    moment, person = _moment_of(row), _person_of(row, at)
    if moment is None or not person:
        return
    user = next((u for u in snap.objects("users", "user") or [] if u["_id"] == person), {})
    names = {as_text(user.get(k)).lower() for k in ("userPrincipalName", "mail")} - {""}
    found = happenings.around(snap, opens, happenings.Who(person, frozenset(names)), moment)

    def itself(h: Happening) -> bool:
        return h.report == report and h.exact == happenings.TIME and abs(h.at - moment) < timedelta(minutes=1)

    others = [h for h in found.events if h.earliest <= until and not itself(h)]
    before = [h for h in others if h.latest < moment]
    minute = moment + timedelta(minutes=1)  # a row's time is to the minute
    after = [h for h in others if h.latest >= moment and h.earliest >= minute]
    meanwhile = [h for h in others if h.latest >= moment and h.earliest < minute]
    listed = before[-EACH_SIDE:], meanwhile[:EACH_SIDE], after[:EACH_SIDE]
    if opens("sign-ins"):
        happenings.name_networks(snap.conn, snap.tenant["id"], [h for part in listed for h in part])
    short = _short(snap, until, moment - timedelta(days=happenings.AROUND_DAYS), moment)
    if not others and short:
        return  # it's from too long ago for an empty list to say anything
    page = url_for("people.person", tenant_id=snap.tenant["id"], user_id=person)
    more = len(others) - sum(map(len, listed))
    out.around = Around(fmt.when(moment), *listed, more, looked(found, short), page)


def _short(snap, until: datetime, start: datetime, end: datetime) -> set[str]:
    """What doesn't go back to ``start``, or has a part missing before ``end``, in words."""
    short = {happenings.SOURCES[key].words for key, n in REACH.items() if start < until - timedelta(days=n)}
    log_read = events.coverage(snap.conn, snap.tenant["id"], "signins")
    if log_read.missing(int(start.timestamp()), int(min(end, until - timedelta(days=1)).timestamp())):
        short.add(happenings.SOURCES["sign-ins"].words)
    return short


@dataclass
class Looked:
    """What a list of what happened rests on: a list with nothing in it isn't an all-clear."""

    checked: str = ""  # what was read
    missing: str = ""  # what wasn't, or not for all of that time


ONE = {"sign-ins": "sign-in", "messages quarantined": "message quarantined", "audit log records": "audit log record"}


def looked(found: Found, short: set[str]) -> Looked:
    checked, missing = [], []
    if read := [words for words in found.read if words not in short]:
        checked.append(f"Checked {_list(read)}.")
    if ordinary := [f"{n:,} {ONE.get(what, what) if n == 1 else what}" for what, n in found.counted.items() if n]:
        checked.append(f"Of {_list(ordinary)}, only what stands out is listed.")
    if some := [words for words in found.read if words in short]:
        missing.append(f"What's kept of {_list(some)} doesn't cover all of that time.")
    if found.unread:
        missing.append(f"Couldn't check {_list(found.unread)}.")
    if found.left_out:
        missing.append("Some reports aren't included, because you can't open them for this client.")
    return Looked(" ".join(checked), " ".join(missing))


def _list(words: list[str]) -> str:
    return words[0] if len(words) == 1 else f"{', '.join(words[:-1])} and {words[-1]}"


# -- Whose network ---------------------------------------------------------------------------------------------------


def _networks(out: Story, snap, opens, until, report, row, at) -> None:
    """Whose network each address in the row is on. From the sign-ins that came from it, so only for whoever can open
    them."""
    if not opens("sign-ins"):
        return
    found = [
        ip.strip()
        for name, v in zip(row.section.columns, row.cells, strict=False)
        if name in ADDRESS
        for one in views.values_of(v)
        for ip in one.split(",")
        if ip.strip()
    ][:MOST_ADDRESSES]
    moment = _moment_of(row)
    if not found or moment is None:
        return
    numbers = events.networks_at(snap.conn, snap.tenant["id"], [(moment, ip) for ip in found])
    out.networks = [(ip, n.words) for ip in found if (n := networks.owner(numbers.get(ip)))]


# -- A day on a graph ------------------------------------------------------------------------------------------------


def other_events(snap: TenantSnapshot, on: date, own: str) -> OtherEvents | None:
    """What else happened on a day picked on a graph, in the reports whoever is reading can open. Without ``own``, the
    report it's on, which says its own; and without sign-ins for whoever can't see who they were (Activity history)."""
    tid = snap.tenant["id"]
    may: Callable[[str], bool] = opens_on(tid)
    each = can("reports.activity", tid)
    left_out = False

    def opens(key: str) -> bool:
        nonlocal left_out
        allowed = may(key) and (key != "sign-ins" or each)
        left_out = left_out or (key != own and not allowed)
        return allowed and key != own

    try:
        found = happenings.day(snap, opens, on)
    except Exception:
        log.exception("What else happened on %s for tenant %s can't be read", on, tid)
        return None
    found.left_out = left_out
    rank = {"bad": 0, "warn": 1}
    listed = sorted(found.events, key=lambda h: rank.get(h.tone, 2))[:ON_A_DAY]
    listed.sort(key=lambda h: h.at)
    start = datetime.combine(on, time(), UTC)
    until = parse_ts(snap.as_of) or datetime.now(UTC)
    short = _short(snap, until, start, start + timedelta(days=1))
    return OtherEvents(listed, len(found.events) - len(listed), looked(found, short))
