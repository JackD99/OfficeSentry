"""Saying that a change on Admin activity was expected, and taking it back (``expected_changes.py``), from the change's
own details. Nothing here reaches the client's Microsoft 365."""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode

from flask import Blueprint, flash, g, redirect, request, url_for

from .. import expected_changes
from ..db import audit
from ..reports import rows, views
from .access import can, is_staff, needs, report_capability, require, tenant_or_404

bp = Blueprint("expected_changes", __name__)

REPORT = "admin-activity"


def shown(tenant, key: str, row: rows.Details | None, past: bool) -> dict | None:
    """What a change's details add for the team: what was said about it, and the form for whoever may say it. None for
    any other row, on the report of a past day, and for a client's own people."""
    if key != REPORT or row is None or not row.key or past or not is_staff():
        return None
    action = expected_changes.find(g.db, tenant, row.key)
    if action is None:
        return None
    words = expected_changes.words(g.db, tenant["id"])
    return {
        "key": row.key,
        "word": words.on(action),
        "said": words.about(action),
        "before": words.before(action),
        "ours": expected_changes.confirmer(g.db),
        "manages": can("findings.manage", tenant["id"]),
    }


def ways_in(tables: list[views.TableView], key: str, tenant_id: int, past: bool) -> dict[str, str]:
    """Where each change to review opens, by its key, for the button beside it. Empty for whoever can't confirm one."""
    if key != REPORT or past or not is_staff() or not can("findings.manage", tenant_id):
        return {}
    table = next((tv for tv in tables if tv.section.title == "Changes to review"), None)
    if table is None:
        return {}
    pairs = zip(table.keys, table.rows, strict=False)
    return {change: table.opener.details(cells) for change, (cells, _flag) in pairs if change}


def _back(tenant_id: int):
    """The report as it was being read, with the details closed."""
    view = urlencode(
        [(k, v) for k, v in parse_qsl(request.form.get("view", ""), keep_blank_values=True) if k != rows.ROW]
    )
    page = url_for("reports.data_report", tenant_id=tenant_id, key=REPORT)
    return redirect(page + (f"?{view}" if view else "") + "#t-changes-to-review")


@bp.post("/tenants/<int:tenant_id>/expected-changes")
@needs("findings.manage", kind="staff")
def say(tenant_id: int):
    """Say that a change was expected, or take that back. The note never goes in the activity log."""
    tenant = tenant_or_404(tenant_id)
    require(report_capability(REPORT), tenant_id=tenant["id"])
    expected = request.form.get("say") != "take_back"
    note = request.form.get("note", "").strip()
    if expected and not note:
        flash("Say why it was expected, so whoever reads it later knows.", "error")
        return _back(tenant["id"])
    action = expected_changes.find(g.db, tenant, request.form.get("change", ""))
    if action is None:
        flash(
            "Nothing was saved: that change isn't here any more, or more of it has come in since. Look again.", "error"
        )
        return _back(tenant["id"])
    word = expected_changes.words(g.db, tenant["id"]).on(action)
    if expected and word:
        flash(f"{word.by} already confirmed that change.", "info")
    elif not expected and not word:
        flash("That change is already back under Changes to review.", "info")
    else:
        expected_changes.say(g.db, tenant["id"], action, g.user, expected=expected, note=note)
        said = "change_expected" if expected else "change_expected_undone"
        audit(g.db, g.user["username"], said, tenant["id"], f"{action.activity}: {action.targets}"[:300])
        flash(
            "Confirmed. It's under Expected changes now." if expected else "It's back under Changes to review.",
            "success",
        )
    return _back(tenant["id"])
