"""The client portal's home page (``client_portal.py`` says what a client's people see): where they stand first
(their grade and how it moved, the verdict and their MSP's note), then what was done for them, what needs a decision,
the rest of the recommendations, which they can mark done on their side or ask about, the figures, their reports and
who to contact.

Built from the same review as the report page (``client_review.shown``): less what the month-end reviewer left out, and
for a client whose reviews wait for approval the last one approved. In the Summary's words (``review_papers.page``). So
a client never sees anything here that their report doesn't already say, and nothing of a review nobody has approved. A
member of staff sees it the same way through "See as this client" (``web/client_portal.py``).
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from flask import g, render_template

from .. import client_portal, first_reports, grade_rules, grades, issued, month_end
from ..devices import parse_ts
from ..reports import benchmark, branding, review_papers, summary
from ..severity import PROBLEMS
from . import client_review
from .access import can, can_open, portal_of, sees_behind
from .email import opens_file
from .reporting import period_now, report_extras

MAX_RECOMMENDATIONS = 8
RECENT_SENDS = 3  # report history entries on the home page
AGREED_DAYS = 60  # how long after a yes the page says that it was done
# The MSP's recommendations by status: the pill's tone ("Waiting on you" is the client's to do).
ACTION_TONES = {"planned": "info", "in_progress": "accent", "waiting": "warn"}


@dataclass
class Recommendation:
    """One thing to do, as the client reads it, and what they've said about it."""

    item: str  # check:<rule key> | action:<report_actions id>: what replies are kept against
    title: str
    action: str = ""
    why: str = ""  # what was found and why it matters, in the Summary's words
    terms: list = field(default_factory=list)  # who does it, what's needed from them, what it costs (summary.terms)
    severity: str = ""
    status: str = ""
    tone: str = "info"
    target: str = ""
    lead: bool = False  # one of those the review opens with (summary.decisions), in the same words
    matters: str = ""
    request: str = ""  # the one thing asked of them
    checked: str | None = None  # when what it rests on was collected
    anchor: str = ""  # its evidence in the review
    done: object = None  # their latest "done on our side", if any
    questions: list = field(default_factory=list)  # their questions, newest first, with any answer
    yes_no: bool = False  # the request can be answered with a yes or a no
    answers: list = field(default_factory=list)  # (each person's yes or no, whether this is still what it answers)

    @property
    def asked(self) -> str:
        """What a yes or a no would answer, as it's kept with it."""
        return client_portal.plain(f"{self.action} {self.request}")

    @property
    def version(self) -> str:
        """Goes with the answer, so that a page left open never answers something it didn't show."""
        return hashlib.sha256(f"{self.title}\n{self.asked}".encode()).hexdigest()[:32]

    def answered_by(self, user_id: int):
        """This person's own yes or no to what's asked now, or None."""
        return next((r for r, now in self.answers if now and r["user_id"] == user_id), None)


def _found(r) -> str:
    """A failing check as the Summary lists it: "People haven't set up a second sign-in step: 13 people"."""
    many = review_papers.how_many(r)
    return f"{review_papers.plainly(r)}{f': {many}' if many else ''}"


def _from_checks(report) -> list[Recommendation]:
    """Failing checks, worst first, then accepted risks: what was found and what to do about it."""
    recs = [
        Recommendation(
            f"check:{r.key}",
            _found(r),
            r.action,
            severity=r.severity or "info",
            status="New" if any(getattr(f, "new", False) for f in r.findings) else "Open",
            tone="bad" if r.severity in ("critical", "high") else "warn",
        )
        for r in report.failing
        if not summary.on_purpose(r, report)
    ]
    accepted: dict[str, Recommendation] = {}
    for r, _f, _life in report.accepted:
        if r.key not in accepted and r.status == "accepted":
            accepted[r.key] = Recommendation(f"check:{r.key}", r.problem, status="Accepted risk")
    return recs + list(accepted.values())


def _decided(d, lead: bool) -> Recommendation:
    """A decision or an MSP's own recommendation as the review words it (``summary.decisions``)."""
    return Recommendation(
        d.item,
        d.title,
        d.found,
        d.severity,
        status=d.status_label,
        tone=ACTION_TONES.get(d.status, "info"),
        target=d.target,
        lead=lead,
        matters=d.matters,
        request=d.request,
        checked=d.checked,
        anchor=d.anchor,
        yes_no=d.yes_no,
    )


def recommendations(tenant, review) -> tuple[list[Recommendation], object, object]:
    """What the home page lists for this client, with what the review opens with first (``review_papers.page``):
    the MSP's recommendations for the month when it has them, else the worst of what the checks found and then the
    rest. With the decisions themselves and the top of the review. A reviewer who left out the recommendations left
    them out here too."""
    report, me = review.report, review.month
    page = client_review.top(tenant, report, me)
    if "part:next" in me["hidden"]:
        return _from_checks(report), summary.Decisions(""), page
    asked = page.month.asked
    recs = [_decided(d, True) for d in asked.lead] + [_decided(d, False) for d in asked.rest]
    said = {s.decision.item: s for s in (*page.first, *page.then)}
    for rec in recs:
        if s := said.get(rec.item):
            rec.why, rec.terms = s.ask.why, s.terms
    if not asked.from_msp:
        # A first report's steps are the MSP's plans for what the checks found, so neither is listed twice.
        said = {r.item for r in recs} | {f"check:{d.check}" for d in (*asked.lead, *asked.rest) if d.check}
        recs += [r for r in _from_checks(report) if r.item not in said]
    return recs, asked, page


def _with_replies(recs: list[Recommendation], said: dict[str, list]) -> None:
    for rec in recs:
        title = client_portal.plain(rec.title, client_portal.TITLE_MAX)
        rec.answers = [
            (r, rec.yes_no and (r["title"], r["asked"]) == (title, rec.asked))
            for r in client_portal.decided(said.get(rec.item, []))
        ]
        for r in said.get(rec.item, []):
            if r["kind"] == client_portal.DONE and rec.done is None:
                rec.done = r
            elif r["kind"] == client_portal.QUESTION:
                rec.questions.append(r)


@dataclass
class Agreed:
    """Something this client said yes to that has been done since."""

    reply: object
    check: str  # what the check that found it now says
    checked: str


def _agreed(report, said: dict[str, list]) -> list[Agreed]:
    """What the client agreed to lately whose check has passed since, newest first. In the check's own words: the
    ones it was asked in may rest on a report this person doesn't open."""
    since = datetime.now(UTC) - timedelta(days=AGREED_DAYS)
    passed = {f"check:{r.key}": r for r in report.results if r.status == "pass" and not r.unconfirmed}
    out = []
    for item, replies in said.items():
        last = next(iter(client_portal.decided(replies)), None)
        if last is None or last["kind"] != client_portal.YES or item not in passed:
            continue
        said_at = parse_ts(last["created_at"])
        read_at = report.read_at(passed[item].key) if said_at and said_at > since else None
        if read_at and parse_ts(read_at) > said_at:
            out.append(Agreed(last, passed[item].title, read_at))
    return sorted(out, key=lambda a: a.reply["created_at"], reverse=True)


def _recent_sends(tenant_id: int) -> list[dict]:
    """The latest emails in the report history, with only the files this person opens."""
    out = []
    for s in issued.history(g.db, tenant_id):
        files = [f for f in s["files"] if opens_file(f["kind"], tenant_id)]
        if files:
            out.append({**s, "files": files, "titles": list(dict.fromkeys(f["title"] for f in files))})
        if len(out) == RECENT_SENDS:
            break
    return out


def _grade_shown(portal, tenant_id: int) -> bool:
    """Whether this person sees the client's grade: their portal shows it, they see findings (which the grade is
    worked out from), and the MSP hasn't kept grades out of client reports."""
    return portal.shows_page("grade") and can("reports.security", tenant_id) and grades.shown_to_clients(g.db)


def _letter(tenant) -> str | None:
    """The client's grade for its card, by the same rules as its own page, which keeps to the month as approved."""
    if month_end.client_sees(g.db, tenant["id"], period_now()).waits:
        review = client_review.shown(tenant, page=True)
        return review.report.graded.letter if review and review.report.graded else None
    month = report_extras(tenant, page=True)["month_end"]
    return grades.stored_letter(g.db, tenant["id"], grade_rules.of_month(g.db, month))


def _benchmark(portal, report, tenant_id: int):
    """How the client compares with the MSP's others, when its portal shows that and some figure can be compared:
    the figures of the areas this person sees, with the grade only where the page shows it."""
    if not portal.shows_page("compare"):
        return None
    found = benchmark.build(g.db, report, sees=sees_behind())
    if found is None:
        return None
    graded = _grade_shown(portal, tenant_id)
    found = found.only(lambda m: can(m.area, tenant_id) and (graded or m.key != "letter"))
    return found if found.compared else None


def _waiting(tenant, portal, history: bool) -> dict:
    """The home page of a client whose first review nobody has approved yet: no figure of it, and what there is to
    open meanwhile."""
    tid = tenant["id"]
    return {
        "waiting": True,
        "tenant": dict(tenant),
        "portal": portal,
        "security": can("reports.security", tid),
        "collecting": first_reports.collecting(g.db, tid) is not None,
        "unread": client_review.unread(tid),
        "lead": [],
        "recommendations": [],
        "sends": _recent_sends(tid) if history else [],
        "history": history,
    }


def row(tenant) -> dict:
    """Everything the home page shows for one client, as this person may see it."""
    portal = portal_of(tenant["id"])
    tid = tenant["id"]
    security = can("reports.security", tid)
    review = client_review.shown(tenant, page=True)
    history = can_open("email.report_history", tenant=tid, tenant_id=tid)
    if review is None:
        return _waiting(tenant, portal, history)
    report, me = review.report, review.month
    recs, asked, page = recommendations(tenant, review)
    said = client_portal.replies_for(g.db, tid)
    _with_replies(recs, said)
    lead = [r for r in recs if r.lead]
    rest = [r for r in recs if not r.lead]
    graded = months = trend = None
    if _grade_shown(portal, tid):
        graded = report.graded
        months = grades.history(g.db, tid, graded, report.generated_at)
        trend = grades.trend(months, graded, report.generated_at)
        if trend and trend.rules and (report.withheld or report.as_approved):
            trend = None  # it would say that what was left out is one of the few checks that began to count
    collected = [f.finished_at for f in report.freshness if f.finished_at]
    replies = security and portal.shows_page("replies")
    verdict = page.month.es.verdict
    return {
        "waiting": False,
        "sees": review.sees,
        "page": page,
        "tenant": report.tenant,
        "portal": portal,
        "security": security,
        "review": can_open("reports.tenant_report", tenant=tid, tenant_id=tid),
        "verdict": verdict,
        "mfa": summary.explained(verdict.headline, verdict.detail, *verdict.said),
        "commentary": [p.strip() for p in (me["commentary"] or "").split("\n\n") if p.strip()],
        "from_msp": asked.from_msp,
        "asked": asked,
        "graded": graded,
        "months": months,
        "trend": trend,
        "benchmark": _benchmark(portal, report, tid),
        "currency": report.currency,
        "kpis": {k.key: k for k in report.kpis},
        # By check, as the report counts them: "46 checks, 15 critical or high", not the accounts they affect.
        "serious": sum(1 for r in report.failing if r.severity in ("critical", "high")),
        "counts": {s: sum(1 for r in report.failing if r.severity == s) for s in PROBLEMS},
        "failing": len(report.failing),
        "partly": len(report.unavailable) > report.ran,  # and most couldn't be
        "checked": report.ran,  # 0: nothing could be checked, so the tiles say so instead of "0, none critical"
        "left_out": report.withheld is not None,  # so a 0 isn't said to be one
        "resolved": len(report.resolved),
        "collecting": report.stage is not None
        and report.stage.at is None
        and first_reports.collecting(g.db, tid) is not None,
        "stale_data": any(f.stale for f in report.freshness),
        "data_as_of": max(collected) if collected else None,
        "lead": lead if security else [],
        "recommendations": rest[:MAX_RECOMMENDATIONS] if security else [],
        "more_recommendations": max(0, len(rest) - MAX_RECOMMENDATIONS) if security else 0,
        "message_max": client_portal.MESSAGE_MAX,
        "reply_kinds": client_portal.REPLY_KINDS,
        "replies": replies,
        "agreed": _agreed(report, said) if replies and not me.get("waiting", False) else [],
        "sends": _recent_sends(tid) if history else [],
        "history": history,
    }


def render(tenants, single: bool = False):
    """The home page: one client's (``single``, or a client account with one client), or a card for each of
    several clients, each opening its own."""
    if tenants and (single or len(tenants) == 1):
        support = branding.load(g.db, tenants[0]["id"])  # the client's own contact, when it has one
        return render_template("client_home.html", row=row(tenants[0]), support=support)
    cards = [
        {
            "tenant": t,
            "letter": _letter(t) if _grade_shown(portal_of(t["id"]), t["id"]) else None,
            "review": can_open("reports.tenant_report", tenant=t["id"], tenant_id=t["id"]),
        }
        for t in tenants
    ]
    return render_template("client_homes.html", cards=cards)
