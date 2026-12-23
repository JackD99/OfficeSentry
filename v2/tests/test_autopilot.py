"""Autopilot and enrolment (2.8): the collector, its report and the personal devices check, with the states a client
without the permission, without Intune or with only half an answer is in. Graph is simulated at the HTTP level
(``tests.seed``, ``tests.autopilotdata``)."""

from datetime import UTC, datetime

import pytest

from officesentry import checks, enrolment, store
from officesentry.collectors.autopilot import policy
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from tests import autopilotdata as apd
from tests import intunedata as idata
from tests.conftest import login, make_user
from tests.seed import seed_tenant

ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "autopilot", datetime.now(UTC))


def _rows(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _flags(report, title) -> dict:
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): flag for row, flag in zip(section.rows, section.flags, strict=True)}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'autopilot' ORDER BY id DESC LIMIT 1", (tenant_id,)
    ).fetchone()


def _endpoints(db, run) -> set[str]:
    return {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))}


def _snap(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def _status(db, tenant_id) -> dict:
    return {k: v for k, v in enrolment.status(_snap(db, tenant_id)).items() if not k.startswith("_")}


def _check(db, tenant_id):
    results = checks.evaluate(_snap(db, tenant_id), datetime.now(UTC))
    return next(r for r in results if r.key == "personal_enrolment")


def test_collector_keeps_computers_and_restrictions(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = _run(db, alpha)
    assert run["status"] == "succeeded"
    assert _status(db, alpha) == {"autopilot": "read", "restrictions": "read", "unread": 0}
    snap = _snap(db, alpha)
    computers = {d["_id"]: d for d in snap.objects("autopilot", "autopilot_device")}
    assert set(computers) == {"ap-ann", "ap-box", "ap-failed", "ap-reset", "ap-gone"}
    assert computers["ap-ann"]["serial"] == "7GQ2ZX3" and computers["ap-ann"]["user"] == "ann@x.com"
    assert "KEEP-ME-OUT" not in str(computers)  # product keys aren't stored
    assert snap.metric("autopilot.devices") == 5
    # Only the restrictions, not the device limit or Windows Hello settings in the same list.
    assert [(p["name"], p["default"]) for p in enrolment.policies(snap)] == [
        ("Directors' own laptops", False),
        ("All users and all devices", True),
    ]


@pytest.mark.parametrize(
    ("device", "expected"),
    [
        ({"state": "enrolled", "managedDeviceId": "md1"}, enrolment.SET_UP),
        ({"state": "unknown", "managedDeviceId": "md1"}, enrolment.SET_UP),
        ({"state": "notContacted", "managedDeviceId": apd.NO_DEVICE}, enrolment.NEVER),
        ({"state": "unknown", "lastContact": "0001-01-01T00:00:00Z"}, enrolment.NEVER),
        ({}, enrolment.NEVER),
        ({"state": "notContacted", "lastContact": "2026-01-02T10:00:00Z"}, enrolment.GONE),
        ({"state": "failed", "managedDeviceId": "md1"}, enrolment.FAILED),
        ({"state": "blocked"}, enrolment.BLOCKED),
        ({"state": "pendingReset"}, enrolment.RESET),
    ],
)
def test_how_far_a_computer_has_got(device, expected):
    assert enrolment.progress(device) == expected


def test_report(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert report.unavailable is None and not report.notes
    assert [s.title for s in report.sections] == [
        "Autopilot computers",
        "Who may enrol",
        "Personal devices in Intune",
        "Apple certificates and tokens",
    ]
    computers = _rows(report, "Autopilot computers")
    assert [(c["Serial number"], c["State"]) for c in computers] == [  # what needs a look first
        ("5CG4210XYZ", "Failed"),
        ("PF4K1M2N", "Never set up"),
        ("9JK7CC1", "No longer in Intune"),
        ("8HT5BB2", "Waiting for a reset"),
        ("7GQ2ZX3", "Set up"),
    ]
    assert computers[-1]["Name in Intune"] == "LAPTOP-ANN" and computers[1]["Last contact"] == ""
    assert _flags(report, "Autopilot computers")["5CG4210XYZ"] == "medium"

    who = _rows(report, "Who may enrol")
    directors = who[0]
    assert directors["Policy"] == "Directors' own laptops" and directors["Applies to"] == "Chosen groups (priority 1)"
    assert directors["Personal devices"] == "Allowed" and directors["OS versions"] == "10.0.22631 to 10.0.26200"
    default = {r["Platform"]: r for r in who[1:]}
    assert {r["Applies to"] for r in who[1:]} == {"Everyone else"}
    assert {p: r["Personal devices"] for p, r in default.items()} == {
        "Windows": "Blocked",
        "macOS": "Blocked",
        "iOS and iPadOS": "Allowed",
        "Android (work profile)": "Allowed",
        "Android (device administrator)": "Blocked",
    }
    assert default["Android (device administrator)"]["Enrolment"] == "Blocked"
    assert default["iOS and iPadOS"]["OS versions"] == "17.0 or later"
    section = next(s for s in report.sections if s.title == "Who may enrol")
    assert section.flags == [None, None, None, "low", "low", None]  # only the default's gaps

    assert [d["Device"] for d in _rows(report, "Personal devices in Intune")] == ["Ann's iPhone"]
    tiles = {t.label: t.value for t in report.tiles}
    assert tiles == {
        "Autopilot computers": 5,
        "Never set up": 1,
        "Failed or blocked": 1,
        "Personal devices may enrol": "Yes",
        "Personal devices in Intune": 1,
        "Apple certificates and tokens": 3,
    }

    make_user(db, "admin")
    login(client, "admin")
    for ext in ("", ".csv", ".xlsx"):
        assert client.get(f"/tenants/{alpha}/data/autopilot{ext}").status_code == 200


def test_check_names_the_platforms_the_default_leaves_open(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    result = _check(db, alpha)
    assert (result.status, result.summary) == ("fail", "Anyone can enrol a personal device on 2 platforms")
    (finding,) = result.findings
    assert finding.severity == "low" and "iOS and iPadOS, Android (work profile)" in finding.detail

    # A policy for one group may let personal devices in: only the default counts.
    closed = {k: apd.limits(personal=True) if k.endswith("Restriction") else v for k, v in apd.DEFAULT.items()}
    seed_tenant(db, bravo, autopilot_kw={"policies": [closed, apd.POLICIES[1]]})
    assert _check(db, bravo).status == "pass"
    assert {t.label: t.value for t in _report(db, bravo).tiles}["Personal devices may enrol"] == "No"


def test_waits_for_the_client_to_approve(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (enrolment.PERMISSION,)})
    run = _run(db, alpha)
    assert run["status"] == "succeeded" and not _endpoints(db, run)  # not even asked
    report = _report(db, alpha)
    assert report.unavailable.startswith("Waiting for Alpha Ltd to approve the new read-only permission")
    assert "2.8" in report.unavailable
    check = _check(db, alpha)
    assert check.status == "unavailable" and "Waiting" in check.summary


def test_a_refusal_after_approval_means_no_intune(db, two_tenants):
    alpha, _ = two_tenants
    denied = {url: (403, idata.DENIED) for url in (apd.COMPUTERS_URL, apd.POLICIES_URL)}
    seed_tenant(db, alpha, autopilot_kw={"status": denied})
    assert _run(db, alpha)["status"] == "succeeded"
    assert "come from Intune, which this tenant doesn't have" in _report(db, alpha).unavailable
    assert _check(db, alpha).status == "unavailable"


def test_one_list_failing_keeps_the_other(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, autopilot_kw={"status": {apd.COMPUTERS_URL: ERROR}})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert [s.title for s in report.sections] == [
        "Who may enrol",
        "Personal devices in Intune",
        "Apple certificates and tokens",
    ]
    assert report.notes[0].startswith("Autopilot computers couldn't be read")
    everything = dict.fromkeys((apd.COMPUTERS_URL, apd.POLICIES_URL, apd.POLICIES_V1_URL), ERROR)
    seed_tenant(db, bravo, autopilot_kw={"status": everything})
    assert "couldn't be read; see" in _report(db, bravo).unavailable
    assert _check(db, bravo).summary == "Enrolment restrictions couldn't be read"


def test_v1_is_read_when_beta_fails_and_says_what_it_left_out(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, autopilot_kw={"status": {apd.POLICIES_URL: ERROR}})
    assert _run(db, alpha)["status"] == "succeeded"
    assert _status(db, alpha)["unread"] == 1
    report = _report(db, alpha)
    assert report.notes == [
        "Couldn't read every restriction policy: Microsoft gave 1 policy without its settings, so it is left out."
    ]
    assert "Android (work profile)" not in {r["Platform"] for r in _rows(report, "Who may enrol")}


def test_nothing_set_up(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, autopilot_kw={"computers": [], "policies": []})
    report = _report(db, alpha)
    assert report.unavailable is None
    computers = next(s for s in report.sections if s.title == "Autopilot computers")
    assert not computers.rows and computers.empty == "No devices registered with Windows Autopilot."
    assert {t.label: t.value for t in report.tiles}["Personal devices may enrol"] == "Not known"
    assert _check(db, alpha).status == "unavailable"


def test_a_policy_without_an_answer_isnt_guessed():
    assert policy({"id": "x_SinglePlatformRestriction", "displayName": "New", "priority": 2}) is None
    kept = policy({**apd.DEFAULT, "iosRestriction": {}})
    assert enrolment.personal_allowed(kept["platforms"]) == ["Android (work profile)"]


def test_tenants_only_see_their_own(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo, autopilot_kw={"computers": apd.COMPUTERS[1:2]})
    assert len(_rows(_report(db, alpha), "Autopilot computers")) == 5
    assert [c["Serial number"] for c in _rows(_report(db, bravo), "Autopilot computers")] == ["PF4K1M2N"]
