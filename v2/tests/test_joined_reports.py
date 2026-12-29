"""Reports shown on another one's page (``registry.part_of``): one page and one entry in the menus, with nothing lost,
no address broken, and nobody seeing more or less than before."""

import csv
import dataclasses
import io
import json
import re
from datetime import UTC, datetime

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, delivery, roles, store
from officesentry.reports import data_reports, defaults, library, month_changes, registry, story, tables, views
from officesentry.reports.month_changes import ReportChanges, RowChange, SectionChanges
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_api import BASE, issue
from tests.test_favourites import _group
from tests.test_risky_users import P2_SKUS
from tests.test_roles import role_user, store_user

PARTS = {
    "agents": "ai-tools",
    "ca-sessions": "conditional-access",
    "ca-history": "conditional-access",
    "risk-detections": "risky-users",
    "mailbox-trend": "mailbox-size",
    "message-revisions": "service-health",
}
MAINS = sorted(set(PARTS.values()))
NOW = datetime.now(UTC)
SESSIONS = "f=session-controls/state:On"
CHANGES = "sort=policy-changes/policy:asc"


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0], skus=P2_SKUS)  # so every one of these reports has data
    return two_tenants[0]


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def _report(db, tenant_id, key, opens=data_reports.everything, **kw):
    build = data_reports.build_joined if kw.pop("joined", False) else data_reports.build
    return build(db, store.get_tenant(db, tenant_id), key, opens=opens, **kw)


def _sheet(title: str) -> str:
    return tables.sheet_name(title, set())


def _sheets(data: bytes) -> set[str]:
    return set(load_workbook(io.BytesIO(data)).sheetnames) - {"Summary"}


def _html(client, path, status=200):
    resp = client.get(path)
    assert resp.status_code == status, (path, resp.status_code)
    return resp.get_data(as_text=True)


def _client_account(client, db, tenant_id, reports):
    make_user(db, "reader", role="client", tenants=[tenant_id])
    choice = client_portal.Choice(frozenset({"changes"}), frozenset(reports), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=tenant_id)
    login(client, "reader")


# -- What a page shows -------------------------------------------------------------------------------------


def test_which_reports_are_joined():
    assert {k: d.part_of for k, d in registry.DECLARED.items() if d.part_of} == PARTS
    listed = {k for group in registry.grouped() for k, _, _ in group.reports}
    assert not listed & set(PARTS) and len(listed) == len(registry.REPORTS) - len(PARTS)
    # Where reports are chosen one by one, each comes straight after the one whose page it's on.
    for group in registry.grouped(parts=True):
        keys = [k for k, _, _ in group.reports]
        assert [k for k in keys if k in PARTS] == [
            p
            for k in keys
            for p in registry.parts_of(k)
            if p == keys[keys.index(k) + 1 + registry.parts_of(k).index(p)]
        ]
    # Nothing that a client sees only when it's chosen by name can come along with another report.
    assert not client_portal.BY_NAME & {*PARTS, *MAINS}


@pytest.mark.parametrize("key", MAINS)
def test_every_table_and_figure_is_on_the_page(admin, db, alpha, key):
    alone = [_report(db, alpha, k) for k in registry.family(key)]
    assert not any(r.unavailable for r in alone)
    joined = _report(db, alpha, key, joined=True)
    assert [s.title for s in joined.sections] == [s.title for r in alone for s in r.sections]
    slugs = views.table_slugs(joined)
    assert slugs == [views.slug(s.title) for s in joined.sections]  # no two share a name, so old filters still fit
    page = _html(admin, f"/tenants/{alpha}/data/{key}")
    for report in alone:
        for figure in report.tiles + report.highlights:
            assert figure.label in page
        if report.chart:
            assert page.count('class="card chart-card"') >= 1
    for slug in slugs:
        assert f'id="t-{slug}"' in page
    for part in registry.parts_of(key):
        assert f'id="part-{part}"' in page
    files = re.findall(rf'href="(/tenants/{alpha}/data/{key}\.(?:pdf|xlsx)[^"]*)"', page)
    assert files and all(f.endswith("?parts=all") for f in files)
    assert _sheets(admin.get(f"/tenants/{alpha}/data/{key}.xlsx?parts=all").data) == {
        _sheet(t) for t in _titles(joined)
    }


def _csv(resp) -> list[list[str]]:
    return list(csv.reader(io.StringIO(resp.get_data(as_text=True).lstrip("\ufeff"))))


def _titles(report) -> list[str]:
    return [s.title for s in report.sections]


@pytest.mark.parametrize("key", PARTS)
def test_the_tables_a_part_names_are_the_ones_it_has(db, alpha, key):
    assert tuple(_titles(_report(db, alpha, key))) == registry.DECLARED[key].tables


def test_each_tables_csv_is_its_reports(admin, db, alpha):
    page = _html(admin, f"/tenants/{alpha}/data/conditional-access")
    found = re.findall(rf"/tenants/{alpha}/data/([a-z-]+)\.csv\?section=(\d+)", page)
    assert ("conditional-access", "1") in found and ("ca-sessions", "2") in found  # nothing in its first
    for key, section in found:
        table = data_reports.section_table(_report(db, alpha, key).sections[int(section) - 1])
        columns = _csv(admin.get(f"/tenants/{alpha}/data/{key}.csv?section={section}"))[0]
        assert [c for c in columns if c != story.COLUMN] == table.columns  # a policy's year is added for the team


@pytest.mark.parametrize("key", MAINS)
def test_an_address_kept_from_before_gives_the_same_file(admin, db, alpha, key):
    base, own = f"/tenants/{alpha}/data/{key}", _titles(_report(db, alpha, key))
    assert _sheets(admin.get(f"{base}.xlsx").data) == {_sheet(t) for t in own}
    assert admin.get(f"{base}.csv?section={len(own) + 1}").status_code == 404
    admin.get(f"{base}.xlsx?parts=all")
    said = [r[0] for r in db.execute("SELECT detail FROM audit_log WHERE action = 'report_downloaded' ORDER BY id")]
    assert f"{key}.xlsx" in said and said[-1] == f"{key}.xlsx with {', '.join(registry.parts_of(key))}"


def test_a_part_that_can_be_shown_is_when_the_rest_cant(db, alpha, monkeypatch):
    def missing(snap, now, report):
        report.unavailable = "Not collected yet."

    was = registry.REPORTS["risky-users"]
    monkeypatch.setitem(registry.REPORTS, "risky-users", (*was[:3], missing))
    report = _report(db, alpha, "risky-users", joined=True)
    assert report.unavailable is None and "Not collected yet." in report.notice
    assert tuple(_titles(report)) == registry.DECLARED["risk-detections"].tables


def test_an_emailed_copy_keeps_a_parts_figures(db, alpha):
    report = data_reports.to_send(_report(db, alpha, "mailbox-size", joined=True))
    assert [p.key for p in report.joined] == ["mailbox-trend"] and report.joined[0].tiles


# -- Old addresses -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(("key", "main"), PARTS.items())
def test_old_addresses_open_the_page_it_is_on(admin, db, alpha, key, main):
    base = f"/tenants/{alpha}/data"
    assert admin.get(f"{base}/{key}").headers["Location"] == f"{base}/{main}#part-{key}"
    # A link with filters keeps them, and its own place on the page, which a browser carries over.
    query = f"f={views.slug(registry.DECLARED[key].tables[0])}/flag:none&on=2026-01-01"
    assert admin.get(f"{base}/{key}?{query}").headers["Location"] == f"{base}/{main}?{query}"
    assert _sheets(admin.get(f"{base}/{key}.xlsx").data) == {_sheet(t) for t in registry.DECLARED[key].tables}
    for path in (f"{base}/{key}.csv", f"/across/{key}", f"/across/{key}.csv", f"/across/{key}/rows"):
        assert admin.get(path, follow_redirects=True).status_code == 200, path


def test_every_row_finds_a_table_wherever_it_is(admin, alpha):
    resp = admin.get("/across/conditional-access/rows/policy-changes?sort=policy-changes/policy:asc")
    assert resp.headers["Location"] == "/across/ca-history/rows/policy-changes?sort=policy-changes/policy:asc"
    page = _html(admin, resp.headers["Location"])
    switch = page.split('aria-label="Parts of this report"')[1].split("</nav>")[0]
    assert re.findall(r'href="/across/([^/"]+)/rows"', switch) == ["conditional-access", "ca-sessions", "ca-history"]
    assert re.search(r'class="active" aria-current="page">Change history<', switch)
    # The picker shows which report it belongs to.
    assert re.search(r'href="/across/conditional-access/rows"[^>]*aria-current="page"', page)
    assert 'aria-label="Parts of this report"' not in _html(admin, "/across/mfa")


# -- Who sees what -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("key", PARTS)
def test_a_client_given_only_the_part_has_only_that(client, db, alpha, key):
    main = PARTS[key]
    _client_account(client, db, alpha, [key])
    base = f"/tenants/{alpha}/data"
    page = _html(client, f"{base}/{key}")
    assert f"<h1>{registry.REPORTS[key][0]}</h1>" in page and "report-part" not in page
    assert f"/data/{main}" not in page
    for ext in ("", ".xlsx", ".csv", ".pdf"):
        assert client.get(f"{base}/{main}{ext}").status_code == 404
    assert f'{base}/{key}"' in _html(client, f"/reports?tenant={alpha}")
    assert f"/data/{main}" not in _html(client, f"/reports?tenant={alpha}")


@pytest.mark.parametrize("key", PARTS)
def test_a_client_given_only_the_report_doesnt_get_the_part(client, db, alpha, key):
    main = PARTS[key]
    _client_account(client, db, alpha, [main])
    base = f"/tenants/{alpha}/data"
    page = _html(client, f"{base}/{main}")
    assert "report-part" not in page and "Also here" not in page and f"/data/{key}" not in page
    for table in registry.DECLARED[key].tables:
        assert f'id="t-{views.slug(table)}"' not in page
    own = _titles(_report(db, alpha, main))
    for query in ("", "?parts=all"):
        assert _sheets(client.get(f"{base}/{main}.xlsx{query}").data) == {_sheet(t) for t in own}
    assert client.get(f"{base}/{main}.csv?section={len(own) + 1}").status_code == 404
    for ext in ("", ".xlsx", ".csv", ".pdf"):
        assert client.get(f"{base}/{key}{ext}").status_code == 404
    listing = _html(client, f"/reports?tenant={alpha}")
    assert f"/data/{main}" in listing and "Also here" not in listing
    assert registry.REPORTS[key][0].lower() not in listing.lower()  # nor does searching say that it exists
    table = views.slug(registry.DECLARED[key].tables[0])
    for path in (f"/across/{key}", f"/across/{main}/rows/{table}", f"/across/{key}/rows/{table}"):
        assert client.get(path).status_code in (403, 404)
    # A view of the part's table, by the report's name: it's kept with the report, and says nothing of the part.
    form = {"tenant_id": alpha, "name": "Try", "query": f"sort={table}/x:asc"}
    client.post(f"/reports/{main}/views", data=form)
    assert [r[0] for r in db.execute("SELECT report_key FROM saved_views")] == [main]
    for path in (f"{base}/{main}?sort={table}/x:asc", "/views", f"/reports?tenant={alpha}"):
        html = client.get(path).get_data(as_text=True)
        assert registry.REPORTS[key][0] not in html and f'id="t-{table}"' not in html


def test_staff_who_lose_the_area_on_one_client_lose_both_there(client, db, alpha, two_tenants):
    bravo = two_tenants[1]
    seed_tenant(db, bravo, skus=P2_SKUS)
    user = store_user(db, role_user(db, "tech", "second_line", tenants=[alpha, bravo]))
    roles.set_overrides(db, "owner", user, [roles.Override("reports.identity", alpha, False)])
    login(client, "tech")
    for key in ("conditional-access", "ca-sessions", "ca-history"):
        for ext in ("", ".xlsx", ".xlsx?parts=all", ".csv?section=1", ".pdf"):
            assert client.get(f"/tenants/{alpha}/data/{key}{ext}").status_code == 403, (key, ext)
    assert 'id="part-ca-sessions"' in _html(client, f"/tenants/{bravo}/data/conditional-access")
    for key in ("conditional-access", "ca-sessions"):  # by its own name, and by the page's
        resp = client.get(f"/across/{key}/rows/policies-without-session-controls", follow_redirects=True)
        assert resp.status_code == 200
        body = resp.get_data(as_text=True)
        assert f"/tenants/{bravo}" in body and f"/tenants/{alpha}/data" not in body


def test_a_teams_default_says_nothing_of_a_part_the_reader_hasnt(client, db, alpha):
    defaults.store(db, "conditional-access", SESSIONS, "admin", ["ca-sessions"])
    _client_account(client, db, alpha, ["conditional-access"])
    assert "session-controls" not in _html(client, f"/tenants/{alpha}/data/conditional-access")


def test_the_portal_editor_offers_each_by_itself(admin, db, alpha):
    choice = client_portal.Choice(frozenset(), frozenset({"risky-users", "ca-sessions"}), frozenset())
    client_portal.save(db, choice, "admin", tenant_id=alpha)
    page = _html(admin, f"/tenants/{alpha}/client-portal")
    ticked = set(re.findall(r'name="reports" value="([^"]+)" checked', page))
    assert ticked == {"risky-users", "ca-sessions"}  # as it was chosen, with nothing added for them
    assert all(f'name="reports" value="{k}"' in page for k in registry.REPORTS)


def test_what_changed_asks_about_each(db, alpha):
    def changed(key):
        rows = [RowChange("added", [key])]
        return ReportChanges(key, registry.REPORTS[key][0], [SectionChanges(key, ["Name"], rows)])

    tenant = store.get_tenant(db, alpha)
    built = dataclasses.replace(
        month_changes.build(db, tenant, 30), reports=[changed("conditional-access"), changed("ca-sessions")]
    )

    def shown(opened):
        kept = month_changes.only(built, lambda key: key in opened).reports
        return {r.key: [c.subject for s in r.sections for c in s.changes] for r in month_changes.by_page(kept)}

    assert shown({"conditional-access"}) == {"conditional-access": ["conditional-access"]}
    assert shown({"ca-sessions"}) == {"ca-sessions": ["ca-sessions"]}
    assert shown({"conditional-access", "ca-sessions"}) == {"conditional-access": ["conditional-access", "ca-sessions"]}
    assert len(built.reports[0].sections) == 1  # what's kept for the next reader isn't touched


def test_a_part_everyone_who_opens_the_report_cant_is_refused(monkeypatch):
    part = registry.DECLARED["risk-detections"]
    for change in ({"capability": "reports.calls"}, {"group": "email"}, {"part_of": "ca-history"}, {"part_of": "nope"}):
        monkeypatch.setitem(registry.DECLARED, part.key, dataclasses.replace(part, **change))
        with pytest.raises(ValueError, match="risk-detections"):
            registry.check_parts()
    with pytest.raises(ValueError, match="together"):
        registry.report("x", "X", "", (), part_of="mfa")


# -- What people had saved ---------------------------------------------------------------------------------


def _view(db, user_id, key, name, query):
    return db.execute(
        "INSERT INTO saved_views (user_id, report_key, name, query, created_at) VALUES (?, ?, ?, ?, '2026-10-01')",
        (user_id, key, name, query),
    ).lastrowid


def test_saved_views_are_found_on_the_page_and_open_at_their_table(client, db, alpha):
    me = make_user(db, "admin")
    login(client, "admin")
    own = _view(db, me, "conditional-access", "On now", "f=policies/state:On")
    old = _view(db, me, "ca-history", "By policy", CHANGES)
    page = _html(client, f"/tenants/{alpha}/data/conditional-access")
    assert "On now" in page and "By policy" in page
    everything = _html(client, f"/reports?tenant={alpha}")
    (href,) = set(re.findall(rf'href="(/tenants/{alpha}/data/[^"]*view={old}[^"]*)"', everything))
    assert href.startswith(f"/tenants/{alpha}/data/conditional-access?") and href.endswith("#t-policy-changes")
    assert "By policy" in _html(client, href.replace("&amp;", "&").partition("#")[0])
    assert not re.search(rf'view={own}[^"]*#', everything)
    # Saved again under its name, or a new one of the same tables, it's still of the report whose tables it shapes.
    form = {"tenant_id": alpha, "name": "By policy", "query": "sort=policy-changes/policy:desc"}
    client.post("/reports/conditional-access/views", data=form)
    client.post("/reports/conditional-access/views", data=form | {"name": "Another"})
    rows = [tuple(r) for r in db.execute("SELECT id, report_key FROM saved_views WHERE id != ? ORDER BY id", (own,))]
    assert rows[0] == (old, "ca-history") and [key for _, key in rows] == ["ca-history", "ca-history"]
    # A name is used once on the page.
    said = client.post(
        "/reports/conditional-access/views", data=form | {"query": "f=policies/state:On"}, follow_redirects=True
    )
    assert "You already have a view called" in said.get_data(as_text=True)


def test_favourites_and_recents_follow(client, db, alpha):
    me = make_user(db, "admin")
    login(client, "admin")
    db.execute("INSERT INTO report_favourites VALUES (?, 'risk-detections', '2026-10-01')", (me,))
    for key in ("risky-users", "mfa", "risk-detections"):
        row = (me, alpha, key)
        db.execute("INSERT INTO recent_reports (user_id, tenant_id, report_key) VALUES (?, ?, ?)", row)
    page = _html(client, f"/tenants/{alpha}/data/risky-users")
    assert re.search(r'name="on" value="0"', page)  # the star is on, and takes off what was starred before
    assert "Risky users" in _group(page, "Your favourites")
    recents = _html(client, "/reports").partition("Recently viewed")[2].partition("</section>")[0]
    assert re.findall(rf"/tenants/{alpha}/data/([a-z-]+)\"", recents) == ["risky-users", "mfa"]
    client.post("/reports/risky-users/favourite", data={"on": "0"})
    assert db.execute("SELECT COUNT(*) FROM report_favourites").fetchone()[0] == 0


def test_each_report_keeps_the_teams_default_for_its_own_tables(admin, db, alpha):
    db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (defaults.PREFIX + "ca-sessions", SESSIONS))
    page = f"/tenants/{alpha}/data/conditional-access"
    assert "f=session-controls%2Fstate%3AOn" in _html(admin, page)
    both = {"tenant_id": alpha, "query": f"{SESSIONS}&f=policies/state:On"}
    admin.post("/admin/report-defaults/conditional-access", data=both)
    assert defaults.every(db) == {
        "conditional-access": "f=policies%2Fstate%3AOn",
        "ca-sessions": "f=session-controls%2Fstate%3AOn",
    }
    # An email of one report follows that report's.
    assert defaults.view(db, "ca-sessions").tables() == {"session-controls"}
    admin.post("/admin/report-defaults/conditional-access", data=both | {"query": "f=policies/state:On"})
    assert set(defaults.every(db)) == {"conditional-access"}
    admin.post("/admin/report-defaults/conditional-access", data=both)
    admin.post("/admin/report-defaults/conditional-access/remove", data={"tenant_id": alpha})
    assert defaults.every(db) == {}


# -- Email, plans and files ---------------------------------------------------------------------------------


def test_an_email_sends_the_files_it_did(app, db, alpha):
    tenant = store.get_tenant(db, alpha)
    for keys in (["risky-users"], ["risk-detections"], ["risky-users", "risk-detections"]):
        with app.test_request_context("/"):
            files = delivery._attachments(app, db, tenant, [f"data:{k}" for k in keys], False, NOW)
        assert len(files) == len(keys)
        for key, (name, _, data) in zip(keys, files, strict=True):
            assert name.startswith(key) and _sheets(data) == {_sheet(t) for t in _titles(_report(db, alpha, key))}


def test_a_scheduled_view_sends_the_one_report_it_is_of(client, db, alpha):
    """However it's edited, a view an email sends never grows into the parts of its report's page."""
    me = make_user(db, "admin")
    login(client, "admin")
    view = _view(db, me, "mailbox-size", "Big", "sort=mailboxes-by-size/size:desc")
    contact = delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    form = {"frequency": "monthly", "day_of_week": "0", "day_of_month": "1", "hour": "8", "timezone": "UTC"}
    form |= {"views": [f"s{view}"], f"view_format_s{view}": "xlsx", "contacts": [str(contact)]}

    def sends():
        (kept,) = delivery.schedule_views(db, sid)
        return _titles(delivery.view_report(db, store.get_tenant(db, alpha), kept, NOW))

    client.post(f"/tenants/{alpha}/schedules/new", data=form)
    sid = db.execute("SELECT id FROM email_schedules").fetchone()[0]
    own = _titles(_report(db, alpha, "mailbox-size"))
    assert sends() == own
    client.post(f"/schedules/{sid}/edit", data=form | {"hour": "9"})
    client.post(f"/schedules/{sid}/edit", data=form | {f"view_format_s{view}": "csv"})
    assert sends() == own
    # Saved again with a filter on the part's table as well, it's still of its report, and the form says so.
    query = "sort=mailboxes-by-size/size:desc&f=growth-by-mailbox/type:User"
    client.post("/reports/mailbox-size/views", data={"tenant_id": alpha, "name": "Big", "query": query})
    assert sends() == own and "without Mailbox size trend" in _html(client, f"/schedules/{sid}/edit")


def test_forms_offer_each_file_by_itself(admin, alpha):
    page = _html(admin, f"/tenants/{alpha}/schedules/new")
    assert all(f'value="data:{k}"' in page for k in PARTS)
    assert page.count('class="choice of-page"') == len(PARTS)


# -- API ---------------------------------------------------------------------------------------------------


def test_the_api_answers_to_both_names(client, db, alpha):
    _, header = issue(db, make_user(db, "admin"))

    def ask(path, status=200):
        resp = client.get(BASE + path, headers=header)
        assert resp.status_code == status, resp.get_json()
        return resp.get_json()

    here = f"/clients/{alpha}"
    entries = ask(f"{here}/reports?limit=500")["data"]
    # Each keeps its entry while its name works, or a script that reads every report listed would miss it.
    assert {r["key"]: r["part_of"] for r in entries if r["part_of"]} == PARTS
    listed = {r["key"]: r["parts"] for r in entries}
    assert {p["key"]: k for k, parts in listed.items() for p in parts} == PARTS
    entries = ask("/across?limit=500")["data"]
    across = {r["key"]: r["parts"] for r in entries}
    assert [p["key"] for p in across["risky-users"]] == ["risk-detections"]
    assert {r["key"]: r["part_of"] for r in entries if r["part_of"]} == PARTS
    old = ask(f"{here}/reports/mailbox-trend")["data"]
    # A script that reads the report gets what it always did, until it asks for more.
    plain = ask(f"{here}/reports/mailbox-size")["data"]
    url = f"{BASE}/clients/{alpha}/reports/mailbox-trend"
    assert plain["parts"] == [{"key": "mailbox-trend", "title": "Growth and forecast", "url": url}]
    assert old["parts"] == []
    assert not {t["key"] for t in plain["tables"]} & {t["key"] for t in old["tables"]}
    whole = ask(f"{here}/reports/mailbox-size?parts=all")["data"]
    assert whole["parts"][0]["figures"] == old["figures"]
    assert [t["key"] for t in whole["tables"] if t["part"] == "mailbox-trend"] == [t["key"] for t in old["tables"]]
    assert ask("/across/mailbox-trend")["report"]
    for key in ("ca-sessions", "conditional-access"):
        ask(f"{here}/changes?report={key}")
    ask(f"{here}/changes?report=nope", 400)


# -- The library -------------------------------------------------------------------------------------------


def test_every_report_is_in_a_job_and_counted_once():
    listed = {k for group in registry.grouped() for k, _, _ in group.reports}
    in_jobs = {k for use in library.USES for k in use.reports}
    assert listed <= in_jobs and not in_jobs & set(PARTS)
    assert in_jobs <= listed | {"review", "changes", "evidence", "findings"}
    assert library.count() == len(listed) + sum(len(a.entries) for a in library.catalogue() if a.key == "summaries")
    first = {use.key: use.reports[0] for use in library.USES}
    assert (first["offboarding"], first["compromise"], first["onboarding"]) == (
        "leavers",
        "people-first",
        "new-starters",
    )


def test_the_old_name_is_still_found(admin, alpha):
    for words, key in (("mailbox size trend", "mailbox-trend"), ("risk detections", "risk-detections")):
        rows = json.loads(_html(admin, f"/jump?q={words}&tenant={alpha}"))["rows"]
        assert any(r["href"] == f"/across/{key}" for r in rows[:3]), rows
    found = _html(admin, "/reports?q=risk+detections").partition('id="found-reports"')[2]
    assert "/across/risky-users" in found or "/across/risk-detections" in found
