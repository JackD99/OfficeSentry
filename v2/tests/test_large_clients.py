"""What keeps the largest clients' pages and nightly work quick, checked by what's read and built rather than by the
clock, and that none of it changes a figure."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import data_reports, month_changes
from officesentry.reports.registry import DECLARED
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant
from tests.test_rollups import _backdate


@pytest.fixture
def two_nights(db, two_tenants):
    """A client collected 35 days ago and today."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 35)
    seed_tenant(db, alpha)
    return store.get_tenant(db, alpha)


def test_a_report_says_whether_what_changed_compares_it(db, two_nights):
    """``compared=False`` and the tables' own ``compare`` agree, or a report's changes would be missed, or it would
    be built as it stood at the start of the period for nothing."""
    snap = TenantSnapshot(db, two_nights)
    for key, declared in DECLARED.items():
        report = data_reports.build(db, two_nights, key, snap=snap, opens=data_reports.everything)
        if report.sections:
            assert declared.compared == any(s.compare for s in report.sections), key


def test_what_changed_only_looks_back_for_reports_it_compares(db, two_nights, monkeypatch):
    built, build = [], data_reports.build

    def noted(conn, tenant, key, **kwargs):
        built.append((key, "as_of" in kwargs))
        return build(conn, tenant, key, **kwargs)

    monkeypatch.setattr(data_reports, "build", noted)
    changes = month_changes.build(db, two_nights, 30)
    then = {key for key, past in built if past}
    assert {"mfa", "devices", "shared-files"} <= then
    assert not then & {key for key, d in DECLARED.items() if not d.compared}
    assert not next(r for r in changes.reports if r.key == "admin-activity").note


def test_a_report_that_isnt_compared_still_says_why_it_cant_be_built(db, two_nights, monkeypatch):
    def refused(snap, now, report):
        report.unavailable = "Admin activity isn't available for this client."

    title, description, collectors, _ = data_reports.REPORTS["admin-activity"]
    monkeypatch.setitem(data_reports.REPORTS, "admin-activity", (title, description, collectors, refused))
    changes = month_changes.build(db, two_nights, 30)
    assert next(r for r in changes.reports if r.key == "admin-activity").note.startswith("Admin activity isn't")


def test_rows_that_share_a_name_are_matched_one_for_one():
    def table(*rows):
        return data_reports.Section("People", ["Name", "Role", "Site"], [list(r) for r in rows])

    old = table(("Jo", "Owner", "A"), ("Jo", "Owner", "A"), ("Jo", "Owner", "B"), ("Al", "Member", "C"))
    new = table(("Jo", "Owner", "A"), ("Jo", "Owner", "C"), ("Jo", "Owner", "C"), ("Al", "Member", "C"))
    found = [(c.kind, c.row[2]) for c in month_changes.compare_sections(old, new).changes]
    assert found == [("added", "C"), ("added", "C"), ("removed", "A"), ("removed", "B")]


def test_thousands_of_rows_that_share_a_name_dont_take_minutes():
    """Each is looked up, not searched for: 40,000 took about a minute."""
    rows = [["Everyone", "Read", f"Site {n}"] for n in range(40_000)]
    old = data_reports.Section("Access", ["Who", "Access", "Site"], rows)
    new = data_reports.Section("Access", ["Who", "Access", "Site"], rows[::-1])
    began = datetime.now(UTC)
    assert month_changes.compare_sections(old, new).changes == []
    assert (datetime.now(UTC) - began).total_seconds() < 20
