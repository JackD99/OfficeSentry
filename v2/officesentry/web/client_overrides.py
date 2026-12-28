"""A client's *Defaults and overrides* page (its Settings tab): every setting for all clients that one client may
differ in, the value in force and where it comes from, with one form to give it its own value and one button to go
back to the default.

``client_settings.py`` says which settings those are and stores them; the modules that own them work out the value
in force. The client portal's choices, the licence margin and whether AI assistants may read the client were per
client before this and keep their own storage; they're listed here so one page answers "what's different about this
client?". ``differing`` is the other way round: which clients differ, for the page of each all-clients setting.
"""

from __future__ import annotations

import json
from collections.abc import Callable
from dataclasses import dataclass, field, replace

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import alerts, client_portal, client_settings, daytime, domain_lookups, licences, retention, seats
from ..api import assistants, tokens
from ..auditlog import addon
from ..db import audit, transaction
from ..desks import DESKS
from ..mailer import valid_email
from ..reports import branding
from ..text import one_line
from . import confirm_change
from .access import can, needs, tenant_or_404, visible_tenants
from .confirm import confirm_first
from .current import app_config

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
    kind: str = ""  # which fields the form draws: number | severity | ticks | choice | support | margin; "" has none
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
    if key == "alerts.min_severity" or key in client_settings.TICKET_KEYS:
        return severity_words
    return lambda value: ticked_words(
        value, alerts.ACTIVITY_ALERTS if key == "alerts.activity" else alerts.AUDIT_ALERTS
    )


TEXT_TITLES = {
    "alerts.min_severity": "New findings that alert",
    "alerts.activity": "Changes that alert",
    "alerts.audit": "Files and mailbox alerts",
    "autotask.min_severity": "New findings that make a ticket",
    "connectwise.min_severity": "New findings that make a ticket in ConnectWise",
    "halopsa.min_severity": "New findings that make a ticket in HaloPSA",
}
SUPPORT_TITLE = "Who its people contact"
DAYTIME_TITLE = "How often it's read"
LOOKUP_TITLE, LOOKED_UP, LEFT_OUT = "Its domain names", "Looked up", "Left out"
MARGIN_TITLE = "Licence margin"


def title_of(key: str) -> str:
    if key == MARGIN:
        return MARGIN_TITLE
    if key == client_settings.SUPPORT_KEY:
        return SUPPORT_TITLE
    if key == client_settings.LOOKUP_KEY:
        return LOOKUP_TITLE
    if key == client_settings.DAYTIME_KEY:
        return DAYTIME_TITLE
    if key in client_settings.SEAT_KEYS:
        return seats.LABELS[key.removeprefix(seats.PREFIX)]
    return TEXT_TITLES.get(key) or retention.LABELS[key.removeprefix(client_settings.RETENTION)]


# -- The page -------------------------------------------------------------------------------------------


def _offered(tenant_id: int) -> frozenset[str]:
    """The settings worth showing: one for something switched off is left out, unless the client has its own value
    (which would otherwise apply, unseen, the day it's switched on)."""
    off = set()
    if not addon.enabled(g.db):
        off |= {"alerts.audit", "retention.history_activity_months"}
    for desk in DESKS:
        if not desk.ready(desk.settings(g.db)):
            off |= set(desk.client_keys)
    if not domain_lookups.enabled(g.db):
        off.add(client_settings.LOOKUP_KEY)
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
        severity = key.endswith("min_severity")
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
                kind="severity" if severity else "ticks",
                value=now[key] if severity else now[key].split(","),
                options={s: severity_words(s) for s in alerts.ALERT_SEVERITIES}
                if severity
                else (alerts.ACTIVITY_ALERTS if key == "alerts.activity" else alerts.AUDIT_ALERTS),
            )
        )
    return rows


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
                *(
                    row
                    for desk in DESKS
                    for row in _text_rows(
                        desk.client_keys, desk.settings(g.db), desk.settings(g.db, tid), offered, changed
                    )
                ),
            ],
        ),
    ]
    about = "Whether this client's security data is read through the day as well as every night."
    out.insert(1, Area("Data collection", about, [_daytime_row(tid, changed)]))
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
    doesn't; putting it back in sends its names out, as turning them on does."""
    key = request.form.get("key")
    if key == client_settings.LOOKUP_KEY:
        return request.form.get("action") == "clear"
    return key in {*client_settings.RETENTION_KEYS, *client_settings.ALERT_KEYS, client_settings.DAYTIME_KEY}


@bp.post("/tenants/<int:tenant_id>/overrides")
@needs("clients.manage", "settings.manage", kind="staff")
@confirm_first(
    "change a client's alerts, domain lookups, how often it's read or how long its data is kept",
    when=_asks_for_all_clients,
)
def save(tenant_id: int):
    tenant = tenant_or_404(tenant_id)
    key, action = request.form.get("key", ""), request.form.get("action", "")
    if action not in ("save", "clear") or key not in (client_settings.KEYS - set(client_settings.SEAT_KEYS) | {MARGIN}):
        abort(400)
    clear = action == "clear"
    if key in client_settings.RETENTION_KEYS:
        return _save_retention(tenant, key, clear)
    if key == MARGIN:
        return _save_margin(tenant, clear)
    raw = None
    if not clear:
        raw, problem = _support() if key == client_settings.SUPPORT_KEY else (_text_value(key), None)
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


def _text_value(key: str) -> str:
    if key == client_settings.LOOKUP_KEY:
        return domain_lookups.OUT
    if key == client_settings.DAYTIME_KEY:
        value = request.form.get("value", "")
        if value not in daytime.CHOICES:
            abort(400)
        return value
    if key.endswith("min_severity"):
        value = request.form.get("value", "")
        if value not in alerts.ALERT_SEVERITIES:
            abort(400)
        return value
    options = alerts.ACTIVITY_ALERTS if key == "alerts.activity" else alerts.AUDIT_ALERTS
    return ",".join(k for k in options if k in request.form.getlist("value"))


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


def _clients():
    return visible_tenants(g.db, g.user, archived=True)


def _differs(tenant, key: str, items) -> Differs:
    if key in client_settings.SEAT_KEYS:
        href = url_for("seats.client_rules", tenant_id=tenant["id"])
    else:
        href = url_for("client_overrides.page", tenant_id=tenant["id"], _anchor=anchor(key))
    return Differs(tenant["id"], tenant["name"], items, href)


def _value_words(key: str, raw: str, tenant_id: int, plan) -> str:
    if key in client_settings.RETENTION_KEYS:
        name = key.removeprefix(client_settings.RETENTION)
        return retention.describe(name, getattr(plan.policy(tenant_id), name)).capitalize()
    if key == client_settings.SUPPORT_KEY:
        found = branding.parse_support(raw)
        return support_words(**found) if found else "Can't be read, so the default is shown"
    if key in client_settings.SEAT_KEYS:
        name = key.removeprefix(seats.PREFIX)
        value = seats.parse(name, raw)
        return "Can't be read, so the default is used" if value is None else seats.words(name, value)
    return _words(key)(raw)
