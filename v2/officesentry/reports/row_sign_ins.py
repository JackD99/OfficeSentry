"""The sign-ins behind a row that counts them: who a report-only policy would have stopped and when, what an address
tried, where somebody signed in from. For the details of a row (``web/row_extras.py``).

Each table here says how to find its sign-ins in the stored log, over the same days and by the same rules as the figure
in the row, so the two agree. A row whose sign-ins can't be picked out that exactly has none here.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta

from .. import countries, events, networks, policy_results, signins
from .. import formatting as fmt
from ..devices import parse_ts
from ..snapshot import TenantSnapshot
from ..values import as_count, as_text
from . import ca_in_practice as practice
from . import sign_in_reports as analysis

LISTED = 5


@dataclass
class One:
    when: str
    who: str  # "" where the row is about one person
    app: str
    details: list[str]  # where from, on what, from which address
    result: str = ""  # why it failed, or "" when it got in
    tone: str = ""


@dataclass
class SignIns:
    title: str
    newest: list[One]
    count: int
    since: str
    missing: bool = False  # some of the log for then wasn't read


@dataclass(frozen=True)
class Ask:
    title: str
    start: datetime
    end: datetime
    how: dict  # for ``events.alike``


Row = dict[str, object]


def _status(snap: TenantSnapshot, kind: str) -> dict:
    return next((r for r in snap.objects("sign_ins", kind) or [] if isinstance(r, dict)), {})


def _people(row: Row, column: str = "Account") -> dict:
    return {"people": (str(row[column]),)}


# -- Conditional Access in practice ------------------------------------------------------------------------------


def policy_id(snap: TenantSnapshot, name: str) -> str:
    """The ID of the policy with this name, or "" when none has it or two do."""
    found = {
        p["_id"]
        for p in snap.objects("conditional_access", "ca_policy") or []
        if isinstance(p, dict) and p.get("displayName") == name
    }
    return found.pop() if len(found) == 1 else ""


def _policy(title: str, letter: str, outcome: str, count: str, person: bool = False):
    def ask(snap: TenantSnapshot, row: Row) -> Ask | None:
        status, policy = _status(snap, "sign_in_policy_status"), policy_id(snap, str(row["Policy"]))
        kept = (r for r in snap.objects("sign_ins", "sign_in_policy") or [] if isinstance(r, dict))
        result = next((r for r in kept if policy and r.get("policy") == policy), {})
        start, end = parse_ts(status.get("since")), parse_ts(status.get("to"))
        if start is None or end is None or not as_count(result.get(count)):
            return None
        if letter in (policy_results.WOULD_REFUSE, policy_results.WOULD_ASK):  # counted from when it last changed
            start = max(start, parse_ts(result.get("triedFrom")) or start)
        whose = _people(row) if person else {}
        return Ask(title, start, end, {"policy": (policy, letter), "outcome": outcome, **whose})

    return ask


# -- Sign-in analysis ----------------------------------------------------------------------------------------------


def _week(title: str, how: Callable[[Row], dict]):
    def ask(snap: TenantSnapshot, row: Row) -> Ask | None:
        status = _status(snap, "sign_in_status")
        if (start := parse_ts(status.get("since"))) is None:
            return None
        end = start + timedelta(days=as_count(status.get("days")) or signins.WINDOW_DAYS)
        return Ask(title, start, end, how(row))

    return ask


_F, _I = policy_results.WOULD_REFUSE, policy_results.WOULD_ASK
WOULD_STOP = "The sign-ins it would have stopped"
WOULD_ASK = "The sign-ins it would have asked for more"
STOPPED = "The sign-ins it stopped"
PRACTICE, ANALYSIS = "ca-in-practice", "sign-ins"
# (report, table) -> how to find the sign-ins of one of its rows. The first of several that finds any is shown.
ASKS: dict[tuple[str, str], tuple[Callable[[TenantSnapshot, Row], Ask | None], ...]] = {
    (PRACTICE, practice.TRYING): (
        _policy(WOULD_STOP, _F, "success", "wouldStop"),
        _policy(WOULD_ASK, _I, "success", "wouldAsk"),
    ),
    (PRACTICE, practice.WOULD_STOP): (_policy(WOULD_STOP, _F, "success", "wouldStop", True),),
    (PRACTICE, practice.WOULD_ASK): (_policy(WOULD_ASK, _I, "success", "wouldAsk", True),),
    (PRACTICE, practice.ON): (_policy(STOPPED, policy_results.REFUSED, "failure", "stopped"),),
    (PRACTICE, practice.STOPPED): (_policy(STOPPED, policy_results.REFUSED, "failure", "stopped", True),),
    (ANALYSIS, analysis.REPEATED): (_week("The sign-ins that failed", lambda r: {**_people(r), "outcome": "failure"}),),
    (ANALYSIS, analysis.ADDRESSES): (
        # One that got in is what matters most about an address that's been guessing.
        _week("Who got in from this address", lambda r: {"ip": str(r["IP address"]), "outcome": "success"}),
        _week("What it tried", lambda r: {"ip": str(r["IP address"]), "outcome": "failure"}),
    ),
    (ANALYSIS, analysis.UNUSUAL): (
        _week("The sign-ins", lambda r: {**_people(r), "country": str(r["Country"]), "outcome": "success"}),
    ),
    (ANALYSIS, analysis.NO_MFA): (
        _week("The sign-ins without MFA", lambda r: {**_people(r), "outcome": "success", "single_factor": True}),
    ),
    (ANALYSIS, analysis.REASONS): (_week("The sign-ins", lambda r: {"code": signins.code(str(r["Error code"]))}),),
    (ANALYSIS, analysis.COUNTRIES): (_week("The sign-ins", lambda r: {"country": str(r["Country"])}),),
    (ANALYSIS, analysis.APPS): (_week("The sign-ins", lambda r: {"app": str(r["App"])}),),
    (ANALYSIS, analysis.EVERYONE): (_week("Their sign-ins", _people),),
}


def behind(snap: TenantSnapshot, report: str, table: str, columns: Iterable[str], cells: list) -> SignIns | None:
    """The newest sign-ins the row counts, or None when it counts none or they aren't kept any more."""
    row = dict(zip(columns, cells, strict=False))
    for asks in ASKS.get((report, table), ()):
        ask = asks(snap, row)
        if ask is None:
            continue
        tid = snap.tenant["id"]
        found, count = events.alike(snap.conn, tid, ask.start, ask.end, LISTED, **ask.how)
        if not found:
            continue
        numbers = events.networks_at(
            snap.conn,
            tid,
            [(at, s["ipAddress"]) for s in found if s["ipAddress"] and (at := parse_ts(s["createdDateTime"]))],
        )
        lost = events.coverage(snap.conn, tid, "signins").missing(int(ask.start.timestamp()), int(ask.end.timestamp()))
        newest = [_one(s, numbers, "people" in ask.how) for s in found]
        return SignIns(ask.title, newest, count, fmt.day(ask.start), bool(lost))
    return None


def _one(s: dict, numbers: dict[str, int], theirs: bool) -> One:
    where, code = s["location"], s["status"]["errorCode"]
    country = countries.named(where["countryOrRegion"]) or as_text(where["countryOrRegion"])
    network = networks.owner(numbers.get(s["ipAddress"]))
    details = [
        f"{where['city']}, {country.removeprefix('the ')}" if where["city"] and country else where["city"] or country,
        s["deviceDetail"]["operatingSystem"],
        f"{s['ipAddress']}{f' ({network.words})' if network else ''}" if s["ipAddress"] else "",
    ]
    outcome = signins.outcome(code)
    return One(
        fmt.when(s["createdDateTime"]),
        "" if theirs else s["userPrincipalName"] or s["userDisplayName"] or "Unknown account",
        s["appDisplayName"] or "Unknown app",
        [d for d in details if d],
        "" if outcome == "success" else signins.meaning(code, s["status"]["failureReason"]),
        "warn" if outcome == "failure" else "",
    )
