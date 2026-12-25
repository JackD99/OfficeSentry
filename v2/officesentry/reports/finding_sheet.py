"""The finding sheet: everything about one finding, and the text to act on it.

Opened from a row of the Findings tab (``web/finding.py``). It is built from the stored finding
(``findings`` table), the client's latest snapshot (the check is run again for this one finding, watching
which data sources it reads, so "Read from" is what the check actually looked at), the person's page when
the finding is about an account, the stored check matrix rows of the other clients the viewer sees
(``rollups.check_matrix``, so "Elsewhere" costs nothing on a precomputed install), and what the team has
done with it: accepted, noted, handed to someone, named in a month-end review. The fix steps are the
check's recommendation, one sentence a step, and the ticket text puts the lot in a form that pastes into
a PSA ticket or an email.

Returns plain data; ``templates/_finding_sheet.html`` draws it. Nothing here writes anywhere, least of all
to a client's tenant.
"""

from __future__ import annotations

import logging
import re
import textwrap
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import quote

from .. import our_name, projects
from ..checks import PROBLEM_NAMES, RULES, SEVERITY_RANK
from ..collectors import REGISTRY
from ..findings import CLOSED, ENDED, OPENED, judge, judged_at, not_rechecked, said, with_note
from ..formatting import day, when
from ..snapshot import TenantSnapshot, Watching
from ..text import plural
from ..times import ISO
from . import finding_groups, one_fix, rollups, who_would_notice
from .data_reports import Many, Opens, Section, everything, link_pages, page_index, people_index, user_path
from .profile import page as profile
from .profile.base import COSTS_IN, Attention
from .profile.timeline import SOURCES

# The person page's parts whose facts are the evidence for a check of this category (a part that only has a
# table gives its first rows as one fact); every other part in SUMMARY_PARTS gives its one-line summary.
# Categories not listed get the summaries alone.
PART_OF_CATEGORY = {
    "Admins": ("roles", "mfa"),
    "Identity": ("mfa",),
    "Guests": ("mfa",),
    "Devices": ("devices",),
    "Licences": ("licences",),
    "Email": ("mailbox",),
    "Apps": ("apps",),
    "Groups": ("groups",),
    "Accounts": ("activity",),
}
REPEATED = frozenset({*SOURCES, "shared-files", "risky-users"})
SUMMARY_PARTS = ("mfa", "roles", "licences", "devices")  # one line each, in this order
TABLE_ROWS = 4  # how many rows of a table-only part go in its fact
EVIDENCE_LIMIT = 12
ELSEWHERE_LIMIT = 8
TITLE_MAX = 140  # characters of what was found in a ticket's or an email's title


@dataclass
class Elsewhere:
    tenant: dict
    count: int
    summary: str

    @property
    def href(self) -> str:
        return f"/tenants/{self.tenant['id']}/findings"


@dataclass
class Sheet:
    finding: dict
    tenant: dict
    key: str  # the check's key
    title: str  # the check's problem name
    category: str
    severity: str
    subject: str
    subject_href: str | None = None  # the person's or object's page, when it has one
    subject_kind: str = "Item"  # "Account" when the finding is about a person
    detail: list[str] = field(default_factory=list)  # what was found, one line per thing
    summary: str = ""  # the check's summary for this client today
    status: str = "open"  # open | accepted | lapsed | resolved
    unconfirmed: str = ""  # the day it was last seen, when it couldn't be checked again since
    unread: str = ""  # why the check can't run on what was read last
    days_open: int = 0
    evidence: list[tuple[str, object]] = field(default_factory=list)
    attention: list[Attention] = field(default_factory=list)  # other things flagged on the account
    also: list[Part] = field(default_factory=list)  # what else is open about the same device, group, site or domain
    noun: str = ""  # what to call it: "computer"
    job: tuple[str, int, str] | None = None  # everything to fix together: (who or what, how many findings, href)
    sources: list[tuple[str, str | None]] = field(default_factory=list)  # (data source, collected at)
    history: list[tuple[str, str]] = field(default_factory=list)  # (what, when or detail)
    elsewhere: list[Elsewhere] = field(default_factory=list)
    others: int = 0  # how many other clients were looked at for "Elsewhere"
    project: tuple[str, str] | None = None  # (title, href): the project this check's work belongs to
    actions: list[dict] = field(default_factory=list)  # month-end "What we recommend next" items on it
    notes: list[dict] = field(default_factory=list)  # month-end notes on the check or this item
    fix: list[str] = field(default_factory=list)
    notice: who_would_notice.Notice | None = None  # who a fix that turns a setting off would reach
    generated_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    twins: list[int] = field(default_factory=list)  # others that read the same: open for a fixed one, else fixed
    link: str = ""  # the sheet's own address, for the ticket text

    @property
    def collected_at(self) -> str | None:
        """When the oldest of the data the check read was collected: what it says is no newer than that."""
        return min((at for _, at in self.sources if at), default=None)

    @property
    def collected_word(self) -> str:
        """ "the oldest collected" when its data sources were read on different days, before ``collected_at``."""
        return "the oldest collected" if len({at[:10] for _, at in self.sources if at}) > 1 else "collected"

    @property
    def found(self) -> str:
        """What was found, short enough for a title: more than the check's own name, which says it of no one."""
        first = said(self.key, self.subject, self.detail[0] if self.detail else "").rstrip(".")
        more = f" and {len(self.detail) - 1} more" if len(self.detail) > 1 else ""
        return textwrap.shorten(first, TITLE_MAX, placeholder="…") + more

    @property
    def ticket(self) -> str:
        """Plain text for a PSA ticket or an email: the client, the problem, the evidence, the fix, the source."""
        lines = [
            f"{self.tenant['name']}: {self.found}{self._standing}",
            f"{self.subject_kind}: {self.subject}",
            f"Severity: {self.severity.capitalize()} ({self._open_since()})",
        ]
        if said := self._status_line():
            lines.append(said)
        if self.detail:
            lines.append("What was found: " + "; ".join(self.detail))
        today = self.summary or (f"it couldn't be checked: {self.unread}" if self.unread else "")
        lines.append(f"Check: {self.title}" + (f". Today: {today.rstrip('.')}." if today else ""))
        if self.evidence:
            lines.append("Evidence:")
            lines += [f"- {label}: {_plain(value)}" for label, value in self.evidence]
        if self.fix and self.status != "resolved":
            lines.append("Fix:" if self.status != "accepted" else "If it's no longer accepted:")
            lines += [f"{n}. {step}" for n, step in enumerate(self.fix, 1)]
        if self.notice:
            lines.append(f"Who would notice: {self.notice.text}")
        source = "Office Sentry"
        if self.sources:
            source += ", " + ", ".join(name for name, _ in self.sources)
        if self.unconfirmed:
            source += f", last seen {self.unconfirmed}"
        elif self.collected_at:
            source += f", {self.collected_word} {when(self.collected_at)}"
        lines.append(f"Source: {source}")
        if self.link:
            lines.append(f"Link: {self.link}")
        return "\n".join(lines)

    @property
    def _standing(self) -> str:
        """What a title adds when the finding isn't simply open, so nobody works on it as if it were."""
        if self.status == "resolved":
            return " (resolved)"
        if self.status == "accepted":
            return " (accepted risk)"
        return f" (last seen {self.unconfirmed})" if self.unconfirmed else ""

    def _status_line(self) -> str:
        """Where it stands, for whoever reads the ticket without the sheet. Why a risk was accepted isn't in it: that
        was written for the team, and a ticket or an email can go to anyone."""
        f = self.finding
        said = []
        if self.status == "resolved":
            said.append(f"resolved on {day(f['resolved_at'])}, so there's nothing to do")
        elif self.status == "accepted":
            until = (
                f", to be reviewed on {day(f['accepted_until'])}" if f["accepted_until"] else ", with no review date"
            )
            said.append(f"still there, and accepted as a risk on {day(f['accepted_at'])}{until}")
        elif self.status == "lapsed":
            said.append(f"accepted as a risk until {day(f['accepted_until'])}, and now due for review")
        if self.unconfirmed:
            said.append(
                f"last seen on {self.unconfirmed} and it couldn't be checked again since, so make sure it still applies"
            )
        return f"Status: {'; '.join(said)}." if said else ""

    def _open_since(self) -> str:
        first = day(self.finding["first_seen"])
        if self.status == "resolved":
            return f"first seen {first}, resolved {day(self.finding['resolved_at'])}"
        return f"open since {first}" + (f", {plural(self.days_open, 'day')}" if self.days_open else "")

    def email(self, contact: dict) -> str:
        """A ``mailto:`` link that opens the person's own mail app with the finding written up for the
        client's contact. Office Sentry sends nothing itself."""
        name = (contact["name"] or "").strip()
        greeting = f"Hello {name.split()[0]}," if name else "Hello,"
        opening, closing = (
            "found something that needs fixing",
            ("We can take care of this for you. Reply to this email and we'll arrange it."),
        )
        if self.status == "resolved":
            opening, closing = "no longer find the problem below", "There's nothing you need to do."
        elif self.status == "accepted":
            opening = "still find something that has been accepted as a risk"
            closing = "There's nothing you need to do. Reply to this email if you'd like us to look at it again."
        elif self.unconfirmed:
            opening = "found something we haven't been able to check again since"
            closing = "We'll make sure it still applies before changing anything. Reply to this email if you know more."
        body = f"{greeting}\n\nOur checks on your Microsoft 365 {opening}:\n\n{self.ticket}\n\n{closing}\n"
        subject = f"{self.tenant['name']}: {self.found}{self._standing} ({self.severity.capitalize()})"
        return f"mailto:{quote(contact['email'], safe='@')}?subject={quote(subject)}&body={quote(body)}"


@dataclass
class Part:
    """One finding on a ``GroupSheet``."""

    id: int
    title: str  # the check's problem name
    severity: str
    detail: str
    since: str  # the day it was first seen


@dataclass
class GroupSheet:
    """Everything open about one person, device or item, as one job (``finding_groups``)."""

    tenant: dict
    about: finding_groups.Together
    href: str | None = None  # its page, when it has one
    line: str = ""  # what one fix answers (``one_fix``)
    parts: list[Part] = field(default_factory=list)  # worst first
    evidence: list[tuple[str, object]] = field(default_factory=list)
    fix: list[tuple[str, list[str]]] = field(default_factory=list)  # (check, its steps), each step once
    sources: list[tuple[str, str | None]] = field(default_factory=list)
    link: str = ""

    @property
    def severity(self) -> str:
        return self.about.severity

    @property
    def collected_at(self) -> str | None:
        return min((at for _, at in self.sources if at), default=None)

    @property
    def ticket(self) -> str:
        """Plain text for one PSA ticket or email about all of it."""
        about = self.about
        many = plural(len(self.parts), "finding")
        lines = [
            f"{self.tenant['name']}: {many} on {about.label}",
            f"{about.noun.capitalize()}: {about.value}" + (f" ({about.owner})" if about.owner else ""),
            f"Severity: {self.severity.capitalize()}, the worst of the {len(self.parts)}",
        ]
        lines.append("What was found:")
        lines += [
            f"{n}. {p.severity.title()}: {p.detail.rstrip('.') or p.title} (check: {p.title}; first seen {p.since})"
            for n, p in enumerate(self.parts, 1)
        ]
        if self.line:
            lines.append(self.line)
        if self.evidence:
            lines.append("Evidence:")
            lines += [f"- {label}: {_plain(value)}" for label, value in self.evidence]
        if self.fix:
            lines.append("Fix:")
            for title, told in self.fix:
                lines.append(f"{title}:")
                lines += [f"- {step}" for step in told]
        source = "Office Sentry"
        if self.sources:
            source += ", " + ", ".join(name for name, _ in self.sources)
        if self.collected_at:
            source += f", the oldest collected {when(self.collected_at)}"
        lines.append(f"Source: {source}")
        if self.link:
            lines.append(f"Link: {self.link}")
        return "\n".join(lines)


def _plain(value) -> str:
    """A fact's value as plain text (a long list whole, a link its text)."""
    if isinstance(value, Many):
        return ", ".join(str(p) for p in value.parts)
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(str(v) for v in value)
    return str(value)


def _username(conn, user_id: int | None) -> str:
    row = conn.execute("SELECT username FROM users WHERE id = ?", (user_id,)).fetchone() if user_id else None
    return row["username"] if row else ""


def _decided_before(conn, finding_id: int) -> list[tuple[str, str]]:
    """Each acceptance that ended, newest first: who accepted the risk and why, and how that ended."""
    out = []
    for a in conn.execute(
        "SELECT * FROM finding_acceptances WHERE finding_id = ? ORDER BY ended_at DESC, id DESC", (finding_id,)
    ):
        by = f" by {a['accepted_by']}" if a["accepted_by"] else ""
        owner = f", looked after by {a['owner']}" if a["owner"] else ""
        why = f": {a['accepted_note'].rstrip('.')}" if a["accepted_note"] else ""
        ended = day(a["ended_at"])
        if a["returned"]:
            end = f"It was fixed and came back on {ended}, so it needs another look"
        elif a["renewed"]:
            end = f"Accepted again on {ended}"
        else:
            end = f"Withdrawn on {ended}" + (f" by {a['ended_by']}" if a["ended_by"] else "")
        out.append(("Accepted before", f"{day(a['accepted_at'])}{by}{owner}{why}. {end}."))
    return out


def steps(recommendation: str) -> list[str]:
    """The recommendation as numbered steps: one sentence each, as ``RuleResult.action`` cuts the first."""
    text = " ".join((recommendation or "").split())
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+(?=[A-Z\"'(])", text) if s.strip()]


def _account_evidence(conn, tenant, user_id: str, category: str, now: datetime, opens: Opens) -> tuple[list, list, str]:
    """Facts about the account from its page, the other things flagged on it, and its display name."""
    # Only what the page repeats from a log or shared files, and what licences cost: the reports it's joined with are
    # built whole, for its page.
    p = profile.build(conn, tenant, user_id, now, opens=lambda key: key in REPEATED | set(COSTS_IN) and opens(key))
    if p is None:
        return [], [], ""
    wanted = {"Account type", "Sign-in", "Source", "Created", "Password last changed", "Password expires"}
    facts = [(label, value) for label, value in p.account if label in wanted]
    parts = {x.key: x for x in p.parts}
    focus = PART_OF_CATEGORY.get(category, ())
    for key in focus:
        if (part := parts.get(key)) and not part.unavailable:
            facts += _part_facts(part)
    for key in SUMMARY_PARTS:
        part = parts.get(key)
        if part is None or key in focus or part.unavailable or not part.summary:
            continue
        facts.append((part.title, part.summary))
    return facts[:EVIDENCE_LIMIT], p.attention, p.name


def _part_facts(part) -> list[tuple[str, object]]:
    """A part's facts; one that only has tables (Admin roles) gives each table's first rows as one fact,
    "Global Administrator (Active, Whole directory); Exchange Administrator (Eligible (PIM), Whole directory)"."""
    if part.facts:
        return list(part.facts)
    facts = []
    for table in part.tables:
        rows = [r for r in table.rows if r]
        if not rows:
            continue
        items = []
        for row in rows[:TABLE_ROWS]:
            rest = ", ".join(t for t in (_plain(v) for v in row[1:3]) if t)
            items.append(f"{_plain(row[0])} ({rest})" if rest else _plain(row[0]))
        if len(rows) > TABLE_ROWS:
            items.append(f"+{len(rows) - TABLE_ROWS} more")
        facts.append((table.title, "; ".join(items)))
    if not facts and part.summary:
        facts.append((part.title, part.summary))
    return facts


def _in_first_collection(conn, tenant_id: int, first_seen: str | None) -> bool:
    """Was the finding already there when the client was first collected, rather than appearing later? The
    findings of one sync share a timestamp, so the first sync's is the earliest; that holds unless a collection
    was queued (the next night's, or a refresh) between the first run finishing and that sync."""
    if not first_seen:
        return False
    earliest = conn.execute("SELECT MIN(first_seen) FROM findings WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    if first_seen != earliest:
        return False
    first_done = conn.execute(
        "SELECT MIN(finished_at) FROM runs WHERE tenant_id = ? AND finished_at IS NOT NULL", (tenant_id,)
    ).fetchone()[0]
    if not first_done:
        return False
    later = conn.execute(
        "SELECT 1 FROM runs WHERE tenant_id = ? AND created_at > ? AND created_at < ? LIMIT 1",
        (tenant_id, first_done, first_seen),
    ).fetchone()
    return later is None


def _object_href(snap: TenantSnapshot, subject: str) -> str | None:
    """The page of the mailbox, group or site the finding names, if it has one."""
    probe = Section("Finding", ["Account or item"], rows=[[subject]], flags=[None])
    try:
        link_pages([probe], page_index(snap))
    except Exception:  # odd stored data mustn't take the sheet down
        return None
    cell = probe.rows[0][0]
    return getattr(cell, "page_href", None) or None


def _elsewhere(conn, others: list, key: str, now: datetime) -> list[Elsewhere]:
    if not others:
        return []
    matrix = rollups.check_matrix(conn, others)
    found = []
    for row in matrix.rows:
        cell = row.cells.get(key)
        if cell and cell.status == "fail":
            found.append(Elsewhere(row.tenant, cell.count, cell.summary))
    found.sort(key=lambda e: (-e.count, e.tenant["name"].lower()))
    return found


def _sources(snap: TenantSnapshot, read: list[str]) -> list[tuple[str, str | None]]:
    """The data sources a check read, by name, with when each was collected."""
    return [(REGISTRY[c].title, snap.last_read(c)) for c in read if c in REGISTRY]


def _in_order(row) -> tuple:
    """Worst first, then as the Findings page has them (``findings_report``)."""
    return SEVERITY_RANK.get(row["severity"], 9), row["rule_key"], str(row["subject"]).lower()


def _part_of(row, things: finding_groups.Things, judged: datetime) -> Part:
    detail = with_note(row["detail"], not_rechecked(row["last_seen"], judged))
    if things.names_another(row):
        detail = f"{row['subject']}: {detail}" if detail else row["subject"]
    return Part(
        row["id"], PROBLEM_NAMES.get(row["rule_key"], row["rule_key"]), row["severity"], detail, day(row["first_seen"])
    )


def _beside(sheet: Sheet, things: finding_groups.Things, rows: list, judged: datetime) -> None:
    """What else is open about the same thing, and everything that's one job with this finding. An account's page
    already says what else is flagged on it (``attention``), so only other things list theirs here."""
    f, tid = sheet.finding, sheet.tenant["id"]
    itself, thing = things.itself(f), things.of(f)
    rows = sorted(rows, key=_in_order)
    if itself.kind not in (finding_groups.PERSON, finding_groups.CLIENT):
        same = [r for r in rows if things.itself(r) == itself]
        sheet.noun = things.together(itself, same or [f]).noun
        sheet.also = [_part_of(r, things, judged) for r in same if r["id"] != f["id"]]
    mine = [r for r in rows if things.of(r) == thing]
    if f["id"] in {r["id"] for r in mine}:
        about = things.together(thing, mine)
        if about.one_job:
            sheet.job = (about.label, len(mine), f"/tenants/{tid}/findings/{f['id']}/together")


def together(
    conn,
    tenant,
    finding,
    rows: list,
    now: datetime | None = None,
    link: str = "",
    opens: Opens = finding_groups.nobody,
) -> GroupSheet | None:
    """The sheet for everything open about what ``finding`` is about, or None when that isn't one job: it's the only
    one, a setting for the whole client, or no longer open. ``rows`` are the open findings its reader may see, accepted
    risks left out."""
    now = now or datetime.now(UTC)
    snap = TenantSnapshot(conn, tenant)
    things = finding_groups.Things(snap, now, opens)
    thing = things.of(finding)
    mine = [r for r in rows if things.of(r) == thing]
    if finding["id"] not in {r["id"] for r in mine}:
        return None
    about = things.together(thing, sorted(mine, key=_in_order))
    if not about.one_job:
        return None
    rules = {r.key: r for r in RULES}
    judged = judged_at(conn, tenant["id"], now)
    sheet = GroupSheet(dict(tenant), about, things.href(thing), link=link)
    sheet.parts = [_part_of(r, things, judged) for r in about.rows]
    sheet.line = one_fix.line(things, about, {r["id"] for r in about.rows if not_rechecked(r["last_seen"], judged)})

    watched = Watching(snap)
    keys = {r["rule_key"] for r in about.rows} & rules.keys()
    told = {r.key: r.recommendation for r in judge(watched, now, only=keys)} if snap.runs else {}
    said: set[str] = set()
    for key in dict.fromkeys(r["rule_key"] for r in about.rows):
        if key not in rules:
            continue
        new = [s for s in steps(told.get(key) or rules[key].recommendation) if s not in said]
        said.update(new)
        if new:
            sheet.fix.append((rules[key].problem, new))
    sheet.sources = _sources(snap, watched.read)
    itself = any(things.itself(r) == thing for r in mine)  # and not only the cause of findings on something else
    if thing.kind == finding_groups.PERSON and (itself or opens("all-users")):
        sheet.evidence = _account_evidence(conn, tenant, thing.id, "", now, opens)[0]
    return sheet


def build(
    conn,
    tenant,
    finding,
    others: list = (),
    staff: bool = True,
    now: datetime | None = None,
    link: str = "",
    opens: Opens = everything,
    beside: list = (),
) -> Sheet:
    """The sheet for one stored finding. ``others`` are the other clients the viewer sees (for "Elsewhere");
    ``staff`` False leaves out the team's own notes. ``link`` is the sheet's address for the ticket text.
    ``opens`` is whether the viewer can open a report on this client, by its key, as on the account's own page.
    ``beside`` are the client's open findings the viewer may see, accepted risks left out: what else is open about the
    same thing comes from them."""
    now = now or datetime.now(UTC)
    f = dict(finding)
    rule = next((r for r in RULES if r.key == f["rule_key"]), None)
    severity = f["severity"] if f["severity"] in SEVERITY_RANK else "info"
    sheet = Sheet(
        f,
        dict(tenant),
        f["rule_key"],
        rule.problem if rule else f["rule_key"],
        rule.category if rule else "",
        severity,
        f["subject"],
        detail=[d for d in (f["detail"] or "").split("; ") if d],
        generated_at=now,
        link=link,
    )
    ts = now.strftime(ISO)
    first = datetime.strptime(f["first_seen"], ISO).replace(tzinfo=UTC) if f["first_seen"] else now
    sheet.days_open = max((now - first).days, 0)
    accepted = bool(f["accepted_at"]) and (f["accepted_until"] is None or f["accepted_until"] > ts)
    if f["resolved_at"]:
        sheet.status = "resolved"
    elif accepted:
        sheet.status = "accepted"
    elif f["accepted_at"]:
        sheet.status = "lapsed"

    snap = TenantSnapshot(conn, tenant)
    watched = Watching(snap)
    if rule and snap.runs:
        result = judge(watched, now, only={rule.key})
        if result:
            sheet.summary = result[0].summary if result[0].status != "unavailable" else ""
            sheet.unread = result[0].summary.rstrip(".") if result[0].status == "unavailable" else ""
            sheet.fix = steps(result[0].recommendation)
    if not sheet.fix and rule:
        sheet.fix = steps(rule.recommendation)
    late = not f["resolved_at"] and not_rechecked(f["last_seen"], judged_at(conn, tenant["id"], now))
    sheet.unconfirmed = day(f["last_seen"]) if late else ""
    sheet.sources = _sources(snap, watched.read)
    if not f["resolved_at"]:
        try:
            sheet.notice = who_would_notice.of(snap, f["rule_key"], now, opens)
        except Exception:  # odd stored data mustn't take the sheet down
            logging.getLogger(__name__).exception("Couldn't tell who would notice %s", f["rule_key"])

    # The account or item: a person's page and its facts, or an object's page.
    people = people_index(snap)
    user_id = f["object_id"] if f["object_id"] in set(people.values()) else people.get(f["subject"].lower())
    if user_id:
        sheet.subject_kind = "Account"
        sheet.subject_href = user_path(tenant["id"], user_id)
        sheet.evidence, sheet.attention, _ = _account_evidence(conn, tenant, user_id, sheet.category, now, opens)
        sheet.attention = [a for a in sheet.attention if a.text not in sheet.detail][:3]
    else:
        sheet.subject_href = _object_href(snap, f["subject"])
    if beside:
        try:
            things = finding_groups.Things(snap, now, opens)
            sheet.subject_href = sheet.subject_href or things.href(things.itself(f))
            _beside(sheet, things, list(beside), judged_at(conn, tenant["id"], now))
        except Exception:
            logging.getLogger(__name__).exception("Couldn't tell what else is open beside finding %s", f["id"])

    sheet.twins = [
        r["id"]
        for r in conn.execute(
            "SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ? AND subject = ? AND id <> ?"
            " AND (resolved_at IS NULL) = ? ORDER BY last_seen DESC, id DESC",
            (tenant["id"], f["rule_key"], f["subject"], f["id"], int(bool(f["resolved_at"]))),
        )
    ]

    # History: the finding's own dates, then what the team did with it.
    first_note = " (in the first collection)" if _in_first_collection(conn, tenant["id"], f["first_seen"]) else ""
    if f["check_update"] == OPENED and not f["reopened_at"]:
        first_note = ", when an update to Office Sentry changed this check"
        if rule and rule.starts_quiet:
            first_note = ", when this check first ran for the client"
    sheet.history.append(("First seen", day(f["first_seen"]) + first_note))
    if f["reopened_at"]:
        sheet.history.append(("Came back", f"{day(f['reopened_at'])}, after closing once"))
    if f["resolved_at"]:
        why = {
            CLOSED: ", when this check changed or was switched off",
            ENDED: ", because the link or access reached its end date. Nobody had to fix it",
        }.get(f["check_update"], "")
        sheet.history.append(("Resolved", day(f["resolved_at"]) + why))
    elif f["last_seen"]:
        why = ". It couldn't be checked again since, so it may have changed" if late else ""
        sheet.history.append(("Last seen", when(f["last_seen"]) + why))
    if f["accepted_at"]:
        until = f" until {day(f['accepted_until'])}" if f["accepted_until"] else ""
        by = f["accepted_by"] if staff else our_name.ours(conn)
        text = f"by {by} on {day(f['accepted_at'])}{until}"
        if sheet.status == "lapsed":
            text += ", now due for review"
        if f["accepted_note"]:
            text += f": {f['accepted_note']}"
        sheet.history.append(("Accepted" if accepted else "Was accepted", text))
        owner = _username(conn, f.get("accepted_owner")) if staff else ""
        if owner:
            sheet.history.append(("Looked after by", owner))
    if staff:  # what the team decided before, and when it changed its mind, is its own business
        sheet.history += _decided_before(conn, f["id"])
    if staff and f.get("handed_to"):  # who holds it is the team's business, never a client's
        holder = _username(conn, f["handed_to"])
        if holder:
            by = f" by {f['handed_by']}" if f["handed_by"] and f["handed_by"] != holder else ""
            sheet.history.append(("Handed to", f"{holder}{by} on {day(f['handed_at'])}"))
    if staff and f.get("do_by"):
        sheet.history.append(("Do by", day(f["do_by"])))
    if staff and f.get("in_hand_at"):
        sheet.history.append(("In hand", f"since {day(f['in_hand_at'])}, says {f['in_hand_by']}"))
    if staff and f.get("outside_at"):  # a client is never told by us
        why = f": {f['outside_note']}" if f["outside_note"] else ""
        sheet.history.append(("Not part of our service", f"says {f['outside_by']}, {day(f['outside_at'])}{why}"))
    if staff and f.get("snoozed_until") and f["snoozed_until"] > ts:
        sheet.history.append(("Snoozed", f"until {day(f['snoozed_until'])} by {f['snoozed_by']}, out of Today's list"))

    sheet.actions = [
        dict(r)
        for r in conn.execute(
            "SELECT * FROM report_actions WHERE tenant_id = ? AND rule_key = ? ORDER BY position, id",
            (tenant["id"], f["rule_key"]),
        )
    ]
    where = "" if staff else " AND visibility = 'client'"
    sheet.notes = [
        dict(r)
        for r in conn.execute(
            f"SELECT * FROM finding_notes WHERE tenant_id = ? AND rule_key = ? AND subject IN ('', ?){where}"
            " ORDER BY id",
            (tenant["id"], f["rule_key"], f["subject"]),
        )
    ]
    if not staff:
        by = our_name.ours(conn)
        sheet.notes = [n | {"created_by": our_name.starting(by)} for n in sheet.notes]
    for p in projects.CATALOG:  # an accepted or fixed finding calls for no project, so its page may not have one
        if f["rule_key"] in p.checks and sheet.status in ("open", "lapsed"):
            sheet.project = (p.title, f"/tenants/{tenant['id']}/projects#project-{p.key}")
            break

    sheet.others = len(others)
    sheet.elsewhere = _elsewhere(conn, list(others), f["rule_key"], now)
    return sheet
