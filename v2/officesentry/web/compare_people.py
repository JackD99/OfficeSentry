"""Two people side by side, or one person on two days (``reports/compare_people.py``). Staff only, from a person's
page. The address holds both people, or the person and the day, so it can be saved or sent to a colleague."""

from __future__ import annotations

from datetime import timedelta

from flask import Blueprint, abort, g, render_template, request

from ..reports import compare_people
from ..reports.compare_people import SCOPE
from . import as_of
from .access import needs, opens_on, tenant_or_404

bp = Blueprint("compare_people", __name__)


@bp.get("/tenants/<int:tenant_id>/users/<user_id>/compare")
@needs("reports.people", kind="staff")
def compare(tenant_id: int, user_id: str):
    t = tenant_or_404(tenant_id)
    opens = opens_on(t["id"])
    other = request.args.get("with", "")
    # Everyone in the list is this client's: an account of another client's isn't found, as on a person's page.
    if other and other != user_id:
        found = compare_people.two_people(g.db, t, user_id, other, opens)
        if found is None:
            abort(404)
        return render_template("compare_people.html", tenant=t, user_id=user_id, other=other, c=found, scope=SCOPE)
    picked = compare_people.choices(g.db, t, user_id, opens)
    if picked is None:
        abort(404)
    user, people = picked
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    name = user.get("displayName") or user.get("userPrincipalName") or user_id
    problem = ""
    if day.on:
        found = compare_people.one_person(g.db, t, user_id, day.on, day.as_of, opens)
        if found is not None:
            return render_template(
                "compare_people.html", tenant=t, user_id=user_id, other="", c=found, note=day.note, scope=SCOPE
            )
        problem = f"{name} wasn't in the list of accounts on {day.label}. Pick a later day."
    elif request.args.get("on"):
        problem = "Pick a day before today."
    last = day.today - timedelta(days=1)
    return render_template(
        "compare_people_pick.html",
        tenant=t,
        user_id=user_id,
        name=name,
        people=people,
        day=day,
        last=last,
        start=day.on or max(day.today - timedelta(days=7), day.earliest or last),
        problem=problem,
    )
