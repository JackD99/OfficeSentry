"""My work (``my_work.py``): one list of everything handed to the person signed in, at every client, and the same list
for each person on the team.

Staff only. A list has only what its reader may open: clients they see, and at each the kinds of line they open there
(``home.LINE_NEEDS``, as on Today), whoever holds it. The team's page is for those who hand work on
(``findings.manage``), and has only the clients where they may (``visible_tenants`` sees to it). What someone was handed
and can't do any more, because their account is gone or they lost access, is listed first there, and everyone who could
hand it on is told on their own list.

Whoever holds a job may set its date and say it's in hand; handing it to someone else takes ``findings.manage``. Nothing
is written to a tenant, and nothing here is shown to a client.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, date, datetime

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import findings, formatting, home, item_states, my_work, upcoming
from ..db import audit, transaction
from ..formatting import parse
from ..text import plural, verb
from . import finding, public_demo, reporting, saving
from . import home as home_pages
from .access import (
    access_of,
    can,
    can_open,
    can_see_tenant,
    current,
    needs,
    safe_next,
    tenant_or_404,
    visible_tenants,
)
from .groups import as_page, group_aware, scope, scoped_tenants
from .held import held_on

bp = Blueprint("my_work", __name__)

STUCK = "stuck"  # the team page's list of what nobody can do
SEES = {
    "finding": "its findings",
    "due": "what's coming up there",
    home.LEAVER: "its people",
    "reply": "its findings",
}
MOST = 500  # jobs handed on at once


def open_to(user) -> bool:
    """Whether the person could ever be handed something, so whether the menu has the page."""
    return (
        bool(user) and user["role"] != "client" and any(access_of(user).can(c) for c in home_pages.LINE_NEEDS.values())
    )


def _today() -> date:
    return datetime.now(formatting.current().tz).date()


def first_day() -> str:
    """The earliest day a job can be set for: today, where the MSP is."""
    return _today().isoformat()


def _work(holder: int | None = None, tenants: list | None = None) -> my_work.Work:
    """The jobs the person signed in may open: what ``holder`` holds, or everyone's, each with why its holder can't do
    it, if they can't. At every client they see, or only at ``tenants``."""
    a = current()
    work = my_work.build(
        g.db,
        visible_tenants(g.db, g.user) if tenants is None else tenants,
        lambda kind, tenant_id: a.can(home_pages.LINE_NEEDS[kind], tenant_id),
        _today(),
        holder=holder,
    )
    users = {u["id"]: u for u in g.db.execute("SELECT * FROM users").fetchall()}
    why: dict[tuple, str] = {}
    for job in work.jobs:
        place = (job.holder, job.tenant["id"], job.kinds)
        if place not in why:
            reasons = [_why_stuck(users.get(job.holder), job.tenant["id"], kind) for kind in job.kinds]
            why[place] = "" if "" in reasons else reasons[0]
        job.stuck = why[place]
        _dress(job)
    return work


def _why_stuck(user, tenant_id: int, kind: str) -> str:
    """Why the holder can't do this kind of job on this client, or nothing."""
    if user is None:
        return "The account it was handed to has been deleted"
    if user["disabled"]:
        return f"{user['username']}'s account is switched off"
    if user["role"] == "client" or not can_see_tenant(g.db, user, tenant_id):
        return f"{user['username']} can't open this client any more"
    if not home_pages.can_hold(user, tenant_id, kind):
        return f"{user['username']} can't open {SEES.get(kind, 'its collections')} any more"
    return ""


def _dress(job: my_work.Job) -> None:
    """The line's link, and how it says when a snooze ends."""
    line = job.line
    line.href = home_pages.line_href(line)
    if line.kind == "finding" and line.count > 1 and job.holder == g.user["id"]:  # only theirs, as the job counts
        line.href = url_for("reports.tenant_findings", tenant_id=job.tenant["id"], mine=1) + line.anchor
    if line.snoozed_until:
        now = datetime.now(UTC)
        line.snooze_stamp = home_pages.stamp(parse(line.snoozed_until) or now, now, formatting.current().tz)[1]


def _forms(jobs: Iterable[my_work.Job]) -> dict:
    """What the jobs' menus need: who each can be handed to, by client and kind, where the person may hand it on."""
    if public_demo.active(g.db):
        return {"holders": {}, "cannot": {}, "acts": False}
    places = {(j.tenant["id"], j.need) for j in jobs if can("findings.manage", j.tenant["id"])}
    holders, cannot = home_pages.hands_of(places)
    return {"holders": holders, "cannot": cannot, "acts": True}


def _date(day: date) -> str:
    return formatting.day(day.isoformat())


@as_page("my_work.index")
def jobs_handed() -> int:
    """How many jobs My work lists for the person signed in, in the group they chose. Worked out once a request."""
    if "jobs_handed" not in g:
        g.jobs_handed = len(_work(g.user["id"], scoped_tenants()).of(g.user["id"]).jobs)
    return g.jobs_handed


def questions() -> list[dict]:
    """What colleagues have asked this person about a client's month, still to answer. Read once a request."""
    if "questions" not in g:
        g.questions = reporting.questions_for_me() if can_open("reporting.index") else []
    return g.questions


def waiting() -> tuple[int, str]:
    n, asked = jobs_handed(), len(questions())
    said = f"{plural(n, 'job')} handed to you"
    return n + asked, f"{said} and {plural(asked, 'question')} to answer" if asked else said


@bp.get("/my-work")
@needs(kind="staff")
@group_aware
def index():
    # Built for every client, so work outside the group that's chosen is still mentioned.
    everyone = _work() if can("findings.manage") else None
    all_mine = (everyone or _work(g.user["id"])).of(g.user["id"])
    mine = all_mine.at({t["id"] for t in scoped_tenants()}) if scope().group else all_mine
    g.jobs_handed = len(mine.jobs)
    today = home.TODAY in home_pages.open_to(g.user)  # not for whoever starts on Helpdesk
    # Someone who can hand work on hears of what's stuck where they can.
    stuck = [j for j in everyone.stuck.jobs if can("findings.manage", j.tenant["id"])] if everyone else []
    return render_template(
        "my_work.html",
        work=mine,
        sentence=mine.sentence(_date),
        stuck=len(stuck),
        outside=len(all_mine.jobs) - len(mine.jobs),
        reviews=reporting.handed_to_me() if can_open("reporting.index") else None,
        questions=questions(),
        opens=open_to(g.user),
        today_open=today,
        starts=[name for name, opens in (("Today", today), ("Coming up", can_open("upcoming.index"))) if opens],
        first_day=first_day(),
        **_forms(mine.jobs),
    )


@dataclass
class Person:
    id: int | str
    name: str
    work: my_work.Work


@bp.get("/my-work/team")
@needs("findings.manage", kind="staff")
@group_aware
def team():
    """Everyone's jobs by person, with whoever could be handed some and has none; or one person's list
    (``?person=``), or what nobody can do any more (``?person=stuck``)."""
    chosen = request.args.get("person", "")
    # What nobody can do any more is listed whatever the group: the notes that link to it count every client.
    work = _work(tenants=None if chosen == STUCK else scoped_tenants())
    if chosen:
        person = _person(work, chosen)
        jobs = person.work.jobs
        forms = _forms(jobs)
        movable = [j for j in jobs if forms["holders"].get((j.tenant["id"], j.need))]
        return render_template(
            "my_work_person.html",
            person=person,
            work=person.work,
            sentence=person.work.sentence(_date),
            colleagues=_colleagues(forms["holders"], person.id),
            movable={j.id for j in movable},
            first_day=first_day(),
            **forms,
        )
    clients = [t for t in scoped_tenants() if t["enabled"] and can("findings.manage", t["id"])]
    kinds = ("finding", "due", home.LEAVER, "collection")
    places = [(t["id"], k) for t in clients for k in kinds if can(home_pages.LINE_NEEDS[k], t["id"])]
    holders, cannot = home_pages.hands_of(places)
    names = {u["id"]: u["username"] for people in holders.values() for u in people}
    nothing = {c["name"] for others in cannot.values() for c in others if c["id"] not in names}
    names |= {j.holder: j.line.holder for j in work.jobs if not j.stuck}
    people = [Person(uid, name, work.of(uid)) for uid, name in names.items()]
    people.sort(key=lambda p: (-len(p.work.jobs), p.name.lower()))
    return render_template(
        "my_work_team.html",
        people=people,
        takes=_takes(holders),
        nothing=sorted(nothing, key=str.lower),
        stuck=(_work() if scope().group else work).stuck,
        total=sum(len(p.work.jobs) for p in people),
        paused=work.paused,
        without=work.without,
    )


KINDS = {
    "finding": "findings",
    "due": "renewals and deadlines",
    home.LEAVER: "people leaving",
    "collection": "collections",
}


def _takes(holders: dict[tuple[int, str], list]) -> dict[int, str]:
    """What somebody can be handed, in words, for whoever can't be handed every kind of job that's handed on here."""
    kinds: dict[int, set] = {}
    for (_, kind), people in holders.items():
        for u in people:
            kinds.setdefault(u["id"], set()).add(kind)
    every = {kind for _, kind in holders}
    return {
        uid: home.join([KINDS[k] for k in KINDS if k in may]) + (" only" if len(may) == 1 else "")
        for uid, may in kinds.items()
        if may != every
    }


def _person(work: my_work.Work, chosen: str) -> Person:
    if chosen == STUCK:
        return Person(STUCK, "Needs someone else", work.stuck)
    if not chosen.isdigit():
        abort(404)
    uid = int(chosen)
    held = work.of(uid)
    if held.jobs or uid == g.user["id"]:
        return Person(uid, held.jobs[0].line.holder if held.jobs else g.user["username"], held)
    # Nobody else's name is given away: only someone who could be handed work at a client this person hands it on at.
    for t in visible_tenants(g.db, g.user):
        if can("findings.manage", t["id"]):
            for need in set(home_pages.LINE_NEEDS.values()):
                if can(need, t["id"]) and (
                    u := next((u for u in finding.holders(t["id"], need) if u["id"] == uid), None)
                ):
                    return Person(uid, u["username"], held)
    abort(404)


def _colleagues(holders: dict[tuple[int, str], list], but: int | str) -> list[tuple]:
    """Everyone at least one of the jobs could go to, and how many places they'd be able to take."""
    found = {u["id"]: u for people in holders.values() for u in people if u["id"] != but}
    return sorted(found.values(), key=lambda u: u["username"].lower())


# -- Changing a job --------------------------------------------------------------------------------------


def _back(fallback: str = "my_work.index"):
    return redirect(safe_next(request.form.get("next"), url_for(fallback)))


def _mine_or_may_hand_on(line: home_pages.Picked) -> bool:
    """Whether the person may say something about the job: they hold all of it, or hand work on at this client."""
    if can("findings.manage", line.tenant["id"]):
        return True
    if line.ids:
        marks = ",".join("?" * len(line.ids))
        rows = g.db.execute(f"SELECT handed_to FROM findings WHERE id IN ({marks})", line.ids).fetchall()
        held = [r["handed_to"] for r in rows]
    elif line.items:
        held = [(item_states.of(line.states, i) or {}).get("handed_to") for i in line.items]
    else:
        held = [(line.states.get((line.tenant["id"], line.key)) or {}).get("handed_to")]
    return bool(held) and all(h == g.user["id"] for h in held)


@bp.post("/tenants/<int:tenant_id>/work/hand")
@needs("findings.manage", kind="staff")
def hand(tenant_id: int):
    """Hand one job to a colleague who can open it on this client, or back to nobody."""
    line = home_pages.picked(tenant_or_404(tenant_id))
    if "to" not in request.form:  # sent without its list: never "nobody" by accident
        flash("Pick who to hand it to.", "error")
        return _back()
    to, who = request.form["to"].strip(), None
    if to:
        people = finding.holders(tenant_id, home_pages.LINE_NEEDS[line.kind])
        who = next((u for u in people if str(u["id"]) == to), None)
        if who is None or not home_pages.can_take(who, tenant_id, line.items):
            return saving.answer(home_pages.refused(who), _back(), ok=False)
    with transaction(g.db):
        home_pages.hand_to(line, who)
    return saving.answer(f"Handed to {who['username']}." if who else "Nobody holds it now.", _back())


@bp.post("/tenants/<int:tenant_id>/work/date")
@needs(kind="staff")
def set_date(tenant_id: int):
    """Set the day a job should be done by, or take it off."""
    line = home_pages.picked(tenant_or_404(tenant_id))
    if not _mine_or_may_hand_on(line):
        abort(403)
    day = None
    if not request.form.get("remove"):
        day = my_work.parse_day(request.form.get("do_by", "").strip(), _today())
        if day is None:
            flash("Pick a day from today to a year ahead.", "error")
            return _back()
    value = day.isoformat() if day else None
    with transaction(g.db):
        for finding_id in line.ids:
            findings.do_by(g.db, finding_id, value)
        if line.ids:
            home_pages.follow(line)
        else:
            home_pages.keep(line, do_by=value)
        audit(g.db, g.user["username"], "work_dated", tenant_id, f"{line.said} by {value or 'no day'}")
    flash(f"To be done by {_date(day)}." if day else "It has no date now.", "success")
    return _back()


@bp.post("/tenants/<int:tenant_id>/work/in-hand")
@needs(kind="staff")
def in_hand(tenant_id: int):
    """Say that a finding or something on Coming up is being dealt with, or that it isn't after all. When nobody holds
    it, it goes to whoever says so, since they're the one to ask."""
    line = home_pages.picked(tenant_or_404(tenant_id))
    if not (line.items or line.ids):
        abort(400)
    if not _mine_or_may_hand_on(line):
        abort(403)
    on = not request.form.get("undo")
    by, now = g.user["username"], datetime.now(UTC).strftime(findings.ISO)
    with transaction(g.db):
        for item in line.items:
            row = item_states.of(line.states, item) or {}
            said = {"in_hand_by": by if on else None, "in_hand_at": now if on else None}
            if on and not row.get("handed_to") and home_pages.can_take(g.user, tenant_id, [item]):
                said |= {"handed_to": g.user["id"], "handed_by": by, "handed_at": now}
            item_states.keep_item(g.db, line.states, item, **said)
        for finding_id in line.ids:
            row = g.db.execute("SELECT handed_to FROM findings WHERE id = ?", (finding_id,)).fetchone()
            if on and row["handed_to"] is None:
                findings.hand(g.db, finding_id, g.user["id"], by)
            findings.in_hand(g.db, finding_id, by if on else None)
        home_pages.follow(line)
        action = "finding" if line.ids else "item"
        audit(g.db, by, f"{action}_in_hand" if on else f"{action}_not_in_hand", tenant_id, line.said)
    flash("Marked as in hand." if on else "Not in hand any more.", "success")
    return _back()


@bp.post("/my-work/hand")
@needs("findings.manage", kind="staff")
def hand_many():
    """Hand the ticked jobs of one person's list to a colleague. What that colleague can't open stays where it is, and
    the answer says so."""
    work, chosen = _work(), request.form.get("person", "")
    back = url_for("my_work.team", person=chosen) if chosen else url_for("my_work.team")
    ticked = set(request.form.getlist("job")[:MOST])
    jobs = [j for j in _person(work, chosen).work.jobs if j.id in ticked]
    if not jobs:
        flash("Tick the jobs to hand on first.", "error")
        return redirect(back)
    to = request.form.get("to", "").strip()
    who = g.db.execute("SELECT * FROM users WHERE id = ?", (int(to),)).fetchone() if to.isdigit() else None
    going = []
    for job in jobs:
        place = (job.tenant["id"], job.need)
        if who is not None and can("findings.manage", place[0]) and home_pages.can_hold(who, *place):
            if home_pages.can_take(who, place[0], job.items):
                going.append(job)
    if not going:
        flash("Pick someone who can open these on their clients.", "error")
        return redirect(back)
    states = item_states.load(g.db, {j.tenant["id"] for j in going})
    with transaction(g.db):
        for job in going:
            line = home_pages.Picked(job.tenant, job.need, job.line.key, job.line.ids, job.items, states)
            home_pages.hand_to(line, who)
    said = f"Handed {plural(len(going), 'job')} to {who['username']}."
    if left := Counter(j.tenant["name"] for j in jobs if j not in going):
        n = sum(left.values())
        said += f" {n} {verb(n, 'stays', 'stay')} here, because {who['username']} can't open {verb(n, 'it', 'them')}: "
        said += f"{home.join(sorted(left))}."
    flash(said, "success" if not left else "warning")
    return redirect(back)


# -- Coming up ---------------------------------------------------------------------------------------------


def held_renewals(tenants) -> dict[tuple[int, str], str]:
    """Who has each subscription's renewal, by client and Microsoft's id for it, in the words of ``held_on``."""
    renewals = [
        i
        for i in upcoming.collect(g.db, tenants).items
        if i.tenant and i.type in home.RENEWAL_TYPES and can("reports.tenant", i.tenant["id"])
    ]
    held = held_on(renewals)
    return {(i.tenant["id"], i.ref): held[i.place] for i in renewals if i.place in held}


def coming_up_forms(items: Iterable[upcoming.Item]) -> dict:
    """What the menu on each row of Coming up needs, by ``Item.place``: the item, its row, and who it can go to."""
    if public_demo.active(g.db):
        return {"rows": {}, "holders": {}, "cannot": {}}
    items = [i for i in items if i.tenant]
    states = item_states.load(g.db, {i.tenant["id"] for i in items})
    rows = {}
    for item in items:
        row = item_states.of(states, item) or {}
        if can("findings.manage", item.tenant["id"]) or row.get("handed_to") == g.user["id"]:
            rows[item.place] = (item, row)
    places = {(i.tenant["id"], home.need_of(i.key)) for i, _ in rows.values() if can("findings.manage", i.tenant["id"])}
    holders, cannot = home_pages.hands_of(places)
    return {"rows": rows, "holders": holders, "cannot": cannot}
