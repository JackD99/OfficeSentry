"""Columns from other reports (``reports/borrowed.py``), for whoever is signed in.

A page, a download and the API add them here, so all three ask the same question: does this person open the report the
column is from, on this client? Client accounts are lent nothing: what they see is chosen a report at a time
(``client_portal``), and a column would be a way round that.
"""

from __future__ import annotations

from datetime import UTC, datetime
from urllib.parse import urlencode

from flask import g, request, url_for

from ..reports import borrowed, views
from ..reports.data_reports import DataReport
from ..snapshot import TenantSnapshot
from .access import is_staff, opens_on


def lender(tenant, as_of: datetime | None = None) -> borrowed.Lender:
    """What lends to the signed-in person on this client: nothing, for one of the client's own people."""
    # The snapshot is the page's own: what one report has read isn't read again for the next.
    opens = opens_on(tenant["id"]) if is_staff() else None
    snap = TenantSnapshot(g.db, tenant, as_of=as_of)
    return borrowed.Lender(g.db, tenant, datetime.now(UTC), opens=opens, as_of=as_of, snap=snap)


def lender_with(tenant, snap: TenantSnapshot | None) -> borrowed.Lender:
    """The same, over the client's snapshot when there is one, for a page of every client's rows."""
    opens = opens_on(tenant["id"]) if is_staff() else None
    return borrowed.Lender(g.db, tenant, datetime.now(UTC), opens=opens, snap=snap)


def added(tenant, report: DataReport, view: views.View, as_of: datetime | None = None) -> DataReport:
    """The report with the columns the view asks other reports for, or a note of why one isn't there."""
    return lender(tenant, as_of).add(report, view) if view.borrowed else report


def in_a_file(report: DataReport) -> str:
    """What the activity log says of a file with columns from other reports, after its name."""
    keys = borrowed.sources(report)
    return f", columns from {', '.join(keys)}" if keys else ""


def offer(tenant, key: str, tables: list[views.TableView], view: views.View, path: str, as_of=None) -> None:
    """Give each table that another report could add a column to the way to choose one (``TableView.add_href``).
    ``path`` is the report page's address with whatever else it keeps, such as a past day."""
    if not is_staff():
        return
    lends = lender(tenant, as_of)
    kept = path.partition("?")[2]
    for tv in tables:
        if not tv.omitted and lends.can_add(tv.section):
            page = url_for("reports.add_column", tenant_id=tenant["id"], key=key, table=tv.slug)
            tv.add_href = views.link(f"{page}?{kept}" if kept else page, view)


def rest_of_address() -> str:
    """What this address carries besides the view: the day, who is followed, the saved view it's on."""
    rest = [(k, v) for k, v in request.args.items(multi=True) if k not in views.PARAMS]
    return f"?{urlencode(rest)}" if rest else ""
