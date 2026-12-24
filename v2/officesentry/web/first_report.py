"""The answer to a download of a client's first report that isn't ready to go (``first_reports.py``)."""

from __future__ import annotations

from flask import g, render_template

from .. import first_reports
from .access import is_staff


def not_ready(tenant):
    """The page to answer with when a client's first report can't be downloaded yet (``first_reports.held``), or None:
    a file leaves the building without anything on it to say it's half finished, or whose it is."""
    waits = first_reports.held(g.db, tenant)
    if waits is None:
        return None
    return render_template("report_not_ready.html", tenant=tenant, waits=waits, staff=is_staff()), 409
