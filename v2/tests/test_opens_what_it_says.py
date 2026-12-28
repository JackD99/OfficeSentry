"""Figures and rows outside the report tables open what they're about: a figure above a list shows the ones it counts,
a change opens that row of its report, a counted computer its page, and a table of totals the rows it adds up."""

import copy
import re
from html import unescape

import pytest

from officesentry import store
from officesentry.reports import data_reports, group_page, mailbox_page, rows, site_page, views
from officesentry.reports import profile as profiles
from tests import devicedata as dd
from tests import seed
from tests.conftest import login, make_user
from tests.seed import seed_tenant


@pytest.fixture
def alpha(client, db, two_tenants):
    seed_tenant(db, two_tenants[0])
    make_user(db, "admin")
    login(client, "admin")
    return two_tenants[0]


LISTS = {
    "users": (profiles.directory, "id"),
    "mailboxes": (mailbox_page.directory, "id"),
    "groups": (group_page.directory, "id"),
    "sites": (site_page.directory, "key"),
}


@pytest.mark.parametrize("kind", LISTS)
def test_a_figure_above_a_list_shows_the_ones_it_counts(client, db, alpha, kind):
    build, key = LISTS[kind]
    listed, tiles = build(db, store.get_tenant(db, alpha))[:2]
    counted = [h for h in tiles if h.ids is not None]
    assert counted and all(h.value == len(h.ids) and h.ids <= {getattr(r, key) for r in listed} for h in counted)
    path = f"/tenants/{alpha}/{kind}"
    some = [h for h in counted if h.ids]
    page = client.get(path).get_data(as_text=True)
    assert len(re.findall(r'href="[^"]*\?only=', page)) == len(some)  # a figure of none has nothing to open
    for h in some:
        only = client.get(f"{path}?only={views.slug(h.label)}").get_data(as_text=True)
        assert only.count("<tr data-name=") == h.value and f'All <span class="n">{len(listed)}</span>' in only, h.label
    odd = client.get(f"{path}?only=nonsense").get_data(as_text=True)
    assert odd.count("<tr data-name=") == len(listed) and re.search(r'aria-current="true"[^>]*>All ', odd)


def test_a_change_opens_that_row_of_its_report(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("UPDATE runs SET started_at = datetime(started_at, '-40 days'), finished_at = "
               "strftime('%Y-%m-%dT%H:%M:%SZ', finished_at, '-40 days') WHERE tenant_id = ?", (alpha,))  # fmt: skip
    db.commit()
    later = copy.deepcopy(dd.MANAGED_DEVICES)
    later[0]["complianceState"] = "noncompliant"
    monkeypatch.setattr(seed.dd, "MANAGED_DEVICES", later)
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    html = unescape(client.get(f"/tenants/{alpha}/changes").get_data(as_text=True))
    links = re.findall(r'class="row-open" href="([^"]+)">([^<]+)', html)
    link = next(href for href, name in links if name == "LAPTOP-ANN" and "#t-managed-devices" in href)
    table = client.get(link).get_data(as_text=True).split('id="t-managed-devices"')[1].split("</section>")[0]
    assert "LAPTOP-ANN" in table and "Not compliant" in table and ">LAPTOP-BOB</a>" not in table


def test_a_counted_computer_opens_its_page(client, db, alpha):
    html = client.get(f"/tenants/{alpha}/seats").get_data(as_text=True)
    found = set(re.findall(rf'href="(/tenants/{alpha}/devices/[^"]+)"', html))
    assert found and all(client.get(href).status_code == 200 for href in found)


def test_a_table_of_totals_opens_the_rows_it_adds_up(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = data_reports.build(db, store.get_tenant(db, alpha), "devices")
    systems = next(s for s in report.sections if s.title == "Operating systems")
    systems_table = views.table_views(report, views.View(), "/x")
    rows.open_rows(report, systems_table, views.View(), "/x")
    tv = next(t for t in systems_table if t.section.title == "Operating systems")
    assert systems.behind
    for cells, _ in tv.rows:
        href = tv.opener.details(cells)
        if cells[0] not in systems.behind:
            assert "f=" not in href
            continue
        view, _where = views.rows_view(report, systems.behind[cells[0]])
        shown = next(s for s in views.apply(report, view).sections if s.title == "Managed devices")
        assert len(shown.rows) == cells[1] and "#t-managed-devices" in href  # exactly as many as it says
