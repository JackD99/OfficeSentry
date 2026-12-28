"""A client's Reports page (static/report-list.js): a subject, Needs somebody or a search narrows the list in place,
Back undoes it, and a phone has one list to pick a subject from."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

ROWS = "els => els.filter(e => e.offsetParent).length"


@pytest.fixture(params=[1366, 390])
def page(request, browser, site):
    server, ids, passwords = site
    context = browser.new_context(reduced_motion="reduce", viewport={"width": request.param, "height": 768})
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.goto(f"{server.url}/tenants/{ids[0]}/data")
    yield page
    context.close()


def _show(page, key: str) -> None:
    if page.locator("[data-pick]").is_visible():
        page.locator("[data-pick]").select_option(key)
    else:
        page.locator(f'[data-show="{key}"]').click()


def _rows(page) -> int:
    return page.locator("#client-reports .list-row").evaluate_all(ROWS)


def test_the_list_narrows_in_place_and_back_undoes_it(page):
    every = _rows(page)
    assert every == int(page.locator('[data-show=""] .n').text_content())
    _show(page, "mailboxes")
    expect(page.get_by_role("heading", name="Mailboxes")).to_be_visible()
    expect(page.get_by_role("heading", name="Admin rights")).to_be_hidden()
    assert _rows(page) == int(page.locator('[data-show="mailboxes"] .n').text_content())
    _show(page, "needs")
    assert _rows(page) == int(page.locator('[data-show="needs"] .n').text_content()) < every
    page.go_back()
    expect(page.get_by_role("heading", name="Admin rights")).to_be_hidden()
    page.go_back()
    expect(page.get_by_role("heading", name="Admin rights")).to_be_visible()
    assert _rows(page) == every


def test_a_search_looks_in_every_subject(page):
    every = _rows(page)
    _show(page, "mailboxes")
    box = page.locator('[data-report-search="client-reports"]')
    box.fill("pim")
    expect(page.locator("#client-reports").get_by_role("link", name="PIM role activations")).to_be_visible()
    assert 0 < _rows(page) < every
    box.fill("zzzz")
    expect(page.locator(".browse-list .no-match")).to_be_visible()
    box.fill("")
    assert _rows(page) == every
