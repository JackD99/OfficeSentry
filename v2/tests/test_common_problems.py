"""Checks for every client: which problems are most common, and who has them."""

import re

from officesentry.reports import rollups
from officesentry.reports.rollups import CheckCell, CheckMatrix, CheckRow
from tests.conftest import login, make_user
from tests.seed import seed_tenant


def _row(name, **cells):
    return CheckRow({"id": 1, "name": name, "tenant_ref": name.lower()}, cells)


def _fail(severity, count=1):
    return CheckCell("fail", f"{count} found", severity, count)


def test_the_problem_most_clients_have_comes_first_and_only_failing_counts():
    checks = [("a", "A", "Email"), ("b", "B", "Email"), ("c", "C", "Devices"), ("d", "D", "Devices")]
    rows = [
        _row("One", a=_fail("high"), b=_fail("low", 9), c=CheckCell("pass", ""), d=CheckCell("accepted", "")),
        _row("Two", a=CheckCell("unavailable", ""), b=_fail("medium"), c=_fail("critical"), d=CheckCell("pass", "")),
        CheckRow({"id": 3, "name": "Three", "tenant_ref": "three"}, note="No data yet"),
    ]
    found = CheckMatrix(checks, rows, None).problems()
    assert [(p.key, p.severity, [t["name"] for t, _ in p.clients]) for p in found] == [
        ("b", "medium", ["Two", "One"]),  # at two clients, the worse one first
        ("c", "critical", ["Two"]),  # then by how bad it is
        ("a", "high", ["One"]),
    ]
    assert [p.key for p in CheckMatrix(checks, rows, None).problems(checks[2:])] == ["c"]


def test_the_page_names_each_client_and_opens_its_findings(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/checks").get_data(as_text=True)
    found = rollups.check_matrix(db, [dict(t) for t in db.execute("SELECT * FROM tenants ORDER BY id")]).problems()
    assert re.findall(r'<details class="job" id="check-([^"]+)"', page) == [p.key for p in found]
    both = next(p for p in found if len(p.clients) == 2)
    job = page.split(f'id="check-{both.key}"')[1].split("</details>")[0]
    assert f"/tenants/{alpha}/findings#check-{both.key}" in job and f"/tenants/{bravo}/findings#check-{both.key}" in job
    severe = client.get("/across/checks?severity=severe").get_data(as_text=True)
    wanted = [p.key for p in found if p.severity in ("critical", "high")]
    assert re.findall(r'<details class="job" id="check-([^"]+)"', severe) == wanted
    # The squares are one click away, and a link to a category's checks by name still opens them.
    assert 'href="/across/checks?view=squares"' in page
    for squares in ("?view=squares", "?category=email"):
        assert 'id="check-matrix"' in client.get(f"/across/checks{squares}").get_data(as_text=True)
    alone = client.get(f"/across/checks?check={both.key}").get_data(as_text=True)
    assert alone.count('<details class="job"') == 1 and "<details" in alone


def test_someone_sees_only_their_own_clients(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    page = client.get("/across/checks").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo" not in page and f"/tenants/{bravo}/" not in page
