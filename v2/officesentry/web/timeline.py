"""A client's Timeline (``reports/timeline.py``): the Changes tab's third page, staff only, with its downloads.

The page shows each person only what they open on this client (``access.opens_on``, ``collect`` for failed
collections, ``month_end.review`` for staff-only notes), as What changed does.
"""

from __future__ import annotations

from datetime import UTC, datetime

from flask import Blueprint, Response, g, render_template, request, url_for

from ..db import audit
from ..reports import branding, documents, tables, timeline, workbook
from ..reports.month_changes import PERIODS
from . import as_of, changes_bar
from .access import can, needs, opens_on, tenant_or_404
from .printing import pdf_response

bp = Blueprint("timeline", __name__)

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PERIOD_LABELS = {12: "Last 12 months", 24: "Last 24 months", 0: "Everything kept"}


def _months() -> int:
    raw = request.args.get("months", "")
    if raw == "all":
        return 0
    try:
        n = int(raw)
    except ValueError:
        return timeline.DEFAULT_MONTHS
    return n if n in timeline.PERIODS and n else timeline.DEFAULT_MONTHS


def _show() -> str:
    show = request.args.get("show", "")
    return show if show in timeline.GROUP_TITLES else ""


def _href(target: str, tenant_id: int) -> str:
    """Where an entry's title opens. The template only links it for someone who opens that page."""
    if target == "findings":
        return url_for("reports.tenant_findings", tenant_id=tenant_id)
    if target == "resolved":
        return url_for("reports.resolved_findings", tenant_id=tenant_id)
    if target == timeline.ADMIN_REPORT:
        return url_for("reports.data_report", tenant_id=tenant_id, key=timeline.ADMIN_REPORT)
    if target == "report-history":
        return url_for("email.report_history", tenant_id=tenant_id)
    if target == "manage":
        return url_for("tenant_admin.manage", tenant_id=tenant_id)
    if target.startswith("run:"):
        return url_for("tenants.run", run_id=int(target[4:]))
    if target.startswith("review:"):
        return url_for("reporting.review", period=target[7:], tenant_id=tenant_id)
    return ""


def _url(tenant_id: int, months: int, show: str, dates: dict | None = None) -> str:
    args = dict(dates or {})
    if months != timeline.DEFAULT_MONTHS:
        args["months"] = "all" if months == 0 else months
    if show:
        args["show"] = show
    return url_for("timeline.page", tenant_id=tenant_id, **args)


def _page(t) -> dict:
    today = datetime.now(UTC).date()
    months, show = _months(), _show()
    # The dates chosen on What changed, until one of this page's own periods is picked.
    span = None if "months" in request.args else as_of.span(g.db, t["id"], request.args, PERIODS)
    dates = span.query if span else {}
    tl = timeline.build(
        g.db,
        t,
        months=months,
        show=show,
        opens=opens_on(t["id"]),
        collects=can("collect", t["id"]),
        reviews=can("month_end.review", t["id"]),
        between=(span.since, span.until) if span else None,
    )
    for m in tl.months:
        for e in m.entries:
            e.href = _href(e.target, t["id"])
    query = dict(dates)
    if months != timeline.DEFAULT_MONTHS:
        query["months"] = "all" if months == 0 else months
    if show:
        query["show"] = show
    period = span.words[:1].upper() + span.words[1:] if span else PERIOD_LABELS[months]
    said = span.words if span else period.lower()
    slug = span.slug if span else "all" if months == 0 else f"{months}-months"
    began, ended = (span.since.date(), span.until.date()) if span else (None, today)
    title = f"{timeline.GROUP_TITLES[show]} at {t['name']}, {said}" if show else f"{t['name']}, {said}"
    return {
        "tl": tl,
        "months": months,
        "show": show,
        "query": query,
        "slug": slug + (f"-{show}" if show else ""),
        "span": span,
        "title": title,
        "period": period,
        "said": said,
        "groups": timeline.GROUPS,
        "show_links": [
            changes_bar.Choice("Everything", _url(t["id"], months, "", dates), not show, tl.total),
            *(
                changes_bar.Choice(label, _url(t["id"], months, key, dates), show == key, tl.counts[key])
                for key, label in timeline.GROUPS
            ),
        ],
        "bar": changes_bar.build(
            g.db,
            t["id"],
            changes_bar.TIMELINE,
            period,
            began or tl.since,
            ended,
            changes_bar.timeline_dates(months, span),
            **({"show": show} if show else {}),
        ),
        # Each month's heading opens What changed between its first and last day (or today).
        "changed": {
            m.key: url_for(
                "across.tenant_changes",
                tenant_id=t["id"],
                **{"from": max(m.start, began or m.start).isoformat(), "to": min(m.end, ended).isoformat()},
            )
            for m in tl.months
        },
    }


@bp.get("/tenants/<int:tenant_id>/timeline")
@needs("reports.changes", kind="staff")
def page(tenant_id: int):
    t = tenant_or_404(tenant_id)
    return render_template("timeline.html", tenant=t, **_page(t))


@bp.get("/tenants/<int:tenant_id>/timeline.pdf")
@needs("reports.changes", "export", kind="staff")
def pdf(tenant_id: int):
    t = tenant_or_404(tenant_id)
    page = _page(t)
    report = documents.timeline(page["tl"], page["period"])
    resp = pdf_response("reports/detail.html", f"timeline-{page['slug']}-{tables.slug(t['name'])}", report=report)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"timeline-{page['slug']}.pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/timeline.csv", defaults={"ext": "csv"})
@bp.get("/tenants/<int:tenant_id>/timeline.xlsx", defaults={"ext": "xlsx"})
@needs("reports.changes", "export", kind="staff")
def download(tenant_id: int, ext: str):
    t = tenant_or_404(tenant_id)
    page = _page(t)
    tl = page["tl"]
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"timeline-{page['slug']}.{ext}")
    sheets = timeline.to_tables(tl)
    if ext == "csv":
        body = tables.to_csv(sheets[0])
    else:
        brand = branding.load(g.db)
        body = tables.to_xlsx(
            sheets,
            cover=workbook.Cover(
                f"Timeline: {page['said']}",
                t["name"],
                datetime.now(UTC),
                brand.display_name,
                t["tenant_ref"],
                brand.accent,
                "What happened at this client, month by month, from what Office Sentry keeps.",
                [("Entries", tl.shown, "newest first"), ("Months", len(tl.months), "")],
            ),
        )
    filename = f"timeline-{page['slug']}-{tables.slug(t['name'])}.{ext}"
    return Response(
        body,
        mimetype=XLSX if ext == "xlsx" else "text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
