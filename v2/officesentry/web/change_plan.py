"""Microsoft's changes as a plan (``change_plan.py``): each change by date with the clients it affects, one change with
every client, and the note to send each of them.

Staff only, for whoever compares clients and opens the Microsoft deadlines report, over the clients (and the group) they
see. It counts people and devices and never names one: the client's report does, for whoever may see them there. Marking
a client as planned or finished takes ``findings.manage`` there, or having been handed it, as on My work. The team's
wording of a note goes to every client, so changing it takes ``findings.manage`` and seeing every client. Handing on is
My work's own (``web/my_work.py``). The public demo changes nothing. Nothing is written to a tenant, and nothing is
sent: the note is copied.
"""

from __future__ import annotations

from collections import Counter

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import change_plan, item_states
from ..change_plan import Change, Line, Plan
from ..db import audit, transaction
from ..reports import precomputed, tables
from ..reports.tables import Table
from . import my_work, public_demo
from .access import can, current, needs, refused, tenant_or_404
from .across import _across_name, _cover
from .groups import group_aware, scope, scoped_tenants
from .held import held_on
from .printing import file_response

bp = Blueprint("change_plan", __name__)

NOBODY = "Nobody"


def _plan(wait: float | None = precomputed.ROWS_WAIT) -> Plan:
    return change_plan.build(g.db, scoped_tenants(), wait=wait)


def _change_or_404(plan: Plan, key: str) -> Change:
    change = plan.get(key)
    if change is None:
        abort(404)
    return change


def _with(changes: list[Change]) -> dict[str, str]:
    """Who has each client's part, by ``Item.place``."""
    return held_on(line.item for c in changes for line in c.lines if line.workable)


@bp.get("/microsoft-changes")
@needs("clients.compare", "reports.tenant", kind="staff")
@group_aware
def index():
    plan = _plan()
    held = _with(plan.open)
    return render_template(
        "change_plan.html",
        plan=plan,
        groups=_by_time(plan),
        people={c.slug: _people(c, held) for c in plan.open},
        first=plan.next,
    )


def _by_time(plan: Plan) -> list[tuple[str, list[Change]]]:
    """The open changes under what a reader looks for: what has happened, then each year."""
    parts: dict[str, list[Change]] = {}
    for c in plan.open:
        when = c.deadline.when
        parts.setdefault("Already happened" if when < plan.today else str(when.year), []).append(c)
    return list(parts.items())


def _people(change: Change, held: dict[str, str]) -> list[tuple[str, int]]:
    """Who has the clients with work left, most first, and nobody last."""
    left = [line for line in change.on_plan if line.status != change_plan.FINISHED]
    names = Counter(held.get(line.item.place, NOBODY).removesuffix(", in hand") for line in left)
    return sorted(names.items(), key=lambda n: (n[0] == NOBODY, -n[1], n[0].lower()))


@bp.get("/microsoft-changes/<key>")
@needs("clients.compare", "reports.tenant", kind="staff")
@group_aware
def change(key: str):
    plan = _plan()
    found = _change_or_404(plan, key)
    lines = [line for _, _, part in found.groups() for line in part]
    chosen = _chosen(lines, request.args.get("client", type=int))
    own = change_plan.wording(g.db, found.deadline)
    items = [line.item for line in lines if line.workable]
    work = my_work.coming_up_forms(items)
    return render_template(
        "change_plan_one.html",
        plan=plan,
        change=found,
        statuses=change_plan.STATUSES,
        to_do=change_plan.TO_DO,
        held=held_on(items),
        work=work,
        dated={place: row["do_by"] for place, row in _rows(items).items() if row.get("do_by")},
        may_mark={line.tenant["id"] for line in lines if line.item.place in work["rows"]},
        first_day=my_work.first_day(),
        chosen=chosen,
        lines=lines,
        wording=own,
        note=change_plan.note(own.body, chosen, found.deadline) if chosen else "",
        blanks=change_plan.BLANKS,
        may_word=_may_word() and not public_demo.active(g.db),
        longest=change_plan.LONGEST,
    )


def _chosen(lines: list[Line], tenant_id: int | None) -> Line | None:
    """The client the note is for: the one asked for, when it's in this list, else the first."""
    return next((ln for ln in lines if ln.tenant["id"] == tenant_id), lines[0] if lines else None)


def _rows(items) -> dict[str, dict]:
    states = item_states.load(g.db, {i.tenant["id"] for i in items})
    return {i.place: item_states.of(states, i) or {} for i in items}


# -- Changing it -------------------------------------------------------------------------------------------


@bp.post("/tenants/<int:tenant_id>/microsoft-changes")
@needs("reports.tenant", kind="staff")
def mark(tenant_id: int):
    """Say that a change is planned or finished at a client, or neither after all."""
    t = tenant_or_404(tenant_id)
    status = request.form.get("status", "")
    if status and status not in change_plan.STATUSES:
        abort(400)
    found = _change_or_404(change_plan.build(g.db, [t]), request.form.get("change", ""))
    line = next((ln for ln in found.lines if ln.workable), None)
    if line is None:  # paused since the page was opened, or an Azure service nobody could look for there
        flash(f"Not changed: {t['name']} isn't on this plan any more.", "error")
        return redirect(url_for("change_plan.change", key=found.slug))
    holder = _rows([line.item])[line.item.place].get("handed_to")
    if not (can("findings.manage", tenant_id) or holder == g.user["id"]):
        abort(403)
    if status != line.status:
        with transaction(g.db):
            change_plan.set_status(g.db, tenant_id, found.deadline.ref, status, g.user["username"])
            said = f"{found.deadline.ref}: {status or 'not planned'}"
            audit(g.db, g.user["username"], "change_status_set", tenant_id, said)
    label = change_plan.STATUSES.get(status, change_plan.TO_DO)
    flash(f"{t['name']}: {label.lower()}.", "success")
    return redirect(url_for("change_plan.change", key=found.slug) + f"#client-{tenant_id}")


def _may_word() -> bool:
    """Whether they may change a note for every client: only somebody who sees them all."""
    return can("findings.manage") and current().sees_all


@bp.post("/microsoft-changes/<key>/note")
@needs("clients.compare", "reports.tenant", "findings.manage", kind="staff")
def word(key: str):
    """Keep the team's wording of a change's note, for every client, or go back to the one it came with."""
    if not _may_word():
        refused("wording for every client")
        abort(403)
    found = _change_or_404(_plan(), key)
    back = url_for("change_plan.change", key=found.slug, client=request.form.get("client", type=int)) + "#note"
    body = "" if request.form.get("reset") else request.form.get("body", "").replace("\r\n", "\n").strip()
    if not body and not request.form.get("reset"):
        flash("The note is empty. Write something, or put the original back.", "error")
        return redirect(back)
    if len(body) > change_plan.LONGEST:
        flash(f"The note is too long. Keep it under {change_plan.LONGEST:,} characters.", "error")
        return redirect(back)
    if wrong := change_plan.unknown_blanks(body):
        flash(f"Not saved: {', '.join(wrong[:3])} isn't something Office Sentry can fill in.", "error")
        return redirect(back)
    with transaction(g.db):
        change_plan.keep_wording(g.db, found.deadline, body, g.user["username"])
        audit(g.db, g.user["username"], "change_note_worded", None, found.deadline.ref)
    flash(
        "The original wording is back." if not body else "Saved. Every client's note has this wording now.", "success"
    )
    return redirect(back)


# -- Downloads ------------------------------------------------------------------------------------------------


@bp.get("/microsoft-changes.csv", defaults={"ext": "csv"})
@bp.get("/microsoft-changes.xlsx", defaults={"ext": "xlsx"})
@needs("clients.compare", "reports.tenant", "export", kind="staff")
@group_aware
def download(ext: str):
    """A row for each change at each client: all of them, or one change's (``?change=``)."""
    plan = _plan(wait=None)
    wanted = request.args.get("change", "")
    changes = [_change_or_404(plan, wanted)] if wanted else plan.open
    table = _table(changes)
    name = _across_name("microsoft-changes", *([changes[0].slug] if wanted else []))
    audit(g.db, g.user["username"], "report_downloaded", None, f"{name}.{ext}")
    if ext == "csv":
        return file_response(tables.to_csv(table), name, ext)
    cover = _cover(
        changes[0].deadline.title if wanted else "Microsoft's changes",
        scope().label,
        "What Microsoft is switching off and when, with the clients each change affects, how many people or devices, "
        "who has it and whether it's planned.",
        facts=[("Changes", len(changes), ""), ("Clients", plan.clients, "")],
    )
    return file_response(tables.to_xlsx([table], cover=cover), name, ext)


_FOUND = {
    change_plan.AFFECTED: "Affected",
    change_plan.CHECK: "Check it",
    change_plan.UNKNOWN: "Not checked",
    change_plan.CLEAR: "Not affected now",
}


def _table(changes: list[Change]) -> Table:
    held = _with(changes)
    rows = []
    for c in changes:
        for _, _, part in c.groups():
            for line in part:
                status = change_plan.STATUSES.get(line.status, change_plan.TO_DO if line.on_plan else "")
                rows.append(
                    [
                        c.deadline.title,
                        c.deadline.when.isoformat(),
                        c.deadline.date_text,
                        line.tenant["name"],
                        _FOUND[line.found.state],
                        line.found.size or None,
                        line.found.noun,
                        line.found.summary,
                        held.get(line.item.place, NOBODY) if line.workable else "",
                        status,
                        line.set_by,
                        line.set_at,
                    ]
                )
    columns = ["Change", "Date", "Microsoft's date", "Client", "Result", "How many", "Of what", "Found"]
    return Table("Plan", [*columns, "With", "Status", "Set by", "Set at (UTC)"], rows)
