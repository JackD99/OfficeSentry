"""Windows 365 Cloud PCs (2.8): the collector, its report and the unused check, with the states a client without the
permission, without Windows 365 or without last-use data is in. Graph is simulated at the HTTP level
(``tests.seed``, ``tests.cloudpcdata``)."""

from datetime import UTC, datetime

import pytest

from officesentry import checks, cloud_pcs, store
from officesentry.licences import sku_name
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from officesentry.text import day
from tests import cloudpcdata as cpd
from tests import intunedata as idata
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})
UNUSED, EVERY = "Cloud PCs nobody uses", "Cloud PCs"


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "cloud-pcs", datetime.now(UTC))


def _table(report, title) -> dict[str, dict]:
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): dict(zip(section.columns, row, strict=True)) for row in section.rows}


def _tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'cloud_pcs' ORDER BY id DESC LIMIT 1", (tenant_id,)
    ).fetchone()


def _endpoints(db, run) -> set[str]:
    return {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))}


def _check(db, tenant_id):
    results = checks.evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)), datetime.now(UTC))
    return next(r for r in results if r.key == "cloud_pcs_unused")


def _price(db, part, amount):
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES (?, ?, '2026-12-01')",
        (part, amount),
    )


def test_report(client, db, two_tenants):
    alpha, _ = two_tenants
    _price(db, "CPC_E_2C_8GB_128GB", 40.0)
    seed_tenant(db, alpha, skus=[*SKUS, cpd.LICENCE])
    assert _run(db, alpha)["status"] == "succeeded"
    assert _endpoints(db, _run(db, alpha)) == {"beta /deviceManagement/virtualEndpoint/cloudPCs"}
    report = _report(db, alpha)
    assert report.unavailable is None
    assert [s.title for s in report.sections] == [UNUSED, EVERY]

    unused = _table(report, UNUSED)
    assert (
        {name: row["Why"] for name, row in unused.items()}
        == {
            "Finance archive PC": f"Not used since {day(days_ago(119)[:10])}",  # signed out a day after signing in
            "Old starter PC": "Its user's account no longer exists",
            "Shift desk 1": f"Not used since {day(days_ago(45)[:10])}",
        }
    )
    assert str(unused["Finance archive PC"]["Cost / month"]) == "£40.00"

    every = _table(report, EVERY)
    assert list(every)[:2] == ["Broken Cloud PC", "Leaver's Cloud PC"]  # what needs a look first
    assert every["Broken Cloud PC"]["State"] == "Failed"
    assert every["Leaver's Cloud PC"]["State"].startswith("In its grace period, removed on ")
    assert every["Spare Cloud PC"]["Last used"] == "No sign-in recorded"
    assert every["Spare Cloud PC"]["Cost / month"] == "Not priced"  # the tenant has no licence of that size
    assert every["Shift desk 1"]["Cost / month"] == "Shared licence"
    assert report.notes == [
        'Microsoft has no sign-in for 1 other Cloud PC, so it isn\'t counted as unused. It shows "No sign-in recorded" '
        "below: check it is needed."
    ]
    assert _tiles(report) == {
        "Cloud PCs": 7,
        "Unused Cloud PCs": 3,
        "Unused Cloud PC cost / month": 80.0,
        "Failed or being removed": 2,
    }

    make_user(db, "admin")
    login(client, "admin")
    for ext in ("", ".csv", ".xlsx"):
        assert client.get(f"/tenants/{alpha}/data/cloud-pcs{ext}").status_code == 200


def test_a_blocked_account_is_unused_however_recently(db, two_tenants):
    alpha, _ = two_tenants
    pcs = [cpd.cloud_pc("a", "Bob's Cloud PC", "bob@x.com", used=1), cpd.cloud_pc("b", "Mine", "ANN@x.com", used=1)]
    seed_tenant(db, alpha, cloud_pcs_kw={"cloud_pcs": pcs})
    result = _check(db, alpha)
    assert (result.status, result.summary) == ("fail", "1 of 2 Cloud PCs not being used")
    assert [(f.subject, f.severity, f.detail) for f in result.findings] == [
        ("Bob's Cloud PC (bob@x.com)", "low", "Its user's account is blocked")
    ]


def test_no_sign_in_is_never_counted_as_unused(db, two_tenants):
    alpha, bravo = two_tenants
    never = cpd.cloud_pc("a", "Never", "ann@x.com", set_up=400)
    seed_tenant(db, alpha, cloud_pcs_kw={"cloud_pcs": [never]})
    assert _tiles(_report(db, alpha)) == {"Cloud PCs": 1, "Unused Cloud PCs": 0}
    assert _check(db, alpha).status == "unavailable"
    seed_tenant(db, bravo, cloud_pcs_kw={"cloud_pcs": [never, cpd.cloud_pc("b", "Mine", "ann@x.com", used=2)]})
    result = _check(db, bravo)
    assert (result.status, result.summary) == ("pass", "1 of 2 Cloud PCs in use; the rest have no sign-in recorded")


def test_one_still_being_set_up_is_not_asked_about(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, cloud_pcs_kw={"cloud_pcs": [cpd.cloud_pc("a", "New", "ann@x.com", status="provisioning")]})
    report = _report(db, alpha)
    assert report.notes == [] and _table(report, EVERY)["New"]["State"] == "Being set up"


def test_v1_is_read_when_beta_fails_without_last_use(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, cloud_pcs_kw={"status": ERROR})
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    every = _table(report, EVERY)
    assert len(every) == 7 and {r["Last used"] for r in every.values()} == {"Not available"}
    assert every["Ann's Cloud PC"]["State"] == "Not known"
    assert every["Leaver's Cloud PC"]["State"].startswith("In its grace period")
    assert list(_table(report, UNUSED)) == ["Old starter PC"]  # only what the accounts say
    assert report.notes[0].startswith("Last used: not available.")


def test_waits_for_the_client_to_approve(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (cloud_pcs.PERMISSION,)})
    run = _run(db, alpha)
    assert run["status"] == "succeeded" and not _endpoints(db, run)  # not even asked
    unavailable = _report(db, alpha).unavailable
    assert unavailable.startswith("Waiting for Alpha Ltd to approve") and "2.8" in unavailable
    assert "Waiting" in _check(db, alpha).summary


@pytest.mark.parametrize("answer", [(403, idata.DENIED), (404, {"error": {"code": "NotFound", "message": "x"}})])
def test_a_tenant_without_windows_365(db, two_tenants, answer):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, cloud_pcs_kw={"status": answer, "v1_status": answer})
    assert _run(db, alpha)["status"] == "succeeded"
    assert _report(db, alpha).unavailable == "This tenant doesn't have Windows 365, so there are no Cloud PCs to show."
    assert _check(db, alpha).status == "unavailable"


def test_none_set_up_and_a_failed_read(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, cloud_pcs_kw={"cloud_pcs": []})
    report = _report(db, alpha)
    assert report.unavailable is None and _tiles(report)["Cloud PCs"] == 0
    assert report.sections[1].empty == "No Windows 365 Cloud PCs."
    assert _check(db, alpha).summary == "No Windows 365 Cloud PCs"
    seed_tenant(db, bravo, cloud_pcs_kw={"status": ERROR, "v1_status": ERROR})
    assert _run(db, bravo)["status"] == "partial"
    assert "couldn't be read; see" in _report(db, bravo).unavailable


@pytest.mark.parametrize("cloud", ["dod", "china"])
def test_clouds_without_windows_365(db, two_tenants, cloud):
    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET cloud = ? WHERE id = ?", (cloud, alpha))
    assert "Microsoft doesn't offer Windows 365" in _report(db, alpha).unavailable
    assert "Microsoft doesn't offer Windows 365" in _check(db, alpha).summary


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("Cloud PC Enterprise 2vCPU/8GB/128GB", ("enterprise", 2, 8, 128)),
        ("CPC_E_2C_8GB_128GB", ("enterprise", 2, 8, 128)),
        ("CPC_B_4C_16RAM_128GB_WHB", ("business", 4, 16, 128)),
        ("Cloud PC Business 4vCPU/16GB/128GB", ("business", 4, 16, 128)),
        ("Windows_365_S_2vCPU_4GB_64GB", ("shared", 2, 4, 64)),
        ("Windows_365_Business_16_vCPU,_64_GB,_1_TB", ("business", 16, 64, 1024)),
        ("Windows 365 Shared Use 2 vCPU 4 GB 64 GB", ("shared", 2, 4, 64)),
        ("CPC_LVL_1", None),
        ("SPB", None),
        (None, None),
    ],
)
def test_sizes_in_plan_names_and_part_numbers(name, expected):
    found = cloud_pcs.size(name)
    assert (found and (found.kind, found.cpus, found.memory, found.disk)) == expected


@pytest.mark.parametrize(
    ("part", "name"),
    [
        ("CPC_E_2C_8GB_128GB", "Windows 365 Enterprise 2 vCPU, 8 GB, 128 GB"),
        ("CPC_B_4C_16RAM_128GB_WHB", "Windows 365 Business 4 vCPU, 16 GB, 128 GB (Windows Hybrid Benefit)"),
        ("Windows_365_Business_16_vCPU,_64_GB,_1_TB", "Windows 365 Business 16 vCPU, 64 GB, 1 TB"),
        ("CPC_LVL_1", "CPC_LVL_1"),
        ("SPB", "Microsoft 365 Business Premium"),
    ],
)
def test_licences_are_named_by_size(part, name):
    assert sku_name(part) == name


def test_two_licences_of_one_size_are_priced_by_the_one_held():
    pc = cloud_pcs.CloudPc("a", "PC", "ann@x.com", "Cloud PC Business 2vCPU/4GB/128GB", {}, sku_ids=("whb",))
    skus = [
        {"skuId": "plain", "skuPartNumber": "CPC_B_2C_4RAM_128GB"},
        {"skuId": "whb", "skuPartNumber": "CPC_B_2C_4RAM_128GB_WHB"},
    ]
    prices = {"CPC_B_2C_4RAM_128GB": 30.0, "CPC_B_2C_4RAM_128GB_WHB": 25.0}
    assert cloud_pcs.price(pc, skus, prices) == 25.0
    pc.sku_ids = ()
    assert cloud_pcs.price(pc, skus, prices) is None  # either could be behind it


def test_tenants_only_see_their_own(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo, cloud_pcs_kw={"cloud_pcs": cpd.CLOUD_PCS[:1]})
    assert len(_table(_report(db, alpha), EVERY)) == 7
    assert list(_table(_report(db, bravo), EVERY)) == ["Ann's Cloud PC"]
