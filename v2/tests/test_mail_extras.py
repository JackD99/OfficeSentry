"""The email lists kept only for a client who has been told (``collectors/mail_extras.py``): what's asked, what's kept
and never kept, and what the reports on them say. Exchange is simulated at the HTTP level."""

from datetime import UTC, datetime

import pytest

from officesentry import extra_data, extra_data_delete, report_access, retention, store
from officesentry.collectors import mail_extras as me
from officesentry.exchange import ExchangeClient
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import as_report, judge
from officesentry.reports.specific.mail_extras_tables import OWN_ONLY, SWITCHED_OFF
from officesentry.snapshot import TenantSnapshot
from tests import emailthreatsdata as etd
from tests import extradata
from tests import mailprotectiondata as mpd
from tests.test_exchange_reports import _collect
from tests.test_mail_reading import FAILED, REFUSED, answers, everything_stored
from tests.test_specific_mail import NOW

NOTE = "Harassed Ann after the hearing"  # beside a block list entry: never stored
OUTSIDER = "chair@bank.example"
PHONE = "+44 7700 900456"
LISTS = etd.lists(
    Sender=[
        etd.entry("prizes.example", "Block", Notes=NOTE, ModifiedBy="bob@x.com", expires=20),
        etd.entry("old.example", "Block", expires=-3),
        etd.entry("partner.example"),
    ],
    Url=[etd.entry("bad.example/login", "Block", ModifiedBy="")],
    IP=[etd.entry("2001:db8::1", "Block")],
)
PHISH = [
    p
    | {
        "TargetedUsersToProtect": ["Ann Smith;Ann@X.com", f"The Chair;{OUTSIDER}", "Gone Person;gone@x.com"],
        "EnableTargetedUserProtection": True,
    }
    for p in mpd.EXCHANGE["Get-AntiPhishPolicy"]
]
SPOOFS = [
    {"SpoofedUser": "ann@x.com", "SendingInfrastructure": "mailings.example", "MessageCount": 14,
     "LastSeen": "2026-10-01T00:00:00", "SpoofType": "Internal", "Action": "Allow"},
    {"SpoofedUser": "courier.example", "SendingInfrastructure": "198.51.100.0/24", "MessageCount": 90,
     "LastSeen": "2026-10-02T00:00:00", "SpoofType": "External", "Action": "Blocked"},
]  # fmt: skip
PEOPLE = [
    {"UserPrincipalName": "ann@x.com", "ExternalDirectoryObjectId": "u1", "MobilePhone": PHONE, "Notes": NOTE},
    {"UserPrincipalName": "chair_bank.example#EXT#@x.com", "ExternalDirectoryObjectId": "u9", "MobilePhone": PHONE},
]
KINDS = {*me.ITEMS, me.STATUS}
COMMANDS = {"Get-TenantAllowBlockListItems", "Get-AntiPhishPolicy", "Get-SpoofIntelligenceInsight", "Get-User"}


def exchange(**changed) -> dict:
    return answers(
        **{
            "Get_TenantAllowBlockListItems": LISTS,
            "Get_AntiPhishPolicy": PHISH,
            "Get_SpoofIntelligenceInsight": SPOOFS,
            "Get_User": PEOPLE,
        }
        | changed
    )


@pytest.fixture
def alpha(two_tenants, db):
    for key in ("mailboxes", "mail_protection", "users", "user_details", "admin_roles"):  # what the reports join
        _collect(db, two_tenants[0], key, exchange=exchange())
    tell(db, two_tenants[0])
    return two_tenants[0]


def tell(db, tenant_id) -> None:
    extradata.told(db, tenant_id)


@pytest.fixture
def commands(monkeypatch) -> list[str]:
    """Every command Exchange is asked for, as it's asked."""
    asked, invoke = [], ExchangeClient.invoke

    def note(self, cmdlet, *args, **kwargs):
        asked.append(cmdlet)
        return invoke(self, cmdlet, *args, **kwargs)

    monkeypatch.setattr(ExchangeClient, "invoke", note)
    return asked


def report(db, tenant_id, key):
    tenant = store.get_tenant(db, tenant_id)
    snap = TenantSnapshot(db, tenant)
    return data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=snap, opens=data_reports.everything)


def table(db, tenant_id, key) -> list[list[str]]:
    built = report(db, tenant_id, key)
    assert not built.unavailable, built.unavailable
    found = judge(built, ENTRIES[key])
    return [[", ".join(c) if isinstance(c, list) else str(c) for c in found.section.rows[r]] for r in found.rows]


def collect(db, tenant_id, **changed) -> str:
    return _collect(db, tenant_id, me.KEY, exchange=exchange(**changed))[1]


def stored(db, tenant_id, kind) -> list[dict]:
    return TenantSnapshot(db, store.get_tenant(db, tenant_id)).objects(me.KEY, kind) or []


def test_the_reports_say_why_there_is_nothing(db, two_tenants):
    alpha = two_tenants[0]
    extra_data.stop(db, alpha, "priya")
    assert report(db, alpha, "mail-block-list").unavailable == extra_data.OFF
    collect(db, alpha)
    assert report(db, alpha, "mail-block-list").unavailable == extra_data.OFF
    db.execute("UPDATE runs SET started_at = '2026-01-01T00:00:00Z' WHERE collector = ?", (me.KEY,))
    tell(db, alpha)
    assert report(db, alpha, "mail-block-list").unavailable == extra_data.NEXT


def left(db) -> set[str]:
    return {r["kind"] for r in db.execute("SELECT DISTINCT kind FROM objects") if r["kind"] in KINDS}


def test_nothing_is_asked_or_kept_for_a_client_who_is_switched_off(db, two_tenants, commands):
    alpha = two_tenants[0]
    extra_data.stop(db, alpha, "priya")
    assert collect(db, alpha) == "succeeded"
    assert commands == [] and left(db) == set()
    assert [r["state"] for r in stored(db, alpha, me.OFF)] == [
        "off"
    ]  # or the run would count as one to compare with for good
    for entry in (e for e in ENTRIES.values() if e.source and me.KEY in e.source.collectors):
        assert report(db, alpha, entry.key).unavailable, entry.key


def test_switching_one_client_off_changes_nothing_for_another(db, alpha, two_tenants, commands):
    bravo = two_tenants[1]
    extra_data.stop(db, bravo, "priya")
    assert collect(db, bravo) == "succeeded" and commands == []
    assert collect(db, alpha) == "succeeded" and set(commands) == COMMANDS
    assert report(db, bravo, "mail-block-list").unavailable and not report(db, alpha, "mail-block-list").unavailable


def test_once_unticked_the_next_night_leaves_nothing_behind(db, alpha, commands):
    collect(db, alpha)
    assert left(db) == KINDS
    extra_data.stop(db, alpha, "priya")
    commands.clear()
    assert collect(db, alpha) == "succeeded" and commands == []
    retention.prune_superseded(db)
    assert left(db) == set()
    stored_text = everything_stored(db)
    assert "prizes.example" not in stored_text and "mailings.example" not in stored_text


def test_switching_off_can_delete_it_at_once(db, alpha):
    collect(db, alpha)
    extra_data.stop(db, alpha, "priya", delete=True)
    assert report(db, alpha, "mail-block-list").unavailable == extra_data.OFF
    extra_data_delete.forget(db, alpha)
    assert left(db) == set()
    assert "prizes.example" not in everything_stored(db)


def test_what_is_kept_and_what_never_is(db, alpha):
    collect(db, alpha)
    assert [(r["kind"], r["value"]) for r in stored(db, alpha, me.BLOCKED)] == [
        ("sender", "prizes.example"),
        ("sender", "old.example"),
        ("url", "bad.example/login"),
        ("ip", "2001:db8::1"),
    ]
    assert {(r["address"], r["name"]) for r in stored(db, alpha, me.PROTECTED)} == {
        ("ann@x.com", "Ann Smith"),
        ("gone@x.com", "Gone Person"),
    }
    assert [(r["id"], r["address"]) for r in stored(db, alpha, me.PRIORITY)] == [("u1", "ann@x.com")]
    assert stored(db, alpha, me.STATUS)[0]["outside"] == {me.PROTECTED: 1, me.PRIORITY: 1}
    kept = everything_stored(db)
    assert "prizes.example" in kept  # the search does see inside what's stored
    for never in (NOTE, OUTSIDER, "The Chair", "chair_bank", PHONE):
        assert never not in kept, never


def test_the_block_list_says_who_and_until_when(db, alpha):
    collect(db, alpha)
    rows = table(db, alpha, "mail-block-list")
    assert [r[:3] for r in rows] == [
        ["prizes.example", "Sender", "bob@x.com"],  # the one that has ended isn't blocked any more
        ["bad.example/login", "Link", "Not known"],
        ["2001:db8::1", "Server", "admin@x.com"],
    ]
    assert rows[0][3][:2] == "20" and rows[1][3] == "Never"


def test_people_protected_by_name(db, alpha):
    collect(db, alpha)
    built = report(db, alpha, "mail-impersonation-people")
    assert {(str(r[0]), r[1], r[2], r[4]) for r in built.sections[0].rows} == {
        ("ann@x.com", "Ann Smith", "Active", "Yes"),
        ("gone@x.com", "Gone Person", "Not found in the directory", "Yes"),
    }
    page = as_report(built, entry := ENTRIES["mail-impersonation-people"], judge(built, entry))
    assert page.sections[0].intro == OWN_ONLY


def test_protection_that_is_off_or_not_read_is_not_called_working(db, alpha):
    collect(db, alpha)
    off = [p | {"EnableTargetedUserProtection": False} for p in PHISH]
    _collect(db, alpha, "mail_protection", exchange=exchange(Get_AntiPhishPolicy=off))
    assert {(r[4], r[5]) for r in table(db, alpha, "mail-impersonation-people")} == {("No", SWITCHED_OFF)}
    assert [r[4] for r in table(db, alpha, "mail-priority-accounts")] == ["No"]
    _collect(db, alpha, "mail_protection", exchange=exchange(Get_AntiPhishPolicy=FAILED))
    assert {r[4] for r in table(db, alpha, "mail-impersonation-people")} == {"Not known"}


def test_faked_senders_are_told_apart_by_whose_address_they_use(db, alpha):
    collect(db, alpha)
    assert table(db, alpha, "mail-spoofing-senders-own") == [
        ["ann@x.com", "The client's own", "mailings.example", "14", "Yes", "2026-10-01"]
    ]
    assert table(db, alpha, "mail-spoofing-senders-others") == [
        ["courier.example", "Somebody else's", "198.51.100.0/24", "90", "No", "2026-10-02"]
    ]


def test_priority_accounts_say_who_is_not_protected_by_name(db, alpha):
    bob = {"UserPrincipalName": "bob@x.com", "ExternalDirectoryObjectId": "u2"}
    collect(db, alpha, Get_User=[*PEOPLE, bob])
    assert [(r[0], r[4]) for r in table(db, alpha, "mail-priority-accounts")] == [
        ("ann@x.com", "Yes"),
        ("bob@x.com", "No"),
    ]
    collect(db, alpha, Get_AntiPhishPolicy=FAILED)
    assert [r[4] for r in table(db, alpha, "mail-priority-accounts")] == ["Not known"]


LISTED = [
    ("mail-block-list", "Get_TenantAllowBlockListItems"),
    ("mail-impersonation-people", "Get_AntiPhishPolicy"),
    ("mail-spoofing-senders-own", "Get_SpoofIntelligenceInsight"),
    ("mail-priority-accounts", "Get_User"),
]


@pytest.mark.parametrize("answer", [FAILED, REFUSED])
@pytest.mark.parametrize(("key", "command"), LISTED)
def test_a_list_exchange_did_not_give_is_never_an_empty_one(db, alpha, key, command, answer):
    assert collect(db, alpha, **{command: answer}) == ("partial" if answer is FAILED else "succeeded")
    found = judge(report(db, alpha, key), ENTRIES[key])
    assert not found.rows and not found.known
    others = [k for k, c in LISTED if c != command]
    assert all(judge(report(db, alpha, k), ENTRIES[k]).rows for k in others)


@pytest.mark.parametrize(("key", "command"), LISTED)
def test_an_empty_list_is_said_to_be_empty(db, alpha, key, command):
    collect(db, alpha, **{command: []})
    found = judge(report(db, alpha, key), ENTRIES[key])
    assert not found.rows and found.known


def test_one_kind_of_block_that_failed_is_named(db, alpha):
    collect(db, alpha, Get_TenantAllowBlockListItems=lambda p: FAILED if p["ListType"] == "Url" else LISTS(p))
    assert len(table(db, alpha, "mail-block-list")) == 2
    assert report(db, alpha, "mail-block-list").notes == ["Blocked links couldn't be read, so there may be more."]


def test_an_app_exchange_refuses_everything_is_told_why(db, alpha):
    assert collect(db, alpha, **{command: REFUSED for _, command in LISTED}) == "failed"


def test_nobody_is_named_while_the_clients_domains_are_not_known(db, two_tenants, commands):
    tell(db, two_tenants[0])
    assert collect(db, two_tenants[0]) == "partial"
    assert set(commands) == {"Get-TenantAllowBlockListItems", "Get-SpoofIntelligenceInsight"}
    assert "ann@x.com" not in {r.get("address") for r in stored(db, two_tenants[0], me.PROTECTED)}
    found = judge(report(db, two_tenants[0], "mail-priority-accounts"), ENTRIES["mail-priority-accounts"])
    assert not found.rows and not found.known


def test_an_older_reading_is_not_shown_as_an_empty_list(db, alpha):
    collect(db, alpha)
    db.execute("UPDATE runs SET finished_at = '2026-12-01T00:00:00Z' WHERE collector = ?", (me.KEY,))
    collect(db, alpha)
    retention.prune_superseded(db)
    tenant = store.get_tenant(db, alpha)
    then = TenantSnapshot(db, tenant, as_of=datetime(2026, 12, 2, tzinfo=UTC))
    for key, _ in LISTED:
        built = data_reports.build(db, tenant, ENTRIES[key].report, NOW, snap=then, opens=data_reports.everything)
        assert not judge(built, ENTRIES[key]).known, key


def test_they_are_for_staff_and_never_emailed():
    held = [e for e in ENTRIES.values() if e.source and me.KEY in e.source.collectors]
    assert len(held) == 5 and all(e.staff_only and not e.sent for e in held)


def test_none_of_the_lists_is_kept_in_the_daily_history():
    assert KINDS <= retention.LATEST_ONLY and KINDS <= report_access.ONLY_IN_REPORTS


def test_people_from_outside_are_counted_where_there_is_nobody_else(db, alpha):
    collect(db, alpha, Get_User=PEOPLE[1:])
    section = report(db, alpha, "mail-priority-accounts").sections[0]
    assert not section.rows and section.empty.endswith("1 person from outside is listed.")
