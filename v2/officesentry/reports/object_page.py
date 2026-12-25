"""One page per thing Office Sentry knows about that isn't a person: a mailbox, a group or team, a site.

Each kind of page is a module (``mailbox_page.py``, ...) built the way the person page is
(``reports/profile/``): a ``Subject`` carries the snapshot and the object, every area of the page is a
function decorated ``@part(kind, order)`` returning a ``Part`` (``profile.base``), and ``flag()`` raises
items for "Needs attention". ``ObjectPage`` is what the template and the downloads read; ``object_page.html``
draws every kind. Pages read stored snapshots only and return plain data.

A page module also tells ``data_reports`` how its objects are named in reports (``PAGE_INDEXES``), so every
cell that is exactly a mailbox address, a group name or a site becomes a link to the page, as account
names already do.
"""

from __future__ import annotations

from collections.abc import Callable, Collection
from dataclasses import dataclass, field
from datetime import datetime
from urllib.parse import quote, urlencode

from .. import devices
from ..checks import RULES
from ..collectors import REGISTRY
from ..findings import judged_at, not_rechecked, open_findings, outstanding, with_note
from ..happenings import Happening
from ..snapshot import TenantSnapshot
from .data_reports import (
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
from .profile.base import (  # noqa: F401
    ATTENTION_CLOSED,
    CLOSED,
    FINDINGS_CLOSED,
    SEVERITY_RANK,
    Attention,
    Part,
    Reader,
    _day,
    _when,
    _yes,
    nothing_new,
)
from .views import slug


@dataclass
class ObjectPage:
    kind: str  # mailbox | group | site
    tenant: dict
    object_id: str
    generated_at: datetime
    name: str
    path: str  # the page's path in the portal; ".pdf" and ".xlsx" are its downloads
    list_title: str  # the page that lists these objects, for the breadcrumb
    list_path: str
    subtitle: str = ""  # the address or URL, under the name
    description: str = ""  # one line for the PDF's cover
    badges: list[tuple[str, str | None]] = field(default_factory=list)
    tiles: list[Highlight] = field(default_factory=list)
    attention: list[Attention] = field(default_factory=list)
    about_title: str = "About"
    about: list[tuple[str, object]] = field(default_factory=list)  # the facts in the side column
    parts: list[Part] = field(default_factory=list)
    history: list[Happening] = field(default_factory=list)
    history_since: str | None = None
    findings: list[dict] | None = field(default_factory=list)  # None: the reader can't open findings here
    accepted: list[dict] = field(default_factory=list)  # those of them that are only accepted risks (``problems.once``)
    cut: bool = False  # some checks aren't shown to this reader (``without``), whether or not they say anything here
    reports: list[tuple[str, str]] = field(default_factory=list)  # (report title, href): where the facts came from
    external: tuple[str, str] | None = None  # (label, https address) to open the thing itself
    sources: list[tuple[str, str | None]] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)  # the reports the reader can't open that something was left out for
    followed: object = None  # which reports name it (``about.Followed``), for the team
    nothing: str = "Nothing stands out in the data collected."  # under "Nothing needs attention"

    def seen_by(self, closed: list[str], without: Collection[str]) -> None:
        """Note what whoever is reading doesn't see: reports (``closed``) and checks (``without``)."""
        self.closed, self.cut = closed, bool(without)
        if self.limited:
            self.nothing = "Nothing stands out in the reports you can open."

    @property
    def limited(self) -> bool:
        """Whether something is left out for this reader, so that nothing to see isn't an all-clear."""
        return bool(self.closed or self.cut)

    @property
    def initial(self) -> str:
        return (self.name or "?")[0].upper()

    @property
    def outstanding(self) -> str:
        """The findings still open about it, said wherever nothing else stands out."""
        return outstanding(self.findings, self.generated_at)

    def as_report(self) -> DataReport:
        """The same content as a detail report, for the PDF and XLSX downloads."""
        report = DataReport(
            self.kind,
            self.name,
            self.description or f"Everything collected about {self.subtitle or self.name}.",
            self.tenant,
            self.generated_at,
            sources=self.sources,
            highlights=self.tiles,
        )
        todo = Section(
            "Needs attention",
            ["What", "Area"],
            empty=nothing_new(self.outstanding)
            or (f"{ATTENTION_CLOSED}." if self.limited else "Nothing needs attention."),
        )
        titles = {p.key: p.title for p in self.parts}
        for a in self.attention:
            todo.add([a.text, a.area(titles, self.about_title)], a.severity)
        if self.followed:
            todo.intro = " ".join(self.followed.lines)
        about = Section(self.about_title, ["Detail", "Value"])
        for label, value in self.about:
            about.add([label, value])
        sections = [todo, about]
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
                sections.append(Section(p.title, ["Note"], rows=[[p.empty or p.summary]], flags=[None]))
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
        sections.append(history)
        report.sections = sections
        return report


class Subject:
    """What every part of a page needs: the snapshot, the object, and a place for "Needs attention"."""

    kind = ""

    def __init__(self, snap: TenantSnapshot, obj: dict, now: datetime, opens: Opens = everything):
        """``opens`` is whether the reader can open a report on this client, by its key."""
        self.reader = Reader(opens)
        self.opens = self.reader.opens
        self.snap = snap
        self.obj = obj
        self.id = obj["_id"]
        self.now = now
        self.tenant_id = snap.tenant["id"]
        self.attention: list[Attention] = []
        self._people: dict[str, str] | None = None
        self._pages: list | None = None

    def flag(self, severity: str, text: str, part: str = "") -> None:
        self.attention.append(Attention(severity, text, part))

    def link(self, sections: list[Section]) -> None:
        """Link account names to their pages and other objects to theirs, as reports do."""
        if self._people is None:
            self._people = people_index(self.snap)
            self._pages = page_index(self.snap)
        link_people(sections, self.tenant_id, self._people)
        others = [({k: v for k, v in names.items() if not self.is_me(v)}, where) for names, where in self._pages or []]
        link_pages(sections, others)

    def is_me(self, href: str) -> bool:
        return False

    def in_full(self, *collectors: str) -> bool:
        """Whether each was last read, and none of it only in part: else finding nothing isn't the same as none."""
        runs = self.snap.runs
        return all(c in runs and runs[c]["status"] != "partial" for c in collectors)

    @property
    def end(self) -> datetime:
        """Where histories are read up to: the snapshot's date, or now."""
        return devices.parse_ts(self.snap.as_of) or self.now

    def report(self, key: str, table: str | None = None, column: str | None = None, value=None) -> str:
        """The detail report's page, filtered to the rows naming this object when a table and value are given."""
        href = f"/tenants/{self.tenant_id}/data/{key}"
        if table and value:
            href += "?" + urlencode({"f": f"{slug(table)}/{slug(column)}:{value}"})
        return href


Builder = Callable[[Subject], Part | None]
PARTS: dict[str, list[tuple[int, Builder]]] = {}


def part(kind: str, order: int) -> Callable[[Builder], Builder]:
    """Register an area of the ``kind`` page. Orders are spaced by 10, so a new area slots in between."""

    def register(fn: Builder) -> Builder:
        parts = PARTS.setdefault(kind, [])
        parts.append((order, fn))
        parts.sort(key=lambda p: p[0])
        return fn

    return register


def build_parts(subject: Subject) -> list[Part]:
    out = []
    for _, builder in PARTS.get(subject.kind, []):
        result = builder(subject)
        if result is not None:
            subject.link(result.tables)
            out.append(result)
    return out


def object_path(tenant_id: int, kind: str, object_id: str) -> str:
    """``/tenants/<id>/<kind>s/<object id>``: the page for one object (``kind`` is the URL's plural)."""
    return f"/tenants/{tenant_id}/{kind}/{quote(str(object_id), safe='/')}"


def findings_for(snap: TenantSnapshot, ids: set[str], names: set[str], without: Collection[str] = ()) -> list[dict]:
    """Open findings whose object is one of ``ids`` or whose subject is one of ``names`` (lower case), without
    the checks in ``without`` (``findings.open_findings``)."""
    titles = {r.key: r.title for r in RULES}
    judged = judged_at(snap.conn, snap.tenant["id"])
    out = [
        dict(
            r,
            title=titles.get(r["rule_key"], r["rule_key"]),
            detail=with_note(r["detail"], not_rechecked(r["last_seen"], judged)),
        )
        for r in open_findings(snap.conn, snap.tenant["id"], without)
        if r["object_id"] in ids or (r["subject"] or "").lower() in names
    ]
    out.sort(key=lambda f: (SEVERITY_RANK.get(f["severity"], 4), f["title"]))
    return out


def sources_for(snap: TenantSnapshot, collectors: tuple[str, ...]) -> list[tuple[str, str | None]]:
    return [(REGISTRY[c].title, snap.last_read(c)) for c in collectors if c in REGISTRY]


def sort_attention(items: list[Attention]) -> list[Attention]:
    return sorted(items, key=lambda a: SEVERITY_RANK.get(a.severity, 4))


def attention_tile(items: list[Attention], left_out: Collection[str] | bool = (), still_open: str = "") -> Highlight:
    """``left_out`` is the reports something was left out for (``Reader``) and ``still_open`` the findings that aren't
    over (``findings.outstanding``): none to see isn't then nothing to do."""
    worst = items[0].severity if items else None
    calm = not left_out and not still_open
    return Highlight(
        "Needs attention",
        len(items),
        f"Worst: {worst}" if worst else still_open or (ATTENTION_CLOSED if left_out else "Nothing to do"),
        "bad" if worst in ("critical", "high") else "warn" if worst or still_open else "ok" if calm else None,
        part="attention",
    )
