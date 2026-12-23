"""Changes that alter what clients' people see in their portal: the portal's own settings, and a client joining or
leaving a group that has a choice of its own (``client_portal.for_tenant`` works out who sees what).

``saved`` makes the change, compares what every client with people of its own sees before and after, and takes it
back if anyone would see more until whoever is making it has agreed to exactly that (``web/confirm_change.py``). It
compares the outcome rather than the form, so every way of showing more is caught, whichever setting it came from.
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
from . import confirm_change

LISTED = 8  # titles named before "and N more"
ROLES = "Their role still limits what each person can open. Nothing is emailed to them about this."


@dataclass(frozen=True)
class Gain:
    tenant: str
    people: int
    words: str


class _Ask(Exception):
    """Takes the change back (the transaction rolls back) and carries what to show."""

    def __init__(self, gains: list[Gain], token: str):
        self.gains, self.token = gains, token


def _keys() -> tuple[tuple[str, ...], tuple[str, ...]]:
    return tuple(data_reports.REPORTS), tuple(schemes.SCHEMES)


def _titles(found: portal.Added) -> list[str]:
    return [
        *(portal.PAGE_TITLES[k] for k in found.pages),
        *(DECLARED[k].title for k in found.reports),
        *(schemes.SCHEMES[k].title for k in found.schemes),
    ]


def _words(found: portal.Added) -> str:
    titles = _titles(found)
    shown = ", ".join(titles[:LISTED])
    if len(titles) > LISTED:
        shown += f" and {len(titles) - LISTED} more"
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


def saved(
    change: Callable[[], None], *, title: str, button: str, back: str, about: str = "", always: bool = False, **page
):
    """Make ``change`` (which also audits itself) and return None, or the page to show instead when it would show
    any client's people more and that hasn't been agreed to. ``about`` says what else the change means there, and
    ``always`` asks even when nobody would see more."""
    reports, evidence = _keys()
    people = portal.people(g.db)
    try:
        with transaction(g.db):
            before = {t: portal.for_tenant(g.db, t).choice for t in people}
            change()
            gains = {}
            for tenant_id, was in before.items():
                if found := portal.added(was, portal.for_tenant(g.db, tenant_id).choice, reports, evidence):
                    gains[tenant_id] = found
            if gains or always:
                token = _token(gains)
                if not confirm_change.agreed(token):
                    names = dict(g.db.execute("SELECT id, name FROM tenants").fetchall())
                    shown = [Gain(names[t], people[t], _words(found)) for t, found in gains.items()]
                    raise _Ask(sorted(shown, key=lambda x: x.tenant.lower()), token)
    except _Ask as asked:
        g.pop("portals", None)
        n = len(asked.gains)
        return confirm_change.ask(
            title,
            token=asked.token,
            button=button,
            back=back,
            lead=f"This would show {plural(n, 'client')} more than {'it sees' if n == 1 else 'they see'} now."
            if n
            else "Nobody would see more than they do now.",
            notes=[x for x in (about, ROLES if n else "") if x],
            gains=asked.gains,
            **page,
        )
    g.pop("portals", None)
    return None


def _token(gains: dict[int, portal.Added]) -> str:
    text = json.dumps([(t, asdict(found)) for t, found in sorted(gains.items())], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:32]
