"""What a row's details add for the team, besides the row (``reports/rows.py``) and its story (``web/story.py``): who or
what it's about as their own page puts it, the sign-ins behind its figure, what a Conditional Access policy asks for,
and text for a ticket.

All of it is read from what's stored, never from Microsoft while somebody waits, and for whoever is asking: a page they
can't open isn't summed up, a policy takes the report that lists it, and single sign-ins take Activity history, where
every sign-in is.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import unquote, urlencode

from flask import g, request

from .. import coverage
from ..devices import parse_ts
from ..reports import glance, row_sign_ins, rows, story, ticket_text
from ..reports.data_reports import DataReport, Many
from ..snapshot import TenantSnapshot
from . import things
from .access import can, can_open, is_staff, opens_on, tenant_or_404

log = logging.getLogger(__name__)

MOST_ABOUT = 2  # people and things summed up: a device and whose it is
MOST_PROBLEMS = 3

# A kind of page (``rows.PAGE_KINDS``): how its own route builds it, and its answer.
PAGES: dict[str, tuple[Callable, Callable]] = {
    "person": (things.person, glance.person),
    "device": (things.device, glance.device),
    "mailbox": (things.mailbox, glance.mailbox),
    "group": (things.group, glance.group),
    "site": (things.site, glance.site),
}


@dataclass
class About:
    """Somebody or something the row names, as the top of its own page has it."""

    name: str
    kind: str
    href: str
    glance: glance.Glance
    problems: list  # the first of ``Needs attention``
    more: int  # and how many aren't here


@dataclass
class Policy:
    """What a Conditional Access policy is set to."""

    name: str
    facts: list[tuple[str, object]]


@dataclass
class Extras:
    about: list[About] = field(default_factory=list)
    policy: Policy | None = None
    sign_ins: row_sign_ins.SignIns | None = None
    ticket: str = ""


def add(report: DataReport, row: rows.Details | None, day=None) -> None:
    """Give a row what else there is to say about it, for its details (``_row.html``)."""
    if row is None or not row.tenant_id or not is_staff():
        return
    tenant = tenant_or_404(row.tenant_id)
    past = bool(day and day.on)
    snap = TenantSnapshot(g.db, tenant, as_of=day.as_of if past else None)
    out = row.more = Extras()

    def _ticket(out: Extras, snap: TenantSnapshot, row: rows.Details) -> None:
        out.ticket = ticket_text.row(tenant, report, row, _link(row, day if past else None), out.sign_ins)

    # Their pages are as of today, so on a past day they'd say something the report then didn't.
    for part in (_policy, _sign_ins, *([] if past else [_about]), _ticket):
        try:
            part(out, snap, row)
        except Exception:  # one part's odd data doesn't take the details away
            log.exception("%s of a row of %s for tenant %s failed", part.__name__, row.report, tenant["id"])


def _link(row: rows.Details, day) -> str:
    """The row's own address without the reader's filters, which can hold names."""
    query = {**(day.query if day else {}), rows.ROW: request.args.get(rows.ROW, "")}
    return f"{request.host_url.rstrip('/')}{request.path}?{urlencode(query)}"


def _named(row: rows.Details) -> list[rows.Page]:
    """The pages of who and what the row is about, the one it leads with first."""
    return [p for p in row.pages if p.kind in PAGES and can_open(p.href)]


def _about(out: Extras, snap: TenantSnapshot, row: rows.Details) -> None:
    for page in _named(row)[:MOST_ABOUT]:
        build, answer = PAGES[page.kind]
        found = build(snap.tenant["id"], unquote(page.href.split("?")[0].rsplit("/", 1)[-1]))
        if found is None:
            continue
        first = found.attention[:MOST_PROBLEMS]
        out.about.append(
            About(found.name, page.kind, page.href, answer(found), first, len(found.attention) - len(first))
        )


def _policy(out: Extras, snap: TenantSnapshot, row: rows.Details) -> None:
    said = dict(zip(row.section.columns, row.cells, strict=False))
    name = str(said.get("Policy") or "")
    if row.reads not in coverage.POLICY_REPORTS or not name or not opens_on(snap.tenant["id"])(story.POLICIES[0]):
        return
    wanted = row_sign_ins.policy_id(snap, name)
    if not wanted:
        return
    policy = next((p for p in snap.objects(story.SOURCE, "ca_policy") or [] if p["_id"] == wanted), None)
    directory = coverage.directory(snap) if policy else None
    if directory is None:
        return
    is_ = coverage.describe(policy, directory, snap.capabilities)
    until = parse_ts(snap.as_of) or datetime.now(UTC)
    past = story.policies(snap, [wanted], until, story.logged(snap, opens_on(snap.tenant["id"]), until))
    facts = [
        ("In place", story.in_place(past[wanted], until)),
        ("Applies to", Many(is_.include, is_.include_summary)),
        ("Except", Many(is_.exclude, is_.exclude_summary)),
        ("Apps", is_.apps),
        ("Conditions", is_.conditions),
        ("Requires", is_.grant),
    ]
    shown = {*said, *({"In place"} if story.COLUMN in said else ())}
    if facts := [(label, value) for label, value in facts if value and label not in shown]:
        out.policy = Policy(name, facts)


def _sign_ins(out: Extras, snap: TenantSnapshot, row: rows.Details) -> None:
    if can("reports.activity", snap.tenant["id"]):
        out.sign_ins = row_sign_ins.behind(snap, row.reads, row.table, row.section.columns, row.cells)
