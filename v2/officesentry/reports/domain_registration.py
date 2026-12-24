"""Domain names: when each of a client's names runs out, who it's registered with, and whether its name servers moved.

Reads ``collectors/domain_registration.py``, only while an admin has lookups switched on. What a date means is worked
out in ``domain_names.renewal``, which *Coming up* uses too, so both say the same about a name.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime

from .. import domain_lookups
from .. import domain_names as names
from ..snapshot import TenantSnapshot
from ..text import plural
from .data_reports import DataReport, Rows, Section, Tile
from .registry import report

KEY = "domain-names"
TITLE = "Domain names"
TABLE = "Every domain name"
STATE = "Renewal"
OFF = "Domain lookups are switched off for this client."
FLAGS = ("high", "medium", None)
MOVED = "Its name servers changed. They decide where mail and visitors go, so check the change was meant."


@report(
    KEY,
    TITLE,
    "When each of the client's domain names runs out, who it's registered with, and whether its name servers changed, "
    "from the public registries.",
    (names.COLLECTOR,),
    group="tenant",
    order=14,
    keywords="domain renewal renewals expiry expires expiring registrar registration nameserver nameservers dns whois "
    "rdap lapse lapsed",
    uses=("quarterly",),
    shown=domain_lookups.shown,
    comes_from="domain lookups",
)
def build(snap: TenantSnapshot, now: datetime, out: DataReport) -> None:
    if not domain_lookups.shown(snap.conn, snap.tenant):  # wherever it's built from: a design, a rollup, a saved view
        out.unavailable = OFF
        return
    rows = snap.objects(names.COLLECTOR, names.KIND)
    if rows is None:
        out.unavailable = "The registries haven't been asked yet. They're asked every night with everything else."
        return
    if not rows:
        out.unavailable = "This client has no domain names of its own, only the one Microsoft gave it."
        return
    today = now.date()
    found = [(row, _with_a_move(names.renewal(row, today), row, today)) for row in rows]
    found.sort(key=lambda f: (FLAGS.index(f[1].flag), f[1].due is None, f[1].due or today, f[0]["_id"]))
    table = Section(
        TABLE,
        [
            "Domain",
            STATE,
            "Runs out",
            "Days left",
            "Registered with",
            "Name servers",
            "Name servers changed",
            "What to do",
            "Name servers before",
            "First registered",
            "Used here as",
            "Last answer",
        ],
        intro="What needs someone first, then the soonest to run out.",
        filter_columns=(STATE, "Registered with"),
        optional=("Name servers before", "First registered", "Used here as", "Last answer"),
        drifts=("What to do",),  # it says when the last answer was; the columns beside it hold what matters
    )
    for row, r in found:
        looked_up = r.state != names.NO_LOOKUP
        table.add(
            [
                row["_id"],
                r.state,
                r.due.isoformat() if r.due else "",
                r.days if r.due else "",
                row["registrar"] or ("Not given" if looked_up and row["checkedAt"] else ""),
                row["nameServers"],
                row["nameServersChanged"] or "",
                r.detail,
                row["nameServersBefore"],
                row["registered"] or "",
                row["names"],
                (row["checkedAt"] or "")[:10],
            ],
            r.flag,
            key=row["_id"],
        )
    out.sections = [table]
    out.facts = {row["_id"]: {"state": r.state, "due": r.due, "changed": row["nameServersChanged"]} for row, r in found}
    _tiles(out, [r for _, r in found])
    out.footnote = (
        "From each registry's public lookup, about once a week, and every day once a name has 30 days left. Dates are "
        "the registry's own. Where it gives none, none is worked out. A name can be set to renew by itself, which "
        "registries don't say. Name servers are compared with the lookup before."
    )


def _with_a_move(r: names.Renewal, row: dict, today: date) -> names.Renewal:
    """The renewal, with what to check first when the name's servers changed in the last 30 days."""
    changed = names.parse_day(row["nameServersChanged"])
    if changed is None or (today - changed).days > 30:
        return r
    rest = r.detail.removeprefix(names.NOTHING_TO_DO).strip()
    return replace(r, flag=r.flag or "medium", detail=f"{MOVED} {rest}".strip())


def _tiles(out: DataReport, found: list[names.Renewal]) -> None:
    states = [r.state for r in found]
    urgent = sum(s in names.PROBLEMS for s in states)
    ending = [r for r in found if r.state == names.ENDS]
    undated = sum(s in names.UNDATED for s in states)
    soon = any(r.days <= names.SOON for r in ending)
    out.tiles = [
        Tile("Domain names", len(found), "Registered names this client uses", None, Rows(TABLE)),
        Tile(
            "Need someone now",
            urgent,
            "Ran out, on hold, or maybe not paid for",
            "bad" if urgent else "ok",
            Rows(TABLE, {STATE: list(names.PROBLEMS)}),
        ),
        Tile(
            "Run out in 90 days",
            len(ending),
            f"{plural(sum(r.days <= names.SOON for r in ending), 'name')} in the next 30" if ending else "None",
            ("bad" if soon else "warn") if ending else "ok",
            Rows(TABLE, {STATE: names.ENDS}),
        ),
        Tile(
            "No date",
            undated,
            "The registry doesn't say, or couldn't be asked",
            "warn" if undated else None,
            Rows(TABLE, {STATE: list(names.UNDATED)}),
        ),
    ]
