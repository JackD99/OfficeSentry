"""Reading Azure one part and one subscription at a time, and keeping count of what couldn't be read.

A client can have several subscriptions and give Office Sentry its role on only some, and a service nobody has used
answers with an error of its own. So every part of a collection says how it went (``azure_facts.part_state``), and the
reports say "Not known" where a part wasn't read, never nought."""

from __future__ import annotations

import re
from datetime import UTC

from .. import arm, azure
from .. import azure_facts as facts
from ..devices import parse_ts
from ..text import plural
from .base import RunContext


def text(value) -> str:
    return value.strip() if isinstance(value, str) else ""


def when(value) -> str:
    """A time as the rest of the snapshots keep one: to the second, and "" for Azure's year 1, which means never."""
    found = parse_ts(re.sub(r"\.\d+", "", text(value)))
    return found.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if found else ""


def number(value) -> float | None:
    return value if isinstance(value, int | float) and not isinstance(value, bool) else None


def props(item: dict) -> dict:
    found = item.get("properties")
    return found if isinstance(found, dict) else {}


def inside(item: dict, *path: str) -> dict:
    """What's at ``a.b.c`` in an answer, or {} when any of it is missing or isn't an object."""
    for name in path:
        item = item.get(name) if isinstance(item, dict) else None
    return item if isinstance(item, dict) else {}


class Reading:
    """One collection of one client's Azure."""

    def __init__(self, ctx: RunContext):
        self.ctx = ctx
        self.names: dict[str, str] = {}  # subscription ID -> its name
        self._read: dict[str, int] = {}
        self._unused: dict[str, int] = {}
        self._missing: dict[str, dict[str, str]] = {}  # part -> {subscription's name: why}
        self.cut: list[str] = []
        self.others = 0

    def subscriptions(self) -> list[str]:
        """The client's subscriptions, stored as ``azure_subscription``, by ID. None at all fails the run, which keeps
        the last good one, and the client's Azure page says why."""
        ctx = self.ctx
        if not azure.active(ctx.conn, ctx.tenant):  # switched off since this was queued
            raise azure.AzureProblem("Azure isn't switched on for this client, so nothing was read.")
        try:
            seen = azure.subscriptions(ctx.arm, azure.own_directory(ctx.conn, ctx.tenant))
        except azure.AzureProblem as exc:
            azure.note(ctx.conn, ctx.tenant["id"], str(exc))
            raise
        except arm.ArmError as exc:
            if exc.status not in (0, 429) and exc.status < 500:  # an outage passes; the run is tried again by itself
                azure.note(ctx.conn, ctx.tenant["id"], azure.why(exc))
            raise
        azure.note(ctx.conn, ctx.tenant["id"], None, len(seen.ours))
        self.others = seen.others
        rows = []
        for s in seen.ours:
            sid = s["subscriptionId"].lower()
            self.names[sid] = text(s.get("displayName")) or sid
            managers = s.get("managedByTenants")
            rows.append(
                (
                    sid,
                    {
                        "name": self.names[sid],
                        "state": text(s.get("state")),
                        "offer": text(inside(s, "subscriptionPolicies").get("quotaId")),
                        "managedBy": sorted(
                            {text(m.get("tenantId")).lower() for m in managers if isinstance(m, dict)} - {""}
                        )
                        if isinstance(managers, list)
                        else [],
                    },
                )
            )
        ctx.objects("azure_subscription", rows)
        return list(self.names)

    def items(self, part: str, sub: str, path: str, params: dict | None = None, *, max_pages: int = 100) -> list[dict]:
        """A list from Azure for one subscription, or [] with the reason noted when it couldn't be read."""
        try:
            found = self.ctx.arm.get_all(path, params, max_pages=max_pages)
        except arm.ArmNotRegistered:
            self._unused[part] = self._unused.get(part, 0) + 1
            return []
        except arm.ArmError as exc:
            self.failed(part, sub, exc)
            return []
        if found.truncated:
            self.truncated(part)
        self.count(part)
        return found.items

    def count(self, part: str) -> None:
        self._read[part] = self._read.get(part, 0) + 1

    def unread(self, sub: str, *parts: str) -> bool:
        """Whether any of ``parts`` couldn't be read in this subscription."""
        return any(self.names[sub] in self._missing.get(part, {}) for part in parts)

    def nothing(self, part: str, of: str) -> None:
        """There was nothing to ask ``part`` about, since ``of`` was read and has none."""
        if of not in self._missing:
            self._unused[part] = self._unused.get(part, 0) + 1

    def failed(self, part: str, sub: str, exc: arm.ArmError) -> None:
        if exc.status == 401:
            raise exc  # signing in stopped working part way through: nothing after this would be right
        why = facts.REFUSED if isinstance(exc, arm.ArmAccessDenied) else facts.FAILED
        self._missing.setdefault(part, {})[self.names[sub]] = why
        self.ctx.log(f"Couldn't read {part} in {self.names[sub]}: {exc}", "warning")

    def truncated(self, part: str) -> None:
        self.ctx.truncated = True
        if part not in self.cut:
            self.cut.append(part)
            self.ctx.warn(f"There was more than Office Sentry reads at once of {part}; the rest was left out")

    def states(self) -> dict[str, dict]:
        out = {}
        for part in {*self._read, *self._unused, *self._missing}:
            missing = self._missing.get(part, {})
            if missing and self._read.get(part):
                state = facts.PARTLY
            elif missing:
                state = facts.REFUSED if facts.REFUSED in missing.values() else facts.FAILED
            else:
                state = facts.READ if self._read.get(part) else facts.UNUSED
            out[part] = {"state": state, "missing": sorted(missing)}
        return out

    def finish(self, **more) -> None:
        """Store how it went, as the run's one ``azure_status``, and warn about what's missing."""
        states = self.states()
        for part, found in sorted(states.items()):
            if found["missing"]:
                self.ctx.warn(f"Couldn't read {part} in {plural(len(found['missing']), 'subscription')}")
        self.ctx.objects(
            "azure_status", [("status", {"parts": states, "cut": self.cut, "others": self.others, **more})]
        )
