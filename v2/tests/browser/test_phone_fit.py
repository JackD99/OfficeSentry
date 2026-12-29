"""Long text and row actions stay inside their card, and a field reached with Tab isn't behind the buttons."""

import time

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry.db import connect, utcnow

OVER = """() => [...document.querySelectorAll('main .card, main .answer-main, main .note-list, main td')]
  .filter(e => e.clientWidth > 40 && e.scrollWidth - e.clientWidth > 1 && !e.closest('.table-scroll, .scroll-x'))
  .map(e => e.className + ': ' + e.textContent.trim().slice(0, 60))"""
WIDE = "document.documentElement.scrollWidth > window.innerWidth"


@pytest.fixture
def page(browser, site):
    server, _, passwords = site
    context = browser.new_context(viewport={"width": 390, "height": 844})
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    yield context.new_page()
    context.close()


@pytest.fixture
def db(site):
    conn = connect(site[0].cfg.db_path)
    yield conn
    conn.close()


def test_a_long_activity_detail_is_readable_to_its_last_character(page, site, db):
    long = "x" * 598 + " END"
    entries = ("short", long, "/sites/finance/" + "a-long-folder-name/" * 20 + "last.xlsx")
    with db:
        db.executemany(
            "INSERT INTO audit_log (ts, username, action, detail) VALUES (?, 'fit', 'fit_test', ?)",
            [(utcnow(), text) for text in entries],
        )
    try:
        for width in (320, 390, 1064, 1440, 2130):
            page.set_viewport_size({"width": width, "height": 844})
            page.goto(f"{site[0].url}/admin/activity?action=fit_test")
            assert not page.evaluate(WIDE) and not page.evaluate(OVER), width
            row = page.locator(".more-text", has_text="xxx")
            full = row.locator("div")
            expect(full).to_be_hidden()
            row.locator("summary").focus()
            page.keyboard.press("Enter")
            expect(full).to_have_text(long)
            assert not page.evaluate(WIDE) and not page.evaluate(OVER), width
            assert page.evaluate(
                "e => { const c = e.closest('.card').getBoundingClientRect(), r = document.createRange();"
                " r.selectNodeContents(e); return r.getBoundingClientRect().right <= c.right }",
                full.element_handle(),
            )
    finally:
        with db:
            db.execute("DELETE FROM audit_log WHERE action = 'fit_test'")


def test_month_end_notes_keep_their_remove_button_in_the_card(page, site, db):
    server, ids, _ = site
    page.goto(f"{server.url}/reporting")
    period = page.url.rstrip("/").rsplit("/", 1)[-1]
    url = f"{server.url}/reporting/{period}/{ids[0]}/evidence"
    page.goto(url)
    rule = page.locator(".review-check").first.get_attribute("data-item").removeprefix("check:")
    notes = (("staff", "Short"), ("client", "First line\nand a second, longer line of words"), ("staff", "Z" * 180))
    with db:
        db.executemany(
            "INSERT INTO finding_notes (tenant_id, rule_key, body, visibility, created_by, created_at)"
            " VALUES (?, ?, ?, ?, 'fit', ?)",
            [(ids[0], rule, body, who, utcnow()) for who, body in notes],
        )
    try:
        for width in (320, 360, 390):
            page.set_viewport_size({"width": width, "height": 844})
            page.goto(url)
            items = page.locator(f"#check-{rule} .note-list li")
            assert items.count() == len(notes)
            for item in items.all():
                box, button = item.bounding_box(), item.get_by_role("button", name="Remove note").bounding_box()
                assert button["x"] >= box["x"] and button["x"] + button["width"] <= box["x"] + box["width"], width
                assert button["y"] + button["height"] <= box["y"] + box["height"] + 1
            assert not page.evaluate(WIDE)
    finally:
        with db:
            db.execute("DELETE FROM finding_notes WHERE created_by = 'fit'")


@pytest.mark.parametrize("scheme", ["insurance", "supplier", "cyber-essentials"])
def test_an_evidence_pack_fits_a_small_phone(page, site, scheme):
    page.set_viewport_size({"width": 320, "height": 700})
    page.goto(f"{site[0].url}/tenants/{site[1][0]}/evidence/{scheme}")
    assert not page.evaluate(OVER) and not page.evaluate(WIDE)


@pytest.mark.parametrize("height", [844, 420])  # 420: about what's left with a phone's keyboard up
def test_tab_never_leaves_a_field_behind_the_buttons(page, site, height):
    page.set_viewport_size({"width": 390, "height": height})
    page.goto(f"{site[0].url}/tenants/{site[1][0]}/schedules/new")
    seen = 0
    for _ in range(80):
        page.keyboard.press("Tab")
        hidden = page.evaluate(
            """() => { const e = document.activeElement, bar = document.querySelector('.sticky-actions');
              if (!e.closest('#schedule-form') || bar.contains(e)) return null;
              const a = e.getBoundingClientRect(), b = bar.getBoundingClientRect();
              return a.bottom > b.top && a.top < b.bottom ? e.name || e.outerHTML.slice(0, 80) : ''; }"""
        )
        assert not hidden
        seen += hidden is not None
    assert seen > 10


def test_the_open_tab_is_in_place_after_the_fonts_arrive(page, site):
    """The strip is first placed in the fallback font, whose tabs have other widths, then again in the real one."""

    def late(route):
        time.sleep(0.4)
        route.continue_()

    page.route("**/*.woff2", late)
    assert page.goto(f"{site[0].url}/tenants/{site[1][0]}/data/sharepoint-storage").status == 200
    page.wait_for_load_state("networkidle")
    page.evaluate("document.fonts.ready")
    at, meant = page.evaluate("""() => {
      const a = document.querySelector('.tabs a.active'), bar = a.parentNode, at = bar.scrollLeft;
      bar.scrollLeft = a.offsetLeft - (bar.clientWidth - a.offsetWidth) / 2;
      return [at, bar.scrollLeft]; }""")
    assert meant > 0 and abs(at - meant) < 1, (at, meant)
