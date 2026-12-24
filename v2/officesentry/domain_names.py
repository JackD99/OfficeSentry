"""Domain names: which name was registered and with whom, and when it runs out.

Pure functions over what a registry said; ``collectors/domain_registration.py`` keeps the answers and nothing here
touches the network.

**Which registry.** ``registries.json`` ships with the release: IANA's list of each ending's registry, and a few that
answer but aren't on it. ``lookup`` turns a client's name into the name that was registered and that registry's address.
The address only ever comes from the file, so nothing a client's tenant or a registry's answer holds can choose where a
request goes.

**Which name.** ``mail.contoso.co.uk`` was registered as ``contoso.co.uk``, and only that is ever sent: a subdomain is
nobody else's business. Where names are registered comes from ``public_suffixes.txt``. A name bought from a company that
sells names under its own (``contoso.uk.com``) isn't looked up, since the registry would answer about the company's.

**When it runs out.** Only the date the registry gives. A registry that gives none is said so, and never filled in from
the registration date or an earlier year. One trap is handled in ``renewal``: when a .com runs out the registry adds
a year by itself, so for about 45 days its date is a year away whether or not anybody paid.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path

from .devices import parse_day, parse_ts
from .mcp.content import text as shown
from .text import day
from .values import as_text

HERE = Path(__file__).parent
COLLECTOR = "domain_registration"
KIND = "registration"

# How the last try went, in a stored row's ``outcome``.
READ = "read"
MISSING = "missing"  # the registry has no such name
FAILED = "failed"  # and ``reason`` says why
UNLISTED = "unlisted"  # no registry to ask
RESELLER = "reseller"  # bought from a company that sells names under its own
WAITING = "waiting"  # not its turn yet
ASKED = (READ, MISSING, FAILED, WAITING)

REASONS = {
    "busy": "the registry said it had too many requests",
    "refused": "the registry refused the request",
    "elsewhere": "the registry pointed to another address, which Office Sentry doesn't follow",
    "unreadable": "the registry's answer couldn't be read",
    "unreachable": "the registry couldn't be reached",
    "private": "the registry's address is an internal one here, so it wasn't asked",
}

# The words a registry uses for a name's state that change what to say about it (RFC 8056). Others aren't kept.
AUTO_RENEWED = "auto renew period"
REDEMPTION = "redemption period"
PENDING_DELETE = "pending delete"
HOLDS = ("client hold", "server hold")
STATUSES = (AUTO_RENEWED, REDEMPTION, PENDING_DELETE, *HOLDS)

SOON, AHEAD = 30, 90  # days left that make it urgent, and worth listing
AGAIN = timedelta(days=7)  # a name is looked up once a week...
AGAIN_SOON = timedelta(days=1)  # ...or once a day when it's close, or the last try failed
NEVER_SOONER = timedelta(hours=20)  # and never twice in this long, whoever presses Collect now

MICROSOFTS = (".onmicrosoft.com", ".onmicrosoft.us", ".onmschina.cn")
NAME_LENGTH = 253
REGISTRAR_LENGTH = 120
SERVERS = 13  # the most name servers kept
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_ISO = "%Y-%m-%dT%H:%M:%SZ"


# -- Which name, and which registry ------------------------------------------------------------------


@dataclass(frozen=True)
class Lookup:
    name: str  # the name that was registered, or the client's own when that can't be told
    ending: str
    url: str = ""  # where to ask; "" when it isn't looked up, and ``outcome`` says why
    outcome: str = WAITING


@cache
def registries() -> dict[str, str]:
    """Ending: its registry's RDAP address."""
    data = json.loads((HERE / "registries.json").read_text(encoding="utf-8"))
    return {ending: url for url, endings in data["registries"].items() for ending in endings}


@cache
def _rules() -> dict[str, frozenset[str]]:
    """The endings names are registered under, from registries ("ICANN") and from companies ("PRIVATE")."""
    out: dict[str, set[str]] = {"ICANN": set(), "PRIVATE": set()}
    section = ""
    for line in (HERE / "public_suffixes.txt").read_text(encoding="utf-8").splitlines():
        if line.startswith("// ===BEGIN"):
            section = line.split()[2]
        elif line and not line.startswith("//"):
            out[section].add(line)
    return {name: frozenset(rules) for name, rules in out.items()}


def _ending_length(labels: list[str], rules: frozenset[str]) -> int:
    """How many of a name's last labels are its public ending, by ``rules``; 0 when none covers it."""
    longest = 0
    for n in range(1, len(labels) + 1):
        tail = ".".join(labels[-n:])
        if f"!{tail}" in rules:
            return n - 1
        if tail in rules or (n > 1 and f"*.{'.'.join(labels[-n + 1 :])}" in rules):
            longest = n
    return longest


def microsofts(name: str) -> bool:
    """Whether it's one of the names Microsoft gives every tenant, which is Microsoft's to renew."""
    return f".{name.lower()}".endswith(MICROSOFTS)


def valid(name: str) -> bool:
    labels = name.split(".")
    return len(name) <= NAME_LENGTH and len(labels) > 1 and all(_LABEL.fullmatch(x) for x in labels)


def lookup(name: str) -> Lookup:
    """What to ask about a client's domain, and whom."""
    name = name.strip().rstrip(".").lower()
    labels = name.split(".")
    ending = labels[-1]
    url = registries().get(ending)
    if url is None or not valid(name):
        return Lookup(name, ending, outcome=UNLISTED)
    rules = _rules()
    own = max(1, _ending_length(labels, rules["ICANN"]))
    sold = _ending_length(labels, rules["PRIVATE"])
    if own < sold < len(labels):
        return Lookup(".".join(labels[-sold - 1 :]), ".".join(labels[-sold:]), outcome=RESELLER)
    if len(labels) <= own:
        return Lookup(name, ending, outcome=UNLISTED)  # the ending itself, which nobody registers
    return Lookup(".".join(labels[-own - 1 :]), ending, url)


# -- A registry's answer -------------------------------------------------------------------------------


class Unreadable(Exception):
    """The answer isn't one about the name that was asked for."""


def _list(value) -> list[dict]:
    return [v for v in value if isinstance(v, dict)] if isinstance(value, list) else []


def _event(answer: dict, action: str) -> str | None:
    """The day of the registry's event, in UTC; the earliest when it gives several."""
    days = []
    for event in _list(answer.get("events")):
        if as_text(event.get("eventAction")).strip().lower() == action:
            when = parse_ts(event.get("eventDate"))
            try:
                when = when and when.astimezone(UTC)
            except OverflowError:
                continue
            if when and 1985 <= when.year < 2200:
                days.append(when.date().isoformat())
    return min(days, default=None)


def _registrar(answer: dict) -> str:
    for entity in _list(answer.get("entities")):
        roles = entity.get("roles")
        if not isinstance(roles, list) or "registrar" not in roles:
            continue
        card = entity.get("vcardArray")
        fields = card[1] if isinstance(card, list) and len(card) > 1 and isinstance(card[1], list) else []
        for f in fields:
            if isinstance(f, list) and len(f) > 3 and f[0] == "fn" and isinstance(f[3], str):
                if found := shown(f[3], REGISTRAR_LENGTH).strip():
                    return found
    return ""


def read(answer, name: str) -> dict:
    """What's kept of a registry's answer about ``name``. Everything else goes, the people it names included."""
    if not isinstance(answer, dict) or as_text(answer.get("ldhName")).rstrip(".").lower() != name:
        raise Unreadable(name)
    servers = {as_text(s.get("ldhName")).rstrip(".").lower() for s in _list(answer.get("nameservers"))}
    status = answer.get("status")
    words = {s.strip().lower() for s in status if isinstance(s, str)} if isinstance(status, list) else set()
    return {
        "expires": _event(answer, "expiration"),
        "registered": _event(answer, "registration"),
        "registrar": _registrar(answer),
        "nameServers": sorted(s for s in servers if valid(s))[:SERVERS],
        "statuses": [s for s in STATUSES if s in words],
    }


# -- What's stored about a name --------------------------------------------------------------------------

EMPTY = {
    "expires": None,
    "registered": None,
    "registrar": "",
    "nameServers": [],
    "statuses": [],
    "nameServersBefore": [],
    "nameServersChanged": None,  # the day a lookup first found other name servers than the one before
    "checkedAt": None,  # when the registry last answered
    "triedAt": None,  # when it was last asked
}


def unasked(found: Lookup, names: list[str], before: dict | None = None) -> dict:
    """The row of a name nobody asked about this time: what was known before, or that there's nobody to ask."""
    if found.outcome != WAITING:
        return {**EMPTY, "names": names, "outcome": found.outcome, "reason": "", "ending": found.ending}
    kept = {k: v for k, v in (before or {}).items() if k in EMPTY or k in ("outcome", "reason")}
    if kept.get("outcome") not in ASKED:
        kept = {}
    return {**EMPTY, "outcome": WAITING, "reason": "", **kept, "names": names, "ending": found.ending}


def answered(row: dict, outcome: str, now: datetime, facts: dict | None = None, reason: str = "") -> dict:
    """``row`` after the registry was asked. A failed try keeps the last answer, with its date."""
    at = now.strftime(_ISO)
    if outcome == FAILED:
        return {**row, "outcome": FAILED, "reason": reason, "triedAt": at}
    out = {**row, "outcome": outcome, "reason": "", "triedAt": at, "checkedAt": at}
    if outcome == MISSING:
        return out  # what it said before stays, so the page can say who it was registered with
    had, has = row["nameServers"], facts["nameServers"]
    if had and has and had != has:
        out |= {"nameServersBefore": had, "nameServersChanged": at[:10]}
    return {**out, **facts, "nameServers": has or had}


def due(row: dict, now: datetime) -> bool:
    """Whether it's time to ask the registry about this name again."""
    if row["outcome"] not in ASKED:
        return False
    tried = parse_ts(row["triedAt"])
    if tried is None:
        return True
    ends = parse_day(row["expires"])
    close = ends is not None and (ends - now.date()).days <= SOON
    pressing = close or row["outcome"] != READ or bool(row["statuses"])
    return now - tried >= (NEVER_SOONER if pressing else AGAIN - (AGAIN_SOON - NEVER_SOONER))


# -- What it means ------------------------------------------------------------------------------------------

IN_DATE = "In date"
ENDS = "Runs out soon"
RAN_OUT = "Ran out"
EXTENDED = "Check it's paid for"
HELD = "On hold"
NO_RECORD = "No record of it"
NO_DATE = "No date published"
NO_LOOKUP = "No public lookup"
UNKNOWN = "Couldn't check"
NOT_YET = "Not checked yet"
PROBLEMS = (RAN_OUT, EXTENDED, HELD, NO_RECORD)  # need someone now, whatever the date
UNDATED = (NO_DATE, NO_LOOKUP, UNKNOWN, NOT_YET)  # nobody can say when these run out


@dataclass(frozen=True)
class Renewal:
    state: str
    flag: str | None
    detail: str  # what it means and what to do, as a sentence or two
    due: date | None = None
    days: int | None = None


def with_registrar(row: dict) -> str:
    return row["registrar"] or "whoever it's registered with"


def renewal(row: dict, today: date) -> Renewal:
    """How a stored name stands today, and what to do about it."""
    row = {**EMPTY, **row}
    ends, checked = parse_day(row["expires"]), parse_day(row["checkedAt"])
    days = (ends - today).days if ends else None
    outcome, statuses, who = row["outcome"], row["statuses"], with_registrar(row)

    if outcome == UNLISTED:
        return Renewal(NO_LOOKUP, None, f"There's no public lookup for .{row.get('ending', '')} names.")
    if outcome == RESELLER:
        text = f"Names under {row.get('ending', '')} are sold by a company, not a registry, so there's nobody to ask."
        return Renewal(NO_LOOKUP, None, text)
    if checked is None:
        if outcome == FAILED:
            text = f"No answer yet: {REASONS.get(row['reason'], REASONS['unreadable'])}. It's tried again every day."
            return Renewal(UNKNOWN, None, text)
        return Renewal(NOT_YET, None, "The registry hasn't been asked yet. Lookups are spaced out over a few nights.")

    old = ""
    if outcome == FAILED:
        why = REASONS.get(row["reason"], REASONS["unreadable"])
        old = f" This is from {day(row['checkedAt'])}: since then {why}."
        if ends and ends <= today and checked < ends:  # it may have been renewed since; nobody knows
            text = (
                f"It was due to run out on {day(row['expires'])}, and there's been no answer since. Check with {who}."
            )
            return Renewal(UNKNOWN, "high", text + old, ends, days)
    if outcome == MISSING:
        text = f"The registry has no record of this name, so anyone may be able to register it. Check with {who} today."
        return Renewal(NO_RECORD, "high", text)
    if PENDING_DELETE in statuses:
        text = f"It ran out and the registry is about to delete it, then anyone can register it. Call {who} today."
        return Renewal(RAN_OUT, "high", text + old, ends, days)
    if REDEMPTION in statuses:
        text = f"It ran out and has been taken back. It can usually still be restored for a fee: call {who} today."
        return Renewal(RAN_OUT, "high", text + old, ends, days)
    if ends and days < 0:
        text = f"Mail and websites on it can stop at any time. Renew it with {who} now."
        return Renewal(RAN_OUT, "high", text + old, ends, days)
    if any(h in statuses for h in HOLDS):
        text = f"It's on hold, so mail and websites on it don't work. Ask {who} why."
        return Renewal(HELD, "high", text + old, ends, days)
    if AUTO_RENEWED in statuses:
        text = (
            "It ran out and the registry extended it by itself, which it can still take back. The new date doesn't "
            f"show that anybody paid: check with {who}."
        )
        return Renewal(EXTENDED, "medium", text + old, ends, days)
    if ends is None:
        return Renewal(NO_DATE, None, f"This registry doesn't publish when names run out. Ask {who}.{old}")
    if days <= AHEAD:
        text = f"Mail and websites on it stop when it does. Check it's set to renew with {who}."
        return Renewal(ENDS, "high" if days <= SOON else "medium", text + old, ends, days)
    return Renewal(IN_DATE, None, f"Nothing to do.{old}", ends, days)
