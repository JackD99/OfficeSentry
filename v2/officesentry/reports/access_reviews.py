"""Access reviews: which run, what each covers, and whether reviewers act on them.

Reads what ``collectors/access_reviews.py`` stores, through ``access_reviews`` (the checks and the evidence answers
read it the same way).
"""

from __future__ import annotations

from datetime import datetime, timedelta

from .. import access_reviews as ar
from ..snapshot import TenantSnapshot
from ..text import plural
from . import batch_states
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report

REVIEWS = "Access reviews"
ROUNDS = "Every round"
NO_LICENCE = (
    "Access reviews need Entra ID P2 (included in Microsoft 365 E5, or as an add-on) or Microsoft Entra ID Governance. "
    "This tenant has neither. Admins and roles, and Guests and sharing, still show who has access today, so a review "
    "can be done from them by hand."
)


def _decided(r: ar.Round | None) -> str:
    if r is None:
        return ""
    if r.unread:
        return "Couldn't be read"
    return f"{r.decided} of {r.total}"


def _check(review: ar.Review, now: datetime) -> tuple[str, str | None]:
    """What to look at, and how it's flagged."""
    last = review.last
    if last is None:
        return ("Nothing yet: the first round hasn't finished", None) if review.running else ("Hasn't run yet", None)
    if (last.end or last.start) < (now - timedelta(days=ar.FRESH_DAYS)).date().isoformat() and not review.running:
        return "Hasn't run in the last year", "low"
    if last.unread:
        return "Decisions couldn't be read", None
    if last.total and not last.decided:
        return "Nobody decided anything in the last round", "medium"
    if not last.acted:
        return "Reviewers decided on less than half of the last round", "medium"
    if last.waiting:
        return f"{plural(last.waiting, 'person', 'people')} left undecided in the last round", "low"
    return "Nothing", None


@report(
    "access-reviews",
    "Access reviews",
    "Which reviews of admins, guests, groups and apps run in Entra ID, how often, and whether reviewers act on them.",
    ("access_reviews", "admin_roles", "users"),
    group="identity",
    order=95,
    keywords="access review attestation recertification governance guests admin roles reviewers decisions quarterly "
    "iso 27001 audit identity governance",
)
def access_reviews_report(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    status = batch_states.status(snap, "access_reviews", "access_review_status")
    if why := batch_states.why_not(
        snap, status, title="Access reviews", permission="AccessReview.Read.All", licence=NO_LICENCE
    ):
        report.unavailable = why
        return
    found = ar.reviews(snap, now)
    table = Section(
        REVIEWS,
        [
            "Review",
            "Covers",
            "Reviewed by",
            "How often",
            "Last finished",
            "Decided",
            "To be removed",
            "What to check",
        ],
        intro="Each review set up in Entra ID, with how its last finished round went. A round nobody answers proves "
        "nothing, so those come first.",
        empty="No access reviews are set up. The licence includes them: start with admin roles and guests, every "
        "quarter.",
    )
    ranked = []
    for r in found:
        last = r.last
        check, flag = _check(r, now)
        row = [
            r.name,
            r.covers,
            r.reviewers,
            r.often,
            (last.end or last.start) if last else "",
            _decided(last),
            last.denied if last else 0,
            check,
        ]
        ranked.append((({"medium": 0, "low": 1}.get(flag, 2), r.name.lower()), row, flag))
    for _, row, flag in sorted(ranked, key=lambda x: x[0]):
        table.add(row, flag)

    rounds = Section(
        ROUNDS,
        ["Review", "Started", "Ends", "State", "Kept", "To be removed", "Not sure", "Not reviewed", "Who decided"],
        intro="Each time a review ran in about the last year, newest first. A review of every group runs once in each "
        "group; those are counted together here.",
        empty="No review has run yet.",
        compare=False,
    )
    every = [(x, r) for r in found for x in r.rounds]
    for x, r in sorted(every, key=lambda e: (e[0].start, e[1].name), reverse=True):
        rounds.add(
            [
                r.name,
                x.start,
                x.end,
                "Finished" if x.finished else "Under way",
                *(["Couldn't be read"] * 4 if x.unread else [x.approved, x.denied, x.unsure, x.waiting]),
                x.reviewers,
            ],
            "medium" if x.finished and not x.unread and not x.acted else None,
        )
    report.sections = [table, rounds]

    ignored = [r for r in found if r.last and not r.last.unread and not r.last.acted]
    words = {
        ar.DONE: ("Yes", "ok"),
        ar.UNDERWAY: ("Started", None),
        ar.UNREAD: ("Not checked", None),
        ar.IGNORED: ("Not acted on", "warn"),
        ar.OLD: ("Not this year", "warn"),
        ar.NEVER: ("No", "warn"),
    }
    guests = any(u.get("userType") == "Guest" for u in snap.objects("users", "user") or [])
    figures = []
    for label, what in (("Admins reviewed", ar.ADMINS), ("Guests reviewed", ar.GUESTS)):
        how, text = ar.standing(snap, what, now)
        value, tone = words[how]
        if what == ar.GUESTS and not guests and how == ar.NEVER:
            value, tone, text = "No guests", "ok", "There are no guest accounts to review"
        figures.append(Highlight(label, value, text, tone))
    report.highlights = [
        *figures,
        Highlight("Access reviews", len(found), "Set up in Entra ID", rows=Rows(REVIEWS)),
        Highlight(
            "Not acted on",
            len(ignored),
            "Reviewers decided on less than half of the last round",
            "warn" if ignored else "ok",
            Rows(REVIEWS, flagged=True),
        ),
    ]
    report.footnote = (
        "From Microsoft Entra ID Governance. Change a review, or apply its decisions, in the Microsoft Entra admin "
        "center; Office Sentry only reads them."
    )
