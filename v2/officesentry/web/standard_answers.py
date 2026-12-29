"""Standard answers: what the MSP says about its own service on clients' forms, written once (Settings).

``reports/standard_answers.py`` stores them and says when a form uses one. An answer reaches several clients at once
and the page names every client, so it's for someone who may answer for all of them (``manages_answers``). Anyone else
who may answer a client's forms still sees the answer there, and can give that client one of its own: there, or on the
client's *Standard answers* page, which has every question at once (``client``).
"""

from __future__ import annotations

import re

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from ..reports import evidence_answers, questionnaires, schemes, standard_answers
from ..reports.evidence_base import MAX_NOTE
from ..text import listed, plural
from . import client_overrides
from .access import current, needs, refused, tenant_or_404

bp = Blueprint("standard_answers", __name__)

CHANGED = "Somebody changed this answer while you had it open, so yours wasn't saved. This is how it is now."
COMPANY = re.compile(r"[\s,]+(?:ltd|limited|plc|llp|llc|inc)\.?$", re.I)  # often left off when a client is named
FORMS = ("insurance", "supplier")  # the forms whose questions are offered first


def manages_answers() -> bool:
    """May the signed-in person write standard answers? They go on every client's forms, so only someone who sees
    every client and may answer for each of them."""
    a = current()
    return a is not None and a.is_staff and a.sees_all and {"findings.manage", "reports.security"} <= a.everywhere()


def _every_client_or_403() -> None:
    if not manages_answers():
        refused("standard answers")
        abort(403)


def _topic_or_404(topic: str):
    _every_client_or_403()
    if topic not in evidence_answers.STANDARD:
        abort(404)
    return evidence_answers.STANDARD[topic]


def _tenants():
    # Archived ones too, so a choice made for them is kept for when they're restored.
    return g.db.execute("SELECT id, name, tenant_ref, archived_at FROM tenants ORDER BY name COLLATE NOCASE").fetchall()


def _on_forms() -> set[str]:
    return {i.topic for key in FORMS for i in questionnaires.SETS[key].items}


def _to_write(written) -> list[tuple[str, list]]:
    """The questions with no standard answer yet, those the insurance and supplier forms ask first."""
    left = [q for key, q in evidence_answers.STANDARD.items() if key not in written]
    asked = _on_forms()
    groups = (
        ("On insurance and supplier forms", [q for q in left if q.key in asked]),
        ("Only in other evidence packs", [q for q in left if q.key not in asked]),
    )
    return [(title, found) for title, found in groups if found]


@bp.get("/admin/standard-answers")
@needs("findings.manage", "reports.security", kind="staff")
def index():
    _every_client_or_403()
    if topic := request.args.get("topic"):  # the box that picks a question to answer
        _topic_or_404(topic)
        return redirect(url_for("standard_answers.edit", topic=topic))
    written = standard_answers.every(g.db)
    here = {t["id"] for t in _tenants() if not t["archived_at"]}
    answers = [
        (
            q,
            written[key],
            len((used := standard_answers.clients(g.db, key) & here) - (own := standard_answers.with_own(g.db, key))),
            len(used & own),
        )
        for key, q in evidence_answers.STANDARD.items()
        if key in written
    ]
    return render_template(
        "standard_answers.html",
        answers=sorted(answers, key=lambda a: not a[1].old),
        old=sum(s.old for _, s, _, _ in answers),
        to_write=_to_write(written),
        clients=len(here),
        differing=client_overrides.differing_answers(),
    )


# -- One client -----------------------------------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/answers")
@needs("findings.manage", "reports.security", kind="staff")
def client(tenant_id: int):
    """Every question a standard answer can be written for, as this client's forms answer it."""
    t = tenant_or_404(tenant_id)
    found = schemes.context(g.db, t).answers
    asked = _on_forms()
    groups: dict[str, list] = {"own": [], "waits": [], "standard": [], "data": [], "none": []}
    for key in sorted(evidence_answers.STANDARD, key=lambda k: k not in asked):  # what forms ask first
        a = found[key]
        groups[_state(a)].append(a)
    return render_template(
        "client_answers.html",
        tenant=t,
        groups=[(state, *GROUPS[state], rows) for state, rows in groups.items() if rows],
        own=len(groups["own"]),
        answers=evidence_answers.ANSWERS,
        max_note=MAX_NOTE,
        managing=manages_answers(),
    )


GROUPS = {
    "own": ("This client's own answers", "They come before your standard answers, which never change them."),
    "waits": ("Needs a look", "Your standard answer is chosen for this client, but its forms don't use it yet."),
    "standard": ("Your standard answers", "Write this client its own where the standard one isn't quite right."),
    "data": ("Answered from Microsoft 365", "Worked out from what was collected."),
    "none": ("Not answered yet", "Forms ask for these. Write one for this client, or a standard answer for several."),
}


def _state(a) -> str:
    if a.own:
        return "own"
    if a.override:
        return "standard"
    if a.standard_waits:
        return "waits"
    return "none" if a.needs_input else "data"


@bp.post("/tenants/<int:tenant_id>/answers/<topic>/standard")
@needs("findings.manage", "reports.security", kind="staff")
def use(tenant_id: int, topic: str):
    """Use a standard answer for this client, or stop. Whoever writes them chose its clients, and its words may be about
    some of them, so only they put it on another's forms."""
    t = tenant_or_404(tenant_id)
    if topic not in evidence_answers.STANDARD or request.form.get("use") not in ("0", "1"):
        abort(404)
    on = request.form["use"] == "1"
    if on:
        _every_client_or_403()
    if standard_answers.use(g.db, topic, t["id"], on, g.user["username"]):
        flash(f"{t['name']} {'uses' if on else 'no longer uses'} your standard answer to this.", "success")
    return redirect(url_for(".client", tenant_id=t["id"], _anchor=f"answer-{topic}"))


def _draw(q, form=None):
    """The page to write one answer; ``form`` keeps what was typed when it couldn't be saved."""
    standard = standard_answers.every(g.db).get(q.key)
    chosen = standard_answers.clients(g.db, q.key)
    return render_template(
        "standard_answer.html",
        q=q,
        standard=standard,
        answer=form["answer"] if form else standard.answer if standard else "Yes",
        note=form["note"] if form else standard.note if standard else q.template,
        new_clients=form["new_clients"] if form else bool(standard and standard.new_clients),
        chosen=form["chosen"] if form else chosen,
        own=standard_answers.with_own(g.db, q.key),
        tenants=_tenants(),
        answers=standard_answers.ANSWERS,
        max_note=MAX_NOTE,
        version=standard_answers.page_version(g.db, q.key),
    )


def _named(note: str) -> list[str]:
    """The clients an answer's words name. Everybody it's used for would read that, so whoever saves it is told."""
    names = {t["name"]: COMPANY.sub("", t["name"].strip()) for t in _tenants()}
    return [n for n, short in names.items() if short and re.search(rf"(?<!\w){re.escape(short)}(?!\w)", note, re.I)]


def _ids(name: str) -> set[int]:
    return {int(x) for x in request.form.getlist(name) if x.isdigit()}


@bp.route("/admin/standard-answers/<topic>", methods=["GET", "POST"])
@needs("findings.manage", "reports.security", kind="staff")
def edit(topic: str):
    q = _topic_or_404(topic)
    if request.method != "POST":
        return _draw(q)
    f = request.form
    answer = "Yes" if q.kind == "text" else f.get("answer", "")
    if answer not in standard_answers.ANSWERS:
        abort(400)
    typed = {
        "answer": answer,
        "note": f.get("note", ""),
        "new_clients": f.get("new_clients") == "1",
        "chosen": _ids("tenants"),
    }
    if not typed["note"].strip():
        flash("Write the text to put on the form.", "error")
        return _draw(q, typed)
    try:
        standard_answers.save(
            g.db,
            topic,
            answer,
            typed["note"],
            typed["chosen"],
            _ids("shown"),
            typed["new_clients"],
            g.user["username"],
            f.get("seen", ""),
        )
    except standard_answers.Changed:
        flash(CHANGED, "error")
        return redirect(url_for("standard_answers.edit", topic=topic))
    n = len(standard_answers.clients(g.db, topic) - standard_answers.with_own(g.db, topic))
    flash(f"Saved. It's used for {plural(n, 'client')}." if n else "Saved. No client uses it yet.", "success")
    if named := _named(typed["note"]):
        flash(
            f"The words name {listed(named)}. Every client this is used for reads them, so take the name out if they "
            "shouldn't see it.",
            "warning",
        )
    return redirect(url_for("standard_answers.index"))


@bp.post("/admin/standard-answers/<topic>/confirm")
@needs("findings.manage", "reports.security", kind="staff")
def confirm(topic: str):
    """Say an answer is still right, from its own page or from a client's form that's waiting for it."""
    _topic_or_404(topic)
    back = url_for("standard_answers.edit", topic=topic)
    if (tenant_id := request.form.get("tenant", "")).isdigit():
        t = tenant_or_404(int(tenant_id))
        scheme = request.form.get("scheme", "")
        if request.form.get("from") == "answers":
            back = url_for(".client", tenant_id=t["id"], _anchor=f"answer-{topic}")
        elif scheme in schemes.SCHEMES:
            back = url_for("evidence.scheme_page", tenant_id=t["id"], scheme=scheme, _anchor=f"answer-{topic}")
    try:
        standard_answers.confirm(g.db, topic, g.user["username"], request.form.get("seen", ""))
    except standard_answers.Changed:
        flash("Somebody changed this answer while you had it open. Read it again before you confirm it.", "error")
        return redirect(url_for("standard_answers.edit", topic=topic))
    flash("Confirmed. The forms it's chosen for can use it for another year.", "success")
    return redirect(back)


@bp.post("/admin/standard-answers/<topic>/delete")
@needs("findings.manage", "reports.security", kind="staff")
def delete(topic: str):
    _topic_or_404(topic)
    if standard_answers.remove(g.db, topic, g.user["username"]):
        flash("Deleted. The forms that used it ask for an answer again.", "success")
    return redirect(url_for("standard_answers.index"))
