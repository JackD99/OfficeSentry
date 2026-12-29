"""The search page: everything the jump box would find, all of it, for MSP staff.

Its answers are the box's (``jump.answers``): clients, reports, pages and settings, then people and things under the
client they're in (``search.py``). When nothing matches it offers the same "Did you mean" as the box.
"""

from __future__ import annotations

from flask import Blueprint, abort, g, render_template, request

from .. import phone_numbers, typed
from . import jump, search
from .access import needs, visible_tenants

bp = Blueprint("search", __name__)

SHOWN = 8  # results per client before "N more"
PLACES = 10  # reports, pages and settings listed


@bp.get("/search")
@needs("clients.compare")
def index():
    q = request.args.get("q", "").strip()[: search.MAX_LENGTH]
    tenants = visible_tenants(g.db, g.user)
    one = None
    if (wanted := request.args.get("tenant", type=int)) is not None:
        one = next((t for t in tenants if t["id"] == wanted), None)
        if one is None:
            abort(404)
        tenants = [one]
    short = bool(q) and len(q) < search.MIN_LENGTH
    found = jump.answers(g.db, tenants, q, one) if q and not short else jump.Found()
    clients = [r for r in found.rows if r.kind == "client" and one is None]
    places = [r for r in found.rows if r.kind != "client" and (one is None or r.where == one["name"])]
    close = [r for r in found.close if one is None or r.where == one["name"]]
    return render_template(
        "search.html",
        q=q,
        short=short,
        clients=clients,
        places=places,
        # Whichever the box would put first leads: "mfa" is a report before it's part of anyone's name.
        places_first=bool(places) and (not found.things or places[0].score >= found.things[0].score),
        groups=found.groups,
        close=close,
        instead=found.instead if close else "",
        truncated=found.truncated,
        one=one,
        searched=len(tenants),
        shown=search.PER_TENANT if one is not None else SHOWN,
        places_shown=PLACES,
        min_length=search.MIN_LENGTH,
        numbers_hidden=numbers_hidden(q, tenants),
    )


def numbers_hidden(q: str, tenants) -> bool:
    """Whether what was typed could be a phone number while numbers are part-hidden, so none is looked for."""
    return typed.phone_digits(q) is not None and not phone_numbers.in_full(g.db, [t["id"] for t in tenants])
