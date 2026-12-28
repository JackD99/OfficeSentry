"""A client nothing could be checked for never reads as a clean one, and a figure that is missing part of its
data never reads as the whole figure."""

from datetime import UTC, datetime, timedelta
from io import BytesIO
from types import SimpleNamespace

from openpyxl import load_workbook

from officesentry import delivery, grades, roles, store
from officesentry.checks import evaluate
from officesentry.reports import export, findings_report, identity_reports, monthly_review, rollups, summary
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import SKUS, seed_tenant
from tests.test_api import BASE, issue
from tests.test_identity_reports import price
from tests.test_roles import role_user, store_user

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
    assert "Not all counted:</strong> Not checked yet" in page
    assert "No check has been able to run" in page
    assert "Not checked yet" not in client.get(f"/tenants/{alpha}/findings").get_data(as_text=True)
    # The same once only a Secure Score is held: data was collected, and still no check can run.
    db.execute("DELETE FROM findings WHERE tenant_id = ?", (alpha,))
    _only_secure_score(db, alpha)
    assert "Not all counted:</strong> Not checked yet" in client.get(f"/tenants/{alpha}/findings").get_data(
        as_text=True
    )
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


def _only_tenant_profile(db, tenant_id):
    """Only the licences collected: a couple of checks can run, and most can't."""
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector != 'tenant_profile'", (tenant_id,))
    db.execute("DELETE FROM findings WHERE tenant_id = ?", (tenant_id,))


def test_a_client_few_checks_ran_for_shows_no_zero_findings(client, db, two_tenants, full_client_portal):
    """What the few checks found is true; a severity they found nothing at isn't known to be clean."""
    alpha, bravo = two_tenants
    for t in (alpha, bravo):
        seed_tenant(db, t)
    _only_tenant_profile(db, alpha)
    data = monthly_review.rollup_row(db, store.get_tenant(db, alpha))
    ran, total = data["checked"], data["checked"] + data["unavailable"]
    assert 0 < ran < total / 2
    found = {s: n for s, n in data["counts"].items() if n}
    assert "critical" not in found and "high" not in found
    note = f"Only {ran} of {total} checks could run"

    review = rollups.review_rollup(db, [store.get_tenant(db, t) for t in (alpha, bravo)], NOW)
    row, whole = review.rows
    assert row.partly == note and not row.note and (row.values["open"] or {}) == found
    assert not whole.partly and set(whole.values["open"]) >= {"critical", "high", "medium", "low"}
    table = review.to_table()
    assert table.rows[0][table.columns.index("Open findings: critical")] == "" and table.rows[0][-1] == note
    assert row.values["waste"] == "Users not collected yet" and review.total_row().values["waste"] == "Not known"
    assert review.total_row().values["open"]["critical"] == whole.values["open"]["critical"]

    # Nor does it count as better than its peers.
    stored = {"kpis": [], "counts": data["counts"], "checked": ran, "unavailable": total - ran}
    assert grades._peer_row(None, stored).severe is None

    _, header = issue(db, make_user(db, "owner"))
    findings = client.get(f"{BASE}/clients/{alpha}", headers=header).json["data"]["findings"]
    assert findings["note"] == note and (findings["open"] or {"critical": None})["critical"] is None
    assert client.get(f"{BASE}/clients/{alpha}/findings", headers=header).json["note"] == note

    make_user(db, "admin")
    login(client, "admin")
    assert note in client.get("/").get_data(as_text=True)
    assert "too few checks could run" in client.get(f"/tenants/{alpha}/grade").get_data(as_text=True)
    client.post("/logout")
    make_user(db, "reader", role="client", tenants=[alpha])
    login(client, "reader")
    home = client.get("/").get_data(as_text=True)
    assert "none critical or high" not in home


def test_how_many_checks_ran_goes_with_the_findings(client, db, two_tenants):
    """Someone who opens a client's findings on Bravo and not on Alpha reads how many checks ran for Bravo only,
    in the API's lists and in the downloads across clients, as on the Clients page."""
    alpha, bravo = two_tenants
    for t in (alpha, bravo):
        seed_tenant(db, t)
        _only_tenant_profile(db, t)
    said = monthly_review.checks_note(monthly_review.rollup_row(db, store.get_tenant(db, alpha)))
    assert said.startswith("Only ")
    uid = role_user(db, "engineer", "second_line", tenants=[alpha, bravo])
    _, header = issue(db, uid)

    def notes():
        return {c["id"]: c["note"] for c in client.get(f"{BASE}/clients", headers=header).json["data"]}

    assert notes() == {alpha: said, bravo: said}
    roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override("reports.security", alpha, False)])
    assert notes() == {alpha: None, bravo: said}
    assert "checks could run" not in client.get(f"{BASE}/clients/{alpha}", headers=header).text
    compared = client.get(f"{BASE}/across/review", headers=header).json["data"]
    assert [r["client"]["id"] for r in compared] == [bravo]
    login(client, "engineer")
    page = client.get("/across/review.csv").text
    assert "Alpha Ltd" not in page and said in page


def test_a_client_few_checks_ran_for_says_the_same_on_its_own_pages(client, db, two_tenants):
    """Its Overview, Findings page, review workbook and the team's digest agree with the Clients page."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _only_tenant_profile(db, alpha)
    tenant = store.get_tenant(db, alpha)
    row = monthly_review.rollup_row(db, tenant)
    note = f"Only {row['checked']} of {row['checked'] + row['unavailable']} checks could run"
    assert not row["counts"]["critical"] and not row["counts"]["high"]

    tiles = {t.label: t for t in findings_report.build(db, tenant).tiles}
    severe = tiles["Critical or high"]
    assert severe.value == "–" and severe.tone is None and severe.rows is None
    assert tiles["Open findings"].foot == note and tiles["Open findings"].tone != "ok"
    make_user(db, "admin")
    login(client, "admin")
    for layout in ("previous", "compare"):
        db.execute("UPDATE users SET layout = ? WHERE username = 'admin'", (layout,))
        overview = client.get(f"/tenants/{alpha}").get_data(as_text=True)
        assert note in overview and "0 critical" not in overview and "0 high" not in overview
        assert "that could run passed" not in overview

    book = load_workbook(BytesIO(export.to_xlsx(monthly_review.build(db, tenant))))
    cover = [[str(c) for c in line if c is not None] for line in book.worksheets[0].iter_rows(values_only=True)]
    assert any("Checks needing attention" in line and note in line[-1] for line in cover)

    digest = delivery.digest_data(db, "weekly", NOW)
    mine = next(r for r in digest["rows"] if r["tenant"]["id"] == alpha)
    assert "critical" not in mine["open"] and "high" not in mine["open"]
    sheet = load_workbook(BytesIO(delivery.digest_xlsx(digest)))["Clients"]
    line = next(r for r in sheet.iter_rows(values_only=True) if r[0] == tenant["name"])
    assert line[1] is None and line[2] is None


def test_a_figure_with_no_value_has_not_stayed_the_same(client, db, two_tenants):
    kpi = monthly_review.Kpi("mfa.registered_pct", "Users with MFA", None, "%", previous=80)
    assert not kpi.unchanged
    assert monthly_review.Kpi("x", "X", 80, previous=80).unchanged and not monthly_review.Kpi("x", "X", 80).unchanged


def test_licence_waste_says_why_it_has_no_figure_once(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    for sku in SKUS:
        price(db, sku["skuPartNumber"], 10)
    make_user(db, "admin")
    login(client, "admin")
    report = monthly_review.build(db, store.get_tenant(db, alpha), NOW)
    waste = next(k for k in report.kpis if k.key == "waste").value
    # The same amount, to the penny, on the overview, the clients table and the review.
    for page in (f"/tenants/{alpha}", "/", "/clients", f"/tenants/{alpha}/report"):
        assert f"£{waste:,.2f}" in client.get(page).get_data(as_text=True), page
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = 'users'", (alpha,))
    page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    tile = page[page.index("Licence waste / month") :]
    assert tile[: tile.index("</li>")].count("Users not collected yet") == 1
    report = monthly_review.build(db, store.get_tenant(db, alpha), NOW)
    book = load_workbook(BytesIO(export.to_xlsx(report)))
    (line,) = [r for r in book["Summary"].iter_rows(values_only=True) if "Licence waste / month (GBP)" in r]
    assert line.count("Users not collected yet") == 1


def test_old_and_partial_data_is_said_on_the_review_and_in_the_workbook(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    db.execute("UPDATE runs SET status = 'succeeded' WHERE tenant_id = ?", (alpha,))
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    assert "Out of date:" not in page and "Partial:" not in page
    db.execute("UPDATE runs SET status = 'partial' WHERE tenant_id = ? AND collector = 'mailboxes'", (alpha,))
    old = (NOW - timedelta(days=4)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ? WHERE tenant_id = ? AND collector = 'users'", (old, alpha))
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    assert page.count("Out of date:") == 1 and page.index("Out of date:") < page.index("At a glance</h2>")
    assert "Mailboxes was only partly collected" in page
    book = load_workbook(BytesIO(export.to_xlsx(monthly_review.build(db, store.get_tenant(db, alpha), NOW))))
    status = {r[0]: r[2] for r in book["Data freshness"].iter_rows(values_only=True) if len(r) > 2}
    assert (
        status["Mailboxes"] == "Partial"
        and status["Users"] == "Out of date"
        and status["Groups and Teams"] == "Up to date"
    )


def test_a_quiet_month_is_not_called_the_first_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = monthly_review.build(db, store.get_tenant(db, alpha), NOW)
    report.resolved, report.new_count, report.changes = [], 0, []
    assert report.first_report
    assert any("first report with this data" in p for p in summary.monthly(report).paragraphs)
    report.first_report = False
    said = " ".join(summary.monthly(report).paragraphs)
    assert "first report" not in said and "nothing new came up, nothing was fixed" in said


def test_unused_licences_say_which_accounts_could_not_be_counted():
    line = SimpleNamespace(unassigned=5, on_disabled_users=1, on_stale_users=3)
    where = identity_reports._where_unused
    assert where([line], True, True) == "5 unassigned, 1 on disabled, 3 on inactive accounts"
    assert where([line], True, False) == "5 unassigned, 1 on disabled accounts; inactive accounts not known"
    assert where([line], False, False) == "5 unassigned"  # the figure's own note says Users wasn't collected


def test_forwarding_does_not_pass_on_half_the_data(db, two_tenants):
    """Mailbox settings and inbox rules both forward mail. With one never collected, what the other shows is true,
    but finding nothing isn't a pass."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)

    def check(without=None, empty=()):
        snap = TenantSnapshot(db, store.get_tenant(db, alpha))
        snap.runs.pop(without, None)
        real = snap.objects
        snap.objects = lambda c, k: [] if (k in empty and c in snap.runs) else real(c, k)
        return next(r for r in evaluate(snap, NOW) if r.key == "external_forwarding")

    both = check()
    assert both.status == "fail" and "there may be more" not in both.summary
    half = check(without="inbox_rules")
    assert half.status == "fail" and "there may be more: inbox rules haven't been collected yet" in half.summary
    nothing = check(without="inbox_rules", empty=("mailbox",))
    assert nothing.status == "unavailable" and "inbox rules haven't been collected yet" in nothing.summary
    nothing = check(without="mailboxes", empty=("inbox_rule",))
    assert nothing.status == "unavailable" and "mailbox settings haven't been collected yet" in nothing.summary
    assert check(empty=("mailbox", "inbox_rule")).status == "pass"
