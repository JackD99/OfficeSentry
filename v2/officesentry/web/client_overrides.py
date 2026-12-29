"""A client's *Defaults and overrides* page (its Settings tab): every setting for all clients that one client may
differ in, the value in force and where it comes from, with one form to give it its own value and one button to go
back to the default. ``web/group_settings.py`` is the same page for a client group: the rows and the reading of its
form are here, for either (``Who``: a client's ID or ``client_settings.InGroup``).

``client_settings.py`` says which settings those are and stores them; the modules that own them work out the value
in force. The client portal's choices, the licence margin and whether AI assistants may read the client were per
client before this and keep their own storage, as do its answers on forms; they're listed here so one page answers
"what's different about this client?". ``differing`` is the other way round: which clients differ, for the page of
each all-clients setting, where ``_overrides.html`` also offers every other client (``pick``).
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import (
    alerts,
    client_portal,
    client_settings,
    daytime,
    domain_lookups,
    laptops,
    licences,
    phone_numbers,
    retention,
    seats,
    share_links,
    tenant_groups,
    ticketing,
)
from ..api import assistants, tokens
from ..auditlog import addon
from ..client_settings import InGroup, Inherits, Who
from ..db import audit, transaction
from ..desks import DESKS
from ..documentation import content
from ..documentation import settings as documentation
from ..mailer import valid_email
from ..reports import branding, evidence_answers, standard_answers, stationery
from ..text import one_line, plural
from . import confirm_change
from .access import can, can_open, manages_groups, needs, opens_on, tenant_or_404, visible_tenants
from .confirm import confirm_first
from .current import app_config
from .one_company import one_company

bp = Blueprint("client_overrides", __name__)

MARGIN = client_settings.MARGIN_KEY  # tenants.price_margin for a client, not a client_settings key
SUPPORT_LIMITS = {"name": 80, "email": 254, "phone": 40}  # as the Branding page's
SUPPORT_LABELS = {"name": "name", "email": "email", "phone": "phone"}

SAVED = "Saved for {name} only."
BACK = "{name} follows the setting for all clients again."
BACK_TO_GROUP = "{name} follows {group} again."
TAKES_EFFECT = "It takes effect at the next daily clean-up."


@dataclass
class Row:
    """One setting as this client has it."""

    key: str
    title: str
    now: str  # the value in force, in words
    default: str  # what all clients get
    own: bool = False
    by: str = ""
    at: str = ""
    help: str = ""
    # Which fields the form draws: number | severity | ticks | choice | support | margin | hours | price | fields |
    # leave_out; "" has none.
    kind: str = ""
    value: object = None  # what the fields start from
    options: dict = field(default_factory=dict)
    suggest: object = None  # number: what to offer when the value is "forever"
    limits: tuple[int, int] = (0, 0)
    unit: str = ""
    forever: str = ""  # number: the words of its "keep forever" tick, when it may be
    link: tuple[str, str] | None = None  # (label, href): set on a page of its own instead
    each: bool = False  # every client has its own value, so there's no default to follow
    source: str = ""  # the client group (or groups) the value in force comes from
    below: str = ""  # with a value of its own: the group it would follow without it
    note: str = ""  # what another group says that isn't in force, or which of a group's clients don't follow it


@dataclass
class Area:
    title: str
    about: str
    rows: list[Row]


# -- Words ----------------------------------------------------------------------------------------------


def severity_words(value: str) -> str:
    return f"{value.capitalize()}{' only' if value == 'critical' else ' or worse'}"


def ticked_words(value: str, options: dict[str, str]) -> str:
    """Every kind ticked, none, the one or two that are, or how many of them."""
    chosen = [label for key, label in options.items() if key in value.split(",")]
    if len(chosen) == len(options):
        return "All of them"
    return "; ".join(chosen) or "None" if len(chosen) <= 2 else f"{len(chosen)} of the {len(options)} kinds"


def support_words(name: str, email: str, phone: str) -> str:
    return " · ".join(x for x in (name, email, phone) if x) or "Not set"


def margin_words(value: float) -> str:
    return f"{value:g}%"


def _words(key: str) -> Callable[[str], str]:
    """How a stored value of one of the text settings reads."""
    if key == client_settings.LOOKUP_KEY:
        return lambda value: LEFT_OUT if value == client_settings.OUT else LOOKED_UP
    if key == client_settings.DAYTIME_KEY:
        return lambda value: daytime.CHOICES.get(value, daytime.CHOICES[daytime.STANDARD])
    if key == client_settings.SHARE_KEY:
        return lambda value: LEFT_OUT if value == client_settings.OUT else ALLOWED
    if key == laptops.PRICE_KEY:
        return price_words
    if key.endswith(".min_severity"):
        return severity_words
    if key.endswith(".due_hours"):
        return hours_words
    if key in CHOICES:
        return lambda value: CHOICES[key].get(value, value)
    if key in TICKS:
        return lambda value: ticked_words(value, TICKS[key])
    return lambda value: _ticket_choice_words(key, value)


def price_words(value) -> str:
    price = laptops.parse_price(value)
    return f"{price:,.2f} {licences.currency(g.db)}" if price else "Not set"


def hours_words(value: str) -> str:
    return plural(int(value), "hour") if value else "No due date"


def _ticket_choice_words(key: str, value: str) -> str:
    """One of the PSA's own choices for a ticket field, by its name there."""
    desk = _desk_of(key)
    if not value:
        return f"{desk.name} decides"
    found = desk.choices(desk.settings(g.db)).get(desk.client_choices[key], [])
    return next((label for v, label, _ in found if str(v) == value), "Not offered any more, so the default is used")


def _desk_of(key: str) -> ticketing.Desk:
    return next(d for d in DESKS if d.key == key.partition(".")[0])


SENT = {"1": "Sent", "0": "Not sent"}
# The settings that are one of a few answers, with the words for each.
CHOICES: dict[str, dict[str, str]] = {
    "alerts.on_failures": SENT,
    "alerts.on_recovery": SENT,
    "alerts.on_reports": SENT,
    "alerts.email": {"1": "Yes", "0": "No"},
    "alerts.audit_when": alerts.AUDIT_WHEN,
    laptops.YEARS_KEY: {str(n): f"{n} years" for n in range(laptops.YEARS_MIN, laptops.YEARS_MAX + 1)},
    phone_numbers.FULL_KEY: {"1": "In full", "0": "Part-hidden"},
    **{
        f"{desk.key}.text": {"all": "Everything in the alert, and a link", "link": "Only the title and the link"}
        for desk in DESKS
    },
}
# The settings that are any number of these.
CLIENT_EVENTS = {k: v for k, v in ticketing.EVENTS.items() if k != "system"}  # not about any client
TICKS: dict[str, dict[str, str]] = {
    "alerts.activity": alerts.ACTIVITY_ALERTS,
    "alerts.audit": alerts.AUDIT_ALERTS,
    client_settings.PARTS_KEY: {key: part.title for key, part in content.PARTS.items()},
    **{f"{desk.key}.events": CLIENT_EVENTS for desk in DESKS},
}

TEXT_TITLES = {
    "alerts.min_severity": "New findings that alert",
    "alerts.activity": "Changes that alert",
    "alerts.audit": "Files and mailbox alerts",
    "alerts.audit_when": "When files and mailbox alerts go out",
    "alerts.on_failures": "When its data can't be read",
    "alerts.on_recovery": "When that works again",
    "alerts.on_reports": "When its report is ready",
    "alerts.email": "Changes emailed to your team contacts too",
    "autotask.min_severity": "New findings that make a ticket",
    "connectwise.min_severity": "New findings that make a ticket in ConnectWise",
    "halopsa.min_severity": "New findings that make a ticket in HaloPSA",
    laptops.PRICE_KEY: "Price of a new laptop",
    laptops.YEARS_KEY: "Laptops replaced after",
    phone_numbers.FULL_KEY: "Phone numbers in reports",
    client_settings.PARTS_KEY: "What its record says",
    client_settings.SHARE_KEY: "Auditor links",
}
for _desk in DESKS:
    _in = "" if _desk.key == "autotask" else f" in {_desk.name}"
    TEXT_TITLES |= {
        f"{_desk.key}.events": f"Alerts that make a ticket{_in}",
        f"{_desk.key}.due_hours": f"Tickets due in{_in}",
        f"{_desk.key}.text": f"What a ticket says{_in}",
        **{f"{_desk.key}.priority_{p}": f"{p.capitalize()} priority{_in}" for p in ticketing.PRIORITY_SEVERITIES},
        **{f"{_desk.key}.{f.setting}": f"Ticket {f.label.lower().removeprefix('ticket ')}{_in}" for f in _desk.fields},
    }
HELP = {
    "alerts.on_recovery": "Only sent for a client whose failures are.",
    "alerts.email": "The changes, and the files and mailbox alerts, that are ticked for it.",
    laptops.PRICE_KEY: "For its laptop replacement plan and year plan.",
    laptops.YEARS_KEY: "Counted from the day a laptop was enrolled in Intune.",
    phone_numbers.FULL_KEY: "In its phone reports, emailed copies included, and whether search looks for them.",
}
SUPPORT_TITLE = "Who its people contact"
STATIONERY_TITLE = "Letter, logo and wording"
DAYTIME_TITLE = "How often it's read"
LOOKUP_TITLE, LOOKED_UP, LEFT_OUT, ALLOWED = "Its domain names", "Looked up", "Left out", "Allowed"
MARGIN_TITLE = "Licence margin"


def title_of(key: str) -> str:
    if key == MARGIN:
        return MARGIN_TITLE
    if key == client_settings.SUPPORT_KEY:
        return SUPPORT_TITLE
    if key == client_settings.STATIONERY_KEY:
        return STATIONERY_TITLE
    if key == client_settings.LOOKUP_KEY:
        return LOOKUP_TITLE
    if key == client_settings.DAYTIME_KEY:
        return DAYTIME_TITLE
    if key in client_settings.SEAT_KEYS:
        return seats.LABELS[key.removeprefix(seats.PREFIX)]
    if group := _group(key):
        return group.title
    return TEXT_TITLES.get(key) or retention.LABELS[key.removeprefix(client_settings.RETENTION)]


# -- Settings that go together ----------------------------------------------------------------------------


@dataclass(frozen=True)
class Group:
    """Ticket fields shown as one row, each of which can follow the default by itself."""

    key: str  # not a setting's: "autotask.priorities"
    title: str
    keys: tuple[str, ...]
    desk: ticketing.Desk


def _groups(desk: ticketing.Desk) -> tuple[Group, Group]:
    end = "" if desk.key == "autotask" else f" in {desk.name}"
    priorities = tuple(f"{desk.key}.priority_{p}" for p in ticketing.PRIORITY_SEVERITIES)
    fields = tuple(f"{desk.key}.{f.setting}" for f in desk.client_fields)
    return (
        Group(f"{desk.key}.priorities", f"Ticket priority{end}", priorities, desk),
        Group(f"{desk.key}.fields", f"Where its tickets go{end}", fields, desk),
    )


GROUPS = {group.key: group for desk in DESKS for group in _groups(desk)}
SAME, PSA_DECIDES = "", "-"  # what a select in a group says besides one of the PSA's choices


def _group(key: str) -> Group | None:
    return GROUPS.get(key)


def _group_of(key: str) -> Group | None:
    """The row a ticket field is on."""
    return next((group for group in GROUPS.values() if key in group.keys), None)


def _short(group: Group, key: str) -> str:
    name = key.partition(".")[2]
    if name.startswith("priority_"):
        return name.removeprefix("priority_").capitalize()
    return next(f.label for f in group.desk.fields if f.setting == name)


def _group_row(group: Group, default: dict, now: dict, changed, below: dict, whose: str) -> Row:
    """``below`` is what a field left alone comes to, and ``whose`` that is."""
    own = [k for k in group.keys if k in changed]
    found = group.desk.choices(default)
    optional = {f"{group.desk.key}.{f.setting}" for f in group.desk.fields if not f.required}

    def said(s: dict) -> str:
        return "; ".join(f"{_short(group, k)}: {_ticket_choice_words(k, s[k])}" for k in own or group.keys)

    fields_ = []
    for key in group.keys:
        options = [(SAME, f"Same as {whose} ({_ticket_choice_words(key, below[key])})")]
        if key in optional:
            options.append((PSA_DECIDES, f"{group.desk.name} decides"))
        options += [(str(v), label) for v, label, _ in found.get(group.desk.client_choices[key], [])]
        chosen = (now[key] or PSA_DECIDES) if key in own else SAME
        fields_.append({"name": key, "label": _short(group, key), "value": chosen, "options": options})
    by, at = max((changed[k] for k in own), key=lambda c: c[1], default=("", ""))
    return Row(group.key, group.title, said(now), said(default), bool(own), by, at, kind="fields", value=fields_)


def group_values(group: Group, clear: bool) -> dict[str, str | None]:
    """The ticket fields in the form as they're stored. None follows the setting underneath."""
    default = group.desk.settings(g.db)
    found = group.desk.choices(default)
    optional = {f"{group.desk.key}.{f.setting}" for f in group.desk.fields if not f.required}
    values: dict[str, str | None] = {}
    for key in group.keys:
        value = SAME if clear else request.form.get(key, SAME)
        if value == SAME:
            values[key] = None
        elif value == PSA_DECIDES and key in optional:
            values[key] = ""
        elif any(str(v) == value for v, _, _ in found.get(group.desk.client_choices[key], [])):
            values[key] = value
        else:
            abort(400)
    return values


def _save_group(tenant, group: Group, clear: bool):
    values = group_values(group, clear)
    with transaction(g.db):
        for key, value in values.items():
            store(tenant["id"], key, value)
    return _done(tenant, group.key, all(v is None for v in values.values()))


# -- The page -------------------------------------------------------------------------------------------


def _offered(who: Who) -> frozenset[str]:
    """The settings worth showing: one for something switched off is left out, unless it has its own value
    (which would otherwise apply, unseen, the day it's switched on)."""
    off = set()
    if not addon.enabled(g.db):
        off |= {"alerts.audit", "alerts.audit_when", "retention.history_activity_months"}
    for desk in DESKS:
        if not desk.ready(desk.settings(g.db)):
            off |= set(desk.client_keys)
    if not domain_lookups.enabled(g.db):
        off.add(client_settings.LOOKUP_KEY)
    if not share_links.enabled(g.db):
        off.add(client_settings.SHARE_KEY)
    if not documentation.saved(documentation.load(g.db)):
        off.add(client_settings.PARTS_KEY)
    return client_settings.KEYS - (off - client_settings.own(g.db, who, client_settings.KEYS).keys())


def _retention_rows(who: Who, offered, changed) -> list[Row]:
    default = retention.load(g.db, app_config())
    now = retention.load(g.db, app_config(), who)
    shipped = retention.defaults(app_config())
    rows = []
    for key in client_settings.RETENTION_KEYS:
        if key not in offered:
            continue
        name = key.removeprefix(client_settings.RETENTION)
        value, all_clients = getattr(now, name), getattr(default, name)
        by, at = changed.get(key, ("", ""))
        forever = ""
        if name in retention.OPEN_ENDED:
            forever = "Keep as long as its snapshot" if name == "signin_days" else "Keep forever"
        rows.append(
            Row(
                key,
                retention.LABELS[name],
                retention.describe(name, value).capitalize(),
                retention.describe(name, all_clients).capitalize(),
                key in changed,
                by,
                at,
                help=_pack_note(who, at) if name == "history_activity_months" else "",
                kind="number",
                value=value,
                suggest=next((v for v in (value, all_clients, getattr(shipped, name)) if v is not None), 365),
                limits=retention.LIMITS[name],
                unit=retention.UNITS.get(name, "day") + "s",
                forever=forever,
            )
        )
    return rows


def _pack_note(who: Who, changed_at: str) -> str:
    """The add-on's consent pack tells the client how long its events are kept, so a later change needs saying."""
    if isinstance(who, InGroup):
        return "A client that was sent the audit log pack before this changes was told another period."
    row = g.db.execute("SELECT sent_at FROM audit_feeds WHERE tenant_id = ?", (who,)).fetchone()
    if not changed_at or row is None or not row["sent_at"] or changed_at <= row["sent_at"]:
        return ""
    return (
        "The audit log pack was sent before this changed, so it gave the client a different period. "
        "Send it the new pack."
    )


def _text_rows(keys, default: dict, now: dict, offered, changed) -> list[Row]:
    rows = []
    for key in keys:
        if key not in offered:
            continue
        kind = _kind(key)
        words = _words(key)
        by, at = changed.get(key, ("", ""))
        rows.append(
            Row(
                key,
                TEXT_TITLES[key],
                words(now[key]),
                words(default[key]),
                key in changed,
                by,
                at,
                help=HELP.get(key, ""),
                kind=kind,
                value=now[key].split(",") if kind == "ticks" else now[key],
                options={s: severity_words(s) for s in alerts.ALERT_SEVERITIES}
                if kind == "severity"
                else CHOICES.get(key) or TICKS.get(key) or {},
            )
        )
    return rows


def _kind(key: str) -> str:
    if key.endswith(".min_severity"):
        return "severity"
    if key.endswith(".due_hours"):
        return "hours"
    if key == laptops.PRICE_KEY:
        return "price"
    return "ticks" if key in TICKS else "choice"


def _ticket_rows(desk, who: Who, offered, changed) -> list[Row]:
    default, now = desk.settings(g.db), desk.settings(g.db, who)
    below, whose = default, "all clients"
    if not isinstance(who, InGroup) and client_settings.given(g.db, Inherits(who), desk.client_keys):
        below, whose = desk.settings(g.db, Inherits(who)), "its groups and all clients"
    names = ("min_severity", "events", "due_hours", "text")
    rows = _text_rows([f"{desk.key}.{n}" for n in names], default, now, offered, changed)
    groups = [
        _group_row(x, default, now, changed, below, whose)
        for x in GROUPS.values()
        if x.desk is desk and set(x.keys) & offered
    ]
    return [*rows[:2], *groups, *rows[2:]]


def _report_values(who: Who | None) -> dict:
    price = laptops.price(g.db, who)
    return {
        laptops.PRICE_KEY: f"{price:.2f}" if price else "",
        laptops.YEARS_KEY: str(laptops.replace_years(g.db, who)),
        phone_numbers.FULL_KEY: "1" if phone_numbers.show_full(g.db, who) else "0",
    }


def _report_rows(who: Who, changed) -> list[Row]:
    """What its reports are worked out with."""
    keys = client_settings.REPORT_KEYS
    return _text_rows(keys, _report_values(None), _report_values(who), keys, changed)


def _parts_row(who: Who, changed) -> Row:
    key = client_settings.PARTS_KEY
    default, now = documentation.load(g.db), documentation.load(g.db, who)
    (row,) = _text_rows((key,), default, now, (key,), changed)
    row.help = f"In {documentation.label(default)}, for a client that's switched on there."
    return row


def _answers_row(tenant_id: int) -> Row:
    """What it says on forms: a row for every question, which are answered on a page of their own."""
    own = evidence_answers.STANDARD.keys() & evidence_answers.overrides(g.db, tenant_id).keys()
    standard = standard_answers.for_tenant(g.db, tenant_id)
    used = sum(s.used and s.key not in own for s in standard.values())
    words = [f"{len(own)} of its own"] if own else []
    words += [f"{used} standard"] if used else []
    return Row(
        "answers",
        "Answers on its forms",
        ", ".join(words) or "None written yet",
        f"{plural(len(standard), 'standard answer')}" if standard else "No standard answers yet",
        bool(own),
        help="Backups, remote access and the rest that Microsoft 365 can't show.",
        link=("its answers", url_for("standard_answers.client", tenant_id=tenant_id)),
    )


def _leave_out_kind(who: Who, key: str) -> str:
    """What the row's button does: leave it out or, where its groups do that, put this one client back in."""
    if isinstance(who, InGroup):
        return "leave_out"
    return (
        "put_in" if client_settings.given(g.db, Inherits(who), (key,)).get(key) == client_settings.OUT else "leave_out"
    )


def _share_row(who: Who, changed) -> Row:
    key = client_settings.SHARE_KEY
    by, at = changed.get(key, ("", ""))
    return Row(
        key,
        TEXT_TITLES[key],
        LEFT_OUT if share_links.left_out(g.db, who) else ALLOWED,
        ALLOWED if share_links.enabled(g.db) else "Off for every client",
        key in changed,
        by,
        at,
        help="Left out, nobody can make a link to a client's evidence, and those already made stop working.",
        kind=_leave_out_kind(who, key),
    )


def _support_row(who: Who, changed) -> Row:
    default, now = branding.load(g.db), branding.load(g.db, who)
    by, at = changed.get(client_settings.SUPPORT_KEY, ("", ""))
    return Row(
        client_settings.SUPPORT_KEY,
        SUPPORT_TITLE,
        support_words(now.support_name, now.support_email, now.support_phone),
        support_words(default.support_name, default.support_email, default.support_phone),
        client_settings.SUPPORT_KEY in changed,
        by,
        at,
        help="Shown on the home page of its client users. The three go together: a line left blank isn't shown.",
        kind="support",
        value={"name": now.support_name, "email": now.support_email, "phone": now.support_phone},
    )


def _portal_row(tenant_id: int) -> Row:
    portal = client_portal.for_tenant(g.db, tenant_id)
    stored = client_portal.updated(g.db, tenant_id)
    return Row(
        "client_portal",
        "What its people can see",
        portal.summary,
        "Its groups' choice, else the one for all clients",
        portal.source == client_portal.OWN,
        stored["updated_by"] or "" if stored else "",
        stored["updated_at"] if stored else "",
        help="" if portal.source == client_portal.OWN else f"Now {portal.where}.",
        link=("Client portal", url_for("client_portal.client", tenant_id=tenant_id)),
    )


def _assistants_row(tenant_id: int) -> Row | None:
    """Whether AI assistants may read this client; nothing until an admin has turned them on once."""
    on, chosen = tokens.assistants_enabled(g.db), assistants.choice(g.db)
    if not on and not chosen.new:
        return None
    return Row(
        "assistants",
        "Read by AI assistants",
        "Allowed" if chosen.reads(tenant_id) else "Left out",
        f"New clients: {'allowed' if chosen.new == assistants.ALLOWED else 'left out'}",
        help="" if on else "Assistants are off for every client at the moment.",
        link=("Manage", url_for("tenant_admin.manage", tenant_id=tenant_id, _anchor="assistants")),
        each=True,
    )


def _lookup_row(who: Who, changed) -> Row:
    out = domain_lookups.left_out(g.db, who)
    by, at = changed.get(client_settings.LOOKUP_KEY, ("", ""))
    return Row(
        client_settings.LOOKUP_KEY,
        LOOKUP_TITLE,
        LEFT_OUT if out else LOOKED_UP,
        LOOKED_UP if domain_lookups.enabled(g.db) else "Off for every client",
        client_settings.LOOKUP_KEY in changed,
        by,
        at,
        help="Left out, no registry is asked about a client's names, and nobody is told when they run out.",
        kind=_leave_out_kind(who, client_settings.LOOKUP_KEY),
    )


def _daytime_row(who: Who, changed) -> Row:
    now, default = daytime.choice(g.db, who), daytime.setting(g.db)
    by, at = changed.get(client_settings.DAYTIME_KEY, ("", ""))
    return Row(
        client_settings.DAYTIME_KEY,
        DAYTIME_TITLE,
        daytime.CHOICES[now],
        daytime.CHOICES[default],
        client_settings.DAYTIME_KEY in changed,
        by,
        at,
        help="Everything is read every night either way.",
        kind="choice",
        value=now,
        options=daytime.CHOICES,
    )


def _margin_row(tenant, group: InGroup | None = None) -> Row:
    default = licences.msp_margin(g.db)
    if group:
        own = now = licences.groups_margin(g.db, group)
        by, at = client_settings.changed(g.db, group).get(MARGIN, ("", ""))
    else:
        own, now, by, at = licences.own_margin(tenant), licences.chosen_margin(g.db, tenant), "", ""
    now = default if now is None else now
    return Row(
        MARGIN,
        MARGIN_TITLE,
        margin_words(now),
        margin_words(default),
        own is not None,
        by,
        at,
        help="Added to every licence price, for a client on a discount or another reseller. Negative for a discount.",
        kind="margin",
        value=f"{now:g}",
    )


SEATS_ROW = client_settings.SEAT_KEYS[0]  # the row for all the rules


def _seats_row(tenant_id: int, changed) -> Row:
    """What counts as a seat: a row for all its rules, which are set on a page of their own."""
    own = [k for k in client_settings.SEAT_KEYS if k in changed]
    chosen = own or list(client_settings.given(g.db, tenant_id, client_settings.SEAT_KEYS))
    here, all_clients = seats.rules(g.db, tenant_id), seats.rules(g.db)

    def said(r: seats.Rules) -> str:
        names = [k.removeprefix(seats.PREFIX) for k in client_settings.SEAT_KEYS if k in chosen]
        return "; ".join(f"{seats.LABELS[n]}: {seats.words(n, getattr(r, n))}" for n in names) or "The same rules"

    by, at = max((changed[k] for k in own), key=lambda c: c[1], default=("", ""))
    return Row(
        SEATS_ROW,
        "What counts as a seat",
        said(here),
        said(all_clients),
        bool(own),
        by,
        at,
        link=("the rules", url_for("seats.client_rules", tenant_id=tenant_id)),
    )


def _stationery_row(tenant_id: int, changed) -> Row:
    """What its reports carry of its own: one row, set on a page of its own."""
    by, at = changed.get(client_settings.STATIONERY_KEY, ("", ""))
    words = stationery.own_words(stationery.own(g.db, tenant_id))
    return Row(
        client_settings.STATIONERY_KEY,
        STATIONERY_TITLE,
        words or "As for all clients",
        "As for all clients",
        bool(words),
        by,
        at,
        link=("Report covers and wording", url_for("stationery.client", tenant_id=tenant_id)),
    )


def _alert_rows(who: Who, offered, changed) -> list[Row]:
    default, now = alerts.settings(g.db), alerts.settings(g.db, who)
    return [
        *_text_rows(client_settings.ALERT_KEYS, default, now, offered, changed),
        *(row for desk in DESKS for row in _ticket_rows(desk, who, offered, changed)),
    ]


def _areas(tenant) -> list[Area]:
    tid = tenant["id"]
    changed = client_settings.changed(g.db, tid)
    offered = _offered(tid)
    people = [_support_row(tid, changed)]
    if can("reports.security", tid):
        people.insert(0, _portal_row(tid))
    out = [
        Area("Client portal", "What the client's own people see when they sign in.", people),
        Area(
            "Data retention",
            "How long this client's history is kept. A shorter period deletes what's older at the next daily "
            "clean-up; Office Sentry shows you what would go before it saves.",
            _retention_rows(tid, offered, changed),
        ),
        Area(
            "Alerts",
            "Which alerts about this client are sent. Where they go is the same for all clients.",
            _alert_rows(tid, offered, changed),
        ),
    ]
    forms = []
    if can_open("standard_answers.client", tenant_id=tid):
        forms.append(_answers_row(tid))
    if client_settings.SHARE_KEY in offered:
        forms.append(_share_row(tid, changed))
    out.insert(0, Area("Forms and evidence", "What insurance and supplier forms say about this client.", forms))
    reports = _report_rows(tid, changed)
    if can("settings.manage"):
        reports.insert(0, _stationery_row(tid, changed))
    out.append(Area("Reports", "What this client's reports look like and are worked out with.", reports))
    if client_settings.PARTS_KEY in offered:
        about = "What's kept about this client in your documentation tool."
        out.append(Area("Documentation", about, [_parts_row(tid, changed)]))
    about = "Whether this client's security data is read through the day as well as every night."
    out.insert(2, Area("Data collection", about, [_daytime_row(tid, changed)]))
    about = "Who and what counts when you charge for people or computers."
    out.append(Area("Seats to bill", about, [_seats_row(tid, changed)]))
    if row := _assistants_row(tid):
        out.append(Area("AI assistants", "Whether your team may read this client with an AI assistant.", [row]))
    if client_settings.LOOKUP_KEY in offered:
        about = "Whether registries are asked when this client's domain names run out."
        out.append(Area("Domain lookups", about, [_lookup_row(tid, changed)]))
    if can("settings.manage"):  # what the MSP adds to prices is only on Licence prices, which needs this too
        out.append(Area("Licence prices", "What this client pays for its licences.", [_margin_row(tenant)]))
    _say_which_group(tid, [r for a in out for r in a.rows])
    return out


def keys_of(row_key: str) -> tuple[str, ...]:
    """The settings one row of the page shows."""
    if group := _group(row_key):
        return group.keys
    return client_settings.SEAT_KEYS if row_key == SEATS_ROW else (row_key,)


def _say_which_group(tenant_id: int, rows: list[Row]) -> None:
    """Which of the client's groups a value comes from, and what a group it doesn't come from says."""
    said = client_settings.from_groups(g.db, tenant_id, client_settings.GROUP_KEYS)
    for row in rows:
        here = {k: said[k] for k in keys_of(row.key) if k in said}
        winners = " and ".join(dict.fromkeys(found[0].name for found in here.values()))
        if row.own:
            row.below = winners
            continue
        row.source = winners
        lost = [
            f"{other.name} says {raw_words(k, other.value)}, but {found[0].name} comes first."
            for k, found in here.items()
            for other in found[1:]
            if other.value != found[0].value
        ]
        row.note = " ".join(lost[:2])


def group_areas(group) -> list[Area]:
    """The same settings for a client group, but for what's one client's (its letter and logo, its answers)."""
    who = InGroup(group["id"])
    changed, offered = client_settings.changed(g.db, who), _offered(who)
    evidence = [_share_row(who, changed)] if client_settings.SHARE_KEY in offered else []
    record = [_parts_row(who, changed)] if client_settings.PARTS_KEY in offered else []
    lookups = [_lookup_row(who, changed)] if client_settings.LOOKUP_KEY in offered else []
    out = [
        Area("Forms and evidence", "What auditors can be given about these clients.", evidence),
        Area("Client portal", "What the clients' own people see when they sign in.", [_support_row(who, changed)]),
        Area("Data collection", "Whether security data is read through the day too.", [_daytime_row(who, changed)]),
        Area(
            "Data retention",
            "How long these clients' history is kept. A shorter period deletes what's older at the next daily "
            "clean-up; Office Sentry shows you what would go before it saves.",
            _retention_rows(who, offered, changed),
        ),
        Area(
            "Alerts",
            "Which alerts about these clients are sent. Where they go is the same for all clients.",
            _alert_rows(who, offered, changed),
        ),
        Area("Reports", "What these clients' reports are worked out with.", _report_rows(who, changed)),
        Area("Documentation", "What's kept about these clients in your documentation tool.", record),
        Area("Seats to bill", "Who and what counts when you charge for people or computers.", _rule_rows(who, changed)),
        Area("Domain lookups", "Whether registries are asked when domain names run out.", lookups),
        Area("Licence prices", "What these clients pay for their licences.", [_margin_row(None, who)]),
    ]
    _say_who_differs(who, [r for a in out for r in a.rows if r.own])
    return out


def _rule_rows(who: InGroup, changed) -> list[Row]:
    """What counts as a seat, a row for each rule."""
    here, all_clients = seats.rules(g.db, who), seats.rules(g.db)
    rows = []
    for name in seats.NAMES:
        key = seats.PREFIX + name
        now, default = getattr(here, name), getattr(all_clients, name)
        by, at = changed.get(key, ("", ""))
        rows.append(
            Row(
                key,
                seats.LABELS[name],
                seats.words(name, now),
                seats.words(name, default),
                key in changed,
                by,
                at,
                kind="names" if name == "names" else "choice",
                value=seats.stored(name, now),
                options=dict(seats.OPTIONS.get(name, ())),
            )
        )
    return rows


def _say_who_differs(group: InGroup, rows: list[Row]) -> None:
    """The clients in the group that don't follow it: they have their own value, or another group comes first."""
    members = [
        t
        for t in g.db.execute(
            "SELECT t.* FROM tenants t JOIN tenant_group_members m ON m.tenant_id = t.id"
            " WHERE m.group_id = ? AND t.archived_at IS NULL ORDER BY t.name COLLATE NOCASE",
            (group.id,),
        )
    ]
    own = client_settings.every(g.db, client_settings.KEYS)
    said = {t["id"]: client_settings.from_groups(g.db, t["id"], client_settings.GROUP_KEYS) for t in members}
    ours = client_settings.own(g.db, group, client_settings.GROUP_KEYS)
    for row in rows:
        keys = [k for k in keys_of(row.key) if k in ours]
        other = [
            t["name"]
            for t in members
            if any(
                k in own.get(t["id"], {})
                or (k == MARGIN and licences.own_margin(t) is not None)
                or said[t["id"]][k][0].group_id != group.id
                for k in keys
            )
        ]
        if other:
            names = ", ".join(other[:3]) + (f" and {len(other) - 3} more" if len(other) > 3 else "")
            row.note = f"Not {names}: a client's own value or a group higher up comes first."


@bp.get("/tenants/<int:tenant_id>/overrides")
@needs("clients.manage", kind="staff")
def page(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    areas = _areas(tenant)
    return render_template(
        "client_overrides.html",
        tenant=tenant,
        areas=areas,
        own=sum(r.own for a in areas for r in a.rows),
        grouped=sum(bool(r.source) for a in areas for r in a.rows),
        editable=can("settings.manage") and not g.public_demo,
        support_limits=SUPPORT_LIMITS,
        anchor=anchor,
    )


# -- Saving ---------------------------------------------------------------------------------------------


def asks_for_all_clients() -> bool:
    """Whether the same change for all clients asks people to confirm it's them. Leaving a client out of domain lookups
    or auditor links doesn't; putting it back in sends its names out or opens its links, as turning them on does."""
    key = request.form.get("key")
    if key in LEAVES_OUT:
        return request.form.get("action") == "clear" or request.form.get("value") == client_settings.IN
    return key in GROUPS or key in {
        *client_settings.RETENTION_KEYS,
        *client_settings.ALERT_KEYS,
        *client_settings.TICKET_KEYS,
        client_settings.DAYTIME_KEY,
        client_settings.PHONE_KEY,
        client_settings.PARTS_KEY,
    }


LEAVES_OUT = (client_settings.LOOKUP_KEY, client_settings.SHARE_KEY)  # a client can only be left out of these
# What this page saves: not what has a page of its own, and the ticket fields only with the others of their row.
SAVED_HERE = client_settings.KEYS - {
    *client_settings.SEAT_KEYS,
    client_settings.STANDARD_KEY,
    client_settings.STATIONERY_KEY,
} - {key for group in GROUPS.values() for key in group.keys} | {MARGIN, *GROUPS}
GROUP_SAVED = SAVED_HERE | set(client_settings.SEAT_KEYS)  # what a group's page saves


@bp.post("/tenants/<int:tenant_id>/overrides")
@needs("clients.manage", "settings.manage", kind="staff")
@confirm_first(
    "change what's sent, shared, read or kept for one client",
    when=asks_for_all_clients,
)
def save(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    key, action = request.form.get("key", ""), request.form.get("action", "")
    if action not in ("save", "clear") or key not in SAVED_HERE:
        abort(400)
    clear = action == "clear"
    if key in client_settings.RETENTION_KEYS:
        return _save_retention(tenant, key, clear)
    if key == MARGIN:
        return _save_margin(tenant, clear)
    if group := _group(key):
        return _save_group(tenant, group, clear)
    if key == client_settings.PARTS_KEY:
        return _save_parts(tenant, clear)
    raw = None
    if not clear:
        raw, problem = _support() if key == client_settings.SUPPORT_KEY else _text_value(key)
        if problem:
            flash(problem, "error")
            return _back(tenant, key)
    with transaction(g.db):
        store(tenant["id"], key, raw)
        if key == client_settings.LOOKUP_KEY:
            domain_lookups.stop(g.db, tenant["id"])
    return _done(tenant, key, clear)


def _back(tenant, key: str):
    return redirect(url_for("client_overrides.page", tenant_id=tenant["id"], _anchor=anchor(key)))


def anchor(key: str) -> str:
    return key.replace(".", "-").replace("_", "-")


def _done(tenant, key: str, clear: bool, note: str = ""):
    said = client_settings.from_groups(g.db, tenant["id"], keys_of(key)) if clear else {}
    group = " and ".join(dict.fromkeys(found[0].name for found in said.values()))
    words = (BACK_TO_GROUP if group else BACK) if clear else SAVED
    flash(" ".join(x for x in (words.format(name=tenant["name"], group=group), note) if x), "success")
    return _back(tenant, key)


def _text_value(key: str) -> tuple[str, str | None]:
    """The value in the form, and why it can't be saved."""
    if key in LEAVES_OUT:
        value = request.form.get("value") or client_settings.OUT
        if value not in (client_settings.OUT, client_settings.IN):
            abort(400)
        return value, None
    if key in TICKS:
        return ",".join(k for k in TICKS[key] if k in request.form.getlist("value")), None
    value = request.form.get("value", "").strip()
    if key.endswith(".due_hours"):
        if value and not (value.isdecimal() and 1 <= int(value) <= ticketing.MAX_DUE_HOURS):
            return "", f"Give the due date as 1 to {ticketing.MAX_DUE_HOURS} hours, or leave it empty for none."
        return value, None
    if key == laptops.PRICE_KEY:
        price = laptops.parse_price(value)
        return f"{price or 0:.2f}", None if price else f"Enter an amount up to {laptops.PRICE_MAX:,}."
    if key == client_settings.DAYTIME_KEY:
        options = daytime.CHOICES
    else:
        options = alerts.ALERT_SEVERITIES if key.endswith(".min_severity") else CHOICES[key]
    if value not in options:
        abort(400)
    return value, None


def opens_parts(tenant_id: int, parts) -> bool:
    """Whether this person can open every report these parts of a client's record are made from."""
    opens = opens_on(tenant_id)
    return all(opens(report) for part in parts for report in content.PARTS[part].reports)


def _save_parts(tenant, clear: bool):
    """What the client's record in Hudu or IT Glue says. Nobody sends what they couldn't look at first."""
    tid, key = tenant["id"], client_settings.PARTS_KEY
    raw = None if clear else _text_value(key)[0]
    if raw == "":
        flash("Choose at least one part, or switch the client off on its Documentation page.", "error")
        return _back(tenant, key)
    before = documentation.chosen_parts(documentation.load(g.db, tid))
    after = documentation.chosen_parts(documentation.load(g.db, Inherits(tid)) if clear else {key: raw})
    row = documentation.client(g.db, tid)
    if row and row["on_at"] and not opens_parts(tid, set(after) - set(before)):
        flash("Your account can't open everything that would be sent, so ask someone who can.", "error")
        return _back(tenant, key)
    with transaction(g.db):
        store(tid, key, raw)
        look_again(tid)
    return _done(tenant, key, clear)


def look_again(tenant_id: int) -> None:
    """Its record in Hudu or IT Glue is looked at again now, not only after its next collection."""
    g.db.execute(
        "UPDATE documentation_clients SET checked_at = NULL WHERE tenant_id = ? AND on_at IS NOT NULL", (tenant_id,)
    )


def _support() -> tuple[str | None, str | None]:
    parts = {p: one_line(request.form.get(f"support_{p}", ""))[:limit] for p, limit in SUPPORT_LIMITS.items()}
    if not any(parts.values()):
        return None, "Enter a name, email or phone number, or use the default."
    if parts["email"] and not valid_email(parts["email"]):
        return None, "Enter a support email like help@harbourit.example."
    return json.dumps(parts), None


def store(who: Who, key: str, raw: str | None, words: str = "", name: str = "") -> None:
    """Save (``raw``) or clear (None) one value and say so in the activity log, unless nothing changed. Call it in a
    transaction. ``words`` replaces the value in the log, and ``name`` is the group's when it's for one."""
    before = client_settings.own(g.db, who, (key,)).get(key)
    if raw == before:
        return
    by = g.user["username"]
    what, tenant_id = ("client", who) if isinstance(who, int) else ("group", None)
    title = f"{name}, {title_of(key)}" if name else title_of(key)
    if raw is None:
        client_settings.clear(g.db, who, key)
        audit(g.db, by, f"{what}_setting_cleared", tenant_id, f"{title}: back to the default")
        return
    client_settings.save(g.db, who, key, raw, by)
    if not words and key == client_settings.SUPPORT_KEY:  # which lines are filled in, never whose they are
        words = ", ".join(SUPPORT_LABELS[p] for p, v in json.loads(raw).items() if v)
    audit(g.db, by, f"{what}_setting_changed", tenant_id, f"{title}: {words or raw_words(key, raw)}")


def group_typed(key: str, clear: bool) -> tuple[dict[str, str | None], str | None]:
    """What a group's form says, as it's stored (None: nothing of its own), and why it can't be saved."""
    if group := _group(key):
        return group_values(group, clear), None
    if clear:
        return {key: None}, None
    if key in client_settings.RETENTION_KEYS:
        name = key.removeprefix(client_settings.RETENTION)
        value, problem = retention.validate_one(name, request.form)
        return {key: None if problem else retention.stored_value(name, value)}, problem
    if key == MARGIN:
        margin = licences.parse_margin(request.form.get("value", ""))
        return {key: None if margin is None else f"{margin:g}"}, MARGIN_PROBLEM if margin is None else None
    if key in client_settings.SEAT_KEYS:
        name = key.removeprefix(seats.PREFIX)
        value = seats.parse(name, request.form.get("value", ""))
        if value is None:
            abort(400)
        return {key: seats.stored(name, value)}, None
    raw, problem = _support() if key == client_settings.SUPPORT_KEY else _text_value(key)
    if key == client_settings.PARTS_KEY and not raw:
        problem = "Choose at least one part, or switch clients off on their Documentation page."
    return {key: raw}, problem


MARGIN_PROBLEM = f"Enter a percentage from {licences.MARGIN_MIN:g} to {licences.MARGIN_MAX:g}."


def _save_margin(tenant, clear: bool):
    margin = None if clear else licences.parse_margin(request.form.get("value", ""))
    if margin is None and not clear:
        flash(MARGIN_PROBLEM, "error")
        return _back(tenant, MARGIN)
    with transaction(g.db):
        set_margin(tenant, margin)
    return _done(tenant, MARGIN, clear)


def set_margin(tenant, own: float | None) -> None:
    """Give a client its own licence margin, or (None) let it follow the MSP's; call it in a transaction."""
    if own == licences.own_margin(tenant):
        return
    g.db.execute("UPDATE tenants SET price_margin = ? WHERE id = ?", (own, tenant["id"]))
    detail = "follows yours" if own is None else margin_words(own)
    audit(g.db, g.user["username"], "price_margin_changed", tenant["id"], detail)


def _save_retention(tenant, key: str, clear: bool):
    """Save one period, asking first when it would delete anything that isn't due to go already."""
    tid, name = tenant["id"], key.removeprefix(client_settings.RETENTION)
    old = retention.plan(g.db, app_config())
    if clear:
        value = getattr(retention.load(g.db, app_config(), Inherits(tid)), name)
    else:
        value, problem = retention.validate_one(name, request.form)
        if problem:
            flash(problem, "error")
            return _back(tenant, key)
    before = old.policy(tid)
    after = replace(before, **{name: value})
    lost = retention.losses(g.db, app_config(), old, replace(old, own={**old.own, tid: after}), tid)
    token = retention.change_token(before, after)
    if lost and not confirm_change.agreed(token):
        return confirm_change.ask(
            f"Delete older history for {tenant['name']}?",
            token=token,
            button="Save and delete older history",
            # This page answers a POST to the same address, and a link that only adds an anchor to the address it's
            # on doesn't load anything, so Cancel's differs.
            back=url_for("client_overrides.page", tenant_id=tid, cancelled=1, _anchor=anchor(key)),
            tenant=tenant,
            active="overrides",
            danger=True,
            lead=f"This keeps less of {tenant['name']}'s history than now. No other client is affected.",
            notes=RETENTION_NOTES,
            losses=lost,
        )
    with transaction(g.db):
        if retention.load(g.db, app_config(), tid) != before:  # someone changed it since the losses were counted
            flash("The retention settings changed while you were saving. Check them and try again.", "error")
            return _back(tenant, key)
        store(
            tid,
            key,
            None if clear else retention.stored_value(name, value),
            f"{retention.describe(name, getattr(before, name))} → {retention.describe(name, value)}",
        )
        if less := retention.shortened(before, after):
            audit(g.db, g.user["username"], "retention_shortened", tid, f"{tenant['name']}, {'; '.join(less)}")
    return _done(tenant, key, clear, TAKES_EFFECT if before != after else "")


RETENTION_NOTES = (
    "It's deleted at the next daily clean-up, within a day. Changing the setting back before then keeps it; after "
    "that it can only come back from a backup.",
    "Backups made before then still hold it until they're replaced by newer ones.",
)


# -- Which clients differ --------------------------------------------------------------------------------


@dataclass
class Differs:
    """A client, or a client group, that doesn't follow a setting for all clients."""

    name: str
    items: list[tuple[str, str]]  # (setting, its value)
    href: str  # "" when they can't open it
    group: bool = False


def differing(*keys: str) -> list[Differs]:
    """The client groups, in the order they win, then the clients by name, with a value of their own for any of
    ``keys``, with what it is."""
    stored = client_settings.every(g.db, keys)
    out = differing_groups(*keys)
    for t in _clients():
        own = stored.get(t["id"])
        if not own:
            continue
        items = [(title_of(k), raw_words(k, own[k])) for k in keys if k in own]
        out.append(_differs(t, next(k for k in keys if k in own), items))
    return out


def differing_groups(*keys: str) -> list[Differs]:
    stored = client_settings.every_groups(g.db, keys)
    out = []
    for group in client_settings.ranked(g.db):
        if own := stored.get(group["id"]):
            items = [(title_of(k), raw_words(k, own[k])) for k in keys if k in own]
            first = next(k for k in keys if k in own)
            row = _group_of(first)
            at = anchor(row.key if row else first)
            href = url_for("group_settings.page", group_id=group["id"], _anchor=at) if manages_groups() else ""
            out.append(Differs(group["name"], items, href, group=True))
    return out


def differing_answers() -> list[Differs]:
    """The clients with an answer of their own to something a standard answer can be written for."""
    counts = standard_answers.own_counts(g.db, evidence_answers.STANDARD)
    return [
        Differs(
            t["name"],
            [("Answers of its own", str(counts[t["id"]]))],
            url_for("standard_answers.client", tenant_id=t["id"]),
        )
        for t in _clients()
        if t["id"] in counts
    ]


# Where a setting is given to one client, when that isn't Defaults and overrides.
OWN_PAGES = {
    "client_portal": "client_portal.client",
    "answers": "standard_answers.client",
    "seats": "seats.client_rules",
    "stationery": "stationery.client",
}


@bp.app_template_global("clients_to_pick")
def _to_pick(what: str) -> list:
    """The clients somebody could give a value of their own from the page for all clients."""
    if one_company():
        return []  # there's nobody to differ from
    page_ = OWN_PAGES.get(what, "client_overrides.page")
    return [t for t in _clients() if can_open(page_, tenant_id=t["id"])]


@bp.app_template_global("groups_to_pick")
def _groups_to_pick(what: str) -> list:
    """The client groups somebody could give a value of their own from there."""
    if one_company() or not manages_groups() or (what not in GROUP_SAVED and what != "seats"):
        return []
    return tenant_groups.all_groups(g.db)


@bp.get("/admin/one-client")
@needs("clients.manage", kind="staff")
def pick():
    """From a setting's page for all clients to the same setting of one client, or of a client group."""
    chosen, what = request.args.get("tenant", ""), request.args.get("what", "")
    if chosen.startswith("group-"):
        if what not in GROUP_SAVED and what != "seats":
            abort(400)
        at = anchor(SEATS_ROW if what == "seats" else what)
        group_id = int(chosen.removeprefix("group-")) if chosen.removeprefix("group-").isdecimal() else 0
        return redirect(url_for("group_settings.page", group_id=group_id, _anchor=at))
    tenant = tenant_or_404(int(chosen) if chosen.isdecimal() else 0)
    if what in OWN_PAGES:
        return redirect(url_for(OWN_PAGES[what], tenant_id=tenant["id"]))
    if what not in SAVED_HERE:
        abort(400)
    return redirect(url_for(".page", tenant_id=tenant["id"], _anchor=anchor(what)))


def _clients():
    return visible_tenants(g.db, g.user, archived=True)


def _differs(tenant, key: str, items) -> Differs:
    if key in client_settings.SEAT_KEYS:
        href = url_for("seats.client_rules", tenant_id=tenant["id"])
    elif key == client_settings.STATIONERY_KEY:
        href = url_for("stationery.client", tenant_id=tenant["id"])
    else:
        group = _group_of(key)
        href = url_for("client_overrides.page", tenant_id=tenant["id"], _anchor=anchor(group.key if group else key))
    return Differs(tenant["name"], items, href)


def raw_words(key: str, raw: str) -> str:
    """Any stored value of a client's or a group's, in words."""
    if key == MARGIN:
        return margin_words(licences.parse_margin(raw) or 0)
    if key in client_settings.RETENTION_KEYS:
        name = key.removeprefix(client_settings.RETENTION)
        return retention.describe(name, retention.read(name, raw)).capitalize()
    if key == client_settings.SUPPORT_KEY:
        found = branding.parse_support(raw)
        return support_words(**found) if found else "Can't be read, so the default is shown"
    if key == client_settings.STATIONERY_KEY:
        return stationery.own_words(stationery.parse(raw)) or "Nothing of its own"
    if key in client_settings.SEAT_KEYS:
        name = key.removeprefix(seats.PREFIX)
        value = seats.parse(name, raw)
        return "Can't be read, so the default is used" if value is None else seats.words(name, value)
    return _words(key)(raw)


def everyone_words(key: str) -> str:
    """The setting for all clients, in words."""
    if key == MARGIN:
        return margin_words(licences.msp_margin(g.db))
    if key in client_settings.RETENTION_KEYS:
        name = key.removeprefix(client_settings.RETENTION)
        return retention.describe(name, getattr(retention.load(g.db, app_config()), name)).capitalize()
    if key == client_settings.SUPPORT_KEY:
        b = branding.load(g.db)
        return support_words(b.support_name, b.support_email, b.support_phone)
    if key in client_settings.SEAT_KEYS:
        name = key.removeprefix(seats.PREFIX)
        return seats.words(name, getattr(seats.rules(g.db), name))
    if key in LEAVES_OUT:
        return _words(key)(client_settings.IN)
    if key == client_settings.DAYTIME_KEY:
        return _words(key)(daytime.setting(g.db))
    if key in client_settings.REPORT_KEYS:
        return _words(key)(_report_values(None)[key])
    if key == client_settings.PARTS_KEY:
        return _words(key)(documentation.load(g.db)[key])
    if key in client_settings.ALERT_KEYS:
        return _words(key)(alerts.settings(g.db)[key])
    return _words(key)(_desk_of(key).settings(g.db)[key])
