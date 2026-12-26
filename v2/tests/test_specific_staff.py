"""The library's reports about how people and numbers use the phones, and shared files with telling names
(reports/specific/staff_tables.py): what each finds, what it leaves, and that those about people are for staff alone."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import phone_calls as calls
from officesentry.collectors import REGISTRY
from officesentry.reports import data_reports, registry
from officesentry.reports.specific import ENTRIES, staff_tables
from officesentry.reports.specific.judge import judge
from tests.test_answers_email_files import month  # noqa: F401 (month is a fixture)
from tests.test_specific_files import NUMBER, OUTSIDE, ending, filled, found, shared
from tests.test_specific_files_joined import number

SOURCES = sorted(k for k, s in registry.SOURCES.items() if s.builder.__module__ == staff_tables.__name__)
PRIVATE = sorted(set(SOURCES) - {"telling-names"})


def _made(at, key):
    return data_reports.build(at.db, at.tenant, key, datetime.now(UTC), opens=data_reports.everything)


def _called(made=0, received=0, abroad=0, pounds=0.0, **more) -> dict:
    return {
        "made": made, "received": received, "minutes": float(made + received), "abroad": abroad,
        "cost": {"GBP": pounds},
    } | more  # fmt: skip


@pytest.fixture
def phoned(month):  # noqa: F811
    """Ann rings abroad and Bob, who is blocked now, at home. Carol has a number and has only been rung."""
    now = f"{datetime.now(UTC):%Y-%m}"
    everyone = {"u1": _called(5, 1, 2, 9.0), "u2": _called(3, pounds=1.0), "u9": _called(0, 4), "-": _called(7)}

    def set_calls(**month_says) -> None:
        carriers = [{"name": calls.CALLING_PLAN, **_called(15, 5)}]
        total = _called(15, 5, 2, 10.0, countries=[], carriers=carriers, numbers=True, cut=False)
        month.put("now", "phone_calls", calls.MONTH, lambda _: [{"_id": now, **total, **month_says}])

    held = {
        "001": number("u1"), "002": number("u2"), "003": number("u9"), "004": {}, "005": {},
        "006": {"use": "voiceApplicationAssigned"},
    }  # fmt: skip
    month.put("now", "phone_numbers", "phone_number", lambda _: [filled(NUMBER, n, more) for n, more in held.items()])
    month.put("now", "phone_calls", calls.PERSON, lambda _: [{"_id": f"{now}|{u}", **r} for u, r in everyone.items()])
    rung = {"001": 6, "002": 3, "003": 4, "004": 2}
    month.put(
        "now", "phone_calls", calls.NUMBER, lambda _: [{"_id": f"{now}|{n}", "calls": c} for n, c in rung.items()]
    )
    set_calls()
    month.set_calls = set_calls
    return month


def test_who_calls_and_who_never_does(phoned):
    assert found(phoned, "calls-by-person") == {"ann@x.com", "bob@x.com", "carol@x.com"}  # queues aren't people
    assert found(phoned, "calls-abroad-people") == {"ann@x.com"}
    assert found(phoned, "phone-people-never-call") == {"carol@x.com"}
    assert found(phoned, "calls-most-costly") == {"ann@x.com", "bob@x.com"}
    ann = next(r for r in _made(phoned, "phone-call-people").sections[0].rows if r[0] == "ann@x.com")
    assert [str(c) for c in ann[3:]] == ["1", "5", "1", "6", "2", "£9.00"]


def test_a_carriers_own_bill_is_a_cost_not_known(phoned):
    def unpriced(rows):
        return [r | {"cost": {}} for r in rows]

    phoned.put("now", "phone_calls", calls.PERSON, unpriced)
    phoned.put("now", "phone_calls", calls.MONTH, unpriced)
    report = _made(phoned, "phone-call-people")
    assert {r[0]: r[8] for r in report.sections[0].rows}["ann@x.com"] == "Not known"
    assert not judge(report, ENTRIES["calls-most-costly"]).known


def test_which_numbers_ring(phoned):
    rows = {r[0]: r for r in _made(phoned, "phone-number-calls").sections[0].rows}
    assert not any("+441632960001" in str(r) for r in rows.values()), "numbers are part-hidden"
    assert found(phoned, "phone-numbers-silent", column=2) == {"Nobody", "Auto attendant or call queue"}
    assert found(phoned, "phone-numbers-rung-nobody", column=1) == {"2"}


def test_no_calls_isnt_said_when_some_werent_counted(phoned):
    phoned.set_calls(cut=True)
    rows = {r[0]: r for r in _made(phoned, "phone-call-people").sections[0].rows}
    assert rows["carol@x.com"][4] == "Not known" and rows["ann@x.com"][4] == 5
    assert "Not known" in {r[1] for r in _made(phoned, "phone-number-calls").sections[0].rows}
    phoned.set_calls(numbers=False)  # the calls were counted before the client's list of numbers was read
    assert "Not known" in {r[1] for r in _made(phoned, "phone-number-calls").sections[0].rows}


def test_calls_from_before_the_months_kept_arent_shown(phoned):
    old = calls.month_back(f"{datetime.now(UTC):%Y-%m}", calls.PEOPLE_MONTHS)
    phoned.put("now", "phone_calls", calls.MONTH, lambda rows: [{"_id": old, **_called(9)}, *rows])
    phoned.put("now", "phone_calls", calls.PERSON, lambda rows: [{"_id": f"{old}|u9", **_called(9)}, *rows])
    assert found(phoned, "phone-people-never-call") == {"carol@x.com"}


NAMES = {
    "HR Payroll May.xlsx": "Pay",
    "JohnSmithPassport.pdf": "Identity",
    "sort-code_acme.docx": "Bank details",
    "Signed Contract.pdf": "Contracts",
    "sick notes": "Health",
    "Grievance 2.docx": "Staff matters",
    "Contractors.xlsx": "",
    "Photo.jpg": "",
    "Company passwords and payroll.xlsx": "secret",
    "wifi_pwd.txt": "secret",
    "Vault.KDBX": "secret",
    "server.pfx": "secret",
    "Payroll_Password2025.xlsx": "secret",
    "ADPasswords.xlsx": "secret",
    "Payroll2026.xlsx": "Pay",
    "Quarterly talk.key": "",  # Apple's slides
    "Secret Santa.docx": "",
}


@pytest.mark.parametrize(("name", "kind"), NAMES.items())
def test_what_a_files_name_says_it_may_be(name, kind):
    assert bool(staff_tables.looks_secret(name)) == (kind == "secret")
    if kind != "secret":
        assert staff_tables.telling(name)[0] == kind


def test_a_name_like_a_password_is_only_in_the_list_for_staff(month):  # noqa: F811
    items = [filled(shared(), n, OUTSIDE) for n in NAMES]
    items += [filled(shared(), "Old passport.pdf", ending(None)), filled(shared(), "Inside passwords.txt", {})]
    month.put("now", "shared_files", "shared_item", lambda _: items)
    open_to_all = found(month, "shared-telling-names")
    secret = found(month, "shared-secret-names")
    assert open_to_all == {n for n, kind in NAMES.items() if kind and kind != "secret"} | {"Old passport.pdf"}
    assert secret == {n for n, kind in NAMES.items() if kind == "secret"}
    assert found(month, "shared-telling-anyone") == {"Old passport.pdf"}
    assert found(month, "shared-telling-identity") == {"Old passport.pdf", "JohnSmithPassport.pdf"}
    assert found(month, "shared-telling-pay") == {
        "HR Payroll May.xlsx",
        "Payroll2026.xlsx",
        "sort-code_acme.docx",
    }


def test_the_list_of_password_names_is_cut_and_says_so(month):  # noqa: F811
    def item(n: int, site: int) -> dict:
        where = {"siteUrl": f"https://x.sharepoint.com/sites/s{site}", "site": f"S{site}"}
        return filled(shared(), f"passwords {site}-{n}.txt", {**OUTSIDE, **where})

    month.put("now", "shared_files", "shared_item", lambda _: [item(n, s) for s in range(12) for n in range(12)])
    report = _made(month, "secret-names")
    places = [r[2] for r in report.sections[0].rows]
    assert len(places) == 100 and max(map(places.count, places)) == 10
    assert any("144 files" in n and "lists 100" in n for n in report.notes)


def test_those_about_people_are_marked(month):  # noqa: F811
    for key in PRIVATE:
        s = registry.SOURCES[key]
        assert (s.staff_only, s.sent, s.across, s.dated, s.recorded, s.kept) == (True, False, False, False, True, False)
    assert {"reports.calls"} <= set(registry.SOURCES["phone-call-people"].needs)
    assert {"reports.calls"} <= set(registry.SOURCES["phone-number-calls"].needs)
    assert all(e.staff_only for e in ENTRIES.values() if e.report in PRIVATE)


@pytest.mark.parametrize("key", SOURCES)
def test_what_was_never_read_is_not_taken_for_none(month, key):  # noqa: F811
    for collector in registry.SOURCES[key].collectors:
        month.db.execute("SAVEPOINT before")
        month.db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = ?", (month.tenant["id"], collector))
        report = _made(month, key)
        assert not report.failed, collector
        assert report.unavailable or REGISTRY[collector].title in report.gaps, collector
        month.db.execute("ROLLBACK TO before")
        month.db.execute("RELEASE before")


TESTED = {
    "calls-abroad-people", "calls-most-costly", "phone-people-never-call", "phone-numbers-silent",
    "phone-numbers-rung-nobody",     "shared-telling-anyone", "shared-telling-identity", "shared-telling-pay",
}  # fmt: skip
