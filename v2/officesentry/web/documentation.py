"""Hudu and IT Glue: the connection, which company each client is, and what each client's record says before and after
it's switched on (``documentation/``)."""

from __future__ import annotations

import re

from flask import Blueprint, abort, flash, g, jsonify, redirect, render_template, request, url_for

from .. import alerts, client_settings, outside_services, tasks
from ..db import audit, transaction, utcnow
from ..documentation import content, sync, tools, work
from ..documentation import settings as saved
from . import client_overrides
from .access import needs, opens_on, tenant_or_404, visible_tenants
from .confirm import confirm_first
from .current import app_config, app_vault

bp = Blueprint("documentation", __name__)

_LISTED_ID = re.compile(r"\(#(\d+)\)\s*$")


def listed_name(name: str, company_id: str) -> str:
    """How a company is written in the client table and its list, so two with one name differ."""
    return f"{name} (#{company_id})"


def state_of(row) -> dict:
    """How a client's record stands: a word for a pill, and its tone."""
    if row is None:
        return {"key": "none", "label": "Not matched", "tone": ""}
    if not row["on_at"]:
        return {"key": "off", "label": "Off", "tone": ""}
    if row["stopped"]:
        return {"key": "stopped", "label": "Needs you", "tone": "bad"}
    if row["problem"]:
        return {"key": "failing", "label": "Trying again", "tone": "warn"}
    if not row["sent_at"]:
        return {"key": "waiting", "label": "Waiting", "tone": "info"}
    return {"key": "kept", "label": "Up to date", "tone": "ok"}


def client_page(tenant_id: int) -> dict | None:
    """The client's page in its Settings tab, with how it stands, or None while there's nothing to connect it to."""
    if g.get("db") is None or not saved.connected(saved.load(g.db)):
        return None
    return state_of(saved.client(g.db, tenant_id))


# -- Settings --------------------------------------------------------------------


@bp.get("/admin/documentation")
@needs("settings.manage")
def settings():
    s = saved.load(g.db)
    tenants = visible_tenants(g.db, g.user)
    matched = saved.clients(g.db)
    rows = [{"tenant": t, "row": matched.get(t["id"]), "state": state_of(matched.get(t["id"]))} for t in tenants]
    leftovers = sync.leftovers(g.db)
    return render_template(
        "documentation.html",
        s=s,
        tool=tools.TOOLS.get(s["documentation.tool"]),
        every_tool=tools.TOOLS,
        regions=tools.ITGLUE_REGIONS,
        connected=saved.connected(s),
        waiting=saved.waiting(s, utcnow()),
        parts=content.PARTS,
        chosen=saved.chosen_parts(s),
        type_name=content.TYPE_NAME,
        rows=rows,
        on=sum(1 for r in rows if r["row"] and r["row"]["on_at"]),
        stopped=[r for r in rows if r["state"]["key"] == "stopped"],
        look_at=[
            r for r in rows if r["row"] and r["row"]["problem"] and not (r["row"]["on_at"] or r["row"]["stopped"])
        ],
        companies=saved.companies(g.db),
        suggested=saved.suggestions(g.db, tenants),
        leftovers=leftovers,
        not_emptied=sum(1 for r in leftovers if r["what"] == sync.EMPTY and r["problem"] and not r["retry_at"]),
        listed_name=listed_name,
        check=_check(s),
        differing=client_overrides.differing(client_settings.PARTS_KEY),
    )


def _check(s: dict) -> dict | None:
    """What the worker is doing for the page, or found."""
    return outside_services.view(g.db, request.args.get("check", type=int), s["documentation.tool"], g.user["username"])


def _back(anchor: str = "", **args):
    return redirect(url_for("documentation.settings", _anchor=anchor or None, **args))


def _ask(what: str):
    """Have the worker do it, and show how it goes."""
    try:
        return _back(check=work.ask(g.db, what, g.user["username"]))
    except outside_services.ServiceError as exc:  # a lockdown, or the hold after a restore
        flash(str(exc), "error")
        return _back()


@bp.post("/admin/documentation")
@needs("settings.manage")
@confirm_first("change where client documentation is sent", secrets={"key": "API key, again"})
def save():
    s = saved.load(g.db)
    if request.form.get("disconnect") == "1":
        with transaction(g.db):
            sync.disconnect(g.db)
            if s["documentation.tool"]:
                audit(g.db, g.user["username"], f"{s['documentation.tool']}_settings_saved", detail="disconnected")
        flash("Connection removed. The records there stay as they are, and nothing updates them any more.", "success")
        return _back()
    kind, key = request.form.get("tool", ""), request.form.get("key", "").strip()
    if kind not in tools.TOOLS or len(key) > 500:
        abort(400)
    if kind == "itglue":
        address, problem = request.form.get("region", ""), None
        if address not in tools.ITGLUE_REGIONS:
            abort(400)
    else:
        address, problem = outside_services.tidy_address(request.form.get("address", "")[:500])
    if problem:
        flash(problem, "error")
        return _back()
    moved = (kind, address) != (s["documentation.tool"], s["documentation.address"])
    if moved and not key:
        flash("Enter the API key again: a saved key is never sent to a new address.", "error")
        return _back()
    if not key and not s["key"]:
        flash("Enter the API key.", "error")
        return _back()
    try:
        with transaction(g.db):
            if moved:
                sync.disconnect(g.db)  # every match and record belonged to the other one
            now = {**s, "documentation.tool": kind, "documentation.address": address}
            saved.save(g.db, {k: now[k] for k in ("documentation.tool", "documentation.address")})
            saved.install(g.db)  # the preview shows it
            if key:
                outside_services.save_key(g.db, app_vault(), kind, saved.API_KEY, saved.address(now), key)
            # Never the key, nor the address: this is in the support package.
            what = ",".join(w for w, yes in (("address", moved), ("key", key)) if yes) or "none"
            audit(g.db, g.user["username"], f"{kind}_settings_saved", detail=f"changed={what}")
    except outside_services.ServiceError as exc:  # it can't be a key
        flash(str(exc), "error")
        return _back()
    return _ask(work.CHECK)


@bp.post("/admin/documentation/check")
@needs("settings.manage")
def check():
    return _ask(work.CHECK) if saved.saved(saved.load(g.db)) else _back()


@bp.post("/admin/documentation/type")
@needs("settings.manage")
@confirm_first("add a type of record to your documentation tool")
def make_type():
    s = saved.load(g.db)
    return _ask(work.MAKE_TYPE) if saved.connected(s) and not s["documentation.type_id"] else _back()


@bp.get("/admin/documentation/progress")
@needs("settings.manage")
def progress():
    """Asked by the page while the worker checks the connection."""
    check = _check(saved.load(g.db))
    if check is None:
        abort(404)
    return jsonify(pending=int(check["pending"]), finished=not check["pending"], text=check["text"])


@bp.post("/admin/documentation/parts")
@needs("settings.manage")
@confirm_first("change what client documentation sends")
def parts():
    chosen = [k for k in content.PARTS if k in request.form.getlist("parts")]
    if not chosen:
        flash("Choose at least one part, or switch clients off instead.", "error")
        return _back("sends")
    added = [k for k in chosen if k not in saved.chosen_parts(saved.load(g.db))]
    # Nobody sends what they couldn't look at first. A client with parts of its own, or its groups', keeps them.
    own = client_settings.given_every(g.db, (client_settings.PARTS_KEY,))
    closed = [
        t["name"]
        for t in visible_tenants(g.db, g.user)
        if t["id"] not in own
        and (row := saved.client(g.db, t["id"]))
        and row["on_at"]
        and not client_overrides.opens_parts(t["id"], added)
    ]
    if closed:
        flash(f"Your account can't open everything you ticked for {_names(closed)}, so ask someone who can.", "error")
        return _back("sends")
    with transaction(g.db):
        saved.save(g.db, {"documentation.parts": ",".join(chosen)})
        # Every record is looked at again, not only after its client's next collection.
        g.db.execute("UPDATE documentation_clients SET checked_at = NULL WHERE on_at IS NOT NULL")
        audit(g.db, g.user["username"], "documentation_parts_updated", detail=", ".join(chosen))
    flash("Saved. Records already made are updated in the next few minutes.", "success")
    return _back("sends")


def _names(names: list[str]) -> str:
    return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")


def _company(text: str, by_id: dict, by_name: dict):
    """The company typed in a client's box: "Name (#id)" as the list offers, or a name only one company has."""
    if m := _LISTED_ID.search(text):
        return by_id.get(m.group(1))
    same = by_name.get(text.strip().lower(), [])
    return same[0] if len(same) == 1 else None


def _why_ask(tenant, company, current, others: list[str]) -> list[str]:
    """What to look at before a match is saved: a wrong one puts a client's details in another's company."""
    if company is None:
        return [f"It stops being kept up to date in {current['company_name']}."] if current["record_id"] else []
    why = []
    if not saved.same_name(tenant["name"], company["name"]):
        why.append("The names aren't the same.")
    if others:
        why.append(f"Already used for {_names(others)}.")
    if current and current["record_id"]:
        why.append(f"Its record in {current['company_name']} is emptied first.")
    return why


@bp.post("/admin/documentation/clients")
@needs("settings.manage")
@confirm_first("change which company each client's documentation goes to")
def match():
    """Save the matches that changed. One that looks odd is asked about on a page of its own first."""
    by_id, by_name = {}, {}
    for c in saved.companies(g.db):
        by_id[c["company_id"]] = c
        by_name.setdefault(c["name"].lower(), []).append(c)
    tenants, matched = visible_tenants(g.db, g.user), saved.clients(g.db)
    used = {t["id"]: matched[t["id"]]["company_id"] for t in tenants if t["id"] in matched}
    changed, unknown, busy, closed, ask = 0, [], [], [], []
    # Only the clients this person sees, whatever the form names.
    for tenant in tenants:
        tid = tenant["id"]
        if f"company-{tid}" not in request.form:
            continue
        text, current = request.form[f"company-{tid}"].strip()[:400], matched.get(tid)
        if current and text == listed_name(current["company_name"], current["company_id"]):
            continue  # unchanged, even when the company isn't in the list any more
        if text:
            company = _company(text, by_id, by_name)
        else:  # the name offered beside an empty box, once it's ticked
            company = by_id.get(request.form.get(f"offered-{tid}", ""))
        if text and company is None:
            unknown.append(tenant["name"])
            continue
        if company is None and current is None:
            continue
        if company and current and company["company_id"] == current["company_id"]:
            continue
        if (
            company
            and current
            and current["on_at"]
            and not client_overrides.opens_parts(tid, saved.chosen_parts(saved.load(g.db, tid)))
        ):
            closed.append(tenant["name"])
            continue
        wanted = company["company_id"] if company else "none"
        others = [t["name"] for t in tenants if t["id"] != tid and used.get(t["id"]) == wanted]
        why = _why_ask(tenant, company, current, others)
        if why and request.form.get(f"sure-{tid}") != wanted:
            ask.append({"tenant": tenant, "company": company, "current": current, "why": why})
            continue
        try:
            done = sync.set_company(
                g.db, tenant, company, g.user["username"], empty=request.form.get(f"empty-{tid}") == "1"
            )
        except sync.Busy:
            busy.append(tenant["name"])
            continue
        changed += done
        used[tid] = wanted if company else ""
    for names, why in (
        (unknown, "No single company matches what was typed for {}. Pick one from the list."),
        (busy, "Being written right now, so not changed: {}. Try again in a minute."),
        (closed, "Your account can't open everything that's sent for {}, so ask someone who can."),
    ):
        if names:
            flash(why.format(_names(names)), "error")
    if changed or not (unknown or busy or closed or ask):
        flash(f"{changed} client{'' if changed == 1 else 's'} changed.", "success")
    if ask:
        tool = tools.TOOLS.get(saved.load(g.db)["documentation.tool"])
        return render_template("documentation_match.html", ask=ask, tool=tool, listed_name=listed_name)
    return _back("clients")


@bp.post("/admin/documentation/leftovers/<int:leftover_id>")
@needs("settings.manage")
def leftover(leftover_id: int):
    if request.form.get("do") == "dismiss":
        if not sync.dismiss(g.db, leftover_id, g.user["username"]):
            abort(404)
        flash("Taken off the list. The record there is as it was.", "success")
    elif not sync.retry_leftover(g.db, leftover_id):
        abort(404)
    else:
        flash("Trying again in the next minute.", "success")
    return _back("leftovers")


# -- One client -------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/documentation")
@needs("settings.manage", kind="staff")
def client(tenant_id: int):
    t = tenant_or_404(tenant_id)
    s = saved.load(g.db, t["id"])
    row = saved.client(g.db, t["id"])
    record = _record(t, s)
    opens = opens_on(t["id"])
    closed = {p.key for p in record.parts if not all(opens(r) for r in content.PARTS[p.key].reports)}
    return render_template(
        "documentation_client.html",
        tenant=t,
        s=s,
        tool=tools.TOOLS.get(s["documentation.tool"]),
        connected=saved.connected(s),
        ready=saved.ready(s),
        row=row,
        state=state_of(row),
        record=record,
        closed=closed,
        something=content.worth_sending(record),
        fields=content.FIELDS,
        left_out=[p.title for p in content.PARTS.values() if p.key not in saved.chosen_parts(s)],
        writing=tasks.pending(g.db, sync.key_of(t["id"])),
        left=sync.left_by(g.db, t),
        choices=sync.CHOICES.get(row["stopped"], ()) if row else (),
        rows_left_out=content.MORE,
        own_parts=client_settings.PARTS_KEY in client_settings.given(g.db, t["id"], (client_settings.PARTS_KEY,)),
    )


def _record(t, s) -> content.Record:
    return content.build(
        g.db,
        t,
        parts=saved.chosen_parts(s),
        link=alerts.tenant_link(app_config().base_url, t),
        install=s["documentation.install"],
    )


def _to_client(t):
    return redirect(url_for("documentation.client", tenant_id=t["id"]))


@bp.post("/tenants/<int:tenant_id>/documentation/on")
@needs("settings.manage", kind="staff")
@confirm_first("send this client's details to your documentation tool")
def switch_on(tenant_id: int):
    t = tenant_or_404(tenant_id)
    s = saved.load(g.db, t["id"])
    if not saved.ready(s) or saved.client(g.db, t["id"]) is None:
        flash("Connect the tool, make the record type and match this client to a company first.", "error")
    elif not client_overrides.opens_parts(t["id"], saved.chosen_parts(s)):
        # Nobody sends what they couldn't look at first.
        flash("Your account can't open every part of this client's record, so ask someone who can.", "error")
    else:
        try:
            sync.switch_on(g.db, t, g.user["username"])
        except sync.Busy as exc:
            flash(str(exc), "error")
            return _to_client(t)
        flash(f"On for {t['name']}. Its record is written in the next few minutes.", "success")
    return _to_client(t)


@bp.post("/tenants/<int:tenant_id>/documentation/same-company")
@needs("settings.manage", kind="staff")
@confirm_first("say which company this client's documentation goes to")
def same_company(tenant_id: int):
    t = tenant_or_404(tenant_id)
    row = saved.client(g.db, t["id"])
    if not client_overrides.opens_parts(t["id"], saved.chosen_parts(saved.load(g.db, t["id"]))):
        flash("Your account can't open every part of this client's record, so ask someone who can.", "error")
    # The name they were shown: it may have changed again since.
    elif row is None or request.form.get("name") != row["name_now"]:
        flash("The company's name changed again. Look at it once more.", "error")
    elif sync.accept_name(g.db, t, g.user["username"]):
        flash(f"Saved. {t['name']} stays matched to {row['name_now']}.", "success")
    return _to_client(t)


@bp.post("/tenants/<int:tenant_id>/documentation/decide")
@needs("settings.manage", kind="staff")
@confirm_first("decide what happens to this client's record")
def decide(tenant_id: int):
    """What to do about a record somebody changed, moved or deleted."""
    t = tenant_or_404(tenant_id)
    do = request.form.get("do", "")
    if not client_overrides.opens_parts(t["id"], saved.chosen_parts(saved.load(g.db, t["id"]))):
        flash("Your account can't open every part of this client's record, so ask someone who can.", "error")
    elif sync.decide(g.db, t, do, g.user["username"]):
        flash("Saved. Office Sentry looks at it again in the next few minutes.", "success")
    else:
        flash("That was settled already.", "error")
    return _to_client(t)


@bp.post("/tenants/<int:tenant_id>/documentation/off")
@needs("settings.manage", kind="staff")
def switch_off(tenant_id: int):
    t = tenant_or_404(tenant_id)
    empty = request.form.get("empty") == "1"
    try:
        sync.switch_off(g.db, t, g.user["username"], empty=empty)
    except sync.Busy as exc:
        flash(str(exc), "error")
        return _to_client(t)
    flash(
        f"Off for {t['name']}. Its record is being {'emptied' if empty else 'marked as no longer updated'}.", "success"
    )
    return _to_client(t)
