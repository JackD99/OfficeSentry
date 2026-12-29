"""Old findings (``old_findings.py``): what's been open for over 90 days at every client, by check, and one place to
decide what to do about it.

The list is for staff who compare clients and open their findings, with the clients they see and no others. Deciding
takes ``findings.manage`` at the client (and ``projects.manage`` to plan a project there), so one decision covers only
the clients where the person has it. The page that asks for confirmation says how many findings that is, and names every
client left out. What's saved is exactly what that page counted: if any of it has changed since, it asks again.

Nothing here is written to a tenant, and no client account opens these pages.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import my_work, old_findings, projects
from ..db import audit, transaction
from ..old_findings import ACCEPT, HAND, NEEDS, OPENS, OUT, PROJECT, STATES, Choice, Old
from ..reports import precomputed
from ..text import counted, plural, verb
from . import finding, public_demo
from . import my_work as my_work_pages
from .access import access_of, can, can_see_tenant, needs, visible_tenants
from .across import _picker
from .groups import as_page, group_aware, scoped_tenants

bp = Blueprint("old_findings", __name__)

KINDS = (HAND, PROJECT, ACCEPT, OUT)
NOTE_LENGTH = 500


def _tenants() -> list:
    """The clients in the chosen group whose findings the person may open."""
    return [t for t in scoped_tenants() if can(OPENS, t["id"])]


def _may_decide(tenant_id: int) -> bool:
    return can("findings.manage", tenant_id) and not public_demo.active(g.db)


def _may_make(kind: str, tenant_id: int) -> bool:
    """Whether the person may make, or undo, this kind of decision at a client."""
    return _may_decide(tenant_id) and (kind != PROJECT or can("projects.manage", tenant_id))


def _staff_for(tenant_ids) -> list[tuple[dict, set[int]]]:
    """Everybody on the team who opens findings at one of these clients at least, with the ones they do."""
    out = []
    for u in g.db.execute(
        "SELECT * FROM users WHERE role <> 'client' AND disabled = 0 ORDER BY username COLLATE NOCASE"
    ).fetchall():
        a = access_of(u, g.db)
        opens = {t for t in tenant_ids if can_see_tenant(g.db, u, t) and a.can(OPENS, t)}
        if opens:
            out.append((dict(u), opens))
    return out


@as_page("old_findings.index")
def waiting() -> tuple[int, str] | None:
    """How many still need a decision, or None while the projects some could be in are being worked out."""
    if "to_decide" not in g:
        tenants = _tenants()
        if precomputed.ready(g.db, old_findings.with_plans(g.db, tenants), ("projects",), 0)[1]:
            return None
        g.to_decide = old_findings.to_decide(g.db, tenants)
    n = g.to_decide
    return n, f"{counted(n, 'decision')} to make about old findings"


def _shown() -> str:
    show = request.args.get("show", "")
    return show if show in STATES else NEEDS


@bp.get("/across/old-findings")
@needs("clients.compare", OPENS, kind="staff")
@group_aware
def index():
    tenants = _tenants()
    backlog = old_findings.collect(g.db, tenants)
    g.to_decide = len(backlog.groups(NEEDS))  # for the link to this page
    show = _shown()
    seen = {t["id"] for t in tenants}
    return render_template(
        "old_findings.html",
        backlog=backlog,
        groups=backlog.groups(show),
        show=show,
        states=STATES,
        summary=old_findings.summary(backlog),
        decisions=old_findings.recent(g.db, seen, _may_make),
        clients=len(tenants),
        **_picker(),
    )


# -- One check -------------------------------------------------------------------------------------------------


@dataclass
class Asked:
    """The form as it was sent, so a page that says what's wrong with it loses nothing."""

    kind: str = ""
    clients: set[int] = field(default_factory=set)
    note: str = ""
    to: str = ""
    do_by: str = ""
    reason: str = ""
    owner: str = ""
    until: str = ""


def _asked() -> Asked:
    said = {name: request.form.get(name, "").strip() for name in ("note", "to", "do_by", "reason", "owner", "until")}
    kind = request.form.get("kind", "")
    said |= {name: " ".join(said[name].split())[:NOTE_LENGTH] for name in ("note", "reason")}
    clients = {int(x) for x in request.form.getlist("clients") if x.isdecimal()}
    return Asked(kind if kind in KINDS else "", clients, **said)


@bp.get("/across/old-findings/<key>")
@needs("clients.compare", OPENS, kind="staff")
@group_aware
def check(key: str):
    """One check's old findings, client by client, and what can be decided about them."""
    show = _shown()
    backlog = old_findings.collect(g.db, _tenants(), rule_key=key)
    if not backlog.having(show):
        flash("Nothing old is left there. Somebody may have decided, or it was fixed.", "success")
        return redirect(url_for("old_findings.index", show=None if show == NEEDS else show))
    asked = None
    if request.args.get("pick") == "beyond":  # the clients whose standard leaves the check out
        asked = Asked(OUT, {c.tenant["id"] for grp in backlog.groups() for c in grp.beyond})
    return _check_page(backlog, show, asked)


def _check_page(backlog, show: str = NEEDS, asked: Asked | None = None, problem: str = ""):
    (group,) = backlog.groups(show)
    mine = {c.tenant["id"] for c in group.clients if _may_decide(c.tenant["id"])} if show == NEEDS else set()
    offered = [
        o for o in group.found if o.tenant["id"] in mine and o.project and can("projects.manage", o.tenant["id"])
    ]
    title = projects.PROJECTS[offered[0].project].title if offered else ""
    page = render_template(
        "old_findings_check.html",
        group=group,
        show=show,
        states=STATES,
        counts={s: backlog.count(s) for s in STATES},
        mine=mine,
        severe=any(o.severe for o in group.found if o.tenant["id"] in mine),
        asked=asked or Asked(clients=mine),
        project=title,
        project_clients=len({o.tenant["id"] for o in offered}),
        staff=_staff_for(mine) if mine else [],
        first_day=my_work_pages.first_day(),
        first_review_day=finding.first_review_day(),
        problem=problem,
        demo=public_demo.active(g.db),
    )
    return page, 400 if problem else 200


# -- Deciding ------------------------------------------------------------------------------------------------


@dataclass
class Covered:
    """What a decision would cover, and which of the ticked clients it leaves out, and why."""

    found: list[Old]
    left: list[tuple[str, int, str]]  # (client, findings, why)

    @property
    def ids(self) -> str:
        return ",".join(str(i) for i in sorted(o.id for o in self.found))

    @property
    def clients(self) -> int:
        return len({o.tenant["id"] for o in self.found})


def _choice(asked: Asked, found: list[Old]) -> tuple[Choice | None, set[int] | None, str]:
    """What the form decides, the clients whoever it names can open (None when it names nobody), and what's wrong with
    it in plain words."""
    staff = {str(u["id"]): (u, opens) for u, opens in _staff_for({o.tenant["id"] for o in found})}
    if not asked.kind:
        return None, None, "Choose what to do with them."
    if asked.kind == HAND:
        who, opens = staff.get(asked.to, (None, None))
        if who is None:
            return None, None, "Pick someone who can open these clients' findings."
        by = my_work.parse_day(asked.do_by, date.fromisoformat(my_work_pages.first_day()))
        if by is None:
            return None, None, "Give a date to do it by, from today to a year ahead."
        return Choice(HAND, who=who, until=by.isoformat()), opens, ""
    if asked.kind == ACCEPT:
        who, opens = staff.get(asked.owner, (None, None))
        if asked.owner and who is None:
            return None, None, "Pick an owner who can open these clients' findings."
        if not asked.reason:
            return None, None, "Give a reason for accepting the risk."
        until = _day(asked.until)
        if until < finding.first_review_day():  # "" too
            return None, None, "Give a review date after today."
        if who is None and any(o.severe for o in found):
            return None, None, "Pick who looks after it: some of these are critical or high."
        return Choice(ACCEPT, asked.reason, who, until), opens, ""
    return Choice(asked.kind, asked.note if asked.kind == OUT else ""), None, ""


def _day(text: str) -> str:
    """A real date as YYYY-MM-DD, or ""."""
    try:
        return date.fromisoformat(text).isoformat()
    except ValueError:
        return ""


def _cover(asked: Asked, found: list[Old], opens: set[int] | None, who: str) -> Covered:
    """``found`` is what still needs a decision at the ticked clients the person may change."""
    kept, left = [], Counter()
    for o in found:
        why = ""
        if opens is not None and o.tenant["id"] not in opens:
            why = f"{who} can't open this client's findings"
        elif asked.kind == PROJECT and not can("projects.manage", o.tenant["id"]):
            why = "You can't change this client's projects"
        elif asked.kind == PROJECT and not o.project:
            why = "There isn't enough work here for a project. Hand it to someone instead"
        if why:
            left[o.tenant["name"], why] += 1
        else:
            kept.append(o)
    return Covered(kept, sorted((name, n, why) for (name, why), n in left.items()))


def _work_out(key: str, asked: Asked):
    """Everything as it is now: the old findings, the decision, what it covers, and what's wrong."""
    backlog = old_findings.collect(g.db, _tenants())
    mine = [
        o
        for o in backlog.having(NEEDS)
        if o.row["rule_key"] == key and o.tenant["id"] in asked.clients and _may_decide(o.tenant["id"])
    ]
    if not mine:
        return backlog, None, Covered([], []), "Tick at least one client."
    choice, opens, problem = _choice(asked, mine)
    if problem:
        return backlog, None, Covered([], []), problem
    covered = _cover(asked, mine, opens, choice.who["username"] if choice.who else "")
    if not covered.found:
        problem = f"Nothing would change. {covered.left[0][2]}."
    return backlog, choice, covered, problem


@bp.post("/across/old-findings/<key>")
@needs("clients.compare", OPENS, "findings.manage", kind="staff")
def decide(key: str):
    """Say what the decision covers and ask, or, sent back from that page, make it."""
    if public_demo.active(g.db):
        abort(403)
    asked = _asked()
    if request.form.get("back"):
        return _again(key, asked)
    backlog, choice, covered, problem = _work_out(key, asked)
    if problem:
        return _again(key, asked, problem)
    confirmed = request.form.get("confirmed", "")
    if confirmed != covered.ids:
        return _confirm(key, asked, backlog, choice, covered, bool(confirmed))
    with transaction(g.db):
        # Again, now that nobody else can write: what's decided is what the page counted, or nothing.
        backlog, choice, covered, problem = _work_out(key, asked)
        same = not problem and covered.ids == confirmed
        if same:
            _make(key, choice, covered.found)
    if problem:
        return _again(key, asked, problem)
    if not same:
        return _confirm(key, asked, backlog, choice, covered, True)
    n = len(covered.found)
    flash(f"Decided for {counted(n, 'finding')} at {plural(covered.clients, 'client')}: {_words(choice)}.", "success")
    return redirect(url_for("old_findings.index"))


def _words(choice: Choice) -> str:
    said = choice.said
    return said[0].lower() + said[1:]


def _make(key: str, choice: Choice, found: list[Old]) -> None:
    by = g.user["username"]
    old_findings.decide(g.db, choice, found, by)
    # An entry for each client, since people read the activity log for the clients they see.
    for tenant_id, n in Counter(o.tenant["id"] for o in found).items():
        audit(g.db, by, "old_findings_decided", tenant_id, f"{key}: {plural(n, 'finding')}. {choice.said}")


def _again(key: str, asked: Asked, problem: str = ""):
    """The form as it was sent."""
    backlog = old_findings.collect(g.db, _tenants(), rule_key=key)
    if not backlog.having(NEEDS):
        flash("Nothing old is left there. Somebody may have decided, or it was fixed.", "success")
        return redirect(url_for("old_findings.index"))
    return _check_page(backlog, asked=asked, problem=problem)


def _confirm(key: str, asked: Asked, backlog, choice: Choice, covered: Covered, changed: bool):
    at = Counter(o.tenant["name"] for o in covered.found)
    return render_template(
        "old_findings_confirm.html",
        key=key,
        title=old_findings.title_of(key),
        asked=asked,
        choice=choice,
        covered=covered,
        severities=Counter(o.row["severity"] for o in covered.found),
        at=sorted(at.items(), key=lambda x: x[0].lower()),
        also=old_findings.also_planned(backlog, covered.found) if choice.kind == PROJECT else 0,
        project=projects.PROJECTS[covered.found[0].project].title if choice.kind == PROJECT else "",
        changed=changed,
    )


@bp.post("/across/old-findings/undo")
@needs("clients.compare", OPENS, "findings.manage", kind="staff")
def undo():
    """Take a decision back at every client where the person may, in whichever group they're looking at."""
    if public_demo.active(g.db):
        abort(403)
    asked = request.form.get("decision", "")
    decision_id = int(asked) if asked.isdecimal() and len(asked) < 18 else 0
    by = g.user["username"]
    seen = [t["id"] for t in visible_tenants(g.db, g.user) if can(OPENS, t["id"])]
    with transaction(g.db):
        row = g.db.execute("SELECT kind FROM finding_decisions WHERE id = ?", (decision_id,)).fetchone()
        mine = {t for t in seen if row and _may_make(row["kind"], t)}
        decision, undone = old_findings.undo(g.db, decision_id, mine, by)
        for tenant_id, n in undone.items():
            said = f"{decision['rule_key']}: {plural(n, 'finding')}. Was: {decision['said']}"
            audit(g.db, by, "old_findings_undone", tenant_id, said)
    if undone:
        n = sum(undone.values())
        again = verb(n, "It may need a decision again.", "They may need a decision again.")
        flash(f"Undone for {counted(n, 'finding')} at {plural(len(undone), 'client')}. {again}", "success")
    else:
        flash("There was nothing left to undo.", "error")
    return redirect(url_for("old_findings.index"))
