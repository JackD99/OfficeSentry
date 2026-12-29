"""Report pages: per-tenant review (HTML/PDF/XLSX), cross-tenant overview, licence prices."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from functools import cache
from urllib.parse import urlencode

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

from .. import (
    ai_tools,
    client_settings,
    delivery,
    findings,
    first_reports,
    gate,
    item_states,
    jobs,
    laptops,
    licences,
    list_prices,
    month_end,
    price_list,
    refreshing,
    standards,
    store,
    usage,
)
from ..collectors import REGISTRY
from ..db import audit, transaction, utcnow
from ..licences import sku_name
from ..onboarding import decode
from ..reports import ai_tools as ai_report
from ..reports import (
    answers,
    branding,
    data_reports,
    defaults,
    designs,
    evidence_answers,
    export,
    findings_jobs,
    findings_report,
    library,
    registry,
    schemes,
    tables,
    unsure,
    views,
)
from ..reports.monthly_review import build, client_copy, seen_by
from ..reports.rows import ByKey
from ..severity import SEVERITY_RANK
from ..snapshot import TenantSnapshot
from ..text import plural
from . import (
    as_of,
    client_overrides,
    client_reports,
    expected_changes,
    finding_jobs,
    follow,
    graphs,
    lending,
    report_strip,
    row_details,
    row_extras,
    saved_views,
    shared_faults,
    story,
)
from . import evidence as evidence_pages
from . import finding as finding_pages
from .access import (
    by_report,
    can,
    can_open,
    hidden_reports,
    is_staff,
    login_required,
    needs,
    opens_on,
    portal_of,
    report_capability,
    require,
    tenant_or_404,
    visible_tenants,
)
from .client_overrides import set_margin
from .current import app_config
from .first_report import not_ready
from .groups import group_aware
from .held import held_here
from .printing import file_response, pdf_response
from .report_menu import arrange, entry_capability
from .reporting import left_out_checks, report_extras
from .saved_views import page_url
from .tenants import not_connected

bp = Blueprint("reports", __name__)

CURRENCIES = ("GBP", "USD", "EUR", "AUD", "CAD", "NZD")
EXAMPLES = ("SPB", "O365_BUSINESS_PREMIUM", "SPE_E3")  # licences most MSPs sell, for the prices page's example


def _filename(tenant, ext: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", tenant["name"].lower()).strip("-") or "tenant"
    return f"security-review-{slug}.{ext}"


SETTINGS_PAGES = (  # what the library's search finds besides reports and tenants (admins only)
    ("admin.connections", "App connection", "certificate consent entra app registration"),
    ("reports.prices", "Licence prices", "cost money currency sku"),
    ("email.settings", "Email delivery", "smtp mail send graph"),
    ("alerts.settings", "Alerts", "teams slack webhook notifications"),
    ("branding.settings", "Branding", "logo colours msp name report footer support contact favicon"),
    ("stationery.settings", "Report covers and wording", "cover letter signature legal disclaimer company number"),
    ("admin.users", "Users", "people access roles accounts sign-in"),
)


def exists(key: str, tenant_id: int | None = None) -> bool:
    """A detail report that's there for this tenant (without one: for some tenant)."""
    return key in data_reports.REPORTS and key not in hidden_reports(tenant_id)


def rows_there(key: str, tenant_id: int | None = None) -> bool:
    """``exists``, for rows only the report library reads as well (``registry.source``)."""
    if (made := registry.source_of(key)) is None:
        return exists(key, tenant_id)
    if made.shown is None:
        return True
    return bool(made.shown(g.db, store.get_tenant(g.db, tenant_id) if tenant_id is not None else None))


def rows_page(key: str, tenant_id: int, query: str = "") -> str:
    """Where a detail report's rows open, or the library's own: there, on the report in it that asks for them."""
    if registry.source_of(key) is None:
        return url_for("reports.data_report", tenant_id=tenant_id, key=key)
    from ..reports.specific import ENTRIES, RETIRED

    made = [e for e in ENTRIES.values() if e.report == key]
    entry = next((e.key for e in made if e.query == query), "")
    if not entry and query:  # a view kept of one that was folded into another since: its address goes there
        kept = {e.key for e in made}
        entry = next((k for k, r in RETIRED.items() if r.into in kept and r.query == query), "")
    return url_for("specific.report", tenant_id=tenant_id, key=entry or made[0].key)


def report_groups(tenant_id: int | None = None) -> list:
    """The detail report menu, with only the reports this person may open (on this tenant)."""
    opens = cache(lambda capability: can(capability, tenant_id))
    groups = []
    for group in data_reports.grouped(hidden_reports(tenant_id)):
        if reports := [r for r in group.reports if opens(report_capability(r[0]))]:
            groups.append(data_reports.ReportGroup(group.key, group.title, reports))
    return groups


def custom_reports(tenant_id: int | None = None) -> list[dict]:
    """The MSP's custom reports (``reports/designs.py``), for the report menus and the Reports page: each with
    where it opens for this client (without one, the first client the person opens reports on), the editor
    for someone who may edit it, and how many plans and schedules send it. Staff only, and only where the
    person opens the security review, which every block reads."""
    if not is_staff() or (tenant_id is not None and not can("reports.security", tenant_id)):
        return []
    rows = designs.list_designs(g.db)
    if not rows:
        return []
    if tenant_id is None:
        first = next((t for t in visible_tenants(g.db, g.user) if can("reports.security", t["id"])), None)
        tenant_id = first["id"] if first else None
    used, apart = designs.usage(g.db), designs.apart(rows)
    return [
        {
            "id": r["id"],
            "key": designs.key_of(r["id"]),
            "name": r["name"],
            "apart": apart.get(r["id"], ""),  # beside the name, when another one has the same
            "description": r["description"] or "",
            "href": url_for("designs.tenant_design", tenant_id=tenant_id, design_id=r["id"]) if tenant_id else "",
            "edit": url_for("designs.edit", design_id=r["id"], tenant=tenant_id)
            if can_open("designs.edit", design_id=r["id"])
            else "",
            "sent_by": used.get(r["id"], 0),
            "changed": r["updated_at"] or r["created_at"],
            "search": library.search_text(r["name"], "custom report design", r["description"] or ""),
        }
        for r in rows
    ]


def my_views(tenant_id: int | None = None) -> list[dict]:
    """The signed-in person's saved views (``web/saved_views.py``) that open here: on this client, each on its
    report with the view applied; without a client, on the Every row page of its report across clients (the
    Findings pages have none). Each with the report it belongs to."""
    titles = {k: v[0] for k, v in data_reports.REPORTS.items()} | findings_report.TITLES
    rows = g.db.execute(
        "SELECT * FROM saved_views WHERE user_id = ? ORDER BY name COLLATE NOCASE", (g.user["id"],)
    ).fetchall()
    hidden = hidden_reports(tenant_id)
    out = []
    for v in rows:
        key = v["report_key"]
        if (made := registry.source_of(key)) is not None:  # one an email of a library report sends
            titles[key] = made.title
        if key not in titles or key in hidden or (made and not rows_there(key, tenant_id)):
            continue
        if made and tenant_id is not None:
            page = rows_page(key, tenant_id, v["query"])
        elif tenant_id is not None:
            page = page_url(registry.listed_as(key, hidden), tenant_id)
        elif delivery.can_schedule_view(key, across=True):
            page = url_for("across.rows_index", key=key)
        else:
            continue
        if not can_open(page):
            continue
        out.append(
            {
                "id": v["id"],
                "key": key,
                "name": v["name"],
                "report": titles[key],
                "href": saved_views.href(page, v)
                + (saved_views.spot(key, v["query"]) if tenant_id is not None else ""),
                "words": views.in_words(views.View.parse(v["query"])),
                "search": library.search_text(v["name"], titles[key], "saved view"),
            }
        )
    return out


def family(key: str) -> list[tuple[str, str]]:
    """The report whose page shows ``key`` and the parts of it that the person may open, with what each is called."""
    hide = hidden_reports()
    keys = [k for k in registry.family(key) if k not in hide and can(report_capability(k))]
    return [(k, registry.DECLARED[k].heading or registry.DECLARED[k].title) for k in keys]


def _library_href(entry: library.Entry, tenant_id: int | None) -> str:
    if tenant_id is None:  # across every tenant
        if entry.kind == "changes":
            return url_for("across.changes")
        if entry.kind == "findings":
            return url_for("across.checks")
        return url_for("across.rollup", key=entry.key)
    return {
        "review": lambda: url_for("reports.tenant_report", tenant_id=tenant_id),
        "evidence": lambda: url_for("reports.evidence_pack", tenant_id=tenant_id),
        "changes": lambda: url_for("across.tenant_changes", tenant_id=tenant_id),
        "findings": lambda: url_for("reports.tenant_findings", tenant_id=tenant_id),
    }.get(entry.kind, lambda: url_for("reports.data_report", tenant_id=tenant_id, key=entry.key))()


@bp.get("/reports")
@login_required
@group_aware
def overview():
    """The report library: every report, searchable, for one tenant or across all of them."""
    staff = is_staff() and can("clients.compare")
    tenants = visible_tenants(g.db, g.user)
    choice = request.args.get("tenant", "")
    tenant = next((t for t in tenants if str(t["id"]) == choice), None)
    compares = staff and len(tenants) > 1  # one client has nothing to stand beside
    if tenant is None and not compares:
        tenant = tenants[0] if tenants else None  # clients always look at one of their tenants
    use = next((u for u in library.jobs() if u.key == request.args.get("use")), None)
    by_question = use is None and request.args.get("by") == "question"
    hidden = hidden_reports(tenant["id"] if tenant else None)
    areas = library.catalogue(hidden)
    for area in areas:
        area.entries = [e for e in area.entries if can(entry_capability(e), tenant["id"] if tenant else None)]
    # What each question and the page count is what this person can open, so the figures match the list.
    opens = [e for area in areas for e in area.entries]
    uses = [(u, sum(u.key in e.uses for e in opens)) for u in library.jobs()]
    if use:  # one list in the job's own order, which says where to start
        found = {e.key: e for e in opens if use.key in e.uses}
        in_order = [found[key] for key in use.reports if key in found]
        areas = [library.Area("job", "Reports" if use.key == library.NEW else "Start with the first", in_order)]
    for area in areas:
        for e in area.entries:
            e.href = _library_href(e, tenant["id"] if tenant else None) if tenants else ""
            e.across = _library_href(e, None) if compares and tenant else ""
    settings = [(url_for(ep), title, words) for ep, title, words in SETTINGS_PAGES] if can("settings.manage") else []
    # A question's own list keeps every report in its order, which says where to start.
    menu = arrange(tenant["id"], areas, hidden) if tenant and not use and not by_question else None
    if menu:
        areas = menu.areas
    return render_template(
        "library.html",
        menu=menu,
        areas=[a for a in areas if a.entries],
        tenants=tenants,
        tenant=tenant,
        staff=staff,
        compares=compares,
        use=use,
        questions=[(u, n) for u, n in uses if n and u.key != library.NEW],
        new=next(((u, n) for u, n in uses if n and u.key == library.NEW and is_staff()), None),
        by_question=by_question,
        hrefs={e.key: e.href for e in opens},
        total=len(opens),
        breakdown=library.breakdown(opens) if staff else "",
        settings=settings,
        custom=custom_reports(tenant["id"] if tenant else None) if tenants and not use else [],
        saved=my_views(tenant["id"] if tenant else None) if tenants and not use else [],
    )


@bp.get("/tenants/<int:tenant_id>/report")
@needs("reports.security")
def tenant_report(tenant_id: int):
    t = tenant_or_404(tenant_id)
    extras = report_extras(t, page=True)
    report = build(g.db, t)
    held_back = month_end.checks_left_out(extras["month_end"]["held_back"]) if is_staff() else ()
    return render_template(
        "reports/monthly_review.html",
        report=seen_by(client_copy(report, extras["month_end"]), opens_on(t["id"])),
        held_back=[r.problem for r in report.failing if r.key in held_back],
        waits=first_reports.held(g.db, t),
        staff=is_staff(),
        pdf=False,
        css_href=url_for("static", filename="report.css"),
        **extras,
    )


def _client_copy(tenant, extras: dict):
    """The monthly review as the client gets it this month: less what the month-end reviewer left out."""
    return seen_by(client_copy(build(g.db, tenant), extras["month_end"]), opens_on(tenant["id"]))


@bp.get("/tenants/<int:tenant_id>/report.pdf")
@needs("reports.security", "export")
def tenant_report_pdf(tenant_id: int):
    """The monthly review PDF, in the style asked for (``pdf_choices.py``)."""
    t = tenant_or_404(tenant_id)
    if (wait := not_ready(t)) is not None:
        return wait
    extras = report_extras(t, page=False)
    resp = pdf_response(
        "reports/monthly_review.html", _filename(t, "pdf")[:-4], report=_client_copy(t, extras), **extras
    )
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "pdf summary" if g.pdf_style == "summary" else "pdf")
    return resp


@bp.get("/tenants/<int:tenant_id>/report.xlsx")
@needs("reports.security", "export")
def tenant_report_xlsx(tenant_id: int):
    t = tenant_or_404(tenant_id)
    if (wait := not_ready(t)) is not None:
        return wait
    audit(g.db, g.user["username"], "report_downloaded", t["id"], "xlsx")
    return file_response(
        export.to_xlsx(_client_copy(t, report_extras(t, page=False)), brand=branding.load(g.db)),
        _filename(t, "xlsx")[:-5],
        "xlsx",
    )


def _scheme_for(set_key: str | None) -> str:
    """The scheme whose page carries question set ``set_key`` (old ``?set=`` links), the insurance one otherwise."""
    for scheme in schemes.SCHEMES.values():
        if scheme.questions == set_key:
            return scheme.key
    return "insurance"


def _show() -> str | None:
    return request.values.get("show") if request.values.get("show") in ("input", "attention") else None


@bp.get("/tenants/<int:tenant_id>/evidence")
@needs("reports.security")
def evidence_pack(tenant_id: int):
    """The client's Evidence page: every scheme with its verdict (``web/evidence.py`` has each scheme's page).
    ``set=`` (the old question-set and controls pages) goes to the scheme that carries that form."""
    t = tenant_or_404(tenant_id)
    if request.args.get("set"):
        return redirect(
            url_for("evidence.scheme_page", tenant_id=t["id"], scheme=_scheme_for(request.args["set"]), show=_show())
        )
    results = schemes.assess_all(g.db, t, held_back=evidence_pages.held_back(t))
    if not is_staff():  # a client account sees the schemes its client's portal shows
        results = [r for r in results if portal_of(t["id"]).shows_scheme(r.scheme.key)]
    by_key = {r.scheme.key: r for r in results}
    return render_template(
        "evidence_index.html",
        tenant=t,
        groups=[
            (title, [by_key[s.key] for s in found if s.key in by_key])
            for title, found in schemes.grouped()
            if any(s.key in by_key for s in found)
        ],
        oldest_data=results[0].oldest_data if results else None,
        V=schemes,
    )


@bp.post("/tenants/<int:tenant_id>/evidence/answers/<key>")
@needs("findings.manage")
def evidence_answer(tenant_id: int, key: str):
    """The technical lead's answer to one questionnaire topic, in place of the suggested one (or back to it).

    One answer per topic and tenant, so it fills every scheme and question set that asks it."""
    t = tenant_or_404(tenant_id)
    if key not in evidence_answers.KEYS:
        abort(404)
    scheme = request.form.get("scheme")
    if scheme not in schemes.SCHEMES:
        scheme = _scheme_for(request.form.get("set"))
    anchor = request.form.get("anchor") or ""  # back to the control or form answer that was edited
    if not re.fullmatch(r"[a-z0-9_-]+", anchor):
        anchor = f"answer-{key}"
    back = url_for("evidence.scheme_page", tenant_id=t["id"], scheme=scheme, show=_show()) + f"#{anchor}"
    if request.form.get("from") == "answers":  # the client's page with every question
        back = url_for("standard_answers.client", tenant_id=t["id"], _anchor=f"answer-{key}")
    # Which saved answer the page showed: one saved since by somebody else is never replaced unseen.
    seen, action = request.form.get("seen"), request.form.get("action")
    try:
        if action == "confirm":
            evidence_answers.confirm_override(g.db, t["id"], key, g.user["username"], seen or "")
            flash("Confirmed. It still says who wrote it and when.", "success")
            return redirect(back)
        if action == "clear":
            if evidence_answers.clear_override(g.db, t["id"], key, g.user["username"], seen):
                a = schemes.context(g.db, t).answers[key]
                flash(f"Back to {'your standard' if a.override else 'the suggested'} answer.", "success")
            return redirect(back)
        return _save_answer(t, key, seen, back)
    except evidence_answers.Changed:
        flash("Somebody saved a different answer while you had this open, so nothing was changed. This is it.", "error")
        return redirect(back)


def _save_answer(t, key: str, seen: str | None, back: str):
    answer = request.form.get("answer", "")
    if answer not in evidence_answers.ANSWERS:
        abort(400)
    suggested = schemes.context(g.db, t).answers[key].suggested
    evidence_answers.set_override(
        g.db, t["id"], key, answer, request.form.get("note", ""), suggested, g.user["username"], seen
    )
    flash(
        "Answer saved for this client. Every scheme and question set that asks it, and the downloads, now use it.",
        "success",
    )
    return redirect(back)


@bp.get("/tenants/<int:tenant_id>/evidence.<ext>")
@needs("reports.security", "export")
def evidence_download(tenant_id: int, ext: str):
    """The old download links: a question set's file is its scheme's file now, the controls pack the insurance one."""
    t = tenant_or_404(tenant_id)
    endpoint = {"pdf": "scheme_pdf", "xlsx": "scheme_xlsx", "txt": "scheme_text", "csv": "scheme_csv"}.get(ext)
    if endpoint is None:
        abort(404)
    return redirect(url_for(f"evidence.{endpoint}", tenant_id=t["id"], scheme=_scheme_for(request.args.get("set"))))


@bp.get("/tenants/<int:tenant_id>/data")
@needs()
def data_index(tenant_id: int):
    """The Reports tab: without ``?key=`` the client's report catalogue (every report the person opens there,
    with a search box), with one (the picker on phones, links from elsewhere) that report. A key can also name
    a summary, a custom report (``design:<id>``), one of the person's saved views (``view:<id>``) or a report of the
    library (``library:<key>``), as the picker lists them; one that isn't there, or isn't theirs to open,
    shows the catalogue."""
    t = tenant_or_404(tenant_id)
    key = request.args.get("key", "")
    if key == "review":
        return redirect(url_for("reports.tenant_report", tenant_id=t["id"]))
    if key == "evidence":
        return redirect(url_for("reports.evidence_pack", tenant_id=t["id"]))
    if key == "designs":
        return redirect(url_for("designs.tenant_designs", tenant_id=t["id"]))
    if (design_id := designs.id_of(key)) is not None:
        if any(c["id"] == design_id for c in custom_reports(t["id"])):
            return redirect(url_for("designs.tenant_design", tenant_id=t["id"], design_id=design_id))
        abort(404)
    if key.startswith("view:"):
        view = next((v for v in my_views(t["id"]) if f"view:{v['id']}" == key), None)
        if view is None:
            abort(404)
        return redirect(view["href"])
    if key.startswith("library:"):  # recent.SPECIFIC
        return redirect(url_for("specific.report", tenant_id=t["id"], key=key.removeprefix("library:")))
    if not report_groups(t["id"]):
        abort(403)
    if key and exists(key, t["id"]) and can(report_capability(key), t["id"]):
        # A past day (?on=) stays when switching reports; the report checks it.
        return redirect(
            url_for(
                "reports.data_report",
                tenant_id=t["id"],
                key=key,
                on=request.args.get("on", "")[:10] or None,
                was=request.args.get("was", "")[:2000] or None,
            )
        )
    page = client_reports.of(t)
    library_href = url_for("specific.index", tenant=t["id"]) if is_staff() else ""
    return render_template("report_index.html", tenant=t, page=page, library=library_href)


@bp.get("/tenants/<int:tenant_id>/data/<key>")
@needs(also=by_report)
def data_report(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    main = registry.listed_as(key, hidden_reports(t["id"]))
    if main != key:  # it's shown on that report's page now, and an old link or saved view keeps its filters there
        # A link with filters has its table after the #, which a browser keeps unless this names a place.
        spot = None if defaults.names_a_view(request.args) else f"part-{key}"
        query = f"?{request.query_string.decode()}" if request.args else ""
        page = url_for("reports.data_report", tenant_id=t["id"], key=main) + query
        return redirect(f"{page}#{spot}" if spot else page)
    groups = report_groups(t["id"])
    active = next(gr for gr in groups if any(k == key for k, _, _ in gr.reports))
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    report = _built(t, key, day, parts=True)
    parts = [part.key for part in report.joined]
    chosen = defaults.chosen(g.db, key, follow.view_args(t), parts)
    view = chosen.view
    strip = None
    if following := follow.asked(t):  # one person, device, group or site: its rows alone, and nothing about the rest
        report = follow.only(t, report, following, day)
        strip = follow.strip(t, report, following)
    carried = _carried(t, key, report, view)
    if carried and carried.kept and not defaults.names_a_view(request.args):
        return redirect(f"{request.path}?{urlencode([*_day_pairs(day), *carried.kept.params(), ('was', carried.was)])}")
    saved = saved_views.mine(g.db, g.user["id"], key, parts)
    on_view = saved_views.opened(saved, view, request.args)
    # A past day, and who is being followed, stay in every link the tables make (filters, sorting, the rows behind a
    # figure).
    stays = {**day.query, **(strip.query if strip else {})}
    base = request.path + (f"?{urlencode(stays)}" if stays else "")
    # With a team default, the tables' own links say "not the default", so taking the last filter off shows
    # every row; downloads name the view shown, or that it's every row.
    off = f"{defaults.OFF}=off" if chosen.default else ""
    path = saved_views.within(base + (("&" if "?" in base else "?") + off if off else ""), on_view)
    graph = graphs.shown(t, report, view, path, day, off)
    path = graph.path
    # After the graph, which compares the report with itself on other days, and after the rows someone follows.
    report = lending.added(t, report, view, day.as_of)
    shown = views.table_views(report, view, path)
    if not report.unavailable:
        lending.offer(t, key, shown, view, path, day.as_of)
    row = row_details.opened(report, shown, view, path, day.label if day.on else "")
    if row["row_asked"]:
        row["row_change"] = expected_changes.shown(t, key, row["row"], bool(day.on))
        row["tenant"] = t
    if row["row_asked"] and row["row"] and not day.on:
        row["row"].elsewhere = follow.elsewhere(t, report, row["row"])
    if row["row_asked"]:
        story.tell(t, row["row"], day.as_of)
        row_extras.add(report, row["row"], day)
    if alone := row_details.fragment(row):
        return alone
    links = views.headline_links(report, path)
    return render_template(
        "data_report.html",
        **(row | {"tenant": t}),
        expects=expected_changes.ways_in(shown, key, t["id"], bool(day.on)),
        report=report,
        groups=groups,
        group=active,
        tables=shown,
        view_query=view.query(),
        download_query=view.query() or off,
        team_default=chosen,
        links=links,
        strip_of=report_strip.build(report, shown, links, view),
        answer=views.answer_links(report, path),
        graph=graph,
        saved=saved,
        on_view=on_view,
        carried=carried,
        day=day,
        base=base,
        strip=strip,
        held=held_here(t, request.path) if not (day.on or strip) else [],
        stays=stays,
        price_note=_price_note(t, key),
        ai_choices=_ai_choices(t, report) if key == ai_report.KEY and not day.on else {},
        refresh=None if day.on else _refresh(t, key),
        shared=None if day.on else shared_faults.at_client(t, _collectors(key, t["id"])),
        shared_links=shared_faults.links(),
    )


def _allows_ai(tenant_id: int) -> bool:
    """Whether the signed-in person says which AI tools are allowed for a client: like accepting a risk, and only for
    whoever opens the report that lists them."""
    return is_staff() and can("findings.manage", tenant_id) and opens_on(tenant_id)(ai_report.KEY)


def _ai_choices(tenant, report) -> dict[str, tuple[str, ai_tools.Allowed | None]]:
    """What the signed-in person can say of each AI tool in the report ("allow" or "undo"), and who allowed it. Empty
    for whoever can't: a client's own people aren't told who did."""
    if not _allows_ai(tenant["id"]):
        return {}
    table = next((s for s in report.sections if s.title == ai_report.TOOLS), None)
    said = ai_tools.allowed(g.db, tenant["id"])
    out = {}
    for name, row in zip(table.keys, table.rows, strict=True) if table else ():
        if decided := row[table.columns.index("Decision")]:
            out[name] = ("undo" if decided == ai_report.ALLOWED else "allow", said.get(name))
    return out


@bp.post("/tenants/<int:tenant_id>/ai-tools")
@needs("findings.manage", "reports.devices", kind="staff")
def allow_ai_tool(tenant_id: int):
    """Mark an AI tool as allowed for a client, with what it can reach now, or take that back. Only a note here:
    nothing changes at Microsoft."""
    t = tenant_or_404(tenant_id)
    if not _allows_ai(t["id"]):
        abort(403)
    name, op = request.form.get("tool", ""), request.form.get("op", "")
    who = g.user["username"]
    if op == "undo":
        with transaction(g.db):
            if not ai_tools.undo(g.db, t["id"], name):
                abort(404)
            audit(g.db, who, "ai_tool_not_allowed", t["id"], name)
        flash(f"{name} is no longer marked as allowed for {t['name']}.", "success")
    elif op == "allow":
        tool = next((x for x in ai_tools.tools(TenantSnapshot(g.db, t)) if x.name == name), None)
        if tool is None:
            abort(404)
        covers = "; ".join(sorted(tool.covers))
        with transaction(g.db):
            ai_tools.allow(g.db, t["id"], tool, who)
            audit(g.db, who, "ai_tool_allowed", t["id"], f"{tool.name}: {covers or 'reaches no data'}")
        what = f" It can reach: {covers}." if covers else ""  # as it is now, which can be newer than the page was
        flash(f"{tool.name} is marked as allowed for {t['name']}.{what} It's flagged again if that grows.", "success")
    else:
        abort(400)
    query = f"?{request.query_string.decode()}" if request.query_string else ""
    page = url_for("reports.data_report", tenant_id=t["id"], key=ai_report.KEY)
    return redirect(f"{page}{query}#t-{views.slug(ai_report.TOOLS)}")


@bp.get("/tenants/<int:tenant_id>/data/<key>/columns/<table>")
@needs(kind="staff", also=by_report)
def add_column(tenant_id: int, key: str, table: str):
    """Choose a column from another report to add to one of this one's tables. The address is the report page's own,
    so the page it goes back to is the one it came from with a column more."""
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    report = _built(t, key, day, parts=True)
    if following := follow.asked(t):
        report = follow.only(t, report, following, day)
    view = views.View.parse(request.args)
    back = url_for("reports.data_report", tenant_id=t["id"], key=key) + lending.rest_of_address()
    if report.unavailable or table not in (slugs := views.table_slugs(report)):  # nothing to add one to now
        return redirect(views.link(back, view))
    section = report.sections[slugs.index(table)]
    return render_template(
        "add_column.html",
        tenant=t,
        report=report,
        section=section,
        day=day,
        offered=lending.lender(t, day.as_of).offers(report, table, view),
        full=sum(map(len, view.borrowed.values())) >= views.MOST_BORROWED,
        most=views.MOST_BORROWED,
        back=views.link(back, view, views.anchor(table)),
        add=lambda o: views.link(back, view.with_borrowed(table, o.report, o.column), views.anchor(table)),
    )


def _collectors(key: str, tenant_id: int) -> list[str]:
    """The data sources a report's page reads: its own, and those of the parts on it this person opens."""
    shown = opens_on(tenant_id)
    return [c for k in (key, *(p for p in registry.parts_of(key) if shown(p))) for c in data_reports.REPORTS[k][2]]


def _refresh(t, key: str) -> refreshing.Offer | None:
    """What Refresh now can do on this report; None where this person, or this client, can't collect data."""
    if not can("collect", t["id"]) or not_connected(t) or not gate.collecting(app_config().data_dir):
        return None
    return refreshing.offer(g.db, t, _collectors(key, t["id"]), datetime.now(UTC))


@bp.post("/tenants/<int:tenant_id>/data/<key>/refresh")
@needs("collect", also=by_report)
def refresh_report(tenant_id: int, key: str):
    """Refresh now: read the report's own data sources again, those that weren't just read."""
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    query = f"?{request.query_string.decode()}" if request.query_string else ""
    back = redirect(url_for("reports.data_report", tenant_id=t["id"], key=key) + query)
    if reason := not_connected(t):
        flash(reason, "error")
        return back
    if not gate.collecting(app_config().data_dir):
        flash("Collection is stopped on this server, so nothing was read again.", "error")
        return back
    asked = refreshing.ask(g.db, t, _collectors(key, t["id"]), g.user["username"], datetime.now(UTC))
    if asked.due:
        audit(g.db, g.user["username"], "collect_requested", t["id"], ",".join(asked.due))
    if asked.due and asked.waiting:
        titles = ", ".join(REGISTRY[c].title for c, _ in asked.waiting)
        flash(f"Reading what can be read again now. Read too recently to be read again yet: {titles}.", "success")
    elif not asked.due and not asked.reading:
        flash("This report was read a moment ago, so it wasn't read again.", "info")
    return back


@bp.get("/tenants/<int:tenant_id>/data/<key>/refresh")
@needs("collect", also=by_report)
def refresh_progress(tenant_id: int, key: str):
    """Whether what Refresh now asked for has been read, for the page that waits for it (``data-until-done``)."""
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    found = _refresh(t, key)
    return {"done": found is None or not found.reading}


@dataclass(frozen=True)
class Carried:
    """The filters of the report someone came from with Change report (``?was=<key>?<its view>``): what this report
    could use too, and what stayed behind, with the way back to it."""

    was: str
    title: str
    href: str
    kept: views.View
    dropped: list[str]


def _day_pairs(day) -> list[tuple[str, str]]:
    return [("on", day.on.isoformat())] if day.on else []


def _carried(t, key: str, report, view) -> Carried | None:
    was = request.args.get("was", "")[:2000]
    old_key, _, query = was.partition("?")
    if not query or old_key == key or not exists(old_key, t["id"]) or not can(report_capability(old_key), t["id"]):
        return None
    old = views.View.parse(query)
    kept, dropped = views.carry(old, report)
    words = views.filter_words(dropped)
    if not kept and not words:
        return None
    on = request.args.get("on", "")[:10] or None
    page = url_for("reports.data_report", tenant_id=t["id"], key=old_key, on=on)
    href = f"{page}{'&' if '?' in page else '?'}{old.query()}"
    return Carried(was, data_reports.REPORTS[old_key][0], href, kept, words)


def _price_note(t, key: str) -> str:
    """Where a report's licence prices came from, for the team: never a client, nor any download."""
    if key not in licences.PRICED_REPORTS or not is_staff():
        return ""
    skus = TenantSnapshot(g.db, t).objects("tenant_profile", "subscribed_sku") or []
    parts = [s.get("skuPartNumber") for s in skus if isinstance(s.get("skuPartNumber"), str)]
    return licences.price_book(g.db, t).note(parts)


def _built(t, key: str, day, parts: bool, drawn: bool = True) -> data_reports.DataReport:
    """The report as the person reading opens it, with its answer for the team. A client's own people don't get one.
    ``drawn`` is for a page or a PDF, which can show a policy's last 12 months as a strip."""
    opens = opens_on(t["id"])
    if is_staff():
        report = answers.build(g.db, t, key, as_of=day.as_of, opens=opens, parts=parts)
        return story.strips(t, report, day.as_of, drawn)
    build = data_reports.build_joined if parts else data_reports.build
    return build(g.db, t, key, as_of=day.as_of, opens=opens)


def _viewed(t, report, day):
    """The report with the view the page shows applied (the link's own, else the team default), for a download
    that matches the page."""
    view = defaults.chosen(g.db, report.key, follow.view_args(t), [p.key for p in report.joined]).view
    return views.apply(lending.added(t, report, view, day.as_of), view)


PARTS = "parts"  # ?parts=all: with the reports shown on this one's page, as the page's own download buttons ask


def _to_download(t, key: str, day, ext: str) -> tuple[data_reports.DataReport, str]:
    """The report as a file has it, and what the activity log says of it once the file is made. An address that doesn't
    ask for its parts gives the file it always gave, and the activity log names those that are in it."""
    report = _built(t, key, day, parts=request.args.get(PARTS) == "all", drawn=ext == "pdf")
    inside = ", ".join(p.key for p in report.joined)
    shown = _viewed(t, follow.download(t, report, day), day)
    return shown, f"{key}.{ext}" + (f" with {inside}" if inside else "") + lending.in_a_file(shown)


@bp.get("/tenants/<int:tenant_id>/data/<key>.pdf")
@needs("export", also=by_report)
def data_report_pdf(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    name = tables.filename(key, t["name"], on=day.on)
    report, detail = _to_download(t, key, day, "pdf")
    resp = pdf_response("reports/detail.html", name, report=report, graph=graphs.for_file(t, report, day), day=day)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], detail)
    return resp


@bp.get("/tenants/<int:tenant_id>/data/<key>.xlsx")
@needs("export", also=by_report)
def data_report_xlsx(tenant_id: int, key: str):
    t = tenant_or_404(tenant_id)
    if not exists(key, t["id"]):
        abort(404)
    require(*by_report(key), tenant_id=t["id"])
    day = as_of.day(g.db, t["id"], request.args.get("on"))
    name = tables.filename(key, t["name"], on=day.on)
    report, detail = _to_download(t, key, day, "xlsx")
    resp = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), name, "xlsx")
    audit(g.db, g.user["username"], "report_downloaded", t["id"], detail)
    return resp


def _known_skus() -> list[tuple[str, str]]:
    """Every paid SKU part number seen in any tenant's latest licence snapshot, plus right-sizing's targets."""
    runs = g.db.execute(
        "SELECT MAX(id) AS id FROM runs WHERE collector = 'tenant_profile'"
        " AND status IN ('succeeded', 'partial') GROUP BY tenant_id"
    ).fetchall()
    parts = {s.get("skuPartNumber") for r in runs for s in store.run_objects(g.db, r["id"], "subscribed_sku")}
    parts = {p for p in parts if p and isinstance(p, str)}
    parts |= {r["sku_part_number"] for r in g.db.execute("SELECT sku_part_number FROM sku_prices")}
    if parts:  # the cheaper plans right-sizing suggests, so its savings can be priced
        parts |= usage.targets(parts)
    return sorted(((p, sku_name(p)) for p in parts), key=lambda x: x[1].lower())


def _set(key: str, value: str | None) -> None:
    if value is None:
        g.db.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        g.db.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def _save_margins(clients) -> None:
    """The MSP's margin and each client's own (blank follows the MSP's), from the prices form."""
    raw = request.form.get("margin", "").strip()
    margin = licences.parse_margin(raw) if raw else 0.0
    if margin is None:
        flash(
            f"Ignored the margin: enter a percentage from {licences.MARGIN_MIN:g} to {licences.MARGIN_MAX:g}.", "error"
        )
    elif margin != licences.msp_margin(g.db):
        _set(licences.MARGIN_KEY, f"{margin:g}" if margin else None)
        audit(g.db, g.user["username"], "price_margin_changed", detail=f"{margin:g}%")
    new_client = request.form.get("new_client", "")
    for t in clients:
        raw = request.form.get(f"margin:{t['id']}")
        if str(t["id"]) == new_client and request.form.get("new_margin", "").strip():
            raw = request.form["new_margin"]
        if raw is None:
            continue  # not on the form
        own = licences.parse_margin(raw) if raw.strip() else None
        if raw.strip() and own is None:
            flash(f"Ignored the margin for {t['name']}: enter a percentage, or leave it blank.", "error")
            continue
        set_margin(t, own)


@bp.route("/admin/prices", methods=["GET", "POST"])
@needs("settings.manage")
def prices():
    clients = visible_tenants(g.db, g.user)
    if request.method == "POST":
        currency = request.form.get("currency", "GBP")
        if currency not in CURRENCIES:
            abort(400)
        with transaction(g.db):
            _set("currency", currency)
            _set(licences.LIST_KEY, None if request.form.get("use_list") else "off")
            _save_margins(clients)
            for part, _ in _known_skus():
                raw = request.form.get(f"price:{part}", "").strip()
                if raw == "":
                    g.db.execute("DELETE FROM sku_prices WHERE sku_part_number = ?", (part,))
                    continue
                try:
                    price = round(float(raw), 2)
                except ValueError:
                    price = -1
                if price < 0 or price > 10000:
                    flash(f"Ignored invalid price for {sku_name(part)}.", "error")
                    continue
                g.db.execute(
                    "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, ?)"
                    " ON CONFLICT(sku_part_number) DO UPDATE SET monthly_price = excluded.monthly_price,"
                    " updated_at = excluded.updated_at",
                    (part, price, utcnow()),
                )
            audit(g.db, g.user["username"], "prices_updated")
        flash("Prices saved.", "success")
        return redirect(url_for("reports.prices"))
    book = licences.price_book(g.db)
    skus = _known_skus()
    rows = [
        {
            "part": part,
            "name": name,
            "listed": list_prices.price(part, book.currency),
            "yours": book.entered.get(part),
            "used": book.get(part),
        }
        for part, name in skus
    ]
    return render_template(
        "prices.html",
        rows=rows,
        book=book,
        currency=book.currency,
        currencies=CURRENCIES,
        list_currency=list_prices.CURRENCY,
        list_as_of=list_prices.AS_OF.isoformat(),
        list_source=list_prices.SOURCE,
        own=[t for t in clients if licences.own_margin(t) is not None],
        others=[t for t in clients if licences.own_margin(t) is None],
        margin_of=licences.own_margin,
        group_margins=client_overrides.differing_groups(client_overrides.MARGIN),
        laptop_price=laptops.price(g.db),
        laptop_years=laptops.replace_years(g.db),
        differing=client_overrides.differing(*client_settings.LAPTOP_KEYS),
        laptop_ages=range(laptops.YEARS_MIN, laptops.YEARS_MAX + 1),
        example=min((r for r in rows if r["used"]), key=lambda r: (r["part"] not in EXAMPLES, r["name"]), default=None),
    )


@bp.post("/admin/prices/laptops")
@needs("settings.manage")
def laptop_price():
    """What a new laptop costs and how long one lasts, for the laptop replacement plan. A blank price removes it."""
    raw, years = request.form.get("price", "").strip(), laptops.parse_years(request.form.get("years"))
    price = laptops.parse_price(raw)
    if raw and price is None:
        flash(f"The price wasn't saved: enter an amount up to {laptops.PRICE_MAX:,}, or leave it blank.", "error")
    elif years is None:
        flash(f"Nothing was saved: choose {laptops.YEARS_MIN} to {laptops.YEARS_MAX} years.", "error")
    else:
        with transaction(g.db):
            _set(laptops.PRICE_KEY, f"{price:.2f}" if price else None)
            _set(laptops.YEARS_KEY, None if years == laptops.DEFAULT_YEARS else str(years))
            detail = f"{price:.2f} a laptop" if price else "no price"
            audit(g.db, g.user["username"], "laptop_price_changed", detail=f"{detail}, replaced after {years} years")
        flash("Laptop price and age saved.", "success")
    return redirect(url_for("reports.prices") + "#laptops")


@bp.route("/admin/prices/import", methods=["GET", "POST"])
@needs("settings.manage")
def import_prices():
    """Your reseller's price list, read and shown before any price changes."""
    if request.method != "POST":
        return render_template("price_import.html", parsed=None, text="", currency=licences.currency(g.db))
    upload = request.files.get("file")
    if upload and upload.filename:
        data = upload.read(price_list.MAX_BYTES + 1)
        text = decode(data) if len(data) <= price_list.MAX_BYTES else " " * (price_list.MAX_BYTES + 1)
    else:
        text = request.form.get("text", "")
    asked = request.form.get("asked") == "1"  # the page has shown whether these are monthly or yearly prices
    parsed = price_list.parse(
        g.db,
        text,
        yearly=(request.form.get("yearly") == "1") if asked else None,
        known={part for part, _ in _known_skus()},
    )
    if request.form.get("confirm") == "1" and not parsed.error and parsed.changing:
        with transaction(g.db):
            saved = price_list.save(g.db, parsed, g.user["username"])
        flash(f"Saved {plural(saved, 'price')} from your price list.", "success")
        return redirect(url_for("reports.prices"))
    return render_template(
        "price_import.html",
        parsed=parsed,
        text="" if parsed.error else text,
        currency=licences.currency(g.db),
        book=licences.price_book(g.db),
    )


# -- Findings ------------------------------------------------------------------


def _findings_page(t, resolved: bool, open_finding=None, group=None):
    """The Findings tab; with ``open_finding`` (a findings row), its sheet is open beside the table (the
    sheet page, ``finding``), and the table starts on the columns that leave it room. With ``group``, the sheet is
    everything open about one person, device or item (``findings_together``)."""
    without = left_out_checks(t["id"])
    report = findings_report.build(
        g.db,
        t,
        resolved=resolved,
        compact=open_finding is not None or group is not None,
        without=without,
        opens=opens_on(t["id"]),
    )
    view = views.View.parse(request.args)
    saved = saved_views.mine(g.db, g.user["id"], report.key)
    on_view = saved_views.opened(saved, view, request.args)
    rows = g.db.execute("SELECT * FROM findings WHERE tenant_id = ?", (t["id"],)).fetchall()
    rows = [f for f in rows if f["rule_key"] not in without]
    unresolved = [f for f in rows if not f["resolved_at"]]
    current = [f for f in unresolved if not findings_report.is_accepted(f, report.generated_at)]
    lapsed = {f["id"]: f for f in current if f["accepted_at"]}  # past their review date, back among the open ones
    mine = _handed_to_me(current)
    counts = {"open": len(current), "resolved": len(rows) - len(unresolved), "mine": len(mine)}
    handed = not resolved and _mine_view()
    if handed:
        findings_report.handed_to_you(report, mine)
    # Open findings are drawn as jobs until somebody asks for the full list, or for what only the table does.
    alone = not resolved and open_finding is None and group is None
    listed = request.args.get("list") == "1"
    as_jobs = alone and not listed and on_view is None and findings_jobs.shows(view)
    # The table's links carry the view on the page they're on: the tab, or the sheet page, so the sheet stays
    # open while someone filters or sorts beside it. Handed to me and the full list ride along beside the view.
    beside = "&".join(q for q in ("mine=1" if handed else "", "list=1" if listed and not resolved else "") if q)
    path = saved_views.within(request.path + (f"?{beside}" if beside else ""), on_view)
    extra = {"first_review_day": finding_pages.first_review_day()}
    if open_finding is not None:
        extra.update(finding_pages.sheet_for(t, open_finding))
    shown = views.table_views(report, view, path)
    # A row is a finding, so it opens the finding, on every screen; the person or thing it's about is a link in it.
    query = "&".join(q for q in (beside, view.query()) if q)
    if as_jobs and shown[0].total:
        extra.update(finding_jobs.page(t, shown[0], view, current, report.generated_at, handed))
    if alone and shown[0].total:
        extra["other_way"] = finding_jobs.other_way(view, handed, as_jobs)
    for tv in shown:
        tv.opener = ByKey(
            tv,
            lambda key: url_for("reports.finding", tenant_id=t["id"], finding_id=key) + (f"?{query}" if query else ""),
        )
    return render_template(
        "findings.html",
        tenant=t,
        report=report,
        resolved=resolved,
        handed=handed,
        view_query=view.query(),
        page_query=query,
        tables=shown,
        saved=saved,
        on_view=on_view,
        lapsed=lapsed,
        needing=_needing(unresolved, report.generated_at),
        held=_held(unresolved) if is_staff() else {},
        outside={f["id"] for f in current if f["outside_at"]} if is_staff() else set(),  # never a client's business
        has_standard=is_staff() and bool(standards.of_clients(g.db, [t["id"]])),
        links=views.headline_links(report, path),
        counts=counts,
        open_id=open_finding["id"] if open_finding is not None else None,
        group=group,
        group_query=f"?{query}" if query else "",
        **extra,
    )


def _needing(unresolved, now) -> list[tuple]:
    """The accepted risks that still need an owner or a review date, worst first, each with what it needs: only for
    whoever can give them one. Never a client's business."""
    if not unresolved or not is_staff() or not can("findings.manage", unresolved[0]["tenant_id"]):
        return []
    found = [(f, findings.acceptance_needs(g.db, f)) for f in unresolved if findings_report.is_accepted(f, now)]
    return sorted(((f, n) for f, n in found if n), key=lambda x: (SEVERITY_RANK[x[0]["severity"]], x[0]["subject"]))


def _mine_view() -> bool:
    """Whether the Findings page asks for the findings handed to the person looking (Handed to me)."""
    return request.args.get("mine") == "1" and is_staff()


def _handed_to_me(current) -> set[int]:
    """The ids of the open findings in ``current`` handed to the person looking. Only staff accounts are ever
    handed one."""
    return {f["id"] for f in current if f["handed_to"] and f["handed_to"] == g.user["id"]}


def _held(unresolved) -> dict[int, str]:
    """Who on the team holds each finding, by finding id: "you", or their username, and where they are with it. For
    staff only: none of it reaches a client's pages."""
    ids = {f["handed_to"] for f in unresolved if f["handed_to"]}
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    rows = g.db.execute(f"SELECT id, username FROM users WHERE id IN ({marks})", tuple(ids)).fetchall()
    names = {r["id"]: r["username"] for r in rows} | {g.user["id"]: "you"}
    return {f["id"]: names[f["handed_to"]] + item_states.how_far(f) for f in unresolved if f["handed_to"] in names}


@bp.get("/tenants/<int:tenant_id>/findings")
@needs("reports.security")
def tenant_findings(tenant_id: int):
    """Open findings, then accepted risks, on the shared report table."""
    t = tenant_or_404(tenant_id)
    if request.args.get("view") == "resolved":  # the old tab link
        query = views.View.parse(request.args).query()
        return redirect(url_for("reports.resolved_findings", tenant_id=t["id"]) + (f"?{query}" if query else ""))
    return _findings_page(t, resolved=False)


@bp.get("/tenants/<int:tenant_id>/findings/resolved")
@needs("reports.security")
def resolved_findings(tenant_id: int):
    return _findings_page(tenant_or_404(tenant_id), resolved=True)


@bp.get("/tenants/<int:tenant_id>/findings/<int:finding_id>")
@needs("reports.security")
def finding(tenant_id: int, finding_id: int):
    """The Findings tab with one finding's sheet open beside the table (first, on a phone): its evidence,
    history, where else the check fails, the fix, and the text to act on it (web/finding.py)."""
    t, row = finding_pages.finding_or_404(finding_id, tenant_id)
    return _findings_page(t, resolved=row["resolved_at"] is not None, open_finding=row)


@bp.get("/tenants/<int:tenant_id>/findings/<int:finding_id>/together")
@needs("reports.security")
def findings_together(tenant_id: int, finding_id: int):
    """The Findings tab with everything open about what one finding is about beside the table, as one ticket."""
    t, row = finding_pages.finding_or_404(finding_id, tenant_id)
    group = finding_pages.together_for(t, row)
    if group is None:  # closed since, or the only one: its own sheet says so
        return redirect(url_for("reports.finding", tenant_id=t["id"], finding_id=row["id"]))
    return _findings_page(t, resolved=False, group=group)


@bp.get("/tenants/<int:tenant_id>/findings.<ext>", defaults={"resolved": False})
@bp.get("/tenants/<int:tenant_id>/findings/resolved.<ext>", defaults={"resolved": True})
@needs("reports.security", "export")
def findings_download(tenant_id: int, ext: str, resolved: bool):
    """The page's tables with its view applied: a PDF, a workbook with a sheet per table, or one table as CSV."""
    t = tenant_or_404(tenant_id)
    if ext not in ("pdf", "xlsx", "csv"):
        abort(404)
    report = findings_report.build(g.db, t, resolved=resolved, without=left_out_checks(t["id"]))
    if not resolved and _mine_view():
        open_rows = g.db.execute(
            "SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (t["id"],)
        ).fetchall()
        current = [f for f in open_rows if not findings_report.is_accepted(f, report.generated_at)]
        findings_report.handed_to_you(report, _handed_to_me(current))
    view = views.View.parse(request.args)
    report = views.apply(report, view.with_every_table() if ext == "csv" else view)
    name = tables.filename(report.key, t["name"])
    if ext == "csv":
        index = request.args.get("section", 1, type=int)
        if not 1 <= index <= len(report.sections):
            abort(404)
        section = report.sections[index - 1]
        # The table is named only when the page has several (Resolved findings has one).
        name = tables.filename(report.key, section.title if len(report.sections) > 1 else "", t["name"])
    if ext == "pdf":
        resp = pdf_response("reports/detail.html", name, report=report)
    elif ext == "xlsx":
        resp = file_response(data_reports.to_xlsx(report, brand=branding.load(g.db)), name, ext)
    else:
        table = data_reports.section_table(section)
        resp = file_response(tables.to_csv(table, notice=unsure.why_empty(report, section)), name, ext)
    audit(g.db, g.user["username"], "report_downloaded", t["id"], f"{report.key}.{ext}")
    return resp


def _real_date(text: str) -> bool:
    if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return False
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _first_review_day() -> str:
    """The earliest review date an accepted risk can have: tomorrow. The acceptance runs until midnight UTC at
    the start of its review date, so one of today or earlier would be over before it began."""
    return (datetime.now(UTC).date() + timedelta(days=1)).isoformat()


def _finding_or_404(finding_id: int):
    row = g.db.execute("SELECT * FROM findings WHERE id = ?", (finding_id,)).fetchone()
    if row is None:
        abort(404)
    tenant_or_404(row["tenant_id"])
    return row


@bp.post("/findings/<int:finding_id>/accept")
@needs("findings.manage")
def accept_finding(finding_id: int):
    row = _finding_or_404(finding_id)
    note = request.form.get("note", "").strip()[:500]
    until = request.form.get("until", "").strip()
    asked = request.form.get("owner", "").strip()
    owner = next((u for u in finding_pages.holders(row["tenant_id"]) if str(u["id"]) == asked), None) if asked else None
    if asked and owner is None:
        flash("Pick an owner who can open this client's findings.", "error")
    elif not note:
        flash("Give a reason for accepting the risk.", "error")
    elif until and not _real_date(until):
        # A date like 2026-02-31 would never come round, so the finding would stay hidden for good.
        flash("The review date isn't a real date. Pick one from the calendar.", "error")
    elif until and until < _first_review_day():
        or_none = "" if row["severity"] in findings.NEEDS_OWNER else ", or leave it empty"
        flash(
            "Nothing was accepted: the review date has to be after today, since the risk comes back for review at "
            f"the start of that day. Pick a later date{or_none}.",
            "error",
        )
    elif needs := _still_needs(row, until, owner):
        flash(f"Nothing was accepted: a {row['severity']} risk needs {needs}.", "error")
    else:
        when = f"{until}T00:00:00Z" if until else None
        findings.accept(g.db, row["id"], g.user["username"], note, when, owner["id"] if owner else None)
        audit(g.db, g.user["username"], "finding_accepted", row["tenant_id"], f"{row['rule_key']}:{row['subject']}")
        flash("Risk accepted. It's under Accepted risks, here and in the monthly review.", "success")
        if _from_sheet():
            return _to_sheet(row)
        return redirect(url_for("reports.tenant_findings", tenant_id=row["tenant_id"]) + "#t-accepted-risks")
    if _from_sheet():
        return _to_sheet(row)
    return redirect(url_for("reports.tenant_findings", tenant_id=row["tenant_id"]))


@bp.post("/findings/<int:finding_id>/unaccept")
@needs("findings.manage")
def unaccept_finding(finding_id: int):
    row = _finding_or_404(finding_id)
    findings.unaccept(g.db, row["id"], g.user["username"])
    with transaction(g.db):
        jobs.follow(g.db, store.get_tenant(g.db, row["tenant_id"]), [row["id"]])  # on Coming up again
        audit(g.db, g.user["username"], "finding_unaccepted", row["tenant_id"], f"{row['rule_key']}:{row['subject']}")
    if _from_sheet():
        return _to_sheet(row)
    return redirect(url_for("reports.tenant_findings", tenant_id=row["tenant_id"]))


def _still_needs(row, until: str, owner) -> str:
    """What accepting this finding still needs: a critical or high one can't be left with nobody to look again."""
    if row["severity"] not in findings.NEEDS_OWNER:
        return ""
    return " and ".join(([] if owner else ["an owner"]) + ([] if until else ["a review date"]))


def _from_sheet() -> bool:
    """Whether the form was sent from the finding's sheet, which then stays open."""
    return request.form.get("from") == "sheet"


def _to_sheet(row):
    return redirect(url_for("reports.finding", tenant_id=row["tenant_id"], finding_id=row["id"]))
