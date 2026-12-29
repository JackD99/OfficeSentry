"""A client's figures that someone can't open stay out of the Clients page's source and order, out of the
monthly review's files (``across.narrow``), out of the API's list of clients and out of the medians on another
client's Grade page."""

import csv
import io
import re

import openpyxl
import pytest

from officesentry import grades, roles, store
from officesentry.reports import documents, monthly_review, rollups

from .conftest import login
from .seed import seed_tenant
from .test_api import BASE, issue
from .test_not_checked import _only_tenant_profile
from .test_roles import role_user, store_user


@pytest.fixture
def signed_in(client, db, two_tenants):
    """Sign in someone who sees both clients, with these areas closed on the second one."""
    alpha, bravo = two_tenants
    for t in two_tenants:
        seed_tenant(db, t)
    uid = role_user(db, "ana", "second_line", tenants=[alpha, bravo])

    def close(*areas):
        roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override(a, bravo, False) for a in areas])
        db.commit()
        login(client, "ana")

    return close


def _row(page: str, name: str) -> str:
    return re.search(rf'<tr data-name="{name}.*?</tr>', page, re.S).group(0)


def _sorts(row: str) -> list[str]:
    return re.findall(r'data-sort="([^"]*)"', row)[1:]  # after the client's name


def test_the_page_source_leaves_out_closed_figures(client, signed_in):
    signed_in("reports.security", "reports.tenant", "reports.identity")
    page = client.get("/").get_data(as_text=True)
    assert any(_sorts(_row(page, "alpha")))
    assert not any(v for v in _sorts(_row(page, "bravo")) if v != "0")


def test_the_reviews_files_leave_out_closed_figures(client, signed_in, monkeypatch):
    signed_in("reports.tenant", "reports.identity")
    alpha, bravo = (
        {r["Client"]: r for r in csv.DictReader(io.StringIO(client.get("/across/review.csv").text.lstrip("\ufeff")))}[n]
        for n in ("Alpha Ltd", "Bravo Inc")
    )
    closed = ("Secure Score %", "Users with MFA %", "Privileged accounts", "Licensed users")
    assert all(alpha[c] for c in closed) and not any(bravo[c] for c in closed)
    assert bravo["Open findings: high"] == alpha["Open findings: high"] != ""  # findings are still open to them
    sheets = openpyxl.load_workbook(io.BytesIO(client.get("/across/review.xlsx").data))
    line = next(r for ws in sheets for r in ws.iter_rows(values_only=True) if "Bravo Inc" in r)
    assert 42 not in line and 33.3 not in line

    drawn, built = {}, documents.rollup
    monkeypatch.setattr(documents, "rollup", lambda data, *more: drawn.update(rollup=data) or built(data, *more))
    client.get("/across/review.pdf")
    review = drawn["rollup"]
    row = next(r for r in review.rows if r.tenant["name"] == "Bravo Inc")
    assert "open" in row.values and "secure_score.pct" not in row.values
    total = review.total_row()
    assert "open" in total.values and "admins.privileged_principals" not in total.values


def test_the_order_says_nothing_about_closed_findings(client, db, two_tenants, signed_in, monkeypatch):
    alpha, bravo = two_tenants
    built = rollups.review_rollup

    def worse_bravo(*args, **kwargs):
        review = built(*args, **kwargs)
        for r in review.rows:
            r.attention = 9 if r.tenant["id"] == bravo else 1
        return review

    monkeypatch.setattr(rollups, "review_rollup", worse_bravo)

    def order():
        page = client.get("/").get_data(as_text=True)
        return [int(i) for i in re.findall(r'<tr data-name="[^"]*">.*?href="/tenants/(\d+)"', page, re.S)]

    signed_in()
    assert order() == [bravo, alpha]
    signed_in("reports.security")
    assert order() == [alpha, bravo]


def test_a_median_leaves_out_the_figures_closed_on_a_peer(client, db, two_tenants, connection_id):
    """With two others, one of them known, the median would give the other's figure back."""
    alpha, bravo = two_tenants
    charlie = store.create_tenant(db, "Charlie Co", "charlie.onmicrosoft.com", connection_id)
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    for tid in (alpha, bravo, charlie):
        seed_tenant(db, tid)
    for key, figure in (("secure_score.pct", 91.7), ("mfa.registered_pct", 83.1)):
        db.execute("UPDATE metrics SET value = ? WHERE tenant_id = ? AND key = ?", (figure, bravo, key))
    db.execute("DELETE FROM rollup_cache")
    tenants = db.execute("SELECT * FROM tenants ORDER BY id").fetchall()
    grades.rows(db, tenants)
    known = {t["id"]: monthly_review.rollup_row(db, t, cached=True)["kpis"] for t in tenants}[charlie]
    uid = role_user(db, "ana", "second_line", tenants=[alpha, bravo, charlie])

    def medians(*areas) -> dict[str, str]:
        roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override(a, bravo, False) for a in areas])
        db.commit()
        login(client, "ana")
        card = client.get(f"/tenants/{alpha}/grade").text.split('id="comparison"')[1].split("</section>")[0]
        return dict(re.findall(r"<td>([^<]+)</td>.*?data-label=\"Median\">(.*?)</td>", card, re.S))

    score, mfa = (known[k].value for k in ("secure_score.pct", "mfa.registered_pct"))
    everything = medians()
    assert everything["Secure Score"] != f"{score:g}%" and everything["Users with MFA"] != f"{mfa:g}%"
    closed = medians("reports.tenant")
    assert closed["Secure Score"] == f"{score:g}%" and closed["Users with MFA"] == everything["Users with MFA"]
    assert medians("reports.identity")["Users with MFA"] == f"{mfa:g}%"


def test_the_api_says_how_many_checks_ran_only_with_findings(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _only_tenant_profile(db, alpha)
    uid = role_user(db, "ana", "second_line", tenants=[alpha])
    tokens = roles.Override("api.tokens", None, True)
    roles.set_overrides(db, "owner", store_user(db, uid), [tokens])
    _, header = issue(db, uid)

    def notes(*closed):
        """What the list of clients, one client and the monthly review for all clients say beside its figures."""
        roles.set_overrides(db, "owner", store_user(db, uid), [tokens, *closed])
        db.commit()
        listed, one, review = (
            client.get(f"{BASE}/{path}", headers=header).json["data"]
            for path in ("clients", f"clients/{alpha}", "across/review")
        )
        return [listed[0]["note"], one["note"], *(row["note"] for row in review)]

    opened = notes()
    assert len(opened) == 3 and all("checks could run" in n for n in opened)
    # The review of all clients leaves the client out altogether.
    assert notes(roles.Override("reports.security", alpha, False)) == [None, None]
