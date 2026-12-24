"""The shared look of every XLSX download: a summary sheet, then one styled sheet per table.

Every table sheet has its column names in row 1 (bold, on the MSP's accent colour),
frozen, with a filter, sensible widths, real dates and numbers (``cells.xlsx_value``),
and prints landscape on one page width with the header repeated. The first sheet
says what the workbook is, who it's for, who prepared it and when, and lists the
other sheets. Values are never stored as formulas (``safe_xlsx``).

Rows go into the workbook compressed as they're made, so a sheet of hundreds of thousands takes little memory. That
fixes the order things are done in: a sheet's column widths, frozen panes and row heights are set before its first row,
and one sheet is finished before the next is started. Nothing goes to /tmp, where openpyxl would keep each sheet: that's
memory too (docker-compose.yml), an export that filled it left its files behind, and then no other could be made.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile

from .cells import printable, xlsx_value
from .safe_xlsx import cell as safe_cell

DEFAULT_ACCENT = "1F2937"
INK = "111827"
MUTED = "6B7280"
BAND = "F3F4F6"
DATE_FORMAT = "d mmm yyyy"
DATETIME_FORMAT = "d mmm yyyy hh:mm"
MIN_WIDTH, MAX_WIDTH = 8, 60
MAX_LINKS = 65_530  # the most Excel allows on one sheet
PAPER_A4 = 9
# Severity flag cells: (background, text), matching the colours on the page.
FLAG_FILLS = {
    "critical": ("FDECEA", "B42318"),
    "high": ("FDF0E6", "B54708"),
    "medium": ("FDF6E1", "8A5A00"),
    "low": ("F0F2F5", "475467"),
}


@dataclass
class Cover:
    """What the summary sheet says about the workbook."""

    title: str
    client: str = ""  # client name, or "All clients"
    generated_at: datetime | None = None
    prepared_by: str = ""
    tenant_ref: str = ""
    accent: str = ""  # "#0d7a5f", the MSP's brand colour
    intro: str = ""
    facts: list[tuple] = field(default_factory=list)  # (measure, value, note) rows
    notes: list[tuple[str, str]] = field(default_factory=list)  # (label, text) rows under the figures


def _hex(colour: str) -> str:
    colour = (colour or "").lstrip("#").upper()
    return colour if len(colour) == 6 and all(c in "0123456789ABCDEF" for c in colour) else DEFAULT_ACCENT


def _on(fill: str) -> str:
    r, g, b = (int(fill[i : i + 2], 16) / 255 for i in (0, 2, 4))
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    return "FFFFFF" if lum < 0.55 else INK


def _row(values: list) -> list:
    """A summary sheet row with its text cleaned of characters a workbook can't hold."""
    return [printable(v) if isinstance(v, str) else v for v in values]


def _number_format(value, source) -> str | None:
    """How a cell read from ``source`` shows: dates as dates, percentages as percentages, decimals to two
    places, and a change ("+4", "-1.5", "+4.6%") with its sign."""
    if isinstance(value, datetime):
        return DATETIME_FORMAT
    if isinstance(value, date):
        return DATE_FORMAT
    text = source if isinstance(source, str) else ""
    signed = text[:1] in ("+", "-")
    if isinstance(value, float) and text.endswith("%"):
        shown = "0%" if round(value * 100, 6).is_integer() else "0.0%"  # 0.29 * 100 is 28.999...
    elif isinstance(value, (int, float)) and signed:
        decimals = len(text.partition(".")[2])
        shown = "0." + "0" * decimals if decimals else "0"
    elif isinstance(value, int) and abs(value) >= 10_000:
        return "#,##0"  # 113280 items reads as 113,280; smaller counts need no separator
    elif isinstance(value, float):
        return "#,##0.00"
    else:
        return None
    return f"+{shown};-{shown};{shown}" if signed else shown


def _width(value) -> int:
    if isinstance(value, datetime):
        return 17
    if isinstance(value, date):
        return 12
    if isinstance(value, float):
        return len(f"{value:,.2f}")
    text = "" if value is None else str(value)
    return max((len(line) for line in text.split("\n")), default=0)


def _links_that_fit(links: dict[tuple[int, int], str]) -> dict[tuple[int, int], str]:
    """``links`` as they are when a sheet can hold them all. Otherwise each address is linked where it first comes in
    its column, as someone with forty rows has the same address on each."""
    if len(links) <= MAX_LINKS:
        return links
    first: dict[tuple[int, str], tuple[int, int]] = {}
    for where, href in sorted(links.items()):
        first.setdefault((where[1], href), where)
    return {where: href for (_column, href), where in list(first.items())[:MAX_LINKS]}


def _finisher(wb, archive: ZipFile):
    """openpyxl's writer for everything in a workbook but its sheets, which are in ``archive`` already."""
    from openpyxl.packaging.relationship import get_rels_path
    from openpyxl.writer.excel import ExcelWriter
    from openpyxl.xml.functions import tostring

    class Finisher(ExcelWriter):
        def _write_worksheets(self) -> None:
            for ws in self.workbook.worksheets:
                self.manifest.append(ws)
                if links := ws._writer._rels:
                    self._archive.writestr(get_rels_path(ws.path)[1:], tostring(links.to_tree()))

    return Finisher(wb, archive)


class Book:
    """Build a workbook: ``table()`` for each sheet, then ``save(cover)``."""

    def __init__(self, accent: str = ""):
        from openpyxl import Workbook

        self.wb = Workbook(write_only=True)
        self._file = BytesIO()
        self._archive = ZipFile(self._file, "w", ZIP_DEFLATED)
        self.accent = _hex(accent)
        self.used: set[str] = set()
        self.sheets: list[tuple[str, int, str]] = []  # (name, rows, description)
        self._styles: dict[tuple, object] = {}  # how each kind of cell looks, worked out once for the workbook

    def _name(self, title: str) -> str:
        from .tables import sheet_name

        return sheet_name(title, self.used)

    @contextmanager
    def _rows_of(self, ws):
        """Take ``ws``'s rows, once its widths and the rest are set, straight into the workbook."""
        from openpyxl.worksheet._writer import WorksheetWriter

        ws._id = len(self.wb.worksheets)  # names its file, whatever order the sheets end up in
        with self._archive.open(ws.path[1:], "w") as out:
            ws._writer = WorksheetWriter(ws, out)
            ws._writer.write_top()
            yield
            ws.close()

    def header(self, ws, names: list) -> list:
        """A row of column names, on the accent colour."""
        from openpyxl.styles import Alignment, Border, Font, PatternFill, Side

        out = []
        for name in names:
            cell = safe_cell(ws, name)
            cell.fill = PatternFill("solid", fgColor=self.accent)
            cell.font = Font(bold=True, color=_on(self.accent))
            cell.border = Border(bottom=Side(style="thin", color=self.accent))
            cell.alignment = Alignment(vertical="center", wrap_text=True)
            out.append(cell)
        return out

    def _cell(self, ws, value, number_format: str | None = None, wrap: bool = False, flag: str = "", href: str = ""):
        """One cell of a table: the bare value when nothing about it is special."""
        from openpyxl.styles import Alignment, Font, PatternFill

        look = (number_format, wrap, flag, bool(href))
        if not any(look) and not (isinstance(value, str) and value.startswith("=")):
            return value
        cell = safe_cell(ws, value)
        if href:
            cell.hyperlink = href
        if look in self._styles:
            cell._style = self._styles[look]
            return cell
        if number_format:
            cell.number_format = number_format
        if wrap:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
        if flag:
            cell.fill = PatternFill("solid", fgColor=FLAG_FILLS[flag][0])
            cell.font = Font(bold=True, color=FLAG_FILLS[flag][1])
        if href:
            cell.font = Font(color="1D4ED8", underline="single")
        self._styles[look] = cell._style
        return cell

    def table(
        self,
        title: str,
        columns: list[str],
        rows: list[list],
        *,
        flags: list | None = None,
        links: dict[tuple[int, int], str] | None = None,
        description: str = "",
        wrap: bool = True,
        flag_name: str = "Flag",
    ) -> None:
        """A sheet of ``rows`` under ``columns``. ``flags`` (a severity per row) add a coloured first column
        (called ``flag_name``) reading as the page does ("High");
        ``links`` maps (row index, column index) to an https address."""
        from openpyxl.utils import get_column_letter

        ws = self.wb.create_sheet(self._name(title))
        flagged = bool(flags) and any(flags)
        first = 1 if flagged else 0  # how many columns come before the row's own values
        header = ([flag_name] if flagged else []) + [printable(str(c)) for c in columns]
        widths = [len(str(c)) + 3 for c in header]  # room for the filter button
        long_cols: set[int] = set()
        by_row: dict[int, dict[int, str]] = {}  # each row's links, so a row looks only at its own
        for (ri, ci), href in _links_that_fit(links or {}).items():
            by_row.setdefault(ri, {})[ci] = href
        cells = [[xlsx_value(v) for v in row] for row in rows]
        for values in cells:
            for col, v in enumerate(values[: len(widths) - first], first):
                w = _width(v)
                widths[col] = max(widths[col], min(w, MAX_WIDTH))
                if wrap and (w > MAX_WIDTH or (isinstance(v, str) and "\n" in v)):
                    long_cols.add(col)
        flag_names = [(flags[i] if i < len(flags) else None) or "" for i in range(len(rows))] if flagged else []
        for flag in FLAG_FILLS.keys() & set(flag_names):
            widths[0] = max(widths[0], len(flag) + 1)

        for col, w in enumerate(widths, 1):
            ws.column_dimensions[get_column_letter(col)].width = max(MIN_WIDTH, w + 2)
        ws.freeze_panes = "A2"
        ws.row_dimensions[1].height = 20
        self._print_setup(ws, title)
        with self._rows_of(ws):
            ws.append(self.header(ws, header))
            for i, (row, values) in enumerate(zip(rows, cells, strict=True)):
                hrefs = by_row.get(i, {})
                out = [
                    self._cell(ws, v, _number_format(v, source), col in long_cols, href=hrefs.get(col - first, ""))
                    for col, (v, source) in enumerate(zip(values, row, strict=True), first)
                ]
                if flagged:
                    flag = flag_names[i]
                    out.insert(0, self._cell(ws, flag.capitalize() or None, flag=flag if flag in FLAG_FILLS else ""))
                ws.append(out)
                cells[i] = ()  # written: let it go
            if rows:
                ws.auto_filter.ref = f"A1:{get_column_letter(len(header))}{len(rows) + 1}"
        self.sheets.append((ws.title, len(rows), description))

    def _print_setup(self, ws, title: str) -> None:
        ws.print_title_rows = "1:1"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.paperSize = PAPER_A4
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.HeaderFooter.oddFooter.left.text = printable(title).replace("&", "&&")
        ws.HeaderFooter.oddFooter.right.text = "Page &P of &N"

    def save(self, cover: Cover | None = None) -> bytes:
        if cover is not None:
            self._cover(cover)
        if not self.wb.worksheets:
            self.table("No data", ["Note"], [["Nothing to export."]])
        self.wb.properties.modified = datetime.now(UTC).replace(tzinfo=None)
        _finisher(self.wb, self._archive).save()
        return self._file.getvalue()

    def _cover(self, cover: Cover) -> None:
        from openpyxl.styles import Alignment, Font

        name = "Summary"
        if name.lower() in self.used:  # a report table already called Summary: keep it, and put this first
            name = self._name("About this workbook")
        else:
            self.used.add(name.lower())
        ws = self.wb.create_sheet(name, 0)
        ws.sheet_view.showGridLines = False
        ws.column_dimensions["A"].width = 34
        ws.column_dimensions["B"].width = 22
        ws.column_dimensions["C"].width = 70
        self._print_setup(ws, cover.title)
        ws.page_setup.orientation = "portrait"
        left, wrapped = Alignment(horizontal="left"), Alignment(wrap_text=True, vertical="top")
        lines: list[tuple] = []

        def add(*cells, height: int | None = None) -> None:
            lines.append(cells)
            if height:
                ws.row_dimensions[len(lines)].height = height

        def cell(value, **look):
            made = safe_cell(ws, printable(value) if isinstance(value, str) else value)
            for what, how in look.items():
                setattr(made, what, how)
            return made

        title = Font(bold=True, size=16, color=self.accent if self.accent != DEFAULT_ACCENT else INK)
        add(cell(cover.title, font=title), height=24)
        if cover.client:
            add(cell(cover.client, font=Font(bold=True, size=13, color=INK)))
        made_by = []
        if cover.prepared_by:
            made_by.append(f"Prepared by {cover.prepared_by}")
        if cover.generated_at:
            made_by.append(f"{cover.generated_at.day} {cover.generated_at:%b %Y, %H:%M} UTC")
        if cover.tenant_ref:
            made_by.append(f"Microsoft 365 tenant {cover.tenant_ref}")
        if made_by:
            add(cell(" · ".join(made_by), font=Font(color=MUTED)))
        if cover.intro:
            add(cell(cover.intro, font=Font(color=INK)))
        if cover.facts:
            add()
            add(*self.header(ws, ["Measure", "Value", "Note"]), height=20)
            for fact in cover.facts:
                label, value, note = (list(fact) + ["", ""])[:3]
                shown = cell(xlsx_value(value), alignment=left)
                if number_format := _number_format(shown.value, value):
                    shown.number_format = number_format
                add(cell(label), shown, cell(note or None, alignment=wrapped))
        for label, text in cover.notes:
            add(cell(label, font=Font(bold=True)), cell(text, alignment=wrapped))
            ws.merged_cells.add(f"B{len(lines)}:C{len(lines)}")
        if self.sheets:
            add()
            add(*self.header(ws, ["Sheet", "Rows", "What it lists"]), height=20)
            for sheet, rows, description in self.sheets:
                target = "#'" + sheet.replace("'", "''") + "'!A1"  # Excel doubles a quote in a sheet name
                add(
                    cell(sheet, hyperlink=target, font=Font(color="1D4ED8", underline="single")),
                    cell(rows, alignment=left),
                    cell(description or None, alignment=wrapped),
                )
        with self._rows_of(ws):
            for line in lines:
                ws.append(line)
