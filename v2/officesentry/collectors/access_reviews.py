"""Access reviews: what the client reviews in Entra ID, how often, and what reviewers decided.

Reads the reviews, the times each has run and the decisions of the recent ones, with AccessReview.Read.All, added in
2.8 (``permission_batch``). They need Entra ID P2 or ID Governance. A tenant can hold ID Governance without P2, so
the licence isn't checked first: a tenant with neither and no reviews is stored as unlicensed.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .. import access_reviews as ar
from ..devices import parse_ts
from ..graph import GraphError
from ..text import plural
from .base import Collector, RunContext, register
from .batch_reads import UNAVAILABLE, UNLICENSED, read_all

PERMISSION = "AccessReview.Read.All"
PATH = "/identityGovernance/accessReviews/definitions"
FIELDS = "id,displayName,status,createdDateTime,scope,instanceEnumerationScope,reviewers,settings"
ROUND_FIELDS = "id,startDateTime,endDateTime,status"
DECISION_FIELDS = "id,decision,reviewedBy"
MAX_PAGES = 10
HISTORY_DAYS = 400  # a yearly review's last round, and the one before it when it ran early
ROUND_LIMIT = 300  # rounds whose decisions are read in a night, newest first
NOBODY = "00000000-0000-0000-0000-000000000000"  # Microsoft's reviewer when nobody decided


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def often(settings) -> str:
    """How often a review runs, in words."""
    recurrence = settings.get("recurrence") if isinstance(settings, dict) else None
    pattern = recurrence.get("pattern") if isinstance(recurrence, dict) else None
    if not isinstance(pattern, dict):
        return "Once"
    every = pattern.get("interval") if isinstance(pattern.get("interval"), int) and pattern["interval"] > 0 else 1
    kind = str(pattern.get("type") or "").lower()
    if "weekly" in kind:
        return "Every week" if every == 1 else f"Every {every} weeks"
    if "yearly" in kind or ("monthly" in kind and every == 12):
        return "Every year" if every == 1 or "monthly" in kind else f"Every {every} years"
    if "monthly" in kind:
        return {1: "Every month", 3: "Every quarter"}.get(every, f"Every {every} months")
    return "Repeats"


def reviewers(value) -> str:
    """Who is asked to decide. Microsoft names nobody when people review their own access."""
    asked = ar.queries(value)
    if not asked:
        return "Each person reviews their own"
    out = []
    for q in asked:
        who = (
            "Managers"
            if "manager" in q
            else "Group owners"
            if "/owners" in q
            else "Members of a group"
            if "/groups/" in q
            else "Named people"
        )
        if who not in out:
            out.append(who)
    return ", ".join(out)


@register
class AccessReviews(Collector):
    key = "access_reviews"
    title = "Access reviews"
    description = (
        "The access reviews set up in Entra ID, when each ran and what reviewers decided (needs Entra ID P2 or ID "
        "Governance)."
    )
    permissions = (PERMISSION,)
    more_with = ("entra_p2",)  # or ID Governance on its own, so a client without P2 is still asked

    def collect(self, ctx: RunContext) -> None:
        licensed = ctx.capabilities.get("entra_p2") is not False
        found, state, _ = read_all(
            ctx, PERMISSION, "access reviews", PATH, {"$select": FIELDS, "$top": "100"}, MAX_PAGES
        )
        if not licensed and not found and state != UNAVAILABLE:
            # Nothing there and no licence for them. Waiting for approval would promise a report that stays empty.
            state = UNLICENSED
        ctx.objects("access_review_status", [("status", {"state": state})])
        if state != "read":
            return
        found = [d for d in found if _text(d.get("id"))]
        ctx.objects(
            "access_review",
            [
                (
                    d["id"],
                    {
                        "name": _text(d.get("displayName")),
                        "status": _text(d.get("status")),
                        "created": _text(d.get("createdDateTime")),
                        "covers": ar.covers(d.get("scope"), d.get("instanceEnumerationScope")),
                        "groups": ar.group_ids(d.get("scope"), d.get("instanceEnumerationScope")),
                        "reviewers": reviewers(d.get("reviewers")),
                        "often": often(d.get("settings")),
                    },
                )
                for d in found
            ],
        )
        rounds = self._rounds(ctx, found)
        ctx.objects("access_review_round", rounds)
        ctx.metric("access_reviews.count", len(found))
        ctx.log(
            f"{plural(len(found), 'access review')}, run {plural(len(rounds), 'time')} in the last {HISTORY_DAYS} days"
        )

    @staticmethod
    def _rounds(ctx: RunContext, found: list[dict]) -> list[tuple[str, dict]]:
        now = datetime.now(UTC)
        since = now - timedelta(days=HISTORY_DAYS)
        rounds = []
        for d in found:
            try:
                ran = ctx.paged(
                    ctx.graph.get_all(
                        f"{PATH}/{d['id']}/instances",
                        params={"$select": ROUND_FIELDS, "$top": "100"},
                        max_pages=MAX_PAGES,
                    )
                )
            except GraphError as exc:
                ctx.warn(f"Couldn't read when {d.get('displayName') or 'an access review'} ran: {exc.message}")
                continue
            for i in ran:
                start, end = parse_ts(i.get("startDateTime")), parse_ts(i.get("endDateTime"))
                if _text(i.get("id")) and start and start <= now and (end or start) >= since:
                    rounds.append((start, d["id"], i))
        rounds.sort(key=lambda r: r[0], reverse=True)
        if len(rounds) > ROUND_LIMIT:
            ctx.warn(f"Read the decisions of the newest {ROUND_LIMIT} of {len(rounds)} times access reviews ran")
        out = []
        for n, (_, review, i) in enumerate(rounds):
            counts, by = AccessReviews._decisions(ctx, review, i["id"]) if n < ROUND_LIMIT else (None, [])
            out.append(
                (
                    f"{review}:{i['id']}",
                    {
                        "reviewId": review,
                        "start": i.get("startDateTime"),
                        "end": i.get("endDateTime"),
                        "status": _text(i.get("status")),
                        "counts": counts,
                        "reviewedBy": by,
                    },
                )
            )
        return out

    @staticmethod
    def _decisions(ctx: RunContext, review: str, round_id: str) -> tuple[dict[str, int] | None, list[str]]:
        """How many of each decision a round has, and who made them. A decision nobody made (Microsoft's own, when
        time ran out) counts as not reviewed. None when they couldn't be read."""
        try:
            decisions = ctx.paged(
                ctx.graph.get_all(
                    f"{PATH}/{review}/instances/{round_id}/decisions",
                    params={"$select": DECISION_FIELDS, "$top": "100"},
                    max_pages=100,
                )
            )
        except GraphError as exc:
            ctx.warn(f"Couldn't read an access review's decisions: {exc.message}")
            return None, []
        counts: dict[str, int] = {}
        by: list[str] = []
        for item in decisions:
            who = item.get("reviewedBy") if isinstance(item.get("reviewedBy"), dict) else {}
            person = _text(who.get("id")) not in (None, NOBODY)
            decision = item.get("decision") if person and item.get("decision") in ar.DECIDED else "NotReviewed"
            counts[decision] = counts.get(decision, 0) + 1
            name = _text(who.get("displayName")) or _text(who.get("userPrincipalName"))
            if decision != "NotReviewed" and name and name not in by:
                by.append(name)
        return counts, sorted(by)
