"""The files, links, addresses and apps behind Defender's alerts (2.29): only for a client that has been told, only what
Microsoft holds to blame, and never a name, a folder, a whole link or anything from an email."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import alert_items, extra_data, extra_data_delete, retention, store
from officesentry.reports import data_reports, kept_rows, registry
from officesentry.snapshot import TenantSnapshot
from tests import extradata
from tests import securitydata as sec
from tests.seed import seed_tenant
from tests.test_daytime import MINUTE, portal  # noqa: F401  (a client whose alerts are read through the day)

LOGIN, FILES = "login.pay-secure.example", "files.pay-secure.example"


@pytest.fixture
def told(db, two_tenants):
    """Says whether the first client has been told."""

    def say(yes: bool) -> None:
        if yes:
            extradata.told(db, two_tenants[0])
        else:
            extra_data.stop(db, two_tenants[0], "priya")

    say(True)
    return say


def _kept(db, tenant_id) -> dict[str, dict]:
    snap = TenantSnapshot(db, store.get_tenant(db, tenant_id))
    return {r["_id"]: r for r in snap.objects("security_alerts", alert_items.KIND) or []}


def _report(db, tenant_id, key="alert-items"):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key, datetime.now(UTC))


def _rows(report) -> dict[str, dict]:
    section = report.sections[0]
    return {row[0]: dict(zip(section.columns, row, strict=True)) for row in section.rows}


def _behind(*evidence, **alert) -> list[tuple[str, dict]]:
    return alert_items.behind({"id": "a", "serviceSource": "microsoft365Defender", "evidence": list(evidence), **alert})


def _values(*evidence, **alert) -> list[str]:
    return [row["value"] for _, row in _behind(*evidence, **alert)]


# -- What's kept ---------------------------------------------------------------------------------


def test_a_client_that_was_told_has_what_was_behind_each_alert(db, two_tenants, told):
    seed_tenant(db, two_tenants[0])
    kept = {(r["alert"], r["what"], r["value"], r["done"]) for r in _kept(db, two_tenants[0]).values()}
    assert kept == {
        ("a1", "link", LOGIN, "blocked"),
        ("a1", "link", FILES, "pendingApproval"),
        ("a1", "address", sec.ATTACKERS_ADDRESS, "none"),
        ("a2", "file", sec.HASH, "active"),
        ("a5", "link", LOGIN, "blocked"),
        ("a5", "app", "5f3c1a52-0b1d", "remediated"),
    }


@pytest.mark.parametrize("yes", [True, False])
def test_names_folders_whole_links_and_emails_are_never_stored(db, two_tenants, told, yes):
    told(yes)
    seed_tenant(db, two_tenants[0])
    run = store.latest_run(db, two_tenants[0], "security_alerts")
    kinds = {r["kind"] for r in db.execute("SELECT DISTINCT kind FROM objects WHERE run_id = ?", (run["id"],))}
    assert (alert_items.KIND in kinds) is yes and (alert_items.READ_TOO in kinds) is yes
    stored = json.dumps([store.run_objects(db, run["id"], kind) for kind in sorted(kinds)])
    for text in (*sec.NEVER_KEPT, sec.COMMAND_LINE, "Your invoice is overdue"):
        assert text not in stored


def test_a_client_that_was_not_told_has_nothing_and_no_warning(db, two_tenants, told):
    told(False)
    seed_tenant(db, two_tenants[0])
    run = store.latest_run(db, two_tenants[0], "security_alerts")
    assert run["status"] == "succeeded" and not _kept(db, two_tenants[0])
    report = _report(db, two_tenants[0])
    assert report.unavailable == extra_data.OFF and not report.sections


@pytest.mark.parametrize("source", ["dataLossPrevention", "microsoftInsiderRiskManagement", "unknownFutureValue"])
def test_nothing_is_kept_from_an_alert_about_staff(source):
    assert _values(sec.file("x.exe", sec.HASH)) == [sec.HASH]
    assert _values(sec.file("x.exe", sec.HASH), serviceSource=source) == []


@pytest.mark.parametrize(
    ("link", "kept"),
    [
        ("https://ann:secret@Bad.Example:8443/ann?x#y", "bad.example"),
        ("bad.example/path", "bad.example"),
        ("https://bad.example/?to=https://other.example/", "bad.example"),
        ("https://bad.example\\@good.example/", "bad.example"),
        ("http://93.184.216.34/ann", "93.184.216.34"),
        ("http://[2606:2800:220:1::1]:80/ann", "2606:2800:220:1::1"),
        ("http://192.168.1.4/ann", None),
        ("http://files.corp.local/ann", None),
        ("http://annslaptop/share", None),
        ("mailto:ann@x.com", None),
        ("ann@x.com", None),
        ("", None),
        (None, None),
        (7, None),
    ],
)
def test_a_link_is_kept_as_its_domain(link, kept):
    assert alert_items.domain(link) == kept


@pytest.mark.parametrize(
    ("given", "kept"),
    [
        ("93.184.216.34", "93.184.216.34"),
        ("::ffff:93.184.216.34", "93.184.216.34"),
        ("::ffff:10.0.0.1", None),
        ("10.0.0.1", None),
        ("100.64.0.1", None),
        ("169.254.1.1", None),
        ("127.0.0.1", None),
        ("224.0.0.1", None),
        ("fe80::1", None),
        ("fd00::1", None),
        ("nonsense", None),
        (None, None),
    ],
)
def test_only_addresses_on_the_internet_are_kept(given, kept):
    assert alert_items.address(given) == kept


def test_only_what_microsoft_holds_to_blame_is_kept():
    ip = {"ipAddress": sec.ATTACKERS_ADDRESS}
    assert _values(*(sec.item("ip", v, **ip) for v in ("unknown", "noThreatsFound", None))) == []
    assert _values(sec.item("ip", "suspicious", **ip)) == [sec.ATTACKERS_ADDRESS]
    assert _values(sec.item("ip", "unknown", **ip, roles=["attacker"])) == [sec.ATTACKERS_ADDRESS]
    # A role only counts for an address: a file or an app with one still needs Microsoft's word against it.
    assert _values({**sec.file("x.exe", sec.HASH, "unknown"), "roles": ["attacker"]}) == []


def test_a_file_without_a_real_hash_is_left_out():
    assert _values(sec.file("x.exe", None), sec.file("x.exe", "C:\\Users\\ann\\x.exe")) == []
    assert _values(sec.item("fileHash", algorithm="sha256", value=sec.HASH.upper())) == [sec.HASH]
    assert _values(sec.item("fileHash", algorithm="md5", value="ab" * 16)) == []


def test_at_most_ten_of_each_are_kept_for_an_alert_and_the_same_one_once():
    links = [sec.item("url", url=f"https://bad{n}.example/") for n in range(25)]
    assert len(_values(*links, sec.file("x.exe", sec.HASH))) == alert_items.NAMED + 1
    twice = [sec.file("x.exe", sec.HASH, done=done) for done in ("remediated", "active", "blocked")]
    [(_, row)] = _behind(*twice)
    assert row["done"] == "active"  # on the computer that still has it


@pytest.mark.parametrize("odd", [None, 7, "text", {}, [None, 7, "x", {}], [{"@odata.type": 7}]])
def test_odd_evidence_is_left_out(odd):
    assert alert_items.behind({"id": "a", "evidence": odd}) == []


def test_another_client_who_is_switched_off_has_nothing(db, two_tenants, told):
    extra_data.stop(db, two_tenants[1], "priya")
    seed_tenant(db, two_tenants[1])
    assert not _kept(db, two_tenants[1])
    assert _report(db, two_tenants[1]).unavailable == extra_data.OFF


# -- When it goes --------------------------------------------------------------------------------


def test_the_first_collection_after_the_tick_comes_off_leaves_none(db, two_tenants, told):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert _kept(db, alpha)
    told(False)
    seed_tenant(db, alpha)
    assert not _kept(db, alpha)
    retention.prune_superseded(db)
    for kind in (alert_items.KIND, alert_items.READ_TOO):
        assert not db.execute("SELECT 1 FROM objects WHERE kind = ?", (kind,)).fetchone()
        assert kind in retention.UNRECORDED  # so no earlier day has them either


def test_a_read_by_day_adds_new_ones_but_never_starts_it(portal, told):  # noqa: F811
    def alert(aid, after, *evidence):
        portal.ms.alert(aid, portal.at(after))
        portal.ms.alerts[aid]["evidence"] = list(evidence)

    def values():
        return sorted(r["value"] for r in _kept(portal.db, portal.a).values())

    told(False)
    alert("d1", -5 * MINUTE, sec.item("url", url="https://one.example/"))
    portal.night()
    told(True)
    alert("d2", 10 * MINUTE, sec.item("url", url="https://two.example/"))
    portal.day(16 * MINUTE)
    assert values() == [], "only the night reads every alert"
    assert _report(portal.db, portal.a).unavailable == extra_data.NEXT

    portal.night(timedelta(hours=12))
    assert values() == ["one.example", "two.example"]
    alert("d2", timedelta(hours=12, minutes=10), sec.item("url", url="https://changed.example/"))
    portal.day(timedelta(hours=12, minutes=32))
    assert values() == ["changed.example", "one.example"]

    told(False)
    alert("d3", timedelta(hours=12, minutes=40), sec.item("url", url="https://three.example/"))
    portal.day(timedelta(hours=13, minutes=10))
    assert portal.ids("security_alerts", "security_alert") == ["d1", "d2", "d3"]
    assert _report(portal.db, portal.a).unavailable == extra_data.OFF
    portal.night(timedelta(hours=24))
    assert values() == []


def test_once_deleted_nothing_reads_as_none_and_a_new_tick_waits_for_the_night(portal, told):  # noqa: F811
    def alert(aid, after):
        portal.ms.alert(aid, portal.at(after))
        portal.ms.alerts[aid]["evidence"] = [sec.item("url", url=f"https://{aid}.example/")]

    alert("one", -5 * MINUTE)
    portal.night()
    assert [r["value"] for r in _kept(portal.db, portal.a).values()] == ["one.example"]
    extra_data.stop(portal.db, portal.a, "priya", delete=True)
    assert _report(portal.db, portal.a).unavailable == extra_data.OFF
    extra_data_delete.forget(portal.db, portal.a)
    assert not portal.db.execute("SELECT 1 FROM objects WHERE kind = ?", (alert_items.KIND,)).fetchone()
    told(True)
    assert _report(portal.db, portal.a).unavailable == extra_data.NEXT
    alert("two", 10 * MINUTE)
    portal.day(16 * MINUTE)
    assert portal.ids("security_alerts", "security_alert") == ["one", "two"]
    assert not _kept(portal.db, portal.a) and _report(portal.db, portal.a).unavailable == extra_data.NEXT


# -- The reports ---------------------------------------------------------------------------------


def test_the_same_thing_behind_several_alerts_is_one_line(db, two_tenants, told):
    seed_tenant(db, two_tenants[0])
    rows = _rows(_report(db, two_tenants[0]))
    assert set(rows) == {LOGIN, FILES, sec.ATTACKERS_ADDRESS, sec.HASH, "Mail Backup Pro"}
    link = rows[LOGIN]
    assert (link["Alerts"], link["Open alerts"], link["Accounts"]) == (2, 1, 2)
    assert (link["Highest severity"], link["What was done"]) == ("High", "Blocked")
    assert rows["Mail Backup Pro"]["App ID"] == "5f3c1a52-0b1d"
    assert rows[sec.ATTACKERS_ADDRESS]["Microsoft says"] == "Used by an attacker"
    assert rows[FILES]["What was done"] == "Waiting for you"
    assert (rows[sec.HASH]["What was done"], rows[sec.HASH]["Devices"]) == ("Still there", 1)


def test_rows_kept_ready_are_never_shown_once_it_is_switched_off(db, two_tenants, told):
    """Not even when a page has no time to build them again."""
    seed_tenant(db, two_tenants[0])
    tenant, now = store.get_tenant(db, two_tenants[0]), datetime.now(UTC)
    snap = TenantSnapshot(db, tenant)
    kept_rows.refresh(db, tenant, "alert-items", snap, lambda: _report(db, two_tenants[0]))
    assert kept_rows.Kept(db, "alert-items", [tenant], now, wait=0).report(tenant, None, lambda: None).sections
    extra_data.stop(db, two_tenants[0], "priya", delete=True)
    assert kept_rows.Kept(db, "alert-items", [tenant], now, wait=0).report(tenant, None, lambda: None) is None


def test_every_state_and_verdict_has_words():
    assert alert_items.done("unknownFutureValue") == alert_items.done(None) == alert_items.NOT_GIVEN
    assert {alert_items.done(s) for s in alert_items.DONE} <= set(alert_items._ORDER)
    assert alert_items.verdict(["unknown", "suspicious"]) == "Suspicious"
    assert alert_items.verdict(["suspicious", None, "malicious"]) == "Malicious"


def test_only_staff_can_open_them():
    source = registry.SOURCES["alert-items"]
    assert source.staff_only and source.needs == ("reports.tenant",)
