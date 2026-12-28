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
    designs.delete(db, design_id)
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
    return "".join(c.get_attribute("data-id") for c in page.locator("#layout-list > li.layout-card").all())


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
EXPANDED = """() => [...document.querySelectorAll('#layout-list > li.layout-card')].filter(li => {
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


def test_undo_sits_beside_what_just_happened(editor):
    """Moving or removing a block says so with an Undo right there; anything else said takes it away again."""
    opened, stored = editor
    page = opened([_text(n) for n in "ABCD"])
    status, undo = page.locator("#designer-status"), page.locator(".layout-just button")
    expect(undo).to_have_count(0)
    page.click('[data-id="a"] [data-act="down"]')
    expect(page.locator('[data-id="a"] .layout-just')).to_have_text("Moved to 2 of 4. Undo")
    expect(status).to_have_text("Saved. Moved to position 2 of 4.")
    undo.click()
    assert _shown(page) == "abcd"
    assert page.evaluate(FOCUS)[0] == "a"
    expect(undo).to_have_count(0)
    _saved(page)
    assert _order(stored) == "abcd"

    page.click('[data-id="c"] [data-act="close"]')
    expect(page.locator("#layout-list > li").nth(2)).to_have_text("Removed Text. Undo")  # where it was
    expect(status).to_have_text("Saved. Removed Text.")
    undo.click()
    _saved(page)
    assert _order(stored) == "abcd"
    # Undoing the undo is Redo; two steps back are two presses.
    page.click('[data-id="a"] [data-act="down"]')
    page.click('[data-id="d"] [data-act="up"]')
    assert _shown(page) == "badc"
    page.click("#undo")
    page.click("#undo")
    assert _shown(page) == "abcd"


@pytest.mark.parametrize("width", [390, 1366])
def test_a_block_moves_straight_to_a_position(editor, width):
    opened, stored = editor
    twins = [{**_text(n), "settings": {"heading": "Same", "text": n}} for n in "BC"]
    page = opened([_text("A"), *twins, _text("D"), _text("E")])
    _phone(page, width)
    page.click('[data-id="e"] .layout-open')
    pick = page.get_by_label("Position")
    # Two blocks with one name are told apart by number, in the words a drop uses.
    assert pick.locator("option").all_inner_texts() == [
        "1 of 5: before Text (A)",
        "2 of 5: after Text (A)",
        "3 of 5: after Text 2",
        "4 of 5: after Text 3",
        "5 of 5: after Text (D)",
    ]
    pick.focus()
    pick.select_option("1")
    expect(page.locator("#designer-status")).to_have_text("Saved. Moved to position 2 of 5.")
    assert _order(stored) == "aebcd"
    expect(page.get_by_label("Position")).to_be_focused()
    expect(page.get_by_label("Position")).to_have_value("1")
    assert page.evaluate(ESCAPES) == []


def test_a_drop_outside_or_past_the_edge(editor):
    """Letting go outside the layout changes nothing; past the last card, inside it, is the end."""
    opened, stored = editor
    page = opened([_text(n) for n in "ABCD"])
    layout = page.locator(".designer-layout").bounding_box()
    x = _pick_up(page, "a")
    _hover(page, layout["x"] + layout["width"] + 60, layout["y"] + 60)
    expect(page.locator(".layout-marker")).to_be_hidden()
    page.mouse.up()
    assert _shown(page) == "abcd" and page.locator("#undo").is_disabled()
    assert page.locator(".layout-card.dragging").count() == 0

    last = page.locator('[data-id="d"]').bounding_box()
    x = _pick_up(page, "a")
    _hover(page, x, last["y"] + last["height"] + 6)
    expect(page.locator(".layout-marker")).to_have_text("After Text (D), position 4 of 4")
    page.mouse.up()
    expect(page.locator("#designer-status")).to_have_text("Saved. Moved to position 4 of 4.")
    assert _shown(page) == _order(stored) == "bcda"


def test_the_document_follows_the_saved_order(editor, site):
    """The page the PDF is made from has the blocks in the order the editor saved."""
    server, ids, _ = site
    opened, stored = editor
    page = opened([_text(n) for n in "ABCD"])
    page.click('[data-id="d"] .layout-open')
    page.get_by_label("Position").select_option("0")
    expect(page.locator("#designer-status")).to_have_text("Saved. Moved to position 1 of 4.")
    design = page.url.split("?")[0].rsplit("/", 1)[1]
    page.goto(f"{server.url}/tenants/{ids[0]}/designs/{design}")
    drawn = page.locator(".block[id]").evaluate_all("all => all.map(b => b.id.slice(1)).join('')")
    assert drawn == _order(stored) == "dabc"


# -- Phones and tablets ----------------------------------------------------------------------------------------


def _phone(page, width=390):
    page.set_viewport_size({"width": width, "height": 844})
    if width <= 760:  # drawn again with a + between blocks, which moves the page if the test has scrolled it by then
        expect(page.locator(".layout-add").first).to_be_attached()


def test_a_phone_opens_on_the_layout_and_adds_a_block_in_place(editor):
    """The palette used to come first: 1,700 pixels of it before the first block, and as far back after adding."""
    opened, stored = editor
    page = opened([_text(n) for n in "ABCDEF"])
    _phone(page)
    assert page.locator("#layout-list > li.layout-card").first.bounding_box()["y"] < 400
    expect(page.locator(".designer-palette")).to_be_hidden()
    expect(page.locator("#preview")).to_be_hidden()

    here = page.get_by_role("button", name="Add a block after Text (C)")
    here.click()
    chooser = page.locator("#block-chooser")
    expect(chooser).to_contain_text("After Text (C), position 4 of 7")
    page.fill("#palette-search", "secure")
    at = page.evaluate("scrollY")
    page.click("#chooser-close")
    expect(chooser).to_be_hidden()
    expect(here).to_be_focused()  # cancelled: back where it was opened, nothing added
    assert page.evaluate("scrollY") == at and page.locator("#undo").is_disabled()

    here.click()
    expect(page.locator('.palette-item[data-kind="findings"]')).to_be_visible()  # the last search is gone
    page.fill("#palette-search", "secure")
    page.click('.palette-item[data-kind="secure_score"] .palette-title')  # anywhere on the row
    expect(chooser).to_be_hidden()
    _saved(page)
    assert [b["kind"] for b in stored()["blocks"]] == ["text"] * 3 + ["secure_score"] + ["text"] * 3
    new = page.locator("#layout-list > li.layout-card").nth(3)
    expect(new.locator(".layout-open")).to_be_focused()
    box = new.bounding_box()
    assert 0 < box["y"] < 844
    page.get_by_role("button", name="Add block", exact=True).click()
    page.click('.palette-item[data-kind="contact"]')
    _saved(page)
    assert stored()["blocks"][-1]["kind"] == "contact"
    assert page.evaluate(ESCAPES) == []

    page.set_viewport_size({"width": 1366, "height": 900})  # a wide window has the palette beside the layout again
    expect(page.locator(".designer-body > .designer-palette")).to_be_visible()
    expect(page.locator(".layout-add")).to_have_count(0)


@pytest.mark.parametrize("width", [390, 1064])
def test_layout_and_preview_take_turns_and_keep_their_place(editor, width):
    opened, stored = editor
    page = opened([_text(n) for n in "ABCDEFGHIJKLMNOP"])
    _phone(page, width)
    frame = page.frame_locator("#preview")
    page.evaluate("window.scrollTo(0, 500)")
    page.click('[data-show="preview"]')
    expect(page.locator(".designer-layout")).to_be_hidden()
    expect(frame.locator("#ba")).to_be_visible()
    page.evaluate("document.getElementById('preview').contentWindow.scrollTo(0, 300)")
    page.click('[data-show="layout"]')
    expect(page.locator(".designer-layout")).to_be_visible()
    assert page.evaluate("scrollY") == 500
    page.click('[data-show="preview"]')
    assert page.evaluate("document.getElementById('preview').contentWindow.scrollY") == 300
    frame.locator("#bm").click()  # a block in the preview opens its settings in the layout
    expect(page.locator("#f-m-heading")).to_be_visible()
    expect(page.locator('[data-id="m"] .layout-open')).to_be_focused()
    expect(page.locator("#designer-status")).to_be_in_viewport()


# -- What the status says --------------------------------------------------------------------------------------


def test_a_failed_save_can_be_tried_again_and_a_stale_preview_says_so(editor):
    opened, stored = editor
    page = opened([_text("A")])
    page.route(page.url, lambda route: route.fulfill(status=500, body="no"))
    page.locator('[data-id="a"] [data-act="copy"]').click()
    expect(page.locator("#designer-status")).to_contain_text("Couldn't save")
    again = page.locator("#save-again")
    expect(again).to_be_visible()
    assert len(stored()["blocks"]) == 1

    page.unroute(page.url)
    page.route("**/reporting/designs/*/preview*", lambda route: route.fulfill(status=500, body="no"))
    again.click()
    _saved(page)
    expect(again).to_be_hidden()
    assert len(stored()["blocks"]) == 2
    note = page.locator("#preview-note")
    expect(note).to_contain_text("out of date")
    expect(page.frame_locator("#preview").locator("#ba")).to_be_visible()  # the last good one stays

    page.unroute("**/reporting/designs/*/preview*")
    page.click("#preview-again")
    expect(note).to_have_text("Click a block to change it, or point at a figure to hide it")
    assert page.locator(".paper iframe").count() == 1


# -- Hiding what isn't wanted, and two people at once ----------------------------------------------------------


def _figures():
    return {"id": "k", "kind": "kpis", "settings": {"keys": ["secure_score.pct", "mfa.registered_pct"], "per_row": "4"}}


def test_a_figure_is_hidden_from_the_preview_and_comes_back_with_undo(editor):
    opened, stored = editor
    page = opened([_figures(), _text("A")])
    frame = page.frame_locator("#preview")
    change = frame.locator('[data-part="change:secure_score.pct"]')
    change.hover()
    hide = frame.locator(".part-hide")
    expect(hide).to_be_visible()
    hide.click()
    expect(change).to_have_count(0)
    expect(frame.locator('[data-part="change:mfa.registered_pct"]')).to_have_count(1)  # the one beside it stays
    expect(page.locator("#designer-status")).to_have_text("Saved. Hid Secure Score: change since last month.")
    assert stored()["blocks"][0]["hide"] == ["change:secure_score.pct"]
    page.click("#undo")
    expect(change).to_have_count(1)
    _saved(page)
    assert "hide" not in stored()["blocks"][0]


def test_the_same_can_be_done_from_the_blocks_settings(editor):
    """What a phone and a keyboard use: ticks, by group."""
    opened, stored = editor
    page = opened([_figures()])
    page.click('[data-id="k"] .layout-open')
    group = page.locator(".parts", has_text="Change since last month")
    group.locator("summary").click()
    expect(group.locator("summary")).to_contain_text("All shown")
    group.get_by_label("Users with MFA").uncheck()
    expect(group.locator("summary")).to_contain_text("1 of 2 shown")
    _saved(page)
    assert stored()["blocks"][0]["hide"] == ["change:mfa.registered_pct"]
    group.get_by_label("Users with MFA").check()
    expect(group.locator("summary")).to_contain_text("All shown")
    _saved(page)
    assert "hide" not in stored()["blocks"][0]


def test_somebody_elses_change_is_kept_until_told_otherwise(editor, site):
    opened, stored = editor
    page = opened([_text("A")])
    db = connect(site[0].cfg.db_path)
    mine = page.url.rsplit("/", 1)[1]
    designs.save(db, int(mine), {"blocks": [_text("Theirs")]}, user="sam")
    db.close()
    page.click('[data-id="a"] [data-act="copy"]')
    expect(page.locator("#designer-status")).to_contain_text("sam changed this report")
    assert [b["id"] for b in stored()["blocks"]] == ["theirs"]
    page.click("#keep-mine")
    expect(page.locator("#keep-mine")).to_be_hidden()
    _saved(page)
    assert len(stored()["blocks"]) == 2
