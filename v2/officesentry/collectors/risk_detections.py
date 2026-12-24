"""Risk detections: why Entra ID Protection thinks a sign-in or an account is risky.

Reads ``/identityProtection/riskDetections`` (Entra ID P2 and IdentityRiskEvent.Read.All, added in 2.8:
``permission_batch``). Risky users says who is at risk; each detection says what was seen, when and where. Microsoft
keeps them for ``DAYS`` days.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..signins import OPEN_RISK
from ..text import plural
from ..times import ISO
from .base import Collector, RunContext, register
from .batch_reads import UNLICENSED, read_all

PERMISSION = "IdentityRiskEvent.Read.All"
PATH = "/identityProtection/riskDetections"
DAYS = 90
PAGE_SIZE = 500
MAX_PAGES = 40  # 20,000 detections
FIELDS = (
    "id,riskEventType,riskLevel,riskState,riskDetail,detectionTimingType,activity,activityDateTime,detectedDateTime,"
    "ipAddress,location,userId,userPrincipalName,userDisplayName"
)


def _text(value) -> str | None:
    return value if isinstance(value, str) and value else None


def detection(d: dict) -> dict:
    where = d.get("location") if isinstance(d.get("location"), dict) else {}
    return {
        "userId": _text(d.get("userId")),
        "user": _text(d.get("userPrincipalName")) or _text(d.get("userDisplayName")) or _text(d.get("userId")),
        "kind": _text(d.get("riskEventType")),
        "level": _text(d.get("riskLevel")),
        "state": _text(d.get("riskState")),
        "detail": _text(d.get("riskDetail")),
        "timing": _text(d.get("detectionTimingType")),
        "activity": _text(d.get("activity")),
        "happened": _text(d.get("activityDateTime")),
        "detected": _text(d.get("detectedDateTime")),
        "ip": _text(d.get("ipAddress")),
        "city": _text(where.get("city")),
        "country": _text(where.get("countryOrRegion")),
    }


@register
class RiskDetections(Collector):
    key = "risk_detections"
    title = "Risk detections"
    description = (
        f"What Entra ID Protection saw behind each risky sign-in and account in the last {DAYS} days (needs Entra "
        "ID P2)."
    )
    permissions = (PERMISSION,)
    needs = ("entra_p2",)

    def collect(self, ctx: RunContext) -> None:
        since = (datetime.now(UTC) - timedelta(days=DAYS)).strftime(ISO)
        if ctx.capabilities.get("entra_p2") is False:
            ctx.log("Tenant has no Entra ID P2; Identity Protection's risk detections aren't available")
            items, state, truncated = [], UNLICENSED, False
        else:
            items, state, truncated = read_all(
                ctx,
                PERMISSION,
                "risk detections",
                PATH,
                {"$select": FIELDS, "$filter": f"detectedDateTime ge {since}", "$top": str(PAGE_SIZE)},
                MAX_PAGES,
            )
        ctx.objects("risk_detection_status", [("status", {"state": state, "since": since, "truncated": truncated})])
        if state != "read":
            return
        rows = [(d["id"], detection(d)) for d in items if _text(d.get("id"))]
        ctx.objects("risk_detection", rows)
        ctx.metric("risk_detections.count", len(rows))
        ctx.metric("risk_detections.open", sum(r["state"] in OPEN_RISK for _, r in rows))
        ctx.log(f"{plural(len(rows), 'risk detection')} in the last {DAYS} days")
