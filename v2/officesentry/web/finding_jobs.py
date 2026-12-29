"""The open findings drawn as jobs (``reports/findings_jobs.py``) on the Findings page: who has each, where in Microsoft
to do it, and handing it on. The page itself is ``reports._findings_page``."""

from __future__ import annotations

from datetime import datetime

from flask import g, request

from .. import formatting, home
from ..reports import findings_jobs, views
from . import microsoft, public_demo
from .access import can, is_staff, opens_on


def other_way(view, handed: bool, as_jobs: bool) -> str:
    """The same findings drawn the other way: the full list, or the jobs, which can't be sorted or lose a column."""
    if not as_jobs and not findings_jobs.shows(view):
        view = views.View(filters=view.filters, ages=view.ages, excluded=view.excluded, limits=view.limits)
    query = [q for q in ("mine=1" if handed else "", "list=1" if as_jobs else "", view.query()) if q]
    return request.path + ("?" + "&".join(query) if query else "")


def page(t, tv, view, current, now, handed: bool) -> dict:
    """What the page needs to draw the open findings as jobs (``findings_jobs``). Who has each, where in Microsoft to do
    it and handing it on are the team's alone."""
    full = request.path + ("?mine=1&list=1" if handed else "?list=1")
    found = findings_jobs.build(g.db, t, tv, view, current, now, full, opens_on(t["id"]))
    out = {
        "jobs": found,
        "work": {},
        "where": {},
        "people": [],
        "cannot": [],
        "first_day": datetime.now(formatting.current().tz).date().isoformat(),
    }
    if not is_staff():
        return out
    out["where"] = microsoft.for_checks(t, [j.key for j in found])
    demo = public_demo.active(g.db)
    manages = can("findings.manage", t["id"]) and not demo
    if manages:
        from . import home as home_pages  # it reads the reports, which draw this page

        place = (t["id"], "finding")
        holders, cannot = home_pages.hands_of([place])
        out["people"], out["cannot"] = holders[place], cannot[place]
    by_id = {f["id"]: f for f in current}
    ids = {f["handed_to"] for f in current if f["handed_to"]}
    names = home.usernames(g.db, ids) | {g.user["id"]: "you"}
    for job in found:
        rows = [by_id[i] for i in job.ids]
        holders = [f["handed_to"] for f in rows]
        one = holders[0] if len(set(holders)) == 1 else None
        days = {f["do_by"] for f in rows}
        out["work"][job.key] = {
            "tenant": t,
            "text": job.title,
            "key": f"finding:{job.key}",
            "ids": job.ids,
            "item_keys": [],
            "holder": one,
            "do_by": days.pop() if len(days) == 1 else None,
            "in_hand": all(f["in_hand_at"] for f in rows),
            "who": findings_jobs.who_has(holders, names),
            "acts": not demo and (manages or one == g.user["id"]),
        }
    return out
