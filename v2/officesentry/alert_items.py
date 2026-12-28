"""What was behind each of Defender's alerts: the files, links, addresses and apps Microsoft calls malicious or
suspicious. Kept unless it's switched off for the client (``extra_data.py``), and only shown to the MSP's own staff.

As little as answers "is the same thing behind several alerts?":

* a file by its fingerprint (hash), never its name or folder, which can name people;
* a link by its domain, never the rest of it;
* an address on the internet, never one inside a network;
* an app by its name and ID.

Nothing about an email itself: not its subject, its sender or who got it. Nothing from Microsoft's alerts about how
staff behave. At most ``NAMED`` of each for an alert, for as long as the alert itself is kept, and never in the daily
history (``retention.LATEST_ONLY``).
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Iterable

from . import defender
from .values import text_or_none

KIND = "alert_item"
READ_TOO = "alert_item_status"  # there when a collection read them, so finding none isn't taken for not looking
TOLD = "alert_details"  # what the client is told it's kept as (``extra_data.ITEMS``)
FILE, LINK, ADDRESS, APP = "file", "link", "address", "app"
WHAT = {FILE: "File", LINK: "Link", ADDRESS: "Address", APP: "App"}
NAMED = 10
BAD = ("malicious", "suspicious")
FINE = "noThreatsFound"
HASHES = {"sha256": 64, "sha1": 40}  # the best one first, and how long each is
# Set aside for examples, so nobody has one. Recorded data (``recording.py``) and the demo use them.
EXAMPLES = tuple(map(ipaddress.ip_network, ("198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32")))
HOST = re.compile(r"(?!-)[\w-]+(\.[\w-]+)+")


def _hash(value, size: int) -> str | None:
    text = (text_or_none(value) or "").lower()
    return text if re.fullmatch(rf"[0-9a-f]{{{size}}}", text) else None


def _file(e: dict) -> str | None:
    details = e.get("fileDetails") if isinstance(e.get("fileDetails"), dict) else {}
    return next((h for name, size in HASHES.items() if (h := _hash(details.get(name), size))), None)


def _file_hash(e: dict) -> str | None:
    size = HASHES.get(str(e.get("algorithm")).lower())
    return _hash(e.get("value"), size) if size else None


def address(value) -> str | None:
    """An address on the internet as it's always written, or None for anything else."""
    try:
        ip = ipaddress.ip_address((text_or_none(value) or "").strip("[]"))
    except ValueError:
        return None
    ip = getattr(ip, "ipv4_mapped", None) or ip
    example = any(ip in net for net in EXAMPLES)
    return str(ip) if example or (ip.is_global and not ip.is_multicast) else None


def domain(value) -> str | None:
    """A link's domain alone, or None for a place inside a network."""
    whole = (text_or_none(value) or "").lower()
    link = re.sub(r"^[a-z][a-z0-9+.-]*://", "", whole)
    before, _, host = re.split(r"[/?#\\]", link)[0].rpartition("@")
    if before and link == whole:
        return None  # an email address
    if host.startswith("["):
        return address(host.partition("]")[0])
    host = host.partition(":")[0].rstrip(".")
    if re.fullmatch(r"[\d.]+", host):
        return address(host)
    inside = host.endswith((".local", ".internal", ".lan", ".localhost", ".home.arpa"))
    return host if len(host) <= 253 and HOST.fullmatch(host) and not inside else None


def _app(e: dict) -> str | None:
    value = e.get("appId")
    return str(value) if isinstance(value, int) and not isinstance(value, bool) else text_or_none(value)


READ = {
    "fileEvidence": (FILE, _file),
    "fileHashEvidence": (FILE, _file_hash),
    "urlEvidence": (LINK, lambda e: domain(e.get("url"))),
    "ipEvidence": (ADDRESS, lambda e: address(e.get("ipAddress"))),
    "cloudApplicationEvidence": (APP, _app),
    "oauthApplicationEvidence": (APP, _app),
}


def _counts(e: dict, what: str) -> bool:
    """Whether Microsoft holds this against somebody. An alert also names what was only nearby."""
    roles = e.get("roles") if isinstance(e.get("roles"), list) else []
    return e.get("verdict") in BAD or (what == ADDRESS and "attacker" in roles and e.get("verdict") != FINE)


def behind(alert: dict) -> list[tuple[str, dict]]:
    """What was behind one alert as Microsoft sends it, each as (its ID, what's kept)."""
    if defender.about_staff({"source": text_or_none(alert.get("serviceSource"))}):
        return []
    evidence = alert.get("evidence")
    kept: dict[str, dict[str, dict]] = {what: {} for what in WHAT}
    for e in evidence if isinstance(evidence, list) else []:
        if not isinstance(e, dict):
            continue
        what, read = READ.get(str(e.get("@odata.type")).rsplit(".", 1)[-1], (None, None))
        if what is None or not _counts(e, what) or not (value := read(e)):
            continue
        row = {
            "alert": alert["id"],
            "what": what,
            "value": value,
            "verdict": text_or_none(e.get("verdict")),
            "done": text_or_none(e.get("remediationStatus")),
        }
        if what == APP:
            row["name"] = text_or_none(e.get("displayName"))
        # The same file on several computers is several pieces of evidence: the one least dealt with is kept.
        held = kept[what].get(value)
        if held is None and len(kept[what]) == NAMED:
            continue
        if held is None or order(row["done"]) < order(held["done"]):
            kept[what][value] = row
    return [(f"{alert['id']}:{what}:{value}", row) for what, rows in kept.items() for value, row in rows.items()]


# What Defender did about it, in plain words, the one that needs somebody most first.
LEFT, ASKS, PARTLY, GOING, NOTHING = "Still there", "Waiting for you", "Partly", "Under way", "Nothing done"
DONE = {
    "active": LEFT,
    "unremediated": LEFT,
    "declined": LEFT,
    "pendingApproval": ASKS,
    "partiallyRemediated": PARTLY,
    "running": GOING,
    "none": NOTHING,
    "notFound": "Not found",
    "remediated": "Dealt with",
    "blocked": "Blocked",
    "prevented": "Blocked",
}
NOT_GIVEN = "Not given"
VERDICTS = {"malicious": "Malicious", "suspicious": "Suspicious"}
ATTACKER = "Used by an attacker"  # an address with no verdict of its own
TO_DO = (LEFT, ASKS, PARTLY, NOTHING)
_ORDER = [LEFT, ASKS, PARTLY, GOING, NOTHING, NOT_GIVEN, "Not found", "Dealt with", "Blocked"]


def done(state: str | None) -> str:
    return DONE.get(state or "", NOT_GIVEN)


def verdict(states: Iterable[str | None]) -> str:
    """The worst thing Microsoft said about one item, over all its alerts."""
    said = {VERDICTS.get(s or "", ATTACKER) for s in states}
    return next(v for v in (*VERDICTS.values(), ATTACKER) if v in said)


def order(state: str | None) -> int:
    return _ORDER.index(done(state))
