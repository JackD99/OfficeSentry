"""A very long table's first rows (reports/views.py PAGE_ROWS, static/tables.js), on the first demo client's
Findings with the limit turned down."""

from __future__ import annotations

import re

import pytest
import screenshots
from playwright.sync_api import expect

LIMIT = 12


@pytest.fixture
def findings(browser, site, monkeypatch):
    """The demo admin on the first client's Findings, showing LIMIT rows a table."""
    from officesentry.reports import views

    monkeypatch.setattr(views, "PAGE_ROWS", LIMIT)
    server, ids, passwords = site
    context = browser.new_context(viewport={"width": 1366, "height": 768}, reduced_motion="reduce")
    context.grant_permissions(["clipboard-read", "clipboard-write"], origin=server.url)
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    page.goto(f"{server.url}/tenants/{ids[0]}/findings?list=1")
    yield page
    context.close()


def _rows(page):
    return page.locator("section.table-card").first.locator("tbody tr:not(.group-head):not(.row-note)")


def _total(page) -> int:
    return int(page.locator("section.table-card h2 .count-badge").first.inner_text())


def test_show_them_all_draws_every_row_in_place(findings):
    total = _total(findings)
    assert _rows(findings).count() == LIMIT < total
    findings.locator("a.show-every").first.click()
    expect(_rows(findings)).to_have_count(total)
    assert findings.url.endswith("?list=1&rows=tbl-open-findings%3Aall")
    findings.go_back()
    expect(_rows(findings)).to_have_count(LIMIT)


def test_a_search_covers_the_rows_not_drawn_yet_and_keeps_the_cursor(findings):
    total = _total(findings)
    first = _rows(findings).evaluate_all("rows => rows.map(r => r.dataset.key)")
    findings.locator("a.show-every").first.click()
    expect(_rows(findings)).to_have_count(total)
    names = _rows(findings).evaluate_all(
        "rows => rows.map(r => [r.dataset.key, (r.cells[1].querySelector('.row-open') || r.cells[1]).innerText.trim()])"
    )
    word = next(name for key, name in names if key not in first and name).lower()
    findings.go_back()
    expect(_rows(findings)).to_have_count(LIMIT)

    findings.locator("input[data-filter]").first.click()
    findings.keyboard.type(word)
    expect(findings.locator("section.table-card h2 .count-badge").first).to_contain_text(f" of {total}")
    box = findings.locator("input[data-filter]").first
    expect(box).to_have_value(word)
    expect(box).to_be_focused()
    assert findings.locator("tbody tr:not(.group-head):not(.row-note):visible").count() >= 1


def test_a_groups_more_link_and_a_link_to_a_group_go_to_it(findings):
    more = findings.locator("tr.row-note a[href*='%3Aall']").last
    group = more.get_attribute("href").split("#")[1]
    more.click()
    expect(findings.locator("a.show-every")).to_have_count(0)
    expect(findings.locator(f"[id='{group}']")).to_be_in_viewport()


def test_a_link_to_a_row_a_phone_hides_shows_it(browser, site):
    """As from an account looked over after a break-in to one client's match (ticketing.html)."""
    server, _, passwords = site
    context = browser.new_context(viewport={"width": 390, "height": 844}, reduced_motion="reduce")
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()
    rows = "".join(f'<tr id="client-9{n:02}"><td>Client {n}</td></tr>' for n in range(40))

    def with_a_long_table(route):
        answer = route.fetch()
        table = f'<table class="stack-sm"><tbody>{rows}</tbody></table></main>'
        route.fulfill(response=answer, body=answer.text().replace("</main>", table))

    page.route("**/admin/autotask", with_a_long_table)
    page.goto(f"{server.url}/admin/autotask")
    expect(page.locator("#client-930")).to_be_hidden()
    page.goto("about:blank")
    page.goto(f"{server.url}/admin/autotask#client-930")
    expect(page.locator("#client-930")).to_be_in_viewport()
    context.close()


def test_copy_takes_every_row_not_only_those_drawn(findings):
    button = findings.locator("button[data-copy-rows]").first
    total = _total(findings)
    button.click()
    expect(button).to_have_text(re.compile(rf"^Copied {total} rows, \d+ columns$"))
    assert findings.evaluate("navigator.clipboard.readText()").count("\n") == total
    assert _rows(findings).count() == LIMIT  # the page is as it was
