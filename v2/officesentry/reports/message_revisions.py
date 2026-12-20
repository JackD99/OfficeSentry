"""Changes to the message metadata already kept by Service health."""

from __future__ import annotations

from datetime import datetime, timedelta

from ..collectors.service_health import MESSAGES
from ..devices import parse_ts
from ..permission_batch import waiting_text
from ..snapshot import TenantSnapshot
from .data_reports import DataReport, Highlight, Section
from .registry import report

SOURCE = "service_health"
FIELDS = {
    "title": "Title",
    "category": "Category",
    "severity": "Severity",
    "services": "Services",
    "tags": "Tags",
    "major": "Major change",
    "actBy": "Action due",
    "start": "Start",
    "end": "End",
    "updated": "Updated",
}


def _runs(snap, now):
    # Keep failed and pruned runs in sequence. Filtering them out would bridge a gap.
    from .. import state_history

    # A live snapshot can include a run completed after the report clock was
    # captured. Keep that baseline, but never cross a historical cutoff.
    latest = snap.runs.get(SOURCE)
    finished = parse_ts(latest["finished_at"]) if latest else None
    end = parse_ts(snap.as_of) or max(now, finished or now)
    return snap.conn.execute(
        f"SELECT id, finished_at, status, truncated, {state_history.READABLE} AS readable "
        "FROM runs WHERE tenant_id = ? AND collector = ? AND finished_at BETWEEN ? AND ? "
        "ORDER BY finished_at, id",
        (
            snap.tenant["id"],
            SOURCE,
            (end - timedelta(days=90)).strftime("%Y-%m-%dT%H:%M:%SZ"),
            end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        ),
    )


def _messages(snap, run):
    from .. import state_history

    if run["status"] not in ("succeeded", "partial") or run["truncated"] or not run["readable"]:
        return None
    status = state_history.objects_of(snap.conn, run["id"], "service_health_status")
    parts = status[0].get("parts") if status else None
    if not isinstance(parts, dict) or parts.get("messages") != "read":
        return None
    return {
        m["_id"]: {field: _value(m.get(field)) for field in FIELDS}
        for m in state_history.objects_of(snap.conn, run["id"], "service_message")
    }


def _value(value):
    if isinstance(value, list):
        return ", ".join(sorted(str(item) for item in value)) or "Not set"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    return str(value or "Not set")


@report(
    "message-revisions",
    "Message centre revision history",
    "Changes to Microsoft 365 post titles, deadlines and other metadata over the last 90 days.",
    (SOURCE,),
    group="tenant",
    order=81,
    keywords="message center service health posts updated",
)
def revisions(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    revised = Section(
        "Revisions",
        ["Seen (UTC)", "Post ID", "Title", "Before", "After"],
        intro="One row per revision since the last sighting. A new update time alone may indicate "
        "a change to the post text. Office Sentry does not keep that text.",
        empty="No revisions observed.",
        compare=False,
    )
    listings = Section(
        "Listing changes",
        ["Seen (UTC)", "Post ID", "Title", "Change", "Last action due"],
        intro="A post may expire or disappear from the feed. This does not mean the work is complete.",
        compare=False,
        empty="No listing changes observed.",
    )
    gaps = Section("Not compared", ["Seen (UTC)", "Reason"], compare=False)
    last_seen = {}
    previous = None
    for run in _runs(snap, now):
        at = run["finished_at"]
        current = _messages(snap, run)
        if current is None:
            gaps.add([at, "Message centre not fully read"])
            previous = None
            continue
        if previous is not None:
            for key in sorted(previous.keys() ^ current.keys()):
                post = current.get(key) or previous[key]
                change = "No longer listed" if key not in current else "Returned" if key in last_seen else "First seen"
                listings.add([at, key, post["title"], change, post["actBy"]])
        for key, post in sorted(current.items()):
            old = last_seen.get(key)
            if old is not None and old != post:
                changed = [f for f in FIELDS if old[f] != post[f]]
                revised.add(
                    [
                        at,
                        key,
                        post["title"],
                        [f"{FIELDS[f]}: {old[f]}" for f in changed],
                        [f"{FIELDS[f]}: {post[f]}" for f in changed],
                    ]
                )
        last_seen.update(current)
        previous = current
    if previous is None and not last_seen:
        status = snap.objects(SOURCE, "service_health_status") or [{}]
        parts = status[0].get("parts")
        if isinstance(parts, dict) and parts.get("messages") == "waiting":
            report.unavailable = waiting_text(snap.tenant["name"], [MESSAGES])
        else:
            report.unavailable = "No complete message centre collection in the last 90 days."
        return
    for table in (revised, listings, gaps):
        table.rows.reverse()
        table.flags.reverse()
        report.sections.append(table)
        report.highlights.append(Highlight(table.title, len(table.rows)))
