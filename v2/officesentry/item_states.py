"""What the team does with a line that isn't a finding (``item_state``, migrations 0049 and 0099): who holds it, the day
to do it by, a snooze, and whether it's in hand. Today, Coming up and My work all read it here, so they never disagree.
Findings keep theirs on their own row (``findings.py``).

A row's key is the line's: ``collection``, ``access``, ``reply:<id>``, or for something coming up
``due:<kind>:<ref>`` (``upcoming.Item.key``), which stays the same when the item's title or date moves. Rows from before
2.18 are for a line of Today, by the item's title or for every item of the kind due that week. They still count until
the item gets a row of its own.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, date, datetime, timedelta

from . import leaving, upcoming
from .devices import parse_ts

DUE = "due"
WEEK = (upcoming.NOW, upcoming.DAYS_7)  # what Today lists of Coming up
# A subscription's date this much later than when it was handed on is its next renewal, which nobody has dealt with yet.
NEXT_TIME = timedelta(days=14)
COLUMNS = frozenset(
    ["handed_to", "handed_by", "handed_at", "snoozed_until", "snoozed_by", "snoozed_at"]
    + ["do_by", "in_hand_by", "in_hand_at", "item_due"]
)
NOBODY = {
    "handed_to": None,
    "handed_by": None,
    "handed_at": None,
    "do_by": None,
    "in_hand_by": None,
    "in_hand_at": None,
}

States = dict[tuple[int, str], dict]


def load(conn, tenant_ids: Iterable[int]) -> States:
    """Every row on these clients, by (tenant, key)."""
    ids = tuple(tenant_ids)
    if not ids:
        return {}
    rows = conn.execute(f"SELECT * FROM item_state WHERE tenant_id IN ({','.join('?' * len(ids))})", ids).fetchall()
    return {(r["tenant_id"], r["item_key"]): dict(r) for r in rows}


def of(states: States, item: upcoming.Item) -> dict | None:
    """The row about something coming up: its own, else one from before 2.18."""
    if item.tenant is None:
        return None
    line = f"{DUE}:{item.type}"
    keys = [item.key, f"{line}:{item.title}", *([line] if item.window in WEEK else [])]
    for key in keys:
        row = states.get((item.tenant["id"], key))
        if row is not None and not _past(row, item):
            return _since_they_left(row, item)
    return None


def _since_they_left(row: dict, item: upcoming.Item) -> dict:
    """The row without what was said before somebody's last day was over. "It's in hand" on Monday is no answer to an
    account that's still open on Saturday, so a snooze or that doesn't last beyond it. Who has it does."""
    if item.type != upcoming.LEAVER or item.due is None:
        return row
    over = leaving.over_at(item.due)
    if over > datetime.now(UTC):
        return row
    row = dict(row)
    for at, *more in (("in_hand_at", "in_hand_by"), ("snoozed_at", "snoozed_by", "snoozed_until")):
        said = parse_ts(row[at])
        if said is not None and said < over:
            row |= dict.fromkeys((at, *more))
    return row


def _past(row: dict, item: upcoming.Item) -> bool:
    """Whether the row was about an earlier renewal of a subscription that renews every month or year."""
    if item.type not in (upcoming.SUBSCRIPTION, upcoming.TRIAL) or item.now or not row["item_due"] or not item.due:
        return False
    return item.due > date.fromisoformat(row["item_due"]) + NEXT_TIME


def is_held(row: dict | None) -> bool:
    """Whether it was handed to someone, also when their account has been deleted since."""
    return row is not None and bool(row["handed_to"] or row["handed_at"])


def keep(conn, tenant_id: int, key: str, **values) -> None:
    """Set some of the row's columns, making the row if there isn't one."""
    if unknown := values.keys() - COLUMNS:
        raise ValueError(f"not columns of item_state: {sorted(unknown)}")
    names = list(values)
    conn.execute(
        f"INSERT INTO item_state (tenant_id, item_key, {', '.join(names)}) VALUES (?, ?, {', '.join('?' * len(names))})"
        f" ON CONFLICT (tenant_id, item_key) DO UPDATE SET {', '.join(f'{n} = excluded.{n}' for n in names)}",
        (tenant_id, key, *values.values()),
    )


def keep_item(conn, states: States, item: upcoming.Item, **values) -> None:
    """``keep`` for something coming up, on a row of its own that starts from what was said of it before."""
    before = of(states, item) or {}
    kept = {c: before[c] for c in COLUMNS if before.get(c) is not None}
    fresh = dict.fromkeys(COLUMNS) | kept | {"item_due": item.due.isoformat() if item.due else None} | values
    keep(conn, item.tenant["id"], item.key, **fresh)
