"""Tickets in the MSP's own PSA for the Office Sentry alerts they choose: what Autotask, ConnectWise PSA and HaloPSA
share, so all three behave alike. Each is a ``Desk`` (``autotask.py``, ``connectwise.py``, ``halopsa.py``) that says how
to sign in, which ticket fields there are and how a ticket and a note are sent; ``register`` adds it here
(``desks``) and as an alert destination.

An admin connects one under its own settings page (``web/ticketing.py``). Its keys are encrypted and never shown again:
Autotask's with the vault, the others' to the worker alone (``Desk.sealed``, ``outside_services.py``), which then does
what a button on the page asks for. Checking the connection (``Desk.check``) reads the choices for the ticket fields
and the companies, which the admin matches to clients (``<key>_companies``).

Every alert goes to each ready alert destination (``alerts.deliver``), and a desk is one (``_ready``, ``_send``). It
creates one ticket for an alert in the client's company, or in the MSP's own company for Office Sentry's own problems
(and, if chosen, for clients without a company), with the priority chosen for the alert's worst severity. The title only
counts (``title``), because it shows wherever the ticket does. The alert's text and items and the link back go in the
ticket, or in a hidden note on it where nothing hides a ticket's own text (``Desk.details_in_note``), or only the link
if the admin prefers. While a ticket made for an alert's key is open here,
the same alert doesn't make another one (system alerts repeat daily while a problem lasts); the alert that clears it
(``Message.resolves``) adds a note to that ticket and closes it here, never in the PSA. A collection failure is the
exception: it's only alerted when a collection that worked fails, so it always makes a ticket. A ticket the PSA didn't
answer, or refused for a reason that can pass (``TicketError.retry``), is tried again by the worker (``retry_due``,
``RETRY_AFTER``).

A ticket in the wrong company shows one client's problems to another, so a match is never a guess: a name that looks
right is offered and saved only when somebody ticks it. Each try looks up the match again, and reads the company from
the PSA: when it's gone, inactive or has another name than when it was matched, the ticket is held (``HELD``) until
somebody confirms the match. Tickets already made in a company that turned out wrong are listed (``elsewhere``), and
never changed.

A desk's tables are ``<key>_companies``, ``<key>_company_list`` and ``<key>_tickets`` (migrations 0056 and 0087), with
the same columns for each. Nothing here reads or writes a client's Microsoft 365 tenant.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from . import alerts, client_settings, once, outside_services
from .crypto import Vault
from .db import audit, iso, transaction, utcnow
from .findings import said
from .severity import PROBLEMS
from .text import duration, nouns, one_line, plural

DESCRIPTION_MAX = 8000
ITEMS_LISTED = 50
NAME_MAX = 200  # of a company's name, as it's kept and compared
HELD = "Held: "  # how the error of a ticket starts that waits for somebody to look at its client's match
# How long after each failed try a ticket is sent again; after the last it's left failed on the settings page.
RETRY_AFTER = (timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2), timedelta(hours=8))
MAX_DUE_HOURS = 24 * 30
KEEP_DAYS = 400  # ticket records kept here; the tickets themselves stay in the PSA

# The alerts that can make a ticket, as the settings page offers them (``kind``).
EVENTS = {
    "findings.new": "New findings",
    "activity.changes": "Risky changes in a client's tenant",
    "audit.activity": "Files and mailbox alerts from the audit log",
    "collection.failed": "A collection fails after working last time",
    "system": "Problems with Office Sentry itself (in your own company)",
}
PRIORITY_SEVERITIES = PROBLEMS
_SUFFIXES = re.compile(
    r"\b(the|ltd|limited|llc|llp|lp|inc|incorporated|plc|gmbh|pty|corp|corporation|co|company|bv|sa|ag)\b"
)


class TicketError(outside_services.ServiceError, alerts.AlertError):
    """Why a PSA couldn't be reached or refused, in words for people. Never holds a key. ``retry`` is whether
    trying again later can help (no answer, a limit on requests, a fault on its side)."""

    def within(self, before: str = "", after: str = "", **how) -> TicketError:
        """The same error with words around it, in ``brief`` too."""
        brief = f"{before}{self.brief}{after}" if self.brief else ""
        return type(self)(f"{before}{self}{after}", brief=brief, **how)


@dataclass(frozen=True)
class Field:
    """A ticket field whose choices are read from the PSA."""

    setting: str  # settings key without the desk's: "queue"
    choices: str  # its name in the choices read: "queueID"
    label: str
    required: str = ""  # what's missing until it's chosen, in words ("a ticket status"); empty when it's optional
    within: str = ""  # the setting whose choice decides which of these there are: a board's statuses


@dataclass(frozen=True)
class Credential:
    """What an admin types to connect."""

    field: str  # its name in the form
    setting: str  # settings key without the desk's, and without the "_enc" a secret one ends in (``stored``)
    label: str
    secret: bool = False
    hint: str = ""
    placeholder: str = ""
    optional: bool = False
    # It says which PSA account this is: when it changes, the keys are typed again, so a saved one is never sent
    # to a new address, and the matches and choices read from the old account are forgotten.
    account: bool = False

    @property
    def stored(self) -> str:
        return f"{self.setting}_enc" if self.secret else self.setting


@dataclass
class Checked:
    """What a check of the connection read."""

    companies: int
    queues: int


def clean(value, limit: int) -> str:
    text = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", str(value or "")).strip()
    return text if len(text) <= limit else text[: limit - 1] + "…"


def default_choice(values: list, *labels: str) -> str:
    """The choice whose label is one of ``labels``, else the PSA's default, as a setting value."""
    for label in labels:
        for value, name, _ in values:
            if name.strip().lower() == label:
                return str(value)
    return next((str(value) for value, _, default in values if default), "")


def _normalised(name: str) -> str:
    text = re.sub(r"[^a-z0-9 ]+", " ", name.lower().replace("&", " and "))
    return " ".join(_SUFFIXES.sub(" ", text).split())


def kind(event: str) -> str | None:
    """Which EVENTS choice an alert falls under."""
    if event.startswith(("system.", "security.")) or event == "certificate.expiry":
        return "system"
    if event == "collection.recovered":
        return "collection.failed"
    return event if event in EVENTS else None


def priority_severity(message: alerts.Message) -> str:
    """Which of PRIORITY_SEVERITIES sets the ticket's priority: the alert's severity (its worst item's), low for
    one that says nothing is wrong."""
    if message.severity in PRIORITY_SEVERITIES:
        return message.severity
    return "low" if message.severity == alerts.INFO else "medium"


def title(message: alerts.Message) -> str:
    """The ticket's title: whose it is and how many, never what. An alert's own title can be the event itself, with the
    names in it."""
    if message.event == "test":
        return message.title
    who = message.tenant["name"] if message.tenant else "Office Sentry"
    chosen, many = kind(message.event), max(message.total, 1)
    if message.event == "certificate.expiry":
        what = "a certificate to renew"
    elif message.event.startswith("security."):
        what = f"{plural(many, 'security alert')} to check"
    elif chosen == "findings.new":
        what = plural(many, "new finding")
    elif chosen == "activity.changes":
        what = f"{plural(many, 'change')} to check"
    elif chosen == "audit.activity":
        what = f"{plural(many, 'file or mailbox alert')} to check"
    elif chosen == "collection.failed":
        what = "a collection failed"
    else:
        what = f"{plural(many, 'problem')} to check"
    return one_line(f"{who}: {what}")


def link_only(message: alerts.Message, details: str = "there, not in this ticket") -> str:
    """A ticket's text that says nothing about the alert but where to read it."""
    what = f"Office Sentry has something for you to check. The details are {details}."
    return f"{what}\n\n{message.button}: {message.link}\n\nCreated by Office Sentry."


def same_name(a: str, b: str) -> bool:
    """Whether a client and a company are called the same, but for capitals and spaces."""
    return one_line(a).casefold() == one_line(b).casefold()


def description(message: alerts.Message) -> str:
    """The ticket's text, plain: the alert's sentence, the link back, then its items."""
    items = message.items
    lines = [clean(message.text, 2000), "", f"{message.button}: {message.link}"]
    if items:
        lines.append("")
    for item in items[:ITEMS_LISTED]:
        if item.data.get("check"):  # a finding: what was found, never the check's title in its place
            found = said(item.data["check"], item.subject, item.detail)
            lines += ["- " + clean(f"{item.severity.capitalize()}: {found}", 400), "  Check: " + clean(item.title, 200)]
            continue
        head = f"{(item.label or item.severity or '').capitalize()}: {item.title}"
        lines.append("- " + clean(head + (f" ({item.subject})" if item.subject else ""), 400))
        if item.detail:
            lines.append("  " + clean(item.detail, 400))
    if message.total > ITEMS_LISTED:
        lines.append(f"- and {message.total - ITEMS_LISTED:,} more in Office Sentry")
    lines += ["", "Created by Office Sentry."]
    text = "\n".join(lines)
    return text if len(text) <= DESCRIPTION_MAX else text[: DESCRIPTION_MAX - 1] + "…"


def note_title(message: alerts.Message) -> str:
    who = message.tenant["name"] if message.tenant else "Office Sentry"
    return one_line(f"{who}: the problem has cleared")


def note_text(message: alerts.Message, details: bool = True) -> str:
    """The note on a ticket whose problem has cleared."""
    what = clean(message.text, 2000) if details else "The problem this ticket is about has cleared."
    return f"{what}\n\n{message.button}: {message.link}\n\nAdded by Office Sentry."


def is_over(conn, key: str | None) -> bool:
    """Whether the problem an alert's key names is known to be over, for the alerts something clears
    (``Message.resolves``). A desk isn't told while its tickets are off or it waits for an answer, and the recovery
    alert is optional."""
    from . import system_alerts  # which reaches this module by way of the worker

    what, _, which = (key or "").partition(":")
    if what == "system":
        return which in system_alerts.LABELS and which not in system_alerts.states(conn)
    if what == "collection":
        tenant_id, _, collector = which.partition(":")
        last = conn.execute(
            "SELECT status FROM runs WHERE tenant_id = ? AND collector = ?"
            " AND status IN ('succeeded', 'partial', 'failed') ORDER BY id DESC LIMIT 1",
            (tenant_id, collector),
        ).fetchone()
        return last is not None and last["status"] != "failed"
    return False


class Desk:
    """One PSA. A subclass fills in the names and the methods under "What each one does its own way"."""

    key = ""  # in settings, tables, the audit log and the page's address
    name = ""  # in a sentence: "Autotask"
    title = ""  # the settings page's: "Autotask PSA"
    company = "company"  # what it calls the organisations tickets are for
    queue_word = "queue"  # what ``Checked.queues`` counts
    error: type[TicketError] = TicketError
    credentials: tuple[Credential, ...] = ()
    keys_word = ""  # its keys in a sentence: "secret and tracking identifier"
    fields: tuple[Field, ...] = ()
    own_company_id: int | None = None  # the MSP's own company, where it's the same in every account
    title_max = 255
    details_in_note = False  # nothing hides a ticket's own text there, so the details go in a hidden note
    sealed = False  # its keys are kept by ``outside_services``, for the worker alone
    revoke: tuple[str, ...] = ()  # how to replace its keys, for the checklist after a break-in (when ``sealed``)
    untried = False  # built from the vendor's documentation, and not yet used on a real account

    # -- Settings ------------------------------------------------------------

    @property
    def defaults(self) -> dict[str, str]:
        found = {
            "enabled": "0",
            **{c.stored: "" for c in self.credentials if not (self.sealed and c.secret)},
            "checked_at": "",
            # JSON: {field: [[value, label, is_default], ...]} for the ticket fields, "priority" and any other.
            "choices": "",
            "events": ",".join(EVENTS),
            "min_severity": "high",
            **{f.setting: "" for f in self.fields},
            **{f"priority_{s}": "" for s in PRIORITY_SEVERITIES},
            # Hours from now for the ticket's due date; empty leaves it to the PSA.
            "due_hours": "",
            # A client without a company: "own" files its tickets in the MSP's company, "skip" makes none.
            "unmapped": "own",
            # What a ticket says: "all" the alert does, or a "link" to it.
            "text": "all",
        }
        if self.own_company_id is None:
            found["own_company"] = ""
        return {f"{self.key}.{k}": v for k, v in found.items()}

    @property
    def encrypted_keys(self) -> tuple[str, ...]:
        """Settings encrypted with the vault; rotate-keys re-encrypts them (__main__.ENCRYPTED_SETTINGS)."""
        return () if self.sealed else tuple(f"{self.key}.{c.stored}" for c in self.credentials if c.secret)

    @property
    def client_keys(self) -> tuple[str, ...]:
        """The settings a client may have its own value for (client_settings.py)."""
        return tuple(k for k in client_settings.TICKET_KEYS if k.startswith(f"{self.key}."))

    @property
    def client_fields(self) -> tuple[Field, ...]:
        """The ticket fields a client may have its own choice for: not one that decides what others can be."""
        parents = {f.within for f in self.fields}
        return tuple(f for f in self.fields if f.setting not in parents)

    @property
    def client_choices(self) -> dict[str, str]:
        """The settings a client may differ in whose value is one of the PSA's own choices, and which list it's from."""
        return {f"{self.key}.{f.setting}": f.choices for f in self.client_fields} | {
            f"{self.key}.priority_{p}": "priority" for p in PRIORITY_SEVERITIES
        }

    @property
    def endpoint(self) -> str:
        return f"{self.key}.settings"

    @property
    def a_company(self) -> str:
        """One of its companies in a sentence: "an Autotask company"."""
        return f"{'an' if self.name[0] in 'AEIOU' else 'a'} {self.name} {self.company}"

    @property
    def account_settings(self) -> tuple[str, ...]:
        """The settings that say which of the PSA's accounts this is."""
        return tuple(f"{self.key}.{c.stored}" for c in self.credentials if c.account and not c.secret)

    def settings(self, conn, tenant_id: int | None = None) -> dict:
        """The settings for all clients or, for a ticket about one client, with its own, or its groups',
        over them (``client_settings``)."""
        defaults = self.defaults
        keys = tuple(defaults)
        rows = conn.execute(f"SELECT key, value FROM settings WHERE key IN ({','.join('?' * len(keys))})", keys)
        found = {**defaults, **{r["key"]: r["value"] for r in rows}}
        if tenant_id is not None:
            for layer in client_settings.layers(conn, tenant_id, self.client_keys):
                found |= self._usable(layer, found)
        if self.sealed:  # whether each key is there, never what it is
            there = outside_services.saved(conn, self.key, self.address(found))
            found |= {f"{self.key}.{c.stored}": "saved" for c in self.credentials if c.secret and c.field in there}
        return found

    def _usable(self, own: dict[str, str], everyone: dict) -> dict[str, str]:
        """A client's own values that still mean something. A choice the PSA no longer offers would have every ticket
        refused, so that field follows its groups', or the one for all clients, again."""
        found, lists = self.choices(everyone), self.client_choices
        optional = {f"{self.key}.{f.setting}" for f in self.fields if not f.required}
        out = {}
        for key, value in own.items():
            if key in lists:
                offered = any(str(v) == value for v, _, _ in found.get(lists[key], []))
                if not (offered or (value == "" and key in optional)):
                    continue
            elif key == f"{self.key}.due_hours" and value and not value.isdecimal():
                continue
            elif key == f"{self.key}.events":
                # Problems with Office Sentry itself aren't about a client, though one can name it.
                kept = {k for k in value.split(",") if k in EVENTS and k != "system"}
                kept |= {"system"} & self.chosen_events(everyone)
                value = ",".join(k for k in EVENTS if k in kept)
            out[key] = value
        return out

    def save_settings(self, conn, values: dict) -> None:
        defaults = self.defaults
        for key, value in values.items():
            if key not in defaults:
                raise KeyError(key)
            conn.execute(
                "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (key, value),
            )

    def choices(self, s: dict) -> dict[str, list]:
        try:
            return json.loads(s.get(f"{self.key}.choices") or "{}")
        except ValueError:
            return {}

    def chosen_events(self, s: dict) -> set[str]:
        return {k for k in (s.get(f"{self.key}.events") or "").split(",") if k in EVENTS}

    def credentials_saved(self, s: dict) -> bool:
        return all(s.get(f"{self.key}.{c.stored}") for c in self.credentials if not c.optional)

    def connected(self, s: dict) -> bool:
        """The connection is saved and was checked."""
        return self.credentials_saved(s) and bool(s.get(f"{self.key}.checked_at"))

    def remember_account(self, s: dict, on: bool) -> dict[str, str]:
        """The settings that keep which account the matches here are from, before the connection changes, for a PSA
        that's asked about (``unsure_account``). ``on``: whether tickets should be on once that's answered."""
        return {}

    @property
    def blank_choices(self) -> dict[str, str]:
        """The ticket fields, not chosen: another account has its own."""
        names = ["choices", *(f.setting for f in self.fields), *(f"priority_{p}" for p in PRIORITY_SEVERITIES)]
        return {f"{self.key}.{n}": "" for n in names}

    def unsure_account(self, s: dict) -> bool:
        """Whether a person has yet to say if this is the account the matches and tickets here are from. Only asked
        where the PSA doesn't say (``autotask.py``); elsewhere another account is a setting of its own."""
        return False

    def missing(self, s: dict) -> list[str]:
        """What still has to be chosen before tickets can be created, in words."""
        if not self.connected(s):
            return ["the connection (save it, then check it)"]
        if self.unsure_account(s):
            return [f"whether it's the same {self.name} as before"]
        gaps = [f.required for f in self.fields if f.required and not s.get(f"{self.key}.{f.setting}")]
        if not all(s.get(f"{self.key}.priority_{p}") for p in PRIORITY_SEVERITIES):
            gaps.append("a priority for each severity")
        if self.own_company(s) is None:
            gaps.append("your own company")
        return gaps

    def ready(self, s: dict) -> bool:
        return s.get(f"{self.key}.enabled") == "1" and not self.missing(s)

    def forget_check(self) -> dict[str, str]:
        """The settings that go when the connection changes: it's checked again before it's used."""
        return {f"{self.key}.checked_at": ""}

    # -- What each one does its own way ----------------------------------------

    def tidy(self, credential: Credential, typed: str) -> tuple[str, str | None]:
        """What an admin typed for a credential that isn't secret, as it's kept, and why it can't be."""
        return typed, None

    def client_for(self, conn, vault: Vault, s: dict):
        """Signs in as the saved credentials. Raises TicketError."""
        raise NotImplementedError

    def check(self, conn, vault: Vault, s: dict | None = None) -> Checked:
        """Read the ticket choices and the companies, and keep them (``keep``). Raises TicketError."""
        raise NotImplementedError

    def build_ticket(self, s: dict, message: alerts.Message, text: str, now: datetime) -> dict:
        """The ticket for one alert, as the PSA takes it, but for its company (``in_company``)."""
        raise NotImplementedError

    def in_company(self, ticket: dict, company: int) -> dict:
        """A built ticket, for this company."""
        raise NotImplementedError

    def company_now(self, client, company: int) -> str | None:
        """What the company is called in the PSA now; None when it's gone or inactive. Raises TicketError."""
        raise NotImplementedError

    def create_ticket(self, client, ticket: dict) -> tuple[int, str | None]:
        """Send one ticket. Returns its ID and the number people know it by; raises TicketError."""
        raise NotImplementedError

    def with_reference(self, ticket: dict) -> dict:
        """A ticket that's about to be sent, with what ``find_ticket`` looks for if it was recorded without."""
        return ticket

    def find_ticket(self, client, ticket: dict) -> tuple[int, str | None] | None:
        """The ticket an earlier try made, when it got there but its answer didn't get back. Asked before each new try.
        When it raises, the ticket isn't sent again: that could make two."""
        return None

    def add_details(self, client, ticket: dict, ticket_id: int, details: str, again: bool) -> None:
        """Add a ticket's details as a hidden note (``details_in_note``). ``again``: it may be there from an earlier
        try. Raises TicketError."""
        raise NotImplementedError

    def add_note(self, client, s: dict, ticket_id: int, title: str, text: str) -> None:
        """Add the note that says a ticket's problem has cleared. Raises TicketError."""
        raise NotImplementedError

    def ticket_link(self, s: dict, ticket_id: int | None) -> str | None:
        """Opens the ticket in the PSA."""
        raise NotImplementedError

    def address(self, s: dict) -> str:
        """Where it's connected to, as the page shows it."""
        raise NotImplementedError

    # -- Checking the connection -------------------------------------------------

    def keep(self, conn, s: dict, found: dict[str, list], companies: list[tuple], values: dict, queues: int) -> Checked:
        """Keep what a check read, and fill in what nobody chose yet: a priority for each severity."""
        values = {
            f"{self.key}.choices": json.dumps(found, separators=(",", ":")),
            f"{self.key}.checked_at": utcnow(),
        } | values
        for severity in PRIORITY_SEVERITIES:
            if not s[f"{self.key}.priority_{severity}"]:
                values[f"{self.key}.priority_{severity}"] = self.priority_for(found, severity)
        with transaction(conn):
            self.save_settings(conn, values)
            conn.execute(f"DELETE FROM {self.key}_company_list")
            conn.executemany(
                f"INSERT OR REPLACE INTO {self.key}_company_list (company_id, name, company_type) VALUES (?, ?, ?)",
                companies,
            )
            # A client's company that was deleted or made inactive in the PSA keeps its mapping (and its name), so
            # the page can say so instead of quietly filing tickets elsewhere.
        return Checked(len(companies), queues)

    def priority_for(self, found: dict[str, list], severity: str) -> str:
        """The priority to start with for a severity: the one named like it, else the PSA's default."""
        labels = (severity, "urgent") if severity == "critical" else (severity,)
        return default_choice(found.get("priority", []), *labels)

    def company_list(self, conn) -> list:
        return conn.execute(
            f"SELECT * FROM {self.key}_company_list ORDER BY name COLLATE NOCASE, company_id"
        ).fetchall()

    def mappings(self, conn) -> dict[int, dict]:
        rows = conn.execute(
            f"SELECT m.*, l.company_id IS NOT NULL AS listed, l.name AS name_now FROM {self.key}_companies m"
            f" LEFT JOIN {self.key}_company_list l ON l.company_id = m.company_id"
        )
        return {r["tenant_id"]: dict(r) for r in rows}

    def suggestions(self, conn, tenants) -> dict[int, dict]:
        """A company to offer for each client that has none, where exactly one company's name matches the client's
        once "Ltd", "Inc" and punctuation are left out. Only a guess: Contoso Ltd and Contoso Inc can be two."""
        by_name: dict[str, list] = {}
        for row in self.company_list(conn):
            by_name.setdefault(_normalised(row["name"]), []).append(row)
        mapped = self.mappings(conn)
        found = {}
        for tenant in tenants:
            if tenant["id"] in mapped:
                continue
            matches = by_name.get(_normalised(tenant["name"]), [])
            if len(matches) == 1:
                found[tenant["id"]] = dict(matches[0])
        return found

    def doubts(self, conn, tenant, company: dict) -> list[str]:
        """Why matching this client to this company could be a mistake, in words: something to ask again about."""
        found = []
        if not same_name(tenant["name"], company["name"]):
            found.append(f"It's called {company['name']} in {self.name}, not {tenant['name']}")
        others = conn.execute(
            f"SELECT t.name FROM {self.key}_companies m JOIN tenants t ON t.id = m.tenant_id"
            " WHERE m.company_id = ? AND m.tenant_id <> ? ORDER BY t.name COLLATE NOCASE",
            (company["company_id"], tenant["id"]),
        ).fetchall()
        if others:
            names = ", ".join(r["name"] for r in others)
            found.append(f"It's already matched to {names}, so both clients' tickets would be in one place")
        return found

    def set_company(self, conn, tenant_id: int, company: dict | None, by: str) -> str | None:
        """Match one client to a company (None removes the match). Returns what changed, for the activity log, or None
        when nothing did. Tickets held because of the match are sent again."""
        was = conn.execute(f"SELECT * FROM {self.key}_companies WHERE tenant_id = ?", (tenant_id,)).fetchone()
        before = f"{was['company_name']} (#{was['company_id']})" if was else "none"
        if company is None:
            if was is None:
                return None
            conn.execute(f"DELETE FROM {self.key}_companies WHERE tenant_id = ?", (tenant_id,))
            return f"none, was {before}"
        if was and (was["company_id"], was["company_name"]) == (company["company_id"], company["name"]):
            if was["checked"]:
                return None
            conn.execute(f"UPDATE {self.key}_companies SET checked = 1 WHERE tenant_id = ?", (tenant_id,))
            return f"{before}: looked at, and right"
        conn.execute(
            f"INSERT INTO {self.key}_companies (tenant_id, company_id, company_name, mapped_by, mapped_at, checked)"
            " VALUES (?, ?, ?, ?, ?, 1) ON CONFLICT(tenant_id) DO UPDATE SET company_id = excluded.company_id,"
            " company_name = excluded.company_name, mapped_by = excluded.mapped_by, mapped_at = excluded.mapped_at,"
            " checked = 1",
            (tenant_id, company["company_id"], company["name"], by, utcnow()),
        )
        conn.execute(
            f"UPDATE {self.key}_tickets SET retry_at = ?, attempts = 0 WHERE tenant_id = ? AND ticket_id IS NULL"
            " AND resolved_at IS NULL AND retry_at IS NULL AND substr(error, 1, ?) = ?",
            (utcnow(), tenant_id, len(HELD), HELD),
        )
        return f"{company['name']} (#{company['company_id']}), was {before}"

    def unlike(self, tenant, match: dict | None) -> bool:
        """Whether a client's match has another name and nobody has said that it's right: one saved before a guess had
        to be ticked, or a client renamed since."""
        return bool(match) and not match["checked"] and not same_name(tenant["name"], match["company_name"])

    def waiting(self, conn) -> int:
        """How many tickets wait for a person to look at a client's match."""
        return conn.execute(
            f"SELECT COUNT(*) FROM {self.key}_tickets WHERE ticket_id IS NULL AND resolved_at IS NULL"
            " AND retry_at IS NULL AND substr(error, 1, ?) = ?",
            (len(HELD), HELD),
        ).fetchone()[0]

    def elsewhere(self, conn, s: dict) -> list:
        """Tickets made for a client in a company that isn't its match now, nor the MSP's own: they hold its details,
        and nothing here changes them."""
        return conn.execute(
            f"SELECT k.*, t.name AS tenant_name, l.name AS company_name FROM {self.key}_tickets k"
            f" JOIN tenants t ON t.id = k.tenant_id LEFT JOIN {self.key}_companies m ON m.tenant_id = k.tenant_id"
            f" LEFT JOIN {self.key}_company_list l ON l.company_id = k.company_id"
            " WHERE k.ticket_id IS NOT NULL AND k.old_account = 0 AND k.company_id IS NOT m.company_id"
            " AND k.company_id IS NOT ? ORDER BY k.id DESC LIMIT 200",
            (self.own_company(s),),
        ).fetchall()

    def is_elsewhere(self, conn, s: dict, row) -> bool:
        """Whether a made ticket is in a company that isn't its client's now, nor the MSP's own (``elsewhere``):
        nothing more about the client goes there."""
        if not row["tenant_id"]:
            return False
        return row["company_id"] not in (self.company_for(conn, s, {"id": row["tenant_id"]}), self.own_company(s))

    def forget_account(self, conn) -> None:
        """Another account's companies have other IDs, so a match kept from the last one could file a client's
        ticket under somebody else: forget the matches, the list, the ticket fields clients and groups have of
        their own and the tickets still to be sent."""
        conn.execute(f"DELETE FROM {self.key}_companies")
        conn.execute(f"DELETE FROM {self.key}_company_list")
        keys = tuple(self.client_choices)  # an ID from the last account can be something else in this one
        for table in ("client_settings", "group_settings"):
            conn.execute(f"DELETE FROM {table} WHERE key IN ({','.join('?' * len(keys))})", keys)
        self.leave_tickets(conn)

    def leave_tickets(self, conn) -> None:
        """Every ticket is from another account: its ID says nothing in this one, and none is sent any more."""
        conn.execute(
            f"UPDATE {self.key}_tickets SET old_account = 1, details = NULL, retry_at = NULL,"
            " resolved_at = COALESCE(resolved_at, ?),"
            f" error = CASE WHEN ticket_id IS NULL THEN 'Not sent: {self.name} was connected to another account.'"
            " ELSE error END WHERE resolved_at IS NULL",
            (utcnow(),),
        )
        conn.execute(f"UPDATE {self.key}_tickets SET old_account = 1")

    # -- Tickets -------------------------------------------------------------------

    def own_company(self, s: dict) -> int | None:
        """The MSP's own company, for problems with Office Sentry itself. None until it's chosen."""
        if self.own_company_id is not None:
            return self.own_company_id
        value = s.get(f"{self.key}.own_company") or ""
        return int(value) if value.isdigit() else None

    def company_for(self, conn, s: dict, tenant: dict | None) -> int | None:
        """The client's company, the MSP's own for an alert about Office Sentry itself, or None when the client
        has none and the settings say not to file its tickets in the MSP's company."""
        if tenant is None:
            return self.own_company(s)
        row = conn.execute(
            f"SELECT company_id FROM {self.key}_companies WHERE tenant_id = ?", (tenant["id"],)
        ).fetchone()
        if row is not None:
            return row["company_id"]
        return self.own_company(s) if s.get(f"{self.key}.unmapped") == "own" else None

    def _open_ticket(self, conn, key: str):
        """The ticket made for this alert key that's still open here: created, still being tried, or held."""
        return conn.execute(
            f"SELECT * FROM {self.key}_tickets WHERE alert_key = ? AND resolved_at IS NULL"
            " AND (ticket_id IS NOT NULL OR retry_at IS NOT NULL OR substr(error, 1, ?) = ?) ORDER BY id DESC LIMIT 1",
            (key, len(HELD), HELD),
        ).fetchone()

    def _where(self, conn, client, s: dict, row) -> int:
        """The company a ticket goes to now, by the client's match as it is now. Raises when that isn't certain any
        more: the ticket is held, and never goes to another company instead."""
        settings = f"under Settings, {self.title}"
        tenant = {"id": row["tenant_id"]} if row["tenant_id"] else None
        company = self.company_for(conn, s, tenant)
        if company is None:
            raise self.error(f"{HELD}the client has no {self.name} {self.company} now. Choose one {settings}.")
        if company == self.own_company_id:
            return company
        name = self.company_now(client, company)
        match = conn.execute(
            f"SELECT * FROM {self.key}_companies WHERE tenant_id = ? AND company_id = ?", (row["tenant_id"], company)
        ).fetchone()
        was = match["company_name"] if match else "your own company"
        if name is None:
            raise self.error(
                f"{HELD}{was} (#{company}) isn't an active {self.company} in {self.name} any more. Choose another"
                f" {settings}.",
                brief=f"{HELD}{self.company} #{company} isn't active in {self.name} any more.",
            )
        if match and clean(name, NAME_MAX) != clean(was, NAME_MAX):
            raise self.error(
                f"{HELD}{self.company} #{company} was called {was} when it was matched, and is now {name}. Check the"
                f" connection and confirm the match {settings}.",
                brief=f"{HELD}{self.company} #{company} has another name than when it was matched.",
            )
        return company

    def _arrived(self, client, ticket: dict) -> tuple[int, str | None] | None:
        """``find_ticket``, saying why nothing is sent when that can't be told."""
        try:
            return self.find_ticket(client, ticket)
        except TicketError as exc:
            unknown = "Couldn't look for a ticket an earlier try made, so it wasn't sent again: "
            raise exc.within(unknown, retry=exc.retry) from exc

    def _attempt(self, conn, client, s: dict, row, now: datetime, again: bool = True) -> str:
        """Send one recorded ticket, or what's still missing of it (``again``: it may have been sent before). Returns
        its number; raises TicketError, saying when it's tried again."""
        attempts = row["attempts"] + 1
        ticket, ticket_id, number = json.loads(row["payload"]), row["ticket_id"], row["ticket_number"]
        try:
            if not ticket_id:
                company = self._where(conn, client, s, row)
                if there := self._arrived(client, ticket) if again else None:
                    company, (ticket_id, number) = row["company_id"], there
                else:
                    # Written down first: should the answer be lost, this is where the ticket is and how it's found.
                    ticket = self.with_reference(ticket)
                    if not conn.execute(
                        f"UPDATE {self.key}_tickets SET company_id = ?, payload = ?"
                        " WHERE id = ? AND resolved_at IS NULL",
                        (company, json.dumps(ticket, separators=(",", ":")), row["id"]),
                    ).rowcount:
                        raise self.error("Its alert cleared before it was sent.")
                    ticket_id, number = self.create_ticket(client, self.in_company(ticket, company))
                conn.execute(  # straight away: whatever happens next, this ticket isn't made twice
                    f"UPDATE {self.key}_tickets SET ticket_id = ?, ticket_number = ?, company_id = ?, sent_at = ?"
                    " WHERE id = ?",
                    (ticket_id, number, company, iso(now), row["id"]),
                )
                row = {**row, "company_id": company}
            if row["details"] and self.is_elsewhere(conn, s, row):
                conn.execute(f"UPDATE {self.key}_tickets SET details = NULL WHERE id = ?", (row["id"],))
                raise self.error(
                    f"They weren't sent, because it's under {self.a_company} that isn't the client's match any more."
                )
            if row["details"]:
                self.add_details(client, ticket, ticket_id, row["details"], again)
        except TicketError as exc:
            later = exc.retry and attempts <= len(RETRY_AFTER)
            retry_at = iso(now + RETRY_AFTER[attempts - 1]) if later else None
            missing = "The ticket was created without its details: " if ticket_id else ""
            conn.execute(
                f"UPDATE {self.key}_tickets SET attempts = ?, error = ?, retry_at = ? WHERE id = ?",
                (attempts, f"{missing}{exc}"[:500], retry_at, row["id"]),
            )
            if later:
                again_in = duration(RETRY_AFTER[attempts - 1].total_seconds())
                raise exc.within(missing, f" Trying again in {again_in}.", retry=True) from exc
            raise exc.within(missing) from exc
        conn.execute(
            f"UPDATE {self.key}_tickets SET attempts = ?, details = NULL, error = NULL, retry_at = NULL WHERE id = ?",
            (attempts, row["id"]),
        )
        return number or f"ticket {ticket_id}"

    def _recorded(self, message: alerts.Message) -> str | None:
        """The step of writing down this alert's ticket, apart from the one ``alerts.deliver`` settles once made."""
        return message.step(f"{self.key}:recorded")

    def _record(
        self, conn, message: alerts.Message, ticket: dict, now: datetime, company: int = 0, details: str | None = None
    ) -> int:
        return conn.execute(
            # Waiting for a retry from the start, so a worker that stops before the PSA answers leaves a ticket
            # that's tried again (``retry_due``) and that the same alert finds open.
            f"INSERT INTO {self.key}_tickets (tenant_id, event, alert_key, title, company_id, payload, details,"
            " created_at, retry_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                message.tenant["id"] if message.tenant else None,
                message.event,
                message.key or None,
                clean(title(message), self.title_max),
                company,
                json.dumps(ticket, separators=(",", ":")),
                details,
                iso(now),
                iso(now + RETRY_AFTER[0]),
            ),
        ).lastrowid

    def create(self, conn, vault: Vault, s: dict, message: alerts.Message, now: datetime | None = None) -> str:
        """Record and send the ticket for one alert. Returns the ticket's number; raises AlertError."""
        now = now or datetime.now(UTC)
        if gaps := self.missing(s):
            raise self.error("Choose " + " and ".join(gaps) + f" under Settings, {self.title}.")
        company = self.company_for(conn, s, message.tenant)
        if company is None:
            raise self.error(f"The client has no {self.name} {self.company}.")
        text, details = description(message), None
        if s.get(f"{self.key}.text") == "link":
            text = link_only(message)
        elif self.details_in_note:
            text, details = link_only(message, "in a private note on this ticket"), text
        ticket = self.in_company(self.build_ticket(s, message, text, now), company)
        with transaction(conn):
            row_id = self._record(conn, message, ticket, now, company, details)
            once.done(conn, self._recorded(message), message.tenant["id"] if message.tenant else None)
        row = conn.execute(f"SELECT * FROM {self.key}_tickets WHERE id = ?", (row_id,)).fetchone()
        return self._attempt(conn, self.client_for(conn, vault, s), s, row, now, again=False)

    def resolve(self, conn, vault: Vault, s: dict, message: alerts.Message, now: datetime | None = None) -> bool:
        """Close the open ticket for a cleared alert here and add a note to it in the PSA. Returns False when no
        ticket was open for it; raises AlertError when the note couldn't be added (the ticket is closed here)."""
        row = self._open_ticket(conn, message.key) if message.key else None
        if row is None:
            return False
        now = now or datetime.now(UTC)
        conn.execute(
            f"UPDATE {self.key}_tickets SET resolved_at = ?, retry_at = NULL, details = NULL WHERE id = ?",
            (iso(now), row["id"]),
        )
        if not row["ticket_id"]:
            return True  # never created: stop trying
        # A ticket that's somewhere else gets no more about the client than that it has cleared.
        details = s.get(f"{self.key}.text") != "link" and not self.is_elsewhere(conn, s, row)
        text = note_text(message, details=details)
        self.add_note(self.client_for(conn, vault, s), s, row["ticket_id"], note_title(message), text)
        return True

    def for_log(self, conn, exc: TicketError) -> str:
        """Why, for the activity log: without the PSA's own words, a company's name or the address."""
        why = outside_services.for_log(exc, self.name, self.address(self.settings(conn)))
        return f"{why} Settings, {self.title} says why." if exc.brief and why.startswith(exc.brief) else why

    def _ready(self, conn, alert_settings: dict) -> bool:
        """alerts.Destination.ready: connected, turned on and every choice made."""
        return self.ready(self.settings(conn))

    def _min_severity(self, conn, alert_settings: dict, tenant_id: int | None) -> str:
        """alerts.Destination.min_severity: new findings rated this or worse make a ticket for this client."""
        return self.settings(conn, tenant_id)[f"{self.key}.min_severity"]

    def _send(self, conn, alerting: alerts.Alerting, message: alerts.Message, alert_settings: dict):
        """alerts.Destination.send, which puts why it failed in the activity log. The page has it in full."""
        try:
            return self._deliver(conn, alerting, message)
        except TicketError as exc:
            raise self.error(self.for_log(conn, exc), retry=exc.retry) from exc

    def _deliver(self, conn, alerting: alerts.Alerting, message: alerts.Message):
        """A ticket for the alert, a note for the alert that clears one, or False when the settings want neither. Raises
        TicketError."""
        s = self.settings(conn, message.tenant["id"] if message.tenant else None)
        chosen = kind(message.event)
        if chosen is None or chosen not in self.chosen_events(s):
            return False
        if message.resolves:
            return self.resolve(conn, alerting.vault, s, message)
        if message.event == "collection.failed" and message.key:
            # Only sent when a collection fails after working, so it's always a new failure: the last one recovered,
            # maybe without saying so (the recovery alert is optional under Settings, Alerts).
            conn.execute(
                f"UPDATE {self.key}_tickets SET resolved_at = ?, retry_at = NULL"
                " WHERE alert_key = ? AND resolved_at IS NULL",
                (utcnow(), message.key),
            )
        elif message.key and self._open_ticket(conn, message.key) is not None:
            return False  # the same problem as an open ticket: a daily reminder, the next warning
        if self.company_for(conn, s, message.tenant) is None:
            return False
        if once.state(conn, self._recorded(message)) == once.DONE:
            return False  # the alert is tried again, for another destination: this ticket has tries of its own
        self.create(conn, alerting.vault, s, message)
        return True

    def test_ticket(self, conn, vault: Vault, base_url: str, username: str) -> str:
        """A ticket in the MSP's own company, for the settings page's button. Returns its number; raises
        AlertError."""
        s = self.settings(conn)
        message = alerts.Message(
            "test",
            "Office Sentry test ticket",
            f"{username} checked that Office Sentry can create tickets in {self.name}. You can close this ticket.",
            base_url.rstrip("/"),
        )
        return self.create(conn, vault, s, message)

    def test_since(self, conn, at: str) -> bool:
        """Whether a test ticket was made, or begun, since then."""
        sql = f"SELECT 1 FROM {self.key}_tickets WHERE event = 'test' AND created_at >= ?"
        return conn.execute(sql, (at,)).fetchone() is not None

    # -- Trying again ----------------------------------------------------------------

    def _closed_as_over(self, conn, row) -> bool:
        """Close a ticket that was never made and whose problem is over (``is_over``). Returns whether it was one."""
        if row["ticket_id"] or not is_over(conn, row["alert_key"]):
            return False
        conn.execute(
            f"UPDATE {self.key}_tickets SET resolved_at = ?, retry_at = NULL, details = NULL WHERE id = ?",
            (utcnow(), row["id"]),
        )
        return True

    def retry_due(self, conn, vault: Vault, now: datetime | None = None) -> int:
        """Send again the tickets whose next try is due. Returns how many were tried."""
        now = now or datetime.now(UTC)
        rows = conn.execute(
            f"SELECT * FROM {self.key}_tickets WHERE retry_at IS NOT NULL AND retry_at <= ? ORDER BY id LIMIT 20",
            (iso(now),),
        ).fetchall()
        if not rows:
            return 0
        s = self.settings(conn)
        if self.unsure_account(s):
            return 0  # they wait for the answer
        if not self.ready(s):
            conn.execute(
                f"UPDATE {self.key}_tickets SET retry_at = NULL, error = 'Not sent: {self.name} was turned off.'"
                " WHERE retry_at IS NOT NULL"
            )
            return 0
        try:
            client = self.client_for(conn, vault, s)
        except TicketError as exc:
            if exc.retry:  # locked down, say: everything stays as it is
                return 0
            # Its keys can't be read: nothing to try with until they're entered again.
            conn.execute(
                f"UPDATE {self.key}_tickets SET retry_at = NULL, error = ? WHERE retry_at IS NOT NULL", (str(exc),)
            )
            return 0
        tried = 0
        for row in rows:
            s = self.settings(conn)  # read again for each: matches and choices may have changed since the last one
            if not self.ready(s):
                break
            # Claimed one at a time: a round takes minutes when the PSA is slow, and by now this one's alert may have
            # cleared, its client been deleted or somebody pressed Try again.
            claimed = conn.execute(
                f"UPDATE {self.key}_tickets SET retry_at = ? WHERE id = ? AND retry_at = ? AND resolved_at IS NULL",
                (iso(max(now, datetime.now(UTC)) + RETRY_AFTER[0]), row["id"], row["retry_at"]),
            ).rowcount
            if not claimed or self._closed_as_over(conn, row):
                continue
            tried += 1
            what = f"{row['event']} via {self.key}, tried again"
            try:
                number = self._attempt(conn, client, s, row, now)
            except TicketError as exc:
                audit(conn, None, "alert_failed", row["tenant_id"], f"{what}: {self.for_log(conn, exc)}"[:500])
            else:
                audit(conn, None, "alert_sent", row["tenant_id"], f"{what}: {number}"[:500])
        return tried

    def retry_one(self, conn, vault: Vault, ticket_row_id: int, now: datetime | None = None) -> str:
        """Send a failed ticket again now, from the settings page. Returns its number; raises AlertError."""
        now = now or datetime.now(UTC)
        s = self.settings(conn)
        if not self.ready(s):
            raise self.error(f"Turn {self.name} on and finish its settings first.")
        # Claimed in one statement, so pressing Try again twice doesn't make two tickets. If this process stops
        # before the PSA answers, the worker tries it again.
        claimed = conn.execute(
            f"UPDATE {self.key}_tickets SET retry_at = ?"
            " WHERE id = ? AND (ticket_id IS NULL OR details IS NOT NULL) AND resolved_at IS NULL AND retry_at IS NULL",
            (iso(now + RETRY_AFTER[0]), ticket_row_id),
        ).rowcount
        if not claimed:
            raise self.error("That ticket is being sent now, was created already, or its alert has cleared.")
        row = conn.execute(f"SELECT * FROM {self.key}_tickets WHERE id = ?", (ticket_row_id,)).fetchone()
        if self._closed_as_over(conn, row):
            raise self.error("Its alert has cleared, so it wasn't sent.")
        return self._attempt(conn, self.client_for(conn, vault, s), s, row, now)

    def prune(self, conn, now: datetime | None = None) -> int:
        cutoff = iso((now or datetime.now(UTC)) - timedelta(days=KEEP_DAYS))
        return conn.execute(f"DELETE FROM {self.key}_tickets WHERE created_at < ?", (cutoff,)).rowcount

    def recent(self, conn, limit: int = 15) -> list:
        return conn.execute(
            f"SELECT k.*, t.name AS tenant_name FROM {self.key}_tickets k LEFT JOIN tenants t ON t.id = k.tenant_id"
            " ORDER BY k.id DESC LIMIT ?",
            (limit,),
        ).fetchall()

    def job(self, ctx) -> None:
        """What the worker runs every minute (``schedule.periodic``, in the desk's own module)."""
        self.retry_due(ctx.conn, ctx.vault, ctx.now)
        if ctx.now.minute == 0:
            self.prune(ctx.conn, ctx.now)


# -- The buttons on the settings page ------------------------------------------------------------------------------
#
# Each does what somebody pressed, puts it in the activity log and returns a sentence for the page, or raises
# TicketError. For a sealed desk the worker runs them (``outside_services.queue``).


def press_check(desk: Desk, conn, vault: Vault, user: str, **_) -> str:
    try:
        checked = desk.check(conn, vault)
    except TicketError as exc:
        audit(conn, user, f"{desk.key}_check_failed", detail=desk.for_log(conn, exc))
        raise exc.within(f"Couldn't connect to {desk.name}: ") from exc
    queues = nouns(2, desk.queue_word)
    audit(
        conn,
        user,
        f"{desk.key}_checked",
        detail=f"companies={checked.companies} {queues.replace(' ', '_')}={checked.queues}",
    )
    return (
        f"Connected to {desk.name}: {plural(checked.companies, f'active {desk.company}')} "
        f"and {plural(checked.queues, desk.queue_word)} read."
    )


def press_test(desk: Desk, conn, vault: Vault, user: str, *, base_url: str, **_) -> str:
    try:
        number = desk.test_ticket(conn, vault, base_url, user)
    except TicketError as exc:
        audit(conn, user, f"{desk.key}_test_failed", detail=desk.for_log(conn, exc))
        raise exc.within("No ticket was created: ") from exc
    audit(conn, user, f"{desk.key}_test_created", detail=number)
    return f"Test ticket {number} created in your own company."


def press_retry(desk: Desk, conn, vault: Vault, user: str, *, ticket: int, **_) -> str:
    row = conn.execute(f"SELECT tenant_id FROM {desk.key}_tickets WHERE id = ?", (ticket,)).fetchone()
    what = f"ticket via {desk.key}, sent again"
    try:
        number = desk.retry_one(conn, vault, ticket)
    except TicketError as exc:
        why = desk.for_log(conn, exc)
        audit(conn, user, "alert_failed", row["tenant_id"] if row else None, f"{what}: {why}"[:500])
        raise exc.within("Still not created: ") from exc
    audit(conn, user, "alert_sent", row["tenant_id"] if row else None, f"{what}: {number}")
    return f"Ticket {number} created."


BUTTONS = {"check": press_check, "test": press_test, "retry": press_retry}


def register(desk: Desk) -> Desk:
    """Make a desk somewhere alerts go (``desks.py`` lists them)."""
    alerts.register(alerts.Destination(desk.key, desk._ready, desk._send, desk._min_severity))
    if desk.sealed:
        outside_services.register(
            outside_services.Service(
                desk.key, desk.title, desk.revoke, desk.endpoint, f"The {desk.name} {desk.keys_word}"
            )
        )
        for what, press in BUTTONS.items():
            outside_services.action(desk.key, what)(_in_the_worker(desk, press))
    return desk


def _in_the_worker(desk: Desk, press):
    def run(ctx) -> str:
        given = {k: v for k, v in ctx.payload.items() if k == "ticket"}
        if press is press_test and ctx.task["attempts"] > 1 and desk.test_since(ctx.conn, ctx.task["created_at"]):
            # The worker stopped while making it. That ticket is looked for and finished by ``retry_due``.
            raise desk.error("Office Sentry restarted while it was making the test ticket. See Recent tickets below.")
        return press(desk, ctx.conn, ctx.vault, ctx.task["requested_by"], base_url=ctx.cfg.base_url, **given)

    return run
