"""The read-only API says no to what it can't do, and calls the same thing by the same name everywhere."""

import re
from datetime import UTC, date, datetime, timedelta

import pytest

from officesentry import roles, upcoming
from officesentry.reports import data_reports, defaults, month_changes, rollups, views
from officesentry.reports.data_reports import DataReport, Section
from officesentry.reports.identity_reports import Money
from officesentry.web import api
from tests.conftest import make_user
from tests.seed import seed_tenant
from tests.test_api import BASE, issue
from tests.test_collectors import USERS
from tests.test_roles import role_user, store_user


@pytest.fixture
def ask(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _, header = issue(db, make_user(db, "manager"))
    monkeypatch.setattr(api.tokens, "spend", lambda *_: None)

    def ask(path: str, code: str | None = None):
        resp = client.get(path if path.startswith(BASE) else BASE + path, headers=header)
        if code is None:
            assert resp.status_code == 200, (path, resp.text[:300])
            return resp.json
        assert (resp.status_code, resp.json["error"]["code"]) == (400, code), (path, resp.text[:300])
        return resp.json["error"]["message"]

    ask.client = f"/clients/{alpha}"
    return ask


def _day(ago: int) -> str:
    return (datetime.now(UTC).date() - timedelta(days=ago)).isoformat()


# -- What it can't do -----------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "bad", ["yesterday", "", "2026-02-30", "20260101", "01/02/2026", "2026-01-01T00:00:00Z", _day(-2)]
)
def test_a_day_it_cant_read_is_refused(ask, bad):
    """Before, it was passed over: a report as it is today, for a day nobody could read."""
    for path, name in (
        ("/reports/mfa?on={}", "on"),
        ("/changes?from={}", "from"),
        (f"/changes?from={_day(9)}&to={{}}", "to"),
        ("/evidence/cyber-essentials?since={}", "since"),
    ):
        said = ask(ask.client + path.format(bad), "bad_date")
        assert said.startswith(f"{name} is ") and (not bad or bad not in said)


def test_days_it_takes(ask):
    """Today, and tomorrow for someone whose day is ahead of UTC's, are the latest data."""
    for day in (_day(0), _day(-1)):
        answer = ask(f"{ask.client}/reports/mfa?on={day}")["data"]
        assert answer["on"] is None and answer["notes"] == ask(f"{ask.client}/reports/mfa")["data"]["notes"]
        assert ask(f"{ask.client}/changes?from={_day(7)}&to={day}")["data"]
    for since in ("1m", "3m", "12m", _day(30)):
        assert "comparison" in ask(f"{ask.client}/evidence/cyber-essentials?since={since}")["data"]


def test_a_day_before_the_data_starts_says_which_day_it_shows(ask, db):
    db.execute("UPDATE state_runs SET finished_at = ?", (f"{_day(3)}T09:00:00Z",))
    early = ask(f"{ask.client}/reports/mfa?on={_day(400)}")["data"]
    assert early["on"] == _day(3) and early["notes"][0].startswith("Office Sentry's data starts on ")


def test_days_that_contradict_each_other_are_refused(ask):
    assert "needs from" in ask(f"{ask.client}/changes?to={_day(1)}", "bad_date")
    assert "not both" in ask(f"{ask.client}/changes?days=7&from={_day(5)}", "bad_days")


def test_a_parameter_an_address_doesnt_take_is_refused(ask):
    for path, takes in (
        (f"{ask.client}/findings?severty=high", "limit, cursor, status, severity"),
        (f"{ask.client}/findings?severity=high&page=2", "limit, cursor, status, severity"),
        (f"{ask.client}/reports/mfa?rows=all", "limit, cursor, table, on, default"),
        ("/me?x=1", "none"),
    ):
        assert f"This address takes {takes}" in ask(path, "unknown_parameter")
    said = ask("/clients?" + "x" * 300 + "=1", "unknown_parameter")
    assert "x" * 50 in said and "x" * 51 not in said


def test_every_next_link_opens(ask):
    """A link an answer gives is one the API takes, with everything that was asked for kept in it."""
    for path in (
        "/groups?limit=1",
        "/clients?limit=1",
        f"{ask.client}/findings?limit=1&status=open",
        "/reports?limit=1",
        f"{ask.client}/reports?limit=1",
        "/across?limit=1",
        "/across/review?limit=1",
    ):
        first = ask(path)
        assert first["total"] < 2 or ask(first["next"])["data"] != first["data"], path
        assert first["total"] < 2 or path.partition("&")[2] in first["next"]
    for path in (f"{ask.client}/reports/all-users?limit=1&default=off&on={_day(0)}", "/upcoming?limit=1"):
        for table in ask(path)["data"]["tables"]:
            assert table["rows_total"] < 2 or ask(table["next"])["data"]["tables"][0]["rows"] != table["rows"]


def test_every_parameter_an_address_lists_is_taken(ask):
    """None of what the OpenAPI document offers is refused as unknown."""
    for path, (_, query) in api.spec.ROUTES.items():
        url = path.format(client_id=ask.client.rsplit("/", 1)[1], key="mfa", scheme="cyber-essentials")
        for name in query.split():
            value = {"limit": "5", "days": "7", "on": _day(1), "from": _day(1)}.get(name)
            if value:
                ask(f"{url}?{name}={value}")


@pytest.mark.parametrize(
    "bad",
    [
        "f=every-acount/department:Sales",
        "f=every-account/departmnt:Sales",
        "x=every-account/departmnt:Sales",
        "age=every-account/last-sing-in:gt90",
        "age=every-account/last-sign-in:gt91",
        "sort=every-account/departmnt:asc",
        "sort=every-account/department:up",
        "top=every-acount:10",
        "top=every-account:11",
        "f=nonsense",
        "f=every-account/department:Sales&sort=every-account/departmnt:asc",
    ],
)
def test_a_filter_or_sort_that_cant_work_is_refused(ask, bad):
    """The page passes over one, and a tool would take every row for the rows it asked for."""
    ask(f"{ask.client}/reports/all-users?{bad}", "bad_view")


def test_the_view_of_a_page_still_works(ask, db):
    """What the portal puts in a page's address, whichever client it was copied from, and the team's default when a
    column it names has gone."""
    path = f"{ask.client}/reports/all-users"
    whole = ask(path)["data"]["tables"][0]
    some = (
        "f=every-account/flag:none&sort=every-account/account:desc&top=every-account:10&age=every-account/created:none"
    )
    assert ask(f"{path}?{some}")["data"]["view"]["filters"]
    looks = "hide=every-account/gone&show=every-account/gone&order=every-account:gone.account&omit=gone"
    assert ask(f"{path}?{looks}")["data"]["tables"][0]["rows_total"] == whole["rows_total"]
    defaults.store(db, "all-users", "f=every-account/gone:x", "manager")
    default = ask(path)["data"]
    assert default["team_default"] and default["tables"][0]["rows_total"] == whole["rows_total"]


def test_a_filter_on_coming_up_is_checked_too(ask):
    ask("/upcoming?f=coming-up/wen:Now", "bad_view")
    assert ask("/upcoming?f=coming-up/when:Now")["data"]["tables"][0]["key"] == "coming-up"


# -- One name for one thing ------------------------------------------------------------------------------------


def test_a_client_is_the_same_on_its_own_as_in_the_list(ask, two_tenants):
    for listed in ask("/clients")["data"]:
        alone = ask(f"/clients/{listed['id']}")["data"]
        # The list's grade is the one stored by the last visit to the client, so nothing until there's been one.
        assert {k: alone[k] for k in listed if k != "grade"} == {k: v for k, v in listed.items() if k != "grade"}
        assert alone["grade"] == alone["grade_details"]["letter"]
        details = {f["key"]: f for f in alone["figure_details"]}
        for name in set(details) - {"licence_waste_per_month"}:
            assert details[name]["value"] == alone["figures"][name]
        assert {f["better"] for f in alone["figure_details"]} <= {"up", "down", None}
    assert [c["grade"] for c in ask("/clients")["data"]][0]


def test_a_figure_has_one_name(ask):
    named = set(ask(ask.client)["data"]["figures"])
    assert {c["key"] for c in ask("/across/review")["report"]["columns"]} == named
    changed = {f["key"] for f in ask(f"{ask.client}/changes")["data"]["figures"]}
    assert {
        "secure_score_percent",
        "mfa_registered_percent",
        "privileged_accounts",
        "licensed_users",
    } <= changed & named
    # Every figure What changed can show has a name of its own here, so none reaches an answer as the app's own.
    assert {key for key, *_ in month_changes.FIGURES} <= set(api.FIGURES)
    assert len(set(api.FIGURES.values())) == len(api.FIGURES)


def test_a_comparisons_columns_are_named_and_typed():
    columns = [
        rollups.Column("_flagged", "To review"),
        *(rollups.Column(f"c:{x}", x, "text") for x in ("Fully protected", "Cost / month", "Cost (month)", "Best day")),
        rollups.Column("mfa.registered_pct", "Users with MFA", "pct"),
    ]
    keys = [c.key for c in columns]
    rows = [
        rollups.RollupRow({}, dict(zip(keys, (1, 4, Money(3, "GBP"), "Not priced", "Monday", 50.0), strict=True))),
        rollups.RollupRow({}, dict(zip(keys, (0, "Not known", None, Money(2, "GBP"), "", None), strict=True))),
        rollups.RollupRow({}, note="No data"),
    ]
    data = rollups.Rollup("x", "X", "", columns, rows, datetime.now(UTC))
    names = ["flagged", "fully_protected", "cost_month", "cost_month_2", "best_day", "mfa_registered_percent"]
    assert list(api._column_names(data).values()) == names
    assert [api._kind(c, rows) for c in columns] == ["number", "number", "money", "money", "text", "percent"]


def test_counts_are_whole_numbers_and_blanks_are_null():
    assert repr([api.cell(v) for v in (4.0, 4.5, 4, 0.0, "", " ", None, float("nan"))]) == (
        "[4, 4.5, 4, 0, None, ' ', None, None]"
    )


def test_no_answer_has_a_blank_cell_or_a_count_with_a_decimal_point(ask):
    for r in ask(f"{ask.client}/reports?limit=500")["data"]:
        for table in ask(f"{BASE}{ask.client}/reports/{r['key']}")["data"]["tables"]:
            assert not [row for row in table["rows"] if "" in row.values()], r["key"]
    whole = [ask("/clients")["data"][0]["figures"], ask("/across/review")["data"][0]["values"]]
    whole += [{f["key"]: f["after"] for f in ask(f"{ask.client}/changes")["data"]["figures"]}]
    for figures in whole:
        assert isinstance(figures["privileged_accounts"], int) and isinstance(figures["licensed_users"], int)


def test_a_table_has_a_key_and_the_same_columns_for_every_client(ask, two_tenants):
    path = f"{ask.client}/reports/all-users"
    tables = ask(f"{path}?limit=1")["data"]["tables"]
    assert [t["key"] for t in tables] == [views.slug(t["title"]) for t in tables]
    assert [t["number"] for t in tables] == list(range(1, len(tables) + 1))
    first = tables[0]
    assert all(t["columns"][0] == "Flag" and set(r) == set(t["columns"]) for t in tables for r in t["rows"])
    # The key and the number open the same table, and the link to the next rows carries the key.
    by_key = ask(f"{path}?limit=1&table={first['key']}")["data"]["tables"]
    assert by_key == ask(f"{path}?limit=1&table=1")["data"]["tables"] and len(by_key) == 1
    assert "table=every-account" in first["next"] and ask(first["next"])["data"]["tables"][0]["key"] == first["key"]
    # With a table left out, the rest keep their keys and only their numbers move.
    rest = ask(f"{path}?omit={first['key']}")["data"]["tables"]
    assert [(t["key"], t["number"]) for t in rest] == [(t["key"], n) for n, t in enumerate(tables[1:], start=1)]
    ask(f"{path}?omit={first['key']}&table={first['key']}", "bad_table")
    for bad in ("0", "99", "gone", "", "²"):
        ask(f"{path}?table={bad}", "bad_table")


def test_a_column_this_client_has_nothing_for_is_sent_empty(app):
    section = Section("Calls", ["Country", "Calls"], absent=("Cost",))
    section.add(["France", 2])
    report = DataReport("x", "X", "", {"id": 1, "name": "A", "tenant_ref": "a"}, datetime.now(UTC), sections=[section])
    for query, columns in (
        ("", ["Flag", "Country", "Calls", "Cost"]),
        ("hide=calls/cost", ["Flag", "Country", "Calls"]),
    ):
        with app.test_request_context(f"/api/v1/x?{query}"):
            (table,) = api._report(report, views.View.parse(query)).json["data"]["tables"]
        assert table["columns"] == columns and table["rows"][0].get("Cost") is None
        assert set(table["rows"][0]) == set(columns)
    assert section.columns == ["Country", "Calls"]  # the page and downloads do without


def test_coming_up_counts_have_names_of_their_own(ask):
    counts = ask("/upcoming")["data"]["counts"]
    assert list(counts) == list(api.COMING) and all(re.fullmatch(r"[a-z0-9_]+", name) for name in counts)


def test_coming_up_still_counts_by_the_day():
    """The page has fewer windows than it had, and this API promised its counts."""

    def counted(days, rush="", severity="high"):
        return api._coming(upcoming.Item(None, upcoming.SUBSCRIPTION, "x", "", None, days, severity, rush=rush))

    assert [counted(n) for n in (1, 2, 7, 30, 60, 90)] == ["now", *api.COMING[1:2] * 2, *api.COMING[2:5]]
    assert counted(70, upcoming.NOW) == "now" and counted(None) == counted(None, upcoming.LATER) == "no_date"


def test_evidence_calls_one_thing_one_name(ask):
    scheme = ask(f"{ask.client}/evidence/cyber-essentials?since=1m")["data"]
    listed = next(s for s in ask(f"{ask.client}/evidence")["data"] if s["key"] == "cyber-essentials")
    assert (scheme["overall"], scheme["control_counts"]) == (listed["overall"], listed["control_counts"])
    assert not {"verdict", "controls", "since"} & set(scheme) and date.fromisoformat(scheme["comparison"]["since"][:10])
    assert sum(scheme["control_counts"].values()) == sum(len(t["controls"]) for t in scheme["themes"])


def test_downloads_keep_blank_cells_and_leave_out_the_flag(ask, db, two_tenants):
    """The API's answers changed; the page's and files' tables didn't."""
    built = data_reports.build(db, ask_tenant(db, two_tenants[0]), "all-users")
    assert "Flag" not in built.sections[0].columns and any("" in map(str, row) for row in built.sections[0].rows)


def ask_tenant(db, tenant_id: int):
    return db.execute("SELECT * FROM tenants WHERE id = ?", (tenant_id,)).fetchone()


# -- Long lists -------------------------------------------------------------------------------------------------


@pytest.fixture
def grown(ask, db, two_tenants):
    """The client had one account when it was first collected, 60 days ago."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=USERS[:1])
    then = f"{_day(60)}T03:00:00Z"
    db.execute("UPDATE runs SET created_at = ?, started_at = ?, finished_at = ?", (then, then, then))
    db.execute("UPDATE state_runs SET finished_at = ?", (then,))
    seed_tenant(db, alpha)


def test_all_of_a_reports_changes_can_be_read(ask, grown):
    whole = ask(f"{ask.client}/changes?days=30&limit=500")["data"]
    longest = max(whole["reports"], key=lambda r: r["changes_total"])
    assert longest["changes_total"] > 3 and longest["next"] is None
    first = ask(f"{ask.client}/changes?days=30&limit=2")["data"]
    page = next(r for r in first["reports"] if r["key"] == longest["key"])
    found = list(page["changes"])
    assert len(found) == 2 and "days=30" in page["next"]
    while page["next"]:
        answer = ask(page["next"])["data"]
        (page,) = answer["reports"]
        assert page["key"] == longest["key"] and page["changes_total"] == longest["changes_total"]
        assert answer["key_changes"] == whole["key_changes"] and answer["findings"] == whole["findings"]
        found += page["changes"]
    assert found == longest["changes"]


def test_changes_of_one_report(ask, grown, client, db):
    (only,) = ask(f"{ask.client}/changes?days=30&report=mfa")["data"]["reports"]
    assert only["key"] == "mfa"
    ask(f"{ask.client}/changes?report=nothing", "unknown_report")
    ask(f"{ask.client}/changes?cursor={api.cursor(2)}", "bad_cursor")
    # A report this person can't open gets the answer of one that doesn't exist.
    uid = role_user(db, "limited", "second_line", all_tenants=True)
    roles.set_overrides(db, "owner", store_user(db, uid), [roles.Override("reports.identity", None, False)])
    _, header = issue(db, uid)
    said = [
        client.get(f"{BASE}{ask.client}/changes?report={key}", headers=header).json["error"]
        for key in ("mfa", "nothing")
    ]
    assert said[0]["code"] == "unknown_report" and said[0]["message"] == said[1]["message"]


def test_evidence_comes_a_page_at_a_time(ask):
    whole = ask(f"{ask.client}/evidence")
    page, found = ask(f"{ask.client}/evidence?limit=5"), []
    assert len(page["data"]) == 5 and page["total"] == whole["total"] == len(whole["data"])
    while True:
        found += page["data"]
        if not page["next"]:
            break
        page = ask(page["next"])
    assert found == whole["data"] and whole["next"] is None
