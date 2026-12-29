"""A client's first report is a starting point, and the second says what has improved since.

The first report for a client the MSP already looks after used to open with a critical gap "that should be fixed now",
as if they had been neglected. It has the same findings and figures as any other, but it opens with where things stand
today and what to do first, with the MSP's plan for each (``summary.monthly``, ``summary.decisions``). The next one
compares with it (``progress``).

``first_reports`` (migration 0103) has a row once a client has had its first report: emailed to one of its people,
published to its portal, or sent by hand and marked so. Until then ``held`` says why it can't go yet: the MSP's name is
missing, or the first collection hasn't finished. A client that had reports before 2.18 has a row without a period, and
is never held or given a starting point.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime

from .times import ISO, parse_iso

FIRST, SECOND = "first", "second"
SENT, HAND, SAID = "sent", "hand", "said"  # first_reports.source, and "before" for those the update found

HELD = "Held back: "  # starts the email history's line about one that waits
NAME, EMPTY, COLLECTING = "name", "empty", "collecting"
APPROVAL = "approval"  # any report with a review in it that nobody has approved (``delivery.review_waits``)


def held_back(error: str | None) -> bool:
    """Whether an email history's line is about a report that waits, rather than one that failed."""
    return bool(error) and error.startswith(HELD)


# -- Whether it can go -----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Held:
    """Why a client's report can't go out yet."""

    why: str  # NAME | EMPTY | COLLECTING | APPROVAL
    text: str  # for the team; stays the same while it waits
    done: int = 0  # data sources tried so far, of ``every``
    every: int = 0
    month: str = ""  # the review that has to be approved, for APPROVAL

    @property
    def so_far(self) -> str:
        return f"{self.done} of {self.every} data sources done so far." if self.why == COLLECTING else ""


def collecting(conn, tenant_id: int) -> tuple[int, int] | None:
    """(finished, all) of the client's first collection while it runs, else None. A source that has been tried once
    counts as finished, whatever came of it: its retry, or a Refresh, isn't a first collection."""
    from .collectors import core

    # Whether each source has a run and one that finished, not a count of them all: a client has thousands.
    row = conn.execute(
        "SELECT SUM(EXISTS (SELECT 1 FROM runs WHERE tenant_id = :tenant AND collector = c.value)) AS every,"
        " SUM(EXISTS (SELECT 1 FROM runs WHERE tenant_id = :tenant AND collector = c.value"
        " AND status NOT IN ('queued', 'running'))) AS tried FROM json_each(:sources) c",
        {"tenant": tenant_id, "sources": json.dumps(list(core()))},
    ).fetchone()
    return None if row["tried"] == row["every"] else (row["tried"], row["every"])


def named(conn) -> bool:
    """Whether the MSP has given its name (Settings, Branding), which every report and email is signed with."""
    row = conn.execute("SELECT value FROM settings WHERE key = 'brand_name'").fetchone()
    return bool(row and (row["value"] or "").strip())


def held(conn, tenant) -> Held | None:
    """Why the client's first report can't go out yet, or None: it can, or the client has had one."""
    from .reports.summary import possessive  # which imports this module

    if _row(conn, tenant["id"]) is not None:
        return None
    name = tenant["name"]
    if (left := collecting(conn, tenant["id"])) is not None:
        return Held(
            COLLECTING,
            f"The first collection for {name} hasn't finished, so its first report would leave things out.",
            *left,
        )
    some = conn.execute(
        "SELECT 1 FROM runs WHERE tenant_id = ? AND status IN ('succeeded', 'partial') LIMIT 1", (tenant["id"],)
    ).fetchone()
    if some is None:
        return Held(
            EMPTY,
            f"Nothing has been collected for {name} yet, so there's no report to send."
            " Check its connection under Settings.",
        )
    if not named(conn):
        return Held(
            NAME,
            f"Your company name is missing, so {possessive(name)} first report would say it's from Office Sentry."
            " Add it under Settings, Branding.",
        )
    return None


# -- Which report it is ----------------------------------------------------------------------------------


@dataclass(frozen=True)
class Stage:
    """A report that's the client's first, or its second (with what the first one said)."""

    kind: str  # FIRST | SECOND
    at: str | None = None  # when the first one went
    facts: dict = field(default_factory=dict)


def _row(conn, tenant_id: int):
    return conn.execute("SELECT * FROM first_reports WHERE tenant_id = ?", (tenant_id,)).fetchone()


def _kind(period: str) -> str:
    """ "2026-12" monthly, "2026-W52" weekly, "2026-Q4" quarterly."""
    return "M" if period[5:6].isdigit() else period[5:6]


def _key(kind: str, d: date) -> str:
    if kind == "W":
        year, week, _ = d.isocalendar()
        return f"{year}-W{week:02d}"
    return f"{d.year}-Q{(d.month - 1) // 3 + 1}" if kind == "Q" else f"{d.year}-{d.month:02d}"


def _same(period: str, at: str, now: datetime, this: str | None) -> bool:
    """Whether a report built now, for ``this`` period when it's an email's, is the one that went ``at`` for
    ``period``. A page, or an email that goes at other intervals, is while the calendar is still in that one's week,
    month or quarter."""
    kind = _kind(period)
    if this is not None and _kind(this) == kind:
        return this == period
    return _key(kind, now.date()) == _key(kind, parse_iso(at).date())


def stage(conn, tenant_id: int, now: datetime | None = None, period: str | None = None) -> Stage | None:
    """Whether the client's report now is its first or its second, or None for any other."""
    now = now or datetime.now(UTC)
    row = _row(conn, tenant_id)
    if row is None:
        return Stage(FIRST)
    if row["first_period"] is None:
        return None
    if _same(row["first_period"], row["first_at"], now, period):
        return Stage(FIRST, row["first_at"])
    if row["second_period"] and not _same(row["second_period"], row["second_at"], now, period):
        return None
    return Stage(SECOND, row["first_at"], json.loads(row["facts"]))


def is_first(conn, tenant_id: int) -> bool:
    """Whether the client hasn't had a report yet."""
    return _row(conn, tenant_id) is None


def given(conn, tenant_id: int, period: str, facts: dict, now: datetime | None = None, source: str = SENT) -> None:
    """Record that the client was given a report for ``period``, in the transaction that records its going out."""
    at = (now or datetime.now(UTC)).strftime(ISO)
    row = _row(conn, tenant_id)
    if row is None:
        conn.execute(
            "INSERT INTO first_reports (tenant_id, source, first_at, first_period, facts) VALUES (?, ?, ?, ?, ?)",
            (tenant_id, source, at, period, json.dumps(facts)),
        )
    elif row["first_period"] and row["second_period"] is None:
        if not _same(row["first_period"], row["first_at"], parse_iso(at), period):
            conn.execute(
                "UPDATE first_reports SET second_at = ?, second_period = ? WHERE tenant_id = ?",
                (at, period, tenant_id),
            )


def had_before(conn, tenant_id: int) -> None:
    """The client had reports some other way, so none of them is its first."""
    conn.execute("INSERT OR IGNORE INTO first_reports (tenant_id, source) VALUES (?, ?)", (tenant_id, SAID))


# -- What the first one said, and what came of it --------------------------------------------------------


def facts(report, asked) -> dict:
    """What a client's copy of a monthly review says, to compare the next one with. ``asked`` is what it opens with
    (``summary.Decisions``)."""
    return {
        "failing": {r.key: len(r.findings) for r in report.failing},
        "passed": [r.key for r in report.passing],
        "figures": {k.key: k.value for k in report.kpis if k.value is not None},
        "steps": [{"item": d.item, "check": d.check, "title": d.title} for d in asked.lead],
    }


@dataclass
class Step:
    """One of the things the first report said to do first."""

    title: str
    state: str
    tone: str  # ok | warn | info


@dataclass
class Progress:
    since: str  # when the first report went
    was: int  # checks that needed attention in it
    passed: int = 0  # ...and pass now
    accepted: int = 0
    better: int = 0  # ...and still do, for fewer accounts or settings
    same: int = 0
    worse: int = 0  # ...and for more of them
    unknown: int = 0  # ...and couldn't be checked this time, or aren't in this report
    slipped: int = 0  # checks that passed in it and need attention now
    cut: bool = False  # this copy leaves something out, so a check that isn't in it may well have been made
    unseen: int = 0  # checks it couldn't make, that need attention now
    steps: list[Step] = field(default_factory=list)
    figures: list = field(default_factory=list)  # Kpi now, with ``previous`` as the first report had it

    @property
    def headline(self) -> str:
        if not self.was:
            return "No check needed attention then."
        if self.was == 1:
            return f"The one check that needed attention then {'passes now' if self.passed else 'does not pass yet'}."
        which = f"the {self.was} checks that needed attention then"
        if not self.passed:
            return f"None of {which} pass yet."
        if self.passed == self.was:
            return f"All {which.removeprefix('the ')} pass now."
        return f"{self.passed} of {which} {'passes' if self.passed == 1 else 'pass'} now."

    @property
    def lines(self) -> list[str]:
        """The rest of it, good and bad, so that with the headline every check is accounted for."""
        out = []
        if self.better:
            out.append(f"{self.better} still {_need(self.better)} attention, with fewer accounts or settings affected.")
        if self.same:
            out.append(f"{self.same} {_need(self.same)} the same attention as before.")
        if self.worse:
            out.append(f"{self.worse} still {_need(self.worse)} attention, with more accounts or settings affected.")
        if self.accepted:
            out.append(f"{self.accepted} {'is an accepted risk' if self.accepted == 1 else 'are accepted risks'} now.")
        if self.unknown:
            either = " or isn't in this report" if self.unknown == 1 else " or aren't in this report"
            out.append(f"{self.unknown} couldn't be checked this time{either if self.cut else ''}.")
        if self.slipped:
            out.append(f"{self.slipped} that passed then {_need(self.slipped)} attention now.")
        if self.unseen:
            out.append(f"{self.unseen} that couldn't be checked then {_need(self.unseen)} attention.")
        return out


def _need(n: int) -> str:
    return "needs" if n == 1 else "need"


def progress(report, actions=()) -> Progress | None:
    """What has changed since the first report, for the second; None for any other. ``report`` has already lost what the
    reviewer left out, so nothing here names it, and ``actions`` are the MSP's own recommendations."""
    if report.stage is None or report.stage.kind != SECOND or not report.ran:
        return None
    then = report.stage.facts
    if not then:  # what the first one said couldn't be kept
        return None
    by_key = {r.key: r for r in report.results}
    out = Progress(report.stage.at, len(then.get("failing", {})), cut=report.withheld is not None)
    for key, count in then.get("failing", {}).items():
        how = _now(by_key.get(key), count)
        setattr(out, how, getattr(out, how) + 1)
    passed = set(then.get("passed", ()))
    for r in report.failing:
        if r.key in passed:
            out.slipped += 1
        elif r.key not in then.get("failing", {}):
            out.unseen += 1
    own = {f"action:{a['id']}": a for a in actions}
    planned = {a.get("rule_key"): a for a in actions if a["status"] != "done"}
    for s in then.get("steps", ()):
        if step := _step(s, by_key, then["failing"], own, planned):
            out.steps.append(step)
    figures = then.get("figures", {})
    out.figures = [replace(k, previous=figures[k.key]) for k in report.kpis if k.value is not None and k.key in figures]
    return out


def _now(r, was: int) -> str:
    if r is None or r.status == "unavailable":
        return "unknown"
    if r.status == "fail":
        found = len(r.findings)
        return "better" if found < was else "worse" if found > was else "same"
    return "accepted" if r.status == "accepted" else "passed"


def _step(s: dict, by_key: dict, failing: dict, own: dict, planned: dict) -> Step | None:
    if s["check"] is None:
        a = own.get(s["item"])
        return Step(s["title"], a["status_label"], "ok" if a["status"] == "done" else "info") if a else None
    r = by_key.get(s["check"])
    if r is None:  # left out of this report, or a check that's gone
        return None
    was = failing.get(s["check"], 0)
    how = _now(r, was)
    if how == "passed":
        return Step(s["title"], "Done", "ok")
    if how == "accepted":
        return Step(s["title"], "Accepted risk", "info")
    if how == "unknown":
        return Step(s["title"], "Couldn't be checked this time", "info")
    if how == "better":
        return Step(s["title"], f"{was - len(r.findings)} of {was} done", "info")
    if a := planned.get(s["check"]):
        target = f", planned for {a['target_label']}" if a.get("target_label") else ""
        return Step(s["title"], f"{'Under way' if a['status'] == 'in_progress' else 'Still to do'}{target}", "warn")
    return Step(s["title"], "Still to do", "warn")


def undo(conn, tenant_id: int) -> bool:
    """Take back what somebody marked by hand. A report that Office Sentry sent stays sent."""
    return bool(
        conn.execute(
            "DELETE FROM first_reports WHERE tenant_id = ? AND source IN (?, ?)", (tenant_id, HAND, SAID)
        ).rowcount
    )
