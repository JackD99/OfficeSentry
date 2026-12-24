"""Keep tenant-supplied text from becoming live formulas in XLSX exports.

Collected values (display names, rule names, app names) come from client
tenants. openpyxl stores any text starting with ``=`` as a formula, so a user
named ``=HYPERLINK(...)`` would run when the MSP opens the download.
"""

from __future__ import annotations


def cell(ws, value):
    """A cell for a row of ``ws`` (a write-only sheet), with text that openpyxl would treat as a formula kept as
    plain text."""
    from openpyxl.cell import WriteOnlyCell

    made = WriteOnlyCell(ws, value)
    if made.data_type == "f":
        made.data_type = "s"
    return made
