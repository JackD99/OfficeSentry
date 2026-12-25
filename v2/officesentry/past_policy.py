"""Sign-ins that got in without a Conditional Access policy that's meant for them.

A policy can look right and still not be asked at a sign-in. Microsoft says on each one which policies applied, so the
two can be compared: ``Tally`` goes through a month of successful sign-ins (``events.got_in``) and keeps, for each
person, those where no policy of a kind applied:

* ``MFA``: a password (or another single factor) was enough. Microsoft also writes "single factor" where somebody had
  done MFA a moment ago, so that alone says nothing: a policy that applied was met, and only a sign-in where none
  applied counts.
* ``DEVICE``: the device wasn't managed or compliant.
* ``CODE``: a device code was used.

Whether a policy covered that person at that time is for the check to say (``happened.py``): here nobody's groups or
roles are looked at. Left out because Microsoft never asks these policies about them: signing in to Windows itself, the
apps that set a device up (``SETS_UP``), and sign-ins to another organisation, where that one's policies count.
https://learn.microsoft.com/entra/identity/monitoring-health/concept-sign-in-log-activity-details
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime

from . import coverage, policy_results
from .times import ISO, from_unix

MFA, DEVICE, CODE = "mfa", "device", "code"
PEOPLE = 5000  # kept for one client, the latest first
APPS = 5  # named for one person, the most used first

# A device has to reach these before it can be managed, or they're the sign-in to the computer itself.
SETS_UP = {
    "38aa3b87-a06d-4817-b275-7af988fc3443",  # Windows Sign In
    "29d9ed98-a469-4536-ade2-f981bc1d605e",  # Microsoft Authentication Broker
    "9ba1a5c7-f17a-4de9-a1f1-6178c8d51223",  # Microsoft Intune Company Portal
    "981f26a1-7f43-403b-a875-f8b09b8cd720",  # Azure Multi-Factor Auth Client, for a network policy server
    "1f5530b3-261a-47a9-b357-ded261e17918",  # Azure Multi-Factor Auth Connector, the same
    coverage.DEVICE_REGISTRATION,
    *coverage.BENIGN_EXCLUDED_APPS,
}


def _leaves_out_apps(policy: dict) -> bool:
    """Whether a policy names an app it leaves out. Microsoft then skips it for more than that app (a sign-in that only
    asks who somebody is), without saying which it was, so a sign-in it didn't apply to proves nothing."""
    apps = (policy.get("conditions") or {}).get("applications") or {}
    return bool(apps.get("excludeApplications"))


# The policies that ask for each, at every sign-in of whoever they're meant for.
KINDS = {
    MFA: coverage.requires_mfa_everywhere,
    DEVICE: coverage.requires_device,
    CODE: coverage.blocks_device_code,
}


def asks(policy: dict, what: str) -> bool:
    """Whether a policy is on, asks for ``what`` and would have applied to every sign-in it's meant for."""
    return policy.get("state") == "enabled" and KINDS[what](policy) and not _leaves_out_apps(policy)


@dataclass
class _Person:
    user: str = ""
    user_id: str = ""
    n: int = 0
    last: int = 0
    apps: Counter = field(default_factory=Counter)


class Tally:
    def __init__(self, policies: list[dict]):
        self.asked = {what: {p["_id"] for p in policies if asks(p, what)} for what in KINDS}
        # One of these that applied was met, whatever else it's limited to.
        self.enough = {what: {p["_id"] for p in policies if kind(p)} for what, kind in KINDS.items()}
        self.enough[MFA] |= {p["_id"] for p in policies if coverage.requires_mfa(p)}
        self.people: dict[tuple[str, str], _Person] = {}
        self.known: Counter = Counter()  # sign-ins that could be judged, by what was asked
        self.known_from: dict[str, int] = {}

    def count(self, signins: Iterable) -> None:
        for s in signins:
            if s.app_id.lower() in SETS_UP or not s.here:
                continue
            for what, got_by in (
                (MFA, None if s.mfa is None else not s.mfa),
                (DEVICE, None if s.compliant is None else not (s.compliant or s.managed)),
                (CODE, s.code),
            ):
                if got_by is None or s.policies is None:
                    continue
                self.known[what] += 1
                self.known_from[what] = min(self.known_from.get(what, s.ts), s.ts)
                if got_by and self.asked[what] and not self.enough[what] & s.policies:
                    self._add(what, s)

    def _add(self, what: str, s) -> None:
        p = self.people.setdefault((what, (s.user_id or s.user or "Unknown").lower()), _Person())
        p.n += 1
        p.apps[s.app or "Unknown app"] += 1
        if s.ts >= p.last:
            p.user, p.user_id, p.last = s.user or p.user, s.user_id or p.user_id, s.ts

    def status(self, start: datetime, now: datetime, missing: bool) -> dict:
        return {
            "since": start.strftime(ISO),
            "to": now.strftime(ISO),
            "days": policy_results.DAYS,
            "missing": missing,
            "asked": {what: sorted(ids) for what, ids in self.asked.items()},
            "known": {what: self.known[what] for what in KINDS},
            "knownFrom": {what: from_unix(ts) for what, ts in self.known_from.items()},
        }

    def rows(self) -> list[tuple[str, dict]]:
        latest = sorted(self.people.items(), key=lambda kv: (-kv[1].last, kv[0]))[:PEOPLE]
        return [
            (
                f"{what}|{who}",
                {
                    "what": what,
                    "user": p.user or None,
                    "userId": p.user_id or None,
                    "signIns": p.n,
                    "last": from_unix(p.last),
                    "apps": [a for a, _ in p.apps.most_common(APPS)],
                },
            )
            for (what, who), p in latest
        ]
