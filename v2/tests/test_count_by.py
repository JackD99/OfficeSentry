"""Counting a table's rows by any of its columns (``count=``, reports/views.py): a bar opens exactly the rows it
counts, on every report."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape
from urllib.parse import parse_qsl, urlsplit

from officesentry import store
from officesentry.reports import data_reports, views
from officesentry.reports.data_reports import Chart, DataReport, Many, Section
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime(2026, 12, 25, tzinfo=UTC)
BAR = re.compile(r'<li><(a|div) class="bar.*?</\1></li>', re.S)


def _bars(html: str) -> list[tuple[str, int, str]]:
    """Each bar's label, how many rows it says, and where it leads."""
    out = []
    for found in BAR.finditer(html):
        text = found.group(0)
        label = re.search(r'class="bar-label">(.*?)</span>', text).group(1)
        count = re.search(r'class="bar-value">(.*?)</span>', text).group(1).replace(",", "")
        href = re.search(r'href="(.*?)"', text)
        out.append((unescape(label), int(count), unescape(href.group(1)) if href else ""))
    return out


def _report(columns, rows, **kwargs) -> DataReport:
    return DataReport("k", "K", "", {}, NOW, sections=[Section("T", columns, rows, **kwargs)])


def _asked(href: str) -> views.View:
    return views.View.parse(parse_qsl(urlsplit(href).query))


def test_every_bar_opens_the_rows_it_counts_on_every_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t, counted, bars = store.get_tenant(db, alpha), 0, 0
    for key in data_reports.REPORTS:
        report = data_reports.build(db, t, key, opens=data_reports.everything)
        if report.unavailable:
            continue
        for index, table in enumerate(views.table_slugs(report)):
            for option in views.table_view(report, index, views.View(), "/x").counts[1:]:
                view = _asked(option.href)
                assert list(view.counts) == [table], (key, table, option.label)
                tv = views.table_view(report, index, view, "/x")
                assert [o.active for o in tv.counts].count(True) == 1 and tv.count_title.startswith("By ")
                for label, count, href in _bars(tv.chart):
                    bars += 1
                    if not href:
                        assert label.startswith("Other (") or count, (key, table, label)
                        continue
                    opened = views.table_view(report, index, _asked(href), "/x")
                    assert len(opened.rows) == count, (key, table, option.label, label)
                counted += 1
    assert counted > 50 and bars > 100


def test_builds_of_one_version_are_one_bar():
    systems = [
        "Windows 11 25H2 (10.0.26200.1)",
        "Windows 11 25H2 (10.0.26200.2)",
        "Windows 10 (10.0.19045.3)",
        "iOS 18",
    ]
    report = _report(["Name", "System"], [[str(i), s] for i, s in enumerate(systems * 2)])
    tv = views.table_view(report, 0, views.View.parse("count=t:system"), "/x")
    bars = _bars(tv.chart)
    assert [(label, n) for label, n, _ in bars] == [("Windows 11 25H2", 4), ("iOS 18", 2), ("Windows 10", 2)]
    opened = views.table_view(report, 0, _asked(bars[0][2]), "/x")
    assert {str(r[0][1]) for r in opened.rows} == set(systems[:2])
    # Filtered to one bar, that bar goes back to every row and still counts by the same column.
    back = _bars(opened.chart)[0][2]
    assert not _asked(back).filters and _asked(back).counts == {"t": "system"}


def test_a_row_with_several_values_is_in_each_ones_bar():
    rows = [["a", Many(["X", "Y"])], ["b", "X"], ["c", "Y"], ["d", "X"], ["e", ""]]
    tv = views.table_view(_report(["Name", "Which"], rows), 0, views.View.parse("count=t:which"), "/x")
    assert {(label, n) for label, n, _ in _bars(tv.chart)} == {("X", 3), ("Y", 2), ("Blank", 1)}


def test_a_limited_table_is_counted_without_links_that_would_be_wrong():
    rows = [[str(i), "A" if i % 2 else "B"] for i in range(30)]
    tv = views.table_view(_report(["Name", "Kind"], rows), 0, views.View.parse("count=t:kind&top=t:10"), "/x")
    assert [(n, href) for _, n, href in _bars(tv.chart)] == [(5, ""), (5, "")]


def test_the_choice_is_words_that_repeat_and_goes_back_to_the_reports_own_chart():
    rows = [[f"n{i}", "A" if i % 2 else "B", str(i * 7), f"2026-01-0{i % 9 + 1}", f"u{i}"] for i in range(12)]
    columns = ["Name", "Kind", "Size", "Seen", "Id"]
    own = views.table_view(_report(columns, rows, chart=Chart("Kind")), 0, views.View(), "/x")
    assert [o.label for o in own.counts] == ["Kind"] and own.counts[0].active
    none = views.table_view(_report(columns, rows), 0, views.View(), "/x")
    assert [o.label for o in none.counts] == ["Kind"] and not none.chart
    picked = views.table_view(_report(columns, rows), 0, views.View.parse("count=t:kind"), "/x")
    assert [(o.label, o.active) for o in picked.counts] == [("Don't count", False), ("Kind", True)]
    assert "count=" not in picked.counts[0].href


def test_the_page_a_saved_view_and_a_pdf_keep_it(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/data/devices"
    page = unescape(client.get(base).get_data(as_text=True))
    href = next(h for h in page.split('href="')[1:] if "count=managed-devices%3Aowner" in h).split('"')[0]
    counted = unescape(client.get(href).get_data(as_text=True))
    assert '<summary title="Count the rows by another column">By owner' in counted
    assert ("Company", 2) in [(label, n) for label, n, _ in _bars(counted)]
    query = urlsplit(href).query
    client.post("/reports/devices/views", data={"tenant_id": alpha, "query": query, "name": "By owner"})
    saved = db.execute("SELECT query FROM saved_views").fetchone()["query"]
    assert saved == "count=managed-devices%3Aowner"
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices", opens=data_reports.everything)
    made = views.apply(report, views.View.parse(saved))
    figure = next(s for s in made.sections if s.title == "Managed devices").figure
    assert "Company" in figure and "href" not in figure
