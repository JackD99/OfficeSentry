"""The checks on antivirus, software, data loss policies and Azure (2.14): what each finds, that what wasn't read,
is old or only read in part is never called fine, and that an update or a late approval alerts nobody about problems
that were there before."""

import html
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import azure, delivery, findings, grades, store
from officesentry import azure_facts as facts
from officesentry import client_portal as portal
from officesentry.checks import RULES, antivirus, evaluate
from officesentry.reports import asks, behind, month_changes, registry
from officesentry.snapshot import TenantSnapshot
from tests import azuredata as az
from tests import purviewdata as pv
from tests import weaknessdata as wkd
from tests.conftest import login, make_user
from tests.seed import seed_tenant

KEYS = ("antivirus_on", "software_attacks", "software_supported", "dlp_test_mode", *azure.CHECKS)
SOURCES = {
    "antivirus_on": "device_health",
    "software_attacks": "software_weaknesses",
    "software_supported": "software_weaknesses",
    "dlp_test_mode": "data_protection",
    "azure_server_backup": "azure_estate",
    "azure_open_to_internet": "azure_security",
}


def look(db, tenant_id, key, now=None):
    """What one check says of a client's stored data."""
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    (result,) = evaluate(snap, now or datetime.now(UTC), only={key})
    return result


def said(result) -> dict[str, str]:
    return {f.subject: f.severity for f in result.findings}


def stored(db, tenant_id, collector, *kinds) -> None:
    """One finished collection with several kinds of row."""
    run = store.enqueue_run(db, tenant_id, collector)
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
    for kind, items in kinds:
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, "succeeded")


def sync(db, tenant_id) -> dict:
    return findings.sync(db, store.get_tenant(db, tenant_id))


def opened(db, tenant_id, key) -> dict[str, dict]:
    sql = "SELECT * FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL"
    return {f["subject"]: dict(f) for f in db.execute(sql, (tenant_id, key))}


@pytest.fixture
def alpha(db, two_tenants):
    return two_tenants[0]


@pytest.fixture
def synced(monkeypatch):
    """What each findings sync did, the ones after a collection too."""
    seen, real = [], findings.sync
    monkeypatch.setattr(findings, "sync", lambda *a, **kw: seen.append(real(*a, **kw)) or seen[-1])
    return seen


def news(db, synced) -> list[tuple[str, str]]:
    """What of these checks' findings somebody was alerted to since the last look, by check and subject."""
    ids = [i for stats in synced for i in stats["opened"]]
    synced.clear()
    rows = [db.execute("SELECT * FROM findings WHERE id = ?", (i,)).fetchone() for i in ids]
    return [(f["rule_key"], f["subject"]) for f in rows if f["rule_key"] in KEYS]


# -- Antivirus ----------------------------------------------------------------------------------------------------


def computers(db, tenant_id, *states, parts=None, **status):
    """A client with a Windows computer for each antivirus report (None: Intune has none)."""
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    pcs = [
        (f"pc{i}", {"deviceName": f"PC-{i}", "operatingSystem": "Windows", "lastSyncDateTime": now})
        for i in range(len(states))
    ]
    well = {"enabled": True, "realTime": True, "signaturesOverdue": False, "quickScanOverdue": False}
    reports = [(f"pc{i}", {**well, "lastReported": now, **s}) for i, s in enumerate(states) if s is not None]
    stored(db, tenant_id, "devices", ("intune_status", [("status", {"available": True})]), ("managed_device", pcs))
    parts = {"antivirus": "read", "threats": "read", **(parts or {}), **status}
    stored(db, tenant_id, "device_health", ("device_health_status", [("status", parts)]), ("antivirus_state", reports))


OFF, OLD, LATE = {"enabled": False}, {"signaturesOverdue": True}, {"quickScanOverdue": True}


def test_each_computer_whose_antivirus_needs_somebody(db, alpha):
    computers(db, alpha, {}, {}, {}, OFF, OLD, LATE, None)
    result = look(db, alpha, "antivirus_on")
    assert (result.status, said(result)) == ("fail", {"PC-3": "high", "PC-4": "medium", "PC-5": "medium"})
    assert result.summary == (
        "Antivirus is off, out of date or not scanning on 3 of 7 Windows computers; "
        "1 with no recent and complete report"
    )
    assert result.keep == ["pc6"]


def test_unfinished_cleaning_does_not_hide_that_defender_is_off(db, alpha):
    computers(db, alpha, {}, {}, {**OFF, "deviceState": "rebootPending"}, {"deviceState": "rebootPending"})
    assert said(look(db, alpha, "antivirus_on")) == {"PC-2": "high"}


def test_another_product_on_most_computers_is_one_question(db, alpha):
    computers(db, alpha, OFF, OFF, OFF, {}, OLD)
    result = look(db, alpha, "antivirus_on")
    assert said(result) == {"Tenant": "medium", "PC-4": "medium"} and result.summary.endswith(
        " on 4 of 5 Windows computers"
    )
    (one,) = [f for f in result.findings if f.object_id == antivirus.OFF_ON_MOST]
    assert "off on 3 of the 5" in one.detail and "Another antivirus product may be protecting them" in one.detail
    computers(db, alpha, OFF)  # a single one says nothing about the rest
    assert said(look(db, alpha, "antivirus_on")) == {"PC-0": "high"}


def test_one_more_computer_with_defender_off_fixes_none_of_the_others(db, alpha, synced):
    computers(db, alpha, *[{}] * 9)
    sync(db, alpha)
    computers(db, alpha, *[OFF] * 4, *[{}] * 5)
    sync(db, alpha)
    synced.clear()
    computers(db, alpha, *[OFF] * 5, *[{}] * 4)
    sync(db, alpha)
    assert set(opened(db, alpha, "antivirus_on")) == {f"PC-{i}" for i in range(5)}
    assert sum(s["resolved"] for s in synced) == 0 and news(db, synced) == [("antivirus_on", "PC-4")]


def test_a_client_near_half_keeps_its_one_finding(db, alpha, synced):
    """Another product on half the computers: one computer more or less isn't an alert for each of the others."""
    computers(db, alpha, *[OFF] * 10, *[{}] * 10)
    sync(db, alpha)
    (one,) = opened(db, alpha, "antivirus_on").values()
    findings.accept(db, one["id"], "sam", "Sophos protects them", None)
    synced.clear()
    for off in (9, 11, 3):
        computers(db, alpha, *[OFF] * off, *[{}] * (20 - off))
        sync(db, alpha)
        (one,) = opened(db, alpha, "antivirus_on").values()
        assert one["accepted_by"] == "sam" and f"off on {off} of the 20" in one["detail"]
    assert news(db, synced) == [] and sum(s["resolved"] for s in synced) == 0
    computers(db, alpha, OFF, *[{}] * 19)  # the last one is that computer's own problem
    sync(db, alpha)
    assert set(opened(db, alpha, "antivirus_on")) == {"PC-0"}


def test_another_product_put_on_everywhere_is_one_alert(db, alpha, synced):
    """One computer had Defender off before. It stays listed, and the rest are one question."""
    computers(db, alpha, OFF, *[{}] * 9)
    sync(db, alpha)
    synced.clear()
    computers(db, alpha, *[OFF] * 10)
    sync(db, alpha)
    found = opened(db, alpha, "antivirus_on")
    assert set(found) == {"PC-0", "Tenant"} and "1 of them is listed by name" in found["Tenant"]["detail"]
    assert news(db, synced) == [("antivirus_on", "Tenant")] and sum(s["resolved"] for s in synced) == 0


@pytest.mark.parametrize("states, status", [([{}, {}], "pass"), ([{}, None], "pass"), ([{}, None, None], None)])
def test_a_few_good_reports_do_not_speak_for_the_rest(db, alpha, states, status):
    computers(db, alpha, *states)
    result = look(db, alpha, "antivirus_on")
    assert result.status == (status or "unavailable")
    assert ("no recent and complete report" in result.summary) == (states == [{}, None])


def test_an_incomplete_antivirus_report_is_not_a_good_one(db, alpha):
    computers(db, alpha, {"realTime": None})
    assert look(db, alpha, "antivirus_on").summary == "No Windows computer has a recent and complete antivirus report"


@pytest.mark.parametrize("state", ["failed", "empty", "unlicensed", None, 7])
def test_antivirus_that_was_not_read_is_not_checked(db, alpha, state):
    computers(db, alpha, {}, parts={"antivirus": state})
    result = look(db, alpha, "antivirus_on")
    assert result.status == "unavailable" and not result.findings
    assert result.absent == ("kept" if state == "unlicensed" else "")


def test_antivirus_as_microsoft_answers(db, alpha):
    seed_tenant(db, alpha)
    result = look(db, alpha, "antivirus_on")
    assert result.status == "fail" and any("LAPTOP-BOB" in name for name in said(result))


# -- Software ------------------------------------------------------------------------------------------------------


def test_software_with_an_attack_and_an_update(db, alpha):
    seed_tenant(db, alpha)
    result = look(db, alpha, "software_attacks")
    assert said(result) == {"Google Chrome": "high"}
    assert result.findings[0].detail == "On 2 devices. Attack kits use weaknesses an update closes"


def weaknesses(db, tenant_id, found=(), attacks=(), ending=(), cut=(), **parts):
    states = {"devices": "read", "software": "read", "weaknesses": "read", "advice": "read", **parts}
    stored(
        db,
        tenant_id,
        "software_weaknesses",
        ("weakness_status", [("status", {"parts": states, "cut": list(cut), "licensed": True})]),
        ("weakness_device", [("d1", {"name": "pc", "software": 3})]),
        ("weak_software", [(s["name"], {"vendor": "acme", "devices": ["d1"], **s}) for s in found]),
        ("weakness_attack", [(a["cve"], a) for a in attacks]),
        (
            "software_ending",
            [
                (f"{e.get('vendor')}|{e['name']}|{e['status']}", {"vendor": "acme", "devices": ["d1"], **e})
                for e in ending
            ],
        ),
    )


def weak(name, attack="ExploitIsVerified", every=1, attacked=1, unfixed=0, **more) -> dict:
    return {"name": name, "attack": attack, "weaknesses": every, "withAttack": attacked, "unfixed": unfixed, **more}


def test_only_what_an_update_would_stop_is_listed(db, alpha):
    fixed = {"cve": "CVE-2026-1", "software": ["half"], "unfixed": 0}
    never = {"cve": "CVE-2026-2", "software": ["stuck"], "unfixed": 1}
    weaknesses(
        db,
        alpha,
        [
            weak("published", "ExploitIsPublic"),
            weak("proven"),
            weak("half", every=2, unfixed=1),  # the one with the attack has its update
            weak("stuck", every=2, unfixed=1),  # the one with the attack is the one without
            weak("quiet", ""),
            weak("lived with", excepted=True),
            weak("part", advice="Attention required: update the programs that use it"),
        ],
        [fixed, never],
    )
    result = look(db, alpha, "software_attacks")
    assert said(result) == {"Acme Published": "medium", "Acme Proven": "high", "Acme Half": "high"}
    assert result.summary.endswith("; 1 more has a known attack and no update everywhere yet")


def test_software_past_its_support_date(db, alpha):
    def ends(name, status, days=0):
        return {"name": name, "status": status, "date": str((datetime.now(UTC) + timedelta(days=days)).date())}

    weaknesses(
        db,
        alpha,
        [weak("part", advice="Attention required")],
        ending=[
            ends("gone", "EOS Software", -900),
            ends("some", "EOS Version", -9) | {"versions": ["1.0", "2.0"]},
            ends("part", "EOS Version", -9),
            ends("passed", "Upcoming EOS Software", -3),
            ends("soon", "Upcoming EOS Software", 60),
        ],
    )
    result = look(db, alpha, "software_supported")
    assert said(result) == {"Acme Gone": "high", "Acme Passed": "high", "Acme Some": "medium", "Acme Part": "low"}
    details = {f.subject: f.detail for f in result.findings}
    assert details["Acme Some"] == "On 1 device. 2 versions there are no longer supported; newer ones are"


def test_an_accepted_risk_stays_with_software_whose_name_is_tidied(db, alpha):
    """Before 2.25 it was "Notepad Plus Plus Notepad++": the same row carries on, and nothing is told as new."""
    gone = {"vendor": "notepad_plus_plus", "name": "notepad++", "status": "EOS Software", "date": "2024-01-01"}
    weaknesses(db, alpha, ending=[gone])
    findings.sync(db, store.get_tenant(db, alpha))
    old = "ended|notepad plus plus notepad++"
    row = db.execute("SELECT * FROM findings WHERE rule_key = 'software_supported'").fetchone()
    db.execute(
        "UPDATE findings SET object_id = ?, subject = 'Notepad Plus Plus Notepad++', note = 'Kept for the lathe',"
        " first_seen = '2026-01-02T03:04:05Z' WHERE id = ?",
        (old, row["id"]),
    )
    findings.accept(db, row["id"], "admin", "Off the network", None)

    def active() -> bool:
        life = findings.lifecycle_map(db, alpha)
        snap = TenantSnapshot(db, store.get_tenant(db, alpha))
        result = next(r for r in findings.standing(snap) if r.key == "software_supported")
        assert len(result.findings) == 1
        return not all(life[result.key, findings.finding_key(f)].accepted for f in result.findings)

    assert not active()  # on every page from the update on, before the next collection
    stats = findings.sync(db, store.get_tenant(db, alpha), alert=True)
    assert not stats["new"] and not stats["reopened"] and not stats["resolved"]
    now = db.execute("SELECT * FROM findings WHERE rule_key = 'software_supported'").fetchall()
    assert [(r["id"], r["object_id"], r["subject"]) for r in now] == [(row["id"], old, "Notepad++")]
    assert (now[0]["accepted_note"], now[0]["note"], now[0]["resolved_at"]) == (
        "Off the network",
        "Kept for the lathe",
        None,
    )
    assert now[0]["first_seen"] == "2026-01-02T03:04:05Z" and not active()


def test_an_accepted_risk_never_covers_another_makers_software(db, alpha):
    """Two makers' products can have one tidied name: each keeps its own finding, and its maker says which it is."""
    ours = {"vendor": "beacon_labs", "name": "beacon", "status": "EOS Software", "date": "2024-01-01"}
    weaknesses(db, alpha, ending=[ours])
    findings.sync(db, store.get_tenant(db, alpha))
    row = db.execute("SELECT * FROM findings WHERE rule_key = 'software_supported'").fetchone()
    assert row["subject"] == "Beacon"
    findings.accept(db, row["id"], "admin", "Off the network", None)

    def now() -> dict:
        findings.sync(db, store.get_tenant(db, alpha))
        rows = db.execute("SELECT * FROM findings WHERE rule_key = 'software_supported' AND resolved_at IS NULL")
        return {r["subject"]: bool(r["accepted_at"]) for r in rows}

    theirs = ours | {"vendor": "beacon-systems"}
    weaknesses(db, alpha, ending=[theirs, ours])
    assert now() == {"Beacon Labs Beacon": True, "Beacon-systems Beacon": False}
    weaknesses(db, alpha, ending=[theirs])
    assert now() == {"Beacon": False}


@pytest.mark.parametrize("key, part", [("software_attacks", "weaknesses"), ("software_supported", "software")])
def test_software_that_was_not_read_is_not_checked(db, alpha, key, part):
    weaknesses(db, alpha)
    assert look(db, alpha, key).status == "pass"
    for state in ("failed", "empty", "waiting", "unlicensed", None):
        weaknesses(db, alpha, **{part: state})
        result = look(db, alpha, key)
        assert result.status == "unavailable" and (result.absent == "kept") == (state == "unlicensed"), state
    weaknesses(db, alpha, cut=[part])
    result = look(db, alpha, key)
    assert result.status == "unavailable" and result.looked and result.keeps(f"{result.keep[0]}|anything")


# -- Data loss policies ----------------------------------------------------------------------------------------


def policies(db, tenant_id, *states, part="read", state="read"):
    rows = [(f"p{i}", {"name": f"Policy {i}", "guid": f"p{i}", "state": s}) for i, s in enumerate(states)]
    found = {"state": state, "parts": {"dlp_policies": part}}
    stored(db, tenant_id, "data_protection", ("data_protection_status", [("status", found)]), ("dlp_policy", rows))


def test_a_data_loss_policy_in_test_mode(db, alpha):
    policies(db, alpha, "on", "testing", "off")
    result = look(db, alpha, "dlp_test_mode")
    assert said(result) == {"Policy 1": "medium"}
    assert result.summary == "1 of 3 data loss policies is only being tested, so it stops nothing"
    policies(db, alpha, "on", "off")
    assert look(db, alpha, "dlp_test_mode").status == "pass"


def test_having_no_data_loss_policy_on_is_no_pass(db, alpha):
    for states in ((), ("off",), ("nonsense", None)):
        policies(db, alpha, *states)
        result = look(db, alpha, "dlp_test_mode")
        assert (result.status, result.absent) == ("unavailable", "none")
    for part, state in (("failed", "read"), (None, "waiting"), (None, "denied"), (None, None)):
        policies(db, alpha, part=part, state=state)
        assert (r := look(db, alpha, "dlp_test_mode")).status == "unavailable" and not r.absent


def test_data_loss_policies_as_microsoft_answers(db, alpha):
    seed_tenant(db, alpha)
    testing = [p["Name"] for p in pv.DLP_POLICIES if p["Mode"].startswith("Test")]
    assert len(look(db, alpha, "dlp_test_mode").findings) == len(testing) > 0


# -- Azure ----------------------------------------------------------------------------------------------------------


@pytest.fixture
def cloud(db, alpha):
    az.switched_on(db, alpha)
    return alpha


def test_azure_servers_without_a_good_backup(db, cloud):
    az.collect(db, cloud)
    result = look(db, cloud, "azure_server_backup")
    assert said(result) == {"sql-1": "medium", "old-1": "high", "lone-1": "high", "try-1": "high"}  # not a scale set's
    assert result.summary == "4 of 5 Azure servers not backed up properly" and not result.keep
    details = {f.subject: f.detail for f in result.findings}
    assert "another product can't be seen" in details["lone-1"] and details["old-1"] == "Its backups were stopped"


def test_what_strangers_can_reach_in_azure(db, cloud):
    az.collect(db, cloud)
    result = look(db, cloud, "azure_open_to_internet")
    assert said(result) == {"web-1": "high", "old-1": "high"}
    details = sorted(f.detail for f in result.findings)
    assert details[0] == "Every port is open to anyone on the internet at 20.1.1.3"
    assert details[1].startswith("Remote control is open to anyone on the internet at 20.1.1.1. Open ports: ")


def test_the_azure_checks_and_reports_agree(db, cloud):
    from officesentry.reports import data_reports

    az.collect(db, cloud)
    tenant, now = store.get_tenant(db, cloud), datetime.now(UTC)
    tiles = {t.label: t.value for t in data_reports.build(db, tenant, "azure-security", now).tiles}
    assert tiles["Dangerous ports open to anyone"] == len(look(db, cloud, "azure_open_to_internet").findings)
    table = next(s for s in data_reports.build(db, tenant, "azure-backup", now).sections if s.title == "Every server")
    good = {"Backed up", "In a scale set"}
    bad = {row[0] for row in table.rows if row[1] not in good}
    assert bad == set(said(look(db, cloud, "azure_server_backup")))


def test_a_subscription_that_was_not_read_is_neither_fine_nor_fixed(db, cloud):
    az.collect(db, cloud)
    sync(db, cloud)
    had = {key: set(opened(db, cloud, key)) for key in azure.CHECKS}
    broken = az.estate().put(servers=az.refused(), addresses=az.refused())
    az.collect(db, cloud, broken)
    sync(db, cloud)
    assert {key: set(opened(db, cloud, key)) for key in azure.CHECKS} == had
    assert "1 subscription wasn't read in full" in look(db, cloud, "azure_server_backup").summary
    result = look(db, cloud, "azure_open_to_internet")
    assert result.status == "unavailable" and result.looked and result.keep == [az.LIVE]


def test_a_subscription_azure_no_longer_lists_is_not_fixed(db, cloud, synced):
    """Its role may have been taken away: Azure answers the same for one that was deleted."""
    az.collect(db, cloud)
    sync(db, cloud)
    had = {
        key: {s for s, f in opened(db, cloud, key).items() if f["object_id"].startswith(az.LIVE)}
        for key in azure.CHECKS
    }
    synced.clear()
    az.collect(db, cloud, az.Azure(az.subscription(az.TEST, "Test and dev")))
    sync(db, cloud)
    for key in azure.CHECKS:
        assert had[key] and set(opened(db, cloud, key)) == had[key]
        result = look(db, cloud, key)
        assert result.status == "unavailable" and "1 subscription wasn't read in full" in result.summary
    assert sum(s["resolved"] for s in synced) == 1  # try-1, in the one that was read
    for off_at in (az.ago(0), None):  # how to clear them when it was deleted
        db.execute("UPDATE azure_access SET off_at = ? WHERE tenant_id = ?", (off_at, cloud))
        sync(db, cloud)
    assert not any(opened(db, cloud, key) for key in azure.CHECKS) and sum(s["resolved"] for s in synced) == 1
    note = month_changes._updated_checks(db, cloud, az.ago(1), None)
    assert "an update, or switching one on or off" in note and "closed" in note


@pytest.mark.parametrize(
    "lists, key",
    [
        ({"vaults": az.refused(), "newer_vaults": az.refused()}, "azure_server_backup"),
        ({"rules": az.refused()}, "azure_open_to_internet"),
        ({"connections": az.refused()}, "azure_open_to_internet"),
    ],
)
def test_what_depends_on_something_unread_is_not_known(db, cloud, lists, key):
    az.collect(db, cloud)
    sync(db, cloud)
    before = {s for s, f in opened(db, cloud, key).items() if f["object_id"].startswith(az.LIVE)}
    az.collect(db, cloud, az.estate().put(**lists))
    assert "couldn't be checked" in look(db, cloud, key).summary
    sync(db, cloud)
    assert before and before <= set(opened(db, cloud, key))


def test_a_list_cut_short_never_makes_a_server_unprotected_or_fine(db, cloud):
    sid = az.LIVE
    server = (f"{sid}/s1", {"name": "s1", "subscription": sid})
    parts = {p: {"state": "read", "missing": []} for p in (facts.SERVERS, facts.VAULTS, facts.BACKUPS)}
    for cut in ([facts.BACKUPS], [facts.SERVERS]):
        stored(
            db,
            cloud,
            "azure_estate",
            ("azure_status", [("status", {"parts": parts, "cut": cut})]),
            ("azure_subscription", [(sid, {"name": "Live"})]),
            ("azure_server", [server] if cut == [facts.BACKUPS] else []),
        )
        result = look(db, cloud, "azure_server_backup")
        assert result.status == "unavailable" and result.keeps(f"{sid}|{sid}/s1")


def test_nothing_to_look_at_in_azure(db, cloud, synced):
    az.collect(db, cloud, az.Azure(az.subscription(az.LIVE, "Live")))
    assert look(db, cloud, "azure_server_backup").summary == "There are no servers in this client's Azure"
    assert look(db, cloud, "azure_open_to_internet").status == "pass"
    # None were found, and that was a look: the next server without a backup is news.
    sync(db, cloud)
    assert news(db, synced) == []
    az.collect(db, cloud, az.Azure(az.subscription(az.LIVE, "Live")).put(servers=[az.server("new-1")]))
    assert news(db, synced) == [("azure_server_backup", "new-1")]


# -- Nothing read, or read too long ago --------------------------------------------------------------------------


@pytest.mark.parametrize("key", KEYS)
def test_nothing_collected_is_not_checked(db, cloud, key):
    assert look(db, cloud, key).status == "unavailable"


@pytest.mark.parametrize("key", KEYS)
def test_old_data_is_not_a_pass(db, cloud, key):
    """On every page, though nothing has been collected or synced since."""
    computers(db, cloud, {}, {})
    weaknesses(db, cloud)
    policies(db, cloud, "on")
    az.collect(db, cloud, az.Azure(az.subscription(az.LIVE, "Live")))
    snap = TenantSnapshot(db, store.get_tenant(db, cloud))
    later = datetime.now(UTC) + timedelta(days=3)
    judged = {r.key: r for r in findings.judge(snap, only={key})}
    assert judged[key].status == "pass"
    judged = {r.key: r for r in findings.judge(TenantSnapshot(db, snap.tenant), later, only={key})}
    assert judged[key].status == "unavailable" and "too long ago" in judged[key].summary


@pytest.mark.parametrize("key", KEYS)
def test_old_data_closes_nothing(db, cloud, key):
    seed_tenant(db, cloud)
    az.collect(db, cloud)
    sync(db, cloud)
    had = set(opened(db, cloud, key))
    findings.sync(db, store.get_tenant(db, cloud), datetime.now(UTC) + timedelta(days=9))
    assert had and set(opened(db, cloud, key)) == had


@pytest.mark.parametrize("key", KEYS)
def test_damaged_data_is_not_a_pass(db, cloud, key):
    junk = [("x", {"name": 7, "state": [], "parts": "read", "devices": 3, "available": True})]
    names = {
        "devices": ("intune_status", "managed_device"),
        "device_health": ("device_health_status", "antivirus_state"),
        "software_weaknesses": ("weakness_status", "weak_software", "software_ending"),
        "data_protection": ("data_protection_status", "dlp_policy"),
        "azure_estate": ("azure_status", "azure_subscription", "azure_server"),
        "azure_security": ("azure_status", "azure_subscription", "azure_address"),
    }
    for collector, kinds in names.items():
        stored(db, cloud, collector, *((kind, junk) for kind in kinds))
    assert look(db, cloud, key).status == "unavailable"


# -- Who is told, and when -------------------------------------------------------------------------------------------


def forget_the_checks(db, tenant_id) -> None:
    """The client as the release before left it: other findings, and nothing of these checks."""
    marks = ", ".join("?" * len(KEYS))
    for table in ("findings", "check_revisions"):
        db.execute(f"DELETE FROM {table} WHERE tenant_id = ? AND rule_key IN ({marks})", (tenant_id, *KEYS))


def test_the_update_alerts_nobody_about_what_was_already_there(db, cloud, synced):
    seed_tenant(db, cloud)
    az.collect(db, cloud)
    forget_the_checks(db, cloud)
    synced.clear()
    stats = sync(db, cloud)
    assert stats["opened"] == [] and stats["new"] == 0 and stats["updated"] > 5
    assert delivery.alert_items(db, cloud, stats["opened"], "low") == []
    for key in KEYS:
        found = opened(db, cloud, key)
        assert found and {f["check_update"] for f in found.values()} == {"opened"}, key


def test_a_new_problem_after_the_update_is_news(db, cloud, synced):
    computers(db, cloud, {}, {}, OFF)
    sync(db, cloud)
    synced.clear()
    computers(db, cloud, OFF, {}, OFF, {}, {})
    sync(db, cloud)
    assert news(db, synced) == [("antivirus_on", "PC-0")]


def test_a_client_that_approves_or_switches_on_later_starts_with_what_was_there(db, alpha, synced):
    """A client added since the update, whose Azure and Defender are only read a month after everything else."""
    seed_tenant(db, alpha, weaknesses_kw={"status": dict.fromkeys(wkd.URLS, wkd.REFUSED)})
    synced.clear()
    az.switched_on(db, alpha)
    seed_tenant(db, alpha)
    az.collect(db, alpha)
    late = [k for k in KEYS if k not in ("antivirus_on", "dlp_test_mode")]
    assert synced and all(opened(db, alpha, key) for key in late) and news(db, synced) == []


def test_a_subscription_read_a_night_late_is_no_news(db, cloud, synced):
    az.collect(db, cloud, az.estate().put(servers=az.refused()))
    az.collect(db, cloud)
    assert len(opened(db, cloud, "azure_server_backup")) == 4 and news(db, synced) == []
    more = az.estate()
    more.put(az.TEST, servers=[az.server("try-1", sub=az.TEST, group="rg-test"), az.server("try-2", sub=az.TEST)])
    az.collect(db, cloud, more)
    assert news(db, synced) == [("azure_server_backup", "try-2")]


def test_switching_azure_off_fixes_nothing_and_on_again_is_no_news(db, cloud, synced):
    az.collect(db, cloud)
    off = "UPDATE azure_access SET off_at = ? WHERE tenant_id = ?"
    db.execute(off, (az.ago(0), cloud))
    stats = sync(db, cloud)
    assert stats["resolved"] == 0 and not opened(db, cloud, "azure_server_backup")
    assert not [f for f in findings.resolved_since(db, cloud, "") if f["rule_key"] in azure.CHECKS]
    db.execute(off, (None, cloud))
    sync(db, cloud)
    assert opened(db, cloud, "azure_server_backup") and news(db, synced) == []


def test_deleting_what_was_read_from_azure_takes_its_findings(db, cloud):
    computers(db, cloud, OFF)
    az.collect(db, cloud)
    sync(db, cloud)
    cols = "tenant_id, rule_key, subject, body, visibility, created_at"
    note = f"INSERT INTO finding_notes ({cols}) VALUES (?, ?, ?, ?, ?, ?)"
    for key in ("azure_server_backup", "antivirus_on"):
        db.execute(note, (cloud, key, "lone-1", "Backed up another way", "staff", az.ago(1)))
    azure.forget(db, cloud)
    assert [r["rule_key"] for r in db.execute("SELECT rule_key FROM finding_notes")] == ["antivirus_on"]
    kept = {r["rule_key"] for r in db.execute("SELECT rule_key FROM findings WHERE tenant_id = ?", (cloud,))}
    assert "antivirus_on" in kept and not kept & set(azure.CHECKS)


# -- Where they show ---------------------------------------------------------------------------------------------------


def test_each_leads_to_its_report_and_the_most_serious_are_graded():
    rules = {r.key: r for r in RULES}
    for key in KEYS:
        report = behind.REPORT[key]
        assert portal.CHECKS_BY_NAME[key] == report and SOURCES[key] in registry.DECLARED[report].collectors
        assert (key in grades.UNGRADED) == (key in ("dlp_test_mode", "azure_server_backup"))
        assert rules[key].revised == "2.14" and rules[key].lapses
    assert set(KEYS) - set(asks.ASKS) == {"dlp_test_mode"}  # never high


def test_a_client_only_reads_the_findings_of_the_reports_it_was_given(client, db, cloud):
    seed_tenant(db, cloud)
    az.collect(db, cloud)
    sync(db, cloud)
    make_user(db, "jo", role="client", tenants=[cloud])
    login(client, "jo")
    titles = {r.key: r.problem for r in RULES if r.key in KEYS}

    def shown(path: str) -> set[str]:
        page = html.unescape(client.get(f"/tenants/{cloud}{path}").text)
        names = [f["subject"] for key in azure.CHECKS for f in opened(db, cloud, key).values()]
        assert ("azure-backup" in given) == any(n in page for n in names if n in ("lone-1", "try-1"))
        return {key for key, title in titles.items() if title in page}

    given = frozenset()
    assert shown("/findings") == set()
    fid = next(iter(opened(db, cloud, "azure_server_backup").values()))["id"]
    assert client.get(f"/tenants/{cloud}/findings/{fid}").status_code == 404
    given = frozenset({"azure-backup", "software-weaknesses"})
    portal.save(db, portal.Choice(portal.EVERYTHING.pages, given), "admin", cloud)
    assert shown("/findings") == {"azure_server_backup", "software_attacks", "software_supported"}


def test_one_clients_findings_are_never_anothers(client, db, two_tenants):
    alpha, beta = two_tenants
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    sync(db, alpha)
    sync(db, beta)
    assert not any(opened(db, beta, key) for key in KEYS)
    make_user(db, "tech", role="analyst", tenants=[beta])
    login(client, "tech")
    fid = next(iter(opened(db, alpha, "azure_server_backup").values()))["id"]
    assert client.get(f"/tenants/{alpha}/findings/{fid}").status_code == 404
    assert "lone-1" not in client.get(f"/tenants/{beta}/findings").text
