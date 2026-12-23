"""Teams phone calls (2.10): what's added up and what's thrown away, who can open it, what an emailed copy leaves out
and when people's totals go. Graph is simulated at the HTTP level (``tests.seed``, ``tests.phonedata``)."""

import io
import json
import zipfile
from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import client_settings, clouds, delivery, permissions, phone_calls, retention, roles, store, support
from officesentry import state_history as history
from officesentry.api import assistants, tokens
from officesentry.collectors import phone_calls as collector
from officesentry.db import utcnow
from officesentry.phone_calls import month_back
from officesentry.reports import data_reports, designs
from officesentry.snapshot import TenantSnapshot
from tests import phonedata as pnd
from tests.conftest import login, make_user
from tests.seed import mock_phone_calls, seed_tenant
from tests.test_api import issue
from tests.test_mcp import legacy
from tests.test_phone_numbers import ERROR, FORBIDDEN, NOT_FOUND
from tests.test_roles import role_user

PEOPLE, SILENT, RUNG = "Who made the calls", "Numbers with no calls", "Unassigned numbers people still ring"
PRIVATE = [PEOPLE, SILENT, RUNG]
OPEN = ["Month by month", "Where calls went", "How calls were carried"]
THIS, LAST = pnd.this_month(), pnd.last_month()


def _report(db, tenant_id, **kw):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "phone-calls", **kw)


def _table(report, title) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _tiles(report) -> dict:
    return {t.label: str(t.value) for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'phone_calls' ORDER BY id DESC LIMIT 1", (tenant_id,)
    ).fetchone()


def _collect(db, tenant_id, **kw) -> str:
    """The phone calls collection again, on its own; ``kw`` as ``mock_phone_calls`` takes."""
    from officesentry.graph import GraphClient
    from officesentry.worker import execute_run

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_phone_calls(rsps, **kw)
        store.enqueue_run(db, tenant_id, "phone_calls")
        run = store.claim_next_run(db)
        client = GraphClient(lambda: "t", max_retries=0, sleep=lambda s: None)
        return execute_run(db, run, lambda t, c: client)


def _stored(db, run_id) -> dict[str, set[str]]:
    """{kind: months} of the call totals a run still holds."""
    out: dict[str, set[str]] = {}
    for o in store.run_objects(db, run_id):
        if o["_kind"] in phone_calls.CALL_KINDS:
            out.setdefault(o["_kind"], set()).add(o["_id"][:7])
    return out


def _everything(db) -> str:
    """Every value in the database, with the compressed data unpacked."""
    text = []
    for (table,) in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'").fetchall():
        for row in db.execute(f'SELECT * FROM "{table}"'):
            for value in tuple(row):
                if isinstance(value, bytes):
                    try:
                        value = b"\n".join(store.pack_lines(value)).decode()
                    except Exception:  # an encrypted secret, say
                        value = ""
                text.append(str(value))
    return "\n".join(text)


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


# -- Adding up ------------------------------------------------------------------------------------------


def test_report(db, alpha):
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable is None and not report.notice
    assert [s.title for s in report.sections] == [OPEN[0], PEOPLE, *OPEN[1:], SILENT, RUNG]
    assert not any(s.compare for s in report.sections)
    assert [s.title for s in report.sections if s.private] == PRIVATE

    months = _table(report, OPEN[0])
    assert [(str(r["Cost"]), r["Calls made"], r["Calls received"]) for r in months] == [
        ("£3.25", 2, 0),
        ("£9.50", 4, 4),
        ("£0.00", 0, 0),  # read, and nobody rang: not the same as not read
    ]
    people = {r["Name"]: r for r in _table(report, PEOPLE)}
    assert list(people) == ["Ann", "Auto attendants, call queues and others", "Bob"]  # the most expensive first
    ann = people["Ann"]
    assert (ann["Person"], ann["Calls made"], ann["Minutes"], ann["Calls abroad"]) == ("ann@x.com", 5, 63, 2)
    assert [str(ann[c]) for c in ("Cost last month", "Cost this month", "Cost in all")] == ["£9.50", "£3.25", "£12.75"]
    assert [(r["Country"], r["Calls"], str(r["Cost"])) for r in _table(report, OPEN[1])] == [
        ("France", 2, "£12.50"),
        ("United Kingdom", 3, "£0.25"),
    ]
    assert {r["Carried by"]: str(r["Cost"]) for r in _table(report, OPEN[2])} == {
        "Calling Plan": "£12.75",
        "Direct Routing": "Billed by your carrier",
        "Operator Connect": "Billed by your carrier",
    }
    assert [r["Number"] for r in _table(report, SILENT)] == ["+44 ••• 789"]
    assert [(r["Number"], r["Calls"]) for r in _table(report, RUNG)] == [("+44 ••• 200", 1)]
    assert _tiles(report) == {
        "Cost last month": "£9.50",
        "Calls made": "6",
        "Calls abroad": "2",
        "Numbers with no calls": "1",
    }


def test_a_repeated_row_and_another_months_count_once(db, two_tenants):
    alpha, _ = two_tenants
    one = pnd.call("c1", f"{LAST}-05", charge=1.0)
    stray = pnd.call("c2", f"{month_back(THIS, 5)}-05", charge=50.0)
    seed_tenant(db, alpha, calls_kw={"calls": [one, one, one, stray], "direct": []})
    assert _tiles(_report(db, alpha))["Cost last month"] == "£1.00"
    assert _tiles(_report(db, alpha))["Calls made"] == "1"
    totals = phone_calls.MonthTotals(LAST, {})
    totals.add_plan_calls([one, stray])
    assert totals.total.made == 1


def test_costs_in_two_currencies_are_not_added_together(db, two_tenants):
    alpha, _ = two_tenants
    calls = [pnd.call("a", f"{LAST}-05", charge=1.0), pnd.call("b", f"{LAST}-06", charge=2.0, currency="USD")]
    seed_tenant(db, alpha, calls_kw={"calls": calls, "direct": []})
    assert _tiles(_report(db, alpha))["Cost last month"] == "£1.00 + $2.00"


def test_what_microsoft_doesnt_know_isnt_shown_as_zero(db, two_tenants):
    """Carriers bill their own calls, and Direct Routing calls come without a country."""
    billed, direct = "Billed by your carrier", [pnd.direct_call("d", f"{LAST}-05", user="u1")]
    alpha, bravo = two_tenants
    operator = [pnd.call("o", f"{LAST}-05", operator="Example Telecom", charge=0.0, **pnd.ABROAD_TO)]
    for tenant, kw in ((alpha, {"calls": [], "direct": direct}), (bravo, {"calls": operator, "direct": []})):
        seed_tenant(db, tenant, calls_kw=kw)

    report = _report(db, alpha)
    assert set(_tiles(report)) == {"Calls made", SILENT}
    assert [(r["Calls made"], r["Calls abroad"], r["Cost"]) for r in _table(report, OPEN[0]) if r["Calls made"]] == [
        (1, "Not known", billed)
    ]
    assert set(_table(report, PEOPLE)[0]) == {"Person", "Name", "Calls made", "Calls received", "Minutes"}
    places = next(s for s in report.sections if s.title == OPEN[1])
    assert places.rows == [] and places.empty == "Microsoft doesn't say where Direct Routing calls went."

    report = _report(db, bravo)
    assert set(_tiles(report)) == {"Calls made", "Calls abroad", SILENT} and _tiles(report)["Calls abroad"] == "1"
    assert "Cost" not in _table(report, OPEN[1])[0] and _table(report, OPEN[2])[0]["Cost"] == billed


def test_calls_inside_the_plans_minutes_cost_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, calls_kw={"calls": [pnd.call("a", f"{LAST}-05")], "direct": pnd.direct_calls()})
    report = _report(db, alpha)
    assert _tiles(report)["Cost last month"] == "£0.00"
    abroad = next(t for t in report.tiles if t.label == "Calls abroad")
    assert abroad.value == 0 and abroad.foot.endswith(", without Direct Routing calls")


@pytest.mark.parametrize(
    ("kind", "incoming"),
    [
        ("user_in", True),
        ("user_out", False),
        ("ucap_in", True),
        ("user_out_forwarding", False),
        ("dr_in_bot", True),
        ("ByotInUcap", True),
        ("ByotOutUserForwarding", False),
        ("unassigned_in", True),
        (None, False),
    ],
)
def test_calls_in_and_out(kind, incoming):
    assert phone_calls.received(kind) is incoming


def test_odd_rows_are_added_up_as_far_as_they_go():
    totals = phone_calls.MonthTotals(LAST, {})
    totals.add_plan_calls([{}, {"duration": "x", "charge": None, "userId": 5, "callType": 3, "currency": None}])
    totals.add_direct_calls([{}, {"successfulCall": False}])
    assert totals.objects()[phone_calls.MONTH][0][1]["made"] == 3


def test_nothing_about_who_was_rung_is_kept_anywhere(client, app, cfg, db, alpha, caplog):
    """The other person's number, the server's address and the client's phone system, planted in Microsoft's answers."""
    everything = _everything(db)
    assert "ann@x.com" in everything  # it does read the packed data
    package = support.build(db, cfg, include_identifiers=True)
    texts = {"database": everything, "log": caplog.text, "package": str(package.files)}
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/data/phone-calls"
    for url in (base, *(f"{base}.csv?section={n}" for n in range(1, 7)), "/across/phone-calls", "/activity"):
        texts[url] = client.get(url, follow_redirects=True).get_data(as_text=True)
    book = zipfile.ZipFile(io.BytesIO(client.get(f"{base}.xlsx").data))
    texts["xlsx"] = " ".join(book.read(n).decode() for n in book.namelist() if n.endswith(".xml"))
    run = _run(db, alpha)["id"]
    for kind in phone_calls.CALL_KINDS:
        texts[kind] = client.get(f"/runs/{run}?kind={kind}").get_data(as_text=True)
    for where, text in texts.items():
        assert not [v for v in pnd.OUTSIDE if v in text], where
        assert "10:11:12" not in text, where  # when a call was


# -- What's read and when ---------------------------------------------------------------------------------


def _at(monkeypatch, year, month, day) -> None:
    monkeypatch.setattr(collector, "_now", lambda: datetime(year, month, day, 3, tzinfo=UTC))


def _months_asked(asked) -> list[str]:
    return sorted({pnd.ASKED.search(url.replace("%28", "(")).group(2)[:7] for url in asked})


def test_only_months_that_can_still_change_are_read_again(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    march = [pnd.call("m", "2026-03-10", charge=2.0)]
    for day, months in (
        ((2026, 3, 20), ["2026-01", "2026-02", "2026-03"]),  # the first collection: this month and two before
        ((2026, 3, 21), ["2026-03"]),
        ((2026, 4, 2), ["2026-03", "2026-04"]),  # March's last calls may only just have been listed
        ((2026, 4, 4), ["2026-03", "2026-04"]),
        ((2026, 4, 5), ["2026-04"]),
    ):
        _at(monkeypatch, *day)
        asked = []
        assert _collect(db, alpha, calls=march, direct=[], asked=asked) == "succeeded"
        assert _months_asked(asked) == months, day
    run = _run(db, alpha)["id"]
    kept = {o["_id"]: o for o in store.run_objects(db, run, phone_calls.MONTH)}
    assert kept["2026-03"]["cost"] == {"GBP": 2.0} and kept["2026-03"]["final"]
    assert _stored(db, run)[phone_calls.PERSON] == {"2026-03"}

    _at(monkeypatch, 2026, 6, 5)  # March is out of the three months, by the calendar and not the daily prune
    _collect(db, alpha, calls=march, direct=[])
    assert phone_calls.PERSON not in _stored(db, _run(db, alpha)["id"])
    _at(monkeypatch, 2027, 4, 5)  # and the client's own totals after 13
    _collect(db, alpha, calls=march, direct=[])
    assert "2026-03" not in _stored(db, _run(db, alpha)["id"])[phone_calls.MONTH]


def test_the_days_asked_for(db, two_tenants, monkeypatch):
    """The first log includes its last day and the second doesn't, so no day is asked for twice or missed."""
    _at(monkeypatch, 2026, 3, 20)
    asked = []
    _collect(db, two_tenants[0], asked=asked)
    assert {pnd.ASKED.search(url).groups() for url in asked if "=2026-01" not in url} == {
        ("getPstnCalls", "2026-02-01", "2026-02-28"),
        ("getDirectRoutingCalls", "2026-02-01", "2026-03-01"),
        ("getPstnCalls", "2026-03-01", "2026-03-20"),
        ("getDirectRoutingCalls", "2026-03-01", "2026-03-21"),
    }


def test_only_the_two_narrow_logs_are_asked_for(db, alpha):
    rows = db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (_run(db, alpha)["id"],))
    assert {r[0].partition("(")[0] for r in rows} == {
        "v1.0 /communications/callRecords/getPstnCalls",
        "v1.0 /communications/callRecords/getDirectRoutingCalls",
    }


def test_a_failed_read_keeps_the_last_good_totals(db, alpha):
    for answer in (ERROR, (200, {"value": [1]}), (200, {"nothing": 1})):
        assert _collect(db, alpha, status=answer) == "failed"
        assert _tiles(_report(db, alpha))["Cost last month"] == "£9.50"


def test_a_cut_month_says_at_least(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(collector, "MAX_PAGES", 1)
    seed_tenant(db, alpha)
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert _tiles(report)["Cost last month"].startswith("At least £")
    assert _tiles(report)["Calls made"].startswith("At least ")
    assert "too low" in report.notice and "(not all of it)" in _table(report, OPEN[0])[1]["Month"]
    assert SILENT not in [s.title for s in report.sections]  # none of its calls read isn't no calls


def test_waiting_refused_and_not_licensed_are_not_zero(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (phone_calls.PERMISSION,)})
    assert _run(db, alpha)["status"] == "succeeded"
    assert not db.execute("SELECT 1 FROM run_requests WHERE run_id = ?", (_run(db, alpha)["id"],)).fetchone()
    report = _report(db, alpha)
    assert report.unavailable.startswith("Waiting for Alpha Ltd to approve") and not report.tiles
    seed_tenant(db, bravo, calls_kw={"status": NOT_FOUND})
    assert "doesn't have Teams Phone" in _report(db, bravo).unavailable
    assert _collect(db, bravo, status=FORBIDDEN) == "partial"
    assert "although the permission is approved" in _report(db, bravo).unavailable


def test_the_numbers_report_stands_without_calls(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (phone_calls.PERMISSION,)})
    numbers = data_reports.build(db, store.get_tenant(db, alpha), "phone-numbers")
    assert numbers.unavailable is None and numbers.tiles[0].value == len(pnd.NUMBERS)
    assert not [s for s in numbers.sections if any("call" in c.lower() for c in s.columns)]


def test_calls_without_the_list_of_numbers(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, phones_kw={"status": NOT_FOUND})
    assert [s.title for s in _report(db, alpha).sections] == [OPEN[0], PEOPLE, *OPEN[1:]]


def test_a_refusal_later_keeps_the_months_already_added_up(db, alpha):
    assert _collect(db, alpha, status=FORBIDDEN) == "partial"
    assert _collect(db, alpha) == "succeeded"
    assert _tiles(_report(db, alpha))["Cost last month"] == "£9.50"


def test_not_offered_in_china():
    assert clouds.missing("china", "phone_calls") and not clouds.missing("gcc_high", "phone_calls")


# -- Who can open it --------------------------------------------------------------------------------------

HOLDERS = {"administrator", "team_leader", "account_manager"}


def test_built_in_roles(db):
    """By name, not by holding everything else in its group; the code's templates and a new install's rows agree."""
    assert {t.key for t in permissions.TEMPLATES if "reports.calls" in t.capabilities} == HOLDERS
    stored = {
        r["key"]
        for r in db.execute("SELECT key, capabilities FROM roles")
        if "reports.calls" in json.loads(r["capabilities"])
    }
    assert stored == HOLDERS - {"administrator"}  # an administrator holds everything, whatever the row says
    for role in roles.all_roles(db):
        assert ("reports.calls" in role.capabilities) is (role.key in HOLDERS), role.key


def _issued(db, tenant_id, kind, filename) -> int:
    return db.execute(
        "INSERT INTO issued_reports (tenant_id, kind, title, issued_at, trigger, filename, content_type, sha256, size,"
        " data) VALUES (?, ?, 'A report', ?, 'manual', ?, 'text/plain', 'x', 1, x'00')",
        (tenant_id, kind, utcnow(), filename),
    ).lastrowid


def _surfaces(client, tenant_id, key="phone-calls") -> dict[str, int]:
    base = f"/tenants/{tenant_id}/data/{key}"
    urls = [base, f"{base}.csv", f"{base}.xlsx", f"{base}.pdf", f"/across/{key}", f"/across/{key}/rows"]
    return {url: client.get(url).status_code for url in urls}


@pytest.mark.parametrize("who", ["second_line", "first_line", "auditor", "client_viewer", "tenant reports only"])
def test_everyone_else_is_kept_out(client, db, alpha, who):
    if who == "tenant reports only":
        uid = role_user(db, "someone", "auditor", tenants=[alpha])
        db.execute(
            "UPDATE roles SET capabilities = ? WHERE key = 'auditor'",
            (
                json.dumps(
                    ["reports.tenant", "clients.compare", "export", "emails.view", "reports.changes", "api.tokens"]
                ),
            ),
        )
    else:
        uid = role_user(db, "someone", who, tenants=[alpha])
    db.execute(
        "INSERT INTO saved_views (user_id, report_key, name, query, created_at) VALUES (?, 'phone-calls',"
        " 'Mine', 'sort=month-by-month/cost:asc', '2026-10-01T00:00:00Z')",
        (uid,),
    )
    file_id = _issued(db, alpha, "data:phone-calls", "calls-file.xlsx")
    login(client, "someone")
    assert set(_surfaces(client, alpha).values()) <= {403, 404}
    for page in (
        f"/tenants/{alpha}", f"/tenants/{alpha}/data", "/reports", "/across", "/changes", f"/tenants/{alpha}/changes",
        f"/tenants/{alpha}/schedules", f"/tenants/{alpha}/report-history", "/account",
    ):  # fmt: skip
        text = client.get(page, follow_redirects=True).get_data(as_text=True)
        assert "phone-calls" not in text and "calls-file" not in text, page
    assert client.get(f"/tenants/{alpha}/report-history/{file_id}").status_code in (403, 404)
    # The collection's own page shows raw data to whoever refreshes it.
    raw = client.get(f"/runs/{_run(db, alpha)['id']}?kind={phone_calls.PERSON}")
    assert raw.status_code in (403, 404) or "ann@x.com" not in raw.get_data(as_text=True)


@pytest.mark.parametrize("who", sorted(HOLDERS))
def test_those_who_explain_a_bill_open_it(client, db, alpha, who):
    role_user(db, "someone", who, tenants=[alpha])
    login(client, "someone")
    assert _surfaces(client, alpha)[f"/tenants/{alpha}/data/phone-calls"] == 200
    page = client.get(f"/tenants/{alpha}/data/phone-calls").get_data(as_text=True)
    assert PEOPLE in page and "ann@x.com" in page
    assert "phone-calls" in client.get(f"/tenants/{alpha}/data", follow_redirects=True).get_data(as_text=True)


def test_the_api_and_assistants_follow_the_role(client, db, alpha):
    for who, opens in (("auditor", False), ("team_leader", True)):
        uid = role_user(db, who, who, tenants=[alpha])
        _token, header = issue(db, uid)
        for url in ("/api/v1/reports", f"/api/v1/clients/{alpha}/reports"):
            assert ("phone-calls" in client.get(url, headers=header).text) is opens, url
        found = client.get(f"/api/v1/clients/{alpha}/reports/phone-calls", headers=header)
        assert (found.status_code == 200) is opens and ("ann@x.com" in found.text) is opens
        assistants._save(db, assistants.SETTING, assistants.ALLOWED)
        tokens.switch_assistants(db, True, "owner")
        for name, arguments in (("list_reports", {}), ("get_report", {"client_id": alpha, "report": "phone-calls"})):
            answer = legacy(client, header, "tools/call", {"name": name, "arguments": arguments}).text
            assert ("Teams phone calls" in answer) is opens, (who, name)


def test_a_file_of_a_report_this_version_lacks_waits_for_an_administrator(client, db, alpha):
    _issued(db, alpha, "data:from-the-future", "future-file.xlsx")
    role_user(db, "lead", "team_leader")
    make_user(db, "admin")
    login(client, "lead")
    assert "future-file" not in client.get(f"/tenants/{alpha}/report-history").get_data(as_text=True)
    client.post("/logout")
    login(client, "admin")
    assert "future-file" in client.get(f"/tenants/{alpha}/report-history").get_data(as_text=True)


# -- Emailed copies ---------------------------------------------------------------------------------------


def test_what_is_emailed_leaves_people_out(app, db, alpha):
    tenant, now = store.get_tenant(db, alpha), datetime.now(UTC)
    everything = "&".join(f"sort={s}:asc" for s in ("who-made-the-calls/person", "month-by-month/cost"))
    chosen = [delivery.ScheduledView("phone-calls", "All of it", everything, fmt) for fmt in ("xlsx", "csv")]
    files = delivery._attachments(app, db, tenant, ["data:phone-calls"], True, now, chosen_views=chosen)
    assert [n for n, *_ in files if n.endswith(".xlsx")] and [n for n, *_ in files if n.endswith(".csv")]
    for name, _type, data in files:
        if name.endswith(".xlsx"):
            book = zipfile.ZipFile(io.BytesIO(data))
            data = b" ".join(book.read(n) for n in book.namelist() if n.endswith(".xml"))
        assert b"ann@x.com" not in data and b"bob@x.com" not in data, name
        assert not [t for t in ("+44 ••• 200", "+44 ••• 789") if t.encode() in data], name
    report = delivery.view_report(db, tenant, chosen[0], now)
    assert [s.title for s in report.sections] == OPEN and SILENT not in _tiles(report)
    assert report.notes[-1].startswith(f"Left out of emailed copies: {', '.join(PRIVATE)}.")
    across = delivery.views_data(db, chosen[:1], None, now)
    assert "ann@x.com" not in str(across) and "+44 •••" not in str(across)


def test_a_custom_report_never_shows_people(db, alpha):
    block = {"kind": "data_table", "settings": {"report": "phone-calls", "max_tables": 10, "max_rows": 50}}
    design = designs.get(db, designs.create(db, "Calls", "admin", {"blocks": [block]}))
    shown = str(designs.context(db, store.get_tenant(db, alpha), design, datetime.now(UTC)))
    assert "Month by month" in shown and "ann@x.com" not in shown and "+44 •••" not in shown


# -- How long people's totals are kept ----------------------------------------------------------------------


def _shift(db, tenant_id, months: int) -> None:
    """Make the latest call totals ``months`` older, as they'd be if nothing had been collected since."""
    run = _run(db, tenant_id)["id"]
    for kind in phone_calls.CALL_KINDS:
        rows = store.run_objects(db, run, kind)
        db.execute("DELETE FROM objects WHERE run_id = ? AND kind = ?", (run, kind))
        store.add_objects(
            db,
            run,
            kind,
            [
                (month_back(o["_id"][:7], months) + o["_id"][7:], {k: v for k, v in o.items() if k[0] != "_"})
                for o in rows
            ],
        )
    db.commit()


def test_only_the_latest_collection_keeps_people(cfg, db, alpha):
    first = _run(db, alpha)["id"]
    assert _collect(db, alpha) == "succeeded"
    second = _run(db, alpha)["id"]
    before = retention.dry_run(db, retention.plan(db, cfg))["call_months"]
    assert before and retention.apply(db, cfg)["call_months"] == before
    assert set(_stored(db, first)) == {phone_calls.MONTH}
    assert set(_stored(db, second)) == set(phone_calls.CALL_KINDS)
    assert _tiles(_report(db, alpha))["Numbers with no calls"] == "1"
    assert retention.apply(db, cfg)["call_months"] == 0


def test_a_paused_clients_go_by_the_calendar(client, cfg, db, alpha):
    db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (alpha,))
    make_user(db, "admin")
    login(client, "admin")
    client.get("/across/phone-calls")  # stores the client's line
    _shift(db, alpha, 2)
    assert retention.apply(db, cfg)["call_months"]
    assert _stored(db, _run(db, alpha)["id"])[phone_calls.PERSON] == {month_back(THIS, 2)}
    _shift(db, alpha, 1)
    assert retention.apply(db, cfg)["call_months"]
    assert set(_stored(db, _run(db, alpha)["id"])) == {phone_calls.MONTH}
    report = _report(db, alpha)
    assert [s.title for s in report.sections] == OPEN
    kinds = "SELECT GROUP_CONCAT(data, ' ') FROM summary_cache WHERE kind = 'rollup:phone-calls'"
    assert "ann@x.com" not in (db.execute(kinds).fetchone()[0] or "")


def test_a_client_can_have_its_own_period(cfg, db, two_tenants):
    alpha, bravo = two_tenants
    client_settings_key = client_settings.RETENTION + "call_months"
    db.execute(
        "INSERT INTO client_settings (tenant_id, key, value, updated_by, updated_at) VALUES (?, ?, '6', 'admin', ?)",
        (bravo, client_settings_key, utcnow()),
    )
    for t in (alpha, bravo):
        seed_tenant(db, t)
        _shift(db, t, 3)
    retention.apply(db, cfg)
    assert phone_calls.PERSON not in _stored(db, _run(db, alpha)["id"])
    assert phone_calls.PERSON in _stored(db, _run(db, bravo)["id"])
    assert phone_calls.first_month_kept(db, alpha) == month_back(THIS, 2)
    assert phone_calls.first_month_kept(db, bravo) == month_back(THIS, 5)


def test_the_daily_history_never_has_people(db, alpha):
    history.catch_up(db, None)
    run = _run(db, alpha)
    assert history.recorded(db, run["id"])
    kinds = {r[0] for r in db.execute("SELECT DISTINCT kind FROM state_series WHERE tenant_id = ?", (alpha,))}
    assert phone_calls.MONTH in kinds and not kinds & set(retention.CALL_KINDS)
    # Yesterday's, once a later collection has them: the client's totals, and why there's nobody.
    past = (datetime.now(UTC) - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ? WHERE tenant_id = ?", (past, alpha))
    assert _collect(db, alpha) == "succeeded"
    db.execute(
        f"DELETE FROM objects WHERE run_id = ? AND kind IN ({','.join('?' * len(retention.CALL_KINDS))})",
        (run["id"], *retention.CALL_KINDS),
    )
    report = _report(db, alpha, as_of=datetime.now(UTC) - timedelta(days=1))
    assert report.unavailable is None and "ann@x.com" not in str([s.rows for s in report.sections])
    assert any("only kept with the latest collection" in n for n in report.notes)


def test_no_metric_gives_a_total_away(db, alpha):
    """Metrics are kept forever, and one person's client total is that person's."""
    assert not db.execute("SELECT 1 FROM metrics WHERE run_id = ?", (_run(db, alpha)["id"],)).fetchone()
    assert TenantSnapshot(db, store.get_tenant(db, alpha)).metric("phone_calls.cost") is None
