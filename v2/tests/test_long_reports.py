"""How a report's page is laid out (data_report.html): the first rows before a chart, what's over behind what's
open, the named filter button, and a table's order where values are missing or tie."""

from __future__ import annotations

import re
from datetime import UTC, datetime
from html import unescape

import pytest

from officesentry.reports import data_reports, views
from officesentry.reports.data_reports import Section
from tests.conftest import login, make_user
from tests.test_missing_sources import seeded  # noqa: F401
from tests.test_report_library import seed_tenant

TODAY = datetime.now(UTC).date()
MISSING = ("", "–", "Not collected", "Not checked", "Not read", "Unknown", "Not known", "Not available")


@pytest.mark.parametrize("key", list(data_reports.REPORTS))
def test_a_missing_value_never_sorts_among_the_numbers(seeded, key):  # noqa: F811
    db, tenant = seeded
    report = data_reports.build(db, tenant, key)
    for table, section in zip(views.table_slugs(report), report.sections, strict=True):
        for i, column in enumerate(views.column_slugs(section)):
            cells = [r[i] for r in section.rows]
            measured = [c for c in cells if views._is_measure(c)]
            if not measured or len(measured) == len(cells):
                continue
            for descending in (False, True):
                view = views.View().sorted_by(table, column, descending)
                order = [cells[r] for r in views._matching_rows(section, table, view, TODAY)]
                last = max(n for n, c in enumerate(order) if views._is_measure(c))
                assert not [c for c in order[:last] if str(c).strip() in MISSING], (key, section.title, column)


def test_rows_that_tie_keep_the_reports_own_order_both_ways():
    rows = [["Cy", 2], ["Al", 1], ["Bo", 2], ["Di", "Not collected"], ["Ed", ""]]
    section = Section("People", ["Name", "Score"], rows)
    for descending, names in ((False, ["Al", "Cy", "Bo", "Di", "Ed"]), (True, ["Cy", "Bo", "Al", "Di", "Ed"])):
        view = views.View().sorted_by("people", "score", descending)
        assert [section.rows[r][0] for r in views._matching_rows(section, "people", view, TODAY)] == names


def _page(client, tenant, key, query=""):
    resp = client.get(f"/tenants/{tenant}/data/{key}{query}")
    assert resp.status_code == 200, (key, resp.status_code)
    return unescape(resp.get_data(as_text=True))


@pytest.fixture
def alpha(client, db, two_tenants):
    seed_tenant(db, two_tenants[0])
    make_user(db, "admin")
    login(client, "admin")
    return two_tenants[0]


def test_rows_come_before_a_chart_that_isnt_the_question(client, alpha):
    leads = {}
    for key in ("quarantine", "sharepoint", "onedrive", "email-threats", "secure-score", "mailbox-size"):
        page = _page(client, alpha, key)
        if key == "mailbox-size":  # the growth further down it, which is about change over time
            page = page.partition('id="part-mailbox-trend"')[2]
        if 'class="card chart-card"' in page and "<tbody" in page:
            chart = page.index('class="card chart-card"')
            leads[key] = chart < page.index("<tbody")
            if key != "secure-score":  # what to show is chosen over the rows, and so above the chart
                assert page.index('class="strip"') < chart
    assert True in leads.values() and False in leads.values(), leads
    assert all(first == (key in ("secure-score", "mailbox-size")) for key, first in leads.items()), leads


def _behind(page: str) -> list[str]:
    """The tables somebody has to choose before they see them."""
    return re.findall(r'class="table-panel is-behind" data-table="([^"]+)"', page)


def test_whats_over_waits_behind_the_open_issues_until_someone_asks_for_it(client, alpha):
    page = _page(client, alpha, "service-health")
    behind = _behind(page)
    assert "recently-resolved" in behind and "open-issues" not in behind
    assert 'class="pick-one" href="#t-recently-resolved"' in page  # strip.js shows the table an address names


def test_the_column_people_narrow_by_has_its_own_button(client, alpha):
    page = _page(client, alpha, "admin-activity")
    assert 'id="ask-all-admin-changes"' in page and "By: all" in page
    report_rows = page.split('id="ask-all-admin-changes"', 1)[1]
    first = report_rows.split('class="opt', 1)[1].split('href="', 1)[1].split('"', 1)[0]
    chosen = _page(client, alpha, "admin-activity", "?" + first.split("?", 1)[1].split("#", 1)[0])
    assert "By: all" not in chosen and ", only By: " in chosen and "Show all" in chosen
