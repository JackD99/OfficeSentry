"""What was done for a leaver, and when: one dated list for their page and the sign-off sheet.

Most of it is known from the reads Office Sentry keeps: something was there on one and gone from the next, so it
happened between the two. The client's audit log knows the minute and who did it. That's used when exactly one of its
events can be the one, and only for a reader who can open Admin activity. Nothing here is stored or read from Microsoft.

A read that couldn't see everything proves nothing gone, so what's missing from one isn't taken as removed.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from ... import adminactivity, events, happenings
from ...authmethods import short_names
from ...devices import parse_ts
from ...happenings import BETWEEN, BY, TIME, Happening
from ...licences import last_sign_in, sku_name
from ...mailflow import mailbox_forwarding
from ..data_reports import _type
from ..licence_changes import LICENCE_ACTIVITIES, SKU_ID, SLACK
from .base import CLOSED, Person
from .licences import _skus

LEAD_UP = timedelta(days=30)  # how long before sign-in was blocked the list starts
SAME_MOMENT = timedelta(minutes=5)  # a password's own time and the log's
NAMED_FOR = timedelta(days=1)  # after a sign-in name was last seen on the account, what's under it is still theirs

LAST_SIGN_IN = "Last signed in"
SIGN_OUT = ("update stsrefreshtokenvalidfrom timestamp",)
PASSWORD = (
    "reset user password",
    "reset password",
    "reset password (by admin)",
    "reset password (self-service)",
    "change user password",
    "change password (self-service)",
)
Read = tuple[datetime, set]


@dataclass
class Record:
    steps: list[Happening] = field(default_factory=list)  # oldest first; ``who`` is who did it, "" when not known
    blocked: Happening | None = None  # when sign-in was last blocked, None while it's allowed
    logged: bool = False  # whether the client's audit log was looked in
    closed: str = ""  # what was left out because of who is reading

    def days_since(self, now: datetime) -> int | None:
        """Days since sign-in was blocked: at least this many, when only two reads around it are known."""
        return None if self.blocked is None else max((now - self.blocked.at).days, 0)


@dataclass(frozen=True)
class _Logged:
    """An event in the audit log that did something to the account."""

    at: datetime
    activity: str  # as ``adminactivity._norm`` writes it
    by: str
    own: bool  # done by the account itself
    enabled: bool | None  # what it set sign-in to
    skus: frozenset[str]
    role: str


class _Log:
    """What the audit log says was done to one account."""

    def __init__(self, p: Person, start: datetime):
        self.start = start
        self.found = [e for raw in self._read(p, start) if (e := self._one(p, raw))]

    def _read(self, p: Person, start: datetime) -> Iterable[dict]:
        wanted = {"disable account", "enable account", "update user", *LICENCE_ACTIVITIES, *SIGN_OUT, *PASSWORD}

        def keep(category: str, activity: str) -> bool:
            kind = adminactivity.kind_of({"category": category, "activityDisplayName": activity})
            return kind == "role_removal" or adminactivity._norm(activity) in wanted

        return events.audits_between(p.snap.conn, p.snap.tenant["id"], start, p.end, keep=keep, people=[p.id])

    def _one(self, p: Person, raw: dict) -> _Logged | None:
        targets = [t for t in raw.get("targetResources") or [] if isinstance(t, dict)]
        at = parse_ts(raw.get("activityDateTime"))
        if at is None or raw.get("result") != "success" or not any(t.get("id") == p.id for t in targets):
            return None
        name = adminactivity._norm(raw.get("activityDisplayName"))
        props = adminactivity._props(raw)
        actor, _, _ = adminactivity._actor(raw)
        enabled = {"disable account": False, "enable account": True}.get(name)
        if enabled is None and "AccountEnabled" in props:
            enabled = adminactivity._flag(props["AccountEnabled"][1])
        return _Logged(
            at,
            name,
            "" if actor == "Unknown" else actor,
            ((raw.get("initiatedBy") or {}).get("user") or {}).get("id") == p.id,
            enabled,
            frozenset(SKU_ID.findall(str(props.get("AssignedLicense") or ""))),
            adminactivity.normalise(raw)["detail"],
        )

    def told(self, step: Happening, by: Callable[[_Logged], bool]) -> Happening:
        """The step with the log's own time and who did it, when only one event can be the one. With several, only who,
        if they all agree."""
        since = step.since - SLACK if step.since else self.start
        can_be = [e for e in self.found if since <= e.at <= step.at and by(e)]
        if len(can_be) == 1:
            return replace(step, at=can_be[0].at, exact=TIME, since=None, who=can_be[0].by)
        return replace(step, who=can_be[0].by) if len({e.by for e in can_be}) == 1 else step


def _step(report: str, area: str, text: str, since: datetime | None, at: datetime) -> Happening:
    return Happening(at, report, text, "", area, exact=BETWEEN if since else BY, since=since)


def _gone(reads: list[Read]) -> list[tuple[object, datetime, datetime]]:
    """What isn't in the latest read but was in an earlier one: (it, the last read that had it, the one after)."""
    last: dict = {}
    for n, (_, held) in enumerate(reads):
        for value in held:
            last[value] = n
    return [(v, reads[n][0], reads[n + 1][0]) for v, n in last.items() if n < len(reads) - 1]


class _Reads:
    """What Office Sentry's own reads say of one account, up to the day the page is of."""

    def __init__(self, p: Person):
        self.p, self.conn, self.tenant_id = p, p.snap.conn, p.snap.tenant["id"]
        self.users = self._account("users", "user")
        self.names: dict[str, datetime] = {}  # each sign-in name the account has had, and when it last had it
        for at, user in self.users:
            if isinstance(user.get("userPrincipalName"), str):
                self.names[user["userPrincipalName"].lower()] = at

    def _reads(self, collector: str, kind: str, field_: str, value: str) -> list[tuple[int, datetime, dict[str, dict]]]:
        """What was the account's at each read, by object ID, oldest first."""
        from ... import state_history  # here: the history imports the worker's schedule

        found = state_history.over_time(self.conn, self.tenant_id, collector, kind, field_, value)
        dated = [(run_id, when, held) for run_id, at, held in found if (when := parse_ts(at)) and when <= self.p.end]
        return sorted(dated, key=lambda r: r[1])

    def _account(self, collector: str, kind: str) -> list[tuple[datetime, dict]]:
        """The object that is the account, or its mailbox, at each read that has one."""
        return [(at, held[self.p.id]) for _, at, held in self._reads(collector, kind, "", self.p.id) if held]

    def _whole(self, collector: str) -> set[int]:
        """The collector's reads that saw everything they were meant to."""
        rows = self.conn.execute(
            "SELECT id FROM runs WHERE tenant_id = ? AND collector = ? AND status = 'succeeded'",
            (self.tenant_id, collector),
        )
        return {r["id"] for r in rows}

    def _found_in(self, run_id: int, kind: str, object_id: str) -> dict | None:
        from ... import state_history

        found = state_history.find_object(self.conn, run_id, kind, object_id)
        return found if isinstance(found, dict) else None

    def roles(self) -> list[Read]:
        whole = self._whole("admin_roles")
        return [
            (at, {happenings.held_role(d) for d in held.values()})
            for run_id, at, held in self._reads("admin_roles", "role_assignment", "principalId", self.p.id)
            if run_id in whole
        ]

    def licences(self) -> list[Read]:
        return [(at, {s for s in u.get("skuIds") or [] if isinstance(s, str)}) for at, u in self.users]

    def methods(self) -> list[Read]:
        """The sign-in methods, from the reads that have the account: Microsoft leaves some blocked ones out."""
        return [(at, set(short_names(d))) for at, d in self._account("mfa_registration", "mfa_registration")]

    def mailbox(self) -> list[tuple[datetime, dict]]:
        return self._account("mailboxes", "mailbox")

    def computers(self) -> tuple[list[Read], dict[str, str]]:
        whole, labels = self._whole("devices"), {}
        by_run: dict[int, tuple[datetime, set]] = {}
        for name, last in self.names.items():
            for run_id, at, held in self._reads("devices", "managed_device", "userPrincipalName", name):
                if run_id in whole:
                    theirs = held if at <= last + NAMED_FOR else {}  # the name can be somebody else's by now
                    by_run.setdefault(run_id, (at, set()))[1].update(theirs)
                    labels |= {i: d.get("deviceName") or "A device" for i, d in theirs.items()}
        # A read that couldn't open Intune says nothing about its devices.
        out = [
            (at, held)
            for run_id, (at, held) in by_run.items()
            if held or (labels and (self._found_in(run_id, "intune_status", "intune") or {}).get("available") is True)
        ]
        return sorted(out, key=lambda r: r[0]), labels

    def phones(self) -> tuple[list[Read], dict[str, str]]:
        from ..mobile_devices import _device

        whole, labels, runs = self._whole("mobile_devices"), {}, {}
        out: list[Read] = []
        for run_id, at, held in self._reads("mobile_devices", "mobile_device", "mailboxId", self.p.id):
            if run_id in whole:
                labels |= {i: _device(d) for i, d in held.items()}
                out.append((at, set(held)))
                runs[at] = run_id
        # A phone is listed under its owner's name instead once their mailbox is gone, so look for the phone itself.
        still = {i for i, _, after in _gone(out) if self._found_in(runs[after], "mobile_device", i) is not None}
        return [(at, held - still) for at, held in out], labels


def _sign_in_steps(reads: _Reads) -> list[tuple[Happening, bool]]:
    """Each time sign-in was blocked (False) or allowed again (True), oldest first."""
    out: list[tuple[Happening, bool]] = []
    since = was = None
    for at, user in reads.users:
        now = user.get("accountEnabled")
        if not isinstance(now, bool):
            continue
        if now != was and (was is not None or not now):
            out.append(
                (_step("all-users", "Sign-in", "Sign-in allowed again" if now else "Sign-in blocked", since, at), now)
            )
        since, was = at, now
    return out


def _password_steps(reads: _Reads, log: _Log | None) -> list[Happening]:
    """Each new password, by the time Microsoft gives for it."""
    changed = {when for _, u in reads.users if (when := parse_ts(u.get("lastPasswordChangeDateTime")))}
    out = []
    for when in sorted(changed):
        said = [e for e in (log.found if log else ()) if e.activity in PASSWORD and abs(e.at - when) <= SAME_MOMENT]
        text = "Password reset" if said and not any(e.own for e in said) else "Password changed"
        by = said[0].by if len({e.by for e in said}) == 1 else ""
        out.append(Happening(when, "all-users", text, "", "Password", who=by))
    for e in log.found if log else ():  # one the account doesn't show, or not yet
        if e.activity in PASSWORD and not any(abs(e.at - when) <= SAME_MOMENT for when in changed):
            text = "Password changed" if e.own else "Password reset"
            out.append(Happening(e.at, "admin-activity", text, "", "Password", who=e.by))
    return out


def _mailbox_steps(reads: _Reads) -> list[Happening]:
    out = []
    boxes = reads.mailbox()
    for (since, old), (at, new) in zip(boxes, boxes[1:], strict=False):
        before, after = mailbox_forwarding(old), mailbox_forwarding(new)
        if before != after:
            text = f"Forwarding set to {after}" if after else "Forwarding turned off"
            out.append(_step("mailboxes", "Mailbox", text, since, at))
        kind = new.get("RecipientTypeDetails")
        if kind and old.get("RecipientTypeDetails") and old["RecipientTypeDetails"] != kind:
            out.append(_step("mailboxes", "Mailbox", f"Changed to a {_type(kind).lower()} mailbox", since, at))
    return out


def _together(steps: list[Happening], text: Callable[[str], str]) -> list[Happening]:
    """One line for everything removed at the same moment by the same person."""
    out: dict[tuple, list[Happening]] = {}
    for s in steps:
        out.setdefault((s.at, s.since, s.exact, s.who), []).append(s)
    return [replace(same[0], title=text(", ".join(sorted(s.title for s in same)))) for same in out.values()]


def _removed(p: Person, reads: _Reads, log: _Log | None) -> list[Happening]:
    """What the account no longer has: licences, admin roles, sign-in methods, computers and phones."""
    skus = _skus(p.snap)

    def steps(report: str, area: str, found: list[Read], name, text, told=None) -> list[Happening]:
        out = []
        for value, since, at in _gone(found):
            step = _step(report, area, name(value), since, at)
            out.append(log.told(step, lambda e, v=value: told(e, v)) if log and told else step)
        return _together(out, text)

    def licence(sku: str) -> str:
        part_number = (skus.get(sku) or {}).get("skuPartNumber")
        return sku_name(part_number) if part_number else "a licence"

    def took_licence(e: _Logged, sku: str) -> bool:
        return e.activity in LICENCE_ACTIVITIES and (
            sku in e.skus or (e.activity == "change user license" and not e.skus)
        )

    def took_role(e: _Logged, role: str) -> bool:
        return bool(e.role) and e.role == role.removesuffix(" (eligible)") and "remove" in e.activity

    out: list[Happening] = []
    if p.repeats("licences"):
        out += steps("licences", "Licence", reads.licences(), licence, lambda n: f"Removed: {n}", took_licence)
    if p.repeats("admins"):
        out += steps("admins", "Admin role", reads.roles(), str, lambda n: f"Removed: {n}", took_role)
    if p.repeats("mfa"):
        out += steps("mfa", "Sign-in methods", reads.methods(), str, lambda n: f"Removed: {n}")
    for report, area, things in (
        ("devices", "Device", reads.computers),
        ("mobile-devices", "Phone", reads.phones),
    ):
        if p.repeats(report):
            found, names = things()
            said = "No longer theirs in Intune" if report == "devices" else "Removed from the mailbox"
            out += steps(report, area, found, names.get, lambda n, w=said: f"{w}: {n}")
    return out


def record(p: Person) -> Record:
    """What was done on the account since shortly before sign-in was blocked, or in the last 30 days while it's still
    allowed."""
    reads = _Reads(p)
    switches = _sign_in_steps(reads)
    blocked = switches[-1][0] if switches and not p.enabled and not switches[-1][1] else None
    start = (blocked.earliest if blocked else p.end) - LEAD_UP
    out = Record()
    log = None
    if p.repeats("admin-activity"):
        out.logged = events.coverage(p.snap.conn, p.snap.tenant["id"], "audits").detailed_from is not None
        log = _Log(p, start) if out.logged else None
    else:
        out.closed = CLOSED

    for step, allowed in switches:
        told = log.told(step, lambda e, a=allowed: e.enabled is a) if log else step
        out.steps.append(told)
        if step is blocked:
            out.blocked = told
    out.steps += _password_steps(reads, log)
    out.steps += [
        Happening(e.at, "admin-activity", "Signed out everywhere", "", "Sign-in", who=e.by)
        for e in (log.found if log else ())
        if e.activity in SIGN_OUT
    ]
    out.steps += _removed(p, reads, log)
    if p.repeats("mailboxes"):
        out.steps += _mailbox_steps(reads)
    if any(not p.repeats(r) for r in ("licences", "admins", "mfa", "devices", "mobile-devices", "mailboxes")):
        out.closed = CLOSED
    out.steps = [s for s in out.steps if s.latest >= start]
    if last := last_sign_in(p.user):
        out.steps.append(Happening(last, "all-users", LAST_SIGN_IN, "", "Sign-in"))
    out.steps.sort(key=lambda s: s.at)
    return out
