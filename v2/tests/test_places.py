"""The places work is listed (web/places.py): what each role finds in the menu, the links between a place's pages with
how much is waiting on each, and that no page lost its address when they were put together."""

from __future__ import annotations

import csv
import html
import io
import re

import pytest
from flask import g

from officesentry import home, permissions, projects, roles, sso, store, tenant_groups
from officesentry.db import connect
from officesentry.reports import precomputed
from officesentry.web import places
from tests import test_old_findings as old
from tests import test_renewals as rn
from tests.conftest import login as sign_in
from tests.conftest import make_user
from tests.test_month_end import PERIOD, _plan
from tests.test_my_work import _finding
from tests.test_roles import role_user

STAFF = [t.key for t in permissions.TEMPLATES if t.kind != permissions.CLIENT]
VIEWS = {v.endpoint: v for p in places.PLACES for v in p.views}

# One piece of each kind of work: the page that lists it, and what's on that page when it does.
WORK = {
    "a job handed to you": ("/my-work", "person7@"),
    "an old finding to decide on": ("/across/old-findings", "Accounts nobody uses are still switched on"),
    "a change in the last week": ("/changes", "Alpha Ltd"),
    "a date coming up": ("/upcoming", "Business Premium renews"),
    "a renewal to prepare": ("/renewals", "Business Premium"),
    "something Microsoft is changing": ("/microsoft-changes", "Text"),
    "a client to plan with": ("/clients", "Alpha Ltd"),
    "a project to propose": ("/projects", "Identity"),
    "a review for the month": ("/reporting", "Alpha Ltd"),
}


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def text(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


def nav(page: str) -> str:
    """The phone's menu, which lists every entry."""
    listed = page[page.index('<nav class="nav" aria-label="Main"') :]
    return listed[: listed.index("</nav>")]


def row(page: str) -> dict[str, tuple[str, str]]:
    """The links between a place's pages: each address, with its name and how many are waiting."""
    found = re.search(r'<nav class="tab-pages places"[^>]*>(.*?)</nav>', page, re.S)
    out = {}
    for href, inside in re.findall(r'<a href="([^"]+)"[^>]*>(.*?)</a>', found[1] if found else "", re.S):
        count = re.search(r'<span class="n"[^>]*>([\d,]+)</span>', inside)
        name = re.sub(r"<span.*", "", inside, flags=re.S)
        out[href] = (html.unescape(name).strip(), count[1] if count else "")
    return out


def choices(page: str) -> dict[str, tuple[str, str]]:
    """The pages that share the open tab, the same way."""
    found = re.search(r'<nav class="strip tab-choices"[^>]*>(.*?)</nav>', page, re.S)
    inside = found[1].replace('<a class="pick-one" href', "<a href") if found else ""
    return row(f'<nav class="tab-pages places">{inside}</nav>')


def links(part: str) -> list[str]:
    return [h for h in re.findall(r'<a [^>]*?href="(/[^"#]*)"', part)]


@pytest.fixture
def busy(db, client, two_tenants):
    """Alpha with one piece of every kind of work, and Bravo with nothing."""
    alpha, _ = two_tenants
    rn.collect(db, alpha)
    old.add(db, alpha)
    make_user(db, "boss", all_tenants=True)
    login(client, "boss")
    _plan(client, [alpha])
    for t in two_tenants:
        precomputed.refresh(db, store.get_tenant(db, t))
    return alpha


# -- Every kind of work, for every role --------------------------------------------------------------------------


@pytest.mark.parametrize("key", STAFF)
def test_each_kind_of_work_is_two_presses_from_the_menu(app, client, db, busy, key):
    role = roles.by_key(db, key)
    _finding(db, busy, role_user(db, "walker", key, all_tenants=True), n=7)
    login(client, "walker")
    reached = {}
    start = client.get("/home", follow_redirects=True)
    for first in links(nav(text(start))):
        resp = client.get(first, follow_redirects=True)
        assert resp.status_code == 200, f"{key} is shown {first} in the menu, which refuses them"
        page = reached[first] = resp.get_data(as_text=True)
        for second in row(page):
            resp = client.get(second, follow_redirects=True)
            assert resp.status_code == 200, f"{key} is shown {second} on {first}, which refuses them"
            reached[second] = resp.get_data(as_text=True)
            for third in choices(reached[second]):  # the pages that share a tab
                resp = client.get(third, follow_redirects=True)
                assert resp.status_code == 200, f"{key} is shown {third} on {second}, which refuses them"
                reached[third] = resp.get_data(as_text=True)
    for work, (url, shows) in WORK.items():
        may = client.get(url, follow_redirects=True).status_code == 200
        assert (url in reached) == may, f"{key}: {work}"
        if may and url != "/my-work":
            assert shows in reached[url].split("<main")[1], f"{key} doesn't see {work} on {url}"
    if "findings.view" in role.capabilities:
        assert "person7@" in reached["/my-work"]


def test_the_menu_across_the_top_is_at_most_four_entries_and_client_accounts_none(app, client, db, busy):
    for key in STAFF:
        role_user(db, f"u-{key}", key, all_tenants=True)
        login(client, f"u-{key}")
        first = text(client.get("/home", follow_redirects=True))
        bar = first[first.index('<nav class="nav bar-nav"') :]
        bar = links(bar[: bar.index("</nav>")])
        # Today, Planning, Clients and Reports, with Settings (an icon there) for whoever opens it
        assert len([b for b in set(bar) if b != "/search" and not b.startswith("/admin")]) <= 4, (key, bar)
    make_user(db, "customer", role="client", tenants=[busy])
    login(client, "customer")
    page = text(client.get("/", follow_redirects=True))
    assert "tab-pages places" not in page and "Planning" not in page and "/my-work" not in page


def test_no_page_lost_its_address(client, db, busy):
    """Bookmarks, emails and saved home pages keep working: the address answers itself, and doesn't send people on."""
    login(client, "boss")
    pages = [
        "/today",
        "/clients",
        "/helpdesk",
        "/my-work",
        "/my-work/team",
        "/across/old-findings",
        "/changes",
        "/changes?days=30",
        "/upcoming",
        "/upcoming.csv",
        "/renewals",
        "/microsoft-changes",
        "/microsoft-changes/text-codes",
        "/projects",
        "/projects?status=suggested",
        "/projects.csv",
        f"/reporting/{PERIOD}",
        "/reporting/plans",
        "/reporting/designs",
        "/reports",
        "/emails",
        "/seats",
    ]
    assert {url: client.get(url).status_code for url in pages} == dict.fromkeys(pages, 200)
    assert client.get("/reporting").headers["Location"].endswith(f"/reporting/{PERIOD}")
    for key in (home.TODAY, home.CLIENTS):
        db.execute("UPDATE users SET home = ? WHERE username = 'boss'", (key,))
        assert client.get("/home").headers["Location"].endswith(f"/{key}")


# -- The links between a place's pages ---------------------------------------------------------------------------


def test_a_link_says_how_many_as_its_page_does(client, db, busy):
    boss = db.execute("SELECT id FROM users WHERE username = 'boss'").fetchone()[0]
    _finding(db, busy, boss, n=1)
    _finding(db, busy, boss, rule="legacy_auth_blocked", n=2)
    precomputed.refresh(db, store.get_tenant(db, busy))
    login(client, "boss")
    today = row(text(client.get("/today")))
    assert [name for name, _ in today.values()] == ["Today", "My work", "Old findings", "What changed"]
    assert today["/my-work"][1] == "2" and today["/today"][1] == today["/changes"][1] == ""
    assert "2 jobs" in text(client.get("/my-work"))
    asked = text(client.get("/across/old-findings"))
    assert today["/across/old-findings"][1] and f"{today['/across/old-findings'][1]} " in asked
    soon = row(text(client.get("/upcoming")))
    assert soon["/upcoming"] == ("Coming up", "1")
    assert choices(text(client.get("/upcoming")))["/renewals"] == ("Renewals", "1")
    assert ", 1 to prepare." in text(client.get("/renewals"))
    propose = projects.pipeline(db, db.execute("SELECT * FROM tenants").fetchall()).count("", "suggested")
    plans = row(text(client.get("/projects")))
    assert {name: n for name, n in plans.values()} == {
        "Coming up": "1",
        "To propose": str(propose),
        "To send": "1",
        "Seats to bill": "",
    }
    assert propose and f'Suggested <span class="n">{propose}</span>' in text(client.get("/projects"))


def test_a_count_waits_for_the_worker_rather_than_say_too_few(app, client, db, busy, two_tenants):
    login(client, "boss")
    assert choices(text(client.get("/clients")))["/projects"][1]
    db.execute("DELETE FROM summary_cache")
    db.execute("DELETE FROM tasks")
    with app.test_request_context("/"):
        g.db = connect(app.extensions["officesentry.config"].db_path)
        g.user = db.execute("SELECT * FROM users WHERE username = 'boss'").fetchone()
        # An old finding is only read against projects somebody has taken up, and nobody has.
        assert VIEWS["old_findings.index"].waiting() == (1, "1 decision to make about old findings")
        projects.set_status(db, busy, "identity", "agreed", "", "boss")
        g.pop("to_decide")
        for endpoint in ("projects.index", "renewals.index", "old_findings.index"):
            assert VIEWS[endpoint].waiting() is None, endpoint
        assert VIEWS["reporting.index"].waiting() == (1, "1 review still needs a look")  # needs no rows
    # Nothing was worked out while the page waited: the worker was asked, once for each client.
    assert db.execute("SELECT COUNT(*) FROM summary_cache").fetchone()[0] == 0
    asked = db.execute("SELECT kind, tenant_id FROM tasks ORDER BY tenant_id").fetchall()
    assert [tuple(t) for t in asked] == [("precompute", t) for t in two_tenants]


def test_a_place_with_one_page_goes_by_that_pages_name(client, db, busy):
    role_user(db, "desk", "first_line", all_tenants=True)
    login(client, "desk")
    page = text(client.get("/my-work"))
    assert [name for name, _ in row(page).values()] == ["Helpdesk", "My work", "What changed"]
    assert ">Helpdesk<" in nav(page) and "Planning" not in nav(page) and "Coming up" not in nav(page)
    # Somebody who has only one of a place's pages sees that page's name, and no row of links with one in it.
    sales = roles.create(
        db, "boss", "Sales", "", permissions.STAFF, permissions.ALL_CLIENTS, ["clients.compare", "projects.view"]
    )
    uid = make_user(db, "seller", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (sales, uid))
    login(client, "seller")
    page = text(client.get("/projects"))
    assert ">Projects<" in nav(page) and "Planning" not in page


# -- The group that's chosen -------------------------------------------------------------------------------------


@pytest.fixture
def groups(db, busy, two_tenants):
    """Gold has Alpha, with all the work, and Silver has Bravo, with none but one job."""
    ids = {}
    for name, tenant_id in (("Gold", two_tenants[0]), ("Silver", two_tenants[1])):
        ids[name] = tenant_groups.create(db, {"name": name, "category": "Tier", "description": ""}, "test")
        tenant_groups.set_members(db, ids[name], [tenant_id])
    return ids


def test_coming_up_projects_and_my_work_follow_the_group(client, db, busy, two_tenants, groups):
    boss = db.execute("SELECT id FROM users WHERE username = 'boss'").fetchone()[0]
    _finding(db, busy, boss, n=1)
    _finding(db, busy, boss, rule="legacy_auth_blocked", n=2)
    _finding(db, two_tenants[1], boss, n=3)
    login(client, "boss")
    assert "Business Premium renews" in text(client.get("/upcoming"))
    client.get(f"/upcoming?group={groups['Silver']}")

    soon = text(client.get("/upcoming")).split("<main")[1]
    assert "Business Premium renews" not in soon and "across 1 client in Silver" in soon and 'id="group-pick"' in soon
    work = text(client.get("/projects")).split("<main")[1]
    assert "Alpha Ltd" not in work and 'id="group-pick"' in work
    mine = text(client.get("/my-work")).split("<main")[1]
    assert "person3@" in mine and "person1@" not in mine
    assert "2 more jobs handed to you are at clients outside Silver" in mine
    assert row(text(client.get("/today")))["/my-work"][1] == "1"
    for url in ("/upcoming.csv", "/projects.csv"):
        resp = client.get(url)
        assert "Alpha Ltd" not in resp.get_data(as_text=True)
        assert "silver" in resp.headers["Content-Disposition"].lower(), url

    client.get(f"/projects?group={groups['Gold']}")
    rows = list(csv.reader(io.StringIO(client.get("/projects.csv").get_data(as_text=True).lstrip("﻿"))))
    assert {r[0] for r in rows[1:]} == {"Alpha Ltd"}
    client.get("/my-work?group=all")
    assert "outside" not in text(client.get("/my-work")).split("<main")[1].split("</main>")[0]
    assert row(text(client.get("/today")))["/my-work"][1] == "3"


def test_a_group_never_shows_a_client_they_were_not_given(client, db, busy, two_tenants, groups):
    make_user(db, "ben", role="analyst", tenants=[two_tenants[1]])
    login(client, "ben")
    for url in ("/upcoming", "/projects", "/my-work", "/upcoming.csv", "/projects.csv"):
        client.get(f"{url}?group={groups['Gold']}")
        assert "Alpha Ltd" not in client.get(url, follow_redirects=True).get_data(as_text=True), url


def test_a_count_is_for_the_clients_its_own_page_lists(client, db, busy):
    """What somebody lost at a client is asked of the page that's counted, not of the page the link is on."""
    role_user(db, "ann", "account_manager", all_tenants=True)
    person = db.execute("SELECT * FROM users WHERE username = 'ann'").fetchone()
    _finding(db, busy, person["id"], n=1)
    precomputed.refresh(db, store.get_tenant(db, busy))

    def counts():
        login(client, "ann")
        shown = [text(client.get(url)) for url in ("/today", "/upcoming", "/clients", "/emails")]
        pages = [part for page in shown for part in (row(page), choices(page))]
        counted = {url: n for page in pages for url, (_, n) in page.items()}
        return {url: counted.get(url, "") for url in listed}  # a tab's own figure is its pages' together

    listed = ("/across/old-findings", "/projects", "/renewals", "/reporting", "/my-work")

    def without(*keys):
        roles.set_overrides(db, "boss", person, [roles.Override(key, busy, False) for key in keys])
        return counts()

    before = counts()
    assert all(before[url] for url in listed), before
    for key, url in (("projects.view", "/projects"), ("billing.view", "/renewals"), ("month_end.review", "/reporting")):
        assert without(key) == before | {url: ""}, key
    # And a page that needs more than My work does takes nothing off what My work has.
    after = without("reports.tenant")
    assert after["/my-work"] == before["/my-work"] and after["/renewals"] == ""
    assert "Alpha Ltd" in text(client.get("/projects")) and after["/projects"] == before["/projects"]


# -- My work and reviews, and where people start -----------------------------------------------------------------


def test_my_work_mentions_the_reviews_given_to_you(client, db, busy):
    role_user(db, "ann", "account_manager", all_tenants=True)
    login(client, "ann")
    assert "are yours" not in text(client.get("/my-work")) and "is yours" not in text(client.get("/my-work"))
    db.execute(
        "INSERT INTO report_reviews (tenant_id, period, state, reviewer, updated_at)"
        " VALUES (?, ?, 'in_review', 'ann', '')",
        (busy, PERIOD),
    )
    page = text(client.get("/my-work"))
    assert "1 review for" in page and f'href="/reporting/{PERIOD}?show=mine"' in page
    assert "Alpha Ltd" in text(client.get(f"/reporting/{PERIOD}?show=mine"))
    login(client, "boss")
    assert "is yours" not in text(client.get("/my-work"))


def test_new_account_managers_start_on_what_to_propose(client, db, busy):
    login(client, "boss")
    for name, key in (("am", "account_manager"), ("tech", "second_line")):
        role = roles.by_key(db, key)
        client.post(
            "/admin/users", data={"username": name, "password": "Correct-horse-battery-1", "role": str(role.id)}
        )
    # The same when their Microsoft sign-in makes the account.
    for name, role in (
        ("am@msp.example", "AccountManager"),
        ("tech@msp.example", "Analyst"),
    ):
        identity = sso.Identity(oid=name, tid="t", upn=name, name="", email=None, roles=(role,))
        sso.account_for(db, identity, {})
    homes = dict(db.execute("SELECT username, home FROM users WHERE username <> 'boss'").fetchall())
    assert homes == {"am": "clients", "tech": "today", "am@msp.example": "clients", "tech@msp.example": "today"}
