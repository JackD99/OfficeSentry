"""The lists of every client with 150 of them (web/first_rows.py, static/tables.js): each opens with its first rows, and
searching, sorting, folding and "Show more" work over the rest without leaving the page."""

from __future__ import annotations

import re

import pytest
import screenshots
from playwright.sync_api import expect

from tests.conftest import PASSWORD, make_user

LAPTOP = {"width": 1366, "height": 844}
PHONE = {"width": 390, "height": 844}


@pytest.fixture
def portal(site, cfg, db, connection_id, monkeypatch):
    """150 clients. After ``site``, which stops time before the made-up data works out its dates."""
    from tests import many

    many.seed(db, connection_id, monkeypatch)
    make_user(db, "admin")
    with screenshots.Server(cfg) as server:
        server.beat()
        yield server.url


@pytest.fixture
def opened(browser, portal):
    """Opens a page at a size, failing the test on any script error."""
    contexts, errors = [], []

    def at(path, viewport=LAPTOP):
        context = browser.new_context(viewport=viewport, reduced_motion="reduce")
        contexts.append(context)
        screenshots.sign_in(context, portal, "admin", PASSWORD)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        page.goto(portal + path)
        return page

    yield at
    for context in contexts:
        context.close()
    assert not errors


def test_checks_searches_and_sorts_every_client(opened):
    page = opened("/across/checks?view=squares")
    rows = page.locator("#check-matrix tbody tr")
    expect(rows).to_have_count(25)
    box = page.locator("input[data-filter~='check-matrix']")
    box.click()
    page.keyboard.type("client 14")
    expect(rows).to_have_count(12)  # 14, 114 and 140 to 149
    expect(rows.first).to_contain_text("Client 014")
    expect(box).to_have_value("client 14")
    expect(box).to_be_focused()
    box.fill("nobody at all")
    expect(rows).to_have_count(0)
    expect(page.locator("p.no-rows")).to_have_text("No rows match “nobody at all”.")
    box.fill("")
    expect(rows).to_have_count(25)
    # In order over all of them: the last client, not the last of the first 25.
    sort = page.locator("#check-matrix thead button.sort").first
    sort.click()
    expect(rows).to_have_count(150)
    if page.locator("#check-matrix thead th").first.get_attribute("aria-sort") == "ascending":
        sort.click()
    expect(rows.first).to_contain_text("Client 150")


def test_projects_and_clients_find_a_client_that_is_not_drawn(opened):
    page = opened("/projects")
    expect(page.locator("a.show-every")).to_have_count(1)
    page.locator("input[data-filter]").first.fill("client 150")
    names = page.locator("#projects-table tbody tr:not(.group-head):not(.status-row):visible")
    expect(names.first).to_contain_text("Client 150")
    assert all("Client 150" in text for text in names.all_inner_texts())

    page = opened("/")
    expect(page.locator("tr[data-name*='client 150']")).to_have_count(0)
    page.locator("input[data-filter]").first.fill("client 150")
    expect(page.locator("tr[data-name*='client 150']:visible").first).to_be_visible()
    expect(page.locator("tr[data-name*='client 001']")).to_have_count(0)


def test_todays_folds_stay_open_as_more_of_one_is_asked_for(opened):
    page = opened("/today")
    fold = page.locator(".deadline-group > details", has=page.locator(".show-rest")).first
    name = fold.get_attribute("id")
    fold = page.locator(f"[id='{name}']")
    fold.locator("summary").first.click()
    lines = fold.locator(".ledger-line")
    expect(lines).to_have_count(8)
    fold.get_by_role("link", name="Show 50 more").click()
    expect(lines).to_have_count(58)
    expect(lines.last).to_be_visible()
    assert page.locator(".deadline-group > details[open]").count() == 1
    fold.get_by_role("link", name=re.compile("^Show all")).click()
    expect(lines).to_have_count(150)
    page.go_back()
    expect(lines).to_have_count(58)


@pytest.mark.parametrize(
    "path", ["/today", "/across/checks?view=squares", "/upcoming", "/projects", "/", "/admin/tenants"]
)
def test_a_phone_shows_how_much_there_is_and_scrolls_only_down(opened, path):
    page = opened(path, PHONE)
    rest = page.locator(".show-rest:visible, button.show-all:visible").first
    expect(rest).to_be_attached()
    assert page.evaluate("document.documentElement.scrollWidth <= document.documentElement.clientWidth")


def test_a_phone_keeps_each_kind_of_check_on_its_own_line(opened):
    page = opened("/across/checks?view=squares", PHONE)
    cells = page.locator("#check-matrix tbody tr").first.locator("td:not(:first-child)")
    boxes = [cells.nth(i).bounding_box() for i in range(cells.count())]
    assert len(boxes) > 10
    assert all(below["y"] >= above["y"] + above["height"] - 1 for above, below in zip(boxes, boxes[1:], strict=False))
