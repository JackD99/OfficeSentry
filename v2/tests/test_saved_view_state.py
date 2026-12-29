"""What a report page says about the saved view it's on (web/saved_views.Opened), and the filters a change of report
keeps (reports.views.carry). Also the Reports page's list of saved views, and clearing Recently viewed."""

from __future__ import annotations

from html import unescape

from officesentry.reports import data_reports, views
from officesentry.reports.data_reports import DataReport, Section
from tests.conftest import login, make_user
from tests.test_report_library import seed_tenant

FORWARDS = "f=forwarding%2Foutside-the-organisation%3AYes"


def _admin(client, db):
    make_user(db, "admin")
    login(client, "admin")


def _save(client, tenant, name="Leaving us", query=FORWARDS, key="mailboxes"):
    resp = client.post(f"/reports/{key}/views", data={"name": name, "query": query, "tenant_id": tenant})
    assert resp.status_code == 302, resp.status_code
    return resp.headers["Location"]


def _text(client, href):
    resp = client.get(href)
    assert resp.status_code == 200, (href, resp.status_code)
    return unescape(resp.get_data(as_text=True))


def _line(page):
    return page.split('class="view-line', 1)[1].split("</section>", 1)[0].split('class="tiles"', 1)[0]


def test_a_saved_view_says_its_name_client_and_filters_until_changed(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    seed_tenant(db, alpha)
    href = _save(client, alpha)
    view_id = db.execute("SELECT id FROM saved_views").fetchone()[0]
    assert href.endswith(f"{FORWARDS}&view={view_id}")
    line = _line(_text(client, href))
    assert "<strong>Leaving us</strong> <span" in line and "Alpha Ltd" in line
    assert "Outside the organisation: Yes" in line and "Rename" in line and "Update" not in line
    # The table's own links keep where the page came from, so a changed view still knows its name.
    assert f"view={view_id}&" in _text(client, href)
    changed = _line(_text(client, f"/tenants/{alpha}/data/mailboxes?view={view_id}&{FORWARDS}&hide=forwarding/mailbox"))
    assert "<strong>Leaving us</strong>, changed" in changed and "1 column hidden" in changed
    assert "Update" in changed and "Save as new" in changed and "Back to saved" in changed
    assert f"?{FORWARDS}&view={view_id}" in changed
    # Every filter off: nothing to save, but still the way back.
    bare = _line(_text(client, f"/tenants/{alpha}/data/mailboxes?view={view_id}"))
    assert "changed" in bare and "every row" in bare and "Back to saved" in bare and "Update" not in bare


def test_update_replaces_the_view_and_rename_keeps_it(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    _save(client, alpha)
    _save(client, alpha, query=FORWARDS + "&hide=forwarding/mailbox")
    rows = db.execute("SELECT id, name, query FROM saved_views").fetchall()
    assert len(rows) == 1 and "hide=" in rows[0]["query"]
    view_id = rows[0]["id"]
    _save(client, alpha, name="Another")
    taken = client.post(f"/views/{view_id}/rename", data={"name": "Another"}, follow_redirects=True)
    assert "already have a view called" in taken.get_data(as_text=True)
    client.post(f"/views/{view_id}/rename", data={"name": "  Mail  going out "})
    assert db.execute("SELECT name FROM saved_views WHERE id = ?", (view_id,)).fetchone()[0] == "Mail going out"


def test_nobody_opens_or_renames_someone_elses_view(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    _save(client, alpha)
    view_id = db.execute("SELECT id FROM saved_views").fetchone()[0]
    client.post("/logout")
    make_user(db, "other", role="analyst", all_tenants=True)
    login(client, "other")
    assert client.post(f"/views/{view_id}/rename", data={"name": "Mine now"}).status_code == 404
    page = _text(client, f"/tenants/{alpha}/data/mailboxes?view={view_id}")
    assert "Leaving us" not in page and "view-line" not in page


def test_the_reports_page_says_what_each_view_does_and_where(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    _save(client, alpha)
    across, one = _text(client, "/reports"), _text(client, f"/reports?tenant={alpha}")
    for page, where in ((across, "All clients"), (one, "Alpha Ltd")):
        views_part = page.split("Your views", 1)[1].split("</section>", 1)[0]
        assert "Leaving us" in views_part and where in views_part and "Outside the organisation: Yes" in views_part
    found = _text(client, f"/reports?q=external+sharing&tenant={alpha}")  # the old name still finds it
    assert "Guests and sharing" in found.split('id="report-results"')[1]


def test_recently_viewed_can_be_cleared(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    client.get(f"/tenants/{alpha}/data/mfa")
    assert "Recently viewed" in _text(client, "/reports")
    assert client.post("/reports/recent/clear", data={"next": "/reports"}).headers["Location"] == "/reports"
    assert "Recently viewed" not in _text(client, "/reports")


def _report(key, columns, rows, flags=()):
    r = DataReport(key, key.title(), "", {"id": 1, "name": "Alpha"}, data_reports.datetime.now(data_reports.UTC))
    r.sections = [Section("People", columns, rows, list(flags))]
    return r


def test_only_filters_the_next_report_can_use_are_kept():
    old = views.View.parse(
        "f=accounts/department:Sales&f=accounts/gap:No+MFA&x=accounts/type:Guest&age=accounts/last-sign-in:gt90"
        "&sort=accounts/gap:asc&hide=accounts/department"
    )
    new = _report("next", ["Name", "Department", "Last sign-in"], [["Ann", "Sales", "2026-01-02"], ["Bob", "HR", ""]])
    kept, dropped = views.carry(old, new)
    assert kept.query() == "f=people%2Fdepartment%3ASales&age=people%2Flast-sign-in%3Agt90"
    assert views.filter_words(dropped) == ["Gap: No MFA", "Type: not Guest"]
    # A value nobody there has would open an empty table, so it stays behind.
    kept, dropped = views.carry(old, _report("next", ["Name", "Department"], [["Bob", "HR"]]))
    assert not kept and "Department: Sales" in views.filter_words(dropped)


def test_changing_report_names_the_filters_left_behind(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    seed_tenant(db, alpha)
    page = _text(client, f"/tenants/{alpha}/data/mailboxes?{FORWARDS}")
    assert "was=mailboxes?f%3Dforwarding" in page or "was=mailboxes%3Ff%3Dforwarding" in page
    page = _text(client, f"/tenants/{alpha}/data/mfa?was=mailboxes%3F{FORWARDS.replace('%', '%25')}")
    note = page.split('class="carried', 1)[1].split("</p>", 1)[0]
    assert "Not kept" in note and "Outside the organisation: Yes" in note and "Back to Mail forwarding" in note
    assert f"/tenants/{alpha}/data/mailboxes?{FORWARDS}" in note
    assert "carried" not in _text(client, f"/tenants/{alpha}/data/mfa?was=nothing%3Ff%3Da/b:c")
