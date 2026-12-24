"""What each Conditional Access policy did at each sign-in, as Microsoft's sign-in log says it.

Every sign-in lists every policy the tenant has, with how it came out: met, not met, or not for this sign-in. A
report-only policy says how it would have come out. ``read`` keeps only the ones that applied, one letter each
(``LETTERS``), and ``events.py`` stores them in the few bytes it already had for the sign-in's overall result: a
client's sign-ins share a few hundred combinations, so each is stored once.

``Tally`` counts them for the Conditional Access in practice report. What a letter means depends on how the sign-in
ended (``effect``): Microsoft calls a policy "failed" both when it shut somebody out and when it only asked them for
MFA, and a report-only policy matters where somebody got in, not where another policy or a wrong password had
already stopped them.
"""

from __future__ import annotations

from bisect import bisect_right
from collections import Counter
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime

from . import signins
from .times import from_unix
from .values import as_text

DAYS = 30  # how far back the report looks, and how long Microsoft keeps the log
PEOPLE_PER_POLICY = 500  # people listed for one policy, those stopped most first; the counts are of everyone
PEOPLE_LISTED = 5000  # and for one client
NAME_LENGTH = 256

MET, REFUSED, WOULD_MEET, WOULD_REFUSE, WOULD_ASK, UNTOLD = "s", "f", "S", "F", "I", "?"
# Microsoft's result: how it's stored. A policy that didn't apply (notApplied, notEnabled, reportOnlyNotApplied and
# the like) isn't stored. A result this version doesn't know is kept as UNTOLD, so the report can say so.
LETTERS = {
    "success": MET,
    "failure": REFUSED,
    "reportOnlySuccess": WOULD_MEET,
    "reportOnlyFailure": WOULD_REFUSE,
    "reportOnlyInterrupted": WOULD_ASK,
}
DID_NOT_APPLY = {
    "notApplied",
    "notEnabled",
    "reportOnlyNotApplied",
    "notAppliedAllAppsExclusion",
    "reportOnlyNotAppliedAllAppsExclusion",
}

# (policy id, name, letter)
Result = tuple[str, str, str]


def read(signin: dict) -> list[Result] | None:
    """The policies that applied to a sign-in, or None when Microsoft didn't say (without permission to read
    policies it leaves the field out)."""
    listed = signin.get("appliedConditionalAccessPolicies")
    if not isinstance(listed, list):
        return None
    out = {}
    for p in listed:
        if not isinstance(p, dict) or not (policy := " ".join(as_text(p.get("id")).split())):
            continue
        result = as_text(p.get("result"))
        if result not in DID_NOT_APPLY:
            name = " ".join(as_text(p.get("displayName")).split())[:NAME_LENGTH]
            out[policy] = (policy, name, LETTERS.get(result, UNTOLD))
    return [out[k] for k in sorted(out)]


# What a policy did, or would have done, at one sign-in.
EFFECTS = ("met", "asked", "stopped", "wouldMeet", "wouldAsk", "wouldStop", "failedAnyway", "untold")
LISTED = ("stopped", "wouldStop", "wouldAsk")  # the ones whose people are listed
TRIED_OUT = {"wouldMeet", "wouldAsk", "wouldStop", "failedAnyway"}  # what a report-only policy would have done


def effect(letter: str, outcome: str) -> str | None:
    """One of ``EFFECTS``, from how a policy came out and how the sign-in ended (``signins.outcome``)."""
    if letter == MET:
        return "met"
    if letter == REFUSED:
        return "stopped" if outcome == "failure" else "asked"
    if letter == UNTOLD:
        return "untold"
    if outcome == "success":
        return {WOULD_MEET: "wouldMeet", WOULD_REFUSE: "wouldStop", WOULD_ASK: "wouldAsk"}[letter]
    # A prompt on the way (an MFA request) is followed by the sign-in it was for, which is the one that counts.
    return "failedAnyway" if outcome == "failure" and letter == WOULD_REFUSE else None


@dataclass
class Month:
    """One month's stored sign-ins, as ``events.policy_months`` reads them. Text is numbered in ``names``, and a
    row's last number is a key of ``results`` when Microsoft said which policies applied."""

    names: dict[int, str]
    results: dict[int, tuple[Result, ...]]
    # (time, person, person's id, app, operating system, country, error code, results), newest first
    rows: Iterator[tuple[int, int, int, int, int, int, int, int]]


@dataclass
class _Policy:
    name: str = ""
    signins: Counter = field(default_factory=Counter)  # effect: sign-ins
    people: dict[str, Counter] = field(default_factory=dict)  # listed effect: {person: sign-ins}
    applied: set[str] = field(default_factory=set)  # everyone it applied to while it was on
    last: int = 0


@dataclass
class _Person:
    user: str = ""
    user_id: str = ""
    last: int = 0
    apps: Counter = field(default_factory=Counter)
    systems: Counter = field(default_factory=Counter)
    countries: Counter = field(default_factory=Counter)
    codes: Counter = field(default_factory=Counter)


class Tally:
    """Counts what each policy did, from the stored sign-ins, without holding them.

    ``changed`` maps a policy's id to when it was last changed: what a report-only policy would have done is only
    counted since then, because sign-ins before it were judged by the policy's old settings.
    """

    def __init__(self, changed: dict[str, int]):
        self.changed = changed
        self.cuts = sorted(set(changed.values()))
        self.total = 0
        self.known = 0
        self.known_from: int | None = None
        self.policies: dict[str, _Policy] = {}
        self.chosen: dict[str, set[str]] = {}
        self.details: dict[tuple[str, str], _Person] = {}

    @staticmethod
    def _who(names: dict[int, str], user: int, user_id: int) -> str:
        return names.get(user_id) or (names.get(user) or "Unknown").lower()

    def _effects(self, month: Month, results: int, outcome: str, stretch: int) -> list[tuple[str, str]]:
        """What each policy did at a sign-in with these results, in this stretch between two changes."""
        out = []
        for policy, _, letter in month.results[results]:
            what = effect(letter, outcome)
            if what is None or (what in TRIED_OUT and stretch < self._from_stretch(policy)):
                continue
            out.append((policy, what))
        return out

    def _from_stretch(self, policy: str) -> int:
        at = self.changed.get(policy)
        return 0 if at is None else bisect_right(self.cuts, at)

    def count(self, months: Iterable[Month]) -> None:
        """Count every sign-in, and choose whose are listed."""
        for month in months:
            seen: Counter = Counter()  # sign-ins alike in every way that matters here
            last: dict[tuple, int] = {}
            for ts, user, user_id, _, _, _, code, results in month.rows:
                self.total += 1
                if results not in month.results:
                    continue
                self.known += 1
                self.known_from = ts if self.known_from is None else min(self.known_from, ts)
                stretch = bisect_right(self.cuts, ts) if self.cuts else 0
                how = (results, code, stretch)
                seen[(how, user, user_id)] += 1
                last.setdefault(how, ts)
            self._add(month, seen, last)
        self._choose()

    def _add(self, month: Month, seen: Counter, last: dict[tuple, int]) -> None:
        effects = {}
        for how, ts in last.items():
            results, code, stretch = how
            effects[how] = self._effects(month, results, signins.outcome(code), stretch)
            for policy, name, _ in month.results[results]:
                p = self.policies.setdefault(policy, _Policy())
                if ts >= p.last:
                    p.last, p.name = ts, name or p.name
        for (how, user, user_id), n in seen.items():
            who = self._who(month.names, user, user_id)
            for policy, what in effects[how]:
                p = self.policies[policy]
                p.signins[what] += n
                if what in ("met", "asked", "stopped"):
                    p.applied.add(who)
                if what in LISTED:
                    p.people.setdefault(what, Counter())[who] += n

    def _choose(self) -> None:
        """The people to list: those stopped first, then those who'd only be asked for more, most sign-ins first."""
        ranked = []
        for policy, p in self.policies.items():
            for who in set().union(*p.people.values()):
                stops = p.people.get("stopped", {}).get(who, 0) + p.people.get("wouldStop", {}).get(who, 0)
                ranked.append((-stops, -p.people.get("wouldAsk", {}).get(who, 0), policy, who))
        ranked.sort()
        listed = 0
        for _, _, policy, who in ranked:
            if listed >= PEOPLE_LISTED:
                break
            chosen = self.chosen.setdefault(policy, set())
            if len(chosen) < PEOPLE_PER_POLICY:
                chosen.add(who)
                listed += 1

    def describe(self, months: Iterable[Month]) -> None:
        """Read the sign-ins again for what the listed people were using: only theirs are held."""
        if not self.chosen:
            return
        for month in months:
            effects: dict[tuple, list[str]] = {}
            for ts, user, user_id, app, system, country, code, results in month.rows:
                if results not in month.results:
                    continue
                how = (results, code, bisect_right(self.cuts, ts) if self.cuts else 0)
                policies = effects.get(how)
                if policies is None:
                    found = self._effects(month, results, signins.outcome(code), how[2])
                    policies = effects[how] = [p for p, what in found if what in LISTED and p in self.chosen]
                if not policies:
                    continue
                who = self._who(month.names, user, user_id)
                for policy in policies:
                    if who not in self.chosen[policy]:
                        continue
                    d = self.details.setdefault((policy, who), _Person())
                    if ts >= d.last:
                        d.last = ts
                        d.user = month.names.get(user) or d.user
                        d.user_id = month.names.get(user_id) or d.user_id
                    d.apps[month.names.get(app) or "Unknown app"] += 1
                    d.systems[month.names.get(system) or "Unknown"] += 1
                    d.countries[month.names.get(country) or "Unknown"] += 1
                    d.codes[code] += 1

    # -- Stored rows --------------------------------------------------------------------------------

    def policy_rows(self, start: datetime) -> list[tuple[str, dict]]:
        first = int(start.timestamp())
        rows = []
        for policy, p in self.policies.items():
            row = {"policy": policy, "name": p.name, "last": from_unix(p.last)}
            row |= {what: p.signins.get(what, 0) for what in EFFECTS}
            row["people"] = {"applied": len(p.applied)} | {what: len(p.people.get(what, ())) for what in LISTED}
            row["listed"] = len(self.chosen.get(policy, ()))
            row["triedFrom"] = from_unix(max(first, self.changed.get(policy, first)))
            rows.append((policy, row))
        return rows

    def person_rows(self) -> list[tuple[str, dict]]:
        rows = []
        for (policy, who), d in sorted(self.details.items()):
            people = self.policies[policy].people
            rows.append(
                (
                    f"{policy}|{who}",
                    {
                        "policy": policy,
                        "user": d.user or None,
                        "userId": d.user_id or None,
                        **{what: people.get(what, {}).get(who, 0) for what in LISTED},
                        "apps": [a for a, _ in d.apps.most_common(5)],
                        "systems": [s for s, _ in d.systems.most_common(5)],
                        "countries": [c for c, _ in d.countries.most_common(5)],
                        "code": d.codes.most_common(1)[0][0],
                        "last": from_unix(d.last),
                    },
                )
            )
        return rows
