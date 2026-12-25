"""Risk detections: what Entra ID Protection saw behind each risky sign-in and account.

Reads what ``collectors/risk_detections.py`` stores. Risky users says who to look at; this says why, and the kind of
detection decides what to do: a leaked password needs a reset, an unfamiliar place a word with the person.
"""

from __future__ import annotations

from datetime import datetime

from .. import clouds
from .. import identity_protection as ip
from ..signins import OPEN_RISK
from ..snapshot import TenantSnapshot
from . import batch_states
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report
from .set_aside import NoLicence

DAYS = 90
NO_P2 = NoLicence(
    "Risk detections come from Entra ID Protection, which needs Entra ID P2 (included in Microsoft 365 E5, or as an "
    "add-on to Business Premium or E3). This tenant doesn't have it. The Sign-in activity report still shows failed "
    "sign-ins, unusual countries and sign-ins without MFA."
)
BY_KIND = "What was detected"
EVERY = "Every detection"

TIMING = {"realtime": "During the sign-in", "nearRealtime": "Within minutes", "offline": "Afterwards"}


def _utc(value) -> str:
    return value[:16].replace("T", " ") if isinstance(value, str) and len(value) >= 16 else ""


def _place(row: dict) -> str:
    return ", ".join(p for p in (row.get("city"), row.get("country")) if isinstance(p, str) and p)


def is_open(row: dict) -> bool:
    return row.get("state") in OPEN_RISK


@report(
    "risk-detections",
    "Risk detections",
    "Why Entra ID Protection flagged each risky sign-in or account, such as a leaked password, password spraying or "
    "an unfamiliar place (needs Entra ID P2).",
    ("risk_detections",),
    group="identity",
    order=75,
    keywords="identity protection risk reason why leaked credentials password spray impossible travel unfamiliar "
    "anonymous ip tor malicious token theft p2 sign-in risk",
    compared=False,
    part_of="risky-users",
    heading="Risk detections",
    tables=(BY_KIND, EVERY),
)
def risk_detections_report(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), "risk_detections"):
        report.unavailable = why
        return
    status = batch_states.status(snap, "risk_detections", "risk_detection_status")
    if why := batch_states.why_not(
        snap, status, title="Risk detections", permission="IdentityRiskEvent.Read.All", licence=NO_P2
    ):
        report.unavailable = why
        return
    rows = [r for r in snap.objects("risk_detections", "risk_detection") or [] if isinstance(r, dict)]

    kinds: dict[str, dict] = {}
    for r in rows:
        name, action = ip.kind(r)
        k = kinds.setdefault(name, {"count": 0, "open": 0, "high": 0, "who": set(), "last": "", "do": action})
        k["count"] += 1
        k["open"] += is_open(r)
        k["high"] += is_open(r) and ip.severity(r) == "high"
        k["who"].add(r.get("userId") or r.get("user"))
        k["last"] = max(k["last"], _utc(r.get("detected")))
    by_kind = Section(
        BY_KIND,
        ["What was seen", "Detections", "Still open", "Accounts", "Last seen (UTC)", "What to do"],
        intro="Each kind of risk seen, with those still open first. Open means nobody has dealt with it: the "
        "password hasn't been reset and no admin has dismissed it.",
        empty=f"Entra ID Protection detected nothing in the last {DAYS} days.",
        compare=False,
    )
    for name, k in sorted(kinds.items(), key=lambda i: (-i[1]["high"], -i[1]["open"], -i[1]["count"], i[0])):
        by_kind.add(
            [name, k["count"], k["open"], len(k["who"]), k["last"], k["do"]],
            "high" if k["high"] else "medium" if k["open"] else None,
        )

    every = Section(
        EVERY,
        [
            "Detected (UTC)",
            "Account",
            "What was seen",
            "Risk level",
            "State",
            "How it ended",
            "Place",
            "IP address",
            "Found",
        ],
        intro="Newest first. A detection can come hours after the sign-in it's about.",
        empty=f"Entra ID Protection detected nothing in the last {DAYS} days.",
        compare=False,
        optional=("Found",),
    )
    for r in sorted(rows, key=lambda r: r.get("detected") or "", reverse=True):
        every.add(
            [
                _utc(r.get("detected")),
                r.get("user") or "Unknown account",
                ip.kind(r)[0],
                ip.level(r),
                ip.state(r),
                ip.detail(r),
                _place(r),
                r.get("ip") or "",
                TIMING.get(r.get("timing"), ""),
            ],
            ip.severity(r) if is_open(r) else None,
        )
    report.sections = [by_kind, every]

    still = [r for r in rows if is_open(r)]
    who = {r.get("userId") or r.get("user") for r in still}
    states = sorted({ip.state(r) for r in still})
    high = sum(ip.severity(r) == "high" for r in still)
    report.highlights = [
        Highlight(
            "Detections still open",
            len(still),
            "Detections nobody has dealt with",
            ("bad" if high else "warn") if still else "ok",
            Rows(EVERY, {"State": states or ["At risk"]}),
        ),
        Highlight("Accounts affected", len(who), "With a detection still open", "warn" if who else "ok"),
        Highlight("Detections", len(rows), f"In the last {DAYS} days", rows=Rows(EVERY)),
    ]
    if status.get("truncated"):
        report.notes.append(f"Only the first {len(rows):,} detections were read.")
    report.footnote = (
        "From Entra ID Protection's risk detections, which Microsoft keeps for 90 days. Risky users shows the "
        "accounts these add up to. Times are UTC."
    )
