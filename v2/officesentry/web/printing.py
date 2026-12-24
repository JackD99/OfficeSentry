"""PDF downloads for client-facing templates (anything extending ``reports/_layout.html``).

With WeasyPrint installed (the Docker image) the server renders the PDF. Without it (a Windows
PC running the portal straight from Python, say) the same template is served as a print-ready
page that opens the browser's print window, where "Save as PDF" gives the same layout. Either
way the PDF button always works.

A table report's PDF keeps the first ``PDF_MAX_ROWS`` rows of each table and says so: WeasyPrint's time
and memory grow with the rows (2,000 in each table took a 2,000-account client's change report to 53 s and
1.2 GB, on a server that may have 4 GB for everything). The same cap applies to a rollup's tenants, a
tenant's change report (its key and detail changes, new and fixed findings) and the cross-tenant change
list. The XLSX and CSV downloads always have every row.
"""

from __future__ import annotations

import dataclasses
from contextlib import nullcontext
from pathlib import Path

from flask import Response, g, render_template, request, url_for

from ..reports import export
from ..reports.data_reports import DataReport
from ..reports.month_changes import SEV_RANK, TenantChanges
from ..reports.rollups import Rollup
from ..reports.views import shares

PDF_MAX_ROWS = 500  # per table
PDF_WAIT = 10  # seconds a long one waits for another before the browser is asked to try again
ALL_IN_XLSX = "The spreadsheet (XLSX) has them all."

STATIC_DIR = Path(__file__).parent / "static"

MIMETYPES = {
    "pdf": "application/pdf",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "csv": "text/csv",
}


def file_response(body: bytes, filename: str, ext: str) -> Response:
    """A download of ``body`` as ``<filename>.<ext>`` (``filename`` from ``tables.filename``, without its
    extension). Every CSV and workbook goes through here so the name is always quoted, as the PDFs' is."""
    return Response(
        body, mimetype=MIMETYPES[ext], headers={"Content-Disposition": f'attachment; filename="{filename}.{ext}"'}
    )


def _who() -> int | None:
    """Whose long PDF it is, for one at a time each. The demo's visitors share an account, so there it's nobody's."""
    user = g.get("user")
    return None if user is None or g.get("public_demo") else user["id"]


def pdf_response(template: str, filename: str, **context) -> Response:
    """``filename`` without ``.pdf``. ``context`` is what the template needs besides the PDF flags."""
    if isinstance(context.get("report"), DataReport):
        context["report"] = cap_rows(context["report"])
    elif isinstance(context.get("report"), TenantChanges):
        context["report"] = cap_changes(context["report"])
    if isinstance(context.get("rollup"), Rollup):
        context["rollup"] = cap_rollup(context["rollup"])
    if isinstance(context.get("summaries"), list) and len(context["summaries"]) > PDF_MAX_ROWS:
        context["cut"] = len(context["summaries"])
        context["summaries"] = context["summaries"][:PDF_MAX_ROWS]
    if export.pdf_available():
        html = render_template(
            template,
            pdf=True,
            print_view=False,
            pdf_available=True,
            css_href=(STATIC_DIR / "report.css").as_uri(),
            **context,
        )
        # The browser asks again by itself, which it can't do for a form: sharing a pack with an auditor makes its PDF.
        asks_again = request.method in ("GET", "HEAD")
        with export.waiting_at_most(PDF_WAIT, _who()) if asks_again else nullcontext():
            body = export.to_pdf(html, STATIC_DIR.as_uri() + "/")
        return Response(
            body,
            mimetype="application/pdf",
            headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'},
        )
    # The browser names the saved PDF after the page title, so the title is the file name.
    return Response(
        render_template(
            template,
            pdf=False,
            print_view=True,
            print_name=filename,
            pdf_available=False,
            css_href=url_for("static", filename="report.css"),
            **context,
        )
    )


def _cut_note(limit: int, total: int, what: str, rest: str = ALL_IN_XLSX) -> str:
    return f"This PDF shows the first {limit:,} of {total:,} {what}. {rest}"


def cap_rows(report: DataReport, limit: int | None = None) -> DataReport:
    """The report with at most ``limit`` (``PDF_MAX_ROWS``) rows per table, each cut table saying how many
    there are and where the rest are (``cut``), and keeping the whole table as ``uncut`` for its counts."""
    limit = limit or PDF_MAX_ROWS
    if all(len(s.rows) <= limit for s in report.sections):
        return report
    sections, notice = [], report.notice
    for s in report.sections:
        if len(s.rows) <= limit:
            sections.append(s)
            continue
        if s.matched:  # every client's rows, already cut to what a spreadsheet holds (rollups.one_table)
            rest = f"The spreadsheet (XLSX) has the first {len(s.rows):,}, and each client's own report has the rest."
            note, notice = _cut_note(limit, s.matched, "rows", rest), ""  # the notice says the spreadsheet's part
        else:
            note = _cut_note(limit, len(s.rows), "rows")
        kept = range(limit)
        if s.group and any(s.flags):  # findings, grouped by check: a long check mustn't push out worse ones
            kept = sorted(sorted(range(len(s.rows)), key=lambda i: SEV_RANK.get(s.flags[i], 9))[:limit])
            note = f"This PDF shows the {limit:,} most severe of {len(s.rows):,} rows. {ALL_IN_XLSX}"
        rows, flags = [s.rows[i] for i in kept], [s.flags[i] for i in kept] if s.flags else []
        sections.append(dataclasses.replace(s, rows=rows, flags=flags, cut=note, uncut=s))
    return dataclasses.replace(report, sections=sections, notice=notice)


def cap_rollup(rollup: Rollup, limit: int | None = None) -> Rollup:
    """The rollup with at most ``limit`` tenants, saying so above its table."""
    limit = limit or PDF_MAX_ROWS
    if len(rollup.rows) <= limit:
        return rollup
    note = _cut_note(limit, len(rollup.rows), "clients")
    return dataclasses.replace(rollup, rows=rollup.rows[:limit], cut=note, uncut=rollup)


def cap_changes(tc: TenantChanges, limit: int | None = None) -> TenantChanges:
    """A tenant's change report with at most ``limit`` key changes, detail changes, new findings and fixed
    findings each, the cut lists named in one of the report's notes and each cut report saying how many it had."""
    limit = limit or PDF_MAX_ROWS
    whole = {"new findings": tc.new_findings, "fixed findings": tc.fixed_findings, "key changes": tc.key_changes}
    cut = [f"the first {limit:,} of {len(rows):,} {what}" for what, rows in whole.items() if len(rows) > limit]
    reports = tc.reports
    if tc.report_changes > limit:
        cut.append(f"{limit:,} of {tc.report_changes:,} changes in detail reports, some from each report")
        reports = []
        for r, room in zip(tc.reports, shares([r.count for r in tc.reports], limit), strict=True):
            if r.count <= room:
                reports.append(r)
                continue
            sections = []
            for s in r.sections:
                kept = s.changes[:room]
                room -= len(kept)
                sections.append(dataclasses.replace(s, changes=kept))
            reports.append(dataclasses.replace(r, sections=sections, cut_from=r.count))
    if not cut:
        return tc
    return dataclasses.replace(
        tc,
        new_findings=tc.new_findings[:limit],
        fixed_findings=tc.fixed_findings[:limit],
        key_changes=tc.key_changes[:limit],
        reports=reports,
        notes=[*tc.notes, f"Not everything is here. This PDF shows {'; '.join(cut)}. {ALL_IN_XLSX}"],
        uncut=tc,
    )
