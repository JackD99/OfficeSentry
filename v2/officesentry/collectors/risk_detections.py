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
from ..values import text_or_none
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


def detection(d: dict) -> dict:
    where = d.get("location") if isinstance(d.get("location"), dict) else {}
    return {
        "userId": text_or_none(d.get("userId")),
        "user": text_or_none(d.get("userPrincipalName"))
        or text_or_none(d.get("userDisplayName"))
        or text_or_none(d.get("userId")),
        "kind": text_or_none(d.get("riskEventType")),
        "level": text_or_none(d.get("riskLevel")),
        "state": text_or_none(d.get("riskState")),
        "detail": text_or_none(d.get("riskDetail")),
        "timing": text_or_none(d.get("detectionTimingType")),
        "activity": text_or_none(d.get("activity")),
        "happened": text_or_none(d.get("activityDateTime")),
        "detected": text_or_none(d.get("detectedDateTime")),
        "ip": text_or_none(d.get("ipAddress")),
        "city": text_or_none(where.get("city")),
        "country": text_or_none(where.get("countryOrRegion")),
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
        rows = [(d["id"], detection(d)) for d in items if text_or_none(d.get("id"))]
        ctx.objects("risk_detection", rows)
        ctx.metric("risk_detections.count", len(rows))
        ctx.metric("risk_detections.open", sum(r["state"] in OPEN_RISK for _, r in rows))
        ctx.log(f"{plural(len(rows), 'risk detection')} in the last {DAYS} days")
