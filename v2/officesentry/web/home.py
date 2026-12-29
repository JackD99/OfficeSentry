"""Home pages by role (``home.py``): Today for technicians, Clients for account managers, Helpdesk for first line.

Staff only, over the tenants they see narrowed to their chosen group. ``/home`` opens the page the person
picked in Account settings (``users.home``); sign-in lands there and the logo links to it. Clients keep their
own home (the dashboard).

**Helpdesk** (``helpdesk``) is for whoever answers the phone, over every client they see: the group picked elsewhere
doesn't narrow it, since anyone may ring. Each thing on it opens by the rules it has everywhere else: the box asks
``jump.py``, the outages are ``outages.py``'s and the list is ``recent.lookups``.

Someone who may annotate a client's findings (``findings.manage``) hands any of its lines on Today to a
colleague who sees that line there, or snoozes it out of the list for a while: a finding line through
``findings.hand`` and ``findings.snooze`` on each finding behind it, any other line through ``item_state``.
Nothing is written to a tenant, and the public demo's visitor never changes anything.

Each line on Today is new to its reader until they open it (today.js) or mark it as seen, one or all at once
(``seen_line``, ``seen_all``, ``today_seen``). It's theirs alone, so everyone who sees the line may.
"""

from __future__ import annotations

import zlib
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from flask import Blueprint, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import (
    change_plan,
    delivery,
    findings,
    first_run,
    formatting,
    home,
    item_states,
    jobs,
    leaving,
    left_out,
    month_end,
    today_seen,
    upcoming,
)
from ..db import audit, transaction, try_write
from ..formatting import parse
from ..issued import period_label
from ..reports import precomputed, views
from ..reports.data_reports import Rows
from ..reports.monthly_review import setting
from ..text import plural
from . import finding, outages, own_checks, public_demo, recent, saving, shared_faults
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
from .one_company import one_company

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
    home.LEAVER: leaving.NEEDS,  # a due line about people leaving (``home.need_of``)
    "own": "reports.security",  # and the whole report the check is made from (``own_checks.readable``)
    "reply": "reports.security",  # a client's reply to a recommendation, from its client portal
}


def open_to(user) -> list[str]:
    """The home pages this person may open, in menu order."""
    if user is None or user["role"] == "client":
        return []
    a = access_of(user)
    pages = [key for key, caps in NEEDS.items() if a.can_all(caps)]
    if home.TODAY in pages and not any(a.can(cap) for kind, cap in LINE_NEEDS.items() if kind != home.LEAVER):
        pages.remove(home.TODAY)  # it would nearly always be empty: at most somebody leaving this week
    if home.CLIENTS in pages and home.TODAY in pages and one_company():
        pages.remove(home.CLIENTS)  # nothing to compare the costs of
    return pages


def home_key(user) -> str | None:
    """This person's home page: Today or Costs by client as they chose, or the other when their choice is closed
    to them. Helpdesk for someone with neither who may search their clients, and None for anyone else."""
    pages = open_to(user)
    if not pages:
        staff = user is not None and user["role"] != "client"
        return home.HELPDESK if staff and access_of(user).can("clients.compare") else None
    chosen = home.home_of(user)
    return chosen if chosen in pages else pages[0]


def home_url(user) -> str:
    """Where this person's home page is, or the client dashboard for someone without one."""
    key = home_key(user)
    return url_for(f"home.{key}") if key else url_for("tenants.dashboard")


def line_href(entry: home.Entry) -> str:
    """Where a line on Today (and in its emailed ledger, ``delivery.build_ledger_email``) points: the client's page
    that shows or fixes it."""
    tenant_id = entry.tenant["id"]
    if entry.target == "findings" and len(entry.ids) == 1:  # one finding: its own sheet, not a list to find it in
        # On a phone the sheet starts well below the client's tabs and figures, so open the page at it.
        return url_for("reports.finding", tenant_id=tenant_id, finding_id=entry.ids[0], _anchor="finding-sheet")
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
    if entry.target == "own":
        return url_for("own_checks.client", tenant_id=tenant_id) + entry.anchor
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
    return with_links(steps) if steps else None


def with_links(steps: list[first_run.Step]) -> list[first_run.Step]:
    for step in steps:
        kind, _, tenant_id = step.target.partition(":")
        if kind == "connections":
            step.href = url_for("admin.connections")
        elif kind == "new_tenant":
            step.href = url_for("tenants.new_tenant")
        elif kind == "partner":
            step.href = url_for("onboarding.partner_customers")
        elif kind == "onboarding":
            step.href = url_for("onboarding.index")
        elif kind == "tenant":
            step.href = url_for("tenants.tenant", tenant_id=int(tenant_id))
    return steps


@bp.get("/home")
@login_required
def index():
    return redirect(home_url(g.user))


@bp.get("/helpdesk")
@needs("clients.compare", kind="staff")
def helpdesk():
    tenants = visible_tenants(g.db, g.user)
    return render_template(
        "home_helpdesk.html",
        tenants=tenants,
        active=sum(bool(t["enabled"]) for t in tenants),
        outages=outages.across(tenants),
        lookups=recent.lookups(tenants),
        keeps=recent.keeps(),
    )


def _homes() -> dict:
    return {k: v for k, v in home.HOMES.items() if k in open_to(g.user)}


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
        own=own_checks.readable_on([t["id"] for t in tenants]),
        seen=seen,
        reader=g.user["id"],
    )


def _due_soon(data: home.Today) -> str:
    """Coming up on what the section about it counts, for these clients when the page is narrowed to a group."""
    filters: dict = {upcoming.WHEN: [upcoming.NOW, upcoming.DAYS_7]}
    if g.group_scope.group:
        filters["Client"] = sorted({e.tenant["name"] for e in data.entries if e.kind == "due"})
    empty = upcoming.report(upcoming.Upcoming([], datetime.now(UTC), 0))
    return views.rows_link(empty, Rows(upcoming.TABLE, filters), url_for("upcoming.index"))


def _ledger_groups(entries: list[home.Entry]) -> list[list[home.Entry]]:
    """Fold what's one job at several clients at its first position, only within one section of the visible ledger:
    the same message, or mailboxes nearly full, whose messages each name their own."""
    groups = []
    deadlines = {}
    for entry in entries:
        if entry.kind != "due":
            groups.append([entry])
            continue
        said = home.MAILBOXES if home.is_mailboxes(entry) else entry.text
        key = (entry.new, entry.level, entry.word, said)
        if key not in deadlines:
            deadlines[key] = []
            groups.append(deadlines[key])
        deadlines[key].append(entry)
    return groups


def _fold_name(group: list[home.Entry]) -> str:
    """A fold's own name in the page's address, the same at every visit while it says the same."""
    first = group[0]
    said = home.MAILBOXES if home.is_mailboxes(first) else first.text
    return f"{zlib.crc32(f'{first.new}|{first.level}|{first.word}|{said}'.encode()):08x}"


@bp.get("/today")
@needs("clients.compare", kind="staff")
@group_aware
def today():
    if home.TODAY not in open_to(g.user):  # it would always be empty: they start on Helpdesk
        return redirect(home_url(g.user))
    now = datetime.now(UTC)
    demo = public_demo.active(g.db)  # every visitor is one account: the line stays the last day for all
    last, _, keep = home.since_for({} if demo else g.user, now)
    tenants = scoped_tenants()
    data = _today(tenants, None if demo else now)
    data.one_company = one_company()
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
        home.lead_with_what_was_found(entry)
        if entry.snoozed_until:
            entry.snooze_stamp = stamp(parse(entry.snoozed_until) or now, now, zone)[1]
    lines = [
        (e.tenant["id"], e.need)
        for e in data.entries + data.snoozed
        if e.acts and can("findings.manage", e.tenant["id"])
    ]
    holders, cannot = ({}, {}) if demo else hands_of(lines)
    return render_template(
        "home_today.html",
        data=data,
        outages=outages.across(tenants),
        shared_links=shared_faults.links(),
        first_visit=not demo and g.user["today_opened_at"] is None,
        # Findings that came in since the last visit, when some new ones are older than that.
        arrived=sum(e.count for e in data.new if e.kind == "finding" and e.when >= last),
        last_visit=stamp(last, now, zone)[1],
        marks_seen=not demo,
        made_at=now.strftime(findings.ISO),
        due_title=home.due_title,
        due_href=_due_soon(data) if data.due else "",
        mine=home.home_of(g.user),
        reviews=None if demo else reviews_waiting(),
        get_started=(steps := get_started()),
        get_started_alone=bool(steps) and first_run.alone(g.db),
        ledger_groups=_ledger_groups,
        fold_name=_fold_name,
        fold_title=home.fold_title,
        holders=holders,
        cannot=cannot,
        # The addresses that no longer get some emails, for whoever can do something about it.
        left_out=(
            left_out.everything(g.db, visible_tenants(g.db, g.user), across=can("settings.manage")).to_look_at
            if not demo and can("emails.manage") and can_open("email.overview")
            else []
        ),
        # First reports that should have gone and are held: nobody would know to look for them.
        held=(
            delivery.first_reports_waiting(
                g.db, app_config(), {t["id"] for t in visible_tenants(g.db, g.user) if can("emails.view", t["id"])}
            )
            if not demo and can("emails.view") and can_open("email.overview")
            else []
        ),
        snoozes=SNOOZES,
    )


# -- Handing a line on and snoozing it ------------------------------------------------------------

SNOOZES = {"tomorrow": "Until tomorrow morning", "week": "For a week"}
MORNING = time(6)  # a line snoozed until tomorrow comes back at this hour, in the MSP's timezone
KEY_LENGTH = 300


def can_hold(user, tenant_id: int, kind: str) -> bool:
    """Whether this kind of line on this client can be handed to someone, or is still theirs to do: they're on the
    team, their account works, and they see the client and that kind of line there."""
    if user["role"] == "client" or user["disabled"] or not can_see_tenant(g.db, user, tenant_id):
        return False
    return access_of(user, g.db).can(LINE_NEEDS[kind], tenant_id)


def holders_of(lines) -> dict[tuple[int, str], list]:
    """For each client and kind of line in ``lines``: the colleagues it can be handed to, as ``finding.holders``
    gives them."""
    return hands_of(lines)[0]


# Why a colleague who sees a client can't be handed a kind of line there: what their role doesn't open.
SHUT = {
    "reports.security": "their role doesn't open findings",
    "reports.tenant": "their role doesn't open tenant reports",
    "collect": "their role doesn't refresh data",
    leaving.NEEDS: "their role doesn't open people",
}


def hands_of(lines) -> tuple[dict[tuple[int, str], list], dict[tuple[int, str], list[dict]]]:
    """``holders_of``, and for the same places the colleagues who see the client but can't be handed that kind of line,
    each with why. Somebody who doesn't see the client isn't named."""
    staff = g.db.execute(
        "SELECT * FROM users WHERE role <> 'client' AND disabled = 0 ORDER BY username COLLATE NOCASE"
    ).fetchall()
    rights = [(u, access_of(u, g.db)) for u in staff]
    out, cannot = {}, {}
    for tenant_id, kind in set(lines):
        need = LINE_NEEDS[kind]
        here = [(u, r.can(need, tenant_id)) for u, r in rights if can_see_tenant(g.db, u, tenant_id)]
        out[(tenant_id, kind)] = [u for u, may in here if may]
        cannot[(tenant_id, kind)] = [
            {"id": u["id"], "name": u["username"], "need": need, "why": SHUT[need]} for u, may in here if not may
        ]
    return out, cannot


def refused(who) -> str:
    """Why a job wasn't handed on. ``who`` is None unless they hold this kind of line, so then it's an accepted risk."""
    if who is None:
        return "Pick someone who can open this at the client."
    return f"{who['username']} can't take the review of an accepted risk: their role doesn't open findings."


def snooze_until(choice: str, now: datetime, zone: ZoneInfo) -> str | None:
    """When a snooze picked on the page ends (ISO, UTC): tomorrow at MORNING in the MSP's timezone, or a week
    from now. Anything else wakes the line."""
    if choice == "tomorrow":
        day = now.astimezone(zone).date() + timedelta(days=1)
        return datetime.combine(day, MORNING, tzinfo=zone).astimezone(UTC).strftime(findings.ISO)
    if choice == "week":
        return (now + timedelta(days=7)).strftime(findings.ISO)
    return None


@dataclass
class Picked:
    """The line a form names on a client, as it is now."""

    tenant: dict
    kind: str
    key: str
    ids: list[int] = field(default_factory=list)  # the open findings behind a finding line
    items: list[upcoming.Item] = field(default_factory=list)  # what's coming up behind a due line
    states: item_states.States = field(default_factory=dict)

    @property
    def said(self) -> str:
        """The line in the activity log."""
        if self.ids:
            return f"{self.key} ({len(self.ids)} findings)"
        return "; ".join(f"due:{i.type}:{i.title}" for i in self.items) or self.key


def can_take(who, tenant_id: int, items) -> bool:
    """Whether somebody who can hold this line may have these things coming up as well: whoever gets the review of an
    accepted risk becomes its owner, and has to open the client's findings (as ``finding.holders``)."""
    return all(i.type != upcoming.RISK for i in items) or can_hold(who, tenant_id, "finding")


def picked(tenant) -> Picked:
    """The line the form names on this client: its kind, its key and what's behind it now (only this client's: a
    finding line's open findings of that check, a due line's things coming up). The person must see that kind of line
    there."""
    tenant_id = tenant["id"]
    key = request.form.get("key", "")[:KEY_LENGTH]
    kind, _, rest = key.partition(":")
    need = home.need_of(key)
    if (
        kind not in LINE_NEEDS
        or kind == home.LEAVER
        or kind in ("first", "fixed")
        or (rest and kind in ("collection", "access"))
    ):
        abort(400)
    require(LINE_NEEDS[need], tenant_id=tenant_id)
    line = Picked(dict(tenant), need, key, states=item_states.load(g.db, [tenant_id]))
    if kind == "due":
        wanted = set(request.form.getlist("item")) or {key}
        listed = upcoming.collect(g.db, [tenant], leavers=lambda _: need == home.LEAVER).items
        line.items = [i for i in listed if i.key in wanted and home.need_of(i.key) == need]
        if not line.items and need != home.LEAVER:
            # one of Microsoft's changes before it's coming up, or that nobody could look for
            line.items = [i for i in change_plan.items(g.db, [tenant], listed) if i.key in wanted]
    elif kind == "finding":
        wanted = [int(i) for i in request.form.getlist("finding") if i.isdigit()]
        marks = ",".join("?" * len(wanted))
        rows = g.db.execute(
            f"SELECT id FROM findings WHERE id IN ({marks}) AND tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
            (*wanted, tenant_id, rest),
        )
        line.ids = [r["id"] for r in rows]
    if kind in ("due", "finding") and not (line.items or line.ids):
        abort(404)
    return line


def follow(line: Picked) -> None:
    """Say the same of the rest of the job, in the same transaction: the finding about something coming up, or what's
    coming up about a finding."""
    jobs.follow(g.db, line.tenant, line.ids, line.items)


def keep(line: Picked, **values) -> None:
    """Set a line's hand-off, snooze or date where it isn't about findings (``item_states``)."""
    for item in line.items:
        item_states.keep_item(g.db, line.states, item, **values)
    follow(line)
    if not line.items:
        item_states.keep(g.db, line.tenant["id"], line.key, **values)


def hand_to(line: Picked, who) -> None:
    """Hand the line to a colleague (their user row, who the caller has checked may hold it), or back to nobody.
    The day it's to be done by stays with the job, and what was in hand is for the new holder to say again."""
    by, now, tenant_id = g.user["username"], datetime.now(UTC).strftime(findings.ISO), line.tenant["id"]
    for finding_id in line.ids:
        findings.hand(g.db, finding_id, who["id"] if who else None, by)
    if line.ids:
        follow(line)
    else:
        given = dict(item_states.NOBODY)
        if who:
            del given["do_by"]
            given |= {"handed_to": who["id"], "handed_by": by, "handed_at": now}
        keep(line, **given)
    action = "finding_handed" if line.ids else "item_handed"
    audit(g.db, by, action, tenant_id, f"{line.said} to {who['username'] if who else 'nobody'}")


def _back():
    return redirect(url_for("home.today") + "#ledger")


@bp.post("/tenants/<int:tenant_id>/today/hand")
@needs("findings.manage", kind="staff")
def hand_line(tenant_id: int):
    """Hand a line on Today to a colleague who sees it on this client, or back to nobody."""
    line = picked(tenant_or_404(tenant_id))
    to = request.form.get("to", "").strip()
    who = None
    if "to" not in request.form:  # sent without its list (today.js fills it in): never "nobody" by accident
        flash("Pick who to hand it to.", "error")
        return _back()
    if to:
        who = next((u for u in finding.holders(tenant_id, LINE_NEEDS[line.kind]) if str(u["id"]) == to), None)
        if who is None or not can_take(who, tenant_id, line.items):
            return saving.answer(refused(who), _back(), ok=False)
    with transaction(g.db):
        hand_to(line, who)
    return saving.answer(f"Handed to {who['username']}." if who else "Nobody holds it now.", _back())


@bp.post("/tenants/<int:tenant_id>/today/snooze")
@needs("findings.manage", kind="staff")
def snooze_line(tenant_id: int):
    """Keep a line out of Today's list until tomorrow morning or for a week, or bring it back now."""
    line = picked(tenant_or_404(tenant_id))
    until = snooze_until(request.form.get("until", ""), datetime.now(UTC), _zone())
    by, now = g.user["username"], datetime.now(UTC).strftime(findings.ISO)
    with transaction(g.db):
        for finding_id in line.ids:
            findings.snooze(g.db, finding_id, until, by)
        if line.ids:
            follow(line)
        else:
            snoozed = (until, by, now) if until else (None, None, None)
            keep(line, **dict(zip(("snoozed_until", "snoozed_by", "snoozed_at"), snoozed, strict=True)))
        action = "finding_snoozed" if line.ids else "item_snoozed"
        audit(g.db, by, action, tenant_id, f"{line.said} until {until or 'now'}")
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
    need = home.need_of(key)
    if need not in LINE_NEEDS or key == home.LEAVER:
        abort(400)
    require(LINE_NEEDS[need], tenant_id=tenant_id)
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


# To propose, narrowed to one kind of thing to raise: its name, and whether a client has it.
RAISE = {
    "": ("All clients", lambda r: True),
    "lapsed": ("Lapsed", lambda r: r.lapsings),
    "projects": ("Projects", lambda r: r.to_propose),
    "renewals": ("Renewing", lambda r: r.renewals),
    "waste": ("Unused licences", lambda r: r.waste),
}


def reviews_waiting() -> dict | None:
    """This month's reviews still to approve, for the line that opens the first (``reporting.first_waiting``)."""
    from .reporting import first_waiting  # it reads this module

    return first_waiting()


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
    # The tiles open Coming up on the subscriptions they count. A lapsing one and a renewal can be in the same window,
    # so each is asked for by name.
    coming = upcoming.report(upcoming.Upcoming([], datetime.now(UTC), 0))

    def due(lapsing: bool) -> str:
        items = [i for i in data.due if i.lapsing == lapsing]
        windows = {i.window for i in items}
        filters = {
            upcoming.WHEN: [w for w in upcoming.WINDOWS if w in windows],
            "Type": list(home.RENEWAL_TYPES),
            "What": sorted({i.title for i in items}),
        }
        if g.group_scope.group:
            filters["Client"] = sorted({i.tenant["name"] for i in items})
        return views.rows_link(coming, Rows(upcoming.TABLE, filters), url_for("upcoming.index"))

    show = request.args.get("show", "")
    show = show if show in RAISE else ""
    return render_template(
        "home_clients.html",
        rows=[r for r in data.rows if RAISE[show][1](r)],
        pending=[] if show else data.pending,
        show=show,
        shows=[(key, label, sum(1 for r in data.rows if has(r))) for key, (label, has) in RAISE.items()],
        reviews=reviews_waiting(),
        renewals_href=due(lapsing=False),
        lapsing_href=due(lapsing=True),
        data=data,
        mine=home.home_of(g.user),
        sentence=data.sentence(lambda v: money(v, currency, 2)),
        plans={r.tenant["id"] for r in data.rows if can_open("year_plan.client", tenant_id=r.tenant["id"])},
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
