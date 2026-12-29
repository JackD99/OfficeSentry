"""Teams phone numbers (2.10): the collector, its report and how a number is hidden, with the states a client without
the permission or without Teams Phone is in. Graph is simulated at the HTTP level (``tests.seed``, ``tests.phonedata``).
"""

import copy
import io
import json
import re
import zipfile
from datetime import UTC, datetime

import pytest
import responses

from officesentry import client_settings, clouds, phone_numbers, store
from officesentry.graph import GraphClient
from officesentry.reports import data_reports, month_changes
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import phonedata as pnd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS

UNUSED, NO_NUMBER, EVERY = "Numbers nobody uses", "Calling Plans without a number", "Phone numbers"
FORBIDDEN = (403, {"error": {"code": "Forbidden", "message": "no"}})
NOT_FOUND = (404, {"error": {"code": "NotFound", "message": "no"}})
ERROR = (500, {"error": {"code": "InternalServerError", "message": "x"}})


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "phone-numbers", datetime.now(UTC))


def _table(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _tiles(report) -> dict:
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'phone_numbers' ORDER BY id DESC LIMIT 1", (tenant_id,)
    ).fetchone()


def _people(*holders):
    """``USERS`` with a Calling Plan for each of ``holders``, by ID."""
    users = copy.deepcopy(USERS)
    for u in users:
        if u["id"] in holders:
            u["assignedLicenses"].append({"skuId": "sku-plan"})
    return users


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        ("+441632960123", "+44 ••• 123"),
        ("+12025550147", "+1 ••• 147"),
        ("+35312020555", "+353 ••• 555"),
        ("+74951234567", "+7 ••• 567"),
        ("+442079460000;ext=12345678", "+44 ••• 000 ext. ••• 678"),
        ("+442079460000;ext=1234", "+44 ••• 000 ext. •••"),
        ("01632 960123", "••• 123"),
        ("+4412345", "+44 •••"),  # too short to show any of it
        ("999", "•••"),
        ("", "Not known"),
        (None, "Not known"),
        (42, "Not known"),
    ],
)
def test_masking(number, expected):
    assert phone_numbers.masked(number) == expected


def test_report(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, skus=[*SKUS, pnd.CALLING_PLAN], users=_people("u1", "u2", "u3"))
    assert _run(db, alpha)["status"] == "succeeded"
    asked = {r[0] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (_run(db, alpha)["id"],))}
    assert asked == {"v1.0 /admin/teams/telephoneNumberManagement/numberAssignments"}

    report = _report(db, alpha)
    assert report.unavailable is None and not report.notice
    assert [s.title for s in report.sections] == [UNUSED, NO_NUMBER, EVERY]
    # Bob is blocked, so his number counts; the auto attendant's account is blocked too, as they all are, and doesn't.
    assert {(r["Number"], r["Why"], r["Was used by"]) for r in _table(report, UNUSED)} == {
        ("+44 ••• 200", "Not assigned to anyone", ""),
        ("+44 ••• 456", "Its user's account is blocked", "bob@x.com"),
        ("+44 ••• 789", "Its user's account no longer exists", ""),
    }
    assert [(r["Person"], r["Licence"], str(r["Cost / month"])) for r in _table(report, NO_NUMBER)] == [
        ("g#EXT#@x.com", "Domestic Calling Plan", "Not priced")
    ]
    every = _table(report, EVERY)
    assert len(every) == len(pnd.NUMBERS)
    assert (every[0]["Number"], every[0]["State"]) == ("+44 ••• 400", "Assigning it failed")  # what needs a look first
    desk = next(r for r in every if r["Number"] == "+44 ••• 300")
    assert (desk["Used for"], desk["Used by"], desk["Provided by"], desk["Place"]) == (
        "Auto attendant or call queue",
        "Bob",
        "Direct Routing",
        "GB",
    )
    assert next(r for r in every if r["Number"] == "+353 ••• 555")["Used for"] == "Not known"
    assert _tiles(report) == {
        "Phone numbers": 8,
        "Unused phone numbers": 3,
        "Calling Plans without a number": 1,
        "Assigning failed": 1,
    }
    assert report.notes == ["Microsoft didn't say what 1 number is used for, so it isn't counted as unused."]


def test_a_plan_without_a_number_is_priced(db, two_tenants):
    alpha, _ = two_tenants
    db.execute(
        "INSERT INTO sku_prices (sku_part_number, monthly_price, updated_at) VALUES ('MCOPSTN1', 9, '2026-12-01')"
    )
    kw = {"numbers": [pnd.number("n", "+441632960200")]}
    seed_tenant(db, alpha, skus=[*SKUS, pnd.CALLING_PLAN], users=_people("u1", "u2"), phones_kw=kw)
    tile = next(t for t in _report(db, alpha).tiles if t.label == "Calling Plans without a number")
    assert (tile.value, tile.foot) == (2, "£18.00 a month")


@pytest.mark.parametrize(
    ("part", "plans", "expected"),
    [
        ("MCOPSTN2", [], True),
        ("BUNDLE", ["MCOEV", "MCOPSTN5"], True),
        ("MCOPSTNC", ["MCOPSTNC"], False),  # Communications Credits
        ("MCOPSTNPP", ["MCOPSTNPP"], False),
        ("MCOEV", ["MCOEV"], False),
        (None, None, False),
    ],
)
def test_which_licences_have_a_calling_plan(part, plans, expected):
    sku = {"skuPartNumber": part, "servicePlans": plans and [{"servicePlanName": p} for p in plans]}
    assert phone_numbers.calling_plan(sku) is expected


def _exports(client, tenant_id) -> dict[str, str]:
    """Every way the report leaves Office Sentry, as text."""
    out = {}
    for name, url in {
        "page": f"/tenants/{tenant_id}/data/phone-numbers",
        "csv": f"/tenants/{tenant_id}/data/phone-numbers.csv?section=3",
        "xlsx": f"/tenants/{tenant_id}/data/phone-numbers.xlsx",
        "all clients": "/across/phone-numbers",
        "every row": "/across/phone-numbers/rows/phone-numbers",
    }.items():
        r = client.get(url)
        assert r.status_code == 200, name
        if name == "xlsx":
            book = zipfile.ZipFile(io.BytesIO(r.data))
            out[name] = " ".join(book.read(n).decode() for n in book.namelist() if n.endswith(".xml"))
        else:
            out[name] = r.get_data(as_text=True)
    return out


def test_a_full_number_shows_nowhere_until_an_administrator_says_so(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for name, text in _exports(client, alpha).items():
        digits = re.sub(r"[ ()-]", "", text)
        assert not [n for n in pnd.FULL if n[1:] in digits], name
    assert "+44 ••• 123" in _exports(client, alpha)["page"]

    phone_numbers.save_full(db, True)
    db.commit()
    texts = _exports(client, alpha)  # stored rows are built again, too
    assert "+441632960123" in texts["page"] and "+441632960123" in texts["csv"]
    phone_numbers.save_full(db, False)
    db.commit()
    assert "+441632960123" not in _exports(client, alpha)["page"]


def test_every_page_is_read_by_skip_or_by_link(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo, phones_kw={"link": True})
    assert _tiles(_report(db, alpha))["Phone numbers"] == _tiles(_report(db, bravo))["Phone numbers"] == 8


def test_none(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, phones_kw={"numbers": []})
    assert _tiles(_report(db, alpha)) == {"Phone numbers": 0, "Unused phone numbers": 0}


def test_waiting_and_not_licensed_are_not_zero(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (phone_numbers.PERMISSION,)})
    assert _run(db, alpha)["status"] == "succeeded"
    assert not db.execute("SELECT 1 FROM run_requests WHERE run_id = ?", (_run(db, alpha)["id"],)).fetchone()
    report = _report(db, alpha)
    assert report.unavailable.startswith("Waiting for Alpha Ltd to approve") and "2.10" in report.unavailable
    assert not report.tiles and not report.sections
    seed_tenant(db, bravo, phones_kw={"status": NOT_FOUND})
    assert _run(db, bravo)["status"] == "succeeded"
    assert "doesn't have Teams Phone" in _report(db, bravo).unavailable


def test_refused_although_approved(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, phones_kw={"status": FORBIDDEN})
    assert _run(db, alpha)["status"] == "partial"
    assert "although the permission is approved" in _report(db, alpha).unavailable


@pytest.mark.parametrize(
    "answer",
    [ERROR, (200, {"value": ["not a number"]}), (200, {"value": {}}), (200, {"value": [{"city": "Leeds"}]})],
)
def test_a_failed_read_keeps_the_last_good_list(db, two_tenants, answer):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    with responses.RequestsMock() as rsps:
        rsps.get(pnd.URL, status=answer[0], json=answer[1])
        store.enqueue_run(db, alpha, "phone_numbers")
        run = store.claim_next_run(db)
        client = GraphClient(lambda: "t", max_retries=0, sleep=lambda s: None)
        assert execute_run(db, run, lambda t, c: client) == "failed"
    assert _tiles(_report(db, alpha))["Phone numbers"] == 8


def test_a_cut_list_says_at_least(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr("officesentry.collectors.phone_numbers.MAX_PAGES", 2)
    seed_tenant(db, alpha, skus=[*SKUS, pnd.CALLING_PLAN], users=_people("u3"))
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert _tiles(report) == {"Phone numbers": "At least 4", "Unused phone numbers": "At least 3"}
    assert report.notice.startswith("Microsoft's list of numbers was cut short")
    assert [s.title for s in report.sections] == [UNUSED, EVERY]  # nobody is said to have no number
    assert TenantSnapshot(db, store.get_tenant(db, alpha)).metric("phone_numbers.count") is None


def test_not_offered_in_other_clouds(db, two_tenants):
    alpha, _ = two_tenants
    for key in ("gcc_high", "dod", "china"):
        assert clouds.missing(key, "phone_numbers")
    db.execute("UPDATE tenants SET cloud = 'dod' WHERE id = ?", (alpha,))
    assert "US Government DoD" in _report(db, alpha).unavailable


def test_never_collected(db, two_tenants):
    assert "haven't been collected yet" in _report(db, two_tenants[0]).unavailable


def test_without_users_nobody_is_said_to_be_gone(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("DELETE FROM runs WHERE tenant_id = ? AND collector = 'users'", (alpha,))
    report = _report(db, alpha)
    assert _tiles(report) == {"Phone numbers": 8, "Unused phone numbers": 1, "Assigning failed": 1}
    assert report.notes[0].startswith("Who has each number isn't known until Users has been collected")


def test_what_changed_names_the_masked_number(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    old = _report(db, alpha)
    seed_tenant(db, alpha, phones_kw={"numbers": [*pnd.NUMBERS, pnd.number("n-new", "+441632960555")]})
    changes = month_changes.compare_sections(old.sections[-1], _report(db, alpha).sections[-1])
    assert "+44 ••• 555" in json.dumps([str(c) for c in changes.changes], ensure_ascii=False)
    assert "960555" not in str(changes)


def test_no_numbers_and_no_calls_say_so(db, two_tenants):
    """With Teams Phone but no number and no call, nothing is billed by a carrier and nothing is in use."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, phones_kw={"numbers": []}, calls_kw={"calls": [], "direct": []})
    report = _report(db, alpha)
    assert {s.empty for s in report.sections[:1]} == {"No Teams phone numbers."}
    calls = data_reports.build(db, store.get_tenant(db, alpha), "phone-calls")
    said = " ".join(str(v) for s in calls.sections for v in (s.intro, s.empty, *(c for row in s.rows for c in row)))
    assert "carrier" not in said and "phone company" not in said and "Every assigned number" not in said


def test_one_clients_choice_wins_over_the_one_for_all(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    for t in two_tenants:
        seed_tenant(db, t)
    client_settings.save(db, alpha, phone_numbers.FULL_KEY, "1", "admin")
    assert "+441632960123" in _exports(client, alpha)["page"]
    assert "+441632960123" not in _exports(client, bravo)["page"]
    phone_numbers.save_full(db, True)
    client_settings.save(db, alpha, phone_numbers.FULL_KEY, "0", "admin")
    assert "+441632960123" not in _exports(client, alpha)["page"]  # stored rows are built again, too
    assert "+441632960123" in _exports(client, bravo)["page"]
