"""A client nothing could be checked for never reads as a clean one, and a figure that is missing part of its
data never reads as the whole figure."""

from datetime import UTC, datetime

from officesentry import grades, store
from officesentry.reports import monthly_review, rollups
from tests.conftest import login, make_user
from tests.seed import SKUS, seed_tenant
from tests.test_api import BASE, issue
from tests.test_identity_reports import price

NOW = datetime.now(UTC)


def _only_secure_score(db, tenant_id):
    """Every source's collection gone except Secure Score: the client has a figure, and no check can run."""
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector != 'secure_score'", (tenant_id,))


def test_a_client_no_check_ran_for_has_no_findings_figures(db, two_tenants):
    """Bravo was never collected and Alpha only has its Secure Score: neither says "0 open findings"."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    assert monthly_review.rollup_row(db, store.get_tenant(db, alpha))["checked"] > 0
    _only_secure_score(db, alpha)
    tenants = [store.get_tenant(db, t) for t in (alpha, bravo)]
    assert [monthly_review.rollup_row(db, t)["checked"] for t in tenants] == [0, 0]
    review = rollups.review_rollup(db, tenants, NOW)
    scored, never = review.rows
    assert never.note == "No data collected yet." and not scored.note
    assert scored.values["secure_score.pct"] is not None
    for row in review.rows:
        assert row.values["open"] is None and row.values["new"] is None
    assert never.values["resolved"] is None
    assert review.total_row() is None or "open" not in review.total_row().values
    table = review.to_table()
    first = table.columns.index("Open findings: critical")
    for line in table.rows:
        assert line[first : first + 5] == ["", "", "", "", ""], line


def test_the_api_gives_null_findings_with_a_note_when_no_check_ran(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _, header = issue(db, make_user(db, "owner"))
    checked = client.get(f"{BASE}/clients/{alpha}", headers=header).json["data"]["findings"]
    assert isinstance(checked["open"], dict) and checked["note"] is None
    assert client.get(f"{BASE}/clients/{bravo}", headers=header).json["data"]["findings"] == {
        "open": None,
        "new_4_weeks": None,
        "fixed_4_weeks": None,
        "note": "No check could run yet",
    }
    found = client.get(f"{BASE}/clients/{alpha}/findings", headers=header).json
    assert found["total"] > 0 and found["note"] is None
    assert client.get(f"{BASE}/clients/{bravo}/findings", headers=header).json["note"] == "No check could run yet"
    listed = {c["id"]: c for c in client.get(f"{BASE}/clients", headers=header).json["data"]}
    assert listed[bravo]["figures"]["open_findings"] is None
    assert isinstance(listed[alpha]["figures"]["open_findings"], dict)


def test_an_unchecked_client_is_not_better_than_its_peers():
    """Its 0 open findings would beat every other client and pull their median down."""
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    assert grades._peer_row(None, {"kpis": [], "counts": counts, "checked": 0}).severe is None
    assert grades._peer_row("A", {"kpis": [], "counts": counts, "checked": 12}).severe == 0
    assert grades._peer_row("A", {"kpis": [], "counts": counts}).severe == 0  # a row stored before 2.8.0


def test_the_client_home_and_findings_pages_say_not_checked_yet(client, db, two_tenants, full_client_portal):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{bravo}/findings").get_data(as_text=True)
    assert page.count("Not checked yet") == 2 and "tone-ok" not in page
    assert "No check has been able to run" in page
    assert "Not checked yet" not in client.get(f"/tenants/{alpha}/findings").get_data(as_text=True)
    # The same once only a Secure Score is held: data was collected, and still no check can run.
    db.execute("DELETE FROM findings WHERE tenant_id = ?", (alpha,))
    _only_secure_score(db, alpha)
    assert client.get(f"/tenants/{alpha}/findings").get_data(as_text=True).count("Not checked yet") == 2
    client.post("/logout")
    make_user(db, "reader", role="client", tenants=[bravo])
    login(client, "reader")
    home = client.get("/").get_data(as_text=True)
    assert "Checks needing attention" in home and "none critical or high" not in home
    assert "collected never" not in home
    assert home.count("Not checked yet") >= 2  # the verdict and the tile


def test_licence_waste_has_no_figure_until_the_users_are_collected(db, two_tenants):
    """Without the users, only unassigned licences can be counted: that part alone would read as all the waste."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    for sku in SKUS:
        price(db, sku["skuPartNumber"], 10)
    whole = monthly_review.build(db, store.get_tenant(db, alpha), NOW)
    assert next(k for k in whole.kpis if k.key == "waste").value is not None and whole.licences.users_known
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = 'users'", (alpha,))
    report = monthly_review.build(db, store.get_tenant(db, alpha), NOW)
    waste = next(k for k in report.kpis if k.key == "waste")
    assert (waste.value, waste.note) == (None, "Users not collected yet")
    assert report.licences.monthly_waste is None and report.licences.lines
    row = rollups.review_rollup(db, [store.get_tenant(db, alpha)], NOW).rows[0]
    assert row.values["waste"] == "Users not collected yet"
