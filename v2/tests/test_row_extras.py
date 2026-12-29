"""What a row's details add for the team (``web/row_extras.py``): the sign-ins behind its figure, what a policy is set
to, who it's about, the report's other rows about the same thing and text for a ticket; and who gets none of it."""

import re
from datetime import timedelta
from html import unescape

import pytest

from officesentry import events, permissions, policy_results, roles, store
from officesentry.reports import data_reports, row_sign_ins, rows, ticket_text, views
from officesentry.reports.data_reports import DataReport, Link, Section
from officesentry.snapshot import TenantSnapshot
from officesentry.web import row_extras
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_ca_in_practice import ADMIN_MFA, DEVICES, KEY, MFA_ALL, NOW, Microsoft, collect, policies, signin
from tests.test_collectors import USERS
from tests.test_rows import opened, person

TRYING = "Report-only policies"
TRIED = {"dev": "reportOnlyFailure"}
ANN = next(u["id"] for u in USERS if u["userPrincipalName"] == "ann@x.com")
WHAT_ITS_SET_TO, STOPPED_IT = "What the policy is set to", row_sign_ins.WOULD_STOP


@pytest.fixture
def tried(db, two_tenants):
    """A client where a report-only policy would stop bob seven times and ann once."""
    alpha, bravo = two_tenants
    run = store.enqueue_run(db, alpha, "users")
    store.add_objects(db, run, "user", [(u["id"], u) for u in USERS])
    store.finish_run(db, run, "succeeded")
    log = [
        *(signin(n, "bob", results=TRIED, app="Outlook", country="FR") for n in range(1, 8)),
        signin(8, "ann", results=TRIED, days=2),
        signin(9, "ann", results={"dev": "reportOnlySuccess"}),
        signin(10, "eve", 50126, results=TRIED, country="RU"),  # failed anyway, so it isn't one it would have stopped
        signin(11, "fay", 53003, results={"ca1": "failure"}, country="US"),
    ]
    for tenant, theirs in ((alpha, log), (bravo, [signin(99, "zed", results=TRIED)])):
        policies(db, tenant, [MFA_ALL, DEVICES, ADMIN_MFA])
        with Microsoft(theirs):
            collect(db, tenant)
    return alpha


def _card(client, tenant, key, table, name) -> str:
    """The details of the first row of ``table`` with ``name`` in its link, as the script gets them."""
    url = f"/tenants/{tenant}/data/{key}"
    page = client.get(url).get_data(as_text=True)
    found = re.findall(rf'href="[^"]*row=({table}\.\w+)"[^>]*>(.*?)</a>', page)
    code = next(c for c, words in found if name in unescape(words).replace("<wbr>", ""))
    got = client.get(f"{url}?row={code}", headers={"X-Requested-With": "row"})
    assert got.status_code == 200
    return unescape(got.get_data(as_text=True)).replace("<wbr>", "")


def _headings(card: str) -> list[str]:
    return re.findall(r"<h3>(.*?)</h3>", card)


def _holding(db, client, name: str, held: set[str], tenant: int) -> None:
    role = roles.create(db, "test", name, "", permissions.STAFF, permissions.GRANTED, held)
    roles.assign(db, make_user(db, name, role="analyst", tenants=[tenant]), roles.get(db, role))
    login(client, name)


# -- The sign-ins behind a figure ----------------------------------------------------------------------------------


def test_the_sign_ins_listed_are_the_ones_each_row_counts(db, tried):
    """Every row of both reports that has any: the count is the row's own figure."""
    tenant = store.get_tenant(db, tried)
    counts = {"Sign-ins it would stop", "Sign-ins stopped", "Sign-ins", "Failed", "Failed sign-ins"}
    counts |= {"Successful sign-ins", "Without MFA"}
    seen = set()
    for key in (KEY, "sign-ins"):
        for section in data_reports.build(db, tenant, key).sections:
            for cells in section.rows:
                found = row_sign_ins.behind(TenantSnapshot(db, tenant), key, section.title, section.columns, cells)
                if found is None or (section.title, found.title) == (TRYING, row_sign_ins.WOULD_ASK):  # counts people
                    continue
                own = {"Successful sign-ins from here"} if found.title.startswith("Who got in") else counts
                said = next(v for c, v in zip(section.columns, cells, strict=True) if c in own)
                assert found.count == int(str(said).replace(",", "")), (section.title, cells)
                assert len(found.newest) == min(found.count, row_sign_ins.LISTED)
                seen.add(section.title)
    assert {"Report-only policies", "Who would be stopped", "What the other policies did", "Every account"} <= seen


def test_events_alike_keeps_to_the_client_the_days_and_everything_asked(db, tried):
    def names(**how):
        found, count = events.alike(db, tried, NOW - timedelta(days=5), NOW, 50, **how)
        assert count == len(found)
        return sorted({s["userPrincipalName"] for s in found})

    letter = policy_results.WOULD_REFUSE
    stopped = {"policy": ("dev", letter), "outcome": "success"}
    assert names(**stopped) == ["ann@x.com", "bob@x.com"]  # not zed, who's another client's, or eve, who failed
    assert names(policy=("dev", letter), outcome="failure") == ["eve@x.com"]
    assert names(**stopped, people=("bob@x.com",)) == names(**stopped, country="FR") == ["bob@x.com"]
    assert names(country="US") == names(code=53003) == ["fay@x.com"]
    assert names(app="No such app") == names(policy=("gone", letter)) == names(people=("zed@x.com",)) == []
    found, count = events.alike(db, tried, NOW - timedelta(days=5), NOW, 3, **stopped)
    assert (len(found), count) == (3, 8)
    assert [s["createdDateTime"] for s in found] == sorted((s["createdDateTime"] for s in found), reverse=True)
    assert events.alike(db, tried, NOW - timedelta(days=5), NOW - timedelta(days=1.5), 9, **stopped)[1] == 1


def test_two_policies_of_one_name_have_no_sign_ins_rather_than_the_wrong_ones(db, tried):
    policies(db, tried, [DEVICES, {**DEVICES, "id": "other"}])
    snap = TenantSnapshot(db, store.get_tenant(db, tried))
    assert row_sign_ins.policy_id(snap, DEVICES["displayName"]) == ""
    assert row_sign_ins.policy_id(snap, "No such policy") == ""


# -- The card ------------------------------------------------------------------------------------------------------


def test_a_policys_card_says_who_where_when_and_what_its_set_to(client, db, tried):
    make_user(db, "admin")
    login(client, "admin")
    for design in ("modern", "previous"):
        client.set_cookie("officesentry_design", design)
        card = _card(client, tried, KEY, "report-only-policies", DEVICES["displayName"])
        assert {STOPPED_IT, "Who would be stopped", WHAT_ITS_SET_TO, "What it means"} <= set(_headings(card))
        assert "Don't switch it on yet" in card
        assert "bob@x.com" in card and "Outlook" in card and "France" in card
        assert "The newest 5 of 8" in card and "eve@x.com" not in card and "zed@x.com" not in card
        assert "Copy for a ticket" in card


def test_a_persons_card_has_the_top_of_their_page(client, db, tried):
    make_user(db, "admin")
    login(client, "admin")
    card = _card(client, tried, KEY, "who-would-be-stopped", "ann@x.com")
    about = card.split('class="row-about"')[1].split("</section>")[0]
    page = unescape(client.get(f"/tenants/{tried}/users/{ANN}").get_data(as_text=True))
    lead = re.search(r'<p class="m0">(.*?)</p>', about)[1]
    assert lead and lead in page.replace("<wbr>", "")  # the same answer, with the same number of problems


def test_a_past_day_has_no_page_of_today_beside_it(app, db, tried, monkeypatch):
    monkeypatch.setattr(row_extras, "is_staff", lambda: True)
    monkeypatch.setattr(row_extras, "tenant_or_404", lambda tid: store.get_tenant(db, tid))
    parts = []
    for part in ("_about", "_policy", "_sign_ins"):
        monkeypatch.setattr(row_extras, part, _noted(part, parts))
    report = data_reports.build(db, store.get_tenant(db, tried), KEY)
    row = _details(report)

    class Day:
        on, as_of, query = "2026-12-01", NOW, {"on": "2026-12-01"}

    from flask import g

    with app.test_request_context(f"/tenants/{tried}/data/{KEY}?on=2026-12-01&q=secret&row=a.1"):
        g.db = db
        row_extras.add(report, row, Day)
        assert parts == ["_policy", "_sign_ins"]
        assert "on=2026-12-01" in row.more.ticket and "secret" not in row.more.ticket  # a search can hold a name
        row_extras.add(report, row)
        assert "_about" in parts


def _noted(name, parts):
    def part(*_):
        parts.append(name)

    part.__name__ = name
    return part


def _details(report):
    path = "/x"
    tables = views.table_views(report, views.View(), path)
    rows.open_rows(report, tables, views.View(), path, True)
    tv = next(t for t in tables if t.rows and t.opener.details(t.rows[0][0]))
    return rows.find(report, tables, tv.opener.details(tv.rows[0][0]).split("row=")[1])


def test_one_part_that_fails_leaves_the_rest(client, db, tried, monkeypatch):
    def broken(*_a, **_k):
        raise TypeError("odd data")

    monkeypatch.setattr(row_extras.row_sign_ins, "behind", broken)
    make_user(db, "admin")
    login(client, "admin")
    card = _card(client, tried, KEY, "report-only-policies", DEVICES["displayName"])
    assert STOPPED_IT not in _headings(card) and WHAT_ITS_SET_TO in _headings(card) and "Copy for a ticket" in card


def test_a_person_picked_to_compare_opens_the_whole_card(client, db, two_tenants):
    """MFA coverage in Modern has a card of its own, which only repeats the row."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    client.set_cookie("officesentry_design", "modern")
    page = client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True)
    panel = page.split('class="inspect-panel"')[1].split("</article>")[0]
    assert "<strong></strong>" not in panel  # a column with nothing in it isn't a line
    href = unescape(re.search(r'href="([^"]+)" data-row>More details', panel)[1])
    card = client.get(href, headers={"X-Requested-With": "row"}).get_data(as_text=True)
    assert 'class="row-about"' in card and "This row has gone" not in card


# -- Who gets it ---------------------------------------------------------------------------------------------------


def test_each_part_takes_the_access_its_own_page_does(client, db, tried):
    reads = {"reports.identity"}  # the report itself
    _holding(db, client, "narrow", reads, tried)
    card = _card(client, tried, KEY, "report-only-policies", DEVICES["displayName"])
    assert STOPPED_IT not in _headings(card) and "France" not in card  # single sign-ins are Activity history's
    person_card = _card(client, tried, KEY, "who-would-be-stopped", "ann@x.com")
    assert 'class="row-about"' not in person_card and "/users/" not in person_card
    client.post("/logout")
    _holding(db, client, "wider", reads | {"reports.activity"}, tried)
    assert STOPPED_IT in _headings(_card(client, tried, KEY, "report-only-policies", DEVICES["displayName"]))


def test_a_policys_settings_take_the_report_that_lists_them(client, db, tried, monkeypatch):
    make_user(db, "admin")
    login(client, "admin")
    monkeypatch.setattr(row_extras, "opens_on", lambda tid: lambda key: key != "conditional-access")
    card = _card(client, tried, KEY, "report-only-policies", DEVICES["displayName"])
    assert WHAT_ITS_SET_TO not in _headings(card) and STOPPED_IT in _headings(card)


def test_a_clients_own_people_get_none_of_it(client, db, tried, full_client_portal):
    make_user(db, "theirs", role="client", tenants=[tried])
    login(client, "theirs")
    card = _card(client, tried, KEY, "report-only-policies", DEVICES["displayName"])
    assert not {STOPPED_IT, WHAT_ITS_SET_TO} & set(_headings(card))
    assert "Copy for a ticket" not in card and 'class="row-about"' not in card and "France" not in card


# -- The report's other rows ---------------------------------------------------------------------------------------


def _two_tables() -> DataReport:
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    people = Section("People", ["Account", "MFA"])
    people.add([person("ann"), "No"], "high")
    people.add([person("bob"), "Yes"])
    apps = Section("Apps", ["Account", "App", "Used", "Seen by"], optional=("Seen by",))
    for n in range(5):
        apps.add([person("ann"), f"App {n}", "Daily", "Us"], "high" if n == 4 else None)
    apps.add([person("bob"), "Bob's app", "Daily", "Us"])
    report.sections = [people, apps]
    return report


def _open(report, query="", every_column=True):
    tables = opened(report, query, every_column)
    link = tables["people"].opener.details(tables["people"].rows[0][0])
    return rows.find(report, list(tables.values()), link.split("row=")[1])


def test_the_other_tables_rows_about_the_same_person_are_listed_worst_first():
    [apps] = _open(_two_tables()).behind
    assert (apps.table, apps.count, len(apps.lines)) == ("Apps", 5, 3)
    assert str(apps.lines[0].name) == "App 4" and apps.lines[0].flag == "high"
    assert "Bob's app" not in str(apps)
    assert apps.lines[0].said == [("Used", "Daily")]  # a column hidden in the table isn't here either


def test_a_client_sees_only_the_columns_and_tables_they_have():
    [apps] = _open(_two_tables(), every_column=False).behind
    assert "Seen by" not in str(apps)
    [apps] = _open(_two_tables(), "show=apps/seen-by", every_column=False).behind  # as the Columns menu lets them
    assert ("Seen by", "Us") in apps.lines[0].said
    assert _open(_two_tables(), "omit=apps", every_column=False).behind == []


# -- Text for a ticket ---------------------------------------------------------------------------------------------


def test_a_ticket_says_the_whole_row_whatever_its_name_is():
    report = DataReport("x", "Files", "", {"name": "T"}, NOW)
    files = Section("Largest", ["File", "Size", "What to do"])
    files.add([Link("Plan\n- [ ] done.docx", "https://x.sharepoint.com/a"), "3 GB", "Delete it"], "medium")
    report.sections = [files]
    text = ticket_text.row({"name": "Alpha\nLtd"}, report, _details(report), "https://here/x?row=a.1")
    lines = text.split("\n")
    assert lines[0] == "Alpha Ltd: Plan - [ ] done.docx"  # a name from the tenant can't add a line
    assert {"From: Files, Largest", "Severity: Medium", "Size: 3 GB"} <= set(lines)
    assert lines[-1] == "Link: https://here/x?row=a.1" and "Delete it" in text
