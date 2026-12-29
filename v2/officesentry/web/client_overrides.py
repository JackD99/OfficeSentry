"""A client's *Defaults and overrides* page (its Settings tab): every setting for all clients that one client may
differ in, the value in force and where it comes from, with one form to give it its own value and one button to go
back to the default.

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
    ticketing,
)
from ..api import assistants, tokens
from ..auditlog import addon
from ..db import audit, transaction
from ..desks import DESKS
from ..documentation import content
from ..documentation import settings as documentation
from ..mailer import valid_email
from ..reports import branding, evidence_answers, standard_answers, stationery
from ..text import one_line, plural
from . import confirm_change
from .access import can, can_open, needs, opens_on, tenant_or_404, visible_tenants
from .confirm import confirm_first
from .current import app_config
from .one_company import one_company

bp = Blueprint("client_overrides", __name__)

MARGIN = "price_margin"  # tenants.price_margin, not a client_settings key
SUPPORT_LIMITS = {"name": 80, "email": 254, "phone": 40}  # as the Branding page's
SUPPORT_LABELS = {"name": "name", "email": "email", "phone": "phone"}

SAVED = "Saved for {name} only."
BACK = "{name} follows the setting for all clients again."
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
        return lambda value: LEFT_OUT if value == domain_lookups.OUT else LOOKED_UP
    if key == client_settings.DAYTIME_KEY:
        return lambda value: daytime.CHOICES.get(value, daytime.CHOICES[daytime.STANDARD])
    if key == client_settings.SHARE_KEY:
        return lambda value: LEFT_OUT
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
LOOKUP_TITLE, LOOKED_UP, LEFT_OUT = "Its domain names", "Looked up", "Left out"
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


def _group_row(group: Group, default: dict, now: dict, changed) -> Row:
    own = [k for k in group.keys if k in changed]
    found = group.desk.choices(default)
    optional = {f"{group.desk.key}.{f.setting}" for f in group.desk.fields if not f.required}

    def said(s: dict) -> str:
        return "; ".join(f"{_short(group, k)}: {_ticket_choice_words(k, s[k])}" for k in own or group.keys)

    fields_ = []
    for key in group.keys:
        options = [(SAME, f"Same as all clients ({_ticket_choice_words(key, default[key])})")]
        if key in optional:
            options.append((PSA_DECIDES, f"{group.desk.name} decides"))
        options += [(str(v), label) for v, label, _ in found.get(group.desk.client_choices[key], [])]
        chosen = (now[key] or PSA_DECIDES) if key in own else SAME
        fields_.append({"name": key, "label": _short(group, key), "value": chosen, "options": options})
    by, at = max((changed[k] for k in own), key=lambda c: c[1], default=("", ""))
    return Row(group.key, group.title, said(now), said(default), bool(own), by, at, kind="fields", value=fields_)


def _save_group(tenant, group: Group, clear: bool):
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
    with transaction(g.db):
        for key, value in values.items():
            _store(tenant["id"], key, value)
    return _done(tenant, group.key, all(v is None for v in values.values()))


# -- The page -------------------------------------------------------------------------------------------


def _offered(tenant_id: int) -> frozenset[str]:
    """The settings worth showing: one for something switched off is left out, unless the client has its own value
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
    return client_settings.KEYS - (off - client_settings.own(g.db, tenant_id, client_settings.KEYS).keys())


def _retention_rows(tenant_id: int, offered, changed) -> list[Row]:
    default = retention.load(g.db, app_config())
    now = retention.load(g.db, app_config(), tenant_id)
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
                help=_pack_note(tenant_id, at) if name == "history_activity_months" else "",
                kind="number",
                value=value,
                suggest=next((v for v in (value, all_clients, getattr(shipped, name)) if v is not None), 365),
                limits=retention.LIMITS[name],
                unit=retention.UNITS.get(name, "day") + "s",
                forever=forever,
            )
        )
    return rows


def _pack_note(tenant_id: int, changed_at: str) -> str:
    """The add-on's consent pack tells the client how long its events are kept, so a later change needs saying."""
    row = g.db.execute("SELECT sent_at FROM audit_feeds WHERE tenant_id = ?", (tenant_id,)).fetchone()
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


def _ticket_rows(desk, tenant_id: int, offered, changed) -> list[Row]:
    default, now = desk.settings(g.db), desk.settings(g.db, tenant_id)
    names = ("min_severity", "events", "due_hours", "text")
    rows = _text_rows([f"{desk.key}.{n}" for n in names], default, now, offered, changed)
    groups = [_group_row(x, default, now, changed) for x in GROUPS.values() if x.desk is desk and set(x.keys) & offered]
    return [*rows[:2], *groups, *rows[2:]]


def _report_rows(tenant_id: int, changed) -> list[Row]:
    """What its reports are worked out with."""

    def values(tid: int | None) -> dict:
        price = laptops.price(g.db, tid)
        return {
            laptops.PRICE_KEY: f"{price:.2f}" if price else "",
            laptops.YEARS_KEY: str(laptops.replace_years(g.db, tid)),
            phone_numbers.FULL_KEY: "1" if phone_numbers.show_full(g.db, tid) else "0",
        }

    keys = client_settings.REPORT_KEYS
    return _text_rows(keys, values(None), values(tenant_id), keys, changed)


def _parts_row(tenant_id: int, changed) -> Row:
    key = client_settings.PARTS_KEY
    default, now = documentation.load(g.db), documentation.load(g.db, tenant_id)
    (row,) = _text_rows((key,), default, now, (key,), changed)
    row.help = f"In {documentation.label(default)}, if this client is switched on there."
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


def _share_row(tenant_id: int, changed) -> Row:
    key = client_settings.SHARE_KEY
    by, at = changed.get(key, ("", ""))
    return Row(
        key,
        TEXT_TITLES[key],
        LEFT_OUT if share_links.left_out(g.db, tenant_id) else "Allowed",
        "Allowed" if share_links.enabled(g.db) else "Off for every client",
        key in changed,
        by,
        at,
        help="Left out, nobody can make a link to this client's evidence, and those already made stop working.",
        kind="leave_out",
    )


def _support_row(tenant_id: int, changed) -> Row:
    default, now = branding.load(g.db), branding.load(g.db, tenant_id)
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


def _lookup_row(tenant_id: int, changed) -> Row:
    out = domain_lookups.left_out(g.db, tenant_id)
    by, at = changed.get(client_settings.LOOKUP_KEY, ("", ""))
    return Row(
        client_settings.LOOKUP_KEY,
        LOOKUP_TITLE,
        LEFT_OUT if out else LOOKED_UP,
        LOOKED_UP if domain_lookups.enabled(g.db) else "Off for every client",
        client_settings.LOOKUP_KEY in changed,
        by,
        at,
        help="Left out, no registry is asked about this client's names, and nobody is told when they run out.",
        kind="leave_out",
    )


def _daytime_row(tenant_id: int, changed) -> Row:
    now, default = daytime.choice(g.db, tenant_id), daytime.setting(g.db)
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


def _margin_row(tenant) -> Row:
    own, default = licences.own_margin(tenant), licences.msp_margin(g.db)
    return Row(
        MARGIN,
        MARGIN_TITLE,
        margin_words(default if own is None else own),
        margin_words(default),
        own is not None,
        help="Added to every licence price, for a client on a discount or another reseller. Negative for a discount.",
        kind="margin",
        value=f"{default if own is None else own:g}",
    )


def _seats_row(tenant_id: int, changed) -> Row:
    """What counts as a seat: a row for all its rules, which are set on a page of their own."""
    own = [k for k in client_settings.SEAT_KEYS if k in changed]
    here, all_clients = seats.rules(g.db, tenant_id), seats.rules(g.db)

    def said(r: seats.Rules) -> str:
        names = [k.removeprefix(seats.PREFIX) for k in own]
        return "; ".join(f"{seats.LABELS[n]}: {seats.words(n, getattr(r, n))}" for n in names) or "The same rules"

    by, at = max((changed[k] for k in own), key=lambda c: c[1], default=("", ""))
    return Row(
        client_settings.SEAT_KEYS[0],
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
            [
                *_text_rows(
                    client_settings.ALERT_KEYS, alerts.settings(g.db), alerts.settings(g.db, tid), offered, changed
                ),
                *(row for desk in DESKS for row in _ticket_rows(desk, tid, offered, changed)),
            ],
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
    return out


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
        editable=can("settings.manage") and not g.public_demo,
        support_limits=SUPPORT_LIMITS,
        anchor=anchor,
    )


# -- Saving ---------------------------------------------------------------------------------------------


def _asks_for_all_clients() -> bool:
    """Whether the same change for all clients asks people to confirm it's them. Leaving a client out of domain lookups
    or auditor links doesn't; putting it back in sends its names out or opens its links, as turning them on does."""
    key = request.form.get("key")
    if key in LEAVES_OUT:
        return request.form.get("action") == "clear"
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


@bp.post("/tenants/<int:tenant_id>/overrides")
@needs("clients.manage", "settings.manage", kind="staff")
@confirm_first(
    "change what's sent, shared, read or kept for one client",
    when=_asks_for_all_clients,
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
        _store(tenant["id"], key, raw)
        if key == client_settings.LOOKUP_KEY:
            domain_lookups.stop(g.db, tenant["id"])
    return _done(tenant, key, clear)


def _back(tenant, key: str):
    return redirect(url_for("client_overrides.page", tenant_id=tenant["id"], _anchor=anchor(key)))


def anchor(key: str) -> str:
    return key.replace(".", "-").replace("_", "-")


def _done(tenant, key: str, clear: bool, note: str = ""):
    flash(" ".join(x for x in ((BACK if clear else SAVED).format(name=tenant["name"]), note) if x), "success")
    return _back(tenant, key)


def _text_value(key: str) -> tuple[str, str | None]:
    """The value in the form, and why it can't be saved."""
    if key in LEAVES_OUT:
        return domain_lookups.OUT, None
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
    after = documentation.chosen_parts(documentation.load(g.db) if clear else {key: raw})
    row = documentation.client(g.db, tid)
    if row and row["on_at"] and not opens_parts(tid, set(after) - set(before)):
        flash("Your account can't open everything that would be sent, so ask someone who can.", "error")
        return _back(tenant, key)
    with transaction(g.db):
        _store(tid, key, raw)
        # Its record is looked at again now, not only after its next collection.
        g.db.execute(
            "UPDATE documentation_clients SET checked_at = NULL WHERE tenant_id = ? AND on_at IS NOT NULL", (tid,)
        )
    return _done(tenant, key, clear)


def _support() -> tuple[str | None, str | None]:
    parts = {p: one_line(request.form.get(f"support_{p}", ""))[:limit] for p, limit in SUPPORT_LIMITS.items()}
    if not any(parts.values()):
        return None, "Enter a name, email or phone number, or use the default."
    if parts["email"] and not valid_email(parts["email"]):
        return None, "Enter a support email like help@harbourit.example."
    return json.dumps(parts), None


def _store(tenant_id: int, key: str, raw: str | None, words: str = "") -> None:
    """Save (``raw``) or clear (None) one value and say so in the activity log, unless nothing changed. Call it in a
    transaction. ``words`` replaces the value in the log."""
    before = client_settings.own(g.db, tenant_id, (key,)).get(key)
    if raw == before:
        return
    who = g.user["username"]
    if raw is None:
        client_settings.clear(g.db, tenant_id, key)
        audit(g.db, who, "client_setting_cleared", tenant_id, f"{title_of(key)}: back to the default")
        return
    client_settings.save(g.db, tenant_id, key, raw, who)
    if not words and key == client_settings.SUPPORT_KEY:  # which lines are filled in, never whose they are
        words = ", ".join(SUPPORT_LABELS[p] for p, v in json.loads(raw).items() if v)
    audit(g.db, who, "client_setting_changed", tenant_id, f"{title_of(key)}: {words or _words(key)(raw)}")


def _save_margin(tenant, clear: bool):
    margin = None if clear else licences.parse_margin(request.form.get("value", ""))
    if margin is None and not clear:
        flash(f"Enter a percentage from {licences.MARGIN_MIN:g} to {licences.MARGIN_MAX:g}.", "error")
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
        value = getattr(old.default, name)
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
        _store(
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
    """A client that doesn't follow a setting for all clients."""

    tenant_id: int
    name: str
    items: list[tuple[str, str]]  # (setting, its value for this client)
    href: str


def differing(*keys: str) -> list[Differs]:
    """The clients with a value of their own for any of ``keys``, by name, with what it is."""
    if keys == (MARGIN,):
        found = {t["id"]: t for t in _clients() if licences.own_margin(t) is not None}
        return [_differs(t, MARGIN, [(MARGIN_TITLE, margin_words(licences.own_margin(t)))]) for t in found.values()]
    stored = client_settings.every(g.db, keys)
    plan = retention.plan(g.db, app_config()) if set(keys) & set(client_settings.RETENTION_KEYS) else None
    out = []
    for t in _clients():
        own = stored.get(t["id"])
        if not own:
            continue
        items = [(title_of(k), _value_words(k, own[k], t["id"], plan)) for k in keys if k in own]
        out.append(_differs(t, next(k for k in keys if k in own), items))
    return out


def differing_answers() -> list[Differs]:
    """The clients with an answer of their own to something a standard answer can be written for."""
    counts = standard_answers.own_counts(g.db, evidence_answers.STANDARD)
    return [
        Differs(
            t["id"],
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


@bp.get("/admin/one-client")
@needs("clients.manage", kind="staff")
def pick():
    """From a setting's page for all clients to the same setting of one client."""
    tenant = tenant_or_404(request.args.get("tenant", type=int) or 0)
    what = request.args.get("what", "")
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
    return Differs(tenant["id"], tenant["name"], items, href)


def _value_words(key: str, raw: str, tenant_id: int, plan) -> str:
    if key in client_settings.RETENTION_KEYS:
        name = key.removeprefix(client_settings.RETENTION)
        return retention.describe(name, getattr(plan.policy(tenant_id), name)).capitalize()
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
