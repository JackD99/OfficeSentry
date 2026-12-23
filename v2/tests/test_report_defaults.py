"""Team default views (reports/defaults.py): set by an admin from a report's Views menu, followed by the page, its
downloads, Every row and scheduled emails, and never by a link that names its own view."""

from __future__ import annotations

import csv
import io
from html import unescape

from openpyxl import load_workbook

from officesentry.reports import defaults, views
from tests.conftest import login, make_user
from tests.seed import seed_tenant

KEY = "mailboxes"
DEFAULT = "x=forwarding/outside-the-organisation:Yes"


def _admin(client, db):
    make_user(db, "admin")
    login(client, "admin")


def _set(client, query=DEFAULT, key=KEY):
    return client.post(f"/admin/report-defaults/{key}", data={"query": query})


def test_chosen_follows_the_link_then_the_default(db):
    assert not defaults.chosen(db, KEY, {}).view
    defaults.store(db, KEY, DEFAULT + "&junk=1", "admin")
    assert defaults.query(db, KEY) == "x=forwarding%2Foutside-the-organisation%3AYes"
    chosen = defaults.chosen(db, KEY, {})
    assert chosen.applied and chosen.view.excluded == {("forwarding", "outside-the-organisation"): ["Yes"]}
    own = defaults.chosen(db, KEY, {"sort": "forwarding/mailbox:asc"})
    assert not own.applied and own.view.sorts and not own.view.excluded  # a link's own view wins
    off = defaults.chosen(db, KEY, {"default": "off"})
    assert not off.view and off.default  # every row, though a default exists
    assert defaults.summary(defaults.query(db, KEY)) == "1 value left out"
    assert defaults.summary("f=a/b:1&f=a/b:2&hide=a/c&top=a:25&omit=d&sort=a/b:asc") == (
        "2 filters, 1 column choice, 1 table left out, first 25 rows, sorted"
    )
    assert defaults.across_rows(views.View.parse("top=a:25&omit=d")).params() == [("omit", "d")]
    assert defaults.store(db, KEY, "nothing=1", "admin") == ""  # names no view: nothing stored
    assert defaults.remove(db, KEY, "admin") and not defaults.query(db, KEY)
    actions = [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]
    assert actions[-2:] == ["report_default_set", "report_default_removed"]


def test_an_admin_sets_a_default_that_the_page_and_downloads_follow(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _admin(client, db)
    base = f"/tenants/{alpha}/data/{KEY}"
    page = unescape(client.get(f"{base}?{DEFAULT}").get_data(as_text=True))
    assert "Make this the team's default" in page
    assert _set(client).status_code == 302
    page = unescape(client.get(base).get_data(as_text=True))
    assert ">1 of 3<" in page and "Team default" in page and "Make this the team's default" not in page
    # The tables' links say "not the default", so the last filter off shows every row.
    assert "default=off" in page
    assert "3" in unescape(client.get(f"{base}?default=off").get_data(as_text=True))
    assert ">1 of 3<" not in unescape(client.get(f"{base}?default=off").get_data(as_text=True))
    # Downloads without a view of their own follow the default; with default=off, every row.
    wb = load_workbook(io.BytesIO(client.get(f"{base}.xlsx").data))
    assert wb["Forwarding"].max_row == 2
    wb = load_workbook(io.BytesIO(client.get(f"{base}.xlsx?default=off").data))
    assert wb["Forwarding"].max_row == 4
    body = client.get(f"{base}.csv?section=1").get_data(as_text=True).lstrip("\ufeff")
    assert len(list(csv.reader(io.StringIO(body)))) == 2
    # A saved view or a link that names its own view isn't touched by it.
    page = unescape(client.get(f"{base}?sort=forwarding/mailbox:asc").get_data(as_text=True))
    assert ">1 of 3<" not in page
    # Settings → Report defaults lists it, and removing it opens the report on every row again.
    listing = unescape(client.get("/admin/report-defaults").get_data(as_text=True))
    assert "Mail forwarding" in listing and "1 value left out" in listing
    assert f'href="/across/{KEY}"' in listing  # the report across every client, where the default applies
    resp = client.post(f"/admin/report-defaults/{KEY}/remove")
    assert resp.headers["Location"].endswith("/admin/report-defaults")
    assert not defaults.query(db, KEY)
    assert ">1 of 3<" not in unescape(client.get(base).get_data(as_text=True))


def test_every_row_follows_the_default_without_its_row_limit(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    _admin(client, db)
    defaults.store(db, KEY, DEFAULT + "&top=forwarding:10", "admin")
    page = unescape(client.get(f"/across/{KEY}/rows/forwarding").get_data(as_text=True))
    assert "2 of 6" in page and "First 10 rows" not in page
    body = client.get(f"/across/{KEY}/rows/forwarding.csv").get_data(as_text=True).lstrip("\ufeff")
    assert len(list(csv.reader(io.StringIO(body)))) == 3


def test_only_settings_managers_set_or_remove_a_default(app, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    c = app.test_client()
    login(c, "analyst")
    assert _set(c).status_code == 403
    assert c.post(f"/admin/report-defaults/{KEY}/remove").status_code == 403
    assert c.get("/admin/report-defaults").status_code == 403
    page = unescape(c.get(f"/tenants/{alpha}/data/{KEY}?{DEFAULT}").get_data(as_text=True))
    assert "Make this the team's default" not in page
    assert not defaults.query(db, KEY)


def test_an_unknown_report_has_no_default(client, db):
    _admin(client, db)
    assert _set(client, key="nope").status_code == 404


def test_the_forms_go_back_to_the_clients_report_and_never_elsewhere(client, db, two_tenants):
    alpha, _ = two_tenants
    _admin(client, db)
    resp = client.post(f"/admin/report-defaults/{KEY}", data={"query": DEFAULT, "tenant_id": alpha})
    assert resp.headers["Location"].endswith(f"/tenants/{alpha}/data/{KEY}")
    # The way back is built from the client, not taken from the form: a client that isn't there is refused
    # before anything is stored, and a "next" address is ignored.
    defaults.remove(db, KEY, "admin")
    assert client.post(f"/admin/report-defaults/{KEY}", data={"query": DEFAULT, "tenant_id": 999}).status_code == 404
    assert not defaults.query(db, KEY)
    resp = client.post(f"/admin/report-defaults/{KEY}", data={"query": DEFAULT, "next": "https://evil.example/"})
    assert resp.headers["Location"].endswith("/admin/report-defaults")
