"""Compare adjacent policy collections without collapsing reversals."""

import json
from datetime import datetime, timedelta

from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Highlight, Rows, Section
from .registry import report

SOURCE = "conditional_access"
IGNORE = {"_id", "id", "createdDateTime", "modifiedDateTime", "@odata.context", "@odata.etag"}


def _normal(value):
    # Graph can return membership lists and grant controls in different orders.
    if isinstance(value, list):
        return sorted((_normal(item) for item in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, dict):
        return {k: _normal(v) for k, v in value.items() if v is not None}
    return value


def _fields(before, after, prefix=""):
    for name in sorted(before.keys() | after.keys()):
        old, new = before.get(name), after.get(name)
        if old == new:
            continue
        path = prefix + name
        if isinstance(old, dict) and isinstance(new, dict):
            yield from _fields(old, new, path + ".")
        else:
            yield path, old, new


def _show(value):
    if value is None:
        return "Not set"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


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


def _policies(snap, run):
    from .. import state_history

    if run["status"] not in ("succeeded", "partial") or run["truncated"] or not run["readable"]:
        return None
    total = snap.conn.execute(
        "SELECT value FROM metrics WHERE tenant_id=? AND run_id=? AND key='ca.policies_total'",
        (snap.tenant["id"], run["id"]),
    ).fetchone()
    policies = state_history.objects_of(snap.conn, run["id"], "ca_policy")
    # A licence skip writes empty objects too. Only a confirmed total of zero proves an empty inventory.
    if (not total and (not policies or run["status"] == "partial")) or (total and total["value"] != len(policies)):
        return None
    return {p["_id"]: _normal({k: v for k, v in p.items() if k not in IGNORE}) for p in policies}


@report(
    "ca-history",
    "Conditional Access change history",
    "Policy additions, edits and removals between consecutive collections over the last 90 days.",
    (SOURCE,),
    group="identity",
    order=41,
    keywords="ca changes ca history reversal policy changes before after",
)
def history(snap: TenantSnapshot, now: datetime, report: DataReport) -> None:
    changes = Section(
        "Policy changes",
        ["Seen (UTC)", "Policy", "Change", "Field", "Before", "After", "Policy ID"],
        intro="Each row is one policy change. Times are when Office Sentry observed the change.",
        empty="No changes found between comparable collections.",
        compare=False,
        optional=("Policy ID",),
    )
    gaps = Section(
        "Not compared",
        ["Seen (UTC)", "Reason"],
        intro="A complete collection after a gap sets a new baseline.",
        compare=False,
    )
    previous = last = None
    seen = False
    for run in _runs(snap, now):
        at = run["finished_at"]
        day = parse_ts(at).date()
        current = _policies(snap, run)
        if current is None:
            gaps.add([at, "Failed, incomplete or unavailable collection"])
        elif last and (day - last).days > 1:
            gaps.add([at, "Missing daily collection"])
        elif previous is not None:
            for key in sorted(current.keys() | previous.keys()):
                old, new = previous.get(key), current.get(key)
                if old == new:
                    continue
                name = (new or old or {}).get("displayName") or key
                if old is None or new is None:
                    changes.add(
                        [
                            at,
                            name,
                            "Added" if old is None else "Removed",
                            "state",
                            _show((old or {}).get("state")),
                            _show((new or {}).get("state")),
                            key,
                        ]
                    )
                else:
                    fields = list(_fields(old, new))
                    changes.add(
                        [
                            at,
                            name,
                            "Edited",
                            [f for f, _, _ in fields],
                            [f"{f} = {_show(v)}" for f, v, _ in fields],
                            [f"{f} = {_show(v)}" for f, _, v in fields],
                            key,
                        ]
                    )
        seen = True
        previous, last = current, day
    if not seen:
        report.unavailable = "No Conditional Access collections in the last 90 days."
        return
    if gaps.rows:
        n = len(gaps.rows)
        changes.intro += (
            f" {plural(n, 'collection')} in this period couldn't be compared, so a change made around then isn't "
            f"here, and nothing is called removed because of it. See Not compared."
        )
    for table in (changes, gaps):
        table.rows.reverse()
        table.flags.reverse()
        report.sections.append(table)
        foot = "Seen in the last 90 days" if table is changes else "Days without a complete collection to compare"
        report.highlights.append(Highlight(table.title, len(table.rows), foot, rows=Rows(table.title)))
