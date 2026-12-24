"""A row of a report table, opened: ``?row=<table>.<code>`` on the page that has the table (``reports/rows.py``).

It isn't a page of its own. The report page that draws the table reads the row from the report it has just built for
this reader, so the details are behind the same sign-in, client and report checks as the table, on the same day and
under the same clients' rows. ``rows.js`` asks for the same address and gets the details alone (``fragment``).
"""

from __future__ import annotations

from flask import render_template, request

from ..reports import rows, views
from ..reports.data_reports import DataReport
from .access import is_staff

ALONE = "row"  # the X-Requested-With of a script that wants the details without the page


def opened(report: DataReport, tables: list[views.TableView], view: views.View, path: str, day: str = "") -> dict:
    """Make the tables' rows open, and what the page's template needs to show the row its address asks for."""
    rows.open_rows(report, tables, view, path, every_column=is_staff())
    asked = request.args.get(rows.ROW, "")
    if not asked:
        return {"row_asked": False}
    table = asked.partition(".")[0]
    back = views.link(path, view, views.anchor(table) if any(tv.slug == table for tv in tables) else "")
    return {"row_asked": True, "row": rows.find(report, tables, asked), "row_back": back, "row_day": day}


def fragment(shown: dict) -> str | None:
    """The details alone, when that's all a script asked for."""
    if shown["row_asked"] and request.headers.get("X-Requested-With") == ALONE:
        return render_template("row_details.html", **shown)
    return None
