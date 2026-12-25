"""Microsoft's changes as a plan (page in ``web/change_plan.py``): each change Microsoft has dated, with every client it
affects, how many people or devices at each, who has it, and whether the work is planned or finished.

What a change affects is worked out by ``deadlines.check``, so a client's figure here is the one on its Microsoft
deadlines report. The plan holds counts and never a name: who and what is behind a count is in that report, for those
who may open it. ``NOTICES`` are changes Office Sentry can't look for, listed so nobody forgets them, with every client
as not checked.

Who has a change is said where everything handed on is (``item_states.py``), under the same key as on Coming up, so it's
on their My work too. ``items`` gives those that Coming up doesn't list, being further ahead or not checked. Only what
that doesn't hold is kept here (migration 0104): whether a client's work is planned or finished, and the team's own
wording of the note for clients. Nothing is written to a tenant.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from . import deadlines, phone_codes, upcoming
from .change_notes import default as default_note
from .db import utcnow
from .deadlines import AFFECTED, CHECK, CLEAR, LEARN, UNKNOWN, Deadline, Match
from .reports import precomputed
from .snapshot import TenantSnapshot
from .text import counted, nouns

log = logging.getLogger(__name__)

KIND = "microsoft"  # the summary_cache kind
PLANNED, FINISHED = "planned", "finished"
STATUSES = {PLANNED: "Planned", FINISHED: "Finished"}
TO_DO = "Not planned yet"
FAILED = "Couldn't be worked out from this client's data"
NO_AZURE = "Azure isn't connected for this client"
AZURE_UNREAD = "Azure's list of retirements hasn't been read in every subscription"
# The changes Coming up lists as people's codes ending, by the day they end.
CODES = {"text-codes": phone_codes.MOST.isoformat(), "text-codes-later": phone_codes.LATER.isoformat()}


# -- What Office Sentry can't look for -----------------------------------------------------------------------


def _notice(key, title, when, stops, action, source, why, said="") -> Deadline:
    return Deadline(
        key, title, when, stops, action, source, lambda snap, now: Match(UNKNOWN, why), said=said, every_cloud=True
    )


NOTICES: tuple[Deadline, ...] = (
    _notice(
        "targeted-release",
        "Targeted release",
        date(2027, 1, 1),
        "Microsoft retires the setting that gives chosen people, or everyone, new features early. Everyone then gets "
        "them at the same time. Government clouds follow in February 2027.",
        "Look in the Microsoft 365 admin center under Settings, Org settings, Organization profile, Release "
        "preferences. If it's used to try changes first, plan another way.",
        "https://learn.microsoft.com/microsoft-365/change-management/targeted-release-retirement",
        "Office Sentry doesn't read this setting",
        said="January 2027",
    ),
    _notice(
        "windows-server-2016",
        "Windows Server 2016 support",
        date(2027, 1, 12),
        "Servers still on it stop getting security updates, unless Extended Security Updates are bought for them.",
        "Find any server on Windows Server 2016 and move it to a newer version first.",
        LEARN + "lifecycle/products/windows-server-2016",
        "Office Sentry doesn't list servers",
    ),
    _notice(
        "to-do",
        "Microsoft To Do apps",
        date(2027, 6, 30),
        "Microsoft retires the To Do apps in favour of Planner. Tasks aren't moved across, though they can be seen in "
        "Planner until then.",
        "Ask who uses To Do, and help them move what they need to Planner.",
        "https://support.microsoft.com/en-us/planner/to-do-to-planner",
        "Office Sentry can't see who uses To Do",
    ),
    _notice(
        "remote-event-receivers",
        "SharePoint remote event receivers",
        date(2027, 7, 1),
        "Custom SharePoint add-ins and workflows that react to changes through them stop doing so.",
        "Ask whoever built the client's custom SharePoint work whether it uses them. Webhooks replace them.",
        "https://devblogs.microsoft.com/microsoft365dev/"
        "remote-event-receivers-are-retiring-move-to-sharepoint-webhooks-before-july-1-2027/",
        "Microsoft gives no way to find them yet",
    ),
    _notice(
        "dataverse-for-teams",
        "Dataverse for Teams",
        date(2027, 9, 15),
        "Apps, flows and tables made inside a team stop working, and Microsoft deletes them from 30 October 2027. "
        "They can be recovered for 28 days after that.",
        "Look in the Power Platform admin center for environments of the type Dataverse for Teams, and upgrade the "
        "ones in use.",
        "https://learn.microsoft.com/power-platform/important-changes-coming"
        "#deprecation-of-microsoft-dataverse-for-teams-environments",
        "Office Sentry doesn't read Power Platform",
    ),
)


# -- What each client has -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Found:
    """What one change means at one client."""

    state: str
    summary: str
    size: int = 0
    noun: str = ""

    @property
    def amount(self) -> str:
        """ "12 people", or "" where it can't be counted."""
        return counted(self.size, self.noun) if self.size else ""


@dataclass
class Facts:
    """One client's stored row."""

    changes: dict[str, Found]
    azure: dict[str, dict]  # the Azure retirements found there, by ref: service, when, to_do and read
    azure_read: bool | None  # deadlines.azure_read


def found(
    conn,
    tenants,
    now: datetime | None = None,
    *,
    rebuild: bool = False,
    snap: TenantSnapshot | None = None,
) -> dict[int, Facts | None]:
    """What every change means at each client, by its id; None for one whose data couldn't be worked out. Without
    ``now`` it comes from the client's stored row (``precomputed``) while that's current."""
    stored = precomputed.stored_rows(conn, KIND, tenants, now, rebuild)
    now = now or datetime.now(UTC)
    out: dict[int, Facts | None] = {}
    for t in tenants:
        fingerprint = stored.fingerprint(t) if stored else ""
        data = stored.get(t, fingerprint) if stored else None
        if data is None:
            try:
                data = _facts(snap or TenantSnapshot(conn, t), now)
            except Exception:  # one client's odd data mustn't hide the others
                log.exception("Microsoft's changes failed for tenant %s", t["id"])
                out[t["id"]] = None
                continue
            if stored:
                stored.save(t, fingerprint, data)
        out[t["id"]] = Facts({k: Found(*v) for k, v in data["changes"].items()}, data["azure"], data["azure_read"])
    return out


def _facts(snap: TenantSnapshot, now: datetime) -> dict:
    changes: dict[str, list] = {}
    azure: dict[str, dict] = {}
    for r in deadlines.check(snap, now):
        ref, m = r.deadline.ref, r.match
        if ref in azure:  # the same service, with different advice for some of what uses it
            size = changes[ref][2] + m.size
            changes[ref] = [m.state, counted(size, m.noun), size, m.noun]
            continue
        changes[ref] = [m.state, m.summary, m.size, m.noun]
        if ref.startswith("azure:"):
            azure[ref] = {
                "service": r.deadline.title.removesuffix(" in Azure"),
                "when": r.deadline.when.isoformat(),
                "to_do": r.deadline.action,
                "read": r.deadline.checked.isoformat(),
            }
    return {"changes": changes, "azure": azure, "azure_read": deadlines.azure_read(snap)}


def _changes(facts: Iterable[Facts | None], today: date) -> list[Deadline]:
    """Every dated change, and the Azure retirements that something at these clients uses, soonest first."""
    known = [d for d in (*deadlines.DEADLINES, deadlines.windows(today), *NOTICES) if d is not None]
    azure: dict[str, dict] = {}
    for f in facts:
        for ref, a in (f.azure if f else {}).items():
            if ref not in azure or a["read"] > azure[ref]["read"]:
                azure[ref] = a
    known += [
        deadlines.azure_deadline(
            a["service"], date.fromisoformat(a["when"]), a["to_do"], date.fromisoformat(a["read"]), Match(CLEAR, "")
        )
        for a in azure.values()
    ]
    return sorted(known, key=lambda d: (d.when, d.title))


_NOTICED = {d.ref: Found(UNKNOWN, d.match(None, None).summary) for d in NOTICES}


def _at(facts: Facts | None, ref: str) -> Found:
    """What a change means at a client, never "nothing" where nobody looked."""
    if ref in _NOTICED:
        return _NOTICED[ref]
    if facts is None:
        return Found(UNKNOWN, FAILED)
    if ref in facts.changes:
        return facts.changes[ref]
    if ref.startswith("azure:"):
        if facts.azure_read:
            return Found(CLEAR, "Nothing in Azure uses it")
        return Found(UNKNOWN, NO_AZURE if facts.azure_read is None else AZURE_UNREAD)
    return Found(UNKNOWN, FAILED)


# -- The plan --------------------------------------------------------------------------------------------------


@dataclass
class Line:
    """One client's part of a change."""

    tenant: dict
    found: Found
    item: upcoming.Item  # as it's handed on
    status: str = ""  # planned, finished or nothing yet
    set_by: str = ""
    set_at: str = ""

    @property
    def on_plan(self) -> bool:
        """Something to do here, or that somebody has said they're doing."""
        return self.found.state in (AFFECTED, CHECK) or bool(self.status)

    @property
    def workable(self) -> bool:
        """Whether staff can say something of it. Not for an Azure service nobody could look for: it's only here
        because another client uses it."""
        return not (self.found.state == UNKNOWN and self.item.ref.startswith("azure:"))

    @property
    def still(self) -> bool:
        """Marked as finished, and the client's data still shows it."""
        return self.status == FINISHED and self.found.state in (AFFECTED, CHECK)


@dataclass
class Change:
    deadline: Deadline
    lines: list[Line]  # every client, the most affected first

    @property
    def slug(self) -> str:
        return slug(self.deadline.ref)

    @property
    def notice(self) -> bool:
        """Whether it's one Office Sentry can't look for at any client."""
        return self.deadline.ref in _NOTICED

    def _in(self, *states: str) -> list[Line]:
        return [line for line in self.lines if line.found.state in states]

    @property
    def affected(self) -> list[Line]:
        return self._in(AFFECTED)

    @property
    def to_check(self) -> list[Line]:
        return self._in(CHECK)

    @property
    def unchecked(self) -> list[Line]:
        return self._in(UNKNOWN)

    @property
    def clear(self) -> list[Line]:
        return [line for line in self._in(CLEAR) if not line.status]

    @property
    def planned(self) -> list[Line]:
        return [line for line in self.lines if line.status == PLANNED]

    @property
    def finished(self) -> list[Line]:
        return [line for line in self.lines if line.status == FINISHED]

    @property
    def to_do(self) -> list[Line]:
        """The clients it affects, or may, that nobody has planned yet."""
        return [line for line in self.lines if line.on_plan and not line.status]

    @property
    def on_plan(self) -> list[Line]:
        return [line for line in self.lines if line.on_plan]

    @property
    def amounts(self) -> str:
        """How much is affected across the clients that are: "42 people"."""
        sizes: dict[str, int] = {}
        for line in self.affected:
            if line.found.size:
                sizes[line.found.noun] = sizes.get(line.found.noun, 0) + line.found.size
        return " and ".join(f"{n:,} {nouns(n, noun)}" for noun, n in sizes.items())

    def groups(self) -> list[tuple[str, str, list[Line]]]:
        """The clients in the parts the page shows: id, heading and lines."""
        unchecked = [line for line in self.unchecked if not line.status]
        parts = [
            ("to-do", TO_DO, self.to_do),
            ("planned", STATUSES[PLANNED], self.planned),
            ("finished", STATUSES[FINISHED], self.finished),
            ("not-checked", "Not checked", unchecked),
        ]
        return [p for p in parts if p[2]]


@dataclass
class Plan:
    changes: list[Change]
    clients: int  # looked at
    today: date
    paused: list[dict] = field(default_factory=list)
    pending: int = 0  # clients still being worked out

    @property
    def open(self) -> list[Change]:
        """The changes with something to do or to check, or that some client couldn't be checked for."""
        return [c for c in self.changes if c.on_plan or c.unchecked]

    @property
    def quiet(self) -> list[Change]:
        """The ones that affect nobody here, with every client checked."""
        return [c for c in self.changes if not (c.on_plan or c.unchecked)]

    @property
    def next(self) -> Change | None:
        """What to lead with: the first change still to come that affects a client nobody has planned for."""
        waiting = [c for c in self.changes if c.deadline.when >= self.today and any(ln in c.affected for ln in c.to_do)]
        return waiting[0] if waiting else None

    def get(self, wanted: str) -> Change | None:
        return next((c for c in self.changes if c.slug == wanted), None)


def slug(ref: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", ref.lower()).strip("-")


_ORDER = {AFFECTED: 0, CHECK: 1, UNKNOWN: 2, CLEAR: 3}


def build(conn, tenants, now: datetime | None = None, wait: float | None = None) -> Plan:
    """The plan over ``tenants``, without archived clients, and with paused ones only named. ``wait`` is how many
    seconds a page may spend working clients out (``precomputed.ready``)."""
    live = [t for t in tenants if not t["archived_at"]]
    paused = [dict(t) for t in live if not t["enabled"]]
    active = [t for t in live if t["enabled"]]
    active, late = precomputed.ready(conn, active, (KIND,), wait) if wait is not None else (active, [])
    facts = found(conn, active, now)
    today = (now or datetime.now(UTC)).date()
    marks = statuses(conn, [t["id"] for t in active])
    changes = []
    for d in _changes(facts.values(), today):
        lines = []
        for t in active:
            tenant, here = dict(t), _at(facts[t["id"]], d.ref)
            row = marks.get((t["id"], d.ref))
            said = (row["status"], row["set_by"], row["set_at"]) if row else ()
            lines.append(Line(tenant, here, _item(tenant, d, here, today), *said))
        lines.sort(key=lambda ln: (_ORDER[ln.found.state], -ln.found.size, ln.tenant["name"].lower()))
        changes.append(Change(d, lines))
    return Plan(changes, len(active), today, paused, len(late))


def _item(tenant: dict, d: Deadline, here: Found, today: date) -> upcoming.Item:
    """The change at a client as something to hand on, under the key it has on Coming up."""
    kind, ref = (upcoming.CODES, CODES[d.key]) if d.key in CODES else (upcoming.MICROSOFT, d.ref)
    days = (d.when - today).days
    lead = {CHECK: upcoming.TO_CHECK, UNKNOWN: upcoming.NOT_CHECKED}.get(here.state, "")
    said = f" Microsoft's date: {d.said}." if d.said else ""
    href = "" if d.ref in _NOTICED else f"/tenants/{tenant['id']}/data/microsoft-deadlines"
    return upcoming.Item(
        tenant,
        kind,
        d.title,
        f"{lead}{here.summary}. {d.stops}{said}",
        d.when,
        days,
        deadlines.severity(here.state, days),
        href=href or f"/microsoft-changes/{slug(d.ref)}",
        ref=ref,
    )


# -- With everything else that's handed on ------------------------------------------------------------------


_KEYS = tuple(f"due:{kind}:" for kind in (upcoming.MICROSOFT, upcoming.CODES))


def held(states: Iterable[tuple[int, str]]) -> set[int]:
    """The clients with something kept about one of these changes, among ``item_states`` keys."""
    return {tenant_id for tenant_id, key in states if key.startswith(_KEYS)}


def items(conn, tenants, listed: Iterable[upcoming.Item] = ()) -> list[upcoming.Item]:
    """Every change at ``tenants`` as something that can be handed on, but for those already ``listed`` on Coming up:
    further ahead than it looks, long past, or not checked."""
    seen = {i.place for i in listed}
    return [
        line.item
        for change in build(conn, tenants).changes
        for line in change.lines
        if line.workable and line.found.state != CLEAR and line.item.place not in seen
    ]


# -- Planned and finished ---------------------------------------------------------------------------------------


def statuses(conn, tenant_ids: Iterable[int]) -> dict[tuple[int, str], dict]:
    """What was said of each change at these clients, by client and ``Deadline.ref``."""
    ids = tuple(tenant_ids)
    marks = ",".join("?" * len(ids))
    rows = conn.execute(f"SELECT * FROM change_status WHERE tenant_id IN ({marks})", ids).fetchall()
    return {(r["tenant_id"], r["change_key"]): dict(r) for r in rows}


def places(conn, tenant_ids: Iterable[int]) -> dict[tuple[int, str], str]:
    """Each status by client and by the key the change is handed on under (``upcoming.Item.key``)."""
    out = {}
    for (tenant_id, ref), row in statuses(conn, tenant_ids).items():
        kind, own = (upcoming.CODES, CODES[ref]) if ref in CODES else (upcoming.MICROSOFT, ref)
        out[(tenant_id, f"due:{kind}:{own}")] = row["status"]
    return out


def set_status(conn, tenant_id: int, ref: str, status: str, by: str) -> None:
    """Say where a client is with a change; an empty status takes back what was said."""
    if not status:
        conn.execute("DELETE FROM change_status WHERE tenant_id = ? AND change_key = ?", (tenant_id, ref))
        return
    conn.execute(
        "INSERT INTO change_status (tenant_id, change_key, status, set_by, set_at) VALUES (?, ?, ?, ?, ?)"
        " ON CONFLICT (tenant_id, change_key) DO UPDATE SET status = excluded.status, set_by = excluded.set_by,"
        " set_at = excluded.set_at",
        (tenant_id, ref, status, by, utcnow()),
    )


# -- The note for a client -----------------------------------------------------------------------------------------


LONGEST = 4000  # characters of a note
BLANKS = {
    "{client}": "the client's name",
    "{affects}": "a sentence with the client's own number",
    "{date}": "Microsoft's date",
}
_BLANK = re.compile(r"\{[^{}\n]*\}")


@dataclass(frozen=True)
class Wording:
    body: str
    by: str = ""  # who changed it, or nothing for the wording Office Sentry comes with
    at: str = ""


def wording(conn, d: Deadline) -> Wording:
    row = conn.execute("SELECT * FROM change_notes WHERE change_key = ?", (d.ref,)).fetchone()
    return Wording(row["body"], row["updated_by"], row["updated_at"]) if row else Wording(default_note(d))


def keep_wording(conn, d: Deadline, body: str, by: str) -> None:
    """Keep the team's own wording, or go back to the one Office Sentry comes with when it's the same or empty."""
    if not body or body == default_note(d):
        conn.execute("DELETE FROM change_notes WHERE change_key = ?", (d.ref,))
        return
    conn.execute(
        "INSERT INTO change_notes (change_key, body, updated_by, updated_at) VALUES (?, ?, ?, ?)"
        " ON CONFLICT (change_key) DO UPDATE SET body = excluded.body, updated_by = excluded.updated_by,"
        " updated_at = excluded.updated_at",
        (d.ref, body, by, utcnow()),
    )


def unknown_blanks(body: str) -> list[str]:
    """What's in curly brackets and isn't something a note can fill in."""
    return sorted({b for b in _BLANK.findall(body) if b not in BLANKS})


def affects(client: str, here: Found) -> str:
    """The sentence with a client's own number. It says so when nobody could look, or there's nothing."""
    if here.state == AFFECTED:
        return f"At {client}, this affects {here.amount}." if here.amount else f"This affects {client}."
    if here.state == CHECK:
        if here.amount:
            return f"At {client}, this may affect {here.amount}, and we're checking."
        return f"This may affect {client}, and we're checking."
    if here.state == CLEAR:
        return f"We found nothing at {client} that this affects."
    return f"We're checking whether this affects {client}."


def note(body: str, line: Line, d: Deadline) -> str:
    """The note for one client, filled in once, so a client's name is never read as a blank."""
    client = line.tenant["name"]
    said = {"{client}": client, "{affects}": affects(client, line.found), "{date}": d.date_text}
    return _BLANK.sub(lambda m: said.get(m.group(), m.group()), body)
