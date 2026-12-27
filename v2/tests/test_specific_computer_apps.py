"""The report library's reports on the apps on company computers and the work apps on phones: each finds its rows and no
others, none says who has an app, only our own team opens them, and what wasn't read is never given as none."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import computer_apps as ca
from officesentry import extra_data, extra_data_delete, store
from officesentry import phone_work_apps as pw
from officesentry.reports import data_reports
from officesentry.reports.registry import source_of
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.computer_apps_tables import edition
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests import devicedata
from tests.computerappsdata import COMPUTERS, GB, computer, found, used
from tests.devicedata import days_ago
from tests.extradata import told
from tests.seed import seed_tenant
from tests.specificdata import some, tell

COMPUTER, PHONE, MAIL = "computer-apps", "phone-work-apps", "phone-work-mail"


def _app(name: str, publisher: str) -> dict:
    """One more app, on LAPTOP-BOB alone."""
    return {
        "device_app_name": {"900": {"like": None, "name": name, "version": "1.0", "publisher": publisher}},
        "device_apps": {"md2": {"apps": [900]}, "md1": {"apps": []}},
    }


def _both(name: str, publisher: str = "Contoso") -> dict:
    """An app to find on LAPTOP-BOB, beside another of our list on LAPTOP-ANN."""
    changes = _app(name, publisher)
    changes["device_app_name"]["901"] = {"like": None, "name": "Google Chrome", "version": "143.0"}
    changes["device_app_name"]["902"] = {"like": None, "name": "AnyDesk", "version": "9.0"}
    changes["device_apps"]["md1"]["apps"] = [902 if name == "Google Chrome" else 901]
    return changes


def _with(kind: str) -> str:
    return f"computers-with-{kind}"


# What's said instead, and the rows the report then has.
CASES = {
    _with("remote"): (_both("TeamViewer"), ["LAPTOP-BOB"]),
    _with("hacking"): (_both("Nmap 7.98"), ["LAPTOP-BOB"]),
    _with("torrents"): (_both("qBittorrent"), ["LAPTOP-BOB"]),
    _with("ai"): (_both("ChatGPT", "OpenAI"), ["LAPTOP-BOB"]),
    _with("games"): (_both("Steam"), ["LAPTOP-BOB"]),
    _with("vpn"): (_both("NordVPN"), ["LAPTOP-BOB"]),
    _with("storage"): (_both("Dropbox"), ["LAPTOP-BOB"]),
    _with("passwords"): (_both("Bitwarden"), ["LAPTOP-BOB"]),
    _with("antivirus"): (_both("Avast Free Antivirus"), ["LAPTOP-BOB"]),
    _with("runtimes"): (_both("Java 8 Update 401"), ["LAPTOP-BOB"]),
    _with("browsers"): (_both("Google Chrome"), ["LAPTOP-BOB"]),
    _with("chat"): (_both("Slack"), ["LAPTOP-BOB"]),
    "computer-app-versions-behind": ({}, ["Google Chrome"]),
    "computer-memory-low": ({}, ["LAPTOP-BOB"]),
    "computer-windows-home": ({}, ["LAPTOP-BOB"]),
    "phone-work-apps-left": ({}, ["bob@x.com"]),
    "phone-work-apps-quiet": ({}, ["bob@x.com"]),
    "phone-work-apps-unmanaged": ({}, ["bob@x.com"]),
}
# These list everything, or count, or need more computers, and have a test of their own below.
OWN = (
    "computer-apps",
    "computer-apps-rare",
    "computer-app-versions",
    "computer-app-lists",
    "computer-app-lists-most",
    "computers-usual-apps",
    "computers-missing-apps",
    "computer-memory",
    "phone-work-apps",
    "phone-work-apps-jailbroken",
    "phone-work-app-people",
    "phone-work-app-people-many",
    "phone-work-mail",
    "phone-work-mail-unprotected",
)


@pytest.fixture
def client(db, two_tenants):
    """Seeds a client who has been told, and gives a way to open a report on it."""
    alpha = two_tenants[0]

    def begin(yes=True, **kw):
        told(db, alpha, yes)
        seed_tenant(db, alpha, **kw)
        return store.get_tenant(db, alpha)

    begin.build = lambda key: data_reports.build(
        db, store.get_tenant(db, alpha), key, datetime.now(UTC), opens=data_reports.everything
    )
    begin.snap = lambda: TenantSnapshot(db, store.get_tenant(db, alpha))
    begin.rows = lambda key: _rows(begin.build(ENTRIES[key].report), key)
    return begin


def _rows(built, key: str) -> list[dict]:
    got = judge(built, ENTRIES[key])
    assert not got.problem, got.problem
    return [{c: str(v) for c, v in zip(got.section.columns, got.section.rows[r], strict=True)} for r in got.rows]


def _table(built, title: str):
    return next(s for s in built.sections if s.title == title)


def test_every_one_of_these_reports_is_held_to_data():
    ours = {e.key for e in ENTRIES.values() if e.report in (COMPUTER, PHONE, MAIL)}
    assert ours == {*CASES, *OWN}


@pytest.mark.parametrize("key", CASES)
def test_a_report_finds_its_rows_and_no_others(db, client, monkeypatch, key):
    tenant = client()
    changes, names = CASES[key]
    tell(monkeypatch, changes)
    assert some(db, tenant, key) == names


# -- Who opens them, and what they leave out -------------------------------------------------------


@pytest.mark.parametrize("key", [COMPUTER, PHONE, MAIL])
def test_only_our_own_team_opens_them_and_nothing_sends_or_keeps_them(key):
    report = source_of(key)
    assert report.staff_only and not report.sent and not report.across and not report.dated and not report.kept
    assert "reports.devices" in report.needs


def test_no_table_with_apps_in_it_says_whose_computer_it_is(client):
    client()
    built = client.build(COMPUTER)
    for table in built.sections:
        said = " ".join(str(v) for row in table.rows for v in row)
        if table.title == "Memory and Windows edition":
            assert "ann@x.com" in said and "Chrome" not in said
        else:
            assert "@x.com" not in said and "User" not in table.columns, table.title
            assert not any(getattr(table, "people", None) or ()), table.title


def test_a_phone_and_a_personal_computer_are_never_named_even_from_an_old_reading(client, monkeypatch):
    client()
    tell(
        monkeypatch,
        {
            "managed_device": {"md2": {"managedDeviceOwnerType": "personal"}},
            "device_apps": {"md3": {"like": "md1"}},
        },
    )
    built = client.build(COMPUTER)
    said = " ".join(str(v) for s in built.sections for row in s.rows for v in row)
    assert "LAPTOP-ANN" in said and "LAPTOP-BOB" not in said and "iPhone" not in said and "AnyDesk" not in said


@pytest.mark.parametrize("key", [COMPUTER, PHONE, MAIL])
def test_nothing_shows_for_a_client_who_hasnt_been_told(client, key):
    client(yes=False)
    built = client.build(key)
    assert built.unavailable and not built.sections


# -- What wasn't read ------------------------------------------------------------------------------


def test_computers_still_to_be_read_make_none_an_unsure_answer(client):
    client(computer_apps_kw={"status": {"md2": 500}})
    built = client.build(COMPUTER)
    assert any("1 of 2 company computers" in n for n in built.notes)
    got = judge(built, ENTRIES["computers-with-remote"])  # AnyDesk is on the one that wasn't read
    assert not got.rows and (got.partly or got.unsure or got.problem)
    unread = _rows(built, "computer-app-lists")
    assert [r["Apps"] for r in unread] == ["3", "Not read yet"]
    assert "LAPTOP-BOB" not in [r["Computer"] for r in _rows(built, "computer-memory-low")]


@pytest.mark.parametrize("status", [{"*": 403}, {"*": 500}])
def test_a_night_that_reads_none_gives_a_reason_and_no_tables(client, status):
    client(computer_apps_kw={"status": status})
    assert client.build(COMPUTER).unavailable


@pytest.mark.parametrize("key", [PHONE, MAIL])
def test_phones_that_couldnt_be_read_give_a_reason_and_no_tables(client, key):
    client(computer_apps_kw={"status": {"phones": 500}})
    assert client.build(key).unavailable


# -- Computers -------------------------------------------------------------------------------------


def test_each_app_with_its_computers_and_versions(client):
    client()
    chrome = next(r for r in client.rows("computer-apps") if r["App"] == "Google Chrome")
    assert (chrome["Computers"], chrome["Share"], chrome["Versions"]) == ("2", "100%", "2")
    assert chrome["On"] == "LAPTOP-ANN, LAPTOP-BOB" and chrome["Newest version"] == "143.0.7499.41"
    assert "7-Zip" in [r["App"] for r in client.rows("computer-apps")]
    old = client.rows("computer-app-versions-behind")
    assert [(r["Version"], r["Newest here"], r["On"]) for r in old] == [
        ("139.0.7258.67", "143.0.7499.41", "LAPTOP-BOB")
    ]


def _fleet(monkeypatch, count: int) -> dict:
    """This many company computers, all with two apps in common but the last, and one with an app of its own."""
    ids = [f"pc{n}" for n in range(1, count + 1)]
    like = devicedata.MANAGED_DEVICES[0]
    monkeypatch.setattr(devicedata, "MANAGED_DEVICES", [{**like, "id": i, "deviceName": i.upper()} for i in ids])
    usual = [found("Google Chrome", "143.0"), found("Contoso Agent"), found("Microsoft.WindowsCalculator")]
    on = {i: usual if i != ids[-1] else [] for i in ids} | {"pc1": [*usual, found("Odd")]}
    return {"computer_apps_kw": {"computers": [computer(i, *apps) for i, apps in on.items()]}}


def test_a_computer_missing_what_the_others_have(client, monkeypatch):
    client(**_fleet(monkeypatch, 6))
    assert [(r["Computer"], r["What's missing"]) for r in client.rows("computers-missing-apps")] == [
        ("PC6", "Contoso Agent, Google Chrome")
    ]
    assert [r["Missing"] for r in client.rows("computers-usual-apps")] == ["2", "0", "0", "0", "0", "0"]
    assert "Odd" in [r["App"] for r in client.rows("computer-apps-rare")]
    assert "Contoso Agent" not in [r["App"] for r in client.rows("computer-apps-rare")]


def test_too_few_computers_to_say_whats_usual(client, monkeypatch):
    client(**_fleet(monkeypatch, 4))
    assert "Not known" in judge(client.build(COMPUTER), ENTRIES["computers-missing-apps"]).problem


def test_the_computers_with_the_most_apps_first(client):
    client(computer_apps_kw={"computers": [COMPUTERS[1], computer("md1", *(found(f"App {n}") for n in "abcd"))]})
    assert [(r["Computer"], r["Apps"]) for r in client.rows("computer-app-lists-most")] == [
        ("LAPTOP-ANN", "4"),
        ("LAPTOP-BOB", "2"),
    ]


@pytest.mark.parametrize(
    "row, windows, said",
    [
        ({"sku": 101}, True, "Home"),
        ({"sku": 48}, True, "Pro"),
        ({"sku": 4}, True, "Enterprise"),
        ({"edition": "Windows 11 Home"}, True, "Home"),
        ({"sku": 0, "edition": "Professional"}, True, "Professional"),
        ({}, True, "Not known"),
        ({"sku": 48}, False, ""),
    ],
)
def test_the_edition_of_windows(row, windows, said):
    assert edition(row, windows) == said


def test_memory_is_smallest_first_and_unknown_is_never_low(client):
    client(computer_apps_kw={"computers": [computer("md1", memory=0), computer("md2", memory=4 * GB)]})
    assert [r["Memory (GB)"] for r in client.rows("computer-memory")][0] == "4"
    assert [r["Computer"] for r in client.rows("computer-memory-low")] == ["LAPTOP-BOB"]


# -- Phones ----------------------------------------------------------------------------------------

OUTLOOK, ANDROID_OUTLOOK = "com.microsoft.Office.Outlook", "com.microsoft.office.outlook"


def _phones(*rows) -> dict:
    return {"computer_apps_kw": {"phones": list(rows)}}


def test_a_work_app_on_a_phone_never_with_the_phones_name(client):
    client()
    rows = client.rows("phone-work-apps")
    first = next(r for r in rows if r["App"] == "Teams")
    assert (first["Person"], first["Phone"], first["System"]) == ("ann@x.com", "iPhone", "iOS 26.1")
    assert (first["In Intune"], first["Account"]) == ("Yes, their own", "Can sign in")
    assert len(rows) == 3 and "own iPhone" not in str(rows)


def test_a_jailbroken_phone(client):
    client(**_phones(used("a", "u1", OUTLOOK, "t1"), used("b", "u2", OUTLOOK, "t2", flagged=True)))
    assert [r["Person"] for r in client.rows("phone-work-apps-jailbroken")] == ["bob@x.com"]


def test_somebody_with_two_phones(client):
    client(
        **_phones(
            used("a", "u1", OUTLOOK, "t1"),
            used("b", "u1", "com.microsoft.skype.teams", "t1"),
            used("c", "u1", ANDROID_OUTLOOK, "t2", system="android"),
            used("d", "u2", OUTLOOK, "t3"),
        )
    )
    assert [(r["Person"], r["Phones"]) for r in client.rows("phone-work-app-people-many")] == [("ann@x.com", "2")]
    assert len(client.rows("phone-work-app-people")) == 2


def _in_use(client) -> dict:
    """Every phone that reads mail, in use yesterday and not marked as managed. Ann has an iPhone with Outlook and an
    Android with its own mail app."""
    phones = client.snap().objects("mobile_devices", "mobile_device")
    return {p["_id"]: {"LastSuccessSync": days_ago(1), "IsManaged": False} for p in phones}


def test_work_mail_is_protected_only_in_outlook_under_a_policy(client, monkeypatch):
    client(**_phones(used("a", "u1", OUTLOOK, "t1")))
    tell(monkeypatch, {"mobile_device": _in_use(client), "managed_device": {"md3": {"operatingSystem": "Windows"}}})
    rows = {(r["Person"], r["Mail app"]): r["Outlook protected"] for r in client.rows("phone-work-mail")}
    assert rows["ann@x.com", "Outlook app"] == "Yes"
    assert {v for k, v in rows.items() if k != ("ann@x.com", "Outlook app")} == {"No"} and len(rows) > 2
    bare = {(r["Person"], r["Mail app"]) for r in client.rows("phone-work-mail-unprotected")}
    assert bare == {*rows} - {("ann@x.com", "Outlook app")}


def test_mail_on_a_phone_of_theirs_thats_in_intune_isnt_called_unprotected(client, monkeypatch):
    client(**_phones())
    tell(monkeypatch, {"mobile_device": _in_use(client)})  # and Ann's iPhone is one Intune manages
    ann = [r for r in client.rows("phone-work-mail") if r["Person"] == "ann@x.com"]
    assert {r["Phones run"]: r["In Intune"] for r in ann} == {"iPhone or iPad": "Yes", "Android": "No"}
    bare = {(r["Person"], r["Phones run"]) for r in client.rows("phone-work-mail-unprotected")}
    assert ("ann@x.com", "iPhone or iPad") not in bare and ("ann@x.com", "Android") in bare


def test_what_an_app_is_called_is_never_empty():
    assert ca.plain_name("1.2.3") == "1.2.3"


def test_switching_off_with_delete_leaves_none_of_it(db, client):
    tenant = client()
    kinds = [k for i in extra_data.ITEMS if i.key in (ca.EXTRA, pw.EXTRA) for k in i.kinds]
    runs = [r["id"] for r in db.execute("SELECT id FROM runs WHERE tenant_id = ?", (tenant["id"],))]
    assert all(any(store.run_objects(db, r, k) for r in runs) for k in kinds)
    extra_data.stop(db, tenant["id"], "priya", delete=True)
    assert all(client.build(key).unavailable for key in (COMPUTER, PHONE, MAIL))
    extra_data_delete.forget(db, tenant["id"])
    assert not any(store.run_objects(db, r, k) for r in runs for k in kinds)
    left = " ".join(str(store.run_objects(db, r, k)) for r in runs for k in (ca.STATUS, pw.STATUS))
    assert "AnyDesk" not in left and "LAPTOP" not in left and "ann@" not in left
