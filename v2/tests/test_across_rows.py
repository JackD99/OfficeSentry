"""All tenants: every row of a detail report table, totals on the rollup, and the checks matrix."""

from __future__ import annotations

import csv
import io
import re
from dataclasses import replace
from datetime import UTC, datetime

import pytest
from flask import g
from openpyxl import load_workbook

from officesentry import findings
from officesentry.reports import data_reports, registry, rollups, views
from officesentry.reports.data_reports import Section
from officesentry.reports.identity_reports import Money
from officesentry.web.across import last_read
from officesentry.web.filters import fraction_columns, table_fit
from tests.conftest import login, make_user
from tests.seed import seed_tenant


def _csv(body: bytes) -> list[list[str]]:
    return list(csv.reader(io.StringIO(body.decode("utf-8-sig"))))


@pytest.fixture
def widgets(monkeypatch):
    """A detail report whose rows name their tenant: two widgets each, one flagged."""

    def builder(snap, now, report):
        name = snap.tenant["name"].split()[0]
        s = Section("Widgets", ["Widget", "State", "Count"])
        s.add([f"{name} w1", "ok", 1])
        s.add([f"{name} w2", "bad", 2], "high")
        report.sections = [s, Section("Settings", ["Setting", "Value"], rows=[["x", name]], flags=[None])]
        report.highlights = [
            data_reports.Highlight("Widgets", len(s.rows)),
            data_reports.Highlight("Saving / month", Money(10.5, "GBP")),
            data_reports.Highlight("Widget score", 7),
        ]

    monkeypatch.setitem(data_reports.REPORTS, "widgets", ("Widgets", "Test widgets", (), builder))
    declared = replace(registry.DECLARED["mfa"], key="widgets", title="Widgets", builder=builder, draws_on=())
    monkeypatch.setitem(registry.DECLARED, "widgets", declared)
    return "widgets"


def _tenants(db):
    return db.execute("SELECT * FROM tenants ORDER BY name").fetchall()


# -- Every row -------------------------------------------------------------------------


def test_all_rows_stacks_each_tenants_rows_with_a_tenant_column(db, two_tenants, widgets):
    data = rollups.all_rows(db, _tenants(db), "widgets", href=lambda t: f"/tenants/{t['id']}/data/widgets")
    widgets_table = data.report.sections[0]
    assert widgets_table.columns == ["Client", "Widget", "State", "Count"]
    assert [r[:2] for r in widgets_table.rows] == [
        ["Alpha Ltd", "Alpha w1"],
        ["Alpha Ltd", "Alpha w2"],
        ["Bravo Inc", "Bravo w1"],
        ["Bravo Inc", "Bravo w2"],
    ]
    assert widgets_table.flags == [None, "high", None, "high"]
    assert widgets_table.rows[0][0].page_href.endswith("/data/widgets#t-widgets")  # opens the tenant's own table
    assert data.report.sections[1].rows == [["Alpha Ltd", "x", "Alpha"], ["Bravo Inc", "x", "Bravo"]]
    assert not data.truncated("Widgets")


def test_every_row_leaves_out_what_the_client_column_has_no_room_for(client, db, two_tenants, widgets, monkeypatch):
    """A column a table names in optional_across starts under Columns on Every row only: the tenant's own page
    has the room the Client column takes, and downloads keep it."""
    builder = data_reports.REPORTS["widgets"][3]

    def narrower(snap, now, report):
        builder(snap, now, report)
        report.sections[0].optional_across = ("Count",)

    monkeypatch.setitem(data_reports.REPORTS, "widgets", ("Widgets", "Test widgets", (), narrower))
    data = rollups.all_rows(db, _tenants(db), "widgets")
    assert data.report.sections[0].optional == ("Count",)
    make_user(db, "admin")
    login(client, "admin")
    alpha = _tenants(db)[0]["id"]
    rows = client.get("/across/widgets/rows/widgets").get_data(as_text=True)
    own = client.get(f"/tenants/{alpha}/data/widgets").get_data(as_text=True)
    assert ">Count<" not in rows.split("<thead>", 1)[1].split("</thead>", 1)[0]
    assert ">Count<" in own.split("<thead>", 1)[1].split("</thead>", 1)[0]
    assert "Count" in _csv(client.get("/across/widgets/rows/widgets.csv").data)[0]


def test_all_rows_caps_the_rows_and_says_so(client, db, two_tenants, widgets, monkeypatch):
    monkeypatch.setattr(rollups, "MAX_ROWS", 3)
    data = rollups.all_rows(db, _tenants(db), "widgets")
    assert len(data.report.sections[0].rows) == 4  # stacked in full; the cap is after filter and sort
    table = rollups.one_table(data, "Widgets")
    assert len(table.sections[0].rows) == 3 and "first 3 of 4 matching rows" in table.notice
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets/rows/widgets").get_data(as_text=True)
    assert "Only the first 3 of 4 rows are here." in page
    csv_body = client.get("/across/widgets/rows/widgets.csv").data.decode("utf-8-sig")
    assert csv_body.startswith("Only the first 3 of 4 matching rows")


def test_across_rows_filter_before_the_cap(client, db, two_tenants, widgets, monkeypatch):
    """A match on the last client must survive the cap: filter the full stack, then keep the first rows."""
    monkeypatch.setattr(rollups, "MAX_ROWS", 3)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets/rows/widgets?f=widgets/state:bad").get_data(as_text=True)
    assert "Alpha w2" in page and "Bravo w2" in page and "Alpha w1" not in page
    rows = _csv(client.get("/across/widgets/rows/widgets.csv?f=widgets/state:bad").data)
    assert [r[2] for r in rows[1:]] == ["Alpha w2", "Bravo w2"]


def test_rows_page_shows_every_tenant_and_applies_filters(client, db, two_tenants, widgets):
    make_user(db, "admin")
    login(client, "admin")
    resp = client.get("/across/widgets/rows?f=widgets/state:bad")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/across/widgets/rows/widgets?f=widgets%2Fstate%3Abad")
    assert client.get("/across/widgets/rows?table=settings").headers["Location"].endswith("/rows/settings")
    page = client.get("/across/widgets/rows/widgets").get_data(as_text=True)
    assert ">Client</a>" in page and "Every row" in page
    assert all(w in page for w in ("Alpha w1", "Alpha w2", "Bravo w1", "Bravo w2"))
    page = client.get("/across/widgets/rows/widgets?f=widgets/state:bad").get_data(as_text=True)
    assert "Alpha w2" in page and "Bravo w2" in page and "Alpha w1" not in page and "Bravo w1" not in page
    page = client.get("/across/widgets/rows/widgets?f=widgets/client:Bravo Inc").get_data(as_text=True)
    assert "Bravo w1" in page and "Alpha w1" not in page
    # Links saved before the column was renamed still filter on it.
    page = client.get("/across/widgets/rows/widgets?f=widgets/tenant:Bravo Inc").get_data(as_text=True)
    assert "Bravo w1" in page and "Alpha w1" not in page
    assert client.get("/across/widgets/rows/nope").status_code == 404
    assert client.get("/across/nope/rows").status_code == 404
    # The one row per tenant page offers the every-row view.
    assert "/across/widgets/rows" in client.get("/across/widgets").get_data(as_text=True)


def test_rows_of_one_table_leave_the_others_out_but_count_them(client, db, two_tenants, widgets):
    data = rollups.all_rows(db, _tenants(db), "widgets", table="settings")
    whole = rollups.all_rows(db, _tenants(db), "widgets")
    assert data.report.sections[0].rows == [] and data.report.sections[0].columns == whole.report.sections[0].columns
    assert data.report.sections[1] == whole.report.sections[1]
    assert data.totals == whole.totals == {"Widgets": 4, "Settings": 2}
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets/rows/settings").get_data(as_text=True)
    tabs = page.split('aria-label="Tables in this report"', 1)[1].split("</nav>", 1)[0]
    assert re.findall(r'(\w+) <span class="faint">(\d+)</span>', tabs) == [("Widgets", "4"), ("Settings", "2")]


def test_every_row_opens_on_the_first_table_with_rows(client, db, two_tenants, widgets, monkeypatch):
    """Clients are only read until the table is known, so the menu's link doesn't build the whole report twice."""
    alpha, bravo = (t["id"] for t in _tenants(db))
    full, read = data_reports.REPORTS["widgets"][3], []

    def builder(snap, now, report):
        read.append(snap.tenant["id"])
        full(snap, now, report)
        if snap.tenant["id"] == bravo:
            report.sections.append(Section("Only Bravo", ["Thing"], rows=[["x"]], flags=[None]))

    def opens_on(query=""):
        read.clear()
        return client.get("/across/widgets/rows" + query).headers["Location"].rsplit("/", 1)[1], list(read)

    monkeypatch.setitem(data_reports.REPORTS, "widgets", ("Widgets", "Test widgets", (), builder))
    make_user(db, "admin")
    login(client, "admin")
    assert opens_on() == ("widgets", [alpha])
    assert opens_on("?table=settings") == ("settings", [alpha])
    assert opens_on("?table=only-bravo") == ("only-bravo", [alpha, bravo])
    assert opens_on("?table=nope") == ("widgets", [alpha, bravo])

    def nothing_first(snap, now, report):
        builder(snap, now, report)
        report.sections[0].rows, report.sections[0].flags = [], []

    monkeypatch.setitem(data_reports.REPORTS, "widgets", ("Widgets", "Test widgets", (), nothing_first))
    assert opens_on() == ("settings", [alpha, bravo])  # any client could still have a row in the first


def test_every_row_says_when_no_client_has_data(client, db, two_tenants, widgets, monkeypatch):
    def missing(snap, now, report):
        report.unavailable = "Not collected yet."

    monkeypatch.setitem(data_reports.REPORTS, "widgets", ("Widgets", "Test widgets", (), missing))
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets/rows").get_data(as_text=True)
    assert "No client has data for this report yet." in page


def test_rows_downloads_keep_the_view(client, db, two_tenants, widgets):
    make_user(db, "admin")
    login(client, "admin")
    resp = client.get("/across/widgets/rows/widgets.csv?f=widgets/state:bad&hide=widgets/count")
    assert resp.mimetype == "text/csv" and "attachment" in resp.headers["Content-Disposition"]
    rows = _csv(resp.data)
    assert rows[0] == ["Flag", "Client", "Widget", "State"]  # the flag first, as on the page
    assert rows[1:] == [["High", "Alpha Ltd", "Alpha w2", "bad"], ["High", "Bravo Inc", "Bravo w2", "bad"]]
    resp = client.get("/across/widgets/rows/widgets.xlsx?sort=widgets/widget:desc")
    assert resp.status_code == 200
    wb = load_workbook(io.BytesIO(resp.data))
    assert wb["Summary"]["A2"].value == "All clients"
    sheet = wb.worksheets[1]
    values = [[c.value for c in row] for row in sheet.iter_rows()]
    header = next(i for i, row in enumerate(values) if row[0] == "Flag")
    assert values[header][:4] == ["Flag", "Client", "Widget", "State"]
    assert [row[2] for row in values[header + 1 : header + 5]] == ["Bravo w2", "Bravo w1", "Alpha w2", "Alpha w1"]
    assert len(wb.sheetnames) == 2  # only the table asked for
    assert client.get("/across/widgets/rows/widgets.pdf").status_code == 200
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action = 'rollup_downloaded'").fetchone()[0] == 3


def test_rows_views_can_be_saved_and_open_again(client, db, two_tenants, widgets):
    make_user(db, "admin")
    login(client, "admin")
    q = "f=widgets/state:bad"
    resp = client.post("/across/widgets/rows/widgets/views", data={"name": "Bad ones", "query": q})
    assert resp.status_code == 302 and resp.headers["Location"].endswith(
        "/across/widgets/rows/widgets?" + q.replace("/", "%2F").replace(":", "%3A") + "&view=1"
    )
    row = db.execute("SELECT * FROM saved_views").fetchone()
    assert row["report_key"] == "widgets" and row["name"] == "Bad ones"
    page = client.get("/across/widgets/rows/widgets").get_data(as_text=True)
    assert "Bad ones" in page
    assert client.post("/across/nope/rows/x/views", data={"name": "x", "query": q}).status_code == 404


def test_rows_only_include_visible_tenants(client, db, two_tenants, widgets):
    alpha, _ = two_tenants
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    page = client.get("/across/widgets/rows/widgets").get_data(as_text=True)
    assert "Alpha w1" in page and "Bravo" not in page
    assert b"Bravo" not in client.get("/across/widgets/rows/widgets.csv").data


def test_rows_mode_on_a_real_report(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    make_user(db, "admin")
    login(client, "admin")
    report = data_reports.build(db, db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone(), "guests")
    data = rollups.all_rows(db, _tenants(db), "guests")
    first = data.report.sections[0]
    assert len(first.rows) == 2 * len(report.sections[0].rows)
    resp = client.get("/across/guests/rows", follow_redirects=True)
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and "Alpha Ltd" in page and "Bravo Inc" in page


# -- Totals -----------------------------------------------------------------------------


def test_rollup_totals_add_up_counts_and_money_only(db, two_tenants, widgets):
    rollup = rollups.build(db, _tenants(db), "widgets")
    total = rollup.total_row()
    assert total.values["_flagged"] == 2
    assert total.values["c:Widgets"] == 4
    assert total.values["c:Saving / month"] == 21.0 and isinstance(total.values["c:Saving / month"], Money)
    assert "c:Widget score" not in total.values  # a score doesn't add up

    cols = [
        rollups.Column("open", "Open", "sev"),
        rollups.Column("pct", "MFA", "pct"),
        rollups.Column("money", "Waste", "money"),
        rollups.Column("ctl", "Control", "status"),
        rollups.Column("txt", "Ratio", "text"),
    ]
    a = {
        "open": {"critical": 1, "high": 2, "medium": 0, "low": 0},
        "pct": 50,
        "money": 10.25,
        "ctl": "In place",
        "txt": "1 of 3",
    }
    b = {
        "open": {"critical": 0, "high": 1, "medium": 3, "low": 1},
        "pct": 70,
        "money": 5,
        "ctl": "Not in place",
        "txt": "2 of 3",
    }
    rows = [
        rollups.RollupRow({"name": "A"}, a, tones={"ctl": "ok"}),
        rollups.RollupRow({"name": "B"}, b, tones={"ctl": "bad"}),
        rollups.RollupRow({"name": "C"}, note="No data collected yet."),
    ]
    total = rollups.Rollup("x", "X", "", cols, rows, datetime.now(UTC)).total_row()
    assert total.values == {"open": {"critical": 1, "high": 3, "medium": 3, "low": 1}, "money": 15.25, "ctl": "1 of 2"}
    one = rollups.Rollup("x", "X", "", cols, rows[:1], datetime.now(UTC))
    assert one.total_row() is None


def test_comparing_clients_shows_every_figure_once_and_what_to_look_at_first(client, db, two_tenants, widgets):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets").get_data(as_text=True)
    assert "<h1>Widgets</h1>" in page and "Most to review first" in page
    compare = page.split('id="compare-table"', 1)[1].split("</table>", 1)[0]
    head, body = compare.split("</thead>")
    rows, totals = body.split("<tfoot>")
    panel = page.split('<aside class="inspect-side"', 1)[1].split("</article>", 1)[0]
    for label in ("To review", "Widgets", "Saving / month", "Widget score"):
        assert f">{label}</button></th>" in head
        assert f"<span>{label}</span>" not in panel
    assert re.search(r'data-label="Widgets"[^>]*>\s*<a [^>]*>\s*2\s*</a>', rows)
    assert re.search(r'data-label="Widgets">\s*4\s*</td>', totals)
    assert "Full comparison" not in page  # the first table has every figure already
    assert "Look at first" in panel and "Alpha w2" in panel and "Alpha w1" not in panel
    assert re.search(r"Open 1 to review", panel)


def test_one_client_gets_its_figures_instead_of_a_comparison(client, db, two_tenants, widgets):
    _, bravo = two_tenants
    make_user(db, "one", role="analyst", tenants=[bravo])
    login(client, "one")
    page = client.get("/across/widgets").get_data(as_text=True)
    assert 'class="card solo"' in page and "Compare clients" not in page and "data-pick" not in page
    assert "Bravo Inc" in page and "Alpha" not in page
    assert "Bravo w2" in page and "Most to review first" not in page
    assert 'class="card solo"' in client.get("/").get_data(as_text=True)


def test_a_client_without_data_says_why_and_where_to_put_it_right(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/mfa").get_data(as_text=True)
    panel = page.split(f'data-panel="{bravo}"', 1)[1].split("</article>", 1)[0]
    assert "No data for this client" in panel and "Nothing has been collected yet." in panel
    assert "Open data collection" in panel and "to review" not in panel
    assert "<strong>1</strong> client reporting" in page and "<strong>1</strong> without data" in page


def test_worst_rows_are_the_first_to_look_at():
    report = data_reports.DataReport("x", "X", "", None, None)
    accounts = Section("Accounts", ["Account", "What it means"])
    accounts.add(["a@x", "Fine"])
    accounts.add(["b@x", "Will be asked"], "medium")
    accounts.add(["c@x", "Password alone"], "critical")
    settings = Section("Settings", ["Setting", "Value"])
    settings.add(["Legacy sign-in blocked by", "Nothing"], "high")
    again = Section("Admins", ["Account", "Role"])
    again.add(["b@x", "Global Administrator"], "high")
    report.sections = [accounts, settings, again]
    first = rollups.worst_rows(report)
    assert [(r["name"], r["flag"]) for r in first] == [
        ("c@x", "critical"),
        ("Legacy sign-in blocked by: Nothing", "high"),
        ("b@x", "high"),  # once, at its worst
    ]
    assert first[0]["why"] == "Password alone" and first[2]["why"] == "Admins"


def test_a_comparison_table_asks_for_the_width_its_words_need():
    def fit(*columns, values=()):
        rows = [rollups.RollupRow({"name": "A"}, dict(v)) for v in values]
        return table_fit([rollups.Column(c, c, "num") for c in columns], rollups.Rollup("x", "X", "", [], rows, None))

    assert fit("Gaps", "In place") == 40
    assert fit("Gaps") < fit("Unprotected", "Conditional access", "Administrators", "Requirement", "Authentication")
    assert fit(*[f"Authentication {i}" for i in range(30)]) == 76  # never more than the widest
    counts = rollups.Column("n", "Fully protected", "text")
    rows = [rollups.RollupRow({"name": "A"}, {"n": "28 of 55"}), rollups.RollupRow({"name": "B"}, {"n": "0 of 3"})]
    assert fraction_columns(rollups.Rollup("x", "X", "", [counts], rows, None)) == {"n"}


def test_last_read_is_each_clients_latest_good_collection(app, db, two_tenants):
    alpha, bravo = two_tenants
    for tenant, collector, status, finished in (
        (alpha, "users", "succeeded", "2026-10-01T09:00:00Z"),
        (alpha, "users", "failed", "2026-10-04T09:00:00Z"),
        (bravo, "devices", "succeeded", "2026-10-03T09:00:00Z"),
    ):
        db.execute(
            "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
            " VALUES (?, ?, ?, 'manual', ?, ?)",
            (tenant, collector, status, finished, finished),
        )
    with app.test_request_context():
        g.db = db
        tenants = _tenants(db)
        assert last_read(tenants) == {alpha: "2026-10-01T09:00:00Z", bravo: "2026-10-03T09:00:00Z"}
        assert last_read(tenants, "mfa") == {alpha: "2026-10-01T09:00:00Z"}  # it doesn't read devices
        assert last_read([t for t in tenants if t["id"] == bravo], "mfa") == {}


def test_insurance_evidence_compares_its_counts_and_lists_every_control(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/evidence").get_data(as_text=True)
    head = page.split('id="compare-table"', 1)[1].split("</thead>", 1)[0]
    assert ">In place</th>" in head and ">Gaps</th>" in head
    panel = page.split('<aside class="inspect-side"', 1)[1].split("</article>", 1)[0]
    assert "<h3>Controls</h3>" in panel
    rollup = rollups.build(db, db.execute("SELECT * FROM tenants").fetchall(), "evidence")
    for column in rollup.columns:  # the two counts are in the row, so the panel doesn't repeat them
        assert (f"<span>{column.label}</span>" in panel) == (column.key not in ("in_place", "gaps")), column.label


def test_rollup_page_shows_the_total_row(client, db, two_tenants, widgets):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/widgets").get_data(as_text=True)
    assert 'class="total-row"' in page and "2 clients" in page
    assert client.get("/across/widgets.pdf").status_code == 200


def test_cross_client_pdfs_and_workbooks_read_as_one_report_over_many_clients(
    client, db, two_tenants, widgets, monkeypatch
):
    """Every row's PDF and workbook say how many clients they cover, not one tenant's collection date and
    Microsoft 365 name, and carry the MSP's internal footer like the other cross-client PDFs."""
    from officesentry.reports import export

    make_user(db, "admin")
    login(client, "admin")
    pages = []
    monkeypatch.setattr(export, "pdf_available", lambda: True)
    monkeypatch.setattr(export, "to_pdf", lambda html, base_url: pages.append(html) or b"%PDF-1.7")
    assert client.get("/across/widgets/rows/widgets.pdf").status_code == 200
    every_row = pages[-1]
    assert ", 2 clients</p>" in every_row
    assert "Microsoft 365 tenant" not in every_row and "Data collected</dt>" not in every_row
    assert "Office Sentry internal" in every_row and "Prepared by" not in every_row
    assert client.get("/across/widgets.pdf").status_code == 200
    assert "<dt>Report</dt>" not in pages[-1]  # the title already says which report
    wb = load_workbook(io.BytesIO(client.get("/across/widgets/rows/widgets.xlsx").data))
    summary = [[c.value for c in row] for row in wb["Summary"].iter_rows()]
    assert any(row[0] == "Clients" and 2 in row for row in summary)
    assert not any("2 clients" in str(v) for row in summary for v in row if v)  # no tenant line pretending to be one


# -- Checks matrix ------------------------------------------------------------------------


def test_check_matrix_reads_results_and_accepted_risks(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    tenant = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchone()
    findings.sync(db, tenant)
    matrix = rollups.check_matrix(db, _tenants(db))
    by_id = {r.tenant["id"]: r for r in matrix.rows}
    assert by_id[bravo].note == "No data collected yet." and matrix.rows[-1].tenant["id"] == bravo
    alpha_row = by_id[alpha]
    assert set(alpha_row.cells) == {k for k, _t, _c in matrix.checks}
    failing = [k for k, c in alpha_row.cells.items() if c.status == "fail" and c.count]
    assert failing
    key = failing[0]
    for row in db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = ?", (alpha, key)):
        findings.accept(db, row["id"], "admin", "Intended", None)
    again = {r.tenant["id"]: r for r in rollups.check_matrix(db, _tenants(db)).rows}[alpha]
    assert again.cells[key].status == "accepted" and again.cells[key].label == "Accepted"
    table = matrix.to_table()
    assert table.columns[:3] == ["Client", "Tenant ID", "Failing"] and len(table.rows) == 2
    assert all(len(r) == len(table.columns) for r in table.rows)


def test_check_matrix_page_lists_only_visible_tenants(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    page = client.get("/across/checks").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo" not in page
    assert f"/tenants/{alpha}/findings#check-" in page
    page = client.get("/across/checks?category=email").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Category: email" in page and 'id="check-matrix"' in page  # as links have it
    assert 'href="/across/checks.csv?category=email"' in page and "Email checks for every client" in page
    rows = _csv(client.get("/across/checks.csv").data)
    assert [r[0] for r in rows[1:]] == ["Alpha Ltd"]
    assert client.get("/across/checks.xlsx").status_code == 200
    # The downloads cover what the page shows: one category's checks, with the counts over those checks.
    email = _csv(client.get("/across/checks.csv?category=email").data)
    assert email[0][:6] == rows[0][:6] and email[0][6:] and all(c.startswith("Email: ") for c in email[0][6:])
    assert len(email[0]) < len(rows[0]) and int(email[1][2]) <= int(rows[1][2])
    resp = client.get("/across/checks.xlsx?category=email")
    assert resp.status_code == 200 and 'filename="all-clients-checks-email.xlsx"' in resp.headers["Content-Disposition"]
    assert _csv(client.get("/across/checks.csv?category=nonsense").data)[0] == rows[0]  # unknown: every check
    # Downloads without words of their own get the usual ones for their format.
    assert "<span>This page as a PDF</span>" in client.get("/changes").get_data(as_text=True)


def test_clients_cannot_open_cross_tenant_rows_or_checks(client, db, two_tenants, widgets):
    alpha, _ = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    for url in (
        "/across/checks",
        "/across/checks.csv",
        "/across/widgets/rows",
        "/across/widgets/rows/widgets",
        "/across/widgets/rows/widgets.csv",
        "/across/widgets/rows/widgets.xlsx",
        "/across/widgets/rows/widgets.pdf",
    ):
        assert client.get(url).status_code == 403, url
    assert client.post("/across/widgets/rows/widgets/views", data={"name": "x", "query": "f=a/b:c"}).status_code == 403


def test_library_links_findings_across_tenants_to_the_checks_matrix(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/reports").get_data(as_text=True)
    assert "/across/checks" in page


def _drawn(page: str) -> int:
    return page.split('id="tbl-', 1)[1].split("</table>", 1)[0].count("data-name=")


def test_a_long_table_draws_its_first_rows_and_a_link_to_them_all(client, db, two_tenants, widgets, monkeypatch):
    monkeypatch.setattr(views, "PAGE_ROWS", 3)
    make_user(db, "admin")
    login(client, "admin")
    url = "/across/widgets/rows/widgets"
    page = client.get(f"{url}?s=widgets/widget").get_data(as_text=True)
    assert "Showing the first 3 of 4 rows." in page and _drawn(page) == 3
    rest = f"{url}?s=widgets%2Fwidget&amp;rows=tbl-widgets%3Aall"
    assert f'href="{rest}"' in page and 'data-rest data-total="4"' in page
    whole = client.get(rest.replace("&amp;", "&")).get_data(as_text=True)
    assert _drawn(whole) == 4 and "Showing the first" not in whole and "data-rest" not in whole
    # Filters look at every row, a filtered table short enough is whole, and downloads never stop at the first rows.
    assert "data-rest" not in client.get(f"{url}?f=widgets/state:bad").get_data(as_text=True)
    assert len(_csv(client.get(f"{url}.csv").data)) == 5


def test_a_long_grouped_table_draws_some_rows_from_every_group(monkeypatch):
    monkeypatch.setattr(views, "PAGE_ROWS", 4)
    rows = [["A", f"a{n}"] for n in range(5)] + [["B", "b0"]] + [["C", f"c{n}"] for n in range(3)]
    section = data_reports.Section("Things", ["Kind", "Thing"], rows)
    section.group, section.flags = "Kind", ["low"] * 4 + ["high"] + ["low"] * 4
    report = data_reports.DataReport("k", "T", "", {}, datetime.now(UTC), sections=[section])
    drawn = views.table_view(report, 0, views.View(), "/x").drawn(views.PAGE_ROWS)
    groups = drawn.groups
    assert drawn.found == 9 and len(drawn.rows) == 4 == sum(len(gr.rows) for gr in groups)
    # Each heading keeps its own count and worst flag, drawn or not.
    assert [(gr.label, len(gr.rows), gr.count, gr.flag) for gr in groups] == [
        ("A", 2, 5, "high"),
        ("B", 1, 1, "low"),
        ("C", 1, 3, "low"),
    ]
