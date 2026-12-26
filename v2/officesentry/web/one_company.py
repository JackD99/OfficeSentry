"""Whether the pages are for one company's own Microsoft 365 rather than an MSP's clients (``setup_guide.py``)."""

from __future__ import annotations

from flask import g

from .. import setup_guide


def one_company() -> bool:
    """Worked out once a request. Never on the public demo, whose visitor looks round an MSP."""
    if "one_company" not in g:
        g.one_company = g.get("db") is not None and not g.get("public_demo") and setup_guide.one_company(g.db)
    return g.one_company
