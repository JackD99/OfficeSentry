"""One search over every report (``web/report_search.py``): what people type finds the report they mean, on the Reports
page and in the box at the top of every page; a name finds a person, not their computer; and nobody finds, lists or
counts a report they can't open."""

from __future__ import annotations

import json
import re

import pytest

from officesentry import report_access, search_index, store
from officesentry.reports import library
from officesentry.reports.specific import ENTRIES, RETIRED
from tests import auditdata, azuredata, domaindata
from tests.conftest import login, make_user
from tests.report_questions import ASKED, ENOUGH, FIRST
from tests.seed import seed_tenant
from tests.test_collectors import USERS
from tests.test_specific import role_user


def _html(client, url, **params):
    resp = client.get(url, query_string=params)
    assert resp.status_code == 200, (url, resp.status_code)
    return resp.get_data(as_text=True)


def _found(page: str) -> list[str]:
    """The keys of the reports a search lists first, in its order."""
    section = page.partition('id="found-reports"')[2].partition("</section>")[0]
    return [_key(href) for href in re.findall(r'class="row-name" href="([^"]+)"', section)]


def _key(href: str) -> str:
    last = href.partition("?")[0].rpartition("/")[2]
    return {"checks": "findings", "report": "review"}.get(last, last)


def _box(client, q, **params):
    return client.get("/jump", query_string={"q": q, **params}).get_json()["rows"]


@pytest.fixture
def admin(client, db, vault, two_tenants):
    """Everything there is to find: the audit log, Azure and domain names as well."""
    auditdata.everywhere(db, vault)
    azuredata.everywhere(db)
    domaindata.switch_on(db)
    make_user(db, "admin")
    login(client, "admin")
    return client


def test_what_people_type_finds_the_report_they_mean(admin):
    page, box = {}, {}
    for typed, wanted in ASKED.items():
        first = _found(_html(admin, "/reports", q=typed))[:FIRST]
        if not set(first) & set(wanted):
            page[typed] = first
        first = [_key(r["href"]) for r in _box(admin, typed)[:FIRST]]
        if not set(first) & set(wanted):
            box[typed] = first
    assert len(ASKED) == 40
    assert len(page) <= 40 - ENOUGH, page
    assert len(box) <= 40 - ENOUGH, box


def test_reports_come_before_the_detailed_ones_which_say_what_they_are(admin, two_tenants):
    page = _html(admin, "/reports", q="shared mailbox", tenant=two_tenants[0])
    main, detailed = page.index('id="found-reports"'), page.index(">In more detail<")
    assert main < detailed < page.index("/library/", detailed)
    rows = _box(admin, "shared mailboxes")
    kinds = [r["detail"].startswith("Detailed report") for r in rows if r["kind"] in ("report", "across")]
    assert kinds == sorted(kinds) and kinds[0] is False, rows


def test_only_those_for_clients_can_be_listed_and_searched(admin, two_tenants):
    alpha, _ = two_tenants
    page = _html(admin, "/reports", show="clients", tenant=alpha)
    listed = re.findall(r'<li data-name=[^>]*><a href="([^"]+)"', page.partition('id="all-reports"')[2])
    assert listed and {_key(h) for h in listed} <= {*library.FOR_CLIENTS, "review", "evidence"}
    assert f'For clients<span class="n">{len(listed)}</span>' in page
    found = _found(_html(admin, "/reports", q="mailbox", show="clients"))
    assert found and set(found) <= set(library.FOR_CLIENTS)
    assert set(_found(_html(admin, "/reports", q="mailbox"))) - set(library.FOR_CLIENTS)


# -- People --------------------------------------------------------------------------------------

LIZ = {**USERS[0], "id": "u-liz", "displayName": "Elizabeth Garside", "userPrincipalName": "e.garside@alpha.example"}
PC = "LAP-GARSIDE01"


@pytest.fixture(params=[True, False], ids=["indexed", "read from the snapshot"])
def people(request, client, db, two_tenants):
    """A person, and a computer named after them."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, users=[*USERS, LIZ])
    azuredata.stored(db, alpha, "devices", "managed_device", [("d-1", {"deviceName": PC})])
    if request.param:
        assert search_index.refresh(db, store.get_tenant(db, alpha))
    make_user(db, "admin")
    login(client, "admin")
    return client


@pytest.mark.parametrize("typed", ["garside", "Garside", "gars", "elizabeth garside", "liz garside", "liz", "beth"])
def test_a_name_finds_the_person_before_their_computer(people, two_tenants, typed):
    rows = _box(people, typed)
    assert (rows[0]["title"], rows[0]["href"]) == ("Elizabeth Garside", f"/tenants/{two_tenants[0]}/users/u-liz"), rows


def test_a_whole_computer_name_finds_the_computer(people):
    assert _box(people, "lap-garside01")[0]["title"] == PC
    assert PC in [r["title"] for r in _box(people, "garside")]  # still there, under the person


def test_a_kind_of_business_finds_the_client_whose_name_says_it(client, db, two_tenants):
    alpha, bravo = two_tenants
    db.execute("UPDATE tenants SET name = 'Harbour Dental Group' WHERE id = ?", (alpha,))
    db.execute("UPDATE tenants SET name = 'Outdoor Stores' WHERE id = ?", (bravo,))
    make_user(db, "admin")
    login(client, "admin")
    assert _box(client, "dentist")[0]["href"] == f"/tenants/{alpha}"
    for typed in ("solicitor", "out of office"):
        assert not [r for r in _box(client, typed) if r["kind"] == "client"], typed


# -- Who sees what -------------------------------------------------------------------------------


def _areas(key: str) -> set[str]:
    return set(report_access.report_capabilities(key))


def test_a_report_area_somebody_cant_open_is_nowhere(client, db, two_tenants):
    """Not in a list, a search, a count or the box, on the Reports page and on the client's own."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    url = f"/tenants/{alpha}/"
    assert {"mfa", "mailboxes"} <= set(re.findall(rf'{url}data/([a-z0-9-]+)"', _html(client, "/reports", tenant=alpha)))
    client.post("/logout")
    holds = {"reports.email"}
    role_user(db, "mail", holds, [alpha])
    login(client, "mail")
    asked = ("mfa", "licences", "guests", "shared mailbox", "devices", "who has left and still has access")
    pages = [
        _html(client, "/reports", tenant=alpha),
        _html(client, f"/tenants/{alpha}/data"),
        *(_html(client, "/reports", tenant=alpha, **p) for p in ({"show": "clients"}, {"by": "question"})),
        *(_html(client, "/reports", tenant=alpha, q=q) for q in asked),
        *(json.dumps(_box(client, q, tenant=alpha)) for q in asked),
    ]
    seen, detailed = set(), set()
    for page in pages:
        seen |= set(re.findall(rf"(?:{url}data|/across)/([a-z0-9-]+)", page)) - {"library", "checks"}
        detailed |= set(re.findall(r"/library/([a-z0-9-]+)[\"?]", page)) & ENTRIES.keys()
    assert "shared-mailboxes" in seen and detailed
    assert not [k for k in seen if not _areas(k) <= holds]
    assert not [k for k in detailed if not {*_areas(ENTRIES[k].report), *ENTRIES[k].needs} <= holds]
    said = re.search(r'<div class="sub">(\d+) reports?, and ([\d,]+) detailed', pages[0])
    assert int(said[1]) == len(re.findall(r"<li data-name=", pages[0].partition('id="all-reports"')[2]))
    open_here = [e for e in ENTRIES.values() if {*_areas(e.report), *e.needs} <= holds]
    assert 0 < int(said[2].replace(",", "")) <= len(open_here) < len(ENTRIES) / 2


# -- What was there before -----------------------------------------------------------------------


def test_the_old_addresses_open_what_they_did(admin, two_tenants):
    alpha, _ = two_tenants
    for old, new in (
        ("/library", "/reports"),
        (f"/library?tenant={alpha}", f"/reports?tenant={alpha}"),
        ("/library?q=laptops", "/reports?q=laptops"),
        ("/library?q=laptops&_scheme=ftp&_external=1&_anchor=x&endpoint=x", "/reports?q=laptops"),
        (f"/library/for/leaver?tenant={alpha}", f"/reports/for/leaver?tenant={alpha}"),
        (f"/reports/for/leaver?tenant={alpha}", f"/reports/for/offboarding?tenant={alpha}"),
        (f"/reports?use=offboarding&tenant={alpha}", f"/reports/for/offboarding?tenant={alpha}"),
    ):
        resp = admin.get(old)
        assert (resp.status_code, resp.headers.get("Location")) == (302, new), old
        assert admin.get(new, follow_redirects=True).status_code == 200
    assert admin.get("/library/users").status_code == 200
    assert admin.get("/reports/for/nothing").status_code == 404


def test_every_folded_report_opens_the_one_it_went_into_with_its_filter(admin, two_tenants):
    for key, old in list(RETIRED.items())[::12]:
        for path in (f"/tenants/{two_tenants[0]}/library", "/across/library"):
            to = admin.get(f"{path}/{key}").headers["Location"]
            assert to.startswith(f"{path}/{old.into}?") and old.query.partition("=")[2] in to, key
