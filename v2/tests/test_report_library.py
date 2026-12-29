"""The report library page, table views (filter, columns, sort, saved views) and headline links."""

from __future__ import annotations

import csv
import io
import re
from datetime import UTC, datetime
from html import unescape

from openpyxl import load_workbook

from officesentry import roles, tenant_groups, text
from officesentry.reports import data_reports, designs, library, registry, rollups, views
from officesentry.reports.data_reports import DataReport, Many, Rows, Section
from tests import auditdata, azuredata, domaindata
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime(2026, 10, 3, tzinfo=UTC)


def sample() -> DataReport:
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    people = Section("People", ["Name", "Roles", "Last sign-in", "Size"])
    people.add(["Ann", ["Global Administrator", "Exchange Administrator"], "2026-09-30", "2.0 GB"], "high")
    people.add(["Bob", ["Exchange Administrator"], "2026-01-02", "900.0 MB"])
    people.add(["Cara", [], "Never", "10.0 GB"], "medium")
    people.add(["Dev", ["Global Administrator"], "2025-06-01", ""], "low")
    report.sections = [people, Section("Other", ["Setting", "Value"], rows=[["A", "B"]], flags=[None])]
    return report


def names(report: DataReport) -> list[str]:
    return [r[0] for r in report.sections[0].rows]


def test_view_round_trips_through_the_query_string():
    q = "f=people/roles:Global+Administrator&age=people/last-sign-in:gt90&hide=people/size&sort=people/name:desc"
    view = views.View.parse(q)
    assert views.View.parse(view.query()).params() == view.params()
    assert view.filters == {("people", "roles"): ["Global Administrator"]}
    assert view.ages == {("people", "last-sign-in"): "gt90"}
    # Junk is ignored rather than failing.
    assert not views.View.parse("f=../x:1&age=a/b:forever&sort=a/b:sideways&hide=Bad Slug/x&other=1")


def test_filters_match_list_items_dates_and_flags():
    report = sample()
    pick = lambda q: names(views.apply(report, views.View.parse(q)))  # noqa: E731
    assert pick("f=people/roles:Global+Administrator") == ["Ann", "Dev"]  # each item of a list cell
    assert pick("f=people/roles:Global+Administrator&f=people/roles:Exchange+Administrator") == ["Ann", "Bob", "Dev"]
    assert pick("f=people/roles:") == ["Cara"]  # blank
    assert pick("age=people/last-sign-in:gt90") == ["Bob", "Dev"]
    assert pick("age=people/last-sign-in:lt30") == ["Ann"]
    assert pick("age=people/last-sign-in:none") == ["Cara"]
    assert pick("f=people/flag:high&f=people/flag:medium") == ["Ann", "Cara"]
    assert pick("f=people/flag:none") == ["Bob"]
    assert pick("f=people/roles:Global+Administrator&age=people/last-sign-in:gt90") == ["Dev"]  # AND across columns


def test_sort_and_hidden_columns():
    report = sample()
    out = views.apply(report, views.View.parse("sort=people/size:desc&hide=people/roles"))
    assert names(out) == ["Cara", "Ann", "Bob", "Dev"]  # sizes as bytes, blank last
    assert out.sections[0].columns == ["Name", "Last sign-in", "Size"]
    assert names(views.apply(report, views.View.parse("sort=people/flag:asc"))) == ["Ann", "Cara", "Dev", "Bob"]
    # The other table is untouched, and every column can't be hidden.
    out = views.apply(report, views.View.parse("hide=other/setting&hide=other/value"))
    assert out.sections[1].columns == ["Setting"]
    assert out.filtered == ["Other: 1 of 1 rows, 2 columns hidden."]


def test_moved_columns_hold_on_the_page_in_downloads_and_as_the_report_changes():
    report = sample()
    out = views.apply(report, views.View.parse("order=people:last-sign-in.name&sort=people/size:desc"))
    # Named columns first; the rest follow their usual neighbours. The rows and their sort move with them.
    assert out.sections[0].columns == ["Last sign-in", "Size", "Name", "Roles"]
    assert out.sections[0].rows[0][:3] == ["Never", "10.0 GB", "Cara"] and out.sections[0].flags[0] == "medium"
    assert out.sections[1].columns == ["Setting", "Value"] and out.filtered == []
    # An order naming a column the report no longer has, or saved before a new one, still opens.
    old = views.View.parse("order=people:gone.size.name.roles&order=people2:x&order=../x:name")
    assert views.apply(report, old).sections[0].columns == ["Size", "Name", "Roles", "Last sign-in"]
    assert views.View.parse(old.query()).params() == old.params() and views.View.parse("order=people:name")

    tv = views.table_view(report, 0, views.View.parse("order=people:name.size&hide=people/roles"), "/x")
    # The menu lists every column in the table's order, and a move steps over the hidden one.
    assert [c.name for c in tv.columns] == ["Name", "Roles", "Last sign-in", "Size"] and not tv.default_order_href
    tv = views.table_view(report, 0, views.View.parse("hide=people/roles"), "/x")
    seen = {c.name: c for c in tv.columns}
    assert not seen["Name"].earlier_href and not seen["Size"].later_href and not seen["Roles"].later_href
    moved = views.View.parse(seen["Last sign-in"].earlier_href.partition("?")[2].partition("#")[0])
    after = views.table_view(report, 0, moved, "/x")
    assert [c.name for c in after.visible] == ["Last sign-in", "Name", "Size"]
    assert [cells[0] for cells, _ in after.rows][:2] == ["2026-09-30", "2026-01-02"]
    assert after.default_order_href == "/x?hide=people%2Froles#t-people" and after.chosen
    # Moving it back leaves no order behind, so the view is the one there was before.
    back = {c.name: c for c in after.columns}["Last sign-in"].later_href
    assert back == "/x?hide=people%2Froles#t-people"


def test_showing_the_rows_to_review_keeps_the_rest_of_the_view():
    report = sample()
    view = views.View.parse("x=people/roles:&top=people:10&omit=other&order=people:size&sort=people/name:asc")
    tv = views.table_view(report, 0, view, "")
    kept = views.View.parse(tv.flagged_href.partition("?")[2].partition("#")[0])
    assert kept.filters.pop(("people", "flag")) and kept.params() == view.params()


def test_changes_sort_as_numbers_and_names_without_accents_or_case():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    sites = Section("Sites", ["Site", "30-day change", "Share"])
    for row in (
        ["Ola", "+7.7 GB", "+4.6%"],
        ["Zoe", "+21.1 GB", "-1.5%"],
        ["Émile", "+936.7 MB", "No change"],
        ["ana", "No change", "+10%"],
        ["Åsa", "\u22121.2 GB", ""],
        ["Nan", "", "+0.5%"],
    ):
        sites.add(row)
    report.sections = [sites]

    def column(query: str, i: int) -> list:
        return [r[i] for r in views.apply(report, views.View.parse(query)).sections[0].rows]

    assert column("sort=sites/30-day-change:desc", 1) == [
        "+21.1 GB",
        "+7.7 GB",
        "+936.7 MB",
        "No change",
        "\u22121.2 GB",
        "",
    ]
    assert column("sort=sites/share:desc", 2) == ["+10%", "+4.6%", "+0.5%", "No change", "-1.5%", ""]
    assert column("sort=sites/site:asc", 0) == ["ana", "Åsa", "Émile", "Nan", "Ola", "Zoe"]  # "Nan" isn't a number
    tv = views.table_view(report, 0, views.View(), "/p")
    assert [c.kind for c in tv.columns] == ["text", "num", "num"]
    assert tv.columns[1].sort_href.endswith("sort=sites%2F30-day-change%3Adesc#t-sites")  # largest first
    assert [views.sort_key(v) for v in ("inf", "1e3", "1_000", "+2.2", "-3", "1,024")] == [
        "inf",
        "1e3",
        "1_000",
        2.2,
        -3.0,
        1024.0,
    ]
    assert sorted(["Zoe", "Émile", "eve", "Åsa", "ana"], key=text.fold) == ["ana", "Åsa", "Émile", "eve", "Zoe"]


def test_optional_columns_start_hidden_on_the_page_only():
    """A wide report's optional columns wait under Columns; downloads, and a filter by one, still have them."""
    report = sample()
    report.sections[0].optional = ("Roles", "Size")
    tv = views.table_view(report, 0, views.View(), "/p")
    assert [c.name for c in tv.visible] == ["Name", "Last sign-in"]
    assert tv.hidden_count == 2 and not tv.chosen  # the button counts them but isn't highlighted
    assert [len(cells) for cells, _ in tv.rows] == [2, 2, 2, 2]
    assert (
        views.apply(report, views.View.parse("sort=people/name:asc")).sections[0].columns
        == sample().sections[0].columns
    )  # downloads keep every column

    by = {c.slug: c for c in tv.columns}
    assert by["size"].toggle_href == "/p?show=people%2Fsize#t-people"
    shown = views.table_view(report, 0, views.View.parse("show=people/size"), "/p")
    assert [c.name for c in shown.visible] == ["Name", "Last sign-in", "Size"] and shown.chosen
    assert {c.slug: c for c in shown.columns}["size"].toggle_href == "/p#t-people"  # and hidden again
    everything = views.table_view(report, 0, views.View.parse(tv.show_all_href.split("?")[1].split("#")[0]), "/p")
    assert everything.hidden_count == 0

    # Filtering by one shows it; hiding it then hides it outright, and the filter stays.
    filtered = views.table_view(report, 0, views.View.parse("f=people/roles:Global+Administrator"), "/p")
    assert "Roles" in [c.name for c in filtered.visible]
    roles = {c.slug: c for c in filtered.columns}["roles"]
    hidden = views.View.parse(roles.toggle_href.split("?")[1].split("#")[0])
    assert hidden.hidden == [("people", "roles")] and hidden.filters
    assert "Roles" not in [c.name for c in views.table_view(report, 0, hidden, "/p").visible]


def test_table_view_offers_values_and_presets():
    tv = views.table_view(sample(), 0, views.View.parse("f=people/roles:Exchange+Administrator"), "/p")
    by = {c.slug: c for c in tv.columns}
    assert [o.label for o in by["roles"].options] == ["Exchange Administrator", "Global Administrator", "Blank"]
    assert [o.count for o in by["roles"].options] == [2, 2, 1]
    assert by["roles"].options[0].active and by["roles"].filtered
    assert by["name"].options == []  # every value is different: nothing to filter by
    assert [o.label for o in by["last-sign-in"].options] == [
        "In the last 30 days",
        "Older than 30 days",
        "Older than 90 days",
        "Older than 180 days",
        "Older than a year",
        "Never or blank",
    ]
    assert [o.label for o in tv.flag.options] == ["To review", "High", "Medium", "Low", "No flag"]
    assert [c.label for c in tv.chips] == ["Roles: Exchange Administrator"]
    assert tv.chips[0].href == "/p#t-people"  # removing the only filter
    assert [r[0][0] for r in tv.rows] == ["Ann", "Bob"]
    assert tv.columns[0].sort_href == "/p?f=people%2Froles%3AExchange+Administrator&sort=people%2Fname%3Aasc#t-people"


def test_many_cells_still_read_as_text():
    cell = data_reports._cell(["a", "b"])
    assert isinstance(cell, Many) and cell == "a, b" and cell.parts == ("a", "b")


def test_headline_links_point_at_rows():
    report = sample()
    admins = Rows("People", {"Roles": "Global Administrator"})
    report.highlights = [
        data_reports.Highlight("Global admins", 2, rows=admins),
        data_reports.Highlight("To review", 2, rows=Rows("People", flagged=True)),
        data_reports.Highlight("People", 4),
        data_reports.Highlight("Missing", 1, rows=Rows("Nope")),
        data_reports.Highlight("Plain", 1),
    ]
    links = views.headline_links(report, "/r")["highlights"]
    assert links[0] == "/r?f=people%2Froles%3AGlobal+Administrator#t-people"
    assert links[1] == "/r?f=people%2Fflag%3Ahigh&f=people%2Fflag%3Amedium#t-people"
    assert links[2] == "/r#t-people"  # named like a table
    assert links[3:] == ["", ""]
    assert views.flagged_link(report, "/r") == "/r?f=people%2Fflag%3Ahigh&f=people%2Fflag%3Amedium#t-people"


def test_every_seeded_headline_link_opens_a_table(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    linked = 0
    for key in data_reports.REPORTS:
        report = data_reports.build(db, tenant, key)
        path = f"/tenants/{alpha}/data/{key}"
        anchors = {f"t-{s}" for s in views.table_slugs(report)}
        for href in sum(views.headline_links(report, path).values(), []):
            if not href:
                continue
            linked += 1
            assert href.split("#")[1] in anchors, (key, href)
            page = client.get(href.split("#")[0], follow_redirects=True)  # to the page that shows it
            assert page.status_code == 200, href
            assert f'id="{href.split("#")[1]}"' in page.get_data(as_text=True), href
    assert linked >= 40


# Figures that count rows, so each opens exactly the rows it counted. (Others name a setting, or count something
# their table sums, like devices per Windows release.)
COUNTS_ROWS = {
    "admin-activity": ("Changes to review in 30 days", "Admin changes", "People and apps making changes"),
    "apps": ("Third-party apps", "Apps to review", "Credentials expiring", "Every credential expired"),
    "conditional-access": ("Policies on", "No policy requires MFA", "Legacy sign-in allowed"),
    "guests": ("Guests", "Guests to review"),
    "tenant-settings": ("Not as recommended",),
    "domains": ("Domains checked", "Domains to fix", "DMARC not enforced", "DKIM not signing"),
    "groups": ("Teams and groups", "Teams and groups without an owner", "Only one owner"),
    "devices": ("Managed devices", "Not compliant", "Not encrypted", "Not checking in"),
    "hybrid": ("Federated domains",),
    "mfa": ("No MFA at all", "MFA not required", "Required, not set up", "Admins with a gap"),
    "admins": ("Admins without MFA",),
    "auth-methods": ("Password never expires",),
}


def test_headline_figures_count_the_rows_they_open(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    for key, labels in COUNTS_ROWS.items():
        report = data_reports.build(db, tenant, key)
        tiles = {t.label: t for t in report.tiles + report.highlights}
        assert set(labels) <= set(tiles), (key, list(tiles))
        for label in labels:
            view, _anchor = views.rows_view(report, tiles[label].rows)
            section = next(s for s in report.sections if s.title == tiles[label].rows.table)
            table = views.table_slugs(report)[report.sections.index(section)]
            shown = views._matching_rows(section, table, view, report.generated_at.date())
            assert len(shown) == tiles[label].value, (key, label)


def test_a_figure_that_opens_a_different_number_of_rows_says_what_they_are(db, two_tenants):
    """A figure that adds a column up (messages per domain) can't match its rows, so it says how they're listed. One
    that says how many rows it opens beside the figure ("4 reports have nothing to show") is clear already."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    unsaid, checked = [], 0
    for key in data_reports.REPORTS:
        report = data_reports.build(db, tenant, key)
        titles = {s.title: s for s in report.sections}
        slugs = dict(zip(titles, views.table_slugs(report), strict=True))
        for item in report.tiles + report.highlights:
            rows = item.rows or (data_reports.Rows(item.label) if item.label in titles else None)
            figure = re.match(r"[+-]?[\d,]+", str(item.value))
            # Shares, money and sizes aren't counts, and don't read as one.
            if (
                not rows
                or rows.table not in titles
                or not figure
                or re.search(r"[%£$€.]|[KMGT]?B\b|bytes|day", str(item.value))
            ):
                continue
            checked += 1
            view, _anchor = views.rows_view(report, rows)
            shown = views._matching_rows(titles[rows.table], slugs[rows.table], view, report.generated_at.date())
            said = {int(n.replace(",", "")) for n in re.findall(r"\d[\d,]*", f"{figure[0]} {item.foot}")}
            if len(shown) not in said and not rows.by:
                unsaid.append((key, item.label, item.value, item.foot, len(shown)))
    assert not unsaid, unsaid
    assert checked > 100


def test_every_report_has_headline_figures(db, two_tenants):
    """All clients compares a report's headline figures, so a report without them only counts table rows."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    missing = []
    for key in data_reports.REPORTS:
        report = data_reports.build(db, tenant, key)
        if not report.unavailable and not report.tiles and not report.highlights:
            missing.append(key)
    assert not missing


def test_report_page_filters_hides_and_downloads_the_same_rows(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/data/mailboxes"
    page = client.get(base).get_data(as_text=True)
    assert 'id="filter-forwarding"' in page and "Show only rows where" in page
    q = "f=forwarding/outside-the-organisation:Yes&hide=forwarding/keeps-a-copy"
    page = unescape(client.get(f"{base}?{q}").get_data(as_text=True))
    assert "2 of 3" in page and "Outside the organisation: Yes" in page and "Show all 3" in page
    table = page[page.index('id="tbl-forwarding"') :]
    table = table[: table.index("</table>")]
    assert "Keeps a copy" not in table and table.count("<tr") == 3  # header + two rows
    pdf = page[page.index(f'action="/tenants/{alpha}/data/mailboxes.pdf"') :]
    for name, value in (part.split("=") for part in q.split("&")):
        assert f'<input type="hidden" name="{name}" value="{value}">' in pdf[: pdf.index("</form>")]
    body = client.get(f"{base}.csv?section=1&{q}").get_data(as_text=True).lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(body)))
    assert rows[0] == ["Flag", "Mailbox", "Forwards to", "Set by", "Outside the organisation", "Reaches outside"]
    assert len(rows) == 3 and all(r[4] == "Yes" for r in rows[1:])
    wb = load_workbook(io.BytesIO(client.get(f"{base}.xlsx?{q}").data))
    assert wb["Forwarding"].max_row == 3
    assert any("Filtered view" == r[0] for r in wb["Summary"].iter_rows(values_only=True))
    # A filter that matches nothing says so and offers the way back.
    page = client.get(f"{base}?f=forwarding/set-by:Nobody").get_data(as_text=True)
    assert "No rows match this filter" in page and "Show all 3" in page


def test_a_wide_report_opens_on_its_default_columns(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/data/all-users"
    page = unescape(client.get(base).get_data(as_text=True))
    table = page[page.index('id="tbl-every-account"') :]
    table = table[: table.index("</thead>")]
    assert "Department" in table and "Job title" not in table and "Created" not in table
    assert "Downloads also include the columns hidden to fit the page." in page and ">7/18<" in page
    body = client.get(f"{base}.csv?section=1").get_data(as_text=True).lstrip("﻿")
    assert "Job title" in body.splitlines()[0]  # the download has every column
    page = unescape(client.get(f"{base}?show=every-account/job-title").get_data(as_text=True))
    table = page[page.index('id="tbl-every-account"') :]
    assert "Job title" in table[: table.index("</thead>")]


def test_saved_views(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    make_user(db, "other", role="analyst", all_tenants=True)
    login(client, "admin")
    q = "f=forwarding/outside-the-organisation:Yes"
    resp = client.post("/reports/mailboxes/views", data={"name": "  Leaving us  ", "query": q, "tenant_id": alpha})
    assert resp.status_code == 302 and resp.headers["Location"].endswith(
        f"/tenants/{alpha}/data/mailboxes?f=forwarding%2Foutside-the-organisation%3AYes&view=1"
    )
    row = db.execute("SELECT * FROM saved_views").fetchone()
    assert row["name"] == "Leaving us" and row["report_key"] == "mailboxes"
    # Saving the same name again replaces it; an empty view or unknown report isn't saved.
    client.post(
        "/reports/mailboxes/views",
        data={"name": "Leaving us", "query": q + "&sort=forwarding/mailbox:desc", "tenant_id": alpha},
    )
    assert db.execute("SELECT COUNT(*) FROM saved_views").fetchone()[0] == 1
    client.post("/reports/mailboxes/views", data={"name": "Empty", "query": "bogus=1", "tenant_id": alpha})
    assert client.post("/reports/nope/views", data={"name": "x", "query": q, "tenant_id": alpha}).status_code == 404
    assert db.execute("SELECT COUNT(*) FROM saved_views").fetchone()[0] == 1
    # It's offered on the report, and in the library for any tenant.
    assert "Leaving us" in client.get(f"/tenants/{alpha}/data/mailboxes").get_data(as_text=True)
    assert "Leaving us" in client.get(f"/reports?tenant={bravo}").get_data(as_text=True)
    view_id = db.execute("SELECT id FROM saved_views").fetchone()[0]
    # Only its owner can delete it, and "next" can't leave the portal.
    client.post("/logout")
    login(client, "other")
    assert "Leaving us" not in client.get(f"/tenants/{alpha}/data/mailboxes").get_data(as_text=True)
    assert client.post(f"/views/{view_id}/delete").status_code == 404
    client.post("/logout")
    login(client, "admin")
    resp = client.post(f"/views/{view_id}/delete", data={"next": "//evil.example/x"})
    assert resp.status_code == 302 and resp.headers["Location"] == "/reports"
    assert db.execute("SELECT COUNT(*) FROM saved_views").fetchone()[0] == 0
    # The same check as after sign-in: backslashes and control characters (which browsers drop) are refused too.
    uid = db.execute("SELECT id FROM users WHERE username = 'admin'").fetchone()[0]
    for target in ("/\\evil.example/path", "/\t/evil.example"):
        vid = db.execute(
            "INSERT INTO saved_views (user_id, report_key, name, query, created_at)"
            " VALUES (?, 'mailboxes', ?, 'a', 'now')",
            (uid, target),
        ).lastrowid
        resp = client.post(f"/views/{vid}/delete", data={"next": target})
        assert resp.headers["Location"] == "/reports", target


def test_saved_view_needs_a_tenant_the_user_can_see(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    data = {"name": "x", "query": "f=forwarding/set-by:x", "tenant_id": bravo}
    assert client.post("/reports/mailboxes/views", data=data).status_code == 404


def test_library_lists_every_report_by_area_and_use(client, db, vault, two_tenants):
    alpha, bravo = two_tenants
    auditdata.everywhere(db, vault)  # the add-on's report too
    azuredata.everywhere(db)  # and Azure's
    domaindata.switch_on(db)  # and domain names
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/reports").get_data(as_text=True)
    for key, (title, *_rest) in data_reports.REPORTS.items():
        d = registry.DECLARED[key]  # one on another's page is named there, and found by its old name
        assert (f'href="/across/{key}"' in page) == (not d.part_of), key
        assert (d.heading or unescape(title)).lower() in unescape(page).lower()
    assert "Alpha Ltd" in page and "Bravo Inc" in page and "App connection" in page  # search finds these too
    listed = [key for key in data_reports.REPORTS if registry.main_of(key) == key]
    assert library.count() == len(listed) + len(library.SUMMARIES)
    page = client.get(f"/reports?tenant={alpha}&use=offboarding").get_data(as_text=True)
    assert f'href="/tenants/{alpha}/data/inactive"' in page and f'href="/tenants/{alpha}/data/domains"' not in page
    assert 'href="/across/inactive"' in page  # the same report across every tenant
    for use in library.USES:  # every use names reports that exist
        assert all(k in data_reports.REPORTS or k in dict((s[0], s) for s in library.SUMMARIES) for k in use.reports)


def test_library_lists_custom_reports_and_saved_views(client, db, two_tenants):
    """Custom reports and the person's saved views sit at the top of the Reports page, for one client or
    across all of them (a custom report then opens on the first client; a view on Every row)."""
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/reports").get_data(as_text=True)
    assert "New custom report" in page and 'href="/reporting/designs"' in page and "Your views" not in page
    did = designs.create(db, "Board pack", "admin", designs.STARTERS["executive"][2], "For the board")
    client.post(
        "/reports/mailboxes/views",
        data={"name": "Leaving us", "query": "f=forwarding/outside-the-organisation:Yes", "tenant_id": alpha},
    )
    query = "f=forwarding%2Foutside-the-organisation%3AYes"
    page = client.get("/reports").get_data(as_text=True)
    assert f'href="/tenants/{alpha}/designs/{did}"' in page and "For the board" in page and "Not sent yet" in page
    assert f'href="/reporting/designs/{did}?tenant={alpha}"' in page  # Edit
    assert f'href="/across/mailboxes/rows?{query}&amp;view=' in page and "Leaving us" in page
    page = client.get(f"/reports?tenant={bravo}").get_data(as_text=True)
    assert f'href="/tenants/{bravo}/designs/{did}"' in page
    assert f'href="/tenants/{bravo}/data/mailboxes?{query}&amp;view=' in page
    assert "Board pack" not in client.get(f"/reports?tenant={bravo}&use=offboarding").get_data(as_text=True)
    # Someone who can't make one (an auditor) still finds the ones there are; a client account sees none.
    uid = make_user(db, "auditor", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (roles.by_key(db, "auditor").id, uid))
    client.post("/logout")
    login(client, "auditor")
    page = client.get("/reports").get_data(as_text=True)
    assert "Board pack" in page and "New custom report" not in page and f"/reporting/designs/{did}" not in page
    client.post("/logout")
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = client.get("/reports").get_data(as_text=True)
    assert "Board pack" not in page and "Custom reports" not in page and "/reporting/designs" not in page


def test_library_for_a_client_shows_only_their_tenant(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = client.get(f"/reports?tenant={bravo}").get_data(as_text=True)
    assert "Bravo Inc" not in page and f"/tenants/{bravo}/" not in page
    assert f'href="/tenants/{alpha}/data/mfa"' in page
    assert "/across/" not in page and "App connection" not in page


def test_rollup_figures_open_the_tenant_rows(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    tenants = db.execute("SELECT * FROM tenants").fetchall()
    data = rollups.build(db, tenants, "mailboxes")
    row = next(r for r in data.rows if r.tenant["id"] == alpha)
    assert row.links["c:Forwarding outside"] == (
        "mailboxes",
        "?f=forwarding%2Fflag%3Amedium#t-forwarding",  # active forwards outside, which the default policy blocks
    )
    page = unescape(client.get("/across/mailboxes").get_data(as_text=True))
    assert f'href="/tenants/{alpha}/data/mailboxes?f=forwarding%2Fflag%3Amedium#t-forwarding"' in page
    page = client.get("/").get_data(as_text=True)
    # Inactive accounts counts members and guests, so it opens the report's top, above both tables.
    assert re.search(rf'href="/tenants/{alpha}/data/inactive"', page)


def test_no_filter_with_only_one_choice():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    s = Section("All high", ["Name", "Kind"])
    s.add(["Ann", "User"], "high")
    s.add(["Bob", "User"], "high")
    report.sections = [s]
    tv = views.table_view(report, 0, views.View(), "/p")
    assert tv.flag is not None and tv.flag.options == [] and tv.filters == [] and tv.flagged_href == ""


def test_numbers_are_for_sorting_not_filtering():
    """A column of numbers or sizes gets no value filter unless its section asks for one, and then (or once a
    value is picked) its values are offered smallest first, not as text."""
    report = sample()
    size = {c.slug: c for c in views.table_view(report, 0, views.View(), "/p").columns}["size"]
    assert size.kind == "num" and size.options == []
    report.sections[0].filter_columns = ("Size",)
    size = {c.slug: c for c in views.table_view(report, 0, views.View(), "/p").columns}["size"]
    assert [o.label for o in size.options] == ["900.0 MB", "2.0 GB", "10.0 GB", "Blank"]
    picked = views.table_view(sample(), 0, views.View.parse("f=people/size:2.0+GB"), "/p")
    size = {c.slug: c for c in picked.columns}["size"]
    assert [o.label for o in size.options] == ["900.0 MB", "2.0 GB", "10.0 GB", "Blank"] and size.options[1].active


def test_under_one_percent_is_a_small_number():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    s = Section("Sites", ["Site", "Share"])
    for row in (["A", "6%"], ["B", "Under 1%"], ["C", "12%"], ["D", "1%"]):
        s.add(row)
    report.sections = [s]
    assert views.table_view(report, 0, views.View(), "/p").columns[1].kind == "num"
    assert names(views.apply(report, views.View.parse("sort=sites/share:asc"))) == ["B", "D", "A", "C"]


def test_a_date_column_keeps_its_presets_however_many_never_signed_in():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    s = Section("People", ["Name", "Last sign-in"])
    for name, when in (("Ann", "Never"), ("Bob", "Never"), ("Cara", "Never"), ("Dev", "2026-09-30")):
        s.add([name, when])
    report.sections = [s]
    col = views.table_view(report, 0, views.View(), "/p").columns[1]
    assert col.kind == "date"
    assert [(o.label, o.count) for o in col.options] == [("In the last 30 days", 1), ("Never or blank", 3)]
    assert names(views.apply(report, views.View.parse("age=people/last-sign-in:none"))) == ["Ann", "Bob", "Cara"]


def _coverage() -> Section:
    s = Section("Coverage", ["Name", "Method", "Count", "Policy", "State", "What it means", "Why"])
    s.add(["Ann", "App", 1, "P1", "On", "Covered by a policy", "Admin"], "high", key="u1")
    s.add(["Bob", "SMS", 2, "P2", "Off", "Covered by a policy", ""], None, key="u2")
    s.add(["Cara", "App", 3, "P1", "On", "Covered by a policy", "Guest"], None, key="u3")
    return s


def test_a_note_the_same_under_every_row_is_said_once():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    report.sections = [_coverage()]
    tv = views.table_view(report, 0, views.View(), "/p")
    assert tv.notes == [5, 6]
    assert tv.repeated == [5] and tv.said_once == [("What it means", "Covered by a policy")]
    # One row keeps its note under it, and downloads keep the column.
    assert views.table_view(report, 0, views.View.parse("f=coverage/name:Ann"), "/p").repeated == []
    assert views.apply(report, views.View()).sections[0].columns == report.sections[0].columns


def test_the_page_says_a_repeated_note_once_and_marks_rows_with_their_keys(client, db, two_tenants, monkeypatch):
    def builder(snap, now, report):
        report.sections = [_coverage()]

    monkeypatch.setitem(data_reports.REPORTS, "coverage-test", ("Coverage test", "Test", (), builder))
    alpha, _ = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/coverage-test").get_data(as_text=True)
    table = page.split('id="t-coverage"')[1]
    assert table.count("Covered by a policy") == 1
    assert '<p class="intro note-once"><strong>What it means:</strong> Covered by a policy</p>' in table
    assert "<strong>Why:</strong> Admin" in table  # a note that differs stays under its row
    assert 'data-key="u1"' in table and 'data-key="u2"' in table


def test_library_names_the_clients_its_reports_cover(client, db, two_tenants):
    """One client: the page is about that client, with nothing to compare. Several: the group picked on the
    Clients page is named, so a report found here never quietly covers more clients than were being looked at."""
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/reports").get_data(as_text=True)
    assert ", for one client or across all 2." in page and '<option value="" selected>All clients</option>' in page
    group = tenant_groups.create(db, {"name": "Gold", "category": "", "description": ""}, "admin")
    tenant_groups.set_members(db, group, {alpha})
    page = client.get(f"/reports?group={group}", follow_redirects=True).get_data(as_text=True)
    assert "across the 1 client in Gold." in page and '<option value="" selected>Gold (1 client)</option>' in page
    assert "All clients</a>" not in client.get(f"/reports?tenant={bravo}").get_data(as_text=True)
    client.post("/logout")
    make_user(db, "one", role="analyst", tenants=[bravo])
    login(client, "one")
    page = client.get("/reports").get_data(as_text=True)
    assert re.search(r"\d+ reports for Bravo Inc\.", page) and "Show for" not in page
    assert f'href="/tenants/{bravo}/data/mfa"' in page and 'href="/across/mfa"' not in page
