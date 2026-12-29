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
    plan = page.locator("#plan .list-row").count()  # pages to plan with, which aren't reports
    assert every - plan == int(page.locator('[data-show=""] .n').text_content())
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
    box, found = page.locator("[data-find-reports] input[type=search]"), page.locator(".reports-found")
    box.fill("pim")
    expect(found.get_by_role("link", name="PIM role activations").first).to_be_visible()
    expect(page.locator("#client-reports")).to_be_hidden()
    box.fill("zzqqxx")
    expect(found).to_contain_text("Nothing matches")
    _show(page, "")  # the menu brings the list back, and so does clearing the box
    expect(box).to_have_value("")
    assert _rows(page) == every
