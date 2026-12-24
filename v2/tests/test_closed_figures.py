"""A client's figures that someone can't open stay out of the Clients page's source and order, and out of the
monthly review's files (``across.narrow``)."""

import csv
import io
import re

import openpyxl
import pytest

from officesentry import roles
from officesentry.reports import rollups

from .conftest import login
from .seed import seed_tenant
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

    drawn = {}
    monkeypatch.setattr(
        "officesentry.web.across.pdf_response", lambda _t, _n, rollup: drawn.update(rollup=rollup) or "ok"
    )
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
        return [int(i) for i in re.findall(r'<tr id="compare-(\d+)"', client.get("/").get_data(as_text=True))]

    signed_in()
    assert order() == [bravo, alpha]
    signed_in("reports.security")
    assert order() == [alpha, bravo]
