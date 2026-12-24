"""Domain names: which name was registered and with whom, and when it runs out.

Pure functions over what a registry said; ``collectors/domain_registration.py`` keeps the answers and nothing here
touches the network.

**Which registry.** ``registries.json`` ships with the release: IANA's list of each ending's registry, and a few that
answer but aren't on it. ``lookup`` turns a client's name into the name that was registered and that registry's address.
The address only ever comes from the file, so nothing a client's tenant or a registry's answer holds can choose where a
request goes.

**Which name.** ``mail.contoso.co.uk`` was registered as ``contoso.co.uk``, and only that is ever sent: a subdomain is
nobody else's business. Names are put in ASCII with the ``idna`` package, since Python's own codec turns
``straße.com`` into somebody else's domain. Where names are registered comes from ``public_suffixes.txt``. A name bought
from a company that sells names under its own (``contoso.uk.com``) isn't looked up, since the registry would answer
about the company's.

**When it runs out.** Only the date the registry gives. A registry that gives none is said so, and never filled in from
the registration date or an earlier year. One trap is handled in ``renewal``: when a .com runs out the registry adds
a year by itself, so for about 45 days its date is a year away whether or not anybody paid.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from pathlib import Path

import idna

from .devices import parse_day, parse_ts
from .mcp.content import text as shown
from .text import day
from .values import as_text

HERE = Path(__file__).parent
COLLECTOR = "domain_registration"
KIND = "registration"

# How the last try went, in a stored row's ``outcome``.
READ = "read"
MISSING = "missing"  # the registry has no such name, on two days running or more, and neither has DNS
FAILED = "failed"  # and ``reason`` says why
UNLISTED = "unlisted"  # no registry to ask
UNDATED_ENDING = "undated"  # its registry never gives an end date, so it isn't asked
RESELLER = "reseller"  # bought from a company that sells names under its own
WAITING = "waiting"  # not its turn yet
ASKED = (READ, MISSING, FAILED, WAITING)

# Registries that answer, but never with an end date: asking would tell them about a client for nothing.
NO_DATES = frozenset({"ch", "de", "li", "nl", "no"})

REASONS = {
    "not_found": "the registry found no record of it, which can also mean its names moved to another registry",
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
# A name is looked up once a week, on a day of its own (or this long after the last time, if that day was missed), and
# every night when it's close to running out or the last try failed.
AGAIN = timedelta(days=8)
NEVER_SOONER = timedelta(hours=20)  # never twice in this long, whoever presses Collect now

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


def in_ascii(name: str) -> str:
    """A name as DNS writes it ("xn--..."), in lower case; "" for one that can't be a domain name."""
    if len(name) > NAME_LENGTH:
        return ""
    try:
        encoded = idna.encode(name.strip(" "), uts46=True, transitional=False).decode("ascii")
    except (idna.IDNAError, UnicodeError, ValueError):
        return ""
    encoded = encoded.lower().removesuffix(".")
    return encoded if valid(encoded) else ""


def lookup(name: str) -> Lookup:
    """What to ask about a client's domain, and whom."""
    written, name = name, in_ascii(name)
    if not name:
        return Lookup(shown(written, NAME_LENGTH).strip().lower(), "", outcome=UNLISTED)
    labels = name.split(".")
    ending = labels[-1]
    url = registries().get(ending)
    if url is None and ending not in NO_DATES:
        return Lookup(name, ending, outcome=UNLISTED)
    rules = _rules()
    own = max(1, _ending_length(labels, rules["ICANN"]))
    sold = _ending_length(labels, rules["PRIVATE"])
    if own < sold < len(labels):
        return Lookup(".".join(labels[-sold - 1 :]), ".".join(labels[-sold:]), outcome=RESELLER)
    if len(labels) <= own:
        return Lookup(name, ending, outcome=UNLISTED)  # the ending itself, which nobody registers
    registered = ".".join(labels[-own - 1 :])
    if url is None:
        return Lookup(registered, ending, outcome=UNDATED_ENDING)
    return Lookup(registered, ending, url)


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
    "missingSince": None,  # the first day running that the registry had no record of it
}


def unasked(found: Lookup, names: list[str], before: dict | None = None) -> dict:
    """The row of a name nobody asked about this time: what was known before, or that there's nobody to ask."""
    if found.outcome != WAITING:
        return {**EMPTY, "names": names, "outcome": found.outcome, "reason": "", "ending": found.ending}
    kept = {k: v for k, v in (before or {}).items() if k in EMPTY or k in ("outcome", "reason")}
    if kept.get("outcome") not in ASKED:
        kept = {}
    return {**EMPTY, "outcome": WAITING, "reason": "", **kept, "names": names, "ending": found.ending}


def not_found(row: dict, now: datetime, in_dns: bool) -> dict:
    """``row`` after the registry had no record of the name. On its own that proves nothing: a registry says the same
    of a name another one holds. So it only counts on a second day, and when DNS has no name servers for it."""
    at = now.strftime(_ISO)
    since = row["missingSince"] or at[:10]
    gone = since < at[:10] and not in_dns
    out = {**row, "triedAt": at, "missingSince": since}
    return {**out, "outcome": MISSING, "reason": ""} if gone else {**out, "outcome": FAILED, "reason": "not_found"}


def failed(row: dict, now: datetime, reason: str) -> dict:
    """``row`` after a try that came to nothing: the last answer stays, with its date."""
    return {**row, "outcome": FAILED, "reason": reason, "triedAt": now.strftime(_ISO)}


def answered(row: dict, now: datetime, facts: dict) -> dict:
    """``row`` after the registry answered with ``facts`` (``read``)."""
    at = now.strftime(_ISO)
    out = {**row, "outcome": READ, "reason": "", "triedAt": at, "checkedAt": at, "missingSince": None}
    had, has = row["nameServers"], facts["nameServers"]
    if had and has and had != has:
        out |= {"nameServersBefore": had, "nameServersChanged": at[:10]}
    return {**out, **facts, "nameServers": has or had}


def _own_day(name: str) -> int:
    """The day of the week a name is asked about. A registry that got a client's names one after another would see
    which belong together; spread over the week they're mixed with everybody else's."""
    return hashlib.sha256(name.encode()).digest()[0] % 7


def due(name: str, row: dict, now: datetime) -> bool:
    """Whether it's time to ask the registry about this name again."""
    if row["outcome"] not in ASKED:
        return False
    tried = parse_ts(row["triedAt"])
    if tried is None:
        return True
    ends = parse_day(row["expires"])
    close = ends is not None and (ends - now.date()).days <= SOON
    pressing = close or row["outcome"] != READ or bool(row["statuses"])
    if now - tried < NEVER_SOONER:
        return False
    return pressing or now.weekday() == _own_day(name) or now - tried > AGAIN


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
NOTHING_TO_DO = "Nothing to do."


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
        of = f".{row['ending']} names" if row.get("ending") else "this name"
        return Renewal(NO_LOOKUP, None, f"There's no public lookup for {of}. Ask {who}.")
    if outcome == RESELLER:
        text = f"Names under {row.get('ending', '')} are sold by a company, not a registry, so there's nobody to ask."
        return Renewal(NO_LOOKUP, None, text)
    if outcome == UNDATED_ENDING:
        text = f"The registry for .{row.get('ending', '')} doesn't publish when names run out, so it isn't asked."
        return Renewal(NO_DATE, None, f"{text} Check with {who}.")
    if outcome == MISSING:
        text = f"The registry has no record of this name, and DNS has no name servers for it. Check with {who} today."
        return Renewal(NO_RECORD, "high", text)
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
    if PENDING_DELETE in statuses:
        text = f"It ran out and the registry is about to delete it. Call {who} today."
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
        return Renewal(NO_DATE, None, f"The registry gave no date for this name. Ask {who}.{old}")
    if days <= AHEAD:
        text = f"Mail and websites on it stop when it does. Check it's set to renew with {who}."
        return Renewal(ENDS, "high" if days <= SOON else "medium", text + old, ends, days)
    return Renewal(IN_DATE, None, f"{NOTHING_TO_DO}{old}", ends, days)
