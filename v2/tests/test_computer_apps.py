"""The apps on each company computer and the work apps people use on phones (2.29): only for a client who has been told,
only company computers by name, read a few each night, and never what a phone is called."""

import json
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import computer_apps as ca
from officesentry import extra_data, store
from officesentry.collectors import REGISTRY
from officesentry.collectors.base import RunContext
from officesentry.graph import GraphClient
from officesentry.snapshot import TenantSnapshot
from tests import computerappsdata as cad
from tests import devicedata as dd
from tests import seed
from tests.extradata import told

NOW = datetime.now(UTC)


def _device(ident: str, *, owner="company", system="Windows", synced=NOW) -> tuple[str, dict]:
    fields = {"deviceName": ident.upper(), "operatingSystem": system, "managedDeviceOwnerType": owner}
    return ident, {**fields, "lastSyncDateTime": synced.isoformat()}


@pytest.fixture
def night(db, two_tenants):
    """Collect one source again, as another night would, with these devices in Intune."""
    alpha, _ = two_tenants
    told(db, alpha)

    def begin(key: str) -> int:
        ident = store.enqueue_run(db, alpha, key)
        db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (ident,))
        return ident

    def run(key="computer_apps", devices=None, *, capabilities=None, **mocked) -> dict:
        if devices is not None:
            listed = begin("devices")
            store.add_objects(db, listed, "managed_device", devices)
            store.finish_run(db, listed, "succeeded")
        ident = begin(key)
        asked: list[str] = []
        with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
            cad.mock(rsps, asked=asked, **mocked)
            graph = GraphClient(lambda: "t", sleep=lambda s: None)
            ctx = RunContext(db, ident, store.get_tenant(db, alpha), graph, capabilities or {})
            REGISTRY[key]().collect(ctx)
            ctx.note_missed()
        store.finish_run(db, ident, "partial" if ctx.warnings else "succeeded")
        kinds = {k: {r["_id"]: r for r in store.run_objects(db, ident, k)} for k in KINDS}
        return {**kinds, "asked": asked, "warnings": ctx.warnings, "run": ident}

    run.tenant = alpha
    return run


KINDS = (ca.APPS, ca.NAMES, ca.STATUS, "protected_app", "phone_work_apps_status")


def _names(found: dict, ident: str) -> set[str]:
    return {found[ca.NAMES][str(n)]["name"] for n in found[ca.APPS][ident]["apps"]}


# -- Apps on computers -----------------------------------------------------------------------------


def test_what_is_kept_of_a_computer(night):
    found = night(devices=[_device("md1"), _device("md2")])
    assert [found[ca.STATUS]["status"][k] for k in ("state", "computers", "read")] == ["read", 2, 2]
    one = found[ca.APPS]["md2"]
    assert (one["memory"], one["sku"], one["edition"]) == (4 * cad.GB, 101, "Professional")
    assert _names(found, "md1") == {"Google Chrome", "7-Zip 24.09 (x64)", "Steam"}
    assert len(found["asked"]) == 2 and not found["warnings"]
    assert all("$select=" in url and "deviceActionResults" not in url for url in found["asked"])


def test_nothing_is_asked_or_kept_until_the_client_has_been_told(db, night):
    night(devices=[_device("md1")])
    assert night("phone_work_apps")["protected_app"]
    told(db, night.tenant, False)
    for key in ("computer_apps", "phone_work_apps"):
        found = night(key)
        assert not found["asked"] and not found["warnings"]
        assert not any(found[k] for k in KINDS if "status" not in k), "last night's rows were carried over"
        assert found[f"{key}_status"]["status"]["state"] == "off"


@pytest.mark.parametrize(
    "device",
    [
        _device("md1", owner="personal"),
        _device("md1", owner="unknown"),
        _device("md1", owner=None),
        _device("md1", system="iOS"),
        _device("md1", system="Android"),
    ],
)
def test_only_company_computers_are_asked_about(night, device):
    found = night(devices=[device, _device("md2")])
    assert set(found[ca.APPS]) == {"md2"}
    assert not any("md1" in url for url in found["asked"])


def test_a_computer_that_becomes_personal_loses_its_rows_the_same_night(night):
    night(devices=[_device("md1"), _device("md2")])
    found = night(devices=[_device("md1", owner="personal"), _device("md2", synced=NOW - timedelta(days=9))])
    assert set(found[ca.APPS]) == {"md2"}
    assert {n["name"] for n in found[ca.NAMES].values()} == {"Google Chrome", "AnyDesk"}  # and its apps' names go


@pytest.mark.parametrize("status", [None, {"expand": 400}])
def test_the_owner_is_checked_again_in_the_answer(night, status):
    """The list of devices may be a day old."""
    mine = cad.computer("md1", cad.STEAM, owner="personal")
    found = night(devices=[_device("md1")], computers=[mine], status=status)
    assert not found[ca.APPS] and not found[ca.NAMES]
    assert not any("/detectedApps" in url for url in found["asked"])


def test_apps_are_asked_for_by_themselves_where_both_at_once_is_refused(night):
    found = night(devices=[_device("md1"), _device("md2")], status={"expand": 400})
    assert _names(found, "md2") == {"Google Chrome", "AnyDesk"} and found[ca.APPS]["md2"]["memory"]
    assert sum("$expand" in url for url in found["asked"]) == 1  # and isn't tried again
    assert not found["warnings"]


def test_a_few_each_night_the_longest_waiting_first(night):
    devices = [_device(f"pc{n:03}") for n in range(120)]
    computers = [cad.computer(i, cad.CHROME) for i, _ in devices]
    first = night(devices=devices, computers=computers)
    assert (len(first["asked"]), first[ca.STATUS]["status"]["read"]) == (50, 50)
    second = night(computers=computers)
    assert len(second[ca.APPS]) == 100 and not {*first["asked"]} & {*second["asked"]}
    third = night(computers=computers)
    assert len(third[ca.APPS]) == 120
    assert ca.nightly(5000) == 715


def test_one_that_hasnt_checked_in_since_is_left_alone(night):
    quiet = _device("md1", synced=NOW - timedelta(days=3))
    before = night(devices=[quiet])
    after = night()
    assert not after["asked"] and after[ca.APPS]["md1"]["apps"] == before[ca.APPS]["md1"]["apps"]
    again = night(devices=[_device("md1", synced=NOW + timedelta(hours=1))])
    assert len(again["asked"]) == 1


def test_what_is_to_be_deleted_isnt_carried_on(db, night):
    """Told again before the delete has run: every computer is asked about again, and one that fails has nothing."""
    first = night(devices=[_device("md1"), _device("md2")])
    assert len(first[ca.APPS]) == 2
    extra_data.stop(db, night.tenant, "priya", delete=True)
    told(db, night.tenant)
    was, again = "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"
    db.execute("UPDATE runs SET created_at = ?, started_at = ?", (was, was))
    db.execute("UPDATE extra_data_told SET told_at = ?", (was,))
    db.execute("UPDATE extra_data_told SET stopped_at = ?, forget_at = ? WHERE stopped_at IS NOT NULL", (again, again))
    db.execute("UPDATE extra_data_told SET told_at = ? WHERE stopped_at IS NULL", (again,))
    found = night(devices=[_device("md1", synced=NOW - timedelta(days=9)), _device("md2")], status={"md2": 503})
    assert set(found[ca.APPS]) == {"md1"} and len({u for u in found["asked"] if "md1" in u}) == 1


def test_an_app_keeps_its_number_and_goes_when_no_computer_has_it(night):
    before = night(devices=[_device("md1")])
    later = NOW + timedelta(hours=1)
    changed = [cad.computer("md1", cad.CHROME, cad.ANYDESK)]
    after = night(devices=[_device("md1", synced=later)], computers=changed)
    numbers = [{n["name"]: i for i, n in f[ca.NAMES].items()} for f in (before, after)]
    assert numbers[0]["Google Chrome"] == numbers[1]["Google Chrome"]
    assert set(numbers[1]) == {"Google Chrome", "AnyDesk"}
    assert numbers[1]["AnyDesk"] not in numbers[0].values()


def test_one_that_fails_keeps_its_last_answer_and_one_thats_gone_doesnt(night):
    devices = [_device("md1"), _device("md2")]
    before = night(devices=devices)
    later = [_device(i, synced=NOW + timedelta(hours=1)) for i, _ in devices]
    after = night(devices=later, status={"md1": 500, "md2": 404})
    assert after[ca.APPS]["md1"]["read"] == before[ca.APPS]["md1"]["read"]
    assert "md2" not in after[ca.APPS]
    assert after["warnings"] and after[ca.STATUS]["status"]["state"] == "failed"


def test_a_refusal_stops_the_night_early_and_keeps_what_was_there(night):
    devices = [_device(f"pc{n}") for n in range(20)]
    computers = [cad.computer(i, cad.CHROME) for i, _ in devices]
    night(devices=devices, computers=computers)
    later = [_device(i, synced=NOW + timedelta(hours=1)) for i, _ in devices]
    denied = night(devices=later, computers=computers, status={"*": 403})
    assert len(denied["asked"]) == 1 and len(denied[ca.APPS]) == 20
    assert "Couldn't read" in denied["warnings"][0]
    broken = night(devices=later, computers=computers, status={"*": 400})
    assert len(broken["asked"]) < 12


def test_without_intune_nothing_is_asked(night):
    found = night(capabilities={"intune": False})
    assert not found["asked"] and found[ca.STATUS]["status"]["state"] == "unavailable"


@pytest.mark.parametrize(
    ("name", "plain"),
    [
        ("7-Zip 24.09 (x64)", "7-Zip"),
        ("Mozilla Firefox (x64 en-GB)", "Mozilla Firefox"),
        ("Zoom (64-bit)", "Zoom"),
        ("Notepad++ (64-bit x64)", "Notepad++"),
        ("Python 3.12.1 (64-bit)", "Python"),
        ("Office 16", "Office 16"),  # a number that's part of the name
        ("1.2.3", "1.2.3"),
    ],
)
def test_what_an_app_is_called_without_its_version(name, plain):
    assert ca.plain_name(name) == plain


# -- Work apps on phones ---------------------------------------------------------------------------


@pytest.fixture
def phones(night):
    listed = [(d["id"], {k: v for k, v in d.items() if k != "id"}) for d in dd.MANAGED_DEVICES]

    def read(**mocked):
        return night("phone_work_apps", listed, **mocked)

    return read


def test_what_is_kept_of_a_work_app(phones):
    found = phones()
    rows = found["protected_app"]
    assert set(rows) == {"reg1", "reg2", "reg3"} and not found["warnings"]
    assert rows["reg1"]["phone"] == rows["reg2"]["phone"] != rows["reg3"]["phone"]
    assert [rows[r]["device"] for r in ("reg1", "reg2", "reg3")] == ["md3", "md3", None]
    assert (rows["reg3"]["platform"], rows["reg3"]["app"]) == ("Android", "com.microsoft.office.outlook")
    assert "deviceName" not in found["asked"][0] and "tag-1" not in json.dumps(rows)


def test_a_phones_name_is_never_kept_even_when_microsoft_sends_it(phones):
    found = phones(status={"phone fields": 400})
    assert len(found["asked"]) == 2 and len(found["protected_app"]) == 3
    assert "Ann" not in json.dumps(found["protected_app"])


def test_only_the_latest_record_of_an_app_on_a_phone(phones):
    again = [cad.used(f"reg{n}", "u1", "com.microsoft.skype.teams", "tag-1", days=d) for n, d in ((1, 90), (2, 1))]
    other = cad.used("reg3", "u1", "com.microsoft.skype.teams", "tag-9", days=50)
    assert set(phones(phones=[*again, other])["protected_app"]) == {"reg2", "reg3"}


@pytest.mark.parametrize(("status", "state"), [(404, "unavailable"), (500, "failed"), (403, "waiting")])
def test_how_reading_them_went(phones, status, state):
    found = phones(status={"phones": status})
    assert found["phone_work_apps_status"]["status"]["state"] == state and not found["protected_app"]


# -- AI tools --------------------------------------------------------------------------------------


def test_the_whole_collection_with_both(db, two_tenants):
    told(db, two_tenants[0])
    seed.seed_tenant(db, two_tenants[0])
    snap = TenantSnapshot(db, store.get_tenant(db, two_tenants[0]))
    assert set(ca.computers(snap)) == {"md1", "md2"} and len(snap.objects("phone_work_apps", "protected_app")) == 3
