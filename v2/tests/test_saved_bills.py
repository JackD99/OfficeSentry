"""Distributors' bills went in 2.32. What an install had saved stays, an Administrator can download it, and it still
goes after its months or with its client. ``fixtures/bills_2_31.sql`` was written by 2.31.0's own code."""

from contextlib import closing
from datetime import UTC, datetime
from io import BytesIO
from pathlib import Path

import pytest
from openpyxl import load_workbook

from officesentry import bills, permissions, retention, roles, store
from officesentry import db as db_module
from officesentry.db import connect, migrate
from officesentry.lifecycle import delete_tenant
from officesentry.web import create_app
from tests.conftest import login, make_user

SAVED = (Path(__file__).parent / "fixtures" / "bills_2_31.sql").read_text(encoding="utf-8")
SCHEMA_2_31 = 134
FILE = "/admin/retention/distributors-bills.xlsx"
GONE = "The distributors&#39; bills page has gone."


@pytest.fixture
def upgraded(cfg, monkeypatch):
    """A 2.31 install with two saved bills, updated to this version. The app and its database."""
    every = db_module.migration_files()
    with closing(connect(cfg.db_path)) as old:
        monkeypatch.setattr(db_module, "migration_files", lambda: [f for f in every if f[0] <= SCHEMA_2_31])
        assert migrate(old) == SCHEMA_2_31
        old.executescript(SAVED)
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    with closing(connect(cfg.db_path)) as conn:
        migrate(conn)
        yield create_app(cfg), conn


def person(app, conn, name: str, role: str = "admin", role_id: int | None = None):
    made = make_user(conn, name, role=role)
    if role_id:
        conn.execute("UPDATE users SET role_id = ? WHERE id = ?", (role_id, made))
    client = app.test_client()
    login(client, name)
    return client


def custom(conn, name: str) -> int:
    return conn.execute("SELECT id FROM roles WHERE name = ?", (name,)).fetchone()[0]


def sheet(book, title: str) -> list[dict]:
    head, *rows = book[title].iter_rows(values_only=True)
    return [dict(zip(head, r, strict=True)) for r in rows]


def test_an_updated_install_keeps_its_bills_and_downloads_them(upgraded):
    app, conn = upgraded
    boss = person(app, conn, "boss")
    page = boss.get("/admin/retention").get_data(as_text=True)
    assert f'href="{FILE}"' in page and "60 months" in page  # and the period somebody had chosen
    got = boss.get(FILE)
    assert got.status_code == 200 and 'filename="distributors-bills.xlsx"' in got.headers["Content-Disposition"]
    book = load_workbook(BytesIO(got.data))
    # Whose a line is: said by its own name, by what somebody matched, and nobody's when it was left out.
    lines = [
        (x["Month"], x["Distributor"], x["Client"] or "", x["Product"], x["How many"], x["Amount before tax"])
        for x in sheet(book, "Lines")
    ]
    assert lines == [
        ("2026-12", "Fabrikam Supply", "Alpha Ltd", "Visio Plan 2", 1, 11.25),
        ("2026-11", "Northwind Cloud", "Alpha Ltd", "Microsoft 365 Business Premium", 12, 199.2),
        ("2026-11", "Northwind Cloud", "Bravo Ltd", "Microsoft 365 Business Basic", 5, 22.5),
        ("2026-11", "Northwind Cloud", "", "Exchange Online (Plan 1)", 2, 6.2),
    ]
    assert not [c for ws in book for row in ws.iter_rows() for c in row if c.data_type == "f"]  # "=1+1 Ltd" is a name
    assert [(b["Month"], b["Lines"], b["Added by"]) for b in sheet(book, "Bills")] == [
        ("2026-12", 1, "jo"),
        ("2026-11", 3, "jo"),
    ]
    assert {n["On the bill"]: n["Matched to"] for n in sheet(book, "Names matched")} == {
        "Bravo Trading": "Bravo Ltd",
        "=1+1 Ltd": "Left out",
    }
    assert [(e["Client"], e["Licence"], e["Note"]) for e in sheet(book, "Bought elsewhere")] == [
        ("Alpha Ltd", "Visio Plan 2", "Bought from Microsoft")
    ]
    logged = conn.execute("SELECT detail FROM audit_log WHERE action = 'report_downloaded'").fetchall()
    assert [r["detail"] for r in logged] == ["distributors-bills.xlsx"]
    boss.post("/admin/trouble/lock")
    assert boss.get(FILE).status_code == 503  # nothing leaves while somebody may have got in


def test_only_an_administrator_downloads_them(upgraded):
    """What the MSP pays was never shown to somebody for holding Settings, so it isn't now."""
    app, conn = upgraded
    role = roles.create(conn, "boss", "Settings", "", permissions.STAFF, permissions.ALL_CLIENTS, ["settings.manage"])
    keeper = person(app, conn, "keeper", "analyst", role)
    page = keeper.get("/admin/retention").get_data(as_text=True)
    assert "An Administrator can download them" in page and FILE not in page
    assert keeper.get(FILE).status_code == 403


def test_an_install_without_any_never_hears_of_them(client, db):
    make_user(db, "boss")
    login(client, "boss")
    page = client.get("/admin/retention").get_data(as_text=True)
    assert "istributor" not in page and 'type="hidden" name="bill_months" value="25"' in page
    assert client.get(FILE).status_code == 404
    # Without its period on the page, saving another leaves this one as it was.
    kept = client.get("/bills", follow_redirects=True).get_data(as_text=True)
    assert GONE in kept and "download" not in kept.split(GONE)[1].split("</div>")[0]


@pytest.mark.parametrize("path", ["/bills", "/bills/2", "/bills/names", "/bills/month/2026-11.xlsx"])
def test_an_old_address_opens_seats_to_bill_and_says_so(upgraded, path):
    app, conn = upgraded
    boss = person(app, conn, "boss")
    went = boss.get(path)
    assert went.status_code == 302 and went.location == "/seats"
    page = boss.get(went.location).get_data(as_text=True)
    assert page.count(GONE) == 1 and "An Administrator can download the bills saved here" in page


def test_a_role_that_had_bills_still_loads_saves_and_works(upgraded):
    app, conn = upgraded
    boss = person(app, conn, "boss")
    role = custom(conn, "Buyer and accounts")
    assert roles.get(conn, role).capabilities == {"billing.view", "clients.compare"}
    page = boss.get(f"/admin/roles/{role}").get_data(as_text=True)
    assert "Buyer and accounts" in page and "bills.manage" not in page
    form = {"name": "Accounts", "scope": permissions.ALL_CLIENTS, "capabilities": ["billing.view", "clients.compare"]}
    assert "Saved" in boss.post(f"/admin/roles/{role}", data=form, follow_redirects=True).get_data(as_text=True)
    buyer = person(app, conn, "buyer", "analyst", role)
    assert buyer.get("/seats").status_code == 200
    # One that had nothing else opens a page still, and an old bookmark takes it there.
    only = person(app, conn, "only", "analyst", custom(conn, "Buyer"))
    page = only.get("/bills", follow_redirects=True)
    assert page.status_code == 200 and GONE in page.get_data(as_text=True)
    # And somebody given it by themselves, on every client or on one.
    row = conn.execute("SELECT * FROM users WHERE username = 'only'").fetchone()
    for tenant in (None, 1):
        conn.execute(
            "INSERT INTO user_access (user_id, capability, tenant_id, allow, created_at, created_by)"
            " VALUES (?, 'bills.manage', ?, 1, '2026-12-01T00:00:00Z', 'jo')",
            (row["id"], tenant),
        )
    assert roles.access_for(conn, row).capabilities == frozenset()
    assert boss.get(f"/admin/users/{row['id']}").status_code == 200


def test_a_deleted_clients_lines_still_go(upgraded):
    _, conn = upgraded
    delete_tenant(conn, store.get_tenant(conn, 1), "boss")
    assert [r["customer"] for r in conn.execute("SELECT customer FROM bill_lines ORDER BY id")] == [
        "Bravo Trading",
        "=1+1 Ltd",
    ]
    delete_tenant(conn, store.get_tenant(conn, 2), "boss")
    assert [r["customer"] for r in conn.execute("SELECT customer FROM bill_lines")] == ["=1+1 Ltd"]
    assert [r["removed"] for r in conn.execute("SELECT removed FROM bills ORDER BY id")] == [2, 1]
    assert not conn.execute("SELECT COUNT(*) FROM bill_elsewhere").fetchone()[0]


def test_bills_still_go_after_their_months_and_a_file_never_finished_after_a_day(upgraded, cfg):
    _, conn = upgraded
    conn.execute(
        "INSERT INTO bills (distributor, month, state, file_hash, uploaded_by, uploaded_at)"
        " VALUES ('N', '2026-12', 'draft', 'x', 'jo', '2026-12-20T00:00:00Z')"
    )
    now = datetime(2026, 12, 29, tzinfo=UTC)
    retention.apply(conn, cfg, now)
    assert [(b["month"], b["state"]) for b in conn.execute("SELECT * FROM bills ORDER BY month")] == [
        ("2026-11", "kept"),
        ("2026-12", "kept"),
    ]
    conn.execute("UPDATE settings SET value = '1' WHERE key = 'retention.bill_months'")
    assert retention.dry_run(conn, retention.plan(conn, cfg), cfg.timezone, now)["bill_months"] == 1
    retention.apply(conn, cfg, now)
    assert [r["month"] for r in conn.execute("SELECT month FROM bills")] == ["2026-12"] and bills.any_saved(conn)
