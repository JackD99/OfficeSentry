"""Coming up: what falls due in the next 90 days across the tenants a person can see (``upcoming.py``).

Staff only. Analysts see their granted tenants; Office Sentry's own certificates are for admins. The table is
the shared report table, so filters, sort and the PDF, XLSX and CSV downloads keep the same view.
"""

from __future__ import annotations

from flask import Blueprint, g, render_template, request

from .. import leaving, upcoming
from ..db import audit
from ..reports import branding, data_reports, tables, views
from ..reports.data_reports import Rows
from . import my_work
from .access import can, is_staff, needs, visible_tenants
from .held import held_on
from .printing import file_response, pdf_response

bp = Blueprint("upcoming", __name__)


def _collect() -> upcoming.Upcoming:
    return upcoming.collect(
        g.db,
        visible_tenants(g.db, g.user),
        ours=can("settings.manage"),
        leavers=lambda tenant_id: is_staff() and can(leaving.NEEDS, tenant_id),
    )


@bp.get("/upcoming")
@needs("clients.compare", "reports.tenant")
def index():
    up = _collect()
    report = upcoming.report(up, held_on(up.items))
    view = views.View.parse(request.args)
    return render_template(
        "upcoming.html",
        up=up,
        report=report,
        view_query=view.query(),
        tables=views.table_views(report, view, request.path),
        links=views.headline_links(report, request.path),
        counts=up.counts(),
        w=upcoming,
        work=my_work.coming_up_forms(up.items),
        first_day=my_work.first_day(),
        types=[
            (t, n, views.rows_link(report, Rows(upcoming.TABLE, {"Type": t}), request.path)) for t, n in up.by_type()
        ],
    )


@bp.get("/upcoming.pdf", defaults={"ext": "pdf"})
@bp.get("/upcoming.xlsx", defaults={"ext": "xlsx"})
@bp.get("/upcoming.csv", defaults={"ext": "csv"})
@needs("clients.compare", "reports.tenant", "export")
def download(ext: str):
    up = _collect()
    report = views.apply(upcoming.report(up, held_on(up.items)), views.View.parse(request.args))
    name = tables.filename("coming-up")  # as the weekly email names it
    if ext == "pdf":
        resp = pdf_response("reports/detail.html", name, report=report)
    elif ext == "xlsx":
        resp = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), name, ext)
    else:
        resp = file_response(tables.to_csv(data_reports.section_table(report.sections[0])), name, ext)
    audit(g.db, g.user["username"], "report_downloaded", None, f"{upcoming.KEY}.{ext}")
    return resp
