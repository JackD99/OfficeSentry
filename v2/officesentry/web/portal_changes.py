"""Changes that alter what clients' people see in their portal: the portal's own settings, and a client joining or
leaving a group that has a choice of its own (``client_portal.for_tenant`` works out who sees what).

``saved`` makes the change, compares what every client with people of its own sees before and after, and takes it
back if that differs for anyone until whoever is making it has agreed to exactly that (``web/confirm_change.py``). It
compares the outcome rather than the form, so every way of showing more is caught, whichever setting it came from.
What a role still keeps back is asked of the access checks, as each account (``portal_people.py``).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass

from flask import g

from .. import client_portal as portal
from ..db import transaction
from ..reports import data_reports, schemes
from ..reports.registry import DECLARED
from ..text import plural
from . import confirm_change, portal_people

LISTED = 8  # titles named before "and N more"
ROLES = "Their role still limits what each person can open. Nothing is emailed to them about this."


@dataclass(frozen=True)
class Effect:
    """What a change does to one client's people, in words."""

    tenant: str
    people: int
    shows: str
    hides: str
    kept_back: str  # newly in the portal, but their role or account keeps it from every one of them


class _Ask(Exception):
    """Takes the change back (the transaction rolls back) and carries what to show."""

    def __init__(self, effects: list[Effect], gains: int, token: str):
        self.effects, self.gains, self.token = effects, gains, token


def _keys() -> tuple[tuple[str, ...], tuple[str, ...]]:
    return tuple(data_reports.REPORTS), tuple(schemes.SCHEMES)


def _titles(found: portal.Added) -> list[str]:
    return [
        *(portal.PAGE_TITLES[k] for k in found.pages),
        *(DECLARED[k].title for k in found.reports),
        *(schemes.SCHEMES[k].title for k in found.schemes),
    ]


def _some(titles: list[str]) -> str:
    shown = ", ".join(titles[:LISTED])
    return shown + (f" and {len(titles) - LISTED} more" if len(titles) > LISTED else "")


def _words(found: portal.Added) -> str:
    shown = _some(_titles(found))
    if found.later:
        shown += (". Also " if shown else "") + "anything added in later releases"
    return shown


def difference(before: portal.Choice, after: portal.Choice) -> str:
    """What changed between two choices, for the activity log: "shows MFA; hides Findings"."""
    reports, evidence = _keys()
    shows = portal.added(before, after, reports, evidence)
    hides = portal.added(after, before, reports, evidence)
    parts = [f"{verb} {_words(found)}" for verb, found in (("shows", shows), ("no longer shows", hides)) if found]
    return "; ".join(parts) or "the same pages and reports"


def _items(found: portal.Added) -> list[portal_people.Item]:
    return [
        *(("page", k) for k in found.pages),
        *(("report", k) for k in found.reports),
        *(("scheme", k) for k in found.schemes),
    ]


def saved(
    change: Callable[[], None],
    *,
    title: str,
    button: str,
    back: str,
    less: tuple[str, str] | None = None,
    about: str = "",
    always: bool = False,
    **page,
):
    """Make ``change`` (which also audits itself) and return None, or the page to show instead when it would change
    what any client's people see and that hasn't been agreed to. ``about`` says what else the change means there,
    ``less`` is the title and button when nobody would see more than now, and ``always`` asks even when nobody would
    see anything different."""
    reports, evidence = _keys()
    people = portal.people(g.db)
    try:
        with transaction(g.db):
            before = {t: portal.for_tenant(g.db, t).choice for t in people}
            change()
            gains, losses = {}, {}
            for tenant_id, was in before.items():
                now = portal.for_tenant(g.db, tenant_id).choice
                if found := portal.added(was, now, reports, evidence):
                    gains[tenant_id] = found
                if gone := portal.added(now, was, reports, evidence):
                    losses[tenant_id] = gone
            if gains or losses or always:
                token = _token(gains, losses)
                if not confirm_change.agreed(token):
                    names = dict(g.db.execute("SELECT id, name FROM tenants").fetchall())
                    effects = [
                        Effect(
                            names[t],
                            people[t],
                            _words(gains[t]) if t in gains else "",
                            _words(losses[t]) if t in losses else "",
                            _some([portal_people.title(i) for i in portal_people.nobody_opens(t, _items(gains[t]))])
                            if t in gains
                            else "",
                        )
                        for t in gains.keys() | losses.keys()
                    ]
                    raise _Ask(sorted(effects, key=lambda x: x.tenant.lower()), len(gains), token)
    except _Ask as asked:
        g.pop("portals", None)
        n = asked.gains
        if not n and less:
            title, button = less
        return confirm_change.ask(
            title,
            token=asked.token,
            button=button,
            back=back,
            lead=f"This would show {plural(n, 'client')} more than {'it sees' if n == 1 else 'they see'} now."
            if n
            else "Nobody would see more than they do now.",
            notes=[x for x in (about, ROLES if n else "") if x],
            effects=asked.effects,
            **page,
        )
    g.pop("portals", None)
    return None


def _token(*found: dict[int, portal.Added]) -> str:
    text = json.dumps([[(t, asdict(x)) for t, x in sorted(d.items())] for d in found], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:32]
