"""Reports with nothing to say for a client: which they are (reports/set_aside.py) and how its menus list them
(web/report_menu.py)."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import client_portal, store
from officesentry.reports import data_reports, precomputed, set_aside
from officesentry.reports.data_reports import DataReport, Section
from officesentry.reports.set_aside import EMPTY, LICENCE, SHOWS, UNREAD, UNSURE, NoLicence
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime.now(UTC)


def _report(key, *, caps=None, rows=(), **changed) -> DataReport:
    tenant = {"id": 1, "name": "Alpha", "capabilities": json.dumps(caps or {}), "cloud": "commercial"}
    out = DataReport(key, key, "", tenant, NOW, **changed)
    out.sections.append(Section("Table", ["Name"], rows=[list(r) for r in rows]))
    return out


@pytest.mark.parametrize(
    ("report", "place"),
    [
        (_report("admin-units"), EMPTY),
        (_report("admin-units", rows=[["Leeds"]]), SHOWS),
        # "None" is the answer these are opened for.
        (_report("risky-users"), SHOWS),
        (_report("mailboxes"), SHOWS),
        (_report("access-reviews"), SHOWS),
        # Empty, though not everything it needed was read.
        (_report("cloud-pcs", gaps="Users not collected yet"), UNSURE),
        (_report("cloud-pcs", parts={"last use": "failed"}), UNSURE),
        (_report("cloud-pcs", notice="Names are hidden"), UNSURE),
        # Nobody can activate a role without the licence.
        (_report("pim-activations", caps={"entra_p2": False}), LICENCE),
        (_report("pim-activations", caps={"entra_p2": True}), EMPTY),
        (_report("risky-users", unavailable=NoLicence("Needs P2")), LICENCE),
        (_report("risky-users", caps={"entra_p2": False}, unavailable=NoLicence("Needs P2")), LICENCE),
        # Microsoft says there's no licence and the client's licences say there is: something else is wrong.
        (_report("risky-users", caps={"entra_p2": True}, unavailable=NoLicence("Needs P2")), UNREAD),
        # A missing licence is never assumed from the client's licences alone.
        (_report("risky-users", caps={"entra_p2": False}, unavailable="Waiting for Alpha to approve"), UNREAD),
        (_report("admin-units", unavailable="Couldn't be read"), UNREAD),
    ],
)
def test_where_a_report_belongs(report, place):
    assert set_aside.judge(report) == place


def test_every_thing_is_a_report_of_its_own():
    for key in set_aside.THINGS:
        assert not data_reports.DECLARED[key].part_of and not data_reports.DECLARED[key].draws_on


@pytest.fixture
def alpha(db, two_tenants):
    tenant_id = two_tenants[0]
    seed_tenant(db, tenant_id)
    return tenant_id


def _judged(db, tenant_id, now=NOW, **states):
    """Store where some reports belong, as the worker would after the client's latest runs."""
    runs = {r["collector"]: r for r in db.execute(store.latest_runs_sql(), {"tenant": tenant_id})}
    set_aside.keep(db, store.get_tenant(db, tenant_id), {k.replace("_", "-"): v for k, v in states.items()}, runs, now)


def _run(db, tenant_id, collector, status):
    db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (?, ?, ?, 'manual', ?, ?)",
        (tenant_id, collector, status, *[NOW.strftime(precomputed.ISO)] * 2),
    )


def test_a_reading_since_puts_it_back_in_view(db, alpha):
    _judged(db, alpha, admin_units=EMPTY, cloud_pcs=EMPTY)
    assert {k: p.state for k, p in set_aside.places(db, alpha).items()} == {"admin-units": EMPTY, "cloud-pcs": EMPTY}
    _run(db, alpha, "admin_units", "failed")
    _run(db, alpha, "cloud_pcs", "succeeded")
    # One failed, which it says. The other was read again, and the worker hasn't looked at what it found.
    assert {k: p.state for k, p in set_aside.places(db, alpha).items()} == {"admin-units": UNREAD}


def test_one_that_gets_something_to_show_is_new_for_two_weeks(db, alpha):
    def since(at=NOW):
        return set_aside.places(db, alpha, at)["admin-units"].since

    today = f"{NOW:%Y-%m-%d}"
    _judged(db, alpha, admin_units=SHOWS)
    assert since() == ""  # it always had
    _judged(db, alpha, admin_units=EMPTY)
    _judged(db, alpha, admin_units=UNREAD)  # a bad night in between
    assert since() == ""
    _judged(db, alpha, admin_units=SHOWS)
    assert since() == today
    _judged(db, alpha, NOW + timedelta(days=3), admin_units=SHOWS)
    assert since(NOW + timedelta(days=3)) == today
    assert since(NOW + timedelta(days=set_aside.NEW_DAYS)) == ""


def test_the_worker_judges_every_report(db, alpha):
    precomputed.refresh(db, store.get_tenant(db, alpha))
    stored = json.loads(db.execute("SELECT data FROM summary_cache WHERE kind = 'places'").fetchone()["data"])
    assert stored.keys() == data_reports.REPORTS.keys()
    for key, entry in stored.items():
        report = data_reports.build(db, store.get_tenant(db, alpha), key, opens=data_reports.everything)
        assert entry["state"] == set_aside.judge(report), key


def _shelf(page: str) -> str:
    found = re.search(r'<details class="report-group set-aside".*?</details>', page, re.S)
    return found.group(0) if found else ""


def _menu(page: str) -> str:
    return page[page.index('id="report-list"') : page.index('id="report-key"')]


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_menus_put_them_in_one_line_at_the_end(client, db, alpha, layout):
    make_user(db, "admin")
    db.execute("UPDATE users SET layout = ?", (layout,))
    login(client, "admin")
    pages = [f"/tenants/{alpha}/data/mfa", f"/tenants/{alpha}/data", f"/reports?tenant={alpha}"]
    for url in pages:  # nothing is put away until the worker has looked
        assert not _shelf(client.get(url).get_data(as_text=True))
    _judged(db, alpha, admin_units=EMPTY, access_reviews=LICENCE, quarantine=UNREAD, guests=SHOWS)
    for url in pages:
        page = client.get(url).get_data(as_text=True)
        shelf = _shelf(page)
        assert "2 reports with nothing to show" in shelf and "1 needs a licence, 1 is empty" in shelf, url
        assert "No administrative units" in shelf and " open>" not in shelf[:80], url
        assert shelf.count("<li ") == 2, url
        rest = page.replace(shelf, "")
        assert f'/tenants/{alpha}/data/admin-units"' not in rest, url
        assert re.search(r'data/quarantine".*?unread-tag">Not read<', rest, re.S), url
    # It opens as it always did, and its own menu shows where it is.
    page = client.get(f"/tenants/{alpha}/data/admin-units")
    assert page.status_code == 200
    page = page.get_data(as_text=True)
    assert '<details class="report-group set-aside" open>' in page and 'class="report-area">Admin rights<' in page
    assert 'value="admin-units" selected' in page
    # On a past day it's in its place: today's data says nothing about that day.
    db.execute("UPDATE runs SET finished_at = ?", ((NOW - timedelta(days=3)).strftime(precomputed.ISO),))
    url = f"/tenants/{alpha}/data/mfa"
    assert _shelf(client.get(url).get_data(as_text=True))
    past = client.get(f"{url}?on={NOW - timedelta(days=1):%Y-%m-%d}")
    assert past.status_code == 200 and not _shelf(past.get_data(as_text=True))


def test_a_favourite_stays_one(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    client.post("/reports/admin-units/favourite", data={"on": "1"})
    _judged(db, alpha, admin_units=EMPTY)
    menu = _menu(client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True))
    assert menu.index("admin-units") < menu.index("set-aside")


def test_new_is_said_beside_it(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    _judged(db, alpha, admin_units=EMPTY)
    _judged(db, alpha, admin_units=SHOWS)
    page = client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True)
    assert not _shelf(page) and re.search(r'data/admin-units"[^>]*>[^<]*<span class="new-tag">New<', page)


def test_a_report_stays_while_one_on_its_page_has_something(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    url = f"/tenants/{alpha}/data/mfa"
    _judged(db, alpha, risky_users=LICENCE, risk_detections=SHOWS)
    assert not _shelf(client.get(url).get_data(as_text=True))
    _judged(db, alpha, risky_users=LICENCE, risk_detections=LICENCE)
    assert "Risky users" in _shelf(client.get(url).get_data(as_text=True))


def test_a_client_learns_nothing_new(client, db, alpha):
    """Only the reports its portal shows are counted, a part it isn't shown changes nothing, and no reason is given."""
    make_user(db, "owner", role="client", tenants=(alpha,))
    shown = frozenset({"mfa", "admin-units", "risky-users", "access-reviews"})
    client_portal.save(db, client_portal.Choice(frozenset(), shown, frozenset()), "admin", tenant_id=alpha)
    login(client, "owner")
    _judged(db, alpha, admin_units=EMPTY, access_reviews=LICENCE, cloud_pcs=EMPTY, risky_users=SHOWS, teams=EMPTY)
    urls = (f"/tenants/{alpha}/data/mfa", f"/tenants/{alpha}/data", "/reports")
    before = {}
    for url in urls:
        page = client.get(url).get_data(as_text=True)
        shelf = _shelf(page)
        assert "2 reports with nothing to show" in shelf, url
        for word in ("licence", "empty", "No administrative units", "Needs", "Cloud PC"):
            assert word not in re.sub(r'(title|data-name)="[^"]*"|<span class="desc".*?</span>', "", shelf), (url, word)
        before[url] = shelf
    # What the MSP's own reports hold makes no difference to it.
    _judged(
        db, alpha, admin_units=EMPTY, access_reviews=LICENCE, risky_users=SHOWS, risk_detections=UNREAD, teams=SHOWS
    )
    for url in urls:
        page = client.get(url).get_data(as_text=True)
        assert _shelf(page) == before[url] and "unread-tag" not in page, url


def test_the_worst_findings_open_a_report_that_lists_them(db, alpha):
    from officesentry.reports import behind

    db.execute("DELETE FROM findings")
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'supported_windows', 'pc', 'high', 'OLD-PC', 'Windows 10', ?, ?)",
        (alpha, *[NOW.strftime(precomputed.ISO)] * 2),
    )
    found = lambda **kw: [w.key for w in behind.worst(db, alpha, NOW, opens=lambda key: True, **kw)]  # noqa: E731
    assert found() == ["laptop-replacement"]
    assert found(empty={"laptop-replacement"}) == ["devices"]  # no Intune, so the plan has nothing to show
