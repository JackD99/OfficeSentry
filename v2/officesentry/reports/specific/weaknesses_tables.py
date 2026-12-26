"""Rows for the report library's list of every known weakness in installed software, once each.

Counts of devices only: no row says which. Only the latest list is kept, so there's none for an earlier day. Nothing
here calls Microsoft.
"""

from __future__ import annotations

from datetime import datetime

from ... import clouds
from ... import weaknesses as w
from ...snapshot import TenantSnapshot
from ...values import as_text, positive
from ..data_reports import DataReport, Link, Section
from ..registry import source
from ..software_weaknesses import LEVELS, NO_ATTACK, NOT_COLLECTED, NOT_KNOWN, SEVERITIES, _name, _names, _why_not

WEAKNESSES = "Every weakness"


@source(
    "weakness-list",
    "Every known weakness",
    "Each weakness Defender for Endpoint found, with the software that has it and how many devices.",
    ("software_weaknesses",),
    needs=("reports.devices",),
    dated=False,  # only the latest list is kept
)
def weakness_list(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if why := clouds.missing(clouds.of(snap.tenant), w.COLLECTOR):
        out.unavailable = why
        return
    status = (snap.objects(w.COLLECTOR, "weakness_status") or [None])[0]
    if not isinstance(status, dict):
        out.unavailable = NOT_COLLECTED
        return
    parts = status.get("parts") or {}
    if why := _why_not(snap, status, parts):
        out.unavailable = why
        return
    found = snap.objects(w.COLLECTOR, "weakness_cve")
    if parts.get(w.WEAKNESSES) != w.READ or found is None or "cvesLeftOut" not in status:
        out.unavailable = "The list of weaknesses hasn't been read yet. Refresh Software weaknesses on the client page."
        return
    if w.WEAKNESSES in _names(status.get("cut")) or positive(status.get("cvesLeftOut")):
        out.notes.append("There were more weaknesses than are kept, so the least serious may be missing.")
    names = {as_text(s.get("_id")): _name(s) for s in snap.objects(w.COLLECTOR, "weak_software") or []}
    table = Section(
        WEAKNESSES,
        ["Weakness", "Severity", "Score", "Software", "Devices", "Known attack", "Update", "First seen here"],
        intro="Each weakness once, however many devices have it. The score is out of 10. Updating the software closes "
        "all of its weaknesses at once, so start from Updates that fix weaknesses.",
        empty="Defender found no known weaknesses.",
        drifts=("Devices", "Score"),
    )
    order = list(SEVERITIES)
    rows = []
    for one in found:
        cve, severity, score = as_text(one.get("_id")), as_text(one.get("severity")), one.get("score")
        attack, on = as_text(one.get("attack")), positive(one.get("devices"))
        row = [
            Link(cve, f"https://www.cve.org/CVERecord?id={cve}") if w.CVE.fullmatch(cve) else cve,
            SEVERITIES.get(severity, NOT_KNOWN),
            score if isinstance(score, int | float) and not isinstance(score, bool) else "",
            sorted({names[k] for k in _names(one.get("software")) if k in names}),
            on,
            LEVELS.get(attack, NO_ATTACK),
            "Not yet for some" if positive(one.get("unfixed")) else "Available",
            as_text(one.get("first")),
        ]
        rank = order.index(severity) if severity in order else len(order)
        flag = "high" if severity == "critical" else "medium" if severity == "high" else None
        rows.append((rank, -on, cve, row, flag))
    for *_, cve, row, flag in sorted(rows, key=lambda r: r[:3]):
        table.add(row, flag, key=cve)
    out.sections = [table]
