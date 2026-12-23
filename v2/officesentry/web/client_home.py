"""The client portal's home page (``client_portal.py`` says what a client's people see): where they stand first
(their grade and how it moved, the verdict and their MSP's note), then what's waiting on them, the rest of the
recommendations, which they can mark done on their side or ask about, the figures, their reports and who to
contact.

Built from the client's copy of this month's review, as the report page shows it (``reports.tenant_report``):
less what the month-end reviewer left out, and with the MSP's commentary and recommendations once the month is
approved. So a client never sees anything here that their report doesn't already say. A member of staff sees it
the same way through "See as this client" (``web/client_portal.py``).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from flask import g, render_template

from .. import client_portal, grades, issued
from ..reports import benchmark, branding, summary
from ..reports.monthly_review import build, leave_out
from .access import can, can_open, portal_of, sees_behind
from .email import opens_file
from .reporting import report_extras

MAX_RECOMMENDATIONS = 8
RECENT_SENDS = 3  # report history entries on the home page
# The MSP's recommendations by status: the pill's tone ("Waiting on you" is the client's to do).
ACTION_TONES = {"planned": "info", "in_progress": "accent", "waiting": "warn"}


@dataclass
class Recommendation:
    """One thing to do, as the client reads it, and what they've said about it."""

    item: str  # check:<rule key> | action:<report_actions id>: what replies are kept against
    title: str
    action: str = ""
    severity: str = ""
    status: str = ""
    tone: str = "info"
    target: str = ""
    waiting: bool = False  # the MSP marked it "Waiting on you"
    done: object = None  # their latest "done on our side", if any
    questions: list = field(default_factory=list)  # their questions, newest first, with any answer


def _from_checks(report) -> list[Recommendation]:
    """Failing checks, worst first, then accepted risks: what was found and what to do about it."""
    recs = [
        Recommendation(
            f"check:{r.key}",
            r.summary.rstrip("."),
            r.action,
            r.severity or "info",
            "New" if any(getattr(f, "new", False) for f in r.findings) else "Open",
            "bad" if r.severity in ("critical", "high") else "warn",
        )
        for r in report.failing
    ]
    accepted: dict[str, Recommendation] = {}
    for r, _f, _life in report.accepted:
        if r.key not in accepted and r.status == "accepted":
            accepted[r.key] = Recommendation(f"check:{r.key}", r.title, status="Accepted risk")
    return recs + list(accepted.values())


def _from_msp(actions: list) -> list[Recommendation]:
    """The MSP's own recommendations for the month (``month_end.report_context``) that aren't done yet."""
    return [
        Recommendation(
            f"action:{a['id']}",
            a["title"],
            a["detail"] or "",
            status=a["status_label"],
            tone=ACTION_TONES.get(a["status"], "info"),
            target=a["target_label"],
            waiting=a["status"] == "waiting",
        )
        for a in actions
        if a["status"] != "done"
    ]


def recommendations(tenant) -> tuple[list[Recommendation], bool, object, dict]:
    """What the home page lists for this client (the MSP's recommendations for the month when it has them, else
    what the checks found), whether they're the MSP's, and the client's copy of the review and month."""
    me = report_extras(tenant, page=True)["month_end"]
    report = leave_out(build(g.db, tenant), me["hidden"])
    planned = _from_msp(me["actions"])
    return (planned or _from_checks(report)), bool(planned), report, me


def _with_replies(recs: list[Recommendation], tenant_id: int) -> None:
    said = client_portal.replies_for(g.db, tenant_id)
    for rec in recs:
        for r in said.get(rec.item, []):
            if r["kind"] == client_portal.DONE and rec.done is None:
                rec.done = r
            elif r["kind"] == client_portal.QUESTION:
                rec.questions.append(r)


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


def row(tenant) -> dict:
    """Everything the home page shows for one client, as this person may see it."""
    portal = portal_of(tenant["id"])
    tid = tenant["id"]
    security = can("reports.security", tid)
    recs, from_msp, report, me = recommendations(tenant)
    _with_replies(recs, tid)
    waiting = [r for r in recs if r.waiting]
    rest = [r for r in recs if r not in waiting]
    graded = months = trend = None
    if _grade_shown(portal, tid):
        graded = grades.grade(report.results)
        months = grades.history(g.db, tid, graded)
        trend = grades.trend(months)
    collected = [f.finished_at for f in report.freshness if f.finished_at]
    history = can_open("email.report_history", tenant=tid, tenant_id=tid)
    return {
        "tenant": report.tenant,
        "portal": portal,
        "security": security,
        "review": can_open("reports.tenant_report", tenant=tid, tenant_id=tid),
        "verdict": summary.monthly(report).verdict,
        "commentary": [p.strip() for p in (me["commentary"] or "").split("\n\n") if p.strip()],
        "from_msp": from_msp,
        "graded": graded,
        "months": months,
        "trend": trend,
        "benchmark": _benchmark(portal, report, tid),
        "currency": report.currency,
        "kpis": {k.key: k for k in report.kpis},
        # By check, as the report counts them: "46 checks, 15 critical or high", not the accounts they affect.
        "counts": {s: sum(1 for r in report.failing if r.severity == s) for s in summary.SEVERITIES},
        "failing": len(report.failing),
        "partly": len(report.unavailable) > report.ran,  # and most couldn't be
        "checked": report.ran,  # 0: nothing could be checked, so the tiles say so instead of "0, none critical"
        "resolved": len(report.resolved),
        "stale_data": any(f.stale for f in report.freshness),
        "data_as_of": max(collected) if collected else None,
        "waiting": waiting if security else [],
        "recommendations": rest[:MAX_RECOMMENDATIONS] if security else [],
        "more_recommendations": max(0, len(rest) - MAX_RECOMMENDATIONS) if security else 0,
        "message_max": client_portal.MESSAGE_MAX,
        "replies": security and portal.shows_page("replies"),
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
            "letter": grades.stored_letter(g.db, t["id"]) if _grade_shown(portal_of(t["id"]), t["id"]) else None,
            "review": can_open("reports.tenant_report", tenant=t["id"], tenant_id=t["id"]),
        }
        for t in tenants
    ]
    return render_template("client_homes.html", cards=cards)
