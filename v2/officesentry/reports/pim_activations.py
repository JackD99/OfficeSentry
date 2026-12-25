"""Completed role activations from the existing Admin activity feed."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from .. import adminactivity
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Highlight, Section
from .registry import report


@report(
    "pim-activations",
    "PIM role activations",
    "Who activated an admin role through Privileged Identity Management, which role and when.",
    ("admin_activity",),
    group="identity",
    order=35,
    keywords="jit just-in-time eligible temporary elevation",
    compared=False,
)
def activations(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    events = snap.objects("admin_activity", "admin_event")
    window = (snap.objects("admin_activity", "audit_window") or [{}])[0]
    if events is None or not window.get("available", True):
        report.unavailable = "Admin activity isn't available for this client."
        return

    end = parse_ts(snap.as_of) or now
    start = end - timedelta(days=adminactivity.HISTORY_DAYS)
    history = adminactivity.from_history(snap.conn, snap.tenant["id"], start, end, ("role_activation",))
    if history is not None:
        events = adminactivity.with_snapshot(history, events)
        coverage = history[1]
        first = max(start, datetime.fromtimestamp(coverage.detailed_from, UTC))
        # The time since the last collection is not a missing interval.
        through = min(end, datetime.fromtimestamp(coverage.read_to, UTC))
        if first <= through:
            report.notes.append(f"Activity history from {first:%d %b %Y} to {through:%d %b %Y}.")
        else:
            report.notes.append("Admin activity covers " + adminactivity.window_text(window) + ".")
        if first < through and coverage.missing(int(first.timestamp()), int(through.timestamp())):
            report.notes.append("There are gaps in activity history. Some activations may be missing.")
            report.parts["history"] = "partial"
    else:
        report.notes.append("Admin activity covers " + adminactivity.window_text(window) + ".")

    table = Section(
        "Completed activations",
        ["When (UTC)", "Account", "Admin role", "Initiated by"],
        intro="Only successful PIM activations. The account received the role. The initiator can be a service.",
        empty="No successful role activations in the available activity.",
        compare=False,
    )
    for event in sorted(events, key=lambda e: str(e.get("time") or ""), reverse=True):
        if event.get("kind") != "role_activation" or event.get("result") != "success":
            continue
        at = parse_ts(event.get("time"))
        if at and not start <= at <= end:
            continue
        table.add(
            [
                at.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S") if at else "Unknown",
                adminactivity.named_targets(event) or "Unknown",
                event.get("detail") or "Unknown",
                event.get("actor") or "Unknown",
            ]
        )
    report.sections.append(table)
    if not table.rows and snap.capabilities.get("entra_p2") is False:
        # Without PIM nobody can activate a role: a bare 0 reads as nobody having needed to.
        table.empty = "Activating a role needs Privileged Identity Management, which needs Entra ID P2."
        report.highlights = [Highlight(table.title, "Not available", "Needs Entra ID P2")]
        return
    report.highlights = [Highlight(table.title, len(table.rows))]
