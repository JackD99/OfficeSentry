"""Microsoft Secure Score, with the daily history Microsoft still holds."""

from __future__ import annotations

from datetime import date, timedelta

from .. import score_history
from ..graph import GraphError
from ..text import plural
from ..values import text_or_none
from .base import Collector, RunContext, register

BASELINE_DAYS = 30  # control-level changes are shown against the day closest to this far back
MAX_PAGES = 100  # 90 daily scores at the smallest page Microsoft has sent is 18 pages


def baseline(scores: list[dict], days: int = BASELINE_DAYS) -> dict | None:
    """The daily score closest to ``days`` before the latest one (the oldest, if history is shorter)."""
    if len(scores) < 2:
        return None
    latest = date.fromisoformat(scores[0]["createdDateTime"][:10])
    target = latest - timedelta(days=days)
    earlier = [s for s in scores[1:] if date.fromisoformat(s["createdDateTime"][:10]) <= target]
    return earlier[0] if earlier else scores[-1]


AREAS = ("identity", "data", "device", "apps", "infrastructure")


def _number(value) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def averages(score: dict) -> list[tuple[str, dict]]:
    """What other organisations score in each area: everyone, those of this size, and those in this industry where
    Microsoft sends it. ``averageScore`` is left out: Microsoft doesn't say whether it's points or a percentage."""
    found = score.get("averageComparativeScores")
    out = {}
    for row in found if isinstance(found, list) else []:
        if not isinstance(row, dict) or not (basis := text_or_none(row.get("basis"))):
            continue
        kept = {
            "basis": basis,
            "from": text_or_none(row.get("SeatSizeRangeLowerValue")),
            "to": text_or_none(row.get("SeatSizeRangeUpperValue")),
        }
        for area in AREAS:
            kept[area] = _number(row.get(f"{area}Score"))
            kept[f"{area}Max"] = _number(row.get(f"{area}ScoreMax"))
        out[basis] = kept
    return list(out.items())


def marked(updates) -> dict | None:
    """What the client last said about a control: that it's covered elsewhere, say. None when it has said nothing."""
    rows = [u for u in updates if isinstance(u, dict)] if isinstance(updates, list) else []
    if not rows:
        return None
    last = max(reversed(rows), key=lambda u: text_or_none(u.get("updatedDateTime")) or "")
    state = text_or_none(last.get("state"))
    if not state or state.lower() == "default":
        return None
    return {
        "state": state,
        "by": text_or_none(last.get("updatedBy")),
        "when": text_or_none(last.get("updatedDateTime")),
    }


@register
class SecureScore(Collector):
    key = "secure_score"
    title = "Secure Score"
    description = "Current Secure Score, per-control scores and up to 90 days of daily history."
    # Control profiles give each control its title and maximum points; same permission.
    permissions = ("SecurityEvents.Read.All",)

    def collect(self, ctx: RunContext) -> None:
        # One snapshot per day, newest first: the 90 days Microsoft keeps, however it pages them (the live
        # recording shows pages of five, whatever $top asks for); older history lives in our own metrics.
        scores = ctx.graph.get_all("/security/secureScores", params={"$top": "90"}, max_pages=MAX_PAGES).items
        if not scores:
            ctx.warn("Microsoft returned no Secure Score for this tenant yet")
            return
        if new := score_history.keep(ctx.conn, ctx.tenant["id"], scores):
            ctx.log(f"Kept which controls changed on {plural(new, 'new day')}")
        latest = scores[0]
        daily = [
            (
                s["createdDateTime"][:10],
                {
                    "date": s["createdDateTime"][:10],
                    "currentScore": s.get("currentScore"),
                    "maxScore": s.get("maxScore"),
                },
            )
            for s in scores
        ]
        ctx.objects("secure_score_daily", daily)
        controls = [
            (
                c.get("controlName"),
                {
                    "controlName": c.get("controlName"),
                    "controlCategory": c.get("controlCategory"),
                    "score": c.get("score"),
                    "scoreInPercentage": c.get("scoreInPercentage"),
                    "implementationStatus": c.get("implementationStatus"),
                    "description": c.get("description"),
                },
            )
            for c in latest.get("controlScores", [])
            if c.get("controlName")
        ]
        ctx.objects("secure_score_control", controls)

        ctx.objects("secure_score_average", averages(latest))

        past = baseline(scores)
        if past:
            day = past["createdDateTime"][:10]
            ctx.objects(
                "secure_score_control_past",
                [
                    (
                        f"{day}:{c['controlName']}",
                        {
                            "date": day,
                            "controlName": c["controlName"],
                            "score": c.get("score"),
                        },
                    )
                    for c in past.get("controlScores", [])
                    if c.get("controlName")
                ],
            )
        try:
            profiles = ctx.paged(ctx.graph.get_all("/security/secureScoreControlProfiles"))
        except GraphError as exc:
            ctx.log(f"Control names not available: {exc.message}", "warning")
            profiles = []
        ctx.objects(
            "secure_score_control_profile",
            [
                (
                    p["id"],
                    {
                        "title": p.get("title"),
                        "maxScore": p.get("maxScore"),
                        "controlCategory": p.get("controlCategory"),
                        "service": p.get("service"),
                        "userImpact": p.get("userImpact"),
                        "implementationCost": p.get("implementationCost"),
                        "rank": p.get("rank"),
                        "deprecated": p.get("deprecated"),
                        # Since 2.28.
                        "threats": [t for t in p["threats"] if text_or_none(t)]
                        if isinstance(p.get("threats"), list)
                        else [],
                        "tier": text_or_none(p.get("tier")),
                        "actionUrl": text_or_none(p.get("actionUrl")),
                        "marked": marked(p.get("controlStateUpdates")),
                    },
                )
                for p in profiles
                if p.get("id")
            ],
        )

        current, maximum = latest.get("currentScore") or 0, latest.get("maxScore") or 0
        ctx.metric("secure_score.current", current)
        ctx.metric("secure_score.max", maximum)
        if maximum:
            ctx.metric("secure_score.pct", round(100 * current / maximum, 1))
