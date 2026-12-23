"""What activating each privileged role asks for (PIM), on the Admins and roles report."""

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.collectors.identity import _hours, role_setting
from officesentry.reports import data_reports
from tests import deadlinesdata as dld
from tests import graphdata as gd
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

ASKS = "What activating a role asks for"
P2 = [
    {
        **SKUS[0],
        "servicePlans": [
            *SKUS[0]["servicePlans"],
            {"servicePlanName": "AAD_PREMIUM_P2", "provisioningStatus": "Success"},
        ],
    }
]


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "admins", datetime.now(UTC))


def _section(report):
    return next((s for s in report.sections if s.title == ASKS), None)


def _rows(report) -> dict:
    s = _section(report)
    return {r[0]: (dict(zip(s.columns, r, strict=True)), f) for r, f in zip(s.rows, s.flags, strict=True)}


def test_lists_privileged_roles_with_whoever_is_eligible_first(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2)
    rows = _rows(_report(db, alpha))
    assert list(rows) == ["Global Administrator", "Exchange Administrator"]  # not Directory Readers
    row, flag = rows["Global Administrator"]
    assert (row["People eligible"], row["MFA"], row["Approval"], row["Lasts up to"]) == (
        1,
        "Required",
        "Required",
        "4 hours",
    )
    assert flag is None and rows["Exchange Administrator"][0]["Approval"] == "Not required"


@pytest.mark.parametrize(
    ("policy", "mfa", "flag"),
    [
        (dld.role_policy(gd.GA, asks=("Justification",), approval=True), "Not required", "medium"),
        (dld.role_policy(gd.GA, approval=False), "Required", "low"),
        (dld.role_policy(gd.GA, asks=(), approval=True, context="c1"), "By Conditional Access (c1)", None),
    ],
)
def test_flags_weak_activation(db, two_tenants, policy, mfa, flag):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2, deadlines_kw={"roles": [policy]})
    row, given = _rows(_report(db, alpha))["Global Administrator"]
    assert (row["MFA"], given) == (mfa, flag)


def test_a_role_nobody_is_eligible_for_isnt_flagged(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=P2, deadlines_kw={"roles": [dld.role_policy(gd.EXCH, asks=())]})
    assert _rows(_report(db, alpha))["Exchange Administrator"][1] is None


def test_without_p2_or_when_it_fails(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)  # Entra ID P1 only
    report = _report(db, alpha)
    assert _section(report) is None and any("needs Entra ID P2" in n for n in report.notes)
    error = (500, {"error": {"code": "InternalServerError", "message": "x"}})
    seed_tenant(db, beta, skus=P2, deadlines_kw={"status": {dld.ROLES_URL: error}})
    report = _report(db, beta)
    assert _section(report) is None and any(n.startswith(f"{ASKS} couldn't be read") for n in report.notes)
    assert store.latest_run(db, beta, "admin_roles")["status"] in ("succeeded", "partial")


def test_what_microsoft_leaves_out_is_not_known():
    assert role_setting([]) == dict.fromkeys(("approval", "mfa", "reason", "ticket", "context", "hours"))
    lengths = {"PT8H": 8, "PT30M": 0.5, "P1D": 24, "P1DT2H": 26, "": None, None: None, "soon": None}
    assert {k: _hours(k) for k in lengths} == lengths
