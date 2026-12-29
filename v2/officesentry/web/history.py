"""A tenant's Activity history page (``reports/activity_history.py``) and its month downloads. Staff only."""

from __future__ import annotations

import csv
import re
from datetime import timedelta
from io import StringIO

from flask import Blueprint, Response, abort, current_app, g, render_template, request

from .. import events, retention
from ..db import audit, connect
from ..reports import activity_history, tables
from ..reports.month_changes import PERIODS
from . import as_of, changes_bar
from .access import needs, tenant_or_404

bp = Blueprint("history", __name__)

# fullmatch: "$" also matches before a final newline, which then reached the download's file name. Year 0
# isn't a date Python has.
MONTH = re.compile(r"(?!0000)\d{4}-(0[1-9]|1[0-2])")


@bp.get("/tenants/<int:tenant_id>/activity")
@needs("reports.activity")
def activity(tenant_id: int):
    t = tenant_or_404(tenant_id)
    policy = retention.load(g.db, current_app.extensions["officesentry.config"], t["id"])
    # The dates chosen on What changed, if it was opened from there: the figures at the top are for those days.
    span = as_of.span(g.db, t["id"], request.args, PERIODS, events.clock())
    chosen = {}
    if span:
        last, days = span.until.date(), span.query.get("days")
        first = last - timedelta(days=days - 1) if days else span.since.date()  # whole days, as the page counts them
        chosen = {"between": (first, last), "words": span.words}
    page = activity_history.build(g.db, t["id"], policy, **chosen)
    today = events.clock().date()
    since, until = chosen["between"] if span else (today - timedelta(days=activity_history.RECENT_DAYS - 1), today)
    said = span.words[:1].upper() + span.words[1:] if span else ""
    dates = span.query if span else {"days": activity_history.RECENT_DAYS}
    return render_template(
        "activity_history.html",
        tenant=t,
        page=page,
        span=span,
        bar=changes_bar.build(g.db, t["id"], changes_bar.LOGS, said, since, until, dates),
        describe=retention.describe,
        ranges=activity_history.ranges_text,
        reports_from=as_of.earliest(g.db, t["id"]),  # the first day a day's bar can open the report as it was
    )


@bp.get("/tenants/<int:tenant_id>/activity/sign-ins-<period>.csv")
@needs("reports.activity", "export")
def signins_csv(tenant_id: int, period: str):
    t = tenant_or_404(tenant_id)
    if not MONTH.fullmatch(period):
        abort(404)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"sign-ins-{period}.csv")
    db_path, tid = current_app.extensions["officesentry.config"].db_path, t["id"]

    def rows():
        # Streamed, so a big month never sits in memory; the request's own connection is closed by then.
        conn = connect(db_path)
        try:
            yield from _lines(conn, tid, period)
        finally:
            conn.close()

    filename = f"sign-ins-{period}-{tables.slug(t['name'])}.csv"
    return Response(
        rows(),
        mimetype="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _lines(conn, tenant_id: int, period: str):
    out = StringIO()
    writer = csv.writer(out, lineterminator="\r\n")
    writer.writerow(activity_history.SIGNIN_CSV_COLUMNS)
    yield "\ufeff" + out.getvalue()  # BOM so Excel reads UTF-8
    for row in activity_history.signin_rows(conn, tenant_id, period):
        out.seek(0)
        out.truncate()
        writer.writerow([tables.csv_cell(v) for v in row])
        yield out.getvalue()
