"""What a change does to the settings in force for each client, when it's made to a client group: its settings, who is
in it, which group comes first, or deleting it. It goes by the outcome, client by client, so every way of changing a
client's settings through a group is seen. ``portal_changes.saved`` asks about it before anything is kept."""

from __future__ import annotations

from dataclasses import dataclass

from flask import g

from .. import client_settings, domain_lookups, licences, retention
from ..db import audit
from ..documentation import settings as documentation
from ..text import plural
from . import client_overrides
from .access import can
from .current import app_config

LISTED = 5  # clients named before "and N more"


class Refused(Exception):
    """The change isn't theirs to make. Carries why, in words."""


@dataclass(frozen=True)
class Before:
    given: dict[int, dict[str, str]]
    kept: retention.Plan


@dataclass(frozen=True)
class Moved:
    """One setting going from one value to another for some clients."""

    title: str
    was: str
    now: str
    clients: str


def look() -> Before:
    """What every client's groups and own values say now."""
    given = client_settings.given_every(g.db, client_settings.GROUP_KEYS)
    return Before(given, retention.plan(g.db, app_config()))


class Reach:
    """What changed since ``before``. Make it in the transaction that made the change."""

    def __init__(self, before: Before):
        self.old = before.kept
        now = look()
        self.new = now.kept
        own_margin = {t["id"] for t in g.db.execute("SELECT * FROM tenants") if licences.own_margin(t) is not None}
        # (client, setting): (value before, value now), None where it follows the setting for all clients.
        self.values: dict[tuple[int, str], tuple[str | None, str | None]] = {}
        for t in sorted(before.given.keys() | now.given.keys()):
            was, is_ = before.given.get(t, {}), now.given.get(t, {})
            for key in sorted(was.keys() | is_.keys()):
                if was.get(key) != is_.get(key) and not (key == client_settings.MARGIN_KEY and t in own_margin):
                    self.values[t, key] = (was.get(key), is_.get(key))
        everyone = {key: client_overrides.everyone_words(key) for _, key in self.values}

        def words(key: str, raw: str | None) -> str:
            return everyone[key] if raw is None else client_overrides.raw_words(key, raw)

        self.words = {at: (words(at[1], a), words(at[1], b)) for at, (a, b) in self.values.items()}
        # A group that says the same as the setting for all clients changes nothing.
        self.words = {at: said for at, said in self.words.items() if said[0] != said[1]}

    def __bool__(self) -> bool:
        return bool(self.words)

    def clients(self, key: str = "") -> list[int]:
        return list(dict.fromkeys(t for t, k in self.words if key in ("", k)))

    @property
    def shortens(self) -> bool:
        return any(retention.shortened(self.old.policy(t), self.new.policy(t)) for t in self._kept_differently())

    def _kept_differently(self) -> list[int]:
        return list(dict.fromkeys(t for t, k in self.words if k in client_settings.RETENTION_KEYS))

    def fingerprint(self) -> list:
        """Names exactly this change, for the token that agrees to it."""
        return [[*at, *self.values[at], *said] for at, said in sorted(self.words.items())]

    def rows(self) -> list[Moved]:
        """For the page that asks: each change once, with the clients it's for."""
        names = dict(g.db.execute("SELECT id, name FROM tenants ORDER BY name COLLATE NOCASE").fetchall())
        found: dict[tuple[str, str, str], list[str]] = {}
        for t in names:
            for (tenant_id, key), said in self.words.items():
                if tenant_id == t:
                    found.setdefault((client_overrides.title_of(key), *said), []).append(names[t])
        return [
            Moved(*what, ", ".join(who[:LISTED]) + (f" and {len(who) - LISTED} more" if len(who) > LISTED else ""))
            for what, who in found.items()
        ]

    def losses(self) -> list[retention.Loss]:
        """What the next clean-up would delete because of it. Not in the transaction: it can take a while."""
        return retention.losses_among(g.db, app_config(), self.old, self.new, self._kept_differently())

    def check(self) -> None:
        """Whoever makes it could make it for each of the clients: they may change settings, manage that client and, for
        what counts as a seat, its billing. And they could open whatever it starts to send."""
        if not self:
            return
        if not can("settings.manage"):
            n = plural(len(self.clients()), "client")
            raise Refused(f"This would change the settings of {n}, so ask someone who can change settings.")
        if not all(can("clients.manage", t) for t in self.clients()):
            raise Refused("This would change the settings of a client you can't manage, so ask someone who can.")
        if not all(can("billing.manage", t) for t, k in self.words if k in client_settings.SEAT_KEYS):
            raise Refused("This would change what counts as a seat, so ask someone who can agree seats.")
        key = client_settings.PARTS_KEY
        everyone = documentation.load(g.db)
        for t in self.clients(key):
            was, now = (
                set(documentation.chosen_parts(everyone if raw is None else {key: raw})) for raw in self.values[t, key]
            )
            row = documentation.client(g.db, t)
            if row and row["on_at"] and not client_overrides.opens_parts(t, now - was):
                raise Refused(
                    "Your account can't open everything that would be sent to your documentation tool, so ask someone "
                    "who can."
                )

    def settle(self) -> None:
        """What goes with a changed setting, as when it's changed for one client."""
        for t in self.clients(client_settings.LOOKUP_KEY):
            domain_lookups.stop(g.db, t)
        for t in self.clients(client_settings.PARTS_KEY):
            client_overrides.look_again(t)
        for t in self._kept_differently():
            if less := retention.shortened(self.old.policy(t), self.new.policy(t)):
                name = g.db.execute("SELECT name FROM tenants WHERE id = ?", (t,)).fetchone()["name"]
                audit(g.db, g.user["username"], "retention_shortened", t, f"{name}, {'; '.join(less)}")
