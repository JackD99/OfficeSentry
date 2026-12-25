"""When somebody leaves, on their own page (``leaving.py``): the last day, a note and who looks after it.

Staff only, whoever may open the client's People. Setting it takes ``findings.manage``, as handing any work on does, and
it goes to a colleague who may open People there. Nothing here reaches the client's Microsoft 365, and a client's own
people never see it. The activity log says who set which day for whom, never the note.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, date, datetime

from flask import Blueprint, abort, flash, g, redirect, request, url_for

from .. import findings, formatting, home, item_states, leaving
from ..db import audit, transaction
from ..snapshot import TenantSnapshot
from ..text import plural
from . import finding, public_demo
from .access import can, is_staff, needs, tenant_or_404

bp = Blueprint("leaving", __name__)


@dataclass
class Shown:
    """What the page says about somebody's leaving, and what its form needs."""

    row: leaving.Leaving | None
    state: str = ""
    when: str = ""  # "in 3 days", "yesterday"
    holder: str = ""  # who looks after it
    holder_id: int | None = None
    holders: list = field(default_factory=list)  # who it can go to; empty for whoever can't set it
    first: date | None = None
    last: date | None = None


def _when(days: int) -> str:
    if days < 0:
        return "yesterday" if days == -1 else f"{plural(-days, 'day')} ago"
    return {0: "today", 1: "tomorrow"}.get(days, f"in {plural(days, 'day')}")


def is_leaving(tenant, user_id: str) -> bool:
    """Whether the team was told the person is leaving, for a reader who may know."""
    return is_staff() and leaving.of_person(g.db, tenant["id"], user_id) is not None


def shown(tenant, profile) -> Shown | None:
    """None for a client's own people, and where there's nothing to say or set."""
    if not is_staff():
        return None
    now, enabled = datetime.now(UTC), profile.user.get("accountEnabled")
    today, row = leaving.local_day(now), leaving.of_person(g.db, tenant["id"], profile.user_id)
    manages = can("findings.manage", tenant["id"]) and not public_demo.active(g.db)
    if row is None and (enabled is False or not manages):
        return None
    out = Shown(row, first=today - leaving.EARLIEST, last=today + leaving.LATEST)
    if manages:
        out.holders = finding.holders(tenant["id"], leaving.NEEDS)
    if row is not None:
        began = leaving.read_began(TenantSnapshot(g.db, tenant))
        out.state = leaving.state(row.last_day, enabled, True, began, True, now)
        out.when = _when((row.last_day - today).days)
        kept = item_states.load(g.db, [tenant["id"]]).get((tenant["id"], row.key)) or {}
        out.holder_id = kept.get("handed_to")
        out.holder = home.usernames(g.db, {out.holder_id} - {None}).get(out.holder_id, "")
    return out


def _back(tenant_id: int, user_id: str):
    return redirect(url_for("people.person", tenant_id=tenant_id, user_id=user_id) + "#leaving")


@bp.post("/tenants/<int:tenant_id>/users/<user_id>/leaving")
@needs("findings.manage", leaving.NEEDS, kind="staff")
def save(tenant_id: int, user_id: str):
    """Set somebody's last day, or take it away."""
    tenant = tenant_or_404(tenant_id)
    user = leaving.account(TenantSnapshot(g.db, tenant), user_id)
    if user is None:
        abort(404)
    before, by = leaving.of_person(g.db, tenant_id, user_id), g.user["username"]
    who = user.get("userPrincipalName") or user.get("displayName") or user_id
    if request.form.get("remove"):
        if before is not None:
            with transaction(g.db):
                leaving.forget(g.db, tenant_id, user_id)
                audit(g.db, by, "leaving_date_removed", tenant_id, who)
            flash("The leaving date is gone. Nothing was changed at the client.", "success")
        return _back(tenant_id, user_id)
    now = datetime.now(UTC)
    day = leaving.parse_day(request.form.get("last_day", "").strip(), leaving.local_day(now))
    if day is None:
        flash("Pick a last day from a month ago to a year ahead.", "error")
        return _back(tenant_id, user_id)
    note = request.form.get("note", "").strip()
    if len(note) > leaving.MAX_NOTE:
        flash(f"Keep the note to {leaving.MAX_NOTE} characters. Nothing was saved.", "error")
        return _back(tenant_id, user_id)
    to = request.form.get("to", "")
    holder = next((u for u in finding.holders(tenant_id, leaving.NEEDS) if str(u["id"]) == to), None)
    if holder is None:
        flash("Pick who looks after it: someone who can open this client's people.", "error")
        return _back(tenant_id, user_id)
    key = leaving.key_of(user_id)
    with transaction(g.db):
        leaving.say(g.db, tenant_id, user_id, day, note, by)
        kept = item_states.load(g.db, [tenant_id]).get((tenant_id, key))
        if not kept or kept["handed_to"] != holder["id"]:
            handed = {"handed_to": holder["id"], "handed_by": by, "handed_at": now.strftime(findings.ISO)}
            item_states.keep(g.db, tenant_id, key, **item_states.NOBODY | handed)
        audit(g.db, by, "leaving_date_set", tenant_id, f"{who}: {day.isoformat()}, with {holder['username']}")
    flash(f"Last day set to {formatting.day(day)}. {holder['username']} looks after it.", "success")
    return _back(tenant_id, user_id)
