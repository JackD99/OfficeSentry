"""What a client still has to approve beside Office Sentry's main app: its audit log (``auditlog/``) and Defender for
Endpoint (``defender_app.py``), which are apps of their own because Microsoft refuses a whole app in a tenant that has
never had one of the services it asks for.

To the client it's one errand. Whichever link they open, Microsoft brings them back to a page that leads on to the next
app they haven't approved (``after``), and our own pages offer the first one that's left (``left``). Nothing here is
believed: each app's own sign-in says whether it was approved.
"""

from __future__ import annotations

from dataclasses import dataclass

from flask import g

from .. import clouds, defender_app
from ..auditlog import addon
from . import audit_addon, public_demo
from . import defender_app as defender_pages

MAIN, AUDIT, DEFENDER = "main", audit_addon.PURPOSE, defender_pages.PURPOSE
ORDER = (MAIN, AUDIT, DEFENDER)


@dataclass(frozen=True)
class Approval:
    kind: str
    app: str  # its name on Microsoft's page
    link: str
    reads: str  # what it reads, to go on from "reads"
    words: tuple[str, ...]  # the same as a list, in the client's words
    never: tuple[str, ...]
    returned: bool  # somebody came back saying they approved it, and it isn't confirmed yet


def left(t) -> list[Approval]:
    """The apps this client hasn't approved, in the order it's asked. Not the audit log's when somebody here switched
    that off for the client, nor Defender's unless a licence of theirs includes it."""
    if public_demo.active(g.db) or t["archived_at"]:
        return []
    cloud, found = clouds.of(t), []
    row = addon.row_for(g.db, t["id"])
    if addon.enabled(g.db) and not addon.left_off(row) and not (row and row["consented_at"]):
        link = audit_addon.client_link(t, addon.ready_connection(g.db, cloud.key))
        if link and not clouds.missing(cloud, addon.COLLECTOR):
            found.append(
                Approval(
                    AUDIT,
                    addon.app_name(g.db, cloud.key),
                    link,
                    "your Microsoft 365 audit log",
                    addon.CLIENT_WORDS,
                    addon.NEVER_READS,
                    bool(row and row["approved_at"]),
                )
            )
    row = defender_app.row_for(g.db, t["id"])
    if cloud.defender and not (row and row["consented_at"]) and defender_app.has_licence(g.db, t["id"]):
        if link := defender_pages.client_link(t, defender_app.ready_connection(g.db, cloud.key)):
            found.append(
                Approval(
                    DEFENDER,
                    defender_app.NAME,
                    link,
                    "what Microsoft Defender for Endpoint knows about the software on your devices",
                    defender_app.CLIENT_WORDS,
                    defender_app.NEVER_READS,
                    bool(row and row["approved_at"]),
                )
            )
    return found


def after(t, kind: str) -> list[Approval]:
    """What's left once the client's administrator came back from approving ``kind``: only what comes later, so nobody
    is sent round in a circle by an approval that hasn't been confirmed yet."""
    later = ORDER[ORDER.index(kind) + 1 :]
    return [a for a in left(t) if a.kind in later and not a.returned]


def mark_sent(t, user: str) -> int:
    """Note that the client was sent the link for everything it has left. Returns how many apps that was."""
    waiting = left(t)
    for a in waiting:
        if a.kind == AUDIT:
            addon.mark_sent(g.db, [t["id"]], user)
        else:
            defender_app.mark_sent(g.db, t, user)
    return len(waiting)
