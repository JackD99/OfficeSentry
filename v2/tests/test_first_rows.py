"""Lists of every client open with their first rows (web/first_rows.py). What's counted, found, ticked and downloaded is
still every row, and asking for more of one shows nobody a client they can't open."""

from __future__ import annotations

import csv
import io
import re
from html import unescape

import pytest

from officesentry.reports import precomputed
from officesentry.web import first_rows
from tests import many
from tests.conftest import login, make_user

# Page, the list's name in the address, the rows it opens with, its table, and its download.
LISTS = [
    ("/", "clients", first_rows.CLIENTS, "clients-table", None),
    ("/across/checks?view=squares", "check-matrix", first_rows.CHECKS, "check-matrix", "/across/checks.csv"),
    ("/across/mfa", "clients", first_rows.CLIENTS, "rollup-table", "/across/mfa.csv"),
    ("/admin/tenants", "clients", first_rows.CLIENTS, "tenant-table", None),
]


@pytest.fixture
def ids(client, db, connection_id, monkeypatch):
    return many.seed(db, connection_id, monkeypatch)


def _page(client, address: str) -> str:
    page = client.get(address, follow_redirects=True)
    assert page.status_code == 200, address
    return unescape(page.get_data(as_text=True))


def _more(address: str) -> str:
    """The address, ready for more after it."""
    return address + ("&" if "?" in address else "?")


def _clients(page: str, table: str) -> set[str]:
    """The clients with a row in this table."""
    if 'id="compare-table"' in page:  # Modern's own
        table = "compare-table"
    body = page.split(f'id="{table}"', 1)[1].split("</table>")[0]
    return {f"Client {n}" for n in re.findall(r'<tr[^>]* data-name="client (\d+)', body)}


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_the_first_clients_then_as_many_as_asked_for(client, db, ids, layout):
    make_user(db, "admin")
    db.execute("UPDATE users SET layout = ?", (layout,))
    login(client, "admin")
    for address, name, size, table, _ in LISTS:
        page = _page(client, address)
        assert len(_clients(page, table)) == size, address
        assert f"Showing the first {size} of 150 clients." in page, address
        more = re.search(r'href="([^"]+)"[^>]*>Show \d+ more</a>', page)[1]
        assert len(_clients(_page(client, more), table)) == 2 * size, address
        whole = _page(client, re.search(r'class="show-every" href="([^"]+)"', page)[1])
        assert len(_clients(whole, table)) == 150 and "Showing the first" not in whole, address
        # Searched among all of them, and only this list.
        found = _page(client, f"{_more(address)}find={name}:150+CLIENT")
        assert _clients(found, table) == {"Client 150"}, address
        assert len(_clients(_page(client, f"{_more(address)}find=other:150"), table)) == size, address
        # Something else after rows= is the same as nothing.
        for junk in ("-1", "0", "1", "x", "", "9" * 40, "²", "<b>"):
            page = _page(client, f"{_more(address)}rows={name}:{junk}&rows={junk}")
            assert len(_clients(page, table)) == size, (address, junk)


def test_figures_are_the_same_however_much_is_drawn(client, db, ids, monkeypatch):
    """Every tile, status bar and count over the rows."""
    monkeypatch.setattr(precomputed, "ROWS_WAIT", 600)  # a slow machine would leave some to the worker the first time
    make_user(db, "admin")
    login(client, "admin")

    def figures(page: str) -> list[str]:
        over = page.split("<main", 1)[1].split("<table", 1)[0]
        return re.findall(r"\d[\d,.]*", re.sub(r"<[^>]+>", " ", over))

    for address in ("/", "/across/checks?view=squares", "/across/mfa", "/projects", "/upcoming", "/admin/tenants"):
        first, whole = _page(client, address), _page(client, f"{_more(address)}rows=all")
        assert len(first) < len(whole) and len(figures(first)) > 2, address
        assert figures(first) == figures(whole), address


def test_downloads_have_every_row(client, db, ids):
    make_user(db, "admin")
    login(client, "admin")
    for address, name, _, _, download in LISTS:
        if not download:
            continue
        got = client.get(f"{download}?rows={name}:5&find={name}:150")
        assert got.status_code == 200, address
        text = got.get_data(as_text=True)
        assert {f"Client {n:03}" for n in range(1, 151)} <= set(re.findall(r"Client \d{3}", text)), address
    rows = list(csv.reader(io.StringIO(client.get("/upcoming.csv").get_data(as_text=True).lstrip("\ufeff"))))
    total = re.search(r'id="tbl-[^"]*"[^>]* data-total="(\d+)"', _page(client, "/upcoming"))[1]
    assert sum(1 for row in rows if any(re.fullmatch(r"Client \d{3}", cell) for cell in row)) == int(total)


def test_nobody_finds_a_client_they_cannot_open(client, db, ids):
    """60 of the 150 clients: more than each page opens with, so there's something to ask for."""
    make_user(db, "ana", role="analyst", tenants=ids[:60])
    login(client, "ana")
    mine = {f"Client {n:03}" for n in range(1, 61)}
    for address in (
        "/",
        "/across/checks?view=squares",
        "/across/mfa",
        "/today",
        "/upcoming",
        "/projects",
        "/across/mfa/rows",
    ):
        name = {"/": "clients", "/across/checks?view=squares": "check-matrix", "/across/mfa": "clients"}.get(
            address, "projects-table"
        )
        for query in ("", "?rows=all", f"?rows={name}:all", f"?rows={name}:150", f"?find={name}:client+150"):
            page = _page(client, address + (query.replace("?", "&") if "?" in address else query)).split("<main", 1)[1]
            assert set(re.findall(r"Client \d{3}", page)) <= mine, (address, query)
    assert set(re.findall(r"Client \d{3}", _page(client, "/across/checks?view=squares&rows=all"))) == mine


def test_a_search_in_projects_is_over_all_of_them_and_each_status_keeps_its_count(client, db, ids):
    make_user(db, "admin")
    login(client, "admin")
    page = _page(client, "/projects")
    total = int(re.search(r'data-total="(\d+)"', page)[1])
    drawn = len(re.findall(r'<tr[^>]* data-name="client \d+', page))
    assert drawn == first_rows.PROJECTS < total
    found = _page(client, "/projects?find=projects-table:client+150")
    names = re.findall(r'<tr[^>]* data-name="(client \d+)', found)
    assert set(names) == {"client 150"} and f'data-matches="{len(names)}"' in found
    # Setting one's status comes back to as much of the list as was open.
    form = re.search(r'<form method="post" action="(/tenants/\d+/projects/[^"]+)"', page)[1]
    back = client.post(form, data={"status": "suggested", "back": "all", "rows": ["projects-table:all"]})
    assert back.status_code == 302 and back.headers["Location"].endswith("?rows=projects-table:all")


def test_mark_all_as_seen_covers_the_lines_not_drawn(client, db, ids):
    make_user(db, "admin")
    login(client, "admin")
    page = _page(client, "/today")
    assert page.count('<li class="ledger-line"') < 150 and re.search(r"Showing the first 8 of \d+ lines", page)
    at = re.search(r'action="/today/seen"[^>]*>.*?name="at" value="([^"]+)"', page, re.S)[1]
    assert client.post("/today/seen", data={"at": at}).status_code == 302
    assert '<li class="ledger-line"' not in _page(client, "/today?rows=all")


def test_a_grouped_report_searches_its_headings_and_its_rows_apart():
    """A heading's words count for each of its rows, and a row's words only for that row."""
    from officesentry.reports import data_reports, views
    from tests.test_across_rows import UTC, datetime

    section = data_reports.Section("Things", ["Kind", "Thing"], [["Red", "Ann"], ["Red", "Bob"], ["Blue", "Ann"]])
    section.group = "Kind"
    report = data_reports.DataReport("k", "T", "", {}, datetime.now(UTC), sections=[section])
    table = views.table_view(report, 0, views.View(), "/x")
    for words, found in ((["red"], 2), (["ann"], 2), (["ann", "red"], 1), (["zed"], 0)):
        drawn = table.drawn(None, words)
        assert drawn.found == len(drawn.rows) == found, words
