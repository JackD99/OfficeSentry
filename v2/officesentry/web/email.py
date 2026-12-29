"""Emailed reports: schedules, contacts, alerts, the MSP digest, delivery history and mail settings."""

from __future__ import annotations

import dataclasses
import json
from datetime import UTC, datetime, timedelta

from flask import Blueprint, Response, abort, current_app, flash, g, redirect, render_template, request, url_for

from .. import (
    alerts,
    azure,
    client_portal,
    clouds,
    company_words,
    delivery,
    first_reports,
    issued,
    left_out,
    mail_access,
    mailer,
    month_end,
    new_lists,
    new_rows,
    own_check_alerts,
    own_checks,
    portal_alerts,
    report_access,
    share_links,
    store,
    tenant_groups,
)
from ..certs import cert_der, generate_certificate
from ..checks import PROBLEM_NAMES
from ..db import audit, transaction, utcnow
from ..mailer import Email, MailError
from ..reports import data_reports, pdf_choice, registry, schemes, stationery, views
from ..reports.data_reports import grouped as report_groups
from ..reports.summary import possessive
from ..text import listed, plural
from ..times import ISO
from . import sending
from .access import (
    can,
    can_open,
    current,
    is_staff,
    needs,
    opens_on,
    portal_of,
    require,
    tenant_or_404,
    visible_tenants,
)
from .confirm import confirm_first
from .current import app_config, app_vault
from .filters import _strftime as datefmt
from .groups import group_aware, scope, scoped_tenants
from .reports import hidden_reports
from .warn import warn_first

bp = Blueprint("email", __name__)

# The rendered email is shown in a sandboxed frame: inline styles only, nothing else, and nowhere for a link's
# base or a form to point (default-src doesn't cover either) when the body is opened on its own.
EMAIL_CSP = (
    "default-src 'none'; style-src 'unsafe-inline'; img-src data:; frame-ancestors 'self'; base-uri 'none'; "
    "form-action 'none'"
)


def _is_staff() -> bool:
    return is_staff()


def _settings() -> dict:
    return mailer.mail_settings(g.db)


# -- Loading things the user is allowed to touch ----------------------------------


def _schedule_or_404(schedule_id: int):
    s = g.db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule_id,)).fetchone()
    if s is None:
        abort(404)
    if s["kind"] == "digest":
        if not can("settings.manage"):
            abort(404)
    else:
        tenant_or_404(s["tenant_id"])
    return s


def _needs(key: str) -> set[str]:
    return report_access.sent_report_capabilities(g.db, key)


def _opens(key: str, tenant_id: int) -> bool:
    return all(can(cap, tenant_id) for cap in _needs(key))


def opens_file(kind: str, tenant_id: int) -> bool:
    """Whether the signed-in person sees an issued file in the report history. A pack shared with an auditor went to
    them, not to the client, so the client's people only see it when their portal shows that scheme, and not while
    their own copy of a pack leaves out something it has."""
    if not is_staff() and kind.startswith(share_links.ISSUED_KIND):
        scheme = kind.removeprefix(share_links.ISSUED_KIND)
        if not (_opens(kind, tenant_id) and portal_of(tenant_id).shows_scheme(scheme)):
            return False
        found = schemes.SCHEMES.get(scheme)
        return found is not None and not schemes.left_out_for(found, client_portal.checks_held_back(g.db, tenant_id))
    if not is_staff() and any(map(registry.source_of, report_access.kind_reports(kind))):
        return False  # the report library's own rows are never a client's, whatever their portal shows
    # A column from another report is only for a portal that shows that report.
    if not is_staff() and not all(map(opens_on(tenant_id), report_access.kind_reports(kind)[1:])):
        return False
    return all(can(cap, tenant_id) for cap in report_access.issued_file_capabilities(g.db, kind))


def may_send_view(key: str, query: str, s=None, *, tenant_id: int | None = None) -> bool:
    """Whether the signed-in person may have a view emailed, by schedule ``s`` or on one client (None: across clients).
    They open its report there and every other it has a column from. Across clients that's the reports its columns are
    from, at each client it could cover: managing the settings is what sending the rest takes."""
    others = views.View.parse(query).reports
    if s is not None:
        tenant_id = s["tenant_id"]
    if tenant_id is not None:
        return _opens(report_access.view_kind(key, others), tenant_id)
    if not others:
        return True
    needs = {cap for other in others for cap in report_access.whole_report_capabilities(other)}
    covered = delivery.covered(g.db, s["group_id"] if s is not None else None)
    return all(can(cap, t["id"]) for t in covered for cap in needs)


def _sends_only_what_they_open(s) -> bool:
    """Whether the signed-in person may open every report and saved view a tenant's schedule sends: only
    then may they change it, since changing who it goes to would hand them the rest."""
    return all(_opens(k, s["tenant_id"]) for k in json.loads(s["reports"] or "[]")) and _may_send_its_views(s)


def _may_send_its_views(s) -> bool:
    return all(may_send_view(v.report_key, v.query, s) for v in delivery.schedule_views(g.db, s["id"]))


def may_change(s) -> bool:
    """Whether the signed-in person may still change this scheduled email, as ``edit_schedule`` decides."""
    if s["kind"] == "digest":
        edits = can("settings.manage") and can_open("email.edit_schedule", schedule_id=s["id"])
        return edits and _may_send_its_views(s)
    return can_open("email.edit_schedule", tenant=s["tenant_id"], schedule_id=s["id"]) and _sends_only_what_they_open(s)


PLAN_CONTACTS = (
    "New contacts get this client's report plan emails, which have reports you can't open, so only someone who can"
    " open all of them can add a contact."
)


def _plan_sends_more(tenant_id: int) -> bool:
    """Whether the client's report plan emails a report the signed-in person can't open. A new contact joins
    the plan's emails (``month_end.contact_added``, and whenever the plan is applied), so adding one would hand
    those reports to whoever is added, themselves included: only someone who opens all of them adds contacts."""
    plan, _ = month_end.plan_for(g.db, tenant_id)
    return (
        plan is not None
        and plan["delivery"] == "email"
        and not all(_opens(key, tenant_id) for key in json.loads(plan["reports"] or "[]"))
    )


def _alert_or_404(alert_id: int):
    a = g.db.execute("SELECT * FROM email_alerts WHERE id = ?", (alert_id,)).fetchone()
    if a is None:
        abort(404)
    if a["tenant_id"] is None:
        if not can("settings.manage"):
            abort(404)
    else:
        tenant_or_404(a["tenant_id"])
    return a


def _failed(what: str, error: str) -> str:
    return error if mailer.not_confirmed(error) else f"{what}: {error}"


def _back(tenant_id: int | None):
    """To the list the change was made from, or the client's overview for someone who sets emails up without
    seeing the list (``emails.manage`` without ``emails.view``)."""
    if tenant_id and not can_open("email.tenant_emails", tenant_id=tenant_id):
        return redirect(url_for("tenants.tenant", tenant_id=tenant_id))
    return redirect(url_for("email.tenant_emails", tenant_id=tenant_id) if tenant_id else url_for("email.overview"))


def _accounts() -> mail_access.Accounts:
    """Who may get what, worked out once per request."""
    if "mail_accounts" not in g:
        g.mail_accounts = mail_access.Accounts(g.db)
    return g.mail_accounts


def _decorate(s) -> dict:
    """A schedule row plus what the pages show about it."""
    d = dict(s)
    d["recipients"], d["left_out"] = delivery.who_gets(g.db, s, _accounts())
    d["describe"] = delivery.describe(s)
    d["tz"] = delivery.schedule_tz(s, app_config().timezone)
    # The client is "paused" or "archived": the timer skips it and nothing can be sent by hand.
    d["client_off"] = delivery.client_off(store.get_tenant(g.db, s["tenant_id"])) if s["kind"] == "report" else None
    # A plan schedule that waits for approval never sends on its timer (month_end.approve sends it).
    d["next"] = None if s["on_approval"] or d["client_off"] else delivery.next_send(s, app_config().timezone)
    d["titles"] = delivery.schedule_titles(s, g.db)
    d["upcoming"] = delivery.is_upcoming(s)
    d["views"] = delivery.is_views(s)
    d["ledger"] = delivery.is_ledger(s)
    d["standing"] = None
    if s["only_new"]:
        d["describe"] += ", only when there's something new"
        d["standing"] = new_rows.standing(g.db, s)
    if d["kind"] == "digest" and not d["upcoming"]:
        group = tenant_groups.get(g.db, s["group_id"])
        what = " + ".join(d["titles"]) if d["views"] or d["ledger"] else company_words.said("Client digest")
        d["titles"] = [f"{what} · {group['name']}" if group else what + company_words.said(" · every client")]
    d["held"] = None  # why the client's report can't go yet
    if s["kind"] == "report" and not s["only_new"] and not d["client_off"]:
        d["held"] = delivery.held(g.db, s, store.get_tenant(g.db, s["tenant_id"]), app_config().timezone)
    plan = month_end.get_plan(g.db, s["plan_id"]) if s["plan_id"] else None
    d["portal_only"] = plan is not None and plan["delivery"] == "portal"
    d["due_now"] = d["next"] is not None and d["next"] <= datetime.now(UTC)
    return d


def _decorate_alert(a) -> dict | None:
    if a is None:
        return None
    d = dict(a)
    d["recipients"], d["left_out"] = delivery.recipients(g.db, "alert", a["id"]), []
    if a["tenant_id"]:  # one about every client is checked for each client as it goes
        d["recipients"], d["left_out"] = delivery.who_gets_alert(
            g.db, a, store.get_tenant(g.db, a["tenant_id"]), _accounts()
        )
    return d


def _last_errors(schedule_ids: list[int]) -> dict[int, dict]:
    if not schedule_ids:
        return {}
    rows = g.db.execute(
        f"SELECT * FROM email_deliveries WHERE id IN (SELECT MAX(id) FROM email_deliveries"
        f" WHERE schedule_id IN ({','.join('?' * len(schedule_ids))}) GROUP BY schedule_id)",
        schedule_ids,
    )
    return {r["schedule_id"]: r for r in rows}


# -- Tenant page ---------------------------------------------------------------------


@bp.get("/tenants/<int:tenant_id>/schedules")
@needs("emails.view")
def tenant_emails(tenant_id: int):
    t = tenant_or_404(tenant_id)
    staff = _is_staff()
    schedules = [
        _decorate(s) for s in g.db.execute("SELECT * FROM email_schedules WHERE tenant_id = ? ORDER BY id", (t["id"],))
    ]
    last = _last_errors([s["id"] for s in schedules])
    contacts = delivery.tenant_contacts(g.db, t["id"])
    kinds = "" if staff else " AND kind = 'report'"  # alerts go to the team only
    deliveries = g.db.execute(
        f"SELECT * FROM email_deliveries WHERE tenant_id = ?{kinds} ORDER BY id DESC LIMIT 25", (t["id"],)
    ).fetchall()
    stale = _superseded(deliveries) if staff else set()
    if not staff:
        deliveries = [c for c in (_client_copy(d, contacts) for d in deliveries) if c]
    alert = _decorate_alert(g.db.execute("SELECT * FROM email_alerts WHERE tenant_id = ?", (t["id"],)).fetchone())
    upcoming = sorted((s for s in schedules if s["next"] and s["recipients"]), key=lambda s: s["next"])
    failing = [s for s in schedules if s["last_status"] == "failed" and not s["held"]]
    settings = _settings()
    return render_template(
        "schedules.html",
        tenant=t,
        staff=staff,
        schedules=schedules,
        last=last,
        deliveries=deliveries,
        stale=stale,
        alert=alert,
        contacts=contacts,
        adds_contacts=staff and not _plan_sends_more(t["id"]),
        team=delivery.team_contacts(g.db),
        upcoming=upcoming[0] if upcoming else None,
        first=_first_report(t) if staff else None,
        failing=failing,
        rows=sending.rows({t["id"]: t}, schedules, [alert] if alert else []) if staff else [],
        period=month_end.current_period(app_config().timezone),
        mail_ready=mailer.is_configured(settings),
        sent_30=g.db.execute(
            f"SELECT COUNT(*) FROM email_deliveries WHERE tenant_id = ? AND status = 'sent' AND created_at >= ?{kinds}",
            (t["id"], _days_ago(30)),
        ).fetchone()[0],
    )


MARKED = (first_reports.HAND, first_reports.SAID)  # by somebody here, so it can be undone


def _first_report(tenant) -> dict | None:
    """The Emails page's card about a client's first report: it hasn't had one, or somebody marked that it has. None
    once Office Sentry has sent one, or for a client from before."""
    row = g.db.execute("SELECT * FROM first_reports WHERE tenant_id = ?", (tenant["id"],)).fetchone()
    if row is None:
        return {"held": first_reports.held(g.db, tenant), "marked": None}
    return {"held": None, "marked": row["source"], "at": row["first_at"]} if row["source"] in MARKED else None


@bp.post("/tenants/<int:tenant_id>/first-report")
@needs("emails.manage", "reports.security", kind="staff")
def mark_first_report(tenant_id: int):
    """What Office Sentry can't know about a client's first report: somebody sent it themselves (``sent``), or the
    client had reports before Office Sentry (``before``). ``undo`` takes either back."""
    t = tenant_or_404(tenant_id)
    what = request.form.get("what", "")
    if what not in ("sent", "before", "undo"):
        abort(400)
    now = datetime.now(UTC)
    if what == "sent" and (waits := first_reports.held(g.db, t)):
        flash(waits.text, "error")
        return _back(t["id"])
    period = month_end.current_period(app_config().timezone, now)
    facts = month_end.first_facts(g.db, t, period, now) if what == "sent" else {}
    with transaction(g.db, immediate=True):
        if what == "undo":
            done = first_reports.undo(g.db, t["id"])
        elif done := first_reports.is_first(g.db, t["id"]):
            if what == "sent":
                first_reports.given(g.db, t["id"], period, facts, now, first_reports.HAND)
            else:
                first_reports.had_before(g.db, t["id"])
        if done:
            audit(g.db, g.user["username"], "first_report_marked", t["id"], what)
    said = {
        "sent": "Marked as sent. The next report shows what has improved since.",
        "before": f"{t['name']} won't get a starting point.",
        "undo": f"{possessive(t['name'])} next report is its first again.",
    }
    flash(said[what] if done else "Its first report has already gone.", "success" if done else "error")
    return _back(t["id"])


def _superseded(deliveries) -> set[int]:
    """Failed emails whose period went out after them: Retry would send it twice, so they show none."""
    return {d["id"] for d in deliveries if d["status"] == "failed" and delivery.superseded(g.db, d)}


def _client_copy(d, contacts) -> dict | None:
    """A delivery as a client may see it: only their own contacts' addresses, never the team's or who on it
    sent it. None for an email that went to none of them."""
    own = {c["email"].lower() for c in contacts}
    shown = [a.strip() for a in (d["recipients"] or "").split(",") if a.strip().lower() in own]
    return {**dict(d), "recipients": ", ".join(shown), "bcc": "", "error": None, "sent_by": ""} if shown else None


@bp.get("/tenants/<int:tenant_id>/report-history")
@needs("emails.view")
def report_history(tenant_id: int):
    """Every report file emailed for this tenant, as it was sent, leaving out reports the person can't open.
    Clients don't see who it went to."""
    t = tenant_or_404(tenant_id)
    sends = []
    for s in issued.history(g.db, t["id"]):
        files = [f for f in s["files"] if opens_file(f["kind"], t["id"])]
        if files:
            sends.append({**s, "files": files, "titles": list(dict.fromkeys(f["title"] for f in files))})
    return render_template(
        "report_history.html", tenant=t, staff=_is_staff(), sends=sends, downloads=can("export", t["id"])
    )


def _file_needs(tenant_id: int, report_id: int, **_) -> tuple[str, ...]:
    """``needs(also=...)`` for an issued file: what its report needs, once the file is looked up."""
    row = g.db.execute(
        "SELECT kind FROM issued_reports WHERE id = ? AND tenant_id = ?", (report_id, tenant_id)
    ).fetchone()
    return tuple(sorted(report_access.issued_file_capabilities(g.db, row["kind"]))) if row else ()


@bp.get("/tenants/<int:tenant_id>/report-history/<int:report_id>")
@needs("emails.view", "export", also=_file_needs)
def issued_report(tenant_id: int, report_id: int):
    t = tenant_or_404(tenant_id)
    r = issued.get(g.db, t["id"], report_id)
    if r is None:
        abort(404)
    require(*_file_needs(t["id"], report_id), tenant_id=t["id"])
    if not opens_file(r["kind"], t["id"]):
        abort(404)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"issued:{r['filename']}")
    return Response(
        bytes(r["data"]),
        content_type=r["content_type"],  # as stored, charset and all
        headers={"Content-Disposition": f'attachment; filename="{r["filename"]}"'},
    )


def _days_ago(days: int) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).strftime(ISO)


# -- Schedule form (report bundles and digests) ------------------------------------------


def _blank(kind: str, reports=None) -> dict:
    return {
        "id": None,
        "kind": kind,
        "reports": reports or (["review"] if kind == "report" else []),
        "include_xlsx": 1,
        "pdf": "",
        "frequency": "monthly",
        "day_of_week": 0,
        "day_of_month": 1,
        "hour": 8,
        "timezone": "",
        "message": "",
        "enabled": 1,
        "group_id": None,
        "only_new": 0,
        "every_weekday": 0,
    }


def _catalog(tenant_id: int | None) -> list[delivery.ReportOption]:
    """The reports a schedule may send: for one tenant, those the person may open there (and an add-on's
    report only where the add-on is on)."""
    hide = {f"data:{key}" for key in hidden_reports(tenant_id)}
    return [o for o in delivery.catalog(g.db) if o.key not in hide and (tenant_id is None or _opens(o.key, tenant_id))]


def _form_values(kind: str, tenant_id: int | None) -> dict:
    f = request.form
    valid = {o.key for o in _catalog(tenant_id)}
    values = {
        "kind": kind,
        "reports": [k for k in dict.fromkeys(f.getlist("reports")) if k in valid] if kind == "report" else [],
        "include_xlsx": 1 if f.get("include_xlsx") else 0,
        "pdf": pdf_choice.from_form(f, stationery.load(g.db, tenant_id)) if kind == "report" else "",
        "frequency": f.get("frequency", ""),
        "day_of_week": f.get("day_of_week", type=int, default=0),
        "day_of_month": f.get("day_of_month", type=int, default=1),
        "hour": f.get("hour", type=int, default=-1),
        "timezone": f.get("timezone", "").strip(),
        "message": f.get("message", "").strip()[:1000],
        # A digest can cover one tenant group (tenant_groups.py); report emails are one tenant's already.
        "group_id": f.get("group_id", type=int) if kind == "digest" else None,
    }
    # Saved views can go only when there's something new, and then every weekday too (new_lists.py).
    values["only_new"] = 1 if f.get("when") == "new" else 0
    values["every_weekday"] = 1 if values["frequency"] == delivery.WEEKDAYS else 0
    if values["every_weekday"]:
        values["frequency"] = "weekly"  # what's stored beside it (delivery.cadence)
    if values["group_id"] is not None and tenant_groups.get(g.db, values["group_id"]) is None:
        abort(400)
    if (
        values["frequency"] not in delivery.FREQUENCIES
        or not 0 <= values["day_of_week"] <= 6
        or not 1 <= values["day_of_month"] <= 28
        or not 0 <= values["hour"] <= 23
    ):
        abort(400)
    if values["timezone"] and not delivery.valid_timezone(values["timezone"]):
        abort(400)
    return values


def _chosen_contacts(tenant_id: int | None) -> tuple[list[int], list[str]]:
    """Contact ids ticked on the form, plus a new one typed in. Only the tenant's and the team's count."""
    errors = []
    allowed = {c["id"] for c in delivery.team_contacts(g.db)}
    if tenant_id:
        allowed |= {c["id"] for c in delivery.tenant_contacts(g.db, tenant_id)}
    ids = [int(i) for i in request.form.getlist("contacts") if i.isdigit() and int(i) in allowed]
    email = request.form.get("new_email", "").strip()
    if email:
        if not mailer.valid_email(email):
            errors.append(f"“{email}” isn't a valid email address.")
        elif tenant_id is None and not can("settings.manage"):
            abort(403)
        elif tenant_id is not None and _plan_sends_more(tenant_id):
            errors.append(PLAN_CONTACTS)
        else:
            ids.append(delivery.add_contact(g.db, tenant_id, request.form.get("new_name", "").strip()[:100], email))
    return list(dict.fromkeys(ids)), errors


def _new_address_typed() -> bool:
    """A schedule or alert form with a new contact typed in: someone who isn't getting emails yet."""
    return bool(request.form.get("new_email", "").strip())


OWN_CHECK_CONTACTS = (
    "These alerts also send what your own checks find in reports you can't open, so only someone who can open them all"
    " can add an address without an account here."
)


def _alert_sends_more(tenant_id: int | None, added: list[int]) -> bool:
    """Whether an alert would send somebody added to it more than the signed-in person can open. Everyone with an
    account gets only what it opens (``delivery.own_copies``). An address without one gets all of it, so adding one
    would hand those reports to whoever reads it. The client's own people are only sent checks shared with them."""
    accounts = mail_access.Accounts(g.db)
    marks = ",".join("?" * len(added))
    contacts = g.db.execute(f"SELECT * FROM contacts WHERE id IN ({marks})", added).fetchall()
    unknown = [c for c in contacts if not accounts.of(c["email"])]
    if not unknown:
        return False
    checks = (
        own_checks.every(g.db) if tenant_id is None else own_checks.for_clients(g.db, [tenant_id]).get(tenant_id, [])
    )
    held, team = current().everywhere(), any(c["tenant_id"] is None for c in unknown)
    return any(
        not (
            own_check_alerts.capabilities(c.report) <= held
            if tenant_id is None
            else current().can_all(own_check_alerts.capabilities(c.report), tenant_id)
        )
        for c in checks
        if c.alerts and (team or c.shared)
    )


def _my_views(across: bool, tenant_id: int | None = None) -> dict[int, dict]:
    """The signed-in person's saved views that a schedule can send, by id: for one tenant, of reports they
    may open there."""
    rows = g.db.execute(
        "SELECT * FROM saved_views WHERE user_id = ? ORDER BY name COLLATE NOCASE", (g.user["id"],)
    ).fetchall()
    return {
        r["id"]: dict(r)
        for r in rows
        if delivery.can_schedule_view(r["report_key"], across)
        and delivery.can_email_view(r["query"])
        and may_send_view(r["report_key"], r["query"], tenant_id=tenant_id)
    }


def _view_value(v: delivery.ScheduledView, mine: dict) -> str:
    """The form value of a view on a schedule: "s<saved view id>" for one of the person's own saved views,
    "k<id>" to keep the schedule's copy (someone else's view, or one since deleted)."""
    return f"s{v.saved_view_id}" if v.saved_view_id in mine else f"k{v.id}"


def _sent(key: str, query: str) -> dict[str, str]:
    """What an email of a view sends: ``query`` for its own report, and a ``note`` when it also shapes a table of
    another on the same page. An email of it is of one report, so what a client gets never grows because a report
    joined another one's page."""
    whose = views.View.parse(query).split(lambda table: registry.owner_of(key, table))
    others = [data_reports.REPORTS[k][0] for k in whose if k != key]
    if not others:
        return {"query": query, "note": ""}
    return {"query": whose[key].query() if key in whose else "", "note": f"without {' and '.join(others)}"}


def _view_options(schedule_id: int | None, across: bool, tenant_id: int | None) -> list[dict]:
    """The saved views the form offers, by report: the person's own, then copies the schedule already sends."""
    mine = _my_views(across, tenant_id)
    options = [
        {
            "value": f"s{r['id']}",
            "name": r["name"],
            "report": delivery.view_report_title(r["report_key"]),
            **_sent(r["report_key"], r["query"]),
        }
        for r in mine.values()
    ]
    for v in delivery.schedule_views(g.db, schedule_id):
        if _view_value(v, mine).startswith("k"):
            options.append(
                {
                    "value": f"k{v.id}",
                    "name": v.name,
                    "report": v.report_title,
                    "query": v.query,
                    "note": "saved by someone else" if v.saved_view_id else "its saved view was deleted",
                }
            )
    return sorted(options, key=lambda o: (o["report"].lower(), o["name"].lower()))


def _chosen_views(schedule_id: int | None, across: bool, tenant_id: int | None) -> list[delivery.ScheduledView]:
    """The saved views ticked on the form, each copied with its format. Only the person's own saved views,
    or copies the schedule already had, count."""
    mine = _my_views(across, tenant_id)
    kept = {v.id: v for v in delivery.schedule_views(g.db, schedule_id)}
    out = []
    for value in dict.fromkeys(request.form.getlist("views")):
        fmt = request.form.get(f"view_format_{value}", "pdf")
        if fmt not in delivery.VIEW_FORMATS:
            abort(400)
        kind, raw = value[:1], value[1:]
        if not raw.isdigit():
            continue
        if kind == "s" and int(raw) in mine:
            r = mine[int(raw)]
            out.append(delivery.ScheduledView(r["report_key"], r["name"], r["query"], fmt, r["id"]))
        elif kind == "k" and int(raw) in kept:
            out.append(dataclasses.replace(kept[int(raw)], format=fmt))
    return out


def _why_not_only_new(tenant, values: dict, contact_ids: list[int]) -> str:
    """Why an email can't go only when there's something new, or ""."""
    if values["kind"] == "report" and values["reports"]:
        return (
            "Only when there's something new is for saved views on their own. Untick the reports, or make another "
            "email for them."
        )
    if not values["views"]:
        return ""  # said already
    if any(new_rows.of_findings(v.report_key) for v in values["views"]):
        contacts = [c for i in contact_ids for c in g.db.execute("SELECT * FROM contacts WHERE id = ?", (i,))]
        if not new_lists.one_side(contacts):
            return new_lists.BOTH_SIDES
    # One client is enough to see what kind of tables they are; how long each client's list is shows at the first check.
    tenants = [tenant] if tenant else delivery.covered(g.db, values["group_id"])[:3]
    return new_lists.problem_with(g.db, tenants, values["views"], datetime.now(UTC))


def _what_it_sends(s) -> tuple:
    """Everything that decides who may get an email. Somebody kept on it without the access was kept on this."""
    kinds = sorted({v.kind for v in delivery.schedule_views(g.db, s["id"])})
    return sorted(json.loads(s["reports"] or "[]")), s["group_id"], kinds, s["only_new"]


def _render_form(tenant, values: dict, chosen: set[int], errors=()):
    for e in errors:
        flash(e, "error")
    cfg = app_config()
    across = values["kind"] == "digest"
    sends_views = not across or delivery.VIEWS_KEY in values["reports"]
    tenant_id = tenant["id"] if tenant else None
    mine = _my_views(across, tenant_id)
    view_values = {_view_value(v, mine): v.format for v in values.get("views", [])}
    zones = list(
        dict.fromkeys([cfg.timezone, *delivery.COMMON_TIMEZONES] + ([values["timezone"]] if values["timezone"] else []))
    )
    return render_template(
        "schedule_form.html",
        tenant=tenant,
        s=values,
        chosen=chosen,
        catalog=_catalog(tenant_id),
        report_groups=report_groups(hidden_reports(tenant_id), parts=True),
        contacts=delivery.tenant_contacts(g.db, tenant["id"]) if tenant else [],
        adds_contacts=not tenant or not _plan_sends_more(tenant["id"]),
        team=delivery.team_contacts(g.db),
        frequencies=delivery.FREQUENCIES,
        days=delivery.DAYS,
        zones=zones,
        default_tz=cfg.timezone,
        ordinal=delivery.ordinal,
        pdf_available=delivery.export.pdf_available(),
        pdf=pdf_choice.question(values.get("pdf", ""), stationery.load(g.db, tenant_id), saved=bool(values.get("id"))),
        recipients_limit=mailer.MAX_RECIPIENTS,
        groups=tenant_groups.all_groups(g.db) if not tenant else [],
        view_options=_view_options(values.get("id"), across, tenant_id) if sends_views else [],
        view_values=view_values,
        view_formats=delivery.VIEW_FORMATS,
    )


def _save_schedule(tenant, existing=None, coming_up: bool = False, saved_views: bool = False, ledger: bool = False):
    kind = existing["kind"] if existing else ("report" if tenant else "digest")
    tenant_id = tenant["id"] if tenant else None
    values = _form_values(kind, tenant_id)
    # Pausing and resuming is the toggle's job: an edit keeps a paused schedule paused.
    values["enabled"] = existing["enabled"] if existing is not None else 1
    if coming_up or (existing is not None and delivery.is_upcoming(existing)):
        values["reports"] = [delivery.upcoming.KEY]  # a digest schedule that sends the Coming up email
        values["group_id"] = None  # Coming up always covers every tenant
    views_email = saved_views or (existing is not None and delivery.is_views(existing))
    if views_email:
        values["reports"] = [delivery.VIEWS_KEY]  # a digest schedule that sends saved views across tenants
    if ledger or (existing is not None and delivery.is_ledger(existing)):
        values["reports"] = [delivery.LEDGER_KEY]  # Today's ledger, every weekday (delivery.cadence)
        values["frequency"], values["include_xlsx"] = "weekly", 0
        values["only_new"] = 0
    sends_views = kind == "report" or views_email
    values["views"] = (
        _chosen_views(existing["id"] if existing else None, kind == "digest", tenant_id) if sends_views else []
    )
    if not sends_views:
        values["only_new"] = 0
    with transaction(g.db):
        ids, errors = _chosen_contacts(tenant_id)
        if kind == "digest":
            team_ids = {c["id"] for c in delivery.team_contacts(g.db)}
            ids = [i for i in ids if i in team_ids]
        if kind == "report" and not values["reports"] and not values["views"]:
            errors.append("Choose at least one report or saved view to send.")
        if views_email and not values["views"]:
            errors.append("Choose at least one saved view to send.")
        if views_email and not all(
            may_send_view(v.report_key, v.query, {"tenant_id": None, "group_id": values["group_id"]})
            for v in values["views"]
        ):
            errors.append("One of these views has a column from a report that you can't open for every client here.")
        if not ids:
            errors.append("Choose at least one person to send it to.")
        if len(ids) > mailer.MAX_RECIPIENTS:
            errors.append(f"An email can go to at most {mailer.MAX_RECIPIENTS} people.")
        if values["only_new"] and (why := _why_not_only_new(tenant, values, ids)):
            errors.append(why)
        elif values["every_weekday"] and not values["only_new"]:
            errors.append("Every weekday is for an email that goes only when there's something new.")
        if errors:
            # Keep a contact typed in this attempt, so it is ticked when the form comes back.
            values["id"] = existing["id"] if existing else None
            return _render_form(tenant, values, set(ids), errors)

        tz = values["timezone"] or app_config().timezone
        timing = ("frequency", "day_of_week", "day_of_month", "hour", "timezone", "only_new", "every_weekday")
        now = datetime.now(UTC)
        weekdays = delivery.LEDGER_KEY in values["reports"] or values["every_weekday"]
        frequency = delivery.WEEKDAYS if weekdays else values["frequency"]
        fresh_period = delivery.initial_period(
            frequency, values["day_of_week"], values["day_of_month"], values["hour"], tz, now
        )
        before = _what_it_sends(existing) if existing else None
        cols = ("reports", "include_xlsx", "pdf", "message", "enabled", "group_id", *timing)
        params = [
            json.dumps(values["reports"]),
            values["include_xlsx"],
            values["pdf"],
            values["message"],
            values["enabled"],
            values["group_id"],
            *(values[k] for k in timing),
        ]
        if existing is None:
            schedule_id = g.db.execute(
                f"INSERT INTO email_schedules (kind, tenant_id, {', '.join(cols)}, last_period, created_by,"
                f" created_at) VALUES (?, ?, {', '.join('?' * len(cols))}, ?, ?, ?)",
                (kind, tenant_id, *params, fresh_period, g.user["username"], utcnow()),
            ).lastrowid
            action = "email_schedule_created"
        else:
            schedule_id = existing["id"]
            g.db.execute(
                f"UPDATE email_schedules SET {', '.join(c + ' = ?' for c in cols)} WHERE id = ?", (*params, schedule_id)
            )
            if any(existing[k] != values[k] for k in timing):
                g.db.execute(
                    "UPDATE email_schedules SET last_period = ?, attempts = 0, retry_at = NULL WHERE id = ?",
                    (_not_back(existing["last_period"], fresh_period), schedule_id),
                )
            action = "email_schedule_updated"
        delivery.set_recipients(g.db, "schedule", schedule_id, ids)
        if sends_views:
            delivery.set_schedule_views(g.db, schedule_id, values["views"])
        if not values["only_new"]:
            new_rows.forget(g.db, schedule_id)  # chosen again later, it starts from what's there then
        if existing is not None:
            g.db.execute("UPDATE email_schedules SET group_deleted = NULL WHERE id = ?", (schedule_id,))
            now_sends = g.db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule_id,)).fetchone()
            if _what_it_sends(now_sends) != before:
                mail_access.forget_access(g.db, schedule_id)
        what = (
            "coming up"
            if delivery.upcoming.KEY in values["reports"]
            else "saved views"
            if views_email
            else "today's ledger"
            if delivery.LEDGER_KEY in values["reports"]
            else kind
        )
        views_note = (
            f" with {plural(len(values['views']), 'saved view')}" if values["views"] and not views_email else ""
        )
        audit(
            g.db,
            g.user["username"],
            action,
            tenant_id,
            f"{what} {'every weekday' if values['every_weekday'] else values['frequency']}{views_note}"
            f"{', only what is new,' if values['only_new'] else ''} to {plural(len(ids), 'recipient')}",
        )
    s = g.db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule_id,)).fetchone()
    if left := [x for x in delivery.who_gets(g.db, s)[1] if not x.noted]:
        words = mail_access.words(left)
        flash(f"It won't go to {words}. To send, under Planning, has what you can do about it.", "warning")
    if hidden := delivery.not_shared(g.db, tenant, s):
        flash(
            f"Columns from {listed(hidden)} are left out of this email: it goes to {tenant['name']}'s own people, "
            "and their client portal doesn't show that. Choose it for them in Client portal to send them.",
            "warning",
        )
    nxt = delivery.next_send(s, app_config().timezone)
    flash(
        "Saved. "
        + (
            f"{'Next check' if values['only_new'] else 'Next email'}: {datefmt(nxt, '%a %-d %b, %H:%M')}"
            f" ({nxt.tzname()})."
            if nxt
            else "It's paused, so nothing will be sent."
        ),
        "success",
    )
    return _back(tenant_id)


@bp.route("/tenants/<int:tenant_id>/schedules/new", methods=["GET", "POST"])
@needs("emails.manage", "reports.security")  # every report email opens with the security summary
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def new_schedule(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if request.method == "POST":
        return _save_schedule(t)
    team_default = {c["id"] for c in delivery.tenant_contacts(g.db, t["id"])}
    values = _blank("report")
    # "Email this view" from a report's Views menu: start with that view, as a PDF, and no other report.
    picked = _my_views(False, t["id"]).get(request.args.get("view", type=int) or 0)
    if picked:
        values["reports"] = []
        values["views"] = [
            delivery.ScheduledView(picked["report_key"], picked["name"], picked["query"], "pdf", picked["id"])
        ]
    # "Send on a schedule" from a client's Custom reports page (``?report=design:<id>``, or any report the
    # schedule form offers): start with that report ticked and no other.
    elif (report := request.args.get("report", "")) and report in {o.key for o in _catalog(t["id"])}:
        values["reports"] = [report]
    return _render_form(t, values, team_default)


@bp.route("/emails/digests/new", methods=["GET", "POST"])
@needs("settings.manage")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def new_digest():
    if request.method == "POST":
        return _save_schedule(None)
    values = _blank("digest")
    values["frequency"] = "weekly"
    return _render_form(None, values, {c["id"] for c in delivery.team_contacts(g.db)})


@bp.route("/emails/coming-up/new", methods=["GET", "POST"])
@needs("settings.manage")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def new_upcoming():
    """The weekly Coming up email to the team: what falls due in the next 90 days (``upcoming.py``)."""
    if request.method == "POST":
        return _save_schedule(None, coming_up=True)
    values = _blank("digest", [delivery.upcoming.KEY])
    values["frequency"] = "weekly"
    return _render_form(None, values, {c["id"] for c in delivery.team_contacts(g.db)})


@bp.route("/emails/today/new", methods=["GET", "POST"])
@needs("settings.manage")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def new_ledger():
    """Today's ledger for the team every weekday morning (``delivery.build_ledger_email``)."""
    if request.method == "POST":
        return _save_schedule(None, ledger=True)
    values = _blank("digest", [delivery.LEDGER_KEY])
    values["frequency"], values["hour"], values["include_xlsx"] = "weekly", 7, 0
    return _render_form(None, values, {c["id"] for c in delivery.team_contacts(g.db)})


@bp.route("/emails/views/new", methods=["GET", "POST"])
@needs("settings.manage")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def new_views():
    """Saved views across every tenant, or one group, for the team (``delivery.build_views_email``)."""
    if request.method == "POST":
        return _save_schedule(None, saved_views=True)
    values = _blank("digest", [delivery.VIEWS_KEY])
    picked = _my_views(True).get(request.args.get("view", type=int) or 0)
    if picked:
        values["views"] = [
            delivery.ScheduledView(picked["report_key"], picked["name"], picked["query"], "csv", picked["id"])
        ]
    return _render_form(None, values, {c["id"] for c in delivery.team_contacts(g.db)})


@bp.route("/schedules/<int:schedule_id>/edit", methods=["GET", "POST"])
@needs("emails.manage", "reports.security")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def edit_schedule(schedule_id: int):
    s = _schedule_or_404(schedule_id)
    if s["plan_id"]:
        return _on_plan(s)
    tenant = tenant_or_404(s["tenant_id"]) if s["tenant_id"] else None
    if not (_sends_only_what_they_open(s) if tenant is not None else _may_send_its_views(s)):
        flash("Only someone who can open every report this email sends can change it.", "error")
        return _back(s["tenant_id"])
    if request.method == "POST":
        return _save_schedule(tenant, s)
    values = dict(s)
    values["reports"] = json.loads(s["reports"] or "[]")
    values["views"] = delivery.schedule_views(g.db, s["id"])
    chosen = {c["id"] for c in delivery.recipients(g.db, "schedule", s["id"])}
    return _render_form(tenant, values, chosen)


@bp.post("/schedules/<int:schedule_id>/delete")
@needs("emails.manage")
def delete_schedule(schedule_id: int):
    s = _schedule_or_404(schedule_id)
    if s["plan_id"]:
        return _on_plan(s)
    g.db.execute("DELETE FROM email_schedules WHERE id = ?", (s["id"],))
    audit(g.db, g.user["username"], "email_schedule_deleted", s["tenant_id"], s["kind"])
    flash("Scheduled email removed.", "success")
    return _back(s["tenant_id"])


def _on_plan(s):
    """A client's report plan email is changed on its plan. Changed here it went its own way until the plan
    was next saved; deleted here, the month waited for an email that was gone."""
    plan = month_end.get_plan(g.db, s["plan_id"])
    flash(
        f"This email comes from the report plan “{plan['name']}”. Change it on the plan, or take the client off"
        " the plan there, under To send, Report plans.",
        "error",
    )
    return _back(s["tenant_id"])


def _choose_who_it_covers(s):
    """An email whose client group was deleted covers nobody until somebody says who."""
    flash(delivery.GROUP_DELETED.format(group=s["group_deleted"]), "error")
    return redirect(url_for("email.edit_schedule", schedule_id=s["id"]))


def _not_back(last: str | None, fresh: str) -> str:
    """The period a resumed or re-timed schedule counts as done: the current one, unless a later one is done
    already (a month approved and sent early), which the timer would otherwise send again."""
    return last if delivery.period_done(last, fresh) else fresh


@bp.post("/schedules/<int:schedule_id>/toggle")
@needs("emails.manage")
def toggle_schedule(schedule_id: int):
    """Stop a scheduled email, or start it again. A client's report plan email too: it's stopped for that client alone,
    and saving the plan leaves it stopped (``month_end.apply_plan``). ``to`` says which, so a second press of a button
    on a page that's out of date doesn't undo the first."""
    s = _schedule_or_404(schedule_id)
    enabled = _start_or_stop(s)
    if enabled is None:
        return _back_to_list(s["tenant_id"])
    if enabled and s["group_deleted"]:
        return _choose_who_it_covers(s)
    # One transaction: the worker must never see the schedule resumed with the paused period still unsent.
    with transaction(g.db):
        if enabled:  # resuming never sends a period that was missed while paused
            tz = delivery.schedule_tz(s, app_config().timezone)
            period = delivery.initial_period(
                delivery.cadence(s), s["day_of_week"], s["day_of_month"], s["hour"], tz, datetime.now(UTC)
            )
            g.db.execute(
                "UPDATE email_schedules SET enabled = 1, stopped_by = NULL, stopped_at = NULL, last_period = ?,"
                " attempts = 0, retry_at = NULL WHERE id = ?",
                (_not_back(s["last_period"], period), s["id"]),
            )
        else:
            g.db.execute(
                "UPDATE email_schedules SET enabled = 0, stopped_by = ?, stopped_at = ? WHERE id = ?",
                (g.user["username"], utcnow(), s["id"]),
            )
        audit(
            g.db,
            g.user["username"],
            "email_schedule_resumed" if enabled else "email_schedule_paused",
            s["tenant_id"],
            s["kind"],
        )
    _say_stopped(enabled, s["tenant_id"])
    return _back_to_list(s["tenant_id"])


def _start_or_stop(row) -> int | None:
    """1 to start it, 0 to stop it, or None when it's already as the button asked."""
    want = {"start": 1, "stop": 0}.get(request.form.get("to", ""), 0 if row["enabled"] else 1)
    return None if want == row["enabled"] else want


def _say_stopped(started: int, tenant_id: int | None) -> None:
    whom = store.get_tenant(g.db, tenant_id)["name"] if tenant_id else "your team"
    if started:
        flash(f"Started again for {whom}. Anything missed while it was stopped isn't sent.", "success")
    else:
        flash(f"Stopped for {whom}. Nothing goes until somebody starts it again.", "success")


def _back_to_list(tenant_id: int | None):
    """To the list the button was on: every client's, as it was narrowed, or the client's own."""
    if request.form.get("from") == "overview" and can_open("email.overview"):
        show = request.form.get("show", "")
        return redirect(url_for("email.overview", show=show if show in sending.SHOWS and show else None))
    return _back(tenant_id)


@bp.post("/schedules/<int:schedule_id>/send")
@needs("emails.manage")
def send_now(schedule_id: int):
    s = _schedule_or_404(schedule_id)
    if s["on_approval"]:
        flash("This report goes out when its month-end review is approved.", "error")
        return redirect(
            url_for(
                "reporting.review", period=month_end.current_period(app_config().timezone), tenant_id=s["tenant_id"]
            )
        )
    if not delivery.recipients(g.db, "schedule", s["id"]):
        flash("Add someone to send it to first.", "error")
        return _back(s["tenant_id"])
    if s["group_deleted"]:
        return _choose_who_it_covers(s)
    if s["kind"] == "report" and (refused := delivery.not_sending_to(store.get_tenant(g.db, s["tenant_id"]))):
        flash(refused, "error")
        return _back(s["tenant_id"])
    if delivery.being_sent(g.db, s, app_config().timezone):
        flash(delivery.BEING_SENT, "error")
        return _back(s["tenant_id"])
    from_preview = request.form.get("from") == "preview"
    if s["tenant_id"] and not from_preview:  # a client's email is looked at first, and sent from there
        return redirect(url_for("email.preview_schedule", schedule_id=s["id"]))
    if s["tenant_id"] and request.form.get("to", _goes_to(s)) != _goes_to(s):
        flash("Who it goes to has changed since you opened this. Check it again before you send it.", "error")
        return redirect(url_for("email.preview_schedule", schedule_id=s["id"]))
    if s["kind"] == "report" and not s["only_new"]:
        if waits := delivery.held(g.db, s, store.get_tenant(g.db, s["tenant_id"]), app_config().timezone):
            flash(waits.text, "error")
            return _back(s["tenant_id"])
    error = delivery.send_schedule(current_app, g.db, app_vault(), s, trigger="manual", user=g.user["username"])
    if isinstance(error, new_lists.NothingSent):
        audit(g.db, g.user["username"], "email_nothing_new", s["tenant_id"], s["kind"])
        flash(error, "info")
        return (
            redirect(url_for("email.preview_schedule", schedule_id=s["id"])) if from_preview else _back(s["tenant_id"])
        )
    # The delivery history has the error; the activity log only says it failed.
    audit(g.db, g.user["username"], "email_send_failed" if error else "email_sent", s["tenant_id"], s["kind"])
    flash(_failed("Sending failed", error) if error else "Sent.", "error" if error else "success")
    if from_preview:
        return redirect(url_for("email.preview_schedule", schedule_id=s["id"]))
    return _back(s["tenant_id"])


# -- Preview ----------------------------------------------------------------------------


def _may_preview(s) -> bool:
    """An email of what's new shows its rows, so the preview is for people who can open those reports everywhere it
    covers. So is one of a view with a column from another report, whose filters and counts say something of it. The
    others show figures the page's own capabilities allow."""
    lent = any(v.others for v in delivery.schedule_views(g.db, s["id"]))
    needs = delivery.schedule_needs(g.db, s).clients
    return not (s["only_new"] or lent) or all(can(cap, tenant_id) for tenant_id, caps in needs.items() for cap in caps)


def _goes_to(s) -> str:
    """Who the schedule's email goes to now, for Send now to go only to the people its page showed."""
    to, bcc = delivery.split_recipients(delivery.who_gets(g.db, s)[0])
    return f"{', '.join(to)}; {', '.join(bcc)}"


def _build_preview(s):
    """The email as it would go now, or why nothing would (``new_lists.NothingSent``)."""
    contacts, _ = delivery.who_gets(g.db, s)
    if s["only_new"]:
        try:
            look = new_lists.take(g.db, app_vault(), s, contacts, datetime.now(UTC), app_config().timezone)
        except mailer.MailError as exc:
            return new_lists.NothingSent(exc)
        return new_lists.build(current_app, g.db, s, contacts, look, attach=False) if look.sends else look.nothing
    if s["kind"] == "report":
        tenant = tenant_or_404(s["tenant_id"])
        return delivery.build_report_email(current_app, g.db, s, tenant, contacts, attach=False)
    return delivery.digest_builder(s)(current_app, g.db, s, contacts, attach=False)


@bp.get("/schedules/<int:schedule_id>/preview")
@needs("emails.view", "reports.security", kind="staff")  # a report email opens with the security summary
def preview_schedule(schedule_id: int):
    s = _schedule_or_404(schedule_id)
    if not _may_preview(s):
        flash("Only someone who can open every report this email sends can preview it.", "error")
        return _back(s["tenant_id"])
    built = _build_preview(s)
    tenant = tenant_or_404(s["tenant_id"]) if s["tenant_id"] else None
    if isinstance(built, new_lists.NothingSent):
        return render_template("email_preview.html", tenant=tenant, s=_decorate(s), email=None, nothing=str(built))
    return render_template(
        "email_preview.html",
        tenant=tenant,
        s=_decorate(s),
        email=built.email,
        attachments=built.attachment_names,
        sender=mailer.sender_label(_settings()),
        body_url=url_for("email.preview_schedule_body", schedule_id=s["id"]),
        goes_to=_goes_to(s),
        not_shared=delivery.not_shared(g.db, tenant, s),
        **_before_sending(s, tenant),
    )


def _before_sending(s, tenant) -> dict:
    """What the preview says before a client's report goes: whether it has the MSP's name on it, that it's their first,
    with what's planned, and whether this person can open its files."""
    named = first_reports.named(g.db)
    if s["kind"] != "report" or s["only_new"]:
        return {"named": named}
    first = first_reports.is_first(g.db, tenant["id"])
    period = month_end.current_period(app_config().timezone)
    return {
        "named": named,
        "first": first,
        "first_plan": month_end.first_plan(g.db, tenant, period) if first else [],
        "months": [month_end.shift_period(period, i) for i in range(7)],
        "opens_files": can("export", tenant["id"]) and _sends_only_what_they_open(s),
    }


@bp.get("/schedules/<int:schedule_id>/preview/files/<int:n>")
@needs("emails.view", "reports.security", "export", kind="staff")
def preview_file(schedule_id: int, n: int):
    """One of the files a client's report email attaches, made as it would go now."""
    s = _schedule_or_404(schedule_id)
    if s["kind"] != "report" or s["only_new"]:
        abort(404)
    if not _sends_only_what_they_open(s):
        abort(403)
    made = delivery.client_file(current_app, g.db, s, tenant_or_404(s["tenant_id"]), n)
    if made is None:
        abort(404)
    name, kind, data = made
    audit(g.db, g.user["username"], "report_downloaded", s["tenant_id"], name)
    shown = "inline" if kind == "application/pdf" else "attachment"
    return Response(data, mimetype=kind, headers={"Content-Disposition": f'{shown}; filename="{name}"'})


def _email_body(html: str):
    g.csp_override = EMAIL_CSP
    return current_app.response_class(html, mimetype="text/html")


@bp.get("/schedules/<int:schedule_id>/preview/body")
@needs("emails.view", "reports.security", kind="staff")
def preview_schedule_body(schedule_id: int):
    s = _schedule_or_404(schedule_id)
    if not _may_preview(s):
        abort(403)
    built = _build_preview(s)
    return _email_body("" if isinstance(built, new_lists.NothingSent) else built.email.html_for_browser())


def _alert_example(a) -> dict[str, delivery.Built]:
    """Open findings at the alert's level, as an example of each email the alert goes out as, by who it's for
    (``delivery.AlertCopy.to``). An alert for every tenant uses the tenant with the most recent such finding."""
    levels = delivery.ALERT_LEVELS[a["min_severity"]]
    marks = ",".join("?" * len(levels))
    tenant_id = (
        a["tenant_id"]
        or (
            g.db.execute(
                f"SELECT tenant_id FROM findings WHERE resolved_at IS NULL AND severity IN ({marks})"
                " ORDER BY first_seen DESC LIMIT 1",
                levels,
            ).fetchone()
            or [None]
        )[0]
    )
    if tenant_id is None:
        return {}
    ids = [
        r[0]
        for r in g.db.execute(
            f"SELECT id FROM findings WHERE tenant_id = ? AND resolved_at IS NULL AND severity IN ({marks})"
            " ORDER BY first_seen DESC LIMIT 20",
            (tenant_id, *levels),
        )
    ]
    items = alerts.opened_items(g.db, tenant_id, ids, a["min_severity"])
    tenant = store.get_tenant(g.db, tenant_id)
    contacts, _ = delivery.who_gets_alert(g.db, a, tenant)
    copies = delivery.alert_copies(g.db, tenant, contacts, items)
    if items and not contacts:  # it goes to nobody as things are, and still shows what it would say
        copies = [delivery.AlertCopy([], items)]
    built = {}
    for copy in copies:
        few = copy.items[:5]
        # The team's own email is there for what the client isn't told, so one of those is always among the few.
        if copy.held_back and not any(i.title in copy.held_back for i in few):
            few[-1] = next(i for i in copy.items if i.title in copy.held_back)
        built[copy.to] = delivery.build_alert_email(
            current_app, g.db, a, tenant, dataclasses.replace(copy, items=few), preview=True
        )
    return built


def _alert_shown(built: dict) -> str | None:
    """Which of the alert's emails the preview shows: the one asked for (``?to=``), else the first."""
    asked = request.args.get("to", "")
    return asked if asked in built else next(iter(built), None)


@bp.get("/alerts/<int:alert_id>/preview")
@needs("emails.view", "reports.security", kind="staff")  # an alert lists findings
def preview_alert(alert_id: int):
    a = _alert_or_404(alert_id)
    built = _alert_example(a)
    shown = _alert_shown(built)
    alert = _decorate_alert(a)
    tenant = tenant_or_404(a["tenant_id"]) if a["tenant_id"] else None
    theirs, team = delivery.alert_sides(alert["recipients"])
    held_back = client_portal.checks_held_back(g.db, tenant["id"]) if tenant and theirs else ()
    return render_template(
        "email_preview.html",
        tenant=tenant,
        s=None,
        alert=alert,
        email=built[shown].email if built else None,
        copies=list(built),
        shown=shown,
        held_back=sorted(
            PROBLEM_NAMES[key]
            for key in held_back
            if key not in azure.CHECKS or azure.shown(g.db, tenant)  # nothing to tell anyone
        ),
        team_gets_it=bool(team),
        attachments=[],
        sender=mailer.sender_label(_settings()),
        body_url=url_for("email.preview_alert_body", alert_id=a["id"], to=shown or None),
    )


@bp.get("/alerts/<int:alert_id>/preview/body")
@needs("emails.view", "reports.security", kind="staff")
def preview_alert_body(alert_id: int):
    built = _alert_example(_alert_or_404(alert_id))
    if not built:
        abort(404)
    return _email_body(built[_alert_shown(built)].email.html_for_browser())


# -- Contacts --------------------------------------------------------------------------------


def _add_contact(tenant_id: int | None):
    name = request.form.get("name", "").strip()[:100]
    email = request.form.get("email", "").strip()
    if not mailer.valid_email(email):
        flash("Enter a valid email address.", "error")
        return
    if tenant_id is not None and _plan_sends_more(tenant_id):
        flash(PLAN_CONTACTS, "error")
        return
    contact_id = delivery.add_contact(g.db, tenant_id, name, email)
    if tenant_id is not None:
        month_end.contact_added(g.db, tenant_id, contact_id)
    audit(g.db, g.user["username"], "contact_added", tenant_id, email)
    flash(f"Added {name or email}.", "success")


@bp.post("/tenants/<int:tenant_id>/contacts")
@needs("emails.manage")
@confirm_first("add someone who gets this client's emails")
def add_tenant_contact(tenant_id: int):
    t = tenant_or_404(tenant_id)
    _add_contact(t["id"])
    return _back(t["id"])


@bp.post("/emails/team")
@needs("settings.manage")
@confirm_first("add someone who gets your team's emails")
def add_team_contact():
    _add_contact(None)
    return _back(None)


@bp.post("/contacts/<int:contact_id>/delete")
@needs("emails.manage")
def delete_contact(contact_id: int):
    c = g.db.execute("SELECT * FROM contacts WHERE id = ?", (contact_id,)).fetchone()
    if c is None:
        abort(404)
    if c["tenant_id"] is None:
        if not can("settings.manage"):
            abort(403)
    else:
        tenant_or_404(c["tenant_id"])
    if c["tenant_id"] is None and c["email"] in portal_alerts.recipients(g.db):
        warn_first(f"removed the team contact {c['email']}, who gets these alerts", leaving=[c["email"]])
    g.db.execute("DELETE FROM contacts WHERE id = ?", (c["id"],))
    audit(g.db, g.user["username"], "contact_removed", c["tenant_id"], c["email"])
    flash(f"Removed {c['name'] or c['email']} from every email.", "success")
    return _back(c["tenant_id"]) if request.form.get("from") != "overview" else _back(None)


# -- Alerts ----------------------------------------------------------------------------------


def _save_alert(tenant_id: int | None):
    severity = request.form.get("min_severity", "critical")
    if severity not in delivery.ALERT_LEVELS:
        abort(400)
    with transaction(g.db):
        ids, errors = _chosen_contacts(tenant_id)
        if not ids:
            errors.append("Choose at least one person to alert.")
        existing = g.db.execute(
            "SELECT * FROM email_alerts WHERE IFNULL(tenant_id, 0) = ?", (tenant_id or 0,)
        ).fetchone()
        on_it = {c["id"] for c in delivery.recipients(g.db, "alert", existing["id"])} if existing else set()
        if _alert_sends_more(tenant_id, [i for i in ids if i not in on_it]):
            errors.append(OWN_CHECK_CONTACTS)
        for e in errors:
            flash(e, "error")
        if errors:
            return _back(tenant_id)
        if existing:
            alert_id = existing["id"]
            g.db.execute(
                "UPDATE email_alerts SET min_severity = ?, enabled = 1, stopped_by = NULL, stopped_at = NULL"
                " WHERE id = ?",
                (severity, alert_id),
            )
        else:
            alert_id = g.db.execute(
                "INSERT INTO email_alerts (tenant_id, min_severity, created_by, created_at) VALUES (?, ?, ?, ?)",
                (tenant_id, severity, g.user["username"], utcnow()),
            ).lastrowid
        delivery.set_recipients(g.db, "alert", alert_id, ids)
        audit(
            g.db, g.user["username"], "email_alert_saved", tenant_id, f"{severity} to {plural(len(ids), 'recipient')}"
        )
    flash("Alerts are on. You'll get an email when a scan finds something new.", "success")
    return _back(tenant_id)


@bp.post("/tenants/<int:tenant_id>/alert")
@needs("emails.manage", "reports.security")  # an alert names the client's new findings
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def save_tenant_alert(tenant_id: int):
    return _save_alert(tenant_or_404(tenant_id)["id"])


@bp.post("/emails/alert")
@needs("settings.manage")
@confirm_first("add someone who gets these emails", when=_new_address_typed)
def save_global_alert():
    return _save_alert(None)


@bp.post("/alerts/<int:alert_id>/toggle")
@needs("emails.manage")
def toggle_alert(alert_id: int):
    """Stop an alert, keeping who gets it, or start it again."""
    a = _alert_or_404(alert_id)
    if a["tenant_id"] is not None:
        require("reports.security", tenant_id=a["tenant_id"])  # as saving one: it names the client's new findings
    enabled = _start_or_stop(a)
    if enabled is not None:
        by, at = (None, None) if enabled else (g.user["username"], utcnow())
        g.db.execute(
            "UPDATE email_alerts SET enabled = ?, stopped_by = ?, stopped_at = ? WHERE id = ?",
            (enabled, by, at, a["id"]),
        )
        audit(g.db, g.user["username"], f"email_alert_{'resumed' if enabled else 'paused'}", a["tenant_id"])
        _say_stopped(enabled, a["tenant_id"])
    return _back_to_list(a["tenant_id"])


@bp.post("/alerts/<int:alert_id>/delete")
@needs("emails.manage")
def delete_alert(alert_id: int):
    a = _alert_or_404(alert_id)
    g.db.execute("DELETE FROM email_alerts WHERE id = ?", (a["id"],))
    audit(g.db, g.user["username"], "email_alert_removed", a["tenant_id"])
    flash("Alerts are off.", "success")
    return _back(a["tenant_id"])


# -- History ---------------------------------------------------------------------------------


@bp.post("/deliveries/<int:delivery_id>/retry")
@needs("emails.manage")
def retry(delivery_id: int):
    d = g.db.execute("SELECT * FROM email_deliveries WHERE id = ?", (delivery_id,)).fetchone()
    if d is None:
        abort(404)
    if d["tenant_id"] is not None:
        tenant_or_404(d["tenant_id"])
    elif not can("settings.manage"):
        abort(404)
    if d["tenant_id"] is not None and (refused := delivery.not_sending_to(store.get_tenant(g.db, d["tenant_id"]))):
        flash(refused, "error")
        return _back(d["tenant_id"]) if request.form.get("from") != "overview" else _back(None)
    if d["schedule_id"] and d["kind"] == "report" and first_reports.is_first(g.db, d["tenant_id"]):
        return redirect(url_for("email.preview_schedule", schedule_id=d["schedule_id"]))  # seen before it goes
    error = delivery.retry_delivery(current_app, g.db, app_vault(), d, g.user["username"])
    audit(g.db, g.user["username"], "email_retried", d["tenant_id"], d["subject"])
    if isinstance(error, new_lists.NothingSent):
        flash(error, "info")
    else:
        flash(_failed("Sending failed again", error) if error else "Sent.", "error" if error else "success")
    return _back(d["tenant_id"]) if request.form.get("from") != "overview" else _back(None)


# -- Overview across tenants ----------------------------------------------------------------


@bp.get("/emails")
@needs("emails.view", kind="staff")
@group_aware
def overview():
    """Everything that gets sent, for every client: what waits for approval, what goes by itself, what your team gets
    and what somebody stopped (``sending.rows``)."""
    admin = can("settings.manage")
    tenants = {t["id"]: t for t in scoped_tenants()}
    ids = list(tenants)
    marks = ",".join("?" * len(ids)) or "NULL"
    rows = g.db.execute(f"SELECT * FROM email_schedules WHERE tenant_id IN ({marks}) ORDER BY id", ids).fetchall()
    schedules = [_decorate(s) for s in rows]
    digests = (
        [_decorate(s) for s in g.db.execute("SELECT * FROM email_schedules WHERE kind = 'digest' ORDER BY id")]
        if admin
        else []
    )
    coming_up = [s for s in digests if s["upcoming"]]
    view_emails = [s for s in digests if s["views"]]
    ledgers = [s for s in digests if s["ledger"]]
    whose = f"tenant_id IN ({marks})" + (" OR tenant_id IS NULL" if admin else "")
    deliveries = g.db.execute(f"SELECT * FROM email_deliveries WHERE {whose} ORDER BY id DESC LIMIT 30", ids).fetchall()
    since = _days_ago(30)
    stats = g.db.execute(
        f"SELECT SUM(status = 'sent') AS sent, "
        f" SUM(status = 'failed' AND IFNULL(error, '') NOT LIKE '{first_reports.HELD}%') AS failed"
        f" FROM email_deliveries WHERE ({whose}) AND created_at >= ?",
        (*ids, since),
    ).fetchone()
    every = schedules + digests
    failing = [s for s in every if s["last_status"] == "failed" and not s["held"]]
    waiting = [s for s in schedules if s["held"] and s["enabled"] and s["due_now"]]
    upcoming = sorted((s for s in every if s["next"] and s["recipients"]), key=lambda s: s["next"])
    global_alert = (
        _decorate_alert(g.db.execute("SELECT * FROM email_alerts WHERE tenant_id IS NULL").fetchone())
        if admin
        else None
    )
    alerts = [
        _decorate_alert(a)
        for a in g.db.execute(f"SELECT * FROM email_alerts WHERE tenant_id IN ({marks}) ORDER BY id", ids)
    ]
    # What goes to the team about every client isn't about the group that's chosen.
    for_team = [] if scope().group else digests
    if global_alert and not scope().group:
        alerts.append(global_alert)
    listed = sending.rows(tenants, schedules + for_team, alerts)
    show = request.args.get("show", "")
    show = show if show in sending.SHOWS else ""
    return render_template(
        "emails.html",
        rows=[r for r in listed if r.under(show)],
        show=show,
        shows=[(key, label, sum(r.under(key) for r in listed)) for key, label in sending.SHOWS.items()],
        period=month_end.current_period(app_config().timezone),
        schedules=schedules,
        digests=[s for s in digests if not s["upcoming"] and not s["views"] and not s["ledger"]],
        coming_up=coming_up,
        view_emails=view_emails,
        ledgers=ledgers,
        deliveries=deliveries,
        stale=_superseded(deliveries),
        tenants=tenants,
        failing=failing,
        waiting=waiting,
        last=_last_errors([s["id"] for s in failing]),
        upcoming=upcoming[0] if upcoming else None,
        sent=stats["sent"] or 0,
        failed=stats["failed"] or 0,
        team=delivery.team_contacts(g.db),
        global_alert=global_alert,
        admin=admin,
        mail_ready=mailer.is_configured(_settings()),
        coverage=month_end.coverage(g.db, tenants.values()),
        left_out=left_out.everything(g.db, tenants.values(), across=admin).to_look_at,
        keeps=admin and not g.public_demo,
    )


# -- Who's left out ---------------------------------------------------------------------------


def _left_out_or_404() -> left_out.Address:
    """The address a button on the list is about, with the emails the signed-in person sees it left out of."""
    admin = can("settings.manage")
    reason, email = request.form.get("reason", ""), request.form.get("email", "").casefold()
    for a in left_out.everything(g.db, visible_tenants(g.db, g.user), across=admin).addresses:
        if a.reason == reason and a.email.casefold() == email:
            return a
    abort(404)


def _answered(message: str):
    flash(message, "success")
    return redirect(url_for("email.overview"))


@bp.post("/emails/left-out/keep")
@needs("settings.manage", kind="staff")
@confirm_first("go on emailing somebody whose account can't open what's in the emails")
def keep_sending():
    a = _left_out_or_404()
    with transaction(g.db):
        for m in a.missed:
            mail_access.decide(g.db, m.left.contact["id"], a.reason, m.about, mail_access.KEEP, g.user["username"])
        every = "every email" if a.reason == mail_access.GONE else "; ".join(dict.fromkeys(_named(m) for m in a.missed))
        audit(g.db, g.user["username"], "email_address_kept", detail=f"{a.email} ({a.missed[0].left.why}): {every}")
    return _answered(f"{a.email} goes on getting {'its emails' if a.reason == mail_access.GONE else 'those emails'}.")


def _named(m: left_out.Missed) -> str:
    return f"{m.title} ({m.client})" if m.client else m.title


@bp.post("/emails/left-out/leave")
@needs("emails.manage", kind="staff")
def leave_out():
    """They're meant not to get those emails: take it off the list. Nothing changes about who gets what."""
    a = _left_out_or_404()
    with transaction(g.db):
        for m in a.missed:
            if m.tenant_id:
                require("emails.manage", tenant_id=m.tenant_id)
            mail_access.decide(g.db, m.left.contact["id"], a.reason, m.about, mail_access.LEAVE, g.user["username"])
        audit(g.db, g.user["username"], "email_address_left_out", detail=f"{a.email} ({a.missed[0].left.why})")
    return _answered(f"{a.email} stays left out, and is off this list.")


@bp.post("/emails/left-out/remove")
@needs("emails.manage", kind="staff")
def remove_left_out():
    """Remove the address from the contacts of the clients on the list, and the team's."""
    a = _left_out_or_404()
    contacts = {m.left.contact["id"]: m.left.contact for m in a.missed}.values()
    for c in contacts:
        if c["tenant_id"] is None:
            require("settings.manage")
        else:
            require("emails.manage", tenant_id=c["tenant_id"])
    if any(c["tenant_id"] is None and c["email"] in portal_alerts.recipients(g.db) for c in contacts):
        warn_first(f"removed the team contact {a.email}, who gets these alerts", leaving=[a.email])
    with transaction(g.db):
        for c in contacts:
            g.db.execute("DELETE FROM contacts WHERE id = ?", (c["id"],))
            audit(g.db, g.user["username"], "contact_removed", c["tenant_id"], c["email"])
    return _answered(f"Removed {a.name or a.email} from every email.")


# -- Settings ---------------------------------------------------------------------------------


# Saved with the mail settings, but nothing about how a message is sent.
NOT_SENDING = ("msp_name", "graph_scoped_at", "graph_scoped_by")


def _store(values: dict) -> None:
    for key, value in values.items():
        g.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def _sending_changes() -> bool:
    return request.form.get("action") != "test"


@bp.route("/admin/email", methods=["GET", "POST"])
@needs("settings.manage")
@confirm_first(
    "change how email is sent",
    when=_sending_changes,
    secrets={"graph_secret": "Client secret, again", "smtp_password": "Email password, again"},
)
def settings():
    vault = app_vault()
    current = _settings()
    if request.method == "POST":
        if request.form.get("action") == "test":
            to = mailer.parse_recipients(request.form.get("test_to", ""))
            if to is None:
                flash("Enter a valid address to send the test to.", "error")
                return redirect(url_for("email.settings"))
            transport = mailer.TRANSPORTS[mailer.transport(current)]
            look, inline = delivery.email_brand(g.db)
            html = delivery.render(
                current_app, "emails/test.html", subject="Office Sentry test email", transport=transport, **look
            )
            email = Email(
                to=to,
                subject="Office Sentry test email",
                html=html,
                inline=inline,
                text=f"Email from Office Sentry is working. Sent through {transport}.",
                urgent=True,  # so it can be put right during a lockdown
            )
            try:
                used = mailer.send(g.db, vault, email)
                error = None
                flash(f"Test email sent to {', '.join(to)}.", "success")
            except MailError as exc:
                used, error = None, str(exc)
                flash(f"Test failed: {exc}", "error")
            delivery.record(
                g.db,
                kind="test",
                email=email,
                subject=email.subject,
                error=error,
                transport=used,
                trigger="manual",
                user=g.user["username"],
            )
            return redirect(url_for("email.settings"))

        if request.form.get("action") == "mail_certificate":
            return _make_mail_certificate(vault, current)

        transport = request.form.get("mail_transport", "smtp")
        if transport not in mailer.TRANSPORTS:
            abort(400)
        values = {"mail_transport": transport, "msp_name": request.form.get("msp_name", "").strip()[:80]}
        if transport == "smtp":
            host = request.form.get("smtp_host", "").strip()
            port = request.form.get("smtp_port", type=int)
            security = request.form.get("smtp_security", "starttls")
            sender = request.form.get("smtp_from", "").strip()
            if security not in ("starttls", "ssl", "none") or port is None or not 1 <= port <= 65535:
                abort(400)
            if not host or not mailer.valid_email(sender.split("<")[-1].rstrip(">").strip()):
                flash("Enter the SMTP server and a valid From address.", "error")
                return redirect(url_for("email.settings"))
            values |= {
                "smtp_host": host,
                "smtp_port": str(port),
                "smtp_security": security,
                "smtp_user": request.form.get("smtp_user", "").strip(),
                "smtp_from": sender,
            }
            if security == "none" and values["smtp_user"] and not mailer.is_loopback(host):
                flash(
                    "With no encryption the password would be sent unencrypted, so Office Sentry won't sign in "
                    "that way. Choose STARTTLS or SSL/TLS, or leave the username empty for an internal relay "
                    "that doesn't need a sign-in.",
                    "error",
                )
                return redirect(url_for("email.settings"))
            password = request.form.get("smtp_password", "")
            # The stored password only goes to the server, port and security it was entered for.
            same_server = (current.get("smtp_host"), current.get("smtp_port"), current.get("smtp_security")) == (
                host,
                str(port),
                security,
            )
            if password:
                values["smtp_password_enc"] = vault.encrypt(password)
            elif current.get("smtp_password_enc") and not same_server:
                values["smtp_password_enc"] = ""
                flash("The server, port or security changed, so enter the password again.", "warning")
        else:
            tenant = request.form.get("graph_tenant", "").strip().lower()
            client_id = request.form.get("graph_client_id", "").strip().lower()
            sender = request.form.get("graph_sender", "").strip()
            secret = request.form.get("graph_secret", "")
            tenant_ok = mailer.GUID_RE.match(tenant) or mailer.valid_email(f"x@{tenant}")
            if not tenant_ok or not mailer.GUID_RE.match(client_id) or not mailer.valid_email(sender):
                flash(
                    "Enter your tenant ID (or domain), the mail app's client ID and the mailbox to send from.", "error"
                )
                return redirect(url_for("email.settings"))
            auth = request.form.get("graph_auth") or mailer.graph_auth(current)
            cloud = request.form.get("graph_cloud", clouds.DEFAULT)
            if auth not in mailer.GRAPH_AUTH or not clouds.valid(cloud):
                abort(400)
            same_app = (
                current.get("graph_tenant"),
                current.get("graph_client_id"),
                mailer.graph_cloud(current).key,
            ) == (tenant, client_id, cloud)
            values |= {
                "graph_tenant": tenant,
                "graph_client_id": client_id,
                "graph_sender": sender,
                "graph_auth": auth,
                "graph_cloud": cloud,
            }
            if auth == "secret":
                # A secret only ever goes to the app it was entered for.
                if secret:
                    values["graph_secret_enc"] = vault.encrypt(secret)
                elif not same_app:
                    values["graph_secret_enc"] = ""
                if not (secret or values.get("graph_secret_enc", current.get("graph_secret_enc"))):
                    flash("Saved, but add the client secret before email can be sent.", "warning")
                if current.get("graph_key_enc"):  # nor a certificate key
                    values |= {
                        "graph_cert_pem": "",
                        "graph_key_enc": "",
                        "graph_thumbprint": "",
                        "graph_cert_not_after": "",
                        "graph_cert_warned": "",
                    }
                    flash(
                        "The mail app's certificate was deleted from Office Sentry. Delete it from the mail app in "
                        "Entra too (Certificates & secrets → Certificates).",
                        "warning",
                    )
            else:
                if current.get("graph_secret_enc"):  # a secret nothing uses shouldn't be kept
                    values["graph_secret_enc"] = ""
                    flash(
                        "The client secret was deleted from Office Sentry. Delete it from the mail app in Entra "
                        "too (Certificates & secrets → Client secrets).",
                        "warning",
                    )
                if not current.get("graph_key_enc"):
                    flash("Saved. Next: make the mail app's certificate and upload it to the app.", "warning")
            # Limiting the app to one mailbox was confirmed for that app and that mailbox only.
            ticked, was_scoped = request.form.get("graph_scoped") == "1", mailer.scoped(current)
            if was_scoped and not (same_app and current.get("graph_sender") == sender):
                values |= {"graph_scoped_at": "", "graph_scoped_by": ""}
                flash(
                    "The mail app or mailbox changed, so limit the app to the new mailbox and tick that step again.",
                    "warning",
                )
            elif ticked and not was_scoped:
                values |= {"graph_scoped_at": utcnow(), "graph_scoped_by": g.user["username"]}
            elif not ticked:
                values |= {"graph_scoped_at": "", "graph_scoped_by": ""}
        if mailer.is_configured(current) and any(
            (current.get(k) or "") != v for k, v in values.items() if k not in NOT_SENDING
        ):
            warn_first("changed how Office Sentry's email is sent")
        with transaction(g.db):
            _store(values)
            audit(g.db, g.user["username"], "email_settings_updated", detail=transport)
        flash("Email settings saved. Send a test to check them.", "success")
        return redirect(url_for("email.settings"))
    from ..cert_lifecycle import mail_expiry

    return render_template(
        "email_settings.html",
        s=current,
        transport=mailer.transport(current),
        ready=mailer.is_configured(current),
        **_last_emails(),
        has_password=bool(current.get("smtp_password_enc")),
        has_secret=bool(current.get("graph_secret_enc")),
        base_url=app_config().base_url,
        auth=mailer.graph_auth(current) if current.get("graph_client_id") else "certificate",
        cloud=mailer.graph_cloud(current),
        scoped=mailer.scoped(current),
        certificate=mail_expiry(current | {"mail_transport": "graph", "graph_auth": "certificate"}),
    )


def _last_emails() -> dict:
    """The last email that went out, and the last that failed since, for the settings page."""
    newest = (
        "SELECT id, kind, created_at, error FROM email_deliveries WHERE status = ? AND id > ?"
        f" AND IFNULL(error, '') NOT LIKE '{first_reports.HELD}%' ORDER BY id DESC LIMIT 1"
    )
    sent = g.db.execute(newest, ("sent", 0)).fetchone()
    failed = g.db.execute(newest, ("failed", sent["id"] if sent else 0)).fetchone()
    kinds = {"report": "a report", "digest": "a digest", "alert": "an alert", "test": "a test"}
    return {"last_sent": sent, "last_failed": failed, "kinds": kinds}


def _make_mail_certificate(vault, current: dict):
    """A certificate for the mail app to sign in with. Only its public part is ever downloaded."""
    cert = generate_certificate("Office Sentry mail")
    replacing = bool(current.get("graph_thumbprint"))
    if replacing and mailer.is_configured(current):
        warn_first("replaced the mail app's certificate, so email fails until the new one is uploaded")
    with transaction(g.db):
        _store(
            {
                "graph_cert_pem": cert.cert_pem,
                "graph_key_enc": vault.encrypt(cert.key_pem),
                "graph_thumbprint": cert.thumbprint,
                "graph_cert_not_after": cert.not_after.strftime(ISO),
                "graph_cert_warned": "",
            }
        )
        audit(
            g.db,
            g.user["username"],
            "mail_certificate_created",
            detail=f"{cert.thumbprint}" + (f" replacing {current['graph_thumbprint']}" if replacing else ""),
        )
    flash(
        "Certificate made. Download the .cer and upload it to the mail app (Certificates & secrets → "
        "Certificates), then send a test."
        + (
            " Email fails until the new one is uploaded; delete the old one from the app afterwards."
            if replacing
            else ""
        ),
        "success",
    )
    return redirect(url_for("email.settings") + "#mail-certificate")


@bp.get("/admin/email/mail-certificate.cer")
@needs("settings.manage")
def mail_certificate():
    """The mail app's public certificate. Its private key never leaves the database."""
    pem = _settings().get("graph_cert_pem")
    if not pem:
        abort(404)
    return Response(
        cert_der(pem),
        mimetype="application/pkix-cert",
        headers={"Content-Disposition": "attachment; filename=office-sentry-mail.cer"},
    )
