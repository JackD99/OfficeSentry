"""What one run of the audit log add-on's collection read that's worth an alert (``audit_alerts.py`` posts them).

The collector hands each record it stores for the first time (``events.add_activity``'s ``noted``) to a ``Watch``.
At the end of the run ``found()`` turns them into ``Alert``s, which the run keeps as its ``audit_alert`` objects.
So each is posted once, by the run that first read it, however late Microsoft delivered it:

* ``forwarding``: mail forwarding set on a mailbox, or an inbox or mail flow rule created or changed that
  forwards, redirects or copies mail elsewhere, or deletes it;
* ``mass_delete``: one person deleting ``operations.MASS_DELETE`` (100) or more files in a clock hour, counted as
  the report counts them. The run whose records take that hour past 100 alerts it; records of the same hour read
  later don't alert it again;
* ``mailbox_opened``: an admin opening someone else's mailbox. Once per admin and mailbox, and again only after
  a day in which that admin didn't open it;
* ``audit_off``: the audit log or mailbox auditing turned off, or a mailbox or account excluded from it;
* ``mailbox_export``: a copy of a mailbox requested;
* ``malware``: Microsoft found malware in a file;
* ``anyone_link``: an Anyone link created (off by default, since some clients share that way on purpose).

A record more than ``MAX_AGE_DAYS`` old when it's first read (a client that couldn't be read for a while) isn't
alerted; the report lists it. Nothing here reads Microsoft or sends anything.
"""

from __future__ import annotations

import dataclasses
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from .. import events
from . import operations

MAX_AGE_DAYS = 7
MAX_ALERTS = 100  # kept per run, worst first; a message lists the first few and says how many more
REPEAT_AFTER = 24 * 3600  # seconds without an admin opening a mailbox before it alerts again
# The alerts an admin can choose under Settings → Alerts, as offered there.
KINDS = {
    "forwarding": "Mail forwarding is set, or an inbox rule forwards or deletes mail",
    "mass_delete": "Someone deletes 100 or more files within an hour",
    "mailbox_opened": "An admin opens someone else's mailbox",
    "audit_off": "The audit log is turned off, or a mailbox is excluded from it",
    "mailbox_export": "A copy of a mailbox is requested",
    "malware": "Microsoft finds malware in a file",
    "anyone_link": "An Anyone link is created",
}
OFF_BY_DEFAULT = ("anyone_link",)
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
# operations.attention's reasons, as the kind and severity they alert as.
REASONS = {
    operations.FORWARDING_SET: ("forwarding", "high"),
    operations.RULE_FORWARDS_MAIL: ("forwarding", "high"),
    operations.RULE_DELETES_MAIL: ("forwarding", "medium"),
    operations.ADMIN_OPENED: ("mailbox_opened", "medium"),
    operations.AUDIT_OFF: ("audit_off", "high"),
    operations.AUDIT_BYPASS: ("audit_off", "high"),
    operations.MAILBOX_AUDIT_OFF: ("audit_off", "high"),
    operations.MAILBOX_EXPORT: ("mailbox_export", "high"),
    operations.MALWARE: ("malware", "high"),
    operations.ANYONE_LINK: ("anyone_link", "medium"),
}
_RANK = {"high": 0, "medium": 1}


@dataclass
class Alert:
    key: str  # the same however often it's read: "record:<id>", "mass:<who>:<hour>", "mailbox:<who>:<mailbox>:<ts>"
    kind: str  # a KINDS key
    severity: str
    text: str  # "Inbox rule created on jo@contoso.com: Move it"
    actor: str
    time: str  # when it happened (UTC, ISO)
    detail: str = ""  # what a rule does, where forwarding goes, how many records
    ip: str = ""

    def to_object(self) -> tuple[str, dict]:
        return self.key, dataclasses.asdict(self)


def _iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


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
    """Collects what a run stores for the first time, keeping only what could alert."""

    def __init__(self, now: datetime):
        self.now = now
        self.floor = int((now - timedelta(days=MAX_AGE_DAYS)).timestamp())
        self.single: list[events.Activity] = []
        self.deleted: dict[str, list[events.Activity]] = {}  # who: their deletes first read in this run
        self.opened: dict[tuple[str, str], list[events.Activity]] = {}  # (admin, mailbox): records first read

    def __call__(self, a: events.Activity) -> None:
        if a.ts < self.floor:
            return
        light = dataclasses.replace(a, record=None)
        if a.operation.lower() in operations.DELETES:
            self.deleted.setdefault(a.actor.lower(), []).append(light)
        reason = REASONS.get(a.attention)
        if reason is None:
            return
        if reason[0] == "mailbox_opened":
            self.opened.setdefault((a.actor.lower(), (a.owner or a.object).lower()), []).append(light)
        else:
            self.single.append(light)

    def found(self, conn, tenant_id: int) -> list[Alert]:
        """Every alert this run's records call for, worst and then oldest first, at most ``MAX_ALERTS``."""
        out = []
        for a in self.single:
            kind, severity = REASONS[a.attention]
            out.append(Alert(f"record:{a.id}", kind, severity, text(a, kind), a.actor, _iso(a.ts), a.summary, a.ip))
        out += self._mass_deletes(conn, tenant_id)
        out += self._mailboxes(conn, tenant_id)
        out.sort(key=lambda x: (_RANK.get(x.severity, 2), x.time, x.key))
        return out[:MAX_ALERTS]

    def _mass_deletes(self, conn, tenant_id: int) -> list[Alert]:
        out = []
        for who, new in self.deleted.items():
            fresh = {a.id for a in new}
            hours = sorted({a.ts - a.ts % 3600 for a in new})
            # Each hour's deletes, from a little before it, since one delete may be logged twice minutes apart.
            start = datetime.fromtimestamp(hours[0] - operations.SAME_DELETE, UTC)
            end = datetime.fromtimestamp(hours[-1] + 3599, UTC)
            mine = [
                a for a in events.activity_between(conn, tenant_id, start, end, people={who}) if a.actor.lower() == who
            ]
            counted = operations.delete_hours(mine)
            before = operations.delete_hours(a for a in mine if a.id not in fresh)
            for hour in hours:
                n = sum(v for (h, actor), v in counted.items() if h == hour and actor.lower() == who)
                had = sum(v for (h, actor), v in before.items() if h == hour and actor.lower() == who)
                if n >= operations.MASS_DELETE > had:
                    actor = next(a.actor for a in new if a.ts - a.ts % 3600 == hour)
                    out.append(
                        Alert(
                            f"mass:{who}:{hour}",
                            "mass_delete",
                            "high",
                            f"{actor} deleted {n:,} files within an hour",
                            actor,
                            _iso(hour),
                            f"{_iso(hour)[11:16]} to {_iso(hour + 3600)[11:16]} UTC",
                        )
                    )
        return out

    def _mailboxes(self, conn, tenant_id: int) -> list[Alert]:
        out = []
        for (who, mailbox), new in self.opened.items():
            fresh = {a.id for a in new}
            first = min(new, key=lambda a: (a.ts, a.id))
            start = datetime.fromtimestamp(first.ts - REPEAT_AFTER, UTC)
            end = datetime.fromtimestamp(max(a.ts for a in new), UTC)
            earlier = any(
                a.id not in fresh
                and a.attention == operations.ADMIN_OPENED
                and (a.owner or a.object).lower() == mailbox
                and a.actor.lower() == who
                for a in events.activity_between(conn, tenant_id, start, end, people={who})
            )
            if earlier:
                continue
            shown = first.owner or first.object
            out.append(
                Alert(
                    f"mailbox:{who}:{mailbox}:{first.ts}",
                    "mailbox_opened",
                    "medium",
                    f"{shown}'s mailbox opened by {first.actor}",
                    first.actor,
                    _iso(first.ts),
                    f"{len(new):,} records, as an admin" if len(new) > 1 else "As an admin",
                    first.ip,
                )
            )
        return out
