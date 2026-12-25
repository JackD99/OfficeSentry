"""One job, one holder: something on Coming up and the finding about the same thing.

A lapsing subscription, a mailbox that's nearly full, an app's last secret and a domain without DMARC enforcement are
each found by a check and listed on Coming up. ``upcoming.Item.finding`` names the finding. Who has it, the day to do
it by, whether it's in hand and until when it's snoozed are kept on both rows (``findings``, ``item_state``), always the
same, so every page reads its own and they agree. Two things keep it so:

* ``follow`` copies what somebody just said of one to the other, in the same transaction.
* ``join`` settles the two where they differ: when a finding opens about something that's been handed on already, and
  once after the update to 2.22, before which each had a record of its own. The worker calls it after every collection
  and whenever it works out a client's stored rows.

**Where they differ**, nobody's name is dropped without a trace:

* Somebody beats nobody. Of two people, whoever was handed it last has it, unless their account has been deleted.
* The other is kept as ``also_handed``: both see it on My work, until it's handed on again. The activity log says so.
* The holder's own day counts. When they have none, it's the other's, since the job was promised by then.
* It's in hand only if that was said while its holder had it.
* It's snoozed only if both were, and wakes when the first of them would have, so joining never hides anything.

Only a finding that's open counts. One somebody accepted as a risk takes its line off Coming up (``upcoming``), and a
review of such a risk is a job of its own. Neither is text and voice codes ending: that's one line for everyone they end
for, while each person's finding can go to somebody else.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime

from . import findings, item_states, upcoming
from .db import audit, transaction

HELD = ("handed_to", "handed_by", "handed_at", "do_by", "in_hand_by", "in_hand_at", "also_handed")
SNOOZED = ("snoozed_until", "snoozed_by", "snoozed_at")
SAID = (*HELD, *SNOOZED)
NOTHING = dict.fromkeys(SAID)


def _said(row) -> dict:
    return {c: row[c] for c in SAID} if row is not None else NOTHING


def settle(rows: list[dict]) -> dict:
    """What a job's rows say together, when they don't say the same. The finding's comes first."""
    out = dict(NOTHING)
    held = sorted(
        (r for r in rows if r["handed_to"] or r["handed_at"]),
        key=lambda r: (r["handed_to"] is not None, r["handed_at"] or ""),
        reverse=True,
    )
    if held:
        won, others = held[0], held[1:]
        out |= {c: won[c] for c in HELD}
        out["do_by"] = won["do_by"] or min((r["do_by"] for r in others if r["do_by"]), default=None)
        if not won["in_hand_at"]:
            same = next((r for r in others if r["in_hand_at"] and r["handed_to"] == won["handed_to"]), won)
            out |= {c: same[c] for c in ("in_hand_by", "in_hand_at")}
        if not won["also_handed"]:
            theirs = (r["handed_to"] for r in others)
            out["also_handed"] = next((who for who in theirs if who and who != won["handed_to"]), None)
    if all(r["snoozed_until"] for r in rows):
        first = min(rows, key=lambda r: r["snoozed_until"])
        out |= {c: first[c] for c in SNOOZED}
    return out


def _open_findings(conn, tenant_id: int) -> dict[str, dict]:
    """The client's findings that are open and not accepted as they are, by ``findings.name_of``."""
    rows = conn.execute(
        f"SELECT * FROM findings WHERE tenant_id = ? AND {findings.IS_OPEN}",
        (tenant_id, datetime.now(UTC).strftime(findings.ISO)),
    )
    return {findings.name_of(r["rule_key"], r["object_id"]): dict(r) for r in rows}


def _by_finding(items: Iterable[upcoming.Item]) -> dict[str, list[upcoming.Item]]:
    out: dict[str, list[upcoming.Item]] = {}
    for item in items:
        if item.finding and item.tenant:
            out.setdefault(item.finding, []).append(item)
    return out


def join(conn, tenant, items: Iterable[upcoming.Item]) -> None:
    """Settle every job of a client whose rows differ. ``items`` is what's coming up there."""
    about = _by_finding(items)
    if about and _differ(conn, tenant["id"], about):
        with transaction(conn, immediate=True):  # read again: somebody may have handed one on in between
            states = item_states.load(conn, [tenant["id"]])
            for finding, mine, rows in _differ(conn, tenant["id"], about):
                said = settle(rows)
                findings.keep(conn, finding["id"], **said)
                for item in mine:
                    item_states.keep_item(conn, states, item, **said)
                if len({r["handed_to"] for r in rows if r["handed_to"]}) > 1:
                    _tell(conn, tenant["id"], finding, said)


def _differ(conn, tenant_id: int, about: dict[str, list]) -> list[tuple[dict, list, list[dict]]]:
    """The jobs whose rows don't say the same: the finding, what's coming up, and what each row says."""
    found, states = _open_findings(conn, tenant_id), item_states.load(conn, [tenant_id])
    out = []
    for name, mine in about.items():
        if name in found:
            rows = [_said(found[name]), *(_said(item_states.of(states, i)) for i in mine)]
            if any(r != rows[0] for r in rows):
                out.append((found[name], mine, rows))
    return out


def _tell(conn, tenant_id: int, finding: dict, said: dict) -> None:
    ids = (said["handed_to"], said["also_handed"])
    names = {r["id"]: r["username"] for r in conn.execute("SELECT id, username FROM users WHERE id IN (?, ?)", ids)}
    audit(
        conn,
        None,
        "job_joined",
        tenant_id,
        f"{finding['rule_key']}:{finding['subject']} is with {names.get(ids[0])}, who was handed it last, and no longer"
        f" with {names.get(ids[1])} as well",
    )


def follow(conn, tenant, ids: Iterable[int] = (), items: Iterable[upcoming.Item] = ()) -> None:
    """Say of the rest of each job what was just said of these findings (``ids``) or of these ``items``. Call it in the
    transaction that said it."""
    names = {i.finding for i in items if i.finding}
    found = _open_findings(conn, tenant["id"])
    names |= {name for name, f in found.items() if f["id"] in set(ids)}
    if not names:
        return
    # A paused client's too, or they would differ once it's resumed.
    listed = upcoming.collect(conn, [{**dict(tenant), "enabled": 1, "archived_at": None}]).items
    about = {name: mine for name, mine in _by_finding(listed).items() if name in names}
    states = item_states.load(conn, [tenant["id"]])
    spoken = {i.key for i in items}
    for name, mine in about.items():
        by = next((i for i in mine if i.key in spoken), None)
        row = item_states.of(states, by) if by else found.get(name)
        said = _said(row)
        if by and name in found:
            findings.keep(conn, found[name]["id"], **said)
        for item in mine:
            if item is not by:
                item_states.keep_item(conn, states, item, **said)
