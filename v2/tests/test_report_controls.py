"""Report controls on the shared report table: leave a value's rows out, keep the first rows after sorting, and
leave a table out, on the page and in every download that follows the view."""

from __future__ import annotations

import csv
import io
from datetime import UTC, datetime
from html import unescape

from openpyxl import load_workbook

from officesentry import delivery
from officesentry.reports import views
from officesentry.reports.data_reports import DataReport, Section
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


def long_sample(n: int = 30) -> DataReport:
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    sites = Section("Sites", ["Site", "Kind", "Files"])
    for i in range(n):
        sites.add([f"Site {i:02}", "Team" if i % 3 else "Communication", i * 10])
    report.sections = [sites, Section("Owners", ["Owner", "Site"], rows=[["Ann", "Site 01"]], flags=[None])]
    return report


def names(report: DataReport, table: int = 0) -> list[str]:
    return [r[0] for r in report.sections[table].rows]


def pick(report: DataReport, q: str) -> list[str]:
    return names(views.apply(report, views.View.parse(q)))


def test_the_controls_round_trip_through_the_query_string():
    q = "x=people/roles:Global+Administrator&top=people:25&omit=other&f=people/flag:high"
    view = views.View.parse(q)
    assert view.excluded == {("people", "roles"): ["Global Administrator"]}
    assert view.tops == {"people": 25} and view.omitted == ["other"]
    assert views.View.parse(view.query()).params() == view.params()
    assert view and view.tables() == {"people", "other"}
    # Only the offered row counts, and only tables named as slugs.
    assert not views.View.parse("top=people:7&top=people:abc&omit=Bad Slug&x=../x:1")
    # A value is shown only or left out, never both: the first one named holds.
    both = views.View.parse("f=people/name:Ann&x=people/name:Ann")
    assert both.filters == {("people", "name"): ["Ann"]} and not both.excluded


def test_leaving_out_a_value_drops_its_rows_and_says_so():
    report = sample()
    assert pick(report, "x=people/roles:Global+Administrator") == ["Bob", "Cara"]  # any item of a list cell
    assert pick(report, "x=people/roles:") == ["Ann", "Bob", "Dev"]  # blank
    assert pick(report, "x=people/flag:none&x=people/flag:low") == ["Ann", "Cara"]
    assert pick(report, "f=people/roles:Exchange+Administrator&x=people/name:Ann") == ["Bob"]
    out = views.apply(report, views.View.parse("x=people/roles:Global+Administrator&x=people/flag:medium"))
    assert out.filtered == ["People: 1 of 4 rows, Roles is not Global Administrator, Flag is not Medium."]


def test_the_first_rows_are_kept_after_sorting():
    report = long_sample()
    assert pick(report, "top=sites:10") == [f"Site {i:02}" for i in range(10)]
    assert pick(report, "top=sites:10&sort=sites/files:desc") == [f"Site {i:02}" for i in range(29, 19, -1)]
    assert pick(report, "top=sites:10&f=sites/kind:Communication") == [f"Site {i:02}" for i in range(0, 30, 3)]
    out = views.apply(report, views.View.parse("top=sites:25"))
    assert out.filtered == ["Sites: 25 of 30 rows, the first 25 rows."]
    assert len(out.sections[1].rows) == 1  # the other table keeps every row


def test_a_table_left_out_is_gone_from_downloads_but_never_every_table():
    report = sample()
    out = views.apply(report, views.View.parse("omit=other"))
    assert [s.title for s in out.sections] == ["People"] and out.filtered == ["Left out: Other."]
    out = views.apply(report, views.View.parse("omit=other&omit=people"))
    assert [s.title for s in out.sections] == ["People", "Other"]  # leaving out both leaves out neither
    # A download that names a table by its place keeps every table, so the place means the same table.
    kept = views.apply(report, views.View.parse("omit=people").with_every_table())
    assert [s.title for s in kept.sections] == ["People", "Other"]
    # The tiles are the report's, whatever the view: headline figures count every row.
    assert views.apply(report, views.View.parse("omit=people")).tiles == report.tiles


def test_toggles_move_a_value_between_shown_only_and_left_out():
    key = ("people", "name")
    view = views.View().toggle_value(key, "Ann")
    view = view.toggle_out(key, "Ann")
    assert view.excluded == {key: ["Ann"]} and not view.filters
    view = view.toggle_value(key, "Ann")
    assert view.filters == {key: ["Ann"]} and not view.excluded
    assert not view.toggle_value(key, "Ann")
    cleared = views.View.parse("x=people/name:Ann&top=people:10&omit=other").without_filters("people")
    assert cleared.omitted == ["other"] and not cleared.excluded and not cleared.tops
    assert views.View.parse("omit=other").toggle_omit("other").omitted == []


def test_many_values_of_one_column_share_a_chip():
    """A figure's link can keep a table to every privileged role: that's one filter, and one chip that removes it."""
    names = [f"f=sites/kind:{v}" for v in ("Team", "Communication", "Classic", "")]
    view = views.View.parse("&".join([*names, "x=sites/kind:Hub"]))
    (kept, out) = views.table_view(long_sample(), 0, view, "/r").chips
    assert (kept.label, out.label) == ("Kind: Team or 3 others", "Kind: not Hub")
    assert "f=" not in kept.href and "x=sites%2Fkind%3AHub" in kept.href
    two = views.table_view(long_sample(), 0, views.View.parse("&".join(names[:2])), "/r")
    assert [c.label for c in two.chips] == ["Kind: Team", "Kind: Communication"]


def test_the_table_view_offers_each_control():
    report = long_sample()
    view = views.View.parse("x=sites/kind:Communication&top=sites:10")
    tv = views.table_view(report, 0, view, "/r")
    kind = next(c for c in tv.columns if c.slug == "kind")
    by_label = {o.label: o for o in kind.options}
    assert by_label["Communication"].out and not by_label["Team"].out
    assert "x=sites%2Fkind%3ATeam" in by_label["Team"].out_href
    assert "x=sites%2Fkind%3ACommunication" not in by_label["Communication"].out_href  # puts it back
    assert [c.label for c in tv.chips] == ["Kind: not Communication", "First 10 rows"]
    assert [(o.label, o.active) for o in tv.tops] == [
        ("Every row", False),
        ("First 10", True),
        ("First 25", False),
    ]
    assert len(tv.rows) == 10
    assert "omit=sites" in tv.omit_href  # two tables: either can be left out
    left = views.table_view(report, 1, views.View.parse("omit=owners"), "/r")
    assert left.omitted and "omit" not in left.omit_href
    only = views.table_view(report, 0, views.View.parse("omit=owners"), "/r")
    assert not only.omitted and only.omit_href == ""  # the last table shown stays
    short = views.table_view(sample(), 0, views.View(), "/r")
    assert short.tops == []  # four rows: nothing to cut


def test_the_page_and_downloads_follow_the_controls(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/data/mailboxes"
    q = "x=forwarding/outside-the-organisation:Yes"
    page = unescape(client.get(f"{base}?{q}").get_data(as_text=True))
    assert "1 of 3" in page and "Outside the organisation: not Yes" in page
    assert 'class="opt-out on"' in page and "Leave this table out" in page
    body = client.get(f"{base}.csv?section=1&{q}").get_data(as_text=True).lstrip("\ufeff")
    rows = list(csv.reader(io.StringIO(body)))
    assert len(rows) == 2 and rows[1][4] != "Yes"
    wb = load_workbook(io.BytesIO(client.get(f"{base}.xlsx?{q}").data))
    assert wb["Forwarding"].max_row == 2

    # Leaving the first table out: the page keeps its heading with Put back, the workbook drops its sheet, and
    # the first table's CSV is still the first table.
    page = unescape(client.get(f"{base}?omit=forwarding").get_data(as_text=True))
    card = page[page.index('id="t-forwarding"') :]
    card = card[: card.index("</section>")]
    assert "Left out" in card and "Put back" in card and "<table" not in card
    wb = load_workbook(io.BytesIO(client.get(f"{base}.xlsx?omit=forwarding").data))
    assert "Forwarding" not in wb.sheetnames
    body = client.get(f"{base}.csv?section=1&omit=forwarding").get_data(as_text=True).lstrip("\ufeff")
    assert next(csv.reader(io.StringIO(body)))[1] == "Mailbox"
    assert client.get(f"{base}.pdf?omit=forwarding").status_code == 200


def test_a_scheduled_view_sends_a_csv_for_each_table_it_shapes_but_not_one_it_leaves_out():
    v = delivery.ScheduledView("mailboxes", "Mine", "top=forwarding:10&omit=delegates&x=sizes/kind:Shared", "csv")
    assert delivery.view_tables(v) == ["sizes", "forwarding"]
