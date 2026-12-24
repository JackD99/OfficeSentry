"""What the audit log add-on reads that's worth an alert (``audit_alerts.py`` sends them).

``reading.py`` hands each record it stores for the first time to a ``Watch``, and after every six hours of feed read
has it ``save`` what those call for in the ``ledger``, before the feed's position moves on. A read that was cut short
is read again, records already stored included, and the ledger keeps each alert once however often that happens:

* ``forwarding``: mail forwarding set on a mailbox, or an inbox or mail flow rule created or changed that
  forwards, redirects or copies mail elsewhere, deletes it, or moves it where nobody looks;
* ``mass_delete``: one person deleting ``operations.MASS_DELETE`` (100) or more files in a clock hour, counted as
  the report counts them. Within ``AGAIN`` of it, once more when they've deleted more files since than it said;
* ``mailbox_opened``: an admin opening someone else's mailbox. Once per admin and mailbox, and again only after
  a day in which that admin didn't open it;
* ``audit_off``: the audit log or mailbox auditing turned off, or a mailbox or account excluded from it;
* ``mailbox_export``: a copy of a mailbox requested;
* ``malware``: Microsoft found malware in a file;
* ``anyone_link``: an Anyone link created (off by default, since some clients share that way on purpose).

``high`` ones are sent straight away and ``medium`` ones with the night's message. Forwarding is ``medium`` only when
every address is one of the client's own mailboxes: a contact or a guest looks like someone inside. A rule that
deletes or moves mail is ``high`` when it looks like a hacked mailbox's.

A record more than ``MAX_AGE_DAYS`` old when it's first read (a client that couldn't be read for a while) isn't
alerted; the report lists it. Nothing here reads Microsoft or sends anything.
"""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime, timedelta
from functools import cached_property

from .. import events, mailflow, store
from . import operations
from .ledger import Alert, last_about, save

MAX_AGE_DAYS = 7
AGAIN = timedelta(hours=24)  # without another of the same before it counts as new
# The alerts an admin can choose under Settings → Alerts, as offered there.
KINDS = {
    "forwarding": "Mail forwarding is set, or an inbox rule forwards, deletes or hides mail",
    "mass_delete": "Someone deletes 100 or more files within an hour",
    "mailbox_opened": "An admin opens someone else's mailbox",
    "audit_off": "The audit log is turned off, or a mailbox is excluded from it",
    "mailbox_export": "A copy of a mailbox is requested",
    "malware": "Microsoft finds malware in a file",
    "anyone_link": "An Anyone link is created",
}
OFF_BY_DEFAULT = ("anyone_link",)
# Those that can be worth telling someone about before the night: without one of them ticked, nothing is read by day.
URGENT = frozenset({"forwarding", "mass_delete", "audit_off", "mailbox_export", "malware"})
# Short names beside each one in Teams and Slack.
LABELS = {
    "forwarding": "Forwarding",
    "mass_delete": "Mass delete",
    "mailbox_opened": "Mailbox opened",
    "audit_off": "Auditing",
    "mailbox_export": "Mailbox export",
    "malware": "Malware",
    "anyone_link": "Anyone link",
}
# operations.attention's reasons, as the kind they alert as and the severity they start from (``Watch._severity``).
REASONS = {
    operations.FORWARDING_SET: ("forwarding", "high"),
    operations.RULE_FORWARDS_MAIL: ("forwarding", "high"),
    operations.RULE_DELETES_MAIL: ("forwarding", "medium"),
    operations.RULE_HIDES_MAIL: ("forwarding", "medium"),
    operations.ADMIN_OPENED: ("mailbox_opened", "medium"),
    operations.AUDIT_OFF: ("audit_off", "high"),
    operations.AUDIT_BYPASS: ("audit_off", "high"),
    operations.MAILBOX_AUDIT_OFF: ("audit_off", "high"),
    operations.MAILBOX_EXPORT: ("mailbox_export", "high"),
    operations.MALWARE: ("malware", "high"),
    operations.ANYONE_LINK: ("anyone_link", "medium"),
}


def _iso(ts: int) -> str:
    return _at(ts).strftime("%Y-%m-%dT%H:%M:%SZ")


def _at(ts: int) -> datetime:
    return datetime.fromtimestamp(ts, UTC)


def _ts(value: str) -> int:
    return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())


def _about(a: events.Activity) -> str:
    owner, item = a.owner, a.object
    if owner and item and item.lower() != owner.lower():
        return f" on {owner}: {item}"
    if owner or item:
        return f" on {owner}" if owner else f": {item}"
    return ""


def text(a: events.Activity, kind: str) -> str:
    """One line for a record: what happened and to what."""
    if kind == "audit_off":  # "Audit log settings changed" undersells it: say what the change did
        return a.attention.rstrip(".") + (f": {a.object}" if a.object else "")
    return operations.label(a.operation) + _about(a)


class Watch:
    """Collects what a read stores for the first time, keeping only what could alert."""

    def __init__(self, conn, tenant_id: int, now: datetime):
        self.conn, self.tenant_id, self.now = conn, tenant_id, now
        self.floor = int((now - timedelta(days=MAX_AGE_DAYS)).timestamp())
        self._clear()

    def _clear(self) -> None:
        self.single: list[Alert] = []
        self.deleted: dict[str, list[events.Activity]] = {}  # who: their deletes just read
        self.opened: dict[tuple[str, str], list[events.Activity]] = {}  # (admin, mailbox): records just read

    def __call__(self, a: events.Activity) -> None:
        if a.ts < self.floor:
            return
        if a.operation.lower() in operations.DELETES:
            self.deleted.setdefault(a.actor.lower(), []).append(dataclasses.replace(a, record=None))
        reason = REASONS.get(a.attention)
        if reason is None:
            return
        kind, severity = reason
        if kind == "mailbox_opened":
            about = (a.actor.lower(), (a.owner or a.object).lower())
            self.opened.setdefault(about, []).append(dataclasses.replace(a, record=None))
            return
        if kind == "forwarding":
            severity = self._severity(a)
        about = ""
        if kind == "malware" and operations.by_a_person(a.record or {}):
            about = f"{a.actor.lower()}|{operations.site(a.record or {})}"  # theirs on one site go on one line
        self.single.append(
            Alert(f"record:{a.id}", kind, severity, text(a, kind), a.actor, _iso(a.ts), a.summary, a.ip, about)
        )

    @cached_property
    def _inside(self) -> set[str]:
        """The addresses of the client's own mailboxes, from its last collection."""
        run = store.latest_run(self.conn, self.tenant_id, "mailboxes")
        rows = store.run_objects(self.conn, run["id"], "mailbox") if run else []
        return {
            address
            for m in rows
            for address in (
                mailflow.smtp_address(m.get("PrimarySmtpAddress")),
                mailflow.smtp_address(m.get("UserPrincipalName")),
            )
            if address
        }

    def _severity(self, a: events.Activity) -> str:
        """How soon someone should hear about forwarding or a rule."""
        record = a.record or {}
        if a.attention in (operations.FORWARDING_SET, operations.RULE_FORWARDS_MAIL):
            to = operations.sends_to(record)
            if not to or not all(address and address in self._inside for address in to):
                return "high"
        if a.attention != operations.FORWARDING_SET and (operations.buries(record) or operations.looks_hacked(record)):
            return "high"
        return "medium"

    def save(self) -> int:
        """Put what the records read since the last time call for in the ledger. Returns how many were new."""
        found = [*self.single, *self._mass_deletes(), *self._mailboxes()]
        n = save(self.conn, self.tenant_id, found, self.now)
        self._clear()
        return n

    def _between(self, start: int, end: int, who: str) -> list[events.Activity]:
        rows = events.activity_between(self.conn, self.tenant_id, _at(start), _at(end), people={who})
        return [a for a in rows if a.actor.lower() == who]

    def _mass_deletes(self) -> list[Alert]:
        out = []
        for who, new in self.deleted.items():
            first = min(a.ts for a in new)
            last = max(a.ts for a in new)
            start = first - first % 3600
            told = last_about(self.conn, self.tenant_id, "mass_delete", who, _at(first) - AGAIN, _at(last) + AGAIN)
            if told is not None:
                start = min(start, _ts(told["started_at"]))
                last = max(last, _ts(told["happened_at"]))
            # Each hour's deletes, from a little before it, since one delete may be logged twice minutes apart.
            end = last - last % 3600 + 3599
            mine = operations.deletes(self._between(start - operations.SAME_DELETE, end, who))
            mine = [a for a in mine if a.ts >= start]
            hours = operations.delete_hours(mine)
            if told is not None:
                if len(mine) - told["n"] <= told["n"]:
                    continue
                n, since = len(mine), start
                actor = mine[-1].actor
                said = f"{actor} has deleted {n:,} files since {_iso(since)[:16].replace('T', ' ')} UTC"
                detail = f"{n - told['n']:,} more since the last alert"
            else:
                over = [h for (h, _), count in hours.items() if count >= operations.MASS_DELETE]
                if not over:
                    continue
                since = min(over)  # everything from that hour on, so what's told about next time is what's new
                mine = [a for a in mine if a.ts >= since]
                n, actor = len(mine), mine[-1].actor
                if n == sum(1 for a in mine if a.ts < since + 3600):
                    said = f"{actor} deleted {n:,} files within an hour"
                    detail = f"{_iso(since)[11:16]} to {_iso(since + 3600)[11:16]} UTC"
                else:
                    said = f"{actor} deleted {n:,} files within {(mine[-1].ts - since) // 3600 + 1} hours"
                    detail = f"From {_iso(since)[:16].replace('T', ' ')} UTC"
            out.append(
                Alert(
                    f"mass:{who}:{since}:{n}",
                    "mass_delete",
                    "high",
                    said,
                    actor,
                    _iso(mine[-1].ts),
                    detail,
                    about=who,
                    n=n,
                    started=_iso(since),
                )
            )
        return out

    def _mailboxes(self) -> list[Alert]:
        out = []
        day = int(AGAIN.total_seconds())
        for (who, mailbox), new in self.opened.items():
            fresh = {a.id for a in new}
            first = min(new, key=lambda a: (a.ts, a.id))
            about = f"{who}|{mailbox}"
            # The feed is read newest first, so a later visit may have been alerted before this one was read.
            if last_about(self.conn, self.tenant_id, "mailbox_opened", about, _at(first.ts - day), _at(first.ts + day)):
                continue
            earlier = any(
                a.id not in fresh
                and a.attention == operations.ADMIN_OPENED
                and (a.owner or a.object).lower() == mailbox
                for a in self._between(first.ts - day, max(a.ts for a in new), who)
            )
            if earlier:
                continue
            out.append(
                Alert(
                    f"mailbox:{who}:{mailbox}:{first.ts}",
                    "mailbox_opened",
                    "medium",
                    f"{first.owner or first.object}'s mailbox opened by {first.actor}",
                    first.actor,
                    _iso(first.ts),
                    f"{len(new):,} records, as an admin" if len(new) > 1 else "As an admin",
                    first.ip,
                    about,
                )
            )
        return out
