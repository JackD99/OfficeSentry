"""Who counts when a page says how many people have MFA: one answer for the check, the MFA report, the monthly review,
the trends and the API.

It's the client's own people: enabled accounts in its directory that aren't guests. Guests set MFA up in their own
organisation, and a blocked account can't sign in.

Microsoft's registration report can be up to 36 hours behind the directory, so it can still list somebody who has been
deleted. Such a row belongs to nobody in the directory. It isn't counted, but one without MFA is said in words beside
the figure (``Count.aside``), because the row alone doesn't tell a deleted account from one the directory read missed.

The figures are stored with the registration run (``METRICS``). They're worked out again when the directory is read
after it (``restate``), and once for every earlier run after updating from a version that counted every row
(mfa_recount.py).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import timedelta

from . import store
from .authmethods import mfa_set_up
from .devices import parse_ts
from .text import plural, verb

METRICS = ("mfa.users_checked", "mfa.registered", "mfa.not_registered", "mfa.registered_pct")
# Read further apart than this, the directory can't say whether an account it doesn't have was deleted or is new.
TOGETHER = timedelta(days=1)


def counted(user: dict) -> bool:
    """Whether a directory account is one of the people MFA is counted for."""
    return bool(user.get("accountEnabled")) and not is_guest(user)


def is_guest(row: dict) -> bool:
    return str(row.get("userType") or "Member").lower() == "guest"


@dataclass
class Count:
    ready: list[str] = field(default_factory=list)  # ids of the people who can do MFA
    without: list[str] = field(default_factory=list)  # and of those who can't
    unread: list[str] = field(default_factory=list)  # people with no registration row: not known
    unmatched: list[str] = field(default_factory=list)  # rows without MFA that belong to nobody in the directory

    @property
    def checked(self) -> int:
        return len(self.ready) + len(self.without)

    @property
    def metrics(self) -> dict[str, float]:
        out = {
            "mfa.users_checked": self.checked,
            "mfa.registered": len(self.ready),
            "mfa.not_registered": len(self.without),
        }
        if self.checked:
            out["mfa.registered_pct"] = round(100 * len(self.ready) / self.checked, 1)
        return out

    @property
    def aside(self) -> str:
        """What to say beside the figure about rows that belong to nobody in the directory, "" when there are none."""
        n = len(self.unmatched)
        if not n:
            return ""
        return (
            f"{plural(n, 'more account')} without MFA {verb(n, 'is', 'are')} in Microsoft's MFA list but not in the "
            f"directory, so {verb(n, 'it', 'they')} can't be counted"
        )


def count(users: Iterable[dict] | None, registration: Iterable[dict]) -> Count:
    """``users`` is None when the directory hasn't been read: then the registration rows say who is a member."""
    rows = {r["_id"]: r for r in registration}
    if users is None:
        has = {uid: mfa_set_up(r) for uid, r in rows.items() if not is_guest(r)}
        return tally(has, dict.fromkeys(has, True))
    unmatched = {uid for uid, r in rows.items() if not is_guest(r) and not mfa_set_up(r)}
    people = {u["_id"]: counted(u) for u in users}
    return tally({uid: mfa_set_up(r) for uid, r in rows.items()}, people, unmatched)


def tally(has: dict[str, bool | None], people: dict[str, bool], maybe_unmatched: Iterable[str] = ()) -> Count:
    """``has`` says who can do MFA, by id, and ``people`` which directory accounts are counted."""
    out = Count(unmatched=sorted(uid for uid in maybe_unmatched if uid not in people))
    for uid, is_counted in people.items():
        if is_counted:
            known = has.get(uid)
            (out.unread if known is None else out.ready if known else out.without).append(uid)
    return out


def of(snap) -> Count | None:
    """The count for a snapshot, None when registration hasn't been read."""
    rows = snap.objects("mfa_registration", "mfa_registration")
    return None if rows is None else count(snap.objects("users", "user"), rows)


def directory_settles_it(snap) -> bool:
    """Whether an account that isn't in the directory is really gone: the directory was read whole, and not long before
    the registration. Otherwise it may be a new account."""
    users, registration = snap.runs.get("users"), snap.runs.get("mfa_registration")
    if users is None or registration is None or users["truncated"]:
        return False
    read, listed = parse_ts(users["finished_at"]), parse_ts(registration["finished_at"])
    return bool(read and listed and listed - read <= TOGETHER)


# -- The stored figures --------------------------------------------------------------------------------


def record(conn, run_id: int, tenant_id: int, found: Count) -> None:
    """Put ``found`` in place of a registration run's figures. They keep their time, so a trend keeps its days."""
    marks = ",".join("?" * len(METRICS))
    kept = conn.execute(
        f"SELECT MAX(captured_at) AS at FROM metrics WHERE run_id = ? AND key IN ({marks})", (run_id, *METRICS)
    ).fetchone()["at"]
    if kept is None:
        return
    conn.execute(f"DELETE FROM metrics WHERE run_id = ? AND key IN ({marks})", (run_id, *METRICS))
    conn.executemany(
        "INSERT INTO metrics (run_id, tenant_id, key, value, captured_at) VALUES (?, ?, ?, ?, ?)",
        [(run_id, tenant_id, key, float(value), kept) for key, value in found.metrics.items()],
    )


def restate(conn, tenant_id: int) -> None:
    """Work out the newest registration run's figures from the directory as it was last read."""
    registration = store.latest_run(conn, tenant_id, "mfa_registration")
    users = store.latest_run(conn, tenant_id, "users")
    if registration is None or users is None:
        return
    found = count(
        store.run_objects(conn, users["id"], "user"),
        store.run_objects(conn, registration["id"], "mfa_registration"),
    )
    record(conn, registration["id"], tenant_id, found)
