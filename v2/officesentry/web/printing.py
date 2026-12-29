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

from ..reports import branding, export, paper_names, pdf_choice, stationery
from ..reports.data_reports import DataReport
from ..reports.month_changes import SEV_RANK
from ..snapshot import TenantSnapshot
from . import pdf_choices
from .access import is_staff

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


def _snapshot(report) -> TenantSnapshot | None:
    """What's stored of the client a report is about, for the links in its Detailed PDF. None for anybody who isn't
    staff, as on a page; on the public demo, whose clients aren't Microsoft's; and for a report about several."""
    tenant = getattr(report, "tenant", None)
    if "db" not in g or not is_staff() or g.get("public_demo") or tenant is None or "tenant_ref" not in tenant.keys():  # noqa: SIM118
        return None
    return TenantSnapshot(g.db, tenant)


def pdf_response(template: str, filename: str, **context) -> Response:
    """``filename`` without ``.pdf``, which gains the style's name. The style, the letter and the wording are as asked
    for (``pdf_choices.py``). ``context`` is what the template needs besides the PDF flags."""
    if isinstance(context.get("report"), DataReport):
        context["report"] = cap_rows(context["report"])
    if "db" in g:
        client = pdf_choice.client_of(context)
        own = stationery.load(g.db, client["id"] if client is not None else None)
        choice = pdf_choices.asked(own, covered=template in pdf_choice.COVERED, one_client=client is not None)
        given = {**context, "msp": branding.load(g.db).display_name}
        if client is not None and "tenant_ref" in client.keys():  # noqa: SIM118
            given["people"] = paper_names.of(g.db, client)
        snap = _snapshot(context.get("report"))
        usual = template
        template, more = pdf_choice.drawn(own, choice, template, given, snap)
        context.update(more)
        g.pdf_style = choice.style
        if template != usual:
            filename += pdf_choice.suffix(choice.style)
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
    g.own_style = True  # the page has the MSP's colour in it, so its one <style> is let through by the page's nonce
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
