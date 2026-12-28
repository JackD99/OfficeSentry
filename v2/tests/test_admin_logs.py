"""Intune's, Windows 365's and the provisioning log (adminlogs/): kept only for a client who has been told, read whole
whatever order they come in, and with nothing in them that could be a password, a key or a script."""

from __future__ import annotations

import copy
import dataclasses
import json
import sqlite3
import zlib
from contextlib import closing
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import events, extra_data, extra_data_delete, store
from officesentry.adminlogs import devices, entries, provisioning, read, words
from officesentry.collectors import REGISTRY, for_tenant
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.worker import execute_run
from tests import adminlogsdata as ms
from tests.adminlogsdata import ago

KEYS = [log.item for log in read.LOGS]
MINE = {"intune-log-devices", "intune-log", "provisioning-log", "cloud-pc-log"}
SECRET = "Pl4nted-S3cret"


def graph_factory(conn, tenant):
    return GraphClient(lambda: "token", sleep=lambda s: None, max_retries=1)


@pytest.fixture
def client(db, two_tenants):
    extra_data.told(db, two_tenants[0], [i.key for i in extra_data.offered(db, two_tenants[0])], "priya")
    return two_tenants[0]


@pytest.fixture
def microsoft():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        yield ms.Microsoft(add=mock.add_callback)


def collect(db, tenant_id) -> tuple[str, dict]:
    db.execute("DELETE FROM runs WHERE status = 'queued'")
    store.enqueue_run(db, tenant_id, "admin_logs")
    status = execute_run(db, store.claim_next_run(db), graph_factory, None)
    run = store.latest_run(db, tenant_id, "admin_logs")
    return status, {r["_id"]: r["state"] for r in store.run_objects(db, run["id"], "admin_log_status")} if run else {}


def held(db, tenant_id, log, days=400) -> list[entries.Entry]:
    now = datetime.now(UTC)
    return list(entries.between(db, tenant_id, log, now - timedelta(days=days), now))


def everything_on_disk(cfg, but: str = "") -> str:
    """All that's in the data folder, with what's compressed opened. ``but`` is a store of the history to leave out."""
    out = []
    for path in cfg.data_dir.rglob("*"):
        if not path.is_file() or path.parent.name == but:
            continue
        raw = path.read_bytes()
        out.append(raw.decode("latin-1"))
        if raw.startswith(b"SQLite format 3"):
            with closing(sqlite3.connect(path)) as conn:
                for (table,) in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
                    for row in conn.execute(f'SELECT * FROM "{table}"'):
                        for value in row:
                            if isinstance(value, bytes):
                                try:
                                    value = zlib.decompress(value).decode("latin-1")
                                except zlib.error:
                                    continue
                            out.append(str(value))
    return "\n".join(out)


# -- What's kept of a record -----------------------------------------------------------------------------------


def planted(value, keep: set[str], path: str = ""):
    """The record with a secret in every text in it, but for the fields named in ``keep``."""
    if isinstance(value, dict):
        return {k: planted(v, keep, k) for k, v in value.items()}
    if isinstance(value, list):
        return [planted(v, keep, path) for v in value]
    return value if path in keep else f"{SECRET} {value or ''}"


# Who, what and when, which is what the reports show. A setting's name is on it too: only its values can be a secret.
SHOWN = {"id", "activityDateTime", "displayName", "activityType", "activityOperationType", "activityResult"}
SHOWN |= {"category", "componentName", "auditResourceType", "userPrincipalName", "applicationDisplayName"}


def test_a_secret_anywhere_in_a_record_is_never_stored(db, cfg, client, microsoft):
    wifi = ms.policy("wifi", "DeviceConfiguration", "Office Wi-Fi", changed=[("PreSharedKey", "x", "y")])
    rules = ms.policy(
        "rule", "deviceCompliancePolicy", "Windows rules", category="Compliance",
        changed=[("PasswordMinimumLength", "8", "6"), ("OsMinimumVersion", "10.0.1", "10.0.2")],
    )  # fmt: skip
    pc = ms.record("pc", "Reprovision CloudPC", "CPC-ann", resource="CloudPC", category="Device")
    microsoft.logs[ms.INTUNE] = [planted(wifi, SHOWN), planted(rules, SHOWN)]
    microsoft.logs[ms.CLOUD_PCS] = [planted(pc, SHOWN)]
    named = {"id", "activityDateTime", "provisioningAction", "status", "UserPrincipalName", "identityType"}
    made = ms.account("made", "create", "bob@alpha.example", changed=[("password", "a", "b")])
    failed = ms.account("failed", "create", "eve@alpha.example", status="failure", code="Oops", reason="r")
    skipped = ms.account("skipped", "other", "sam@alpha.example", status="skipped", skip="NotEffectivelyEntitled")
    for r in (made, failed, skipped):
        r = planted(r, named | {"displayName"})
        microsoft.logs[ms.PROVISIONING].append(r)
    status, states = collect(db, client)
    assert (status, states) == ("succeeded", {"intune": "read", "provisioning": "read", "cloudpcs": "read"})
    assert len(held(db, client, "intune")) == 2 and len(held(db, client, "provisioning")) == 3
    db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    kept = everything_on_disk(cfg)
    assert "Office Wi-Fi" in kept and "PreSharedKey" in kept and "bob@alpha.example" in kept
    assert SECRET not in kept
    # A code that isn't one word is a sentence, so why it failed isn't known.
    assert {words.why(e) for e in held(db, client, "provisioning") if e.result == "failed"} == {
        "Microsoft gave no reason"
    }


@pytest.mark.parametrize("value", ["hunter2", "8 characters", "2024-01-01", "P@55", "1.2.3.4.5", "1234567", "", " "])
def test_a_rules_value_is_only_kept_when_it_could_not_be_anything_else(value):
    said = devices.entry(ms.policy("r", "deviceCompliancePolicy", "P", changed=[("PasswordRequired", "True", value)]))
    (change,) = said.changes
    assert (change.kept, change.new) == ((True, "") if not value.strip() else (False, ""))


def test_a_rule_is_known_by_its_own_name_and_not_by_part_of_it():
    assert devices.rule("PasswordMinimumLength") == "Shortest password"
    assert devices.rule("DeviceCompliancePolicy.Settings.PasswordMinimumLength") == "Shortest password"
    assert not devices.rule("WifiPasswordRequiredKey") and not devices.rule("customOmaUri")


@pytest.mark.parametrize(
    "raw", [{}, {"id": 7, "activityDateTime": 5}, {"id": "a"}, {"id": "a", "activityDateTime": ""}]
)
def test_a_record_without_an_id_or_a_time_is_left(raw):
    assert devices.entry(raw) is None and provisioning.entry(raw) is None


def test_odd_shapes_are_read_as_far_as_they_go():
    odd = ms.record("odd", "wipe ManagedDevice", "PC1") | {"actor": "somebody", "resources": ["x", {}, None]}
    assert (devices.entry(odd).who, devices.entry(odd).targets) == ("", ())
    odd = ms.account("odd", "create", "bob@x.com") | {"sourceIdentity": None, "servicePrincipal": [], "initiatedBy": 1}
    assert provisioning.entry(odd).target == ""


def test_what_the_provisioning_log_repeats_is_not_kept():
    kept = provisioning.entry
    assert kept(ms.account("a", "update", "bob@x.com")) is None
    assert kept(ms.account("b", "other", "bob@x.com", status="skipped", skip="RedundantExport")) is None
    assert (
        kept(ms.account("c", "other", "Sales", status="skipped", skip="NotEffectivelyEntitled", kind="Group")) is None
    )
    assert kept(ms.account("d", "update", "bob@x.com", status="failure", code="DuplicateTargetEntries")).why
    assert kept(ms.account("e", "disable", "bob@x.com")).action == "disable"


# -- Reading ---------------------------------------------------------------------------------------------------


def test_it_is_not_collected_until_the_client_was_told(db, two_tenants, client, microsoft):
    other = store.get_tenant(db, two_tenants[1])
    assert "admin_logs" in for_tenant(db, store.get_tenant(db, client))
    assert "admin_logs" not in for_tenant(db, other)
    status, _ = collect(db, other["id"])  # asked for by hand all the same
    assert status == "failed" and not microsoft.asked
    assert not (events.root(db) / "intune").exists()
    # It's collected with an app the client approved for other things, so it says nothing about that.
    assert REGISTRY["admin_logs"].addon


def test_the_first_reading_goes_back_a_year_and_the_next_a_day(db, client, microsoft):
    microsoft.logs[ms.INTUNE] = [
        ms.record(f"r{n}", "wipe ManagedDevice", f"PC{n}", at=ago(days)) for n, days in enumerate((0.1, 40, 364, 366))
    ]
    collect(db, client)
    assert {e.id for e in held(db, client, "intune", 800)} == {"r0", "r1", "r2"}
    back = {path: min(lo for p, lo, _ in microsoft.asked if p == path) for path in microsoft.logs}
    assert back[ms.PROVISIONING][:10] == ago(30)[:10] and back[ms.CLOUD_PCS][:10] == ago(365)[:10]
    microsoft.asked.clear()
    microsoft.logs[ms.INTUNE].append(ms.record("late", "wipe ManagedDevice", "PC9", at=ago(0.5)))
    collect(db, client)
    assert len(microsoft.asked) == 6 and "late" in {e.id for e in held(db, client, "intune")}
    assert events.coverage(db, client, "intune").up_to_date


def test_a_busy_time_is_read_in_shorter_stretches_and_all_of_it(db, client, microsoft, monkeypatch):
    microsoft.page = 2
    microsoft.logs[ms.INTUNE] = [
        ms.record(f"r{n}", "syncDevice ManagedDevice", f"PC{n}", at=ago(2, minutes=n)) for n in range(150)
    ]
    collect(db, client)
    while not events.coverage(db, client, "intune").up_to_date:
        collect(db, client)
    assert len(held(db, client, "intune")) == 150


def test_an_hour_with_more_than_a_run_reads_is_not_asked_for_forever(db, client, microsoft, monkeypatch):
    monkeypatch.setattr(read, "BUDGET", 45)
    monkeypatch.setattr(read.Reader.__init__, "__defaults__", (None, 45))
    microsoft.page = 1
    microsoft.logs[ms.INTUNE] = [
        ms.record(f"r{n}", "syncDevice ManagedDevice", f"PC{n}", at=ago(minutes=1 + n / 60)) for n in range(60)
    ]
    for _ in range(12):
        status, _ = collect(db, client)
        if events.coverage(db, client, "intune").up_to_date:
            break
    assert events.coverage(db, client, "intune").up_to_date
    assert len(held(db, client, "intune")) >= 45


def test_what_microsoft_did_not_answer_for_stays_a_gap(db, client, microsoft):
    microsoft.logs[ms.INTUNE] = [
        ms.record("new", "wipe ManagedDevice", "PC1", at=ago(1)),
        ms.record("old", "wipe ManagedDevice", "PC2", at=ago(100.5)),
        ms.record("older", "wipe ManagedDevice", "PC3", at=ago(200)),
    ]
    bad = ago(100.5)[:19]
    microsoft.fails = lambda path, lo, hi: path == ms.INTUNE and lo[:19] < bad < hi[:19]
    status, states = collect(db, client)
    assert (status, states["intune"]) == ("partial", "read")
    assert {e.id for e in held(db, client, "intune")} == {"new", "older"}
    assert len(events.coverage(db, client, "intune").gaps) == 1
    microsoft.fails = lambda path, lo, hi: False
    collect(db, client)
    assert {e.id for e in held(db, client, "intune")} == {"new", "old", "older"}
    assert events.coverage(db, client, "intune").up_to_date


@pytest.mark.parametrize(
    ("answer", "state", "status"),
    [
        ((403, ms.refused("Forbidden", "Application is not authorized")), "waiting", "succeeded"),
        ((403, ms.refused("Authentication_RequestFromNonPremiumTenantOrB2CTenant", "No")), "unavailable", "succeeded"),
        ((400, ms.refused("BadRequest", "Request not applicable to target tenant.")), "unavailable", "succeeded"),
        ((503, ms.refused("Unavailable", "Later")), "failed", "partial"),
        ((409, ms.refused("Conflict", "What")), "failed", "partial"),
    ],
)
def test_each_way_of_not_answering_is_told_apart(db, client, microsoft, answer, state, status):
    microsoft.answers[ms.PROVISIONING] = answer
    microsoft.logs[ms.INTUNE] = [ms.record("a", "wipe ManagedDevice", "PC1")]
    got, states = collect(db, client)
    assert (got, states["provisioning"], states["intune"]) == (status, state, "read")
    assert events.coverage(db, client, "provisioning").detailed_from is None
    said = report(db, client, "provisioning-log").unavailable
    assert said and said not in (extra_data.OFF, extra_data.NEXT)


def test_a_failure_that_repeats_is_kept_once_a_month(db, client, microsoft):
    first = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0)
    tries = [
        ms.account(f"t{n}", "create", "eve@x.com", status="failure", code="Refused", at=ago(minutes=40 * n + 1))
        for n in range(20)
    ]
    microsoft.logs[ms.PROVISIONING] = [
        *tries,
        ms.account("another", "create", "eve@x.com", status="failure", code="Refused", app="Zoom", at=ago(minutes=2)),
    ]
    collect(db, client)
    microsoft.logs[ms.PROVISIONING].append(
        ms.account("again", "create", "eve@x.com", status="failure", code="Refused", at=ago(minutes=0.5))
    )
    collect(db, client)
    months = {r["activityDateTime"][:7] for r in tries}
    found = held(db, client, "provisioning")
    assert len([e for e in found if e.app == "Slack"]) == len(months), first
    assert len([e for e in found if e.app == "Zoom"]) == 1


def test_a_record_that_cannot_be_read_says_so_without_what_was_in_it(db, cfg, client, microsoft, monkeypatch, caplog):
    def broken(record):
        raise ValueError(record["displayName"])

    logs = tuple(dataclasses.replace(log, clean=broken) if log is read.INTUNE else log for log in read.LOGS)
    monkeypatch.setattr(read, "LOGS", logs)
    microsoft.logs[ms.INTUNE] = [ms.record("a", SECRET, "PC1")]
    status, states = collect(db, client)
    assert (status, states["intune"]) == ("partial", "read")
    said = " ".join(r["message"] for r in db.execute("SELECT message FROM run_events"))
    assert "1 record couldn't be understood" in said
    assert SECRET not in said + caplog.text


# -- Switching off, and whose it is ----------------------------------------------------------------------------


def test_switched_off_on_the_way_nothing_more_is_kept(db, client, microsoft):
    microsoft.logs[ms.INTUNE] = [ms.record("a", "wipe ManagedDevice", "PC1")]
    microsoft.before = lambda path: path == ms.INTUNE and extra_data.stop(db, client, "priya", delete=True)
    _, states = collect(db, client)
    assert set(states.values()) == {"off"} and not held(db, client, "intune")
    assert events.coverage(db, client, "intune").read_to is None


def test_deleting_takes_every_log_and_the_next_reading_starts_again(db, two_tenants, client, microsoft):
    other = two_tenants[1]
    extra_data.told(db, other, [i.key for i in extra_data.offered(db, other)], "priya")
    for path, row in (
        (ms.INTUNE, ms.record("a", "wipe ManagedDevice", "PC1")),
        (ms.PROVISIONING, ms.account("b", "create", "bob@x.com")),
        (ms.CLOUD_PCS, ms.record("c", "Reprovision CloudPC", "CPC", resource="CloudPC")),
    ):
        microsoft.logs[path] = [row]
    collect(db, client), collect(db, other)
    extra_data.stop(db, client, "priya", delete=True)
    assert report(db, client, "intune-log-devices").unavailable == extra_data.OFF
    extra_data_delete.forget(db, client)
    for log in read.LOGS:
        assert not held(db, client, log.store) and len(held(db, other, log.store)) == 1
        assert events.coverage(db, client, log.store).read_to is None
    extra_data.told(db, client, [i.key for i in extra_data.offered(db, client)], "priya")
    assert report(db, client, "intune-log-devices").unavailable == extra_data.NEXT
    collect(db, client)
    assert len(held(db, client, "intune")) == 1


def test_a_deleted_client_leaves_nothing_behind(db, two_tenants, client, microsoft):
    microsoft.logs[ms.INTUNE] = [ms.record("a", "wipe ManagedDevice", "PC1")]
    collect(db, client)
    base, key = events.root(db), events.tenant_key(db, client)
    events.delete_tenant(base, key)
    for path in (base / "intune").glob("*.db"):
        with closing(sqlite3.connect(path)) as conn:
            assert not conn.execute("SELECT 1 FROM entry WHERE tenant = ?", (key,)).fetchone()
            assert not conn.execute("SELECT 1 FROM label WHERE tenant = ?", (key,)).fetchone()


# -- The reports -----------------------------------------------------------------------------------------------


def report(db, tenant_id, key, now=None):
    return data_reports.build(
        db, store.get_tenant(db, tenant_id), key, now or datetime.now(UTC) + timedelta(seconds=5),
        opens=data_reports.everything,
    )  # fmt: skip


def compliance(rid, name, **more):
    return ms.policy(rid, "deviceCompliancePolicy", name, category="Compliance", **more)


DEVICE_ROWS = [
    ms.record("wipe", "wipe ManagedDevice", "Lost phone"),
    ms.record("fresh", "cleanWindowsDevice ManagedDevice", "Fresh start"),
    ms.record("retire", "retire ManagedDevice", "Old phone"),
    ms.record("delete", "Delete ManagedDevice", "Gone laptop", operation="Delete"),
    ms.record("lock", "remoteLock ManagedDevice", "Bus phone"),
    ms.record("pin", "resetPasscode ManagedDevice", "Forgot phone"),
    ms.record("find", "locateDevice ManagedDevice", "Taxi phone"),
    ms.record("boot", "rebootNow ManagedDevice", "Slow PC"),
    ms.record("sync", "syncDevice ManagedDevice", "Stale PC"),
    ms.record("name", "setDeviceName ManagedDevice", "Renamed PC"),
    ms.record("key", "rotateBitLockerKeys ManagedDevice", "Key PC"),
    ms.record("laps", "rotateLocalAdminPassword ManagedDevice", "Local PC"),
    ms.record("odd", "sparkle ManagedDevice", "Odd PC"),
    ms.record("no", "wipe ManagedDevice", "Refused PC", result="Failure"),
    *(ms.record(f"many{n}", "wipe ManagedDevice", f"M{n}", at=ago(20, n), who=ms.app("Mass tool")) for n in range(12)),
    *(ms.record(f"few{n}", "wipe ManagedDevice", f"F{n}", at=ago(30, n), who=ms.person("few@x.com")) for n in range(9)),
]
POLICY_ROWS = [
    compliance("rule", "Easier rule", changed=[("PasswordMinimumLength", "8", "6"), ("Description", "a", "b")]),
    ms.policy("profile", "windows10GeneralConfiguration", "Wi-Fi profile", changed=[("PreSharedKey", "a", "b")]),
    ms.policy("catalog", "DeviceManagementConfigurationPolicy", "Catalog", operation="Create"),
    ms.policy("base", "DeviceManagementIntent", "Firewall rules", operation="Delete", category="DeviceIntent"),
    ms.policy("for", "DeviceConfigurationAssignment", "Given to Sales", operation="Create"),
    ms.policy("app", "MobileApp", "7-Zip", operation="Create", category="Application"),
    ms.policy("script", "DeviceManagementScript", "Map drives", operation="Create"),
    ms.policy("ring", "WindowsUpdateForBusinessConfiguration", "Pilot ring", category="SoftwareUpdates"),
    ms.policy("mam", "iosManagedAppProtection", "Phone rules", category="Application"),
    ms.policy("join", "WindowsAutopilotDeploymentProfile", "Autopilot", category="Enrollment"),
    ms.policy("role", "RoleAssignment", "Helpdesk people", operation="Create", category="Role"),
    ms.policy("apns", "ApplePushNotificationCertificate", "Apple certificate", category="OnPremiseAccess"),
    ms.policy("two", "OperationApprovalPolicy", "Two admins", operation="Create", category="Other"),
    ms.policy("tool", "MobileApp", "By a tool", category="Application", who=ms.app()),
    ms.policy("brand", "OrganizationalBranding", "Something new", category="Other"),
    ms.policy("bad", "MobileApp", "Refused app", category="Application", result="Failure"),
]
ACCOUNT_ROWS = [
    ms.account("made", "create", "starter@x.com", changed=[('emails[type eq "work"].value', "", "starter@x.com")]),
    ms.account("off", "disable", "leaver@x.com"),
    ms.account("mark", "stagedDelete", "marked@x.com"),
    ms.account("gone", "delete", "older@x.com"),
    ms.account("fail", "update", "eve@x.com", status="failure", code="DuplicateTargetEntries", reason="two of eve"),
    ms.account("skip", "other", "sam@x.com", status="skipped", skip="NotEffectivelyEntitled"),
]
CLOUD_ROWS = [
    ms.record("re", "Reprovision CloudPC", "CPC-ann", resource="CloudPC", category="CloudPC", component="CloudPC"),
    ms.policy("plan", "CloudPcProvisioningPolicy", "Sales PCs", category="Other"),
]
# Each report, and exactly what it finds among all of the above, by name.
CASES = {
    "intune-devices": {r["resources"][0]["displayName"] for r in DEVICE_ROWS if r["activityResult"] == "Success"},
    "intune-devices-wiped": {"Lost phone", "Fresh start", *(f"M{n}" for n in range(12)), *(f"F{n}" for n in range(9))},
    "intune-devices-retired": {"Old phone", "Gone laptop"},
    "intune-devices-locked": {"Bus phone", "Forgot phone", "Taxi phone"},
    "intune-devices-restarted": {"Slow PC", "Stale PC", "Renamed PC"},
    "intune-devices-keys": {"Key PC", "Local PC"},
    "intune-devices-many": {"12"},
    "intune-devices-failed": {"Refused PC"},
    "intune-changes": {r["resources"][0]["displayName"] for r in POLICY_ROWS if r["activityResult"] == "Success"},
    "intune-changes-compliance": {"Easier rule"},
    "intune-changes-settings": {"Wi-Fi profile", "Catalog", "Given to Sales"},
    "intune-changes-security": {"Firewall rules"},
    "intune-changes-who-for": {"Given to Sales"},
    "intune-changes-apps": {"7-Zip", "By a tool"},
    "intune-changes-scripts": {"Map drives"},
    "intune-changes-updates": {"Pilot ring"},
    "intune-changes-app-protection": {"Phone rules"},
    "intune-changes-enrolment": {"Autopilot"},
    "intune-changes-roles": {"Helpdesk people"},
    "intune-changes-links": {"Apple certificate"},
    "intune-changes-approval": {"Two admins"},
    "intune-changes-by-app": {"By a tool"},
    "provisioned-created": {"starter@x.com"},
    "provisioned-removed": {"leaver@x.com", "marked@x.com", "older@x.com"},
    "provisioned-failed": {"eve@x.com"},
    "provisioned-left-out": {"sam@x.com"},
    "cloud-pc-changes": {"CPC-ann"},
    "cloud-pc-settings-changed": {"Sales PCs"},
}


@pytest.fixture
def read_all(db, client, microsoft):
    microsoft.logs[ms.INTUNE] = copy.deepcopy(DEVICE_ROWS + POLICY_ROWS)
    microsoft.logs[ms.PROVISIONING] = copy.deepcopy(ACCOUNT_ROWS)
    microsoft.logs[ms.CLOUD_PCS] = copy.deepcopy(CLOUD_ROWS)
    assert collect(db, client)[0] == "succeeded"
    return client


def test_every_report_here_has_a_case():
    assert set(CASES) == {e.key for e in ENTRIES.values() if e.report in MINE}


def test_each_report_finds_its_own(db, read_all):
    wrong = {}
    for key, wanted in CASES.items():
        found = judge(report(db, read_all, ENTRIES[key].report), ENTRIES[key])
        assert not found.problem, (key, found.problem)
        at = next(
            i for i, c in enumerate(found.section.columns) if c in ("Device", "Devices", "Name", "Account", "Cloud PC")
        )
        got = set()
        for r in found.rows:
            cell = found.section.rows[r][at]
            got |= set(cell) if isinstance(cell, list) else {str(cell)}
        if got != wanted:
            wrong[key] = (got, wanted)
    assert not wrong


def test_a_rules_values_are_shown_and_another_settings_are_not(db, read_all):
    table = report(db, read_all, "intune-log").sections[0]
    row = next(r for r in table.rows if str(r[2]) == "Easier rule")
    assert [list(getattr(c, "parts", ())) for c in row[4:7]] == [
        ["Shortest password", "Description"],
        ["Shortest password: 8"],
        ["Shortest password: 6"],
    ]
    wifi = next(r for r in table.rows if str(r[2]) == "Wi-Fi profile")
    assert [list(getattr(c, "parts", ())) for c in wifi[4:7]] == [["PreSharedKey"], [], []]


def test_why_an_account_did_not_get_there_is_in_words(db, read_all):
    rows = report(db, read_all, "provisioning-log").sections[1].rows
    assert {(r[2], r[4]) for r in rows} == {
        ("eve@x.com", "More than one account in the app matches"),
        ("sam@x.com", "Not assigned to the app, or left out by its rules"),
    }


def test_nothing_happened_is_an_answer_of_its_own(db, two_tenants, client, microsoft):
    collect(db, client)
    empty = report(db, client, "intune-log")
    assert not empty.unavailable and empty.sections[0].empty == "None in this time."
    assert report(db, two_tenants[1], "intune-log").unavailable == extra_data.OFF


def test_switched_off_and_not_deleted_it_says_where_it_ends(db, read_all):
    extra_data.stop(db, read_all, "priya")
    said = report(db, read_all, "intune-log")
    assert said.sections[0].rows and any("isn't kept for this client any more" in n for n in said.notes)


def test_nothing_that_reads_the_other_stores_comes_across_these(db, read_all):
    for name in ("signins", "audits", "activity"):
        assert not (events.root(db) / name).exists()
    assert json.dumps([e.key for e in ENTRIES.values() if e.report in MINE and not e.staff_only]) == "[]"
