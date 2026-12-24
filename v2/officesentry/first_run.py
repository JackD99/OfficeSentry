"""The Get started checklist an admin sees until the first collection has finished.

Four steps from a fresh install to the first useful report: the app connection, the first client, its
consent and its first collection. Each is read from stored state only (never Graph), so the list ticks
itself off as Office Sentry sees each step done, and ``pending`` returns nothing once the first client's first
collection has finished, which is when the home pages have real figures to show instead.

The card is drawn by ``templates/_get_started.html``; ``web/home.get_started`` turns each step's ``target``
into a link.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .times import ISO


@dataclass
class Step:
    key: str
    title: str
    done: bool
    text: str  # what to do, or, once done, what happened
    action: str = ""  # the button on the current step
    target: str = ""  # where it goes: "connections", "new_tenant" or "tenant:<id>"
    href: str = ""  # filled in by the web layer


def steps(conn) -> list[Step]:
    """Every step, in order, with whether it's done."""
    connected = conn.execute(
        "SELECT 1 FROM app_connections WHERE client_id IS NOT NULL AND kind = 'main' LIMIT 1"
    ).fetchone()
    first = conn.execute("SELECT id, name FROM tenants WHERE archived_at IS NULL ORDER BY id LIMIT 1").fetchone()
    consented = conn.execute(
        "SELECT id, name FROM tenants WHERE consented_at IS NOT NULL AND archived_at IS NULL"
        " ORDER BY consented_at, id LIMIT 1"
    ).fetchone()
    collected = conn.execute(
        "SELECT 1 FROM runs INDEXED BY idx_runs_status WHERE status IN ('succeeded', 'partial') LIMIT 1"
    ).fetchone()
    still = _still_collecting(conn) if collected else None
    tenant = consented or first
    return [
        Step(
            "connection",
            "Connect Office Sentry to Microsoft 365",
            bool(connected),
            "The read-only app is ready."
            if connected
            else "Sign in to Microsoft once, as an admin of your own (the MSP's) tenant. Office Sentry creates its"
            " read-only app with a certificate and keeps nothing from the sign-in.",
            "Set up the app connection",
            "connections",
        ),
        Step(
            "tenant",
            "Add your first client",
            first is not None,
            f"{first['name']} is added."
            if first
            else "Any client you look after. To see your first reports quickly, start with your own tenant.",
            "Add a client",
            "new_tenant",
        ),
        Step(
            "consent",
            "The client grants consent",
            consented is not None,
            f"{consented['name']} approved read-only access."
            if consented
            else "Its Global Administrator approves read-only access once: you, if you're one there, or someone at the"
            " client from a link you send. For mailbox reports, the app also needs the Global Reader role.",
            f"Open {first['name']}" if first else "Open the client",
            f"tenant:{first['id']}" if first else "",
        ),
        Step(
            "collection",
            "The first collection runs",
            bool(collected) and still is None,
            "Done. The client's reports, findings and month-end review are filled in."
            if collected and still is None
            else f"Collecting now: {still[0]} of {still[1]} data sources done. It usually takes a few minutes, then"
            " this list goes away and your first reports are ready."
            if still
            else "It starts by itself a minute or two after consent and takes a few minutes. Then the client's"
            " reports, findings, licence figures and month-end review fill in, and this list goes away.",
            "See how it's going",
            f"tenant:{tenant['id']}" if tenant else "",
        ),
    ]


def _still_collecting(conn) -> tuple[int, int] | None:
    """(finished, all) of the very first client's first collection while it runs, else None: its first results come
    in seconds and the last minutes later, and until then the home pages would show part of the picture. A source
    that has been tried once counts as finished: its retry, or a Refresh, doesn't bring the checklist back.

    Only ever on a new install: once a second client has data, or a day after the first collection began, a
    collection under way is an ordinary one."""
    tenants = conn.execute(
        "SELECT DISTINCT tenant_id FROM runs INDEXED BY idx_runs_status"
        " WHERE status IN ('succeeded', 'partial') LIMIT 2"
    ).fetchall()
    if len(tenants) != 1:
        return None
    row = conn.execute(
        "SELECT MIN(created_at) AS began, COUNT(DISTINCT collector) AS every,"
        " COUNT(DISTINCT CASE WHEN status NOT IN ('queued', 'running') THEN collector END) AS tried"
        " FROM runs WHERE tenant_id = ?",
        (tenants[0]["tenant_id"],),
    ).fetchone()
    a_day_ago = (datetime.now(UTC) - timedelta(days=1)).strftime(ISO)
    if row["tried"] == row["every"] or row["began"] < a_day_ago:
        return None
    return row["tried"], row["every"]


def pending(conn) -> list[Step] | None:
    """The steps while something is still to do, or None once the first collection has finished."""
    found = steps(conn)
    return None if found[-1].done else found


def alone(conn) -> bool:
    """Whether the checklist is all there is to show: the first collection is still running, or nothing has been
    found and nothing has failed. The home pages then leave out figures that would all be zero."""
    if _still_collecting(conn):
        return True
    return not conn.execute(
        "SELECT EXISTS (SELECT 1 FROM findings) OR EXISTS (SELECT 1 FROM runs WHERE status = 'failed')"
    ).fetchone()[0]


def current(found: list[Step]) -> Step | None:
    """The first step not done."""
    return next((s for s in found if not s.done), None)
