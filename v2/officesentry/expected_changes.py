"""\"We expected this", said about a change on Admin activity that's worth a second look.

It says who confirmed a change, when and why. It's written in Office Sentry alone: nothing at the client changes, and
nothing is sent to Microsoft. The change stays on the report, in a table of its own and among all the changes, and
alerts, findings and What changed still have it: only the list and count of changes to review leave it out.

Clients read the reports, reviews, emails and API this is in, and one copy of each serves everybody. So those say the
MSP confirmed it (``confirmer``), never who: only a change's details, which staff alone see, and the activity log do.

What's confirmed is Microsoft's events, by their IDs, not a kind of change or whoever made it. So the next one like it
is there to review, and so is the same change once another event worth a look turns up in it. Rows are only ever added:
taking it back adds one. They're kept for as long as the client's audit log.
"""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from hashlib import blake2s

from . import adminactivity
from .adminactivity import Action
from .devices import parse_ts
from .snapshot import TenantSnapshot
from .store import EVERYONE, Whose
from .times import ISO

MAX_NOTE = 500


@dataclass(frozen=True)
class Word:
    """What somebody said about a change."""

    expected: bool  # False: they took it back
    note: str
    by: str
    same_person: bool  # they made the change themselves, as far as can be told
    at: str
    happened_at: str  # when the change was made
    events: frozenset[str]
    change: dict

    @property
    def who(self) -> str:
        return f"{self.by}, who made the change" if self.same_person else self.by


@dataclass
class Words:
    """Everything said about one client's changes, oldest first."""

    all: list[Word] = field(default_factory=list)

    def __post_init__(self):
        self.last = {event: word for word in self.all for event in word.events}

    def on(self, action: Action) -> Word | None:
        """The word that confirms an action, or None when it's still to review: the last thing said has to be that it
        was expected, for every event in it that's worth a look."""
        said = [self.last.get(e.get("_id")) for e in action.flagged]
        if not said or not all(w and w.expected for w in said):
            return None
        return max(said, key=lambda w: w.at)

    def about(self, action: Action) -> list[Word]:
        """Everything said about an action, newest first."""
        ids = {e.get("_id") for e in action.flagged}
        return [w for w in reversed(self.all) if ids & w.events]

    def before(self, action: Action) -> Word | None:
        """The last time the same thing, done by the same person or app to the same target, was confirmed."""
        same, ids = _sort(action), {e.get("_id") for e in action.flagged}
        return next(
            (
                w
                for w in reversed(self.all)
                if w.expected and w.change.get("sort") == same and not ids & w.events and self._stands(w)
            ),
            None,
        )

    def _stands(self, word: Word) -> bool:
        return all(self.last[e].expected for e in word.events)


def words(conn, tenant_id: int, until: str | None = None) -> Words:
    """What's been said about a client's changes, by ``until`` (a time as it's stored) for a report of a past day."""
    rows = conn.execute(
        "SELECT * FROM expected_changes WHERE tenant_id = ? AND said_at <= ? ORDER BY id", (tenant_id, until or "~")
    )
    return Words(
        [
            Word(
                bool(r["expected"]),
                r["note"],
                r["said_by"],
                bool(r["same_person"]),
                r["said_at"],
                r["happened_at"],
                frozenset(json.loads(r["events"])),
                json.loads(r["change"]),
            )
            for r in rows
        ]
    )


def confirmer(conn) -> str:
    """Who confirmed a change, in anything a client can read: the MSP's name, or "your IT provider" without one."""
    from .reports import branding  # reports reads this module

    # Only the name: a report that says it is kept (``kept_rows.SETTINGS``), and nothing else of the brand is in it.
    row = conn.execute("SELECT value FROM settings WHERE key = 'brand_name'").fetchone()
    return branding.Brand(name=(row["value"] if row else "") or "").sender


def stamp(conn, tenant_id: int) -> list:
    """Changes whenever something is said about the client's changes, or goes, and with the name they're told."""
    row = conn.execute(
        "SELECT COUNT(*), MAX(id), (SELECT value FROM settings WHERE key = 'brand_name') FROM expected_changes"
        " WHERE tenant_id = ?",
        (tenant_id,),
    ).fetchone()
    return list(row)


def key_of(action: Action) -> str:
    """A code for what's confirmed: the events in it worth a look, so it's another once there are more. "" when it has
    none, or Microsoft gave one no ID."""
    ids = [e.get("_id") for e in action.flagged]
    if not ids or not all(ids):
        return ""
    return blake2s("\x1f".join(sorted(ids)).encode(), digest_size=16).hexdigest()


def _sort(action: Action) -> list:
    """What was done, by whom and to what, by Microsoft's IDs where it gave them."""
    e = action.lead
    whose = e.get("actor_id") or e.get("actor") or ""
    return [e.get("kind"), whose, [i or n for i, n in zip(e.get("target_ids") or [], e["targets"], strict=False)]]


def actions(snap: TenantSnapshot, now: datetime) -> list[Action] | None:
    """What was done at the client in the year up to the snapshot, of the kinds that can be worth a second look, newest
    first. None when the audit log was never read."""
    end = parse_ts(snap.as_of) or now
    held = snap.objects("admin_activity", "admin_event")
    year = end - timedelta(days=adminactivity.HISTORY_DAYS), end
    history = adminactivity.from_history(snap.conn, snap.tenant["id"], *year, adminactivity.REVIEWED)
    if held is None and history is None:
        return None
    events = adminactivity.with_snapshot(history, held) if history else held
    adminactivity.mark_own(events, snap.own_app_ids)
    return adminactivity.actions(events)


def find(conn, tenant, key: str) -> Action | None:
    """The change worth a second look with this key, as the data stands now, or None when there's no such change."""
    found = actions(TenantSnapshot(conn, tenant), datetime.now(UTC)) or []
    return next((a for a in found if key and key_of(a) == key), None)


def _is(user, action: Action) -> bool:
    """Whether the change was made by this person of ours. Only a yes can be told: somebody can have another account
    at the client."""
    e = action.lead
    if e.get("actor_type") != "user":
        return False
    names = {str(user[c]).lower() for c in ("username", "entra_upn", "alert_email") if user[c]}
    return (e.get("actor") or "").lower() in names or bool(e.get("actor_id") and e["actor_id"] == user["entra_oid"])


def say(conn, tenant_id: int, action: Action, user, *, expected: bool, note: str = "") -> None:
    """Keep what ``user`` said about a change."""
    severity, why = action.review
    change = {
        "activity": action.activity,
        "by": action.actor,
        "target": action.targets,
        "detail": action.detail,
        "severity": severity,
        "why": why,
        "sort": _sort(action),
    }
    conn.execute(
        "INSERT INTO expected_changes (tenant_id, happened_at, events, change, expected, note, said_by, same_person,"
        " said_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            tenant_id,
            (parse_ts(action.latest) or datetime.now(UTC)).strftime(ISO),
            json.dumps([e["_id"] for e in action.flagged]),
            json.dumps(change),
            int(expected),
            note.strip()[:MAX_NOTE],
            user["username"],
            int(_is(user, action)),
            datetime.now(UTC).strftime(ISO),
        ),
    )


def prune(conn, before: Iterable[tuple[datetime | None, Whose]] = ((None, EVERYONE),)) -> int:
    """Delete what was said about changes from before each time, for the clients it's for (None: kept forever)."""
    gone = 0
    for cutoff, whose in before:
        if cutoff is not None:
            gone += conn.execute(
                f"DELETE FROM expected_changes WHERE happened_at < ? AND {whose.sql}",
                (cutoff.strftime(ISO), *whose.args),
            ).rowcount
    return gone
