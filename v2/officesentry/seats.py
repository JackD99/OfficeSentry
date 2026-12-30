"""Seats to bill: how many people, computers and shared mailboxes a client has, by the MSP's own rules.

An MSP that charges per person or per computer bills from this, so two things matter more than anything else here:

* **Every account and computer is accounted for.** ``count`` returns an ``Item`` for each one with whether it counts
  and why, so nobody has to take the number on trust. The only things left out of the list are phones and tablets
  (``LineCount.phones`` says how many) and Exchange's own system mailboxes.
* **A number that isn't known is never shown as a lower one.** A line needs every data source it's worked out from
  (``sources``), each from a collection that finished, wasn't cut short and isn't old. When one isn't, ``count`` is
  None and ``problem`` says why; ``known`` and ``known_on`` give the last count that was complete, with its date.

``Rules`` are the MSP's (``rules``): the setting for all clients, which a client may differ from one rule at a time
(``client_settings.SEAT_KEYS``). A person can also decide about one account by hand (``seat_records.choices``), which
beats every rule.

A month that's over is counted from the data as it stood at its end. When that data isn't complete, the last complete
collection of the month's final week is used, and dated.

``seat_records.py`` keeps what was agreed, what was recorded for each month and the cached rows of All clients. Nothing
here knows about agreed numbers or prices, and nothing here is a report: a client's own people never see any of it.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, fields, replace
from datetime import UTC, datetime, timedelta

from . import client_settings, coverage, devices, formatting, licences, outsiders, store
from .snapshot import TenantSnapshot
from .store import EVERYONE, Whose
from .text import nouns, plural

PEOPLE, COMPUTERS, MAILBOXES = "people", "computers", "mailboxes"
LINES = (PEOPLE, COMPUTERS, MAILBOXES)
TITLES = {PEOPLE: "People", COMPUTERS: "Computers", MAILBOXES: "Shared mailboxes"}
ONE = {PEOPLE: "person", COMPUTERS: "computer", MAILBOXES: "shared mailbox"}

MAX_AGE_DAYS = 7  # data older than this doesn't say what a client has now, nor (before a month's end) had then
STALE_CHOICES = (30, 60, 90, 180)
NAMES_MAX = 300  # characters of the MSP's own name starts

PREFIX = "seats."


# -- The rules -------------------------------------------------------------------------------------------


@dataclass(frozen=True)
class Rules:
    """What counts. Each field is a setting of its own: ``seats.<name>``."""

    lines: tuple[str, ...] = (PEOPLE, COMPUTERS)
    people: str = "licensed"  # licensed: holds a paid licence; enabled: may sign in, licence or not
    blocked: bool = False
    guests: bool = False
    shared: bool = False  # the accounts behind shared mailboxes, rooms and equipment, as people
    services: bool = False  # service, directory sync and emergency accounts, going by their names
    names: str = ""  # more names that aren't people: what they start with, separated by commas
    computers: str = "all"  # all: in Entra ID or Intune; intune: enrolled in Intune
    personal: bool = False
    servers: bool = False
    stale_days: int = devices.STALE_DAYS

    @property
    def starts(self) -> tuple[str, ...]:
        return tuple(p for p in (x.strip().casefold() for x in self.names.split(",")) if p)


NAMES = tuple(f.name for f in fields(Rules))
CHOICES = {"people": ("licensed", "enabled"), "computers": ("all", "intune")}
FLAGS = ("blocked", "guests", "shared", "services", "personal", "servers")

LABELS = {
    "lines": "What you charge for",
    "people": "Who counts as a person",
    "blocked": "People blocked from signing in",
    "guests": "Guests",
    "shared": "Shared mailboxes, rooms and equipment as people",
    "services": "Service accounts",
    "names": "Other names that aren't people",
    "computers": "Which computers count",
    "personal": "Personal computers",
    "servers": "Servers",
    "stale_days": "Computers not seen lately",
}


def parse(name: str, raw: str):
    """A stored or typed value of one rule, or None when it can't be used."""
    raw = (raw or "").strip()
    if name in FLAGS:
        return {"1": True, "0": False}.get(raw)
    if name in CHOICES:
        return raw if raw in CHOICES[name] else None
    if name == "lines":
        chosen = tuple(line for line in LINES if line in raw.split(","))
        return chosen or None
    if name == "stale_days":
        return int(raw) if raw in {str(n) for n in STALE_CHOICES} else None
    if name == "names":
        return ", ".join(p.strip() for p in raw[:NAMES_MAX].split(",") if p.strip())
    raise KeyError(name)


def stored(name: str, value) -> str:
    """One rule as the settings and client_settings tables keep it."""
    if name in FLAGS:
        return "1" if value else "0"
    return ",".join(value) if name == "lines" else str(value)


def words(name: str, value) -> str:
    """One rule's value as people read it."""
    if name in FLAGS:
        return "Counted" if value else "Left out"
    if name == "lines":
        return ", ".join(TITLES[line] for line in value)
    if name == "people":
        return "Anyone who can sign in" if value == "enabled" else "Anyone with a paid licence"
    if name == "computers":
        return "Only those enrolled in Intune" if value == "intune" else "Every one in Entra ID or Intune"
    if name == "stale_days":
        return f"Left out after {value} days"
    return value or "None"


# What a form offers for each rule but the names.
OPTIONS: dict[str, list[tuple[str, str]]] = {
    "lines": [
        ("people,computers", "People and computers"),
        ("people", "People"),
        ("computers", "Computers"),
        ("people,mailboxes", "People and shared mailboxes"),
        ("people,computers,mailboxes", "People, computers and shared mailboxes"),
        ("computers,mailboxes", "Computers and shared mailboxes"),
        ("mailboxes", "Shared mailboxes"),
    ],
    "people": [("licensed", "Anyone with a paid licence"), ("enabled", "Anyone who can sign in, licence or not")],
    "computers": [("all", "Every one in Entra ID or Intune"), ("intune", "Only those enrolled in Intune")],
    "stale_days": [(str(n), f"Leave out after {n} days") for n in STALE_CHOICES],
    **{name: [("0", "Leave them out"), ("1", "Count them")] for name in FLAGS},
}


def rules(conn, tenant_id: int | None = None) -> Rules:
    """The rules in force for one client, or (without one) for all clients. A stored value that can't be read is
    skipped, so the rule falls back to the one for all clients, then to the one Office Sentry comes with."""
    out = _overlaid(Rules(), dict(_defaults(conn)))
    if tenant_id is None:
        return out
    return _overlaid(out, client_settings.given(conn, tenant_id, client_settings.SEAT_KEYS))


def every_rules(conn, tenant_ids) -> dict[int, Rules]:
    """``rules`` for many clients, read at once."""
    default = rules(conn)
    own = client_settings.given_every(conn, client_settings.SEAT_KEYS)
    return {t: _overlaid(default, own.get(t, {})) for t in tenant_ids}


def _defaults(conn):
    marks = ",".join("?" * len(client_settings.SEAT_KEYS))
    return conn.execute(f"SELECT key, value FROM settings WHERE key IN ({marks})", client_settings.SEAT_KEYS).fetchall()


def _overlaid(base: Rules, values: dict[str, str]) -> Rules:
    found = {k.removeprefix(PREFIX): parse(k.removeprefix(PREFIX), v) for k, v in values.items()}
    return replace(base, **{k: v for k, v in found.items() if v is not None})


def in_words(r: Rules) -> dict[str, str]:
    """What each line counts under ``r``, in a sentence or two, for the page, the downloads and a recorded month."""
    out = {}
    if PEOPLE in r.lines:
        who = "Everyone who can sign in" if r.people == "enabled" else "Everyone with a paid licence"
        extra = [
            text
            for on, text in (
                (r.blocked, "people blocked from signing in"),
                (r.guests, "people from other organisations"),
                (r.shared, "the accounts behind mailboxes (shared, room and equipment)"),
                (r.services, "service accounts"),
            )
            if on
        ]
        left = [
            text
            for on, text in (
                (r.blocked, "people blocked from signing in"),
                (r.guests, "people from other organisations"),
                (r.shared, "the accounts behind mailboxes (shared, room and equipment)"),
                (r.services, "service accounts (for software, directory sync and emergencies, going by their names)"),
            )
            if not on
        ]
        if r.starts:
            left.append(f"names starting with {listed([p.strip() for p in r.names.split(',') if p.strip()], 'or')}")
        out[PEOPLE] = _sentences(who, extra, left)
    if COMPUTERS in r.lines:
        what = "Every Windows, Mac and Linux computer " + (
            "enrolled in Intune" if r.computers == "intune" else "in Entra ID or Intune"
        )
        extra = [t for on, t in ((r.personal, "personal computers"), (r.servers, "servers")) if on]
        left = [t for on, t in ((r.personal, "personal computers"), (r.servers, "servers")) if not on]
        left += ["disabled computers", f"computers not seen for {r.stale_days} days"]
        out[COMPUTERS] = _sentences(what, extra, left)
    if MAILBOXES in r.lines:
        out[MAILBOXES] = "Every shared mailbox in Exchange Online. Rooms and equipment are left out."
    return out


def _sentences(what: str, extra: list[str], left: list[str]) -> str:
    text = f"{what}, including {listed(extra)}." if extra else f"{what}."
    return f"{text} Left out: {listed(left)}." if left else text


def listed(parts: list[str], last: str = "and") -> str:
    return parts[0] if len(parts) == 1 else f"{', '.join(parts[:-1])} {last} {parts[-1]}"


# -- What's counted --------------------------------------------------------------------------------------

# Why something counts or doesn't: key -> (as a heading of a group of them, what it means there).
REASONS = {
    "licensed": ("Has a paid licence", ""),
    "enabled": ("Can sign in", ""),
    "computer": ("In use", ""),
    "mailbox": ("Shared mailbox", ""),
    "always": ("Counted by hand", "Someone on your team said to always count these, whatever the rules say."),
    "never": ("Left out by hand", "Someone on your team said never to count these, whatever the rules say."),
    "guest": ("Guests and members from outside", "People from another organisation who were given access."),
    "shared": ("Shared mailboxes, rooms and equipment", "Accounts that exist for a mailbox, not a person."),
    "service": (
        "Service accounts",
        "Accounts for software, directory sync and emergencies. Going by their names, so check none is a person.",
    ),
    "name": ("Names you said aren't people", "Their name or username starts with one of the words in your rules."),
    "blocked": ("Blocked from signing in", "Usually people who have left."),
    "unlicensed": ("No paid licence", "No licence at all, or only free ones."),
    "disabled": ("Disabled in Entra ID", "Someone switched these off, so nobody can sign in on them."),
    "stale": ("Not seen lately", "Usually replaced, retired or put away in a cupboard."),
    "personal": ("Personal computers", "People's own computers, not the client's."),
    "server": ("Servers", ""),
    "unenrolled": ("Not enrolled in Intune", "Your rules count only computers Intune looks after."),
    "duplicate": ("Another record of the same computer", "Microsoft lists some computers more than once."),
    "unknown": ("Not a computer we recognise", "Microsoft doesn't say these run Windows, macOS or Linux."),
}
BY_HAND = ("always", "never")  # their ``why`` has who decided and their note, which are for the team only


@dataclass(frozen=True)
class Item:
    """One account, computer or mailbox, and whether it counts."""

    key: str
    name: str
    detail: str  # its sign-in name, system or address
    counted: bool
    reason: str  # a key of REASONS
    why: str  # in words, about this one
    seen: str = ""  # when the account was made, or the computer last seen (YYYY-MM-DD)
    of: str = ""  # duplicate: the key of the record that stands for it


@dataclass
class LineCount:
    """One line of a client's count. ``count`` is None when it isn't known, and ``problem`` says why."""

    line: str
    items: list[Item] = field(default_factory=list)
    as_of: str = ""  # when the oldest data behind it was collected
    problem: str = ""
    source: str = ""  # the data source behind the problem
    phones: int = 0  # phones and tablets, which are no computer
    known: int | None = None  # not known now: the last complete count
    known_on: str = ""

    @property
    def count(self) -> int | None:
        return None if self.problem else sum(i.counted for i in self.items)

    @property
    def counted(self) -> list[Item]:
        return [i for i in self.items if i.counted]

    @property
    def left_out(self) -> list[Item]:
        return [i for i in self.items if not i.counted]


@dataclass(frozen=True)
class Choice:
    """What someone decided about one account, computer or mailbox (``seat_records.choices``)."""

    line: str
    key: str
    name: str
    counts: bool
    note: str = ""
    by: str = ""
    at: str = ""


Choices = dict[tuple[str, str], Choice]


# -- Is the data complete? ------------------------------------------------------------------------------

SOURCE_WORDS = {
    "users": "the list of accounts",
    "tenant_profile": "the licence list",
    "mailboxes": "the list of mailboxes",
    "devices": "the list of devices",
}


def sources(line: str, r: Rules) -> tuple[str, ...]:
    """The data sources one line is worked out from, under these rules."""
    if line == COMPUTERS:
        return ("devices",)
    if line == MAILBOXES:
        return ("mailboxes",)
    found = ["users"]
    if r.people == "licensed":
        found.append("tenant_profile")  # which licences are paid for
    if not r.shared:
        found.append("mailboxes")  # which accounts are a shared mailbox's
    return tuple(found)


def _start(text: str) -> str:
    return text[:1].upper() + text[1:]


def _gap(snap, line: str, r: Rules) -> tuple[str, str] | None:
    """What's missing from the data itself, as (source, in words): a part Microsoft refused or an answer that can't
    be right. Finishing a collection isn't enough for a number people are billed by."""
    for source in sources(line, r):
        run = snap.runs.get(source)
        if run is None:
            return source, f"{_start(SOURCE_WORDS[source])} hasn't been collected yet."
        if run["truncated"]:
            return source, f"{_start(SOURCE_WORDS[source])} was cut short on {formatting.day(run['finished_at'])}."
    if line == PEOPLE:
        users = snap.objects("users", "user") or []
        if not users:
            return "users", "Microsoft's list of accounts came back empty."
        if r.people == "licensed" and any(u.get("licensed") for u in users):
            if not snap.objects("tenant_profile", "subscribed_sku"):
                return "tenant_profile", "Microsoft's licence list came back empty, though people hold licences."
    if line == COMPUTERS and not _has_intune(snap):
        status = _intune_status(snap)
        if status is None or snap.capabilities.get("intune") is not False:
            return "devices", "Intune's list of computers couldn't be read."
        if r.computers == "intune":
            return "devices", "Your rules count computers in Intune, and this client has no Intune licence."
    return None


def _intune_status(snap) -> bool | None:
    rows = devices.objects(snap, "intune_status") or []
    return rows[0].get("available") if rows else None


def _has_intune(snap) -> bool:
    return _intune_status(snap) is True


def _attempt_problem(conn, tenant_id: int, source: str, now: datetime) -> str:
    """Why the latest collection of a data source doesn't say what the client has now; "" when it does."""
    name = _start(SOURCE_WORDS[source])
    last = store.latest_run(conn, tenant_id, source, successful=False)
    if last is None:
        return f"{name} hasn't been collected yet."
    if last["status"] == "failed":
        return f"{name} couldn't be collected on {formatting.day(last['finished_at'])}."
    age = devices.days_since(last["finished_at"], now)
    if age is None or age > MAX_AGE_DAYS:
        return f"{name} was last collected on {formatting.day(last['finished_at'])}, too long ago to say."
    return ""


class _Data:
    """A client's snapshots by moment, so the lines of one count share them."""

    def __init__(self, conn, tenant, now: datetime):
        self.conn, self.tenant, self.now = conn, tenant, now
        self.snaps: dict[datetime | None, TenantSnapshot] = {}

    def at(self, moment: datetime | None) -> TenantSnapshot:
        if moment not in self.snaps:
            self.snaps[moment] = TenantSnapshot(self.conn, self.tenant, as_of=moment)
        return self.snaps[moment]

    def complete(self, line: str, r: Rules, end: datetime, days: int) -> tuple[TenantSnapshot | None, str, str]:
        """The latest snapshot by ``end``, from ``days`` before it at the most, whose data for ``line`` is complete;
        else None with the source and the words of what was wrong with the latest one."""
        moment, first = end, None
        since = (end - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
        for _ in range(4 * days):  # several collections a day at the most, each step going back past one
            snap = self.at(moment)
            old = next((s for s in sources(line, r) if s in snap.runs and snap.runs[s]["finished_at"] < since), None)
            if old is not None:
                day = formatting.day(snap.runs[old]["finished_at"])
                gap = old, f"{_start(SOURCE_WORDS[old])} was last collected in full on {day}, too long before."
            else:
                gap = _gap(snap, line, r)
            if gap is None:
                return snap, "", ""
            first = first or gap
            run = snap.runs.get(gap[0])
            if old is not None or run is None:
                break
            moment = devices.parse_ts(run["finished_at"]) - timedelta(seconds=1)
        return None, *first


# -- Counting -------------------------------------------------------------------------------------------


def month_of(now: datetime) -> str:
    """The month it is, in the install's time zone."""
    return f"{now.astimezone(formatting.current().tz):%Y-%m}"


def shift(month: str, by: int) -> str:
    at = int(month[:4]) * 12 + int(month[5:7]) - 1 + by
    return f"{at // 12:04d}-{at % 12 + 1:02d}"


def month_words(month: str) -> str:
    """ "2026-11" as "November 2026"."""
    return f"{datetime(int(month[:4]), int(month[5:7]), 1):%B %Y}"


def month_end(month: str) -> datetime:
    """The last second of a month, in the install's time zone."""
    following = shift(month, 1)
    start = datetime(int(following[:4]), int(following[5:7]), 1, tzinfo=formatting.current().tz)
    return start.astimezone(UTC) - timedelta(seconds=1)


def count(conn, tenant, month: str, r: Rules, choices: Choices, now: datetime | None = None) -> dict[str, LineCount]:
    """A client's count for a month, a ``LineCount`` for each line of the rules: as things are now for the month it
    is, or as they stood at the end of one that's over."""
    now = now or datetime.now(UTC)
    data = _Data(conn, tenant, now)
    if month >= month_of(now):
        return {line: _present(data, line, r, choices) for line in r.lines}
    out = {}
    for line in r.lines:
        snap, source, problem = data.complete(line, r, month_end(month), MAX_AGE_DAYS)
        out[line] = LineCount(line, problem=problem, source=source) if snap is None else _line(snap, line, r, choices)
    return out


def _present(data: _Data, line: str, r: Rules, choices: Choices) -> LineCount:
    for source in sources(line, r):
        if problem := _attempt_problem(data.conn, data.tenant["id"], source, data.now):
            break
    else:
        snap = data.at(None)
        gap = _gap(snap, line, r)
        if gap is None:
            return _line(snap, line, r, choices)
        source, problem = gap
    out = LineCount(line, problem=problem, source=source)
    snap, *_ = data.complete(line, r, data.now, 31)
    if snap is not None:  # the last time it was complete, so there's something to go by
        known = _line(snap, line, r, choices)
        out.known, out.known_on = known.count, known.as_of
    return out


def _line(snap, line: str, r: Rules, choices: Choices) -> LineCount:
    out = LineCount(line, as_of=min(snap.runs[s]["finished_at"] for s in sources(line, r)))
    if line == PEOPLE:
        items = _people(snap, r)
    elif line == COMPUTERS:
        items, out.phones = _computers(snap, r)
    else:
        items = _mailboxes(snap)
    out.items = sorted(
        (_decided(i, choices.get((line, i.key))) for i in items), key=lambda i: (i.name.casefold(), i.key)
    )
    return out


def _decided(item: Item, choice: Choice | None) -> Item:
    """The item as someone decided it by hand, which beats the rules."""
    if choice is None:
        return item
    said = "Always counted" if choice.counts else "Never counted"
    why = f"{said}, set by {choice.by} on {formatting.day(choice.at)}" + (f": {choice.note}" if choice.note else ".")
    return replace(item, counted=choice.counts, reason="always" if choice.counts else "never", why=why)


def _text(value) -> str:
    return value if isinstance(value, str) else ""


# People


NOT_PEOPLE = (
    (coverage.SYNC_NAME, "Looks like the account directory sync uses"),
    (coverage.BREAK_GLASS_NAME, "Looks like an emergency account"),
    (coverage.SERVICE_NAME, "Looks like a service account"),
)
MAILBOX_KINDS = {
    "SharedMailbox": "A shared mailbox's account",
    "RoomMailbox": "A room's account",
    "EquipmentMailbox": "A piece of equipment's account",
    "SchedulingMailbox": "A booking calendar's account",
}


NO_NAME = "A licence that isn't in the client's licence list"


def _people(snap, r: Rules) -> list[Item]:
    kinds = {
        _text(m.get("ExternalDirectoryObjectId")).lower(): m.get("RecipientTypeDetails")
        for m in snap.objects("mailboxes", "mailbox") or []
    }
    skus = {s.get("skuId"): s for s in snap.objects("tenant_profile", "subscribed_sku") or []}
    out = []
    for u in snap.objects("users", "user") or []:
        key = str(u.get("_id") or "")
        name = _text(u.get("displayName")) or _text(u.get("userPrincipalName")) or key
        address = _text(u.get("userPrincipalName"))
        reason, why = _person(u, name, address, r, kinds.get(key.lower()), skus)
        out.append(
            Item(
                key,
                name,
                address,
                reason in ("licensed", "enabled"),
                reason,
                why,
                devices.iso_day(u.get("createdDateTime")),
            )
        )
    return out


def _person(u: dict, name: str, address: str, r: Rules, mailbox, skus: dict) -> tuple[str, str]:
    """Why an account counts as a person or doesn't. What kind of account it is comes first, so a shared mailbox reads
    as one rather than as blocked, which it usually also is."""
    if outsiders.from_outside(u) and not r.guests:
        member = "Set up as a member, but signs in with another organisation's account"
        return "guest", "A guest from another organisation" if outsiders.is_guest(u) else member
    if mailbox in MAILBOX_KINDS and not r.shared:
        return "shared", MAILBOX_KINDS[mailbox]
    said = (name.casefold(), address.casefold())
    if not r.services:
        for pattern, words_ in NOT_PEOPLE:
            if any(pattern.search(text) for text in (address, name)):
                return "service", f"{words_}, by its name"
    for start in r.starts:
        if any(text.startswith(start) for text in said):
            return "name", f"Its name starts with “{start}”"
    if not u.get("accountEnabled") and not r.blocked:
        return "blocked", "Blocked from signing in"
    if r.people == "enabled":
        return "enabled", "Can sign in" if u.get("accountEnabled") else "Has an account, though it's blocked"
    held = [s for s in u.get("skuIds") or [] if s]
    # A licence the client's own list doesn't have counts as paid: leaving someone out needs a reason that's known.
    paid = [s for s in held if s not in skus or not licences.is_free(skus[s])]
    if paid:
        names = sorted(licences.sku_name(skus[s].get("skuPartNumber")) if s in skus else NO_NAME for s in paid)
        more = f" and {len(names) - 2} more" if len(names) > 2 else ""
        return "licensed", ", ".join(names[:2]) + more
    return "unlicensed", "Only free licences" if held else "No licence"


# Computers

PHONES = ("ios", "ipados", "iphone", "ipad", "android", "windowsphone", "windows phone", "windowsmobile", "tizen")
NO_SERIAL = frozenset(
    {"0", "none", "default string", "system serial number", "to be filled by o.e.m.", "not specified"}
)
NO_ID = "00000000-0000-0000-0000-000000000000"


def _is_phone(system: str) -> bool:
    return system.lower().startswith(PHONES)


def _is_computer(system: str) -> bool:
    return devices.is_computer({"operatingSystem": system}) or system.lower().startswith(("linux", "chrome"))


@dataclass
class _Record:
    """One computer as Microsoft lists it: its Entra ID record, its Intune one, or both joined by device ID."""

    key: str
    entra: dict | None = None
    managed: dict | None = None

    @property
    def name(self) -> str:
        m, e = self.managed or {}, self.entra or {}
        return _text(m.get("deviceName")) or _text(e.get("displayName")) or self.key

    @property
    def system(self) -> str:
        m, e = self.managed or {}, self.entra or {}
        return _text(m.get("operatingSystem")) or _text(e.get("operatingSystem"))

    @property
    def server(self) -> bool:
        return devices.is_server(self.managed or {}) or devices.is_server(self.entra or {})

    @property
    def seen(self) -> str:
        """The last day either service saw it, or else the day it was added; "" when neither says."""
        m, e = self.managed or {}, self.entra or {}
        last = [devices.iso_day(e.get("approximateLastSignInDateTime")), devices.iso_day(m.get("lastSyncDateTime"))]
        added = [devices.iso_day(e.get("registrationDateTime")), devices.iso_day(m.get("enrolledDateTime"))]
        return max(last) or max(added)

    @property
    def personal(self) -> bool:
        if self.managed is not None and _text(self.managed.get("managedDeviceOwnerType")):
            return devices.is_personal(self.managed)
        return (self.entra or {}).get("trustType") == "Workplace"

    @property
    def same_as(self) -> list[tuple]:
        """What two records of one computer share: a Windows computer's name (Windows names are unique in an
        organisation; Macs are all called "MacBook Pro"), or its maker, model and serial number."""
        out = []
        if devices.is_windows({"operatingSystem": self.system}) and not self.server and self.name != self.key:
            out.append(("name", self.name.casefold()))
        m = self.managed or {}
        serial = _text(m.get("serialNumber")).strip().casefold()
        if len(serial) >= 5 and serial not in NO_SERIAL and len(set(serial)) > 1:
            out.append(("serial", serial, _text(m.get("manufacturer")).casefold(), _text(m.get("model")).casefold()))
        return out


def _records(snap) -> tuple[list[_Record], int]:
    """Every computer record, Entra ID's and Intune's joined, and how many phones and tablets there were besides."""
    managed: dict[str, list[dict]] = {}
    alone = []
    for m in (devices.objects(snap, "managed_device") or []) if _has_intune(snap) else []:
        found = _text(m.get("azureADDeviceId")).lower()
        if found and found != NO_ID:
            managed.setdefault(found, []).append(m)
        else:
            alone.append(_Record(f"intune:{m.get('_id')}", managed=m))
    records = []
    for e in devices.objects(snap, "entra_device") or []:
        found = _text(e.get("deviceId")).lower()
        mine = managed.pop(found, []) if found else []
        mine.sort(key=lambda m: devices.iso_day(m.get("lastSyncDateTime")), reverse=True)
        records.append(_Record(found or f"entra:{e.get('_id')}", e, mine[0] if mine else None))
        alone += [_Record(f"intune:{m.get('_id')}", managed=m) for m in mine[1:]]
    for found, mine in managed.items():  # Intune knows it, but Entra ID no longer lists it
        mine.sort(key=lambda m: devices.iso_day(m.get("lastSyncDateTime")), reverse=True)
        records.append(_Record(found, managed=mine[0]))
        alone += [_Record(f"intune:{m.get('_id')}", managed=m) for m in mine[1:]]
    records += alone
    computers = [x for x in records if not _is_phone(x.system)]
    return computers, len(records) - len(computers)


def _computers(snap, r: Rules) -> tuple[list[Item], int]:
    # "Not seen for 90 days" is from when the list was collected, so a count doesn't drift between collections.
    collected = devices.parse_ts(snap.runs["devices"]["finished_at"])
    records, phones = _records(snap)
    judged = [(x, *_computer(x, r, collected)) for x in records]
    # Records of one computer count once, as the one that would count, else the one seen last. So joining them never
    # leaves a computer out that would have counted on its own.
    judged.sort(key=lambda j: (j[1] == "computer", j[0].managed is not None, j[0].seen, j[0].key), reverse=True)
    main: dict[tuple, _Record] = {}
    out = []
    for x, reason, why in judged:
        first = next((main[k] for k in x.same_as if k in main), None)
        for k in x.same_as:
            main.setdefault(k, first or x)
        if first is not None and reason in ("computer", "stale", "personal", "unenrolled", "disabled"):
            why = f"Another record of {first.name}"
            out.append(Item(x.key, x.name, _os(x), False, "duplicate", why, x.seen, first.key))
        else:
            out.append(Item(x.key, x.name, _os(x), reason == "computer", reason, why, x.seen))
    return out, phones


def _os(x: _Record) -> str:
    return devices.os_label(x.managed or x.entra or {})


def _computer(x: _Record, r: Rules, collected: datetime) -> tuple[str, str]:
    if not _is_computer(x.system):
        return "unknown", f"Listed as {x.system}" if x.system else "Microsoft doesn't say what it runs"
    if x.server and not r.servers:
        return "server", "A server"
    if x.entra is not None and x.entra.get("accountEnabled") is False:
        return "disabled", "Disabled in Entra ID"
    if x.personal and not r.personal:
        return "personal", "Someone's own computer"
    if r.computers == "intune" and x.managed is None:
        return "unenrolled", "Not enrolled in Intune"
    age = devices.days_since(x.seen, collected) if x.seen else None
    if age is not None and age > r.stale_days:
        return "stale", f"Last seen on {formatting.day(x.seen)}"
    if age is None:
        return "computer", "Microsoft doesn't say when it was last seen"
    return "computer", "Enrolled in Intune" if x.managed is not None else "In Entra ID"


# Shared mailboxes


def _mailboxes(snap) -> list[Item]:
    return [
        Item(
            str(m.get("_id") or ""),
            _text(m.get("DisplayName")) or _text(m.get("PrimarySmtpAddress")) or str(m.get("_id")),
            _text(m.get("PrimarySmtpAddress")),
            True,
            "mailbox",
            "Shared mailbox",
            devices.iso_day(m.get("WhenMailboxCreated")),
        )
        for m in snap.objects("mailboxes", "mailbox") or []
        if m.get("RecipientTypeDetails") == "SharedMailbox"
    ]


# -- Since the month before -----------------------------------------------------------------------------


@dataclass(frozen=True)
class Move:
    """One account, computer or mailbox that counts in one month and not in the other."""

    item: Item
    why: str
    for_client: str = ""  # the same without who decided it by hand and their note; "" if it was kept without


def moves(before: list[Item], after: list[Item], line: str) -> tuple[list[Move], list[Move]]:
    """Who and what was added and is gone between two counts, with why. A computer set up again under the same name is
    the same computer, so it's neither."""
    was, now = {i.key: i for i in before}, {i.key: i for i in after}
    added = [i for i in after if i.counted and not (i.key in was and was[i.key].counted)]
    gone = [i for i in before if i.counted and not (i.key in now and now[i.key].counted)]
    if line == COMPUTERS:
        same = Counter(i.name.casefold() for i in added) & Counter(i.name.casefold() for i in gone)
        added, gone = _without(added, same), _without(gone, same)
    return (
        [Move(i, _came(i, was.get(i.key), line), _came(i, was.get(i.key), line, False)) for i in added],
        [Move(i, _went(i, now.get(i.key), line), _went(i, now.get(i.key), line, False)) for i in gone],
    )


def _without(items: list[Item], names: Counter) -> list[Item]:
    left, out = Counter(names), []
    for i in items:
        if left[i.name.casefold()] > 0:
            left[i.name.casefold()] -= 1
        else:
            out.append(i)
    return out


def why(item: Item, private: bool) -> str:
    """Why an item counts or doesn't. ``private``: with who decided it by hand and their note."""
    return item.why if private or item.reason not in BY_HAND else REASONS[item.reason][0]


def _came(item: Item, was: Item | None, line: str, private: bool = True) -> str:
    if was is not None and was.reason in BY_HAND and not private:
        return "Was left out by hand"
    if was is not None:
        return f"Was left out: {was.why[:1].lower()}{was.why[1:]}"
    if line == PEOPLE and item.seen:
        return f"New account, made on {formatting.day(item.seen)}"
    return "Not there last month"


def _went(item: Item, now: Item | None, line: str, private: bool = True) -> str:
    if now is not None:
        return why(now, private)
    return {PEOPLE: "The account was deleted", COMPUTERS: "Microsoft no longer lists it"}.get(line, "It was deleted")


def summary(c: LineCount) -> str:
    """ "12 people", or that it isn't known."""
    return "Not known" if c.count is None else plural(c.count, ONE[c.line])


def noun(line: str, n: int) -> str:
    return nouns(n, ONE[line])


# -- How long names are kept ----------------------------------------------------------------------------


def first_month_named(keep: int, now: datetime | None = None) -> str:
    """The first month whose names are still kept, when they are for ``keep`` months besides the one it is."""
    return shift(month_of(now or datetime.now(UTC)), -keep)


def prune_names(
    conn, keep: int | None, now: datetime | None = None, dry_run: bool = False, whose: Whose = EVERYONE
) -> int:
    """Take the names out of recorded months older than ``keep`` months (or count those months). Figures stay."""
    if keep is None:
        return 0
    where = f"items IS NOT NULL AND month < ? AND {whose.sql}"
    args = (first_month_named(keep, now), *whose.args)
    if dry_run:
        return conn.execute(f"SELECT COUNT(*) FROM seat_months WHERE {where}", args).fetchone()[0]
    return conn.execute(f"UPDATE seat_months SET items = NULL WHERE {where}", args).rowcount
