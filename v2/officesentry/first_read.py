"""A client's first read, which nothing found in is new: it was there all along. The monthly review, the weekly
digest, Today and the month-end list all ask here, so "new" means the same on each."""

from __future__ import annotations

from datetime import datetime, timedelta

from .text import plural
from .times import ISO

# Findings first seen this soon after a client's first collection are from its first read: data sources finish at
# different times, and one that failed is tried again.
LASTS = timedelta(days=1)


def ends(conn, tenant_ids) -> dict[int, str]:
    """When each client's first read ended (ISO, UTC). A client nothing was ever read for isn't in it."""
    ids = list(tenant_ids)
    marks = ",".join("?" * len(ids))
    rows = conn.execute(
        "SELECT tenant_id, MIN(finished_at) AS first FROM runs"
        f" WHERE tenant_id IN ({marks}) AND status IN ('succeeded', 'partial') GROUP BY tenant_id",
        ids,
    )
    return {
        r["tenant_id"]: (datetime.fromisoformat(r["first"].replace("Z", "+00:00")) + LASTS).strftime(ISO)
        for r in rows
        if r["first"]
    }


def found_then(row, ended: str | None, since: str) -> bool:
    """Whether a finding is from the client's first read, and hasn't been fixed and come back since ``since``."""
    return ended is not None and row["first_seen"] <= ended and (row["reopened_at"] or "") < since


def counted(found) -> str:
    """How many critical and high findings it had: "2 critical and 7 high findings"."""
    n = {s: sum(r["severity"] == s for r in found) for s in ("critical", "high")}
    if all(n.values()):
        return f"{n['critical']:,} critical and {plural(n['high'], 'high finding')}"
    return plural(len(found), "critical finding" if n["critical"] else "high finding")
