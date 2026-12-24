"""Home pages by role (``home.py``): Today for technicians, Clients for account managers.

Staff only, over the tenants they see narrowed to their chosen group. ``/home`` opens the page the person
picked in Account settings (``users.home``); sign-in lands there and the logo links to it. Clients keep their
own home (the dashboard).

Someone who may annotate a client's findings (``findings.manage``) hands any of its lines on Today to a
colleague who sees that line there, or snoozes it out of the list for a while: a finding line through
``findings.hand`` and ``findings.snooze`` on each finding behind it, any other line through ``item_state``.
Nothing is written to a tenant, and the public demo's visitor never changes anything.

Each line on Today is new to its reader until they open it (today.js) or mark it as seen, one or all at once
(``seen_line``, ``seen_all``, ``today_seen``). It's theirs alone, so everyone who sees the line may.
"""

from __future__ import annotations

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import delivery, findings, first_run, formatting, home, left_out, month_end, today_seen, upcoming
from ..db import audit, transaction, try_write
from ..formatting import parse
from ..issued import period_label
from ..reports import precomputed, views
from ..reports.data_reports import Rows
from ..reports.monthly_review import setting
from ..text import plural
from . import finding, public_demo
from .access import (
    access_of,
    can,
    can_open,
    can_see_tenant,
    current,
    is_staff,
    login_required,
    needs,
    require,
    safe_next,
    tenant_or_404,
    visible_tenants,
)
from .current import app_config
from .filters import money
from .groups import group_aware, scoped_tenants

bp = Blueprint("home", __name__)

# What each home page needs besides a staff role; Today also shows only the lines its reader may open.
NEEDS = {home.TODAY: ("clients.compare",), home.CLIENTS: ("clients.compare", "reports.tenant")}
LINE_NEEDS = {
    "finding": "reports.security",
    "first": "reports.security",
    "fixed": "reports.security",
    "collection": "collect",
    "access": "collect",
    "due": "reports.tenant",
    "reply": "reports.security",  # a client's reply to a recommendation, from its client portal
}


def open_to(user) -> list[str]:
    """The home pages this person may open, in menu order."""
    if user is None or user["role"] == "client":
        return []
    a = access_of(user)
    pages = [key for key, caps in NEEDS.items() if a.can_all(caps)]
    if home.TODAY in pages and not any(a.can(cap) for cap in LINE_NEEDS.values()):
        pages.remove(home.TODAY)  # none of its lines are open to them on any client: it would always be empty
    return pages


def home_key(user) -> str | None:
    """This person's home page: Today or Renewals and costs as they chose, or the other when their choice is closed
    to them. None when neither is open."""
    pages = open_to(user)
    chosen = home.home_of(user) if pages else None
    return chosen if chosen in pages else next(iter(pages), None)


def home_url(user) -> str:
    """Where this person's home page is, or the client dashboard for someone without one."""
    key = home_key(user)
    return url_for(f"home.{key}") if key else url_for("tenants.dashboard")


def line_href(entry: home.Entry) -> str:
    """Where a line on Today (and in its emailed ledger, ``delivery.build_ledger_email``) points: the client's page
    that shows or fixes it."""
    tenant_id = entry.tenant["id"]
    if entry.target == "findings" and len(entry.ids) == 1:  # one finding: its own sheet, not a list to find it in
        return url_for("reports.finding", tenant_id=tenant_id, finding_id=entry.ids[0])
    if entry.target == "findings":
        return url_for("reports.tenant_findings", tenant_id=tenant_id) + entry.anchor
    if entry.target == "fixed":
        return url_for("reports.resolved_findings", tenant_id=tenant_id)
    if entry.target == "collection":
        return url_for("tenants.collection", tenant_id=tenant_id)
    if entry.target == "tenant":
        return url_for("tenants.tenant", tenant_id=tenant_id)
    if entry.target == "upcoming":
        return url_for("upcoming.index")
    if entry.target == "client_portal":
        return url_for("client_portal.client", tenant_id=tenant_id) + "#replies"
    return entry.target or url_for("tenants.tenant", tenant_id=tenant_id)


def _zone() -> ZoneInfo:
    """The MSP's time zone: the one picked under Settings → Branding, else the server's."""
    return formatting.current().tz


def _short_date(d: date, style: str) -> str:
    """A date this year, as briefly as the style allows: "9 Oct", "Oct 9" or "10-09"."""
    if style == "us":
        return f"{d:%b} {d.day}"
    if style == "iso":
        return f"{d:%m-%d}"
    return f"{d.day} {d:%b}"


def stamp(when: datetime, now: datetime, zone: ZoneInfo) -> tuple[str, str]:
    """A line's time as the ledger shows it, in the MSP's timezone and date style: the clock time today, the
    weekday this week, the date before that; and the whole date and time for its tooltip."""
    local, today = when.astimezone(zone), now.astimezone(zone).date()
    days = (today - local.date()).days
    style = formatting.current().style
    if days <= 0:
        short = formatting.clock(local, style)
    else:
        short = local.strftime("%a") if days < 7 else _short_date(local.date(), style)
    full = (
        f"{formatting.date_text(local.date(), style)}{' ' if style == 'iso' else ', '}{formatting.clock(local, style)}"
    )
    return short, f"{local:%a} {full} {local.tzname()}"


def get_started() -> list[first_run.Step] | None:
    """The Get started checklist for an admin until the first collection has run (first_run.py), with links."""
    if not can("settings.manage"):
        return None
    steps = first_run.pending(g.db)
    for step in steps or ():
        kind, _, tenant_id = step.target.partition(":")
        if kind == "connections":
            step.href = url_for("admin.connections")
        elif kind == "new_tenant":
            step.href = url_for("tenants.new_tenant")
        elif kind == "tenant":
            step.href = url_for("tenants.tenant", tenant_id=int(tenant_id))
    return steps


@bp.get("/home")
@login_required
def index():
    return redirect(home_url(g.user))


def _homes() -> dict:
    return {k: v for k, v in home.HOMES.items() if k in open_to(g.user)}


def _finding_headline(entry: home.Entry) -> str:
    """What the collection actually found, not the check's goal. Keep each detail with its own subject."""
    observations = []
    for subject, detail in entry.evidence:
        if entry.key == "finding:anyone_links" and detail in ("Anyone can edit", "Anyone can edit, link never expires"):
            expires = " (link never expires)" if detail.endswith("never expires") else ""
            observations.append(f"Anyone with the link can edit {subject}{expires}")
        else:
            observations.append(f"{subject}: {detail}" if detail else subject)
    if not observations:
        return entry.detail
    more = entry.count - len(observations)
    return " · ".join(observations) + (f" and {more} more" if more else "")


def _today(tenants, seen_at: datetime | None) -> home.Today:
    """Today for the signed-in person, over ``tenants``: with their own marks at ``seen_at``, or without any (the
    public demo), where new means the last day."""
    a = current()
    seen = today_seen.load(g.db, g.user["id"], home.base_for(g.user, seen_at)) if seen_at else None
    return home.today(
        g.db,
        tenants,
        shows=lambda kind, tenant_id: a.can(LINE_NEEDS[kind], tenant_id),
        since_label="" if seen else "yesterday",
        include_replies=True,
        seen=seen,
    )


def _due_soon(data: home.Today) -> str:
    """Coming up on what Due this week counts, for these clients when the page is narrowed to a group."""
    filters: dict = {upcoming.WHEN: [upcoming.NOW, upcoming.DAYS_7]}
    if g.group_scope.group:
        filters["Client"] = sorted({e.tenant["name"] for e in data.entries if e.kind == "due"})
    empty = upcoming.report(upcoming.Upcoming([], datetime.now(UTC), 0))
    return views.rows_link(empty, Rows(upcoming.TABLE, filters), url_for("upcoming.index"))


def _ledger_groups(entries: list[home.Entry]) -> list[list[home.Entry]]:
    """Fold matching deadline messages at their first position, only within one section of the visible ledger."""
    groups = []
    deadlines = {}
    for entry in entries:
        if entry.kind != "due":
            groups.append([entry])
            continue
        key = (entry.new, entry.level, entry.word, entry.text)
        if key not in deadlines:
            deadlines[key] = []
            groups.append(deadlines[key])
        deadlines[key].append(entry)
    return groups


@bp.get("/today")
@needs("clients.compare", kind="staff")
@group_aware
def today():
    now = datetime.now(UTC)
    demo = public_demo.active(g.db)  # every visitor is one account: the line stays the last day for all
    last, _, keep = home.since_for({} if demo else g.user, now)
    data = _today(scoped_tenants(), None if demo else now)
    if not demo:
        try_write(
            g.db,
            "UPDATE users SET today_opened_at = ?, today_since = ?, today_from = IFNULL(today_from, ?) WHERE id = ?",
            (*keep, data.since.strftime(findings.ISO), g.user["id"]),
        )
        for tenant_id, key in data.cleared:
            try_write(g.db, "DELETE FROM item_state WHERE tenant_id = ? AND item_key = ?", (tenant_id, key))
        for tenant_id, key in data.past:
            try_write(
                g.db,
                "DELETE FROM today_seen WHERE user_id = ? AND tenant_id = ? AND item_key = ?",
                (g.user["id"], tenant_id, key),
            )
    zone = _zone()
    for entry in data.entries + data.snoozed:
        entry.href = line_href(entry)
        entry.stamp, entry.stamp_full = stamp(entry.when, now, zone)
        if entry.kind == "finding":
            count = f"{plural(entry.count, 'finding')} · " if entry.count > 1 else ""
            entry.text, entry.detail = _finding_headline(entry), f"{count}Check: {entry.text}"
        if entry.snoozed_until:
            entry.snooze_stamp = stamp(parse(entry.snoozed_until) or now, now, zone)[1]
    lines = [e for e in data.entries + data.snoozed if e.acts and can("findings.manage", e.tenant["id"])]
    return render_template(
        "home_today.html",
        data=data,
        first_visit=not demo and g.user["today_opened_at"] is None,
        # Findings that came in since the last visit, when some new ones are older than that.
        arrived=sum(e.count for e in data.new if e.kind == "finding" and e.when >= last),
        last_visit=stamp(last, now, zone)[1],
        marks_seen=not demo,
        made_at=now.strftime(findings.ISO),
        due_href=_due_soon(data) if data.due else "",
        homes=_homes(),
        mine=home.home_of(g.user),
        get_started=(steps := get_started()),
        get_started_alone=bool(steps) and first_run.alone(g.db),
        ledger_groups=_ledger_groups,
        holders={} if demo else _holders(lines),
        # The addresses that no longer get some emails, for whoever can do something about it.
        left_out=(
            left_out.everything(g.db, visible_tenants(g.db, g.user), across=can("settings.manage")).to_look_at
            if not demo and can("emails.manage") and can_open("email.overview")
            else []
        ),
        # First reports that should have gone and are held: nobody would know to look for them.
        held=(
            delivery.first_reports_waiting(g.db, app_config(), {t["id"] for t in visible_tenants(g.db, g.user)})
            if not demo and can("emails.view") and can_open("email.overview")
            else []
        ),
        snoozes=SNOOZES,
    )


# -- Handing a line on and snoozing it ------------------------------------------------------------

SNOOZES = {"tomorrow": "Until tomorrow morning", "week": "For a week"}
MORNING = time(6)  # a line snoozed until tomorrow comes back at this hour, in the MSP's timezone
KEY_LENGTH = 300


def _holders(lines) -> dict[tuple[int, str], list]:
    """For each client and kind of line the person can act on: the colleagues it can be handed to (those who
    see that client and that kind of line there), as ``finding.holders`` gives them."""
    staff = g.db.execute(
        "SELECT * FROM users WHERE role <> 'client' AND disabled = 0 ORDER BY username COLLATE NOCASE"
    ).fetchall()
    rights = [(u, access_of(u, g.db)) for u in staff]
    out = {}
    for tenant_id, kind in {(e.tenant["id"], e.kind) for e in lines}:
        out[(tenant_id, kind)] = [
            u for u, r in rights if can_see_tenant(g.db, u, tenant_id) and r.can(LINE_NEEDS[kind], tenant_id)
        ]
    return out


def snooze_until(choice: str, now: datetime, zone: ZoneInfo) -> str | None:
    """When a snooze picked on the page ends (ISO, UTC): tomorrow at MORNING in the MSP's timezone, or a week
    from now. Anything else wakes the line."""
    if choice == "tomorrow":
        day = now.astimezone(zone).date() + timedelta(days=1)
        return datetime.combine(day, MORNING, tzinfo=zone).astimezone(UTC).strftime(findings.ISO)
    if choice == "week":
        return (now + timedelta(days=7)).strftime(findings.ISO)
    return None


def _line(tenant_id: int) -> tuple[str, str, list[int]]:
    """The line the form names on this client: its kind, its key and, for a finding line, the open findings
    behind it (only this client's, of that check). The person must see that kind of line there."""
    key = request.form.get("key", "")[:KEY_LENGTH]
    kind, _, rest = key.partition(":")
    if kind not in LINE_NEEDS or kind in ("first", "fixed"):
        abort(400)
    require(LINE_NEEDS[kind], tenant_id=tenant_id)
    if kind != "finding":
        return kind, key, []
    wanted = [int(i) for i in request.form.getlist("finding") if i.isdigit()]
    marks = ",".join("?" * len(wanted))
    ids = [
        r["id"]
        for r in g.db.execute(
            f"SELECT id FROM findings WHERE id IN ({marks}) AND tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
            (*wanted, tenant_id, rest),
        )
    ]
    if not ids:
        abort(404)
    return kind, key, ids


def _keep_item(tenant_id: int, key: str, column: str, values: tuple) -> None:
    """Set a non-finding line's hand-off or snooze (``column`` is handed or snoozed)."""
    cols = {"handed": ("handed_to", "handed_by", "handed_at"), "snoozed": ("snoozed_until", "snoozed_by", "snoozed_at")}
    names = cols[column]
    g.db.execute(
        f"INSERT INTO item_state (tenant_id, item_key, {', '.join(names)}) VALUES (?, ?, ?, ?, ?)"
        f" ON CONFLICT (tenant_id, item_key) DO UPDATE SET {', '.join(f'{n} = excluded.{n}' for n in names)}",
        (tenant_id, key, *values),
    )


def _back():
    return redirect(url_for("home.today") + "#ledger")


@bp.post("/tenants/<int:tenant_id>/today/hand")
@needs("findings.manage", kind="staff")
def hand_line(tenant_id: int):
    """Hand a line on Today to a colleague who sees it on this client, or back to nobody."""
    tenant_or_404(tenant_id)
    kind, key, ids = _line(tenant_id)
    to = request.form.get("to", "").strip()
    who = None
    if "to" not in request.form:  # sent without its list (today.js fills it in): never "nobody" by accident
        flash("Pick who to hand it to.", "error")
        return _back()
    if to:
        who = next((u for u in finding.holders(tenant_id, LINE_NEEDS[kind]) if str(u["id"]) == to), None)
        if who is None:
            flash("Pick someone who can see this on the client.", "error")
            return _back()
    by, now = g.user["username"], datetime.now(UTC).strftime(findings.ISO)
    with transaction(g.db):
        if ids:
            for finding_id in ids:
                findings.hand(g.db, finding_id, who["id"] if who else None, by)
        elif who:
            _keep_item(tenant_id, key, "handed", (who["id"], by, now))
        else:
            _keep_item(tenant_id, key, "handed", (None, None, None))
        what = f"{key} ({len(ids)} findings)" if ids else key
        audit(
            g.db,
            by,
            "finding_handed" if ids else "item_handed",
            tenant_id,
            f"{what} to {who['username'] if who else 'nobody'}",
        )
    flash(f"Handed to {who['username']}." if who else "Handed back: nobody holds it now.", "success")
    return _back()


@bp.post("/tenants/<int:tenant_id>/today/snooze")
@needs("findings.manage", kind="staff")
def snooze_line(tenant_id: int):
    """Keep a line out of Today's list until tomorrow morning or for a week, or bring it back now."""
    tenant_or_404(tenant_id)
    _, key, ids = _line(tenant_id)
    until = snooze_until(request.form.get("until", ""), datetime.now(UTC), _zone())
    by, now = g.user["username"], datetime.now(UTC).strftime(findings.ISO)
    with transaction(g.db):
        if ids:
            for finding_id in ids:
                findings.snooze(g.db, finding_id, until, by)
        else:
            _keep_item(tenant_id, key, "snoozed", (until, by, now) if until else (None, None, None))
        what = f"{key} ({len(ids)} findings)" if ids else key
        audit(g.db, by, "finding_snoozed" if ids else "item_snoozed", tenant_id, f"{what} until {until or 'now'}")
    flash("Snoozed: it's back in the list when the snooze ends." if until else "Back in the list.", "success")
    return _back()


def _read_at() -> datetime:
    """When the page the form was on was made: what came in since then hasn't been seen."""
    now = datetime.now(UTC)
    at = parse(request.form.get("at", ""))
    return min(at, now) if at else now


def _marked(marked: int):
    """The answer to a script (opening a line marks it on the way), or back to the list."""
    if request.headers.get("Accept") == "application/json":
        return {"seen": marked}
    return _back()


def _no_marks_on_the_demo() -> None:
    if public_demo.active(g.db):
        abort(403)


@bp.post("/tenants/<int:tenant_id>/today/seen")
@needs("clients.compare", kind="staff")
def seen_line(tenant_id: int):
    """Mark one line as seen by the person signed in, or as new to them again. Nobody else's page changes."""
    tenant = tenant_or_404(tenant_id)
    _no_marks_on_the_demo()
    key = request.form.get("line", "")[:KEY_LENGTH]
    kind = key.partition(":")[0]
    if kind not in LINE_NEEDS:
        abort(400)
    require(LINE_NEEDS[kind], tenant_id=tenant_id)
    if request.form.get("new"):
        today_seen.forget(g.db, g.user["id"], tenant_id, key)
        return _marked(0)
    at = _read_at()
    lines = [e for e in _today([tenant], at).entries if e.seen_key == key and e.when <= at]
    with transaction(g.db):
        return _marked(today_seen.mark(g.db, g.user["id"], lines[:1], at))


@bp.post("/today/seen")
@needs("clients.compare", kind="staff")
@group_aware
def seen_all():
    """Mark every line on the page as seen by the person signed in: the clients they were looking at, and nothing
    that came in after they opened it."""
    _no_marks_on_the_demo()
    at = _read_at()
    lines = [e for e in _today(scoped_tenants(), at).new if e.when <= at]
    with transaction(g.db):
        marked = today_seen.mark(g.db, g.user["id"], lines, at)
    if marked:
        flash(f"{plural(marked, 'line')} marked as seen, for you only. What's still open stays below.", "success")
    return _marked(marked)


@bp.get("/clients")
@needs("clients.compare", "reports.tenant", kind="staff")
@group_aware
def clients():
    cfg = current_app.extensions["officesentry.config"]
    period = month_end.current_period(cfg.timezone)
    currency = setting(g.db, "currency", "GBP")
    data = home.clients(g.db, scoped_tenants(), period, period_label(period), currency, wait=precomputed.ROWS_WAIT)
    for r in data.rows:
        if not can("projects.view", r.tenant["id"]):
            r.projects, r.proposed, r.note = 0, 0, "You can't see this client's projects."
    # The tiles open Coming up on the subscriptions they count: this window, and these clients when it's a group.
    coming = upcoming.report(upcoming.Upcoming([], datetime.now(UTC), 0))

    def due(windows: tuple[str, ...], counted) -> str:
        filters = {upcoming.WHEN: list(windows), "Type": list(home.RENEWAL_TYPES)}
        if g.group_scope.group:
            filters["Client"] = [r.tenant["name"] for r in data.rows if counted(r)]
        return views.rows_link(coming, Rows(upcoming.TABLE, filters), url_for("upcoming.index"))

    return render_template(
        "home_clients.html",
        renewals_href=due((upcoming.DAYS_7, upcoming.DAYS_30), lambda r: r.renewals),
        lapsing_href=due((upcoming.NOW,), lambda r: r.lapsings),
        data=data,
        homes=_homes(),
        mine=home.home_of(g.user),
        sentence=data.sentence(lambda v: money(v, currency, 2)),
        states=month_end.STATES,
        get_started=(steps := get_started()),
        get_started_alone=bool(steps) and first_run.alone(g.db),
    )


@bp.post("/account/home")
@login_required
def choose():
    """Make Today or Clients this person's home page (staff only; nothing else changes)."""
    if not is_staff():
        abort(403)
    choice = request.form.get("home", "")
    if choice not in open_to(g.user):
        abort(400)
    g.db.execute("UPDATE users SET home = ? WHERE id = ?", (choice, g.user["id"]))
    flash(f"{home.HOMES[choice][0]} is now your home page. It opens when you sign in and from the logo.", "success")
    return redirect(safe_next(request.form.get("next"), url_for("auth.account")))
