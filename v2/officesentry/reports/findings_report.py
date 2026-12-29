"""The Findings page as a report: open findings, accepted risks and resolved findings as tables.

Built from the ``findings`` table (``findings.sync`` keeps it), not from a snapshot, so it isn't a
registered detail report. It returns the same ``DataReport`` of ``Section``s, so the page uses the
shared report table (``views``: value filters, saved views, sort and hidden columns) and the PDF,
XLSX and CSV downloads apply the same view. Each table groups its rows by check under collapsible
headings (``Section.group``); row keys are finding ids, for the accept and undo actions.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Collection
from dataclasses import replace
from datetime import UTC, datetime, timedelta

from .. import our_name
from ..checks import RULES, SEVERITY_RANK, evaluate
from ..findings import ENDED, OPENED, judged_at, not_rechecked, with_note
from ..severity import PROBLEMS
from ..snapshot import TenantSnapshot
from ..text import plural
from ..times import ISO
from . import one_fix, views
from .data_reports import DataReport, Grouping, Heading, Rows, Section, Tile, UserLink, people_index, user_path
from .finding_groups import Opens, Things, about, nobody
from .monthly_review import checks_note, rollup_row
from .summary import LEFT_OUT, NOT_CHECKED

KEY = "findings"  # saved views for the Open page
LINK_ENDED = "Not fixed by anyone: the link or access reached its end date"
RESOLVED_KEY = "findings-resolved"  # and for the Resolved page
TITLES = {KEY: "Findings", RESOLVED_KEY: "Resolved findings"}

OPEN = "Open findings"
ACCEPTED = "Accepted risks"
RESOLVED = "Resolved findings"
CHECK = "Check"
SUBJECT = "Account or item"
DETAIL = "Detail"
THING = "thing"  # ``by=open-findings:thing``: the open findings by who or what they're about
SEVERITY = "Severity"
FIRST_SEEN = "First seen"

# With a finding's sheet open beside the table, these columns wait in the Columns menu (the sheet shows them).
COMPACT_OPTIONAL = {
    OPEN: ("Category", FIRST_SEEN),
    ACCEPTED: ("Accepted by", "Reason", "Review on", FIRST_SEEN),
    RESOLVED: (FIRST_SEEN,),
}
_ORDER = (
    "CASE severity WHEN 'critical' THEN 0 WHEN 'high' THEN 1 WHEN 'medium' THEN 2"
    " WHEN 'low' THEN 3 ELSE 4 END, rule_key, subject COLLATE NOCASE"
)


def is_accepted(row, now: datetime) -> bool:
    """Accepted and not past its review date (the same test as ``findings.lifecycle_map``)."""
    return bool(row["accepted_at"]) and (row["accepted_until"] is None or row["accepted_until"] > now.strftime(ISO))


def _day(value: str | None) -> str:
    return (value or "")[:10]


def _by_check(rows: list) -> list:
    """One check's findings together, the check with the worst finding first (the rows arrive worst first)."""
    order: dict[str, int] = {}
    for row in rows:
        order.setdefault(row["rule_key"], len(order))
    return sorted(rows, key=lambda r: order[r["rule_key"]])


class _Builder:
    def __init__(self, conn, tenant, now: datetime):
        self.tenant = dict(tenant)
        self.now = now
        self.rules = {r.key: r for r in RULES}
        snap = TenantSnapshot(conn, tenant)
        self.snap = snap
        self.people = people_index(snap)
        self.user_ids = set(self.people.values())
        self.sources = [
            (
                "Microsoft 365",
                max(snap.last_reads(), default=None),
            )
        ]
        self.anchors: set[str] = set()

    def checked(self) -> bool:
        """Whether any check could run on what is held. Not before a first collection has worked, and not when
        the only data collected feeds no check (a Secure Score alone)."""
        return bool(self.snap.runs) and any(r.status != "unavailable" for r in evaluate(self.snap, self.now))

    def title(self, rule_key: str) -> str:
        rule = self.rules.get(rule_key)
        return rule.problem if rule else rule_key

    def subject(self, row):
        """The account or item, linked to the person's page when it is one."""
        user_id = (
            row["object_id"] if row["object_id"] in self.user_ids else self.people.get(str(row["subject"]).lower())
        )
        return UserLink(row["subject"], user_path(self.tenant["id"], user_id)) if user_id else row["subject"]

    def section(self, title: str, columns: list[str], rows: list, cells_of, intro: str, empty: str) -> Section:
        section = Section(
            title,
            columns,
            intro=intro,
            empty=empty,
            flag_name=SEVERITY,
            group=CHECK,
            filter_columns=(CHECK,),
            review=title == OPEN,
            about=(SUBJECT, CHECK),  # and the finding's own id (``new_lists``)
        )
        for row in _by_check(rows):
            check = self.title(row["rule_key"])
            cells = cells_of(row, check)
            cells[0] = self.subject(row)
            section.add(cells, row["severity"] if row["severity"] in SEVERITY_RANK else None, row["id"])
            # "#check-<key>" (from Recommended projects and the check matrix) opens the check's first group.
            anchor = f"check-{row['rule_key']}"
            if check not in section.group_ids and anchor not in self.anchors:
                section.group_ids[check] = anchor
                self.anchors.add(anchor)
        return section


def _groupings(b: _Builder, section: Section, rows: list, opens: Opens, judged: datetime) -> dict[str, Grouping]:
    """The other ways the open findings can be grouped. Odd stored data costs the choice, never the findings."""
    try:
        return {THING: _by_thing(b, section, rows, opens, judged)} if rows else {}
    except Exception:
        logging.getLogger(__name__).exception("Couldn't group the findings of client %s", b.tenant["id"])
        return {}


def _by_thing(b: _Builder, section: Section, rows: list, opens: Opens, judged: datetime) -> Grouping:
    """The open findings by the person, device or item each is about (``finding_groups``). ``rows`` are the findings in
    the table, which already leaves out what its reader can't see."""
    things = Things(b.snap, b.now, opens)
    groups = things.group(rows)
    at = {f["id"]: n for n, g in enumerate(groups) for f in g.rows}
    unchecked = {f["id"] for f in rows if not_rechecked(f["last_seen"], judged)}
    base = f"/tenants/{b.tenant['id']}/findings"
    headings = [
        Heading(
            g.label,
            g.value,
            g.side,
            one_fix.line(things, g, unchecked) if g.one_job else "",
            anchor=g.anchor,
            href=f"{base}/{g.rows[0]['id']}/together" if g.one_job else "",
            action="One ticket" if g.one_job else "",
        )
        for g in groups
    ]
    found = {f["id"]: f for f in rows}
    where = section.columns.index(DETAIL)
    cells = {
        n: {DETAIL: ": ".join(t for t in (found[key]["subject"], str(section.rows[n][where])) if t)}
        for n, key in enumerate(section.keys)
        if things.names_another(found[key])
    }
    total = f"{plural(len(rows), 'finding')}, {about(groups)}."
    return Grouping("person, device or item", SUBJECT, headings, [at[k] for k in section.keys], cells, total)


def build(
    conn,
    tenant,
    resolved: bool = False,
    now: datetime | None = None,
    compact: bool = False,
    without: Collection[str] = (),
    opens: Opens = nobody,
) -> DataReport:
    """Open findings and accepted risks, or (``resolved``) the findings a later collection no longer saw.
    ``compact`` (a finding's sheet open beside the table) starts each table on the columns that fit a
    laptop with the sheet; the rest are in Columns, and downloads keep them. ``without`` are the checks left out
    of the client's copy of the month (``web/reporting.left_out_checks``). ``opens`` is whether the reader opens a
    report on this client, by its key: what's said beside a person or device comes from others, and only the page
    passes it."""
    now = now or datetime.now(UTC)
    b = _Builder(conn, tenant, now)
    aside = COMPACT_OPTIONAL if compact else {}
    if resolved:
        report = DataReport(
            RESOLVED_KEY,
            "Resolved findings",
            "Findings a later collection no longer saw. They're kept for the period set in Data "
            "retention, and reopen if the problem comes back.",
            b.tenant,
            now,
            sources=b.sources,
        )
        rows = conn.execute(
            f"SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NOT NULL ORDER BY {_ORDER}", (tenant["id"],)
        ).fetchall()
        rows = [f for f in rows if f["rule_key"] not in without]
        section = b.section(
            RESOLVED,
            [SUBJECT, CHECK, "Detail", FIRST_SEEN, "Resolved"],
            rows,
            lambda f, check: [
                f["subject"],
                check,
                with_note(f["detail"], LINK_ENDED if f["check_update"] == ENDED else ""),
                _day(f["first_seen"]),
                _day(f["resolved_at"]),
            ],
            "",
            "Nothing resolved yet. Findings move here when a later collection no longer sees the problem.",
        )
        section.optional = aside.get(RESOLVED, ())
        report.sections = [section]
        recent = sum(_aged(f["resolved_at"], "lt30", now) for f in rows)
        report.tiles = [
            Tile(RESOLVED, len(rows), "kept for the retention period", "ok" if rows else None),
            Tile(
                "Resolved in the last 30 days",
                recent,
                "",
                "ok" if recent else None,
                rows=Rows(RESOLVED, age=("Resolved", "lt30")),
            ),
        ]
        return report

    report = DataReport(
        KEY,
        "Findings",
        "Each row is an account or setting a check flagged. Findings close on their own once the "
        "next collection no longer sees the problem.",
        b.tenant,
        now,
        sources=b.sources,
    )
    rows = conn.execute(
        f"SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL ORDER BY {_ORDER}", (tenant["id"],)
    ).fetchall()
    every = rows
    rows = [f for f in rows if f["rule_key"] not in without]
    open_rows = [f for f in rows if not is_accepted(f, now)]
    accepted = [f for f in rows if is_accepted(f, now)]
    category = {r.key: r.category for r in RULES}
    judged = judged_at(conn, tenant["id"], now)

    def detail(f) -> str:
        return with_note(f["detail"], not_rechecked(f["last_seen"], judged))

    # What a client's own page leaves out, it says so: "No open findings" would be untrue.
    left_out = any(not is_accepted(f, now) for f in every if f["rule_key"] in without and f["severity"] in PROBLEMS)
    findings = b.section(
        OPEN,
        [SUBJECT, CHECK, "Detail", "Category", FIRST_SEEN],
        open_rows,
        lambda f, check: [f["subject"], check, detail(f), category.get(f["rule_key"], ""), _day(f["first_seen"])],
        "",
        "No open findings. Either everything passed or no data has been collected yet.",
    )
    by = our_name.starting(our_name.ours(conn))  # one copy of this serves the team and the client
    risks = b.section(
        ACCEPTED,
        [SUBJECT, CHECK, "Detail", "Accepted by", "Reason", "Review on", FIRST_SEEN],
        accepted,
        lambda f, check: [
            f["subject"],
            check,
            detail(f),
            by,
            f["accepted_note"],
            _day(f["accepted_until"]),
            _day(f["first_seen"]),
        ],
        "Accepted on purpose, so they're left out of the totals and the monthly review's findings. "
        "Each one comes back on its review date.",
        "Nothing has been accepted on purpose.",
    )
    findings.groupings = _groupings(b, findings, open_rows, opens, judged)
    findings.optional = aside.get(OPEN, ())
    risks.optional = aside.get(ACCEPTED, ())
    report.sections = [findings, risks]

    severe = sum(1 for f in open_rows if f["severity"] in ("critical", "high"))
    serious = len({f["rule_key"] for f in open_rows if f["severity"] in ("critical", "high")})  # as the review counts
    since = now - timedelta(days=30)
    new = sum(_aged(f["first_seen"], "lt30", now) for f in open_rows)
    old = sum(_aged(f["first_seen"], "gt90", now) for f in open_rows)
    updated = sum(1 for f in open_rows if f["check_update"] == OPENED and _aged(f["first_seen"], "lt30", now))
    checks = len({f["rule_key"] for f in open_rows})
    if not rows and not b.checked():
        # No check could run: "0 open" in green would say the client is clean.
        findings.empty = "No findings yet. No check has been able to run on this client's data."
        report.tiles = [Tile(OPEN, "–", NOT_CHECKED), Tile("Critical or high", "–", NOT_CHECKED)]
        return report
    # With most checks unable to run, what was found is true, and a 0 isn't known to be one.
    partly = checks_note(rollup_row(conn, tenant, cached=True))
    if partly and not open_rows:
        findings.empty = f"Nothing found yet. {partly}, so there may be more to find."
    if left_out:
        findings.intro = LEFT_OUT
        findings.empty = "Nothing else to show here."
        partly = partly or "not everything is shown"

    def known(n: int):
        return n if n or not partly else "–"

    report.tiles = [
        Tile(
            OPEN,
            known(len(open_rows)),
            partly or (f"from {checks} check{'s' if checks != 1 else ''}" if open_rows else ""),
            "warn" if open_rows else None if partly else "ok",
        ),
        Tile(
            "Critical or high",
            known(severe),
            f"in {plural(serious, 'serious problem')}, fix these first"
            if severe
            else partly
            if left_out
            else NOT_CHECKED
            if partly
            else "",
            "bad" if severe else None if partly else "ok",
            rows=Rows(OPEN, {SEVERITY: ["critical", "high"]}) if severe or not partly else None,
        ),
        Tile(
            "First seen in 30 days",
            known(new),
            f"since {since.day} {since:%b}"
            + (f", {updated} because a check changed, not the client" if updated else ""),
            rows=Rows(OPEN, age=(FIRST_SEEN, "lt30")) if new or not partly else None,
        ),
        Tile("Open over 90 days", old, "", "warn" if old else None, rows=Rows(OPEN, age=(FIRST_SEEN, "gt90"))),
        Tile(ACCEPTED, len(accepted), "left out of the totals"),
    ]
    return report


def _aged(at: str | None, preset: str, now: datetime) -> bool:
    """Whether a finding's date is in a preset of the table's date filter, counted as that counts it (whole days), so
    a figure and the rows it opens agree."""
    return views.is_age(views.as_date(_day(at)), preset, now.date())


def handed_to_you(report: DataReport, ids: set[int]) -> DataReport:
    """The Findings page's Handed to me view: the open findings table cut to ``ids``, the findings handed to the
    person looking. Who holds a finding is the team's own business, so it narrows the rows and never becomes a
    column that a download or a client could see. The tiles count the whole client, so they're left out."""
    section = report.sections[0]
    keep = [i for i, key in enumerate(section.keys) if key in ids]
    section.rows = [section.rows[i] for i in keep]
    section.flags = [section.flags[i] for i in keep]
    section.keys = [section.keys[i] for i in keep]
    for key, way in section.groupings.items():
        # What a heading says is about all its findings, and some of them may be somebody else's.
        whole, left = Counter(way.of), Counter(way.of[i] for i in keep)
        section.groupings[key] = replace(
            way,
            headings=[replace(h, line="" if left[n] < whole[n] else h.line) for n, h in enumerate(way.headings)],
            of=[way.of[i] for i in keep],
            cells={n: way.cells[i] for n, i in enumerate(keep) if i in way.cells},
            intro="",
        )
    section.empty = (
        "Nothing open here is handed to you. A finding someone hands you, from its sheet or from Today, shows here."
    )
    report.sections = [section]
    report.tiles = []
    return report
