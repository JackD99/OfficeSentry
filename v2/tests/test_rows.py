"""What selecting a row of a report opens (``reports/rows.py``): the page of a person or thing, or the row's details;
how a row is named in an address, and that an address never opens another row, another client's, or a page the reader
can't."""

import copy
import re
from datetime import UTC, datetime
from html import unescape

from officesentry import roles, store
from officesentry.reports import data_reports, rows, views
from officesentry.reports.data_reports import DataReport, Link, PageLink, Section, UserLink
from tests.conftest import login, make_user
from tests.seed import seed_tenant

PATH = "/tenants/1/data/x"
NOW = datetime(2026, 12, 1, tzinfo=UTC)


def person(name: str) -> UserLink:
    return UserLink(f"{name}@x.com", f"/tenants/1/users/{name}")


def sample() -> DataReport:
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    clicks = Section("Clicks", ["Person", "What happened", "Link to", "By"], compare=False, optional=("By",))
    clicks.meanings = {"What happened": {"Blocked": "Nothing to do."}}
    clicks.add([person("ann"), "Blocked", "bad.example", "Microsoft"], "low")
    clicks.add([person("ann"), "Went on", "worse.example", "Microsoft"], "high")
    clicks.add([person("bob"), "Blocked", "bad.example", ""])
    clicks.add([person("cat"), "Went on", "other.example", ""])
    people = Section("People", ["Account", "MFA"])
    people.add([person("ann"), "Yes"])
    people.add([person("bob"), "No"])
    settings = Section("Settings", ["Setting", "Value"])
    settings.add(["A", "On"])
    links = Section("Links", ["Link to", "Where"])
    links.add(["bad.example", "Everywhere"])
    report.sections = [clicks, people, settings, links]
    return report


def opened(report: DataReport, query: str = "", every_column: bool = True) -> dict[str, views.TableView]:
    view = views.View.parse(query)
    tables = views.table_views(report, view, PATH)
    rows.open_rows(report, tables, view, PATH, every_column)
    return {tv.slug: tv for tv in tables}


def test_a_person_opens_their_page_and_what_happened_opens_its_details():
    tables = opened(sample())
    people, clicks, settings = tables["people"], tables["clicks"], tables["settings"]
    assert [people.opener.page(cells) for cells, _ in people.rows] == ["/tenants/1/users/ann", "/tenants/1/users/bob"]
    assert not any(clicks.opener.page(cells) for cells, _ in clicks.rows)
    first = clicks.opener.details(clicks.rows[0][0])
    assert re.fullmatch(re.escape(PATH) + r"\?row=clicks\.[0-9a-f]{18}", first)
    # Nothing more to say than the table does, so the row opens nothing and mustn't look as if it would.
    assert settings.opener.page(settings.rows[0][0]) == settings.opener.details(settings.rows[0][0]) == ""


def test_details_hold_every_column_what_it_means_pages_and_related_rows():
    report = sample()
    tables = opened(report, "f=clicks/person:ann@x.com&sort=clicks/link-to:desc")
    clicks = tables["clicks"]
    assert [str(cells[2]) for cells, _ in clicks.rows] == ["worse.example", "bad.example"]
    href = clicks.opener.details(clicks.rows[1][0])
    assert href.startswith(f"{PATH}?f=clicks/person:ann@x.com") or "clicks%2Fperson" in href  # the view stays
    row = rows.find(report, list(tables.values()), href.split("row=")[1])
    assert row.name == "ann@x.com" and row.flag == "low" and row.table == "Clicks"
    assert dict(row.facts) == {
        "Person": "ann@x.com",
        "What happened": "Blocked",
        "Link to": "bad.example",
        "By": "Microsoft",  # hidden in the table
    }
    assert row.notes == [("What it means", "Nothing to do.")]
    assert [(p.name, p.href, p.kind) for p in row.pages] == [("ann@x.com", "/tenants/1/users/ann", "person")]
    said = [r.text for r in row.related]
    assert "in People with Account: ann@x.com" not in said  # another column's name, so nobody says they're the same
    assert "in Links with Link to: bad.example" in said and "more here with Link to: bad.example" in said


def test_a_clients_people_get_only_the_columns_shown():
    report = sample()
    tables = opened(report, every_column=False)
    asked = tables["clicks"].opener.details(tables["clicks"].rows[0][0]).split("row=")[1]
    assert "By" not in dict(rows.find(report, list(tables.values()), asked).facts)
    shown = opened(report, "show=clicks/by", every_column=False)  # they show it, as the Columns menu lets them
    assert dict(rows.find(report, list(shown.values()), asked).facts)["By"] == "Microsoft"


def test_a_clients_people_arent_told_of_a_table_or_column_left_out():
    report = sample()
    report.sections[3].optional = ("Where",)
    report.sections[0].columns[3] = "Where"
    report.sections[0].optional = ()
    report.sections[0].rows[0][3] = "Everywhere"

    def related(query: str, every_column: bool) -> str:
        tables = opened(report, query, every_column)
        asked = tables["clicks"].opener.details(tables["clicks"].rows[0][0]).split("row=")[1]
        return " ".join(r.text for r in rows.find(report, list(tables.values()), asked).related)

    assert "in Links with Link to" in related("", False) and "in Links with Where" not in related("", False)
    assert "in Links with Where" in related("show=links/where", False) and "in Links with Where" in related("", True)
    assert "in Links" not in related("omit=links", False)


def test_an_address_opens_its_row_or_none():
    report = sample()
    tables = list(opened(report).values())
    code = rows.codes(report.sections[0])[0]
    assert "ann" not in code
    later = sample()
    del later.sections[0].rows[0], later.sections[0].flags[0]  # a newer collection doesn't have it
    assert rows.find(later, list(opened(later).values()), f"clicks.{code}") is None
    changed = sample()
    changed.sections[0].rows[0][2] = "new.example"
    assert rows.find(changed, list(opened(changed).values()), f"clicks.{code}") is None
    for junk in ("", "clicks", "clicks.", "nope.123", "clicks.../x", f"people.{code}", f"clicks.{code}0"):
        assert rows.find(report, tables, junk) is None, junk
    # A row its table names keeps its address when something else about it changes.
    policies = Section("Policies", ["Policy", "State", "A", "B", "C"])
    policies.add(["Block legacy", "Off", "", "", ""])
    before = rows.codes(policies)
    policies.rows[0][1] = "On"
    assert rows.codes(policies) == before
    policies.add(["Block legacy", "Off", "", "", ""])  # and a second of the name can't pass for the first
    assert before[0] not in rows.codes(policies)


def test_two_things_that_share_a_name_and_all_else_open_their_own_details():
    report = DataReport("x", "Sample", "", {"name": "All"}, NOW)
    twins = Section("Devices", ["Device", "A", "B", "C", "D"])
    everyone = Section("Policies", ["Client", "Policy", "A", "B", "C"])  # two clients with one name
    for n in (1, 2):
        twins.add([PageLink("PC", f"/tenants/1/devices/{n}"), "", "", "", ""])
        everyone.add([PageLink("Alpha", f"/tenants/{n}/data/x"), "Block legacy", "", "", ""])
    report.sections = [twins, everyone]
    tables = opened(report)
    for tv in tables.values():
        for cells, _ in tv.rows:
            asked = tv.opener.details(cells).split("row=")[1]
            own = next(v.page_href for v in cells if isinstance(v, PageLink))
            assert [p.href for p in rows.find(report, list(tables.values()), asked).pages] == [own]


def test_every_clients_rows_are_told_apart_by_client():
    report = DataReport("x", "Sample", "", {"name": "All"}, NOW)
    section = Section("People", ["Client", "Account", "MFA"])
    section.add([PageLink("Alpha", "/tenants/1/data/x"), person("ann"), "Yes"])
    section.add([PageLink("Bravo", "/tenants/2/data/x"), UserLink("ann@x.com", "/tenants/2/users/ann"), "No"])
    report.sections = [section]
    tv = opened(report)["people"]
    assert tv.opener.lead == 1 and len(set(tv.opener.codes)) == 2
    assert [tv.opener.page(cells) for cells, _ in tv.rows] == ["/tenants/1/users/ann", "/tenants/2/users/ann"]


def test_something_only_microsoft_has_a_page_for_can_still_be_opened():
    report = DataReport("x", "Sample", "", {"name": "T"}, NOW)
    files = Section("Files", ["File", "Shared"])
    files.add([Link("Budget.xlsx", "https://x.sharepoint.com/b"), "Yes"])
    report.sections = [files]
    tables = opened(report)
    asked = tables["files"].opener.details(tables["files"].rows[0][0]).split("row=")[1]
    page = rows.find(report, list(tables.values()), asked).pages[0]
    assert page.outside and page.href == "https://x.sharepoint.com/b"


def _row_link(html: str, table: str) -> str:
    body = html.split(f'id="t-{table}"')[1]
    return unescape(re.search(r'class="row-open" href="([^"]+)" data-row', body).group(1))


def _table_with_people(db, tenant):
    """A report whose rows are about something other than the person they name, with its table's slug."""
    for key in ("sign-ins", "apps", "email-threats", "mailboxes", "devices"):
        report = data_reports.build(db, tenant, key)
        for slug, section in zip(views.table_slugs(report), report.sections, strict=True):
            tv = next(t for t in views.table_views(report, views.View(), "/x") if t.slug == slug)
            rows.open_rows(report, [tv], views.View(), "/x")
            for cells, _ in tv.rows:
                named = [v for v in section.rows[cells.at] if "/users/" in getattr(v, "page_href", "")]
                if named and not tv.opener.page(cells) and tv.opener.details(cells):
                    return key, slug, named[0]
    raise AssertionError("no such table in the seeded client")


def test_the_page_draws_it_and_a_script_gets_it_alone(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    key, table, who = _table_with_people(db, store.get_tenant(db, alpha))
    make_user(db, "admin")
    login(client, "admin")
    page = f"/tenants/{alpha}/data/{key}"
    for design in ("modern", "previous"):  # both layouts
        client.set_cookie("officesentry_design", design)
        link = _row_link(client.get(page).get_data(as_text=True), table)
        assert "@" not in link and "%40" not in link  # nobody's address is in it
        html = client.get(link).get_data(as_text=True)
        assert 'id="row-sheet"' in html and "<main" in html  # without a script, at the top of the page
        alone = client.get(link, headers={"X-Requested-With": "row"}).get_data(as_text=True)
        assert 'id="row-sheet"' in alone and "<main" not in alone and "<html" not in alone
        gone = unescape(client.get(f"{page}?row={table}.0").get_data(as_text=True))
        assert "This row has gone or changed" in gone
    # The same table on another client's report, and every client's rows.
    assert client.get(link.replace(f"/tenants/{alpha}/", "/tenants/999/")).status_code == 404
    across = f"/across/{key}/rows/{table}"
    link = _row_link(client.get(across).get_data(as_text=True), table)
    assert 'id="row-sheet"' in client.get(link, headers={"X-Requested-With": "row"}).get_data(as_text=True)


def test_a_page_the_reader_cant_open_isnt_offered(client, db, two_tenants):
    """Someone who opens device reports but not people: names are words, and the details have no way there."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    from officesentry import permissions

    held = {"reports.devices"}
    role = roles.create(db, "test", "Devices only", "", permissions.STAFF, permissions.GRANTED, held)
    user = make_user(db, "hands", role="analyst", tenants=[alpha])
    roles.assign(db, user, roles.get(db, role))
    login(client, "hands")
    html = client.get(f"/tenants/{alpha}/data/devices").get_data(as_text=True)
    assert f"/tenants/{alpha}/devices/md1" in html and f"/tenants/{alpha}/users/" not in html
    html = client.get(f"/tenants/{alpha}/devices/md1").get_data(as_text=True)
    assert "ann@x.com" in html and f"/tenants/{alpha}/users/" not in html


def test_downloads_have_no_trace_of_it():
    report = sample()
    before = copy.deepcopy([s.rows for s in report.sections])
    opened(report)
    assert [s.rows for s in views.apply(report, views.View()).sections] == before


def test_one_person_in_a_list_is_opened_by_name():
    """A policy that leaves one person out isn't about them, so its details don't say "Open this person"."""
    left_out = data_reports.Many(["ann@x.com"])
    left_out.hrefs = {"ann@x.com": "/tenants/1/users/ann"}
    pages = rows._pages([("Policy", "Require MFA"), ("Leaves out", left_out)])
    assert [(p.name, p.href, p.kind) for p in pages] == [("ann@x.com", "/tenants/1/users/ann", "")]
