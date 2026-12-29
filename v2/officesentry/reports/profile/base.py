"""What every part of a person's page is built from: ``Person`` (the account and the ways other
data names it), ``Part``, ``Profile`` and the ``@part(order, key, title)`` registry.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from functools import cached_property

from ... import adminactivity, devices, outsiders
from ...findings import outstanding
from ...happenings import Happening
from ...licences import is_stale
from ...severity import SEVERITY_RANK  # noqa: F401
from ...snapshot import TenantSnapshot
from ...text import verb
from .. import data_reports
from ..data_reports import (
    DataReport,
    Highlight,
    Opens,
    Section,
    everything,
    link_pages,
    link_people,
    page_index,
    people_index,
)
from ..identity_reports import _roles
from ..monthly_review import setting

# In a page's downloads, for someone who can't open findings on this client: true whether there are any or not.
FINDINGS_CLOSED = "Whoever downloaded this can't open findings for this client, so they aren't included."
# These pages show what an account, mailbox, group or site is and has to whoever opens them. What they repeat from a
# log or from a scan of files (sign-ins, admin changes, the audit log, shared files) also takes the report it's from.
# Said whether there was anything or not, and without naming the report: a client's people read it too.
CLOSED = "Left out here: what comes from a report that whoever opened this can't open for this client."
# What a licence costs is only for whoever can open a report of what licences cost.
COSTS_IN = ("licences", "subscriptions")
ATTENTION_CLOSED = "None in what you can open"


def nothing_new(still_open: str) -> str:
    """What "Needs attention" says when only findings from before are left (``findings.outstanding``)."""
    return f"Nothing new stands out in the data last read, but {still_open}." if still_open else ""


INACTIVE_DAYS = 90
NOT_KNOWN = "Not known"
# Summaries that don't mean there's nothing.
NOT_ALL = "Not all checked"
UNSURE = (NOT_KNOWN, NOT_ALL, "Not read", "Not checked", "No site found", "Group not found")
HISTORY_LIMIT = 60
SIGNIN_HISTORY_DAYS = 365  # months shown under Sign-in history


@dataclass
class Attention:
    severity: str  # critical | high | medium | low
    text: str
    part: str = ""  # key of the part with the detail, for the page's anchor link
    todo: str = ""  # what to do about it: often the last words of ``text`` already
    report: str = ""  # the report that says it, by title, and its page with only what's about this (``about.py``)
    href: str = ""
    findings: tuple[dict, ...] = ()  # the open findings that say the same (``reports/problems.py``)

    def area(self, titles: dict[str, str], otherwise: str) -> str:
        """Where it's from, for a copy: a report, a part of the page (``titles``) or a check."""
        said = self.report or titles.get(self.part)
        return said or (self.findings[0]["title"] if self.findings else otherwise)

    @property
    def found(self) -> str:
        """What was found, without what to do about it."""
        return self.text.removesuffix(self.todo).rstrip()

    @property
    def says_more(self) -> str:
        """What to do, when ``text`` doesn't say it."""
        return "" if self.text.endswith(self.todo) else self.todo


@dataclass
class Part:
    key: str
    title: str
    summary: str = ""  # the answer in a few words, shown next to the title
    tone: str | None = None  # ok | warn | bad, for the summary
    facts: list[tuple[str, object]] = field(default_factory=list)
    tables: list[Section] = field(default_factory=list)
    empty: str = ""  # shown when there are no facts or table rows
    unavailable: str = ""  # why this couldn't be checked; replaces everything else
    partly: bool = False  # not everything it reads could be looked at, so finding nothing isn't an all-clear
    left_out: bool = False  # unavailable to this reader (``CLOSED``), not unchecked
    note: str = ""  # what's partial or left out, in small print
    chart: str = ""  # a server-side SVG drawn above the tables (``reports/charts.py``)
    reports: tuple[str, ...] = ()  # the detail reports it comes from, for whoever can open them

    @property
    def nothing(self) -> bool:
        """Read, with nothing to show. Never for what couldn't be read, or only in part, or isn't known."""
        has = self.facts or self.chart or any(t.rows for t in self.tables)
        return not (self.unavailable or self.partly or has or self.tone in ("warn", "bad") or self.summary in UNSURE)

    @property
    def holds(self) -> str:
        """What's inside, in a few words, for its folded line."""
        if self.partly and not (self.facts or self.tables or self.chart or self.summary in UNSURE):
            return "Nothing in what could be read"
        return self.summary

    @property
    def links(self) -> list[tuple[str, str]]:
        """Those reports by key and title, to open in full."""
        return [(key, data_reports.REPORTS[key][0]) for key in self.reports]


@dataclass(frozen=True)
class Failed:
    """Sign-ins that failed in the days before the sign-in log was last read."""

    count: int
    days: int
    until: datetime
    last: str = ""  # when the last one was
    why: str = ""  # and what Microsoft said of it


@dataclass
class Profile:
    tenant: dict
    user_id: str
    user: dict
    generated_at: datetime
    name: str
    upn: str
    badges: list[tuple[str, str | None]] = field(default_factory=list)
    tiles: list[Highlight] = field(default_factory=list)
    attention: list[Attention] = field(default_factory=list)
    account: list[tuple[str, object]] = field(default_factory=list)
    parts: list[Part] = field(default_factory=list)
    history: list[Happening] = field(default_factory=list)
    history_since: str | None = None
    history_unavailable: str = ""  # why the history couldn't be worked out; shown in its place
    findings: list[dict] | None = field(default_factory=list)  # None: the reader can't open findings here
    accepted: list[dict] = field(default_factory=list)  # those of them that are only accepted risks (``problems.once``)
    cut: bool = False  # some checks aren't shown to this reader (``without``), whether or not they say anything here
    read_at: datetime | None = None  # when the accounts were read
    failed: Failed | None = None  # sign-ins that failed lately; None: not known, or the reader can't open them
    happened: list[Happening] | None = None  # what the timeline lists; None: it couldn't be built
    sources: list[tuple[str, str | None]] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)  # reports left out because the reader can't open them, by title
    name_closed: bool = True  # False for a client's own people, who aren't told which reports there are
    stolen: object = None  # what says it may be in somebody else's hands (``stolen.Stolen``)
    followed: object = None  # which reports name them (``about.Followed``), for the team

    @property
    def left_out(self) -> str:
        """What isn't here because of who is reading, so that nothing found doesn't read as fine."""
        if not self.closed:
            return ""
        if not self.name_closed:
            return "This page covers the reports that are shared with you."
        them = verb(len(self.closed), "it", "them")
        return f"Not counted here, because you can't open {them}: {', '.join(self.closed)}."

    @property
    def outstanding(self) -> str:
        """The findings still open about them, said wherever nothing else stands out."""
        return outstanding(self.findings, self.generated_at)

    def as_report(self) -> DataReport:
        """The same content as a detail report, for the PDF and XLSX downloads."""
        report = DataReport(
            "user",
            self.name,
            f"Everything collected about {self.upn or self.name}.",
            self.tenant,
            self.generated_at,
            sources=self.sources,
            highlights=self.tiles,
            notes=[self.left_out] if self.left_out else [],
        )
        todo = Section(
            "Needs attention",
            ["What", "Area"],
            empty=nothing_new(self.outstanding)
            or (f"{ATTENTION_CLOSED}." if self.closed or self.cut else "Nothing needs attention."),
        )
        titles = {p.key: p.title for p in self.parts}
        for a in self.attention:
            todo.add([a.text, a.area(titles, "Account")], a.severity)
        if self.followed:
            todo.intro = " ".join(self.followed.lines)
        if self.stolen:
            todo.intro = " ".join([*self.stolen.lines(), todo.intro]).strip()
        account = Section("Account", ["Detail", "Value"])
        for label, value in self.account:
            account.add([label, value])
        sections = [todo, account]
        for p in self.parts:
            if p.unavailable:
                sections.append(Section(p.title, ["Note"], rows=[[p.unavailable]], flags=[None]))
                continue
            if p.facts:
                facts = Section(p.title, ["Detail", "Value"])
                for label, value in p.facts:
                    facts.add([label, value])
                sections.append(facts)
            for t in p.tables:
                sections.append(
                    Section(t.title, t.columns, list(t.rows), list(t.flags), t.intro, t.empty, compare=False)
                )
            if not p.facts and not p.tables:
                said = p.empty or p.summary
                if p.reports and p.summary and p.empty:
                    said = f"{p.summary}. {p.empty}"
                sections.append(Section(p.title, ["Note"], rows=[[said]], flags=[None]))
            if p.reports and p.note:  # it says what isn't known, so a copy has it too
                sections[-1].intro = f"{sections[-1].intro} {p.note}".strip()
        if self.findings is None:
            sections.append(Section("Open findings", ["Note"], rows=[[FINDINGS_CLOSED]], flags=[None]))
        elif self.findings:
            found = Section("Open findings", ["Check", "Detail", "First seen"])
            for f in self.findings:
                found.add([f["title"], f["detail"], (f["first_seen"] or "")[:10]], f["severity"])
            sections.append(found)
        history = Section("History", ["Seen", "Area", "Change"], compare=False, empty="No changes recorded yet.")
        for e in self.history:
            history.add([e.dates, e.area, e.text])
        if self.history_unavailable:
            history = Section("History", ["Note"], rows=[[self.history_unavailable]], flags=[None], compare=False)
        sections.append(history)
        report.sections = sections
        return report


# Fields of the account that are text. A value of any other type is treated as missing, as ``devices.clean`` does.
TEXT_FIELDS = (
    "userPrincipalName",
    "displayName",
    "mail",
    "userType",
    "externalUserState",
    "createdDateTime",
    "lastPasswordChangeDateTime",
)


def _clean(user: dict) -> dict:
    return {k: None if k in TEXT_FIELDS and not isinstance(v, str) else v for k, v in user.items()}


class Reader:
    """Which reports the person reading a page can open. A part asks before it repeats what one of them says."""

    def __init__(self, opens: Opens = everything):
        self._opens = opens
        self.closed: list[str] = []  # the reports something was left out for, by key

    def opens(self, report: str) -> bool:
        if self._opens(report):
            return True
        if report not in self.closed:
            self.closed.append(report)
        return False


class Person:
    """What every part needs: the snapshot, the account and the ways other data names it."""

    def __init__(
        self,
        snap: TenantSnapshot,
        user: dict,
        now: datetime,
        roles: dict[str, dict] | None = None,
        opens: Opens | None = None,
    ):
        """``roles`` is everyone's (``identity_reports._roles``), when the caller reads many people. ``opens`` is
        which reports whoever is reading can open; without it, none (``report``), and nobody is reading
        (``repeats``)."""
        self.snap = snap
        self.user = user = _clean(user)
        self.id = user["_id"]
        self.now = now
        self.upn = user.get("userPrincipalName") or ""
        self.label = self.upn or user.get("displayName") or self.id
        self.guest = (user.get("userType") or "Member") == "Guest"  # what Microsoft's own rules go by
        self.kind = outsiders.kind(user)
        self.outside = self.kind != outsiders.MEMBER
        self.enabled = bool(user.get("accountEnabled"))
        # Exchange, SharePoint and Intune name people by sign-in name or address.
        self.keys = {k.lower() for k in (self.upn, user.get("mail")) if isinstance(k, str) and k}
        self.attention: list[Attention] = []
        self.failed: Failed | None = None  # set by Recent sign-ins, for whoever can open them
        self.happened: list[Happening] | None = None  # set by Timeline
        self.password_only: tuple[int, int] | None = None  # sign-ins flagged for it lately, of how many that succeeded
        self._everyones_roles = roles
        self._index: dict[str, str] | None = None
        self._pages: list = []
        self._opens = opens
        self.closed: list[str] = []  # the reports asked for that the reader can't open, by title
        self.sources: dict[str, str | None] = {}  # what the others read, and when it was collected

    @cached_property
    def roles(self) -> dict | None:
        everyone = self._everyones_roles
        return ((_roles(self.snap) or {}) if everyone is None else everyone).get(self.id)

    @property
    def admin(self) -> bool:
        return bool(self.roles and (self.roles["active"] or self.roles["eligible"]))

    @property
    def inactive(self) -> bool | None:
        """No sign-in for ``INACTIVE_DAYS`` when Users was read, or None when sign-in dates aren't known."""
        return is_stale(self.user, self.snap.read_at("users", self.now), INACTIVE_DAYS)

    def flag(self, severity: str, text: str, part: str = "", todo: str = "") -> None:
        """Something for "Needs attention". ``todo`` is what to do about it, whether or not ``text`` ends with it."""
        self.attention.append(Attention(severity, text, part, todo))

    def opens(self, key: str) -> bool:
        """Whether whoever is reading can open a detail report. One they can't is named under ``closed``."""
        if self._opens is not None and self._opens(key):
            return True
        title = data_reports.REPORTS[key][0]
        if title not in self.closed:
            self.closed.append(title)
        return False

    def repeats(self, key: str) -> bool:
        """Whether the page may repeat what this report says from a log or from shared files (``CLOSED``). Every page
        and download says who is reading (``web/reporting.py``, ``page_seen``)."""
        return self._opens is None or self.opens(key)

    @cached_property
    def costs(self) -> bool:
        """Whether the page may say what licences cost: either report of it will do (``COSTS_IN``)."""
        return self._opens is None or any(self._opens(key) for key in COSTS_IN) or self.opens(COSTS_IN[0])

    def report(self, key: str) -> DataReport | None:
        """A detail report as whoever is reading would see it, or None when they can't open it."""
        if not self.opens(key):
            return None
        report = data_reports.build(self.snap.conn, self.snap.tenant, key, self.now, snap=self.snap, opens=self._opens)
        self.sources |= dict(report.sources)
        return report

    def link(self, sections: list[Section]) -> None:
        if self._index is None:
            self._index = people_index(self.snap)
            self._pages = page_index(self.snap)
        link_people(sections, self.snap.tenant["id"], self._index)
        link_pages(sections, self._pages)

    def named(self, value) -> bool:
        return isinstance(value, str) and value.lower() in self.keys

    @property
    def end(self) -> datetime:
        """Where the activity history is read up to: the snapshot's date, or now."""
        return devices.parse_ts(self.snap.as_of) or self.now

    def admin_history(self) -> tuple[list[dict], str] | None:
        """Admin changes by or to this account from the activity history (newest first) and the period they
        cover in words; None when the tenant's audit log has never been read into it."""
        if not hasattr(self, "_admin_history"):
            found = adminactivity.from_history(
                self.snap.conn,
                self.snap.tenant["id"],
                self.end - timedelta(days=adminactivity.HISTORY_DAYS),
                self.end,
                people=self.keys,
            )
            if found is None:
                self._admin_history = None
            else:
                held = self.snap.objects("admin_activity", "admin_event")
                mine = [
                    e
                    for e in adminactivity.with_snapshot(found, held)
                    if self.named(e.get("actor")) or any(self.named(t) for t in e.get("targets") or [])
                ]
                span = (self.end - datetime.fromtimestamp(found[1].detailed_from, UTC)).days
                if held is not None:  # the snapshot's own window, where the history starts later
                    window = (self.snap.objects("admin_activity", "audit_window") or [None])[0]
                    span = max(span, adminactivity.covered_days(window))
                self._admin_history = (
                    mine,
                    "the last 12 months" if span >= adminactivity.HISTORY_DAYS else f"the last {max(span, 1)} days",
                )
        return self._admin_history


Builder = Callable[[Person], Part | None]


@dataclass(frozen=True)
class Entry:
    """A registered part. The key and title are the ones its ``Part`` has, for when it can't be built."""

    order: int
    key: str
    title: str
    builder: Builder


PARTS: list[Entry] = []


def part(order: int, key: str, title: str) -> Callable[[Builder], Builder]:
    def register(fn: Builder) -> Builder:
        PARTS.append(Entry(order, key, title, fn))
        PARTS.sort(key=lambda e: e.order)
        return fn

    return register


def build_part(p: Person, entry: Entry) -> Part | None:
    """One part of the page. One that breaks on odd data says so in its place, and the rest of the page is shown."""
    try:
        result = entry.builder(p)
    except Exception as exc:
        logging.getLogger(__name__).exception("Part %s of the person page failed", entry.key)
        p.flag("low", f"{entry.title} couldn't be checked, so nothing from it is counted here.", entry.key)
        return Part(entry.key, entry.title, unavailable=f"This part couldn't be built: {type(exc).__name__}")
    if result is not None:
        try:
            p.link(result.tables)
        except Exception:  # the same words, without links to other pages
            logging.getLogger(__name__).exception("Links in part %s of the person page failed", entry.key)
    return result


# -- Small formatting helpers ------------------------------------------------------------------


def _day(value) -> str:
    value = devices.parse_ts(value) if isinstance(value, str) else value
    return f"{value.day} {value:%b %Y}" if value else ""


def _when(value, now: datetime) -> str:
    """'3 Sep 2026 (12 days ago)'."""
    when = devices.parse_ts(value) if isinstance(value, str) else value
    if not when:
        return ""
    days = (now - when).days
    ago = "today" if days <= 0 else ("yesterday" if days == 1 else f"{days} days ago")
    return f"{_day(when)} ({ago})"


def _yes(value) -> str:
    return "Unknown" if value is None else ("Yes" if value else "No")


def _currency(snap: TenantSnapshot) -> str:
    return setting(snap.conn, "currency", "GBP")
