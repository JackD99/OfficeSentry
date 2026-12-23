"""The report design editor (static/designer.js): what a number box shows is what the design keeps, and a design
that holds as many blocks as it can says so instead of dropping one."""

from __future__ import annotations

import pytest
import screenshots
from playwright.sync_api import expect

from officesentry.db import connect
from officesentry.reports import designs


@pytest.fixture
def editor(browser, site):
    """(page, the design as stored): the demo admin in the editor of a new design, removed again afterwards so
    the screenshots see the demo as it was."""
    server, _, passwords = site
    db = connect(server.cfg.db_path)
    design_id = designs.create(db, "Editor test", screenshots.ADMIN)
    context = browser.new_context(viewport={"width": 1366, "height": 900}, reduced_motion="reduce")
    screenshots.sign_in(context, server.url, screenshots.ADMIN, passwords[screenshots.ADMIN])
    page = context.new_page()

    def opened(blocks=()):
        designs.save(db, design_id, {"blocks": list(blocks)})
        page.goto(f"{server.url}/reporting/designs/{design_id}")
        return page

    yield opened, lambda: designs.document(designs.get(db, design_id))
    context.close()
    designs.remove(db, design_id)
    db.close()


def _saved(page):
    expect(page.locator("#designer-status")).to_have_text("Saved", timeout=10000)


def test_zero_in_a_number_box_is_saved(editor):
    """Affected items per check says "0 shows only how many are affected": a 0 typed there used to save the
    default (5) while the box still showed 0."""
    opened, stored = editor
    page = opened()
    page.click('button.palette-add[data-add="findings"]')
    box = page.locator('input[id$="-max_rows"]')
    box.fill("0")
    _saved(page)
    assert [b["settings"]["max_rows"] for b in stored()["blocks"]] == [0]

    box.fill("500")  # past the field's end: kept at its most, and the box says so once it's left
    box.press("Tab")
    _saved(page)
    most = next(f.max for f in designs.WIDGETS["findings"].fields if f.key == "max_rows")
    assert [b["settings"]["max_rows"] for b in stored()["blocks"]] == [most]
    assert box.input_value() == str(most)


def test_a_full_design_refuses_another_block(editor):
    opened, stored = editor
    full = [{"id": f"b{n}", "kind": "text", "settings": {"text": f"Block {n}"}} for n in range(designs.MAX_BLOCKS)]
    page = opened(full)
    expect(page.locator("#block-count")).to_have_text(f"{designs.MAX_BLOCKS} blocks, the most a design holds")
    page.click('button.palette-add[data-add="findings"]')
    expect(page.locator("#designer-status")).to_contain_text(f"holds {designs.MAX_BLOCKS} blocks at most")
    assert len(page.locator("#layout-list > li").all()) == designs.MAX_BLOCKS
    assert len(stored()["blocks"]) == designs.MAX_BLOCKS


# -- Dragging, focus and long names ----------------------------------------------------------------------------


def _text(name, width="full"):
    return {"id": name.lower(), "kind": "text", "width": width, "settings": {"heading": name, "text": name}}


def _order(stored):
    return "".join(b["id"] for b in stored()["blocks"])


def _shown(page):
    return "".join(c.get_attribute("data-id") for c in page.locator("#layout-list > li").all())


def _pick_up(page, block):
    grip = page.locator(f'[data-id="{block}"] .layout-grip').bounding_box()
    x, y = grip["x"] + grip["width"] / 2, grip["y"] + grip["height"] / 2
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x, y + 12, steps=3)
    return x


def _hover(page, x, y):
    page.mouse.move(x, y, steps=6)
    page.mouse.move(x, y)  # the browser may still be busy with the last of the steps


@pytest.mark.parametrize("width", [1064, 1440])
@pytest.mark.parametrize("part, expected", [(0.40, "bcadef"), (0.55, "bcdaef"), (0.63, "bcdaef"), (0.76, "bcdaef")])
def test_a_drop_lands_in_the_same_place_from_above_and_below(editor, width, part, expected):
    """The line used to push the cards apart while the place was worked out from them, so letting go at 55% of a
    card's height put the block before it coming from above and after it coming from below."""
    opened, stored = editor
    for start in (-0.1, 1.6):
        page = opened([_text(n) for n in "ABCDEF"])
        page.set_viewport_size({"width": width, "height": 900})
        target = page.locator('[data-id="d"]').bounding_box()
        x = _pick_up(page, "a")
        _hover(page, x, target["y"] + target["height"] * start)
        _hover(page, x, target["y"] + target["height"] * part)
        place = expected.index("a") + 1
        after = expected[place - 2].upper()
        expect(page.locator(".layout-marker")).to_have_text(f"After Text ({after}), position {place} of 6")
        assert page.locator('[data-id="d"]').bounding_box() == target, "the cards moved during the drag"
        page.mouse.up()
        expect(page.locator(".layout-marker")).to_be_hidden()
        assert _shown(page) == expected
        expect(page.locator("#designer-status")).to_have_text(f"Saved. Moved to position {place} of 6.")
        assert _order(stored) == expected
        page.reload()
        assert _shown(page) == expected


def test_drops_at_the_ends_and_among_mixed_heights(editor):
    """An open block, half-width ones and a list taller than the screen; each drop is one step to undo, and one
    back where it started is none."""
    opened, stored = editor
    names = "ABCDEFGHIJKLMN"
    page = opened([_text(n, "half" if n in "CD" else "full") for n in names])
    order = names.lower()
    page.click('[data-id="b"] .layout-open')  # B is open: much taller than the rest
    layout, marker = page.locator(".designer-layout"), page.locator(".layout-marker")

    b = page.locator('[data-id="b"]').bounding_box()
    x = _pick_up(page, "a")
    _hover(page, x, b["y"] + b["height"] * 0.3)
    expect(marker).to_have_text("Stays here, position 1 of 14")
    page.mouse.up()
    expect(marker).to_be_hidden()
    assert _shown(page) == order
    assert page.locator("#undo").is_disabled()
    expect(page.locator("#designer-status")).to_have_text("Saved")

    x = _pick_up(page, "a")
    _hover(page, x, b["y"] + b["height"] * 0.7)
    expect(marker).to_have_text("After Text (B), position 2 of 14")
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")  # the last card is below the fold
    last = page.locator('[data-id="n"]').bounding_box()
    _hover(page, x, last["y"] + last["height"] * 0.9)
    expect(marker).to_have_text("After Text (N), position 14 of 14")
    page.mouse.up()
    assert _shown(page) == order[1:] + "a"

    page.evaluate("window.scrollTo(0, 0)")
    x = _pick_up(page, "c")
    _hover(page, x, layout.bounding_box()["y"] + 5)
    expect(marker).to_have_text("Before Text (B), position 1 of 14")
    page.mouse.up()
    assert _shown(page) == "cbdefghijklmna"
    page.click("#undo")
    assert _shown(page) == order[1:] + "a"
    page.click("#undo")
    assert _shown(page) == order
    assert page.locator("#undo").is_disabled()
    _saved(page)
    assert _order(stored) == order


@pytest.mark.parametrize("inside", [True, False])
def test_cancelling_the_first_drag_keeps_the_instructions(editor, inside):
    opened, stored = editor
    page = opened()
    empty = page.locator("#layout-empty")
    item, box = page.locator(".palette-item").first.bounding_box(), empty.bounding_box()
    page.mouse.move(item["x"] + 60, item["y"] + 12)
    page.mouse.down()
    page.mouse.move(item["x"] + 90, item["y"] + 20, steps=3)
    _hover(page, box["x"] + 60, box["y"] + 20)
    expect(page.locator(".layout-marker")).to_have_text("First block, position 1 of 1")
    if not inside:
        _hover(page, item["x"] + 60, item["y"] + 60)
        expect(page.locator(".layout-marker")).to_be_hidden()
    page.keyboard.press("Escape")
    page.mouse.up()
    expect(page.locator(".layout-marker")).to_be_hidden()
    expect(empty).to_be_visible()
    assert not stored()["blocks"] and page.locator("#undo").is_disabled()


def test_dragging_in_a_blocks_settings_selects_text(editor):
    """Selecting part of a heading used to pick the whole card up instead."""
    opened, stored = editor
    page = opened([_text("Alpha"), _text("Beta")])
    page.click('[data-id="alpha"] .layout-open')
    box = page.locator("#f-alpha-heading").bounding_box()
    page.mouse.move(box["x"] + 40, box["y"] + box["height"] / 2)
    page.mouse.down()
    page.mouse.move(box["x"] + 5, box["y"] + box["height"] / 2, steps=5)
    assert page.locator(".layout-card.dragging").count() == 0
    page.mouse.up()
    assert page.evaluate("() => { const a = document.activeElement; return a.selectionEnd - a.selectionStart; }") > 0


FOCUS = """() => { const a = document.activeElement, li = a.closest('.layout-card');
  return [li ? li.dataset.id : a.id, a.dataset.act || (a.className === 'layout-open' ? 'title' : '')]; }"""
# How many cards say they're open when they aren't, or the other way round.
EXPANDED = """() => [...document.querySelectorAll('#layout-list > li')].filter(li => {
  const says = li.querySelector('.layout-open').getAttribute('aria-expanded') === 'true';
  return says !== !!li.querySelector('.layout-settings'); }).length"""


def test_the_keyboard_keeps_its_place(editor):
    """Moving, removing, undoing and opening a block used to drop the focus to the top of the page, and a moved
    block said it was open when it wasn't."""
    opened, stored = editor
    page = opened([_text(n) for n in "ABCDE"])
    page.locator('[data-id="b"] [data-act="down"]').focus()
    for expected in ("acbde", "acdbe", "acdeb"):
        page.keyboard.press("Enter")
        assert _shown(page) == expected
        assert page.evaluate(FOCUS)[0] == "b"
        assert page.evaluate(EXPANDED) == 0
    assert page.evaluate(FOCUS) == ["b", "title"]  # last now, so there is no Move down to stay on
    expect(page.locator("#designer-status")).to_have_text("Saved. Moved to position 5 of 5.")

    page.keyboard.press("Enter")  # opens it
    assert page.evaluate(FOCUS) == ["b", "title"]
    page.click('[data-id="a"] [data-act="down"]')
    assert _shown(page) == "cadeb"
    assert page.evaluate(EXPANDED) == 0 and page.locator(".layout-settings:visible").count() == 1

    page.locator('[data-id="d"] [data-act="close"]').focus()
    page.keyboard.press("Enter")
    assert page.evaluate(FOCUS) == ["e", "title"]  # the one now in its place
    page.keyboard.press("Control+z")
    assert _shown(page) == "cadeb" and page.evaluate(FOCUS) == ["d", "title"]
    page.keyboard.press("Control+Shift+z")
    assert _shown(page) == "caeb" and page.evaluate(FOCUS) == ["e", "title"]
    page.locator("#undo").focus()
    for _ in range(5):
        page.keyboard.press("Enter")
    assert _shown(page) == "abcde"
    assert page.evaluate(FOCUS)[0] == "redo"  # Undo has nothing left to press

    page = opened([_text("A")])
    page.locator('[data-id="a"] [data-act="close"]').focus()
    page.keyboard.press("Enter")
    assert page.evaluate(FOCUS)[0] == "layout-empty"


LONG = "Quarterly review of identity, licensing and mailbox protection for Northwind Traders International"
# What sticks out of its card or is drawn over a block's name.
ESCAPES = """() => { const out = [];
  document.querySelectorAll('.layout-card, .designs-table').forEach(card => {
    const edge = (card.closest('.card') || card).getBoundingClientRect().right + 1;
    card.querySelectorAll('*').forEach(e => { const r = e.getBoundingClientRect();
      if (r.width && r.right > edge)
        out.push([card.dataset.id || card.id || 'list', e.tagName, e.className].join(' ')); });
    const open = card.querySelector('.layout-open'), buttons = card.querySelector('.layout-actions');
    if (open && buttons) { const a = open.getBoundingClientRect(), b = buttons.getBoundingClientRect();
      if (a.right > b.left + 1 && a.bottom > b.top + 1) out.push(card.dataset.id + ': name under the buttons'); } });
  if (document.documentElement.scrollWidth > innerWidth) out.push('the page scrolls sideways');
  return out; }"""


def test_long_names_stay_inside_their_cards(editor):
    opened, stored = editor
    odd = {**_text("Odd", "half"), "settings": {"heading": "Protectionandlicensing" * 5, "text": "x"}}
    page = opened(
        [{**_text(n, w), "settings": {"heading": LONG, "text": "x"}} for n, w in (("A", "full"), ("B", "half"))] + [odd]
    )
    page.fill("#design-name", LONG)
    _saved(page)
    page.click('[data-id="b"] .layout-open')
    for width in (320, 360, 390, 760, 1064, 1180, 1440):
        page.set_viewport_size({"width": width, "height": 900})
        assert page.evaluate(ESCAPES) == [], f"at {width} px"
        assert page.locator('[data-id="a"] .layout-sub').evaluate("e => e.scrollWidth <= e.clientWidth"), (
            f"cut at {width} px"
        )
    # Two copies of one block are told apart by number when they're set to the same.
    assert page.get_by_role("button", name="Move down: Text 1").count() == 1
    assert page.get_by_role("button", name="Move down: Text 2").count() == 1


def test_a_clients_custom_reports_fit_a_small_phone(editor, site):
    server, ids, _ = site
    opened, stored = editor
    page = opened()
    page.fill("#design-name", LONG)
    _saved(page)
    page.goto(f"{server.url}/tenants/{ids[0]}/designs")
    assert page.locator(".designs-table").count() == 1
    for width in (320, 360, 390):
        page.set_viewport_size({"width": width, "height": 800})
        assert page.evaluate(ESCAPES) == [], f"at {width} px"
