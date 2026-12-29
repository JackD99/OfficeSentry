"""Settings, Autotask PSA, ConnectWise PSA and HaloPSA: the same page for each (``ticketing.Desk``). The connection,
the ticket defaults, each client's company and the tickets made. Autotask's buttons do their work here; for a desk whose
keys only the worker can open (``Desk.sealed``), the worker does it and the page shows how it's going."""

from __future__ import annotations

import re

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import alerts, outside_services
from ..db import audit, transaction
from ..desks import DESKS
from ..text import plural
from ..ticketing import BUTTONS, EVENTS, HELD, MAX_DUE_HOURS, PRIORITY_SEVERITIES, Desk, TicketError
from . import client_overrides, settings_now
from .access import needs, visible_tenants
from .confirm import confirm_first
from .current import app_config, app_vault

_LISTED_ID = re.compile(r"\(#(\d+)\)\s*$")


def listed_name(name: str, company_id: int) -> str:
    """How a company is written in the client table and its list, so two companies with one name differ."""
    return f"{name} (#{company_id})"


def _company(text: str, listed) -> dict | None:
    """The company typed in a box: "Name (#id)" as the list offers, or a name only one company has."""
    if m := _LISTED_ID.search(text):
        matches = [c for c in listed if c["company_id"] == int(m.group(1))]
    else:
        matches = [c for c in listed if c["name"].lower() == text.strip().lower()]
    return dict(matches[0]) if len(matches) == 1 else None


def _state(row) -> str:
    if row["resolved_at"]:
        return "cleared"
    if row["ticket_id"]:
        return "unfinished" if row["details"] or row["error"] else "created"
    if row["retry_at"]:
        return "retrying"
    return "held" if (row["error"] or "").startswith(HELD) else "failed"


def _shared(tenants, mapped: dict[int, dict]) -> dict[int, list[str]]:
    """For each client whose company is another client's too: whose."""
    by_company: dict[int, list] = {}
    for t in tenants:
        if t["id"] in mapped:
            by_company.setdefault(mapped[t["id"]]["company_id"], []).append(t)
    return {
        t["id"]: [o["name"] for o in same if o["id"] != t["id"]]
        for same in by_company.values()
        if len(same) > 1
        for t in same
    }


def _page(desk: Desk, asking: list[dict] | None = None):
    """The page. ``asking``: the matches it wants to be told twice."""
    s = desk.settings(g.db)
    tenants = visible_tenants(g.db, g.user)
    mapped = desk.mappings(g.db)
    listed = desk.company_list(g.db)
    own = desk.own_company(s)
    task = request.args.get("task", type=int)
    return render_template(
        "ticketing.html",
        desk=desk,
        # Without the desk's key in front: s.enabled, s.queue.
        s={k.removeprefix(f"{desk.key}."): v for k, v in s.items()},
        asking=asking or [],
        connected=desk.connected(s),
        saved=desk.credentials_saved(s),
        address=desk.address(s),
        # What the worker is doing for a button this person pressed, or found.
        work=outside_services.view(g.db, task, desk.key, g.user["username"]) if desk.sealed and task else None,
        choices=desk.choices(s),
        events=EVENTS,
        chosen=desk.chosen_events(s),
        severities=alerts.ALERT_SEVERITIES,
        priority_severities=PRIORITY_SEVERITIES,
        missing=desk.missing(s),
        companies=listed,
        own=next((listed_name(c["name"], c["company_id"]) for c in listed if c["company_id"] == own), ""),
        tenants=tenants,
        mapped=mapped,
        shared=_shared(tenants, mapped),
        suggested=desk.suggestions(g.db, tenants),
        unlike={t["id"] for t in tenants if desk.unlike(t, mapped.get(t["id"]))},
        unsure=desk.unsure_account(s),
        unmapped=sum(1 for t in tenants if t["id"] not in mapped),
        tickets=[_ticket(desk, s, t) for t in desk.recent(g.db)],
        elsewhere=[_ticket(desk, s, t) for t in desk.elsewhere(g.db, s)],
        listed_name=listed_name,
        differing=client_overrides.differing(*desk.client_keys),
    )


def _ticket(desk: Desk, s: dict, row) -> dict:
    # A ticket from another account has an ID that's something else's in this one.
    link = None if row["old_account"] else desk.ticket_link(s, row["ticket_id"])
    why = (row["error"] or "").removeprefix(HELD)
    return {"row": row, "state": _state(row), "link": link, "error": why[:1].upper() + why[1:]}


def _press(desk: Desk, what: str, anchor: str = "", **payload):
    """Do what a button asks for, here or in the worker, and go back to the page."""
    username, task = g.user["username"], None
    if desk.sealed:
        try:
            task = outside_services.queue(g.db, desk.key, what, username, **payload)
        except outside_services.ServiceError as exc:
            flash(str(exc), "error")
    else:
        _press_here(desk, what, **payload)
    return redirect(url_for(desk.endpoint, task=task, _anchor=None if task else anchor or None))


def _press_here(desk: Desk, what: str, **payload) -> None:
    press = BUTTONS[what]
    try:
        flash(press(desk, g.db, app_vault(), g.user["username"], base_url=app_config().base_url, **payload), "success")
    except TicketError as exc:
        flash(str(exc), "error")


def _choice(form_key: str, field: str, found: dict) -> str | None:
    """A ticket field's chosen value: one of the PSA's choices, or empty. None when it's neither."""
    value = request.form.get(form_key, "").strip()
    if not value:
        return ""
    return value if any(str(v) == value for v, _, _ in found.get(field, [])) else None


def _connection(desk: Desk, current: dict) -> tuple[dict, list[str], str | None]:
    """What was typed to connect: (values to save, the fields that changed, why it can't be saved). A key's value is as
    it was typed (``_save_connection``)."""
    values, changed = {}, []
    for c in desk.credentials:
        typed, key = request.form.get(c.field, "").strip(), f"{desk.key}.{c.stored}"
        if len(typed) > (500 if c.secret else 200):
            abort(400)
        if c.secret:
            if typed:
                values[key] = typed
                changed.append(c.field)
            continue
        if typed:
            typed, problem = desk.tidy(c, typed)
            if problem:
                return {}, [], problem
        if typed != current[key]:
            values[key] = typed
            changed.append(c.field)
    account = {c.field for c in desk.credentials if c.account}
    keys = {c.field for c in desk.credentials if c.secret}
    saved = any(current.get(f"{desk.key}.{c.stored}") for c in desk.credentials if c.secret)
    if account & set(changed) and saved and not keys <= set(changed):
        return {}, [], f"To connect to another account or address, enter its {desk.keys_word} as well."
    return values, changed, None


def _fields(desk: Desk, current: dict, found: dict) -> dict:
    """The ticket fields, offered once the connection was checked."""
    values: dict[str, str] = {}
    if not found:
        return values
    for f in desk.fields:
        value = _choice(f.setting, f.choices, found)
        parent = f"{desk.key}.{f.within}"
        if f.within and values.get(parent) != current[parent]:
            value = ""  # another board has its own statuses: they're read after saving, and chosen then
        if value is None:
            abort(400)
        values[f"{desk.key}.{f.setting}"] = value
    for severity in PRIORITY_SEVERITIES:
        value = _choice(f"priority_{severity}", "priority", found)
        if value is None:
            abort(400)
        values[f"{desk.key}.priority_{severity}"] = value
    return values


def _save_connection(desk: Desk, values: dict, changed: list[str]) -> None:
    """Save the settings with the keys that were typed among them, kept as this desk keeps them. In a transaction.
    Raises ServiceError for a key that can't be one."""
    if "disconnected" in changed or any(c.account and c.field in changed for c in desk.credentials):
        if desk.sealed:
            outside_services.forget(g.db, desk.key)
    typed = {c.field: values.pop(f"{desk.key}.{c.stored}", "") for c in desk.credentials if c.secret}
    if not desk.sealed:
        for c in desk.credentials:
            if c.secret and (typed[c.field] or "disconnected" in changed):
                values[f"{desk.key}.{c.stored}"] = app_vault().encrypt(typed[c.field]) if typed[c.field] else ""
    desk.save_settings(g.db, values)
    if desk.sealed:
        address = desk.address(desk.settings(g.db))
        for field, key in typed.items():
            if key:
                outside_services.save_key(g.db, app_vault(), desk.key, field, address, key)


def _save(desk: Desk):
    def key(name: str) -> str:
        return f"{desk.key}.{name}"

    def back():
        return redirect(url_for(desk.endpoint))

    current = desk.settings(g.db)
    found = desk.choices(current)
    severity, unmapped = request.form.get("min_severity", ""), request.form.get("unmapped", "")
    text = request.form.get("text") or current[key("text")]
    if severity not in alerts.ALERT_SEVERITIES or unmapped not in ("own", "skip") or text not in ("all", "link"):
        abort(400)
    events = ",".join(k for k in EVENTS if k in request.form.getlist("events"))
    values = {key("events"): events, key("min_severity"): severity, key("unmapped"): unmapped, key("text"): text}
    values |= _fields(desk, current, found)
    due = request.form.get("due_hours", "").strip()
    if due and not (due.isdigit() and 1 <= int(due) <= MAX_DUE_HOURS):
        flash(f"Give the due date as 1 to {MAX_DUE_HOURS} hours, or leave it empty.", "error")
        return back()
    values[key("due_hours")] = due
    if desk.own_company_id is None and "own_company" in request.form:
        named = request.form["own_company"].strip()[:300]
        company = _company(named, desk.company_list(g.db)) if named else None
        if named and company is None:
            flash(f"No single {desk.name} {desk.company} matches “{named}”. Pick yours from the list.", "error")
            return back()
        values[key("own_company")] = str(company["company_id"]) if company else ""

    account_changed = False
    if request.form.get("disconnect") == "1":
        values |= {key(c.stored): "" for c in desk.credentials} | desk.forget_check()
        values |= {key("checked_at"): "", key("choices"): ""}
        changed = ["disconnected"]
    else:
        typed, changed, problem = _connection(desk, current)
        if problem:
            flash(problem, "error")
            return back()
        values |= typed
        if any(not c.secret and c.field in changed for c in desk.credentials):
            values |= desk.forget_check()
        account_changed = any(c.account and c.field in changed for c in desk.credentials)
        if account_changed:
            values |= desk.blank_choices
            if desk.own_company_id is None:
                values[key("own_company")] = ""
    wanted = request.form.get("enabled") == "1"
    if "disconnected" in changed or any(key(c.stored) in values for c in desk.credentials if not c.secret):
        values |= desk.remember_account(current, wanted)

    def finish() -> None:
        """Turn tickets on or off, now that it's known what's still missing. Never a key in the activity log."""
        gaps = desk.missing(desk.settings(g.db))
        if wanted and gaps:
            flash("Tickets stay off until you choose " + " and ".join(gaps) + ".", "error")
        enabled = "1" if wanted and not gaps else "0"
        desk.save_settings(g.db, {key("enabled"): enabled})
        audit(
            g.db,
            g.user["username"],
            f"{desk.key}_settings_updated",
            detail=f"enabled={enabled} events={events or 'none'} severity={severity} unmapped={unmapped} "
            f"text={text} changed={','.join(changed) or 'none'}",
        )

    try:
        with transaction(g.db):
            _save_connection(desk, values | {key("enabled"): "0"} if changed else values, changed)
            if account_changed:
                desk.forget_account(g.db)
            if desk.sealed:  # together with the keys: every Administrator is told who saved them
                finish()
    except outside_services.ServiceError as exc:
        flash(str(exc), "error")
        return back()
    flash(f"{desk.name} settings saved.", "success")
    s = desk.settings(g.db)
    another = any(f.within and s[key(f.within)] != current[key(f.within)] for f in desk.fields)
    # New credentials, or another board: read the choices now.
    check = "disconnected" not in changed and desk.credentials_saved(s) and bool(changed or another)
    if desk.sealed:
        return _press(desk, "check") if check else back()
    if check:
        _press_here(desk, "check")
    with transaction(g.db):
        finish()
    return back()


def _same_account(desk: Desk):
    """The answer to "Is it the same Autotask?" (``Desk.unsure_account``): keep the matches, or forget them."""
    s, answer = desk.settings(g.db), request.form.get("same")
    if answer not in ("1", "0"):
        abort(400)
    if desk.unsure_account(s):
        on = desk.before(s)["on"]
        with transaction(g.db):
            desk.save_settings(g.db, {f"{desk.key}.before": ""})
            if answer == "0":
                desk.forget_account(g.db)
                desk.save_settings(g.db, desk.blank_choices)
        if answer == "0":  # its companies and choices were read, but some of what's chosen was the other one's
            _press_here(desk, "check")
        on = on and not desk.missing(desk.settings(g.db))
        with transaction(g.db):
            desk.save_settings(g.db, {f"{desk.key}.enabled": "1" if on else "0"})
            said = f"enabled={int(on)} {'same' if answer == '1' else 'another'} account as before"
            audit(g.db, g.user["username"], f"{desk.key}_settings_updated", detail=said)
        kept = "The matches and tickets were kept." if answer == "1" else "Match your clients again below."
        flash(f"{desk.name} settings saved. {kept}", "success")
    return redirect(url_for(desk.endpoint) + ("" if answer == "1" else "#clients"))


def _match_asked(tenant_id: int, current: dict | None, listed) -> tuple[bool, dict | None, str]:
    """What the form asks for one client: (whether it changes anything, the company or None, what was typed when that's
    no single company). A name that was only offered counts when it's ticked."""
    typed = request.form.get(f"company-{tenant_id}", "").strip()[:300]
    was = listed_name(current["company_name"], current["company_id"]) if current else ""
    if typed == was:  # unchanged, even when the company isn't in the list any more
        ticked = request.form.get(f"use-{tenant_id}", type=int)
        company = next((dict(c) for c in listed if ticked is not None and c["company_id"] == ticked), None)
        return company is not None, company, ""
    if not typed:
        return True, None, ""
    company = _company(typed, listed)
    return company is not None, company, "" if company else typed


def _companies(desk: Desk):
    """Save the matches that changed. One that could be a mistake is asked about again first (``Desk.doubts``)."""
    listed, mapped = desk.company_list(g.db), desk.mappings(g.db)
    second = request.form.get("asked") == "1"  # the answer to that question: a client that isn't ticked stays as it is
    changed, unknown, asking = 0, [], []
    with transaction(g.db):
        # Only the clients this person sees, whatever the form names.
        for tenant in visible_tenants(g.db, g.user):
            if f"company-{tenant['id']}" not in request.form:
                continue
            current = mapped.get(tenant["id"])
            changes, company, typed = _match_asked(tenant["id"], current, listed)
            if typed:
                unknown.append(tenant["name"])
            if not changes:
                continue
            if company and not (current and current["company_id"] == company["company_id"]):
                doubts = desk.doubts(g.db, tenant, company)
                if doubts and request.form.get(f"sure-{tenant['id']}", type=int) != company["company_id"]:
                    if not second:
                        asking.append({"tenant": tenant, "company": company, "doubts": doubts})
                    continue
            if what := desk.set_company(g.db, tenant["id"], company, g.user["username"]):
                changed += 1
                audit(g.db, g.user["username"], f"{desk.key}_company_matched", tenant["id"], what)
    if unknown:
        flash(
            f"No single {desk.name} {desk.company} matches what was typed for "
            + ", ".join(unknown[:5])
            + (f" and {len(unknown) - 5} more" if len(unknown) > 5 else "")
            + ". Pick one from the list.",
            "error",
        )
    if changed or not (unknown or asking):
        flash(f"{plural(changed, 'client')} changed.", "success")
    if asking:
        return _page(desk, asking)
    return redirect(url_for(desk.endpoint) + "#clients")


def pages(desk: Desk) -> Blueprint:
    """One desk's settings page and its buttons: ``autotask.settings`` at /admin/autotask."""
    bp = Blueprint(desk.key, __name__, url_prefix="/admin")

    @bp.get(f"/{desk.key}")
    @needs("settings.manage")
    def settings():
        return _page(desk)

    @bp.post(f"/{desk.key}")
    @needs("settings.manage")
    @confirm_first(
        "change where tickets are created", secrets={c.field: f"{c.label}, again" for c in desk.credentials if c.secret}
    )
    def save():
        return _save(desk)

    @bp.post(f"/{desk.key}/check")
    @needs("settings.manage")
    def check():
        return _press(desk, "check")

    @bp.post(f"/{desk.key}/companies")
    @needs("settings.manage")
    @confirm_first("change whose company clients' tickets go to")
    def companies():
        return _companies(desk)

    @bp.post(f"/{desk.key}/test")
    @needs("settings.manage")
    def test():
        return _press(desk, "test")

    @bp.post(f"/{desk.key}/tickets/<int:ticket_id>/retry")
    @needs("settings.manage")
    def retry(ticket_id: int):
        if g.db.execute(f"SELECT 1 FROM {desk.key}_tickets WHERE id = ?", (ticket_id,)).fetchone() is None:
            abort(404)
        return _press(desk, "retry", "tickets", ticket=ticket_id)

    if not desk.sealed:

        @bp.post(f"/{desk.key}/account")
        @needs("settings.manage")
        @confirm_first("say which account this is")
        def account():
            return _same_account(desk)

    if desk.sealed:

        @bp.get(f"/{desk.key}/work/<int:work_id>")
        @needs("settings.manage")
        def progress(work_id: int):
            """How the worker is getting on with what this person asked it."""
            work = outside_services.view(g.db, work_id, desk.key, g.user["username"])
            if work is None:
                abort(404)
            return jsonify(pending=int(work["pending"]), finished=not work["pending"], text=work["text"])

    return bp


bp = Blueprint("ticketing", __name__)


@bp.get("/admin/ticketing")
@needs("settings.manage")
def index():
    """The system in use, or which one to connect. ``?other=1`` asks for the choice whatever is connected."""
    used = [d for d in DESKS if d.credentials_saved(d.settings(g.db))]
    if used and not request.args.get("other"):
        on = [d for d in used if d.settings(g.db)[f"{d.key}.enabled"] == "1"]
        return redirect(url_for((on or used)[0].endpoint))
    return render_template("ticketing_choice.html", desks=[(d, settings_now.desk_now(d)) for d in DESKS])


BLUEPRINTS = [bp, *(pages(desk) for desk in DESKS)]
