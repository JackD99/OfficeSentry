"""What each client needs set up in the MSP's own tools, after Microsoft's side is done (``tenant_health``): its company
in the ticket and documentation tools, its agreed seats, and whether its domain names are looked up.

Only the tools this MSP has switched on. ``for_clients`` reads what's stored for any number of clients at once and asks
no tool anything. An item somebody marked *Not needed for this client* (``client_settings``) is set aside until it's
wanted again or done anyway. ``to_stop`` lists the same tools for a client that's leaving.

Nothing here knows who is asking. An item names the page that sets it up, and ``web/client_tools.py`` leaves out what
that person can't open: a company's name is only for people who can. An agreed number never leaves the seats pages, so
this only says what one was agreed for.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime

from . import client_settings, domain_lookups, seat_records, seats
from .db import audit, transaction
from .desks import DESKS
from .documentation import settings as documentation
from .text import plural, verb
from .ticketing import Desk

DONE, TODO, LOOK, SKIPPED = "done", "todo", "look", "skipped"
DOCUMENTATION, SEATS, LOOKUPS = "documentation", "seats", "domain_lookups"


@dataclass(frozen=True)
class Item:
    """One tool for one client."""

    key: str
    title: str
    state: str  # DONE, TODO, LOOK (set up, and something needs a person) or SKIPPED (not needed for this client)
    says: str  # for somebody who can open its page
    page: str  # the endpoint that sets it up
    in_short: str = ""  # for somebody who can't: no names or numbers. Empty when it's not theirs to know about
    of_client: bool = True  # the page is the client's own, rather than one with every client on it
    anchor: str = ""
    may_skip: bool = True

    @property
    def left(self) -> bool:
        return self.state in (TODO, LOOK)


@dataclass(frozen=True)
class Stop:
    """What becomes of one tool when work for a client stops."""

    title: str
    says: str
    page: str
    in_short: str = ""
    of_client: bool = True
    anchor: str = ""


def _desk(conn, desk: Desk) -> Callable | None:
    s = desk.settings(conn)
    if not desk.ready(s):
        return None
    matches = desk.mappings(conn)
    title, page = f"{desk.name} {desk.company}", f"{desk.key}.settings"

    def item(tenant) -> Item:
        match = matches.get(tenant["id"])
        where = {"page": page, "of_client": False, "anchor": f"client-{tenant['id']}"}
        if match is None:
            own = s.get(f"{desk.key}.unmapped") == "own"
            what = "its tickets go in your own company" if own else "it gets no tickets"
            says = f"Not matched to {desk.a_company}, so {what}."
            return Item(desk.key, title, TODO, says, in_short=says, **where)
        name, look = match["company_name"], ""
        if not match["listed"]:
            look = f"{name} isn't active in {desk.name} any more, so its tickets wait."
        elif match["name_now"] != name:
            look = (
                f"{name} is called {match['name_now']} in {desk.name} now. Its tickets wait until you say it's right."
            )
        elif desk.unlike(tenant, match):
            look = f"Matched to {name}, which has another name. Check that it's the right one."
        if look:
            short = f"Its match in {desk.name} needs a look."
            return Item(desk.key, title, LOOK, look, in_short=short, **where)
        return Item(desk.key, title, DONE, f"Matched to {name}.", **where)

    return item


def _documentation(conn) -> Callable | None:
    s = documentation.load(conn)
    if not documentation.connected(s) or not s["documentation.type_id"]:
        return None
    rows, tool = documentation.clients(conn), documentation.label(s)

    def item(tenant) -> Item:
        row, title = rows.get(tenant["id"]), f"{tool} record"
        if row is None:
            says = f"Not matched to a company in {tool}, so it has no record there."
            page = {"page": "documentation.settings", "of_client": False, "anchor": "clients"}
            return Item(DOCUMENTATION, title, TODO, says, in_short=says, **page)
        page, name = {"page": "documentation.client"}, row["company_name"]
        if not row["on_at"]:
            says = f"Matched to {name}, and its record isn't switched on."
            return Item(DOCUMENTATION, title, TODO, says, in_short="Its record isn't switched on.", **page)
        if row["stopped"]:
            says = f"Its record in {name} has stopped being updated until you decide what to do."
            return Item(DOCUMENTATION, title, LOOK, says, in_short="Its record needs a look.", **page)
        return Item(DOCUMENTATION, title, DONE, f"Kept in {name}.", **page)

    return item


def _agreed(found: list[seat_records.Agreement], now: datetime) -> str:
    """What a number is agreed for this month: "people and computers", or nothing."""
    month = seats.month_of(now)
    agreed = [(line, seat_records.in_force(found, line, month)) for line in seats.LINES]
    said = [seats.TITLES[line].lower() for line, a in agreed if a and a.agreed is not None]
    return seats.listed(said) if said else ""


def _seats(conn, tenant_ids: list[int], now: datetime) -> Callable | None:
    # There's nothing to switch on: an MSP that has agreed a number with anybody bills this way.
    if conn.execute("SELECT 1 FROM seat_agreements WHERE agreed IS NOT NULL LIMIT 1").fetchone() is None:
        return None
    agreements = seat_records.agreements(conn, tenant_ids)

    def item(tenant) -> Item:
        what, page = _agreed(agreements[tenant["id"]], now), {"page": "seats.client", "anchor": "agreed"}
        if what:
            return Item(SEATS, "Agreed seats", DONE, f"Agreed for {what}.", **page)
        says = "No number agreed, so Seats to bill has nothing to compare its count with."
        return Item(SEATS, "Agreed seats", TODO, says, **page)

    return item


def _lookups(conn) -> Callable | None:
    if not domain_lookups.enabled(conn):
        return None
    left_out = client_settings.every(conn, (client_settings.LOOKUP_KEY,))

    def item(tenant) -> Item:
        out = tenant["id"] in left_out
        says = (
            "Left out, so nobody is told when its domain names run out." if out else "Its domain names are looked up."
        )
        page = {"page": "client_overrides.page", "anchor": "domain-lookups"}
        return Item(LOOKUPS, "Domain lookups", SKIPPED if out else DONE, says, may_skip=False, **page)

    return item


def for_clients(conn, tenants, now: datetime | None = None) -> dict[int, list[Item]]:
    """Each client's items by its ID, in the order they're shown. None for a tool that isn't switched on."""
    now, ids = now or datetime.now(UTC), [t["id"] for t in tenants]
    makers = [*(_desk(conn, d) for d in DESKS), _documentation(conn), _seats(conn, ids, now), _lookups(conn)]
    makers = [m for m in makers if m]
    skipped = client_settings.every(conn, client_settings.NOT_NEEDED_KEYS) if makers else {}
    out = {}
    for t in tenants:
        mine = skipped.get(t["id"], {})
        out[t["id"]] = [_set_aside(item(t), mine) for item in makers]
    return out


def _set_aside(item: Item, skipped: dict[str, str]) -> Item:
    """The item as not needed, if somebody said so and it hasn't been set up anyway."""
    if item.state != TODO or client_settings.not_needed_key(item.key) not in skipped:
        return item
    says = "Not needed for this client."
    in_short = says if item.in_short else ""  # still nothing for somebody it's kept from
    return Item(item.key, item.title, SKIPPED, says, item.page, in_short, item.of_client, item.anchor)


def set_needed(conn, tenant, item: Item, needed: bool, by: str) -> bool:
    """Set an item aside for a client, or want it again. Returns whether anything changed."""
    key = client_settings.not_needed_key(item.key)
    if needed == (key not in client_settings.own(conn, tenant["id"], (key,))):
        return False
    with transaction(conn, immediate=True):
        if needed:
            client_settings.clear(conn, tenant["id"], key)
        else:
            client_settings.save(conn, tenant["id"], key, "1", by)
        audit(conn, by, "client_setup_needed" if needed else "client_setup_not_needed", tenant["id"], item.title)
    return True


def to_stop(conn, tenant, now: datetime | None = None) -> list[Stop]:
    """What a leaving client still has in each tool, also in one that's switched off since: a match and its tickets
    are there all the same."""
    tid, out = tenant["id"], []
    for desk in DESKS:
        match = desk.mappings(conn).get(tid)
        open_tickets = conn.execute(
            f"SELECT COUNT(*) FROM {desk.key}_tickets WHERE tenant_id = ? AND ticket_id IS NOT NULL"
            " AND resolved_at IS NULL AND old_account = 0",
            (tid,),
        ).fetchone()[0]
        if match is None and not open_tickets:
            continue
        begins = f"Matched to {match['company_name']}. " if match else ""
        after = "No more are made once the client is deleted here."
        if open_tickets:
            many = plural(open_tickets, "ticket")
            them = verb(open_tickets, "it", "them")
            after += f" {many} may still be open in {desk.name}, and Office Sentry won't close {them}."
        page = {"page": f"{desk.key}.settings", "of_client": False, "anchor": f"client-{tid}"}
        out.append(Stop(f"Tickets in {desk.name}", begins + after, in_short=after, **page))
    row = documentation.client(conn, tid)
    if row is not None and row["record_id"]:
        tool = documentation.label(documentation.load(conn)) or "your documentation tool"
        after = "It's marked as no longer updated when you delete the client here, or emptied if you tick that below."
        says = f"In {row['company_name']}. {after}"
        out.append(Stop(f"Record in {tool}", says, "documentation.client", in_short=after))
    if what := _agreed(seat_records.agreements(conn, [tid])[tid], now or datetime.now(UTC)):
        says = (
            f"Agreed for {what}. Take it off your bills. Its recorded months are deleted too, so download any you need."
        )
        out.append(Stop("Seats to bill", says, "seats.client", anchor="recorded"))
    return out
