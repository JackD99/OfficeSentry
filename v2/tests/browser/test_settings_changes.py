"""Long settings forms in a real browser: the bar that appears after an edit, edits kept when the server says no, the
way back to a field from the page that asks first, and what differs in a client's portal."""

import pytest
from playwright.sync_api import expect

from .test_pages import _axe, _check_width

LAYOUTS = ("Compact", "Modern")


def _open_fold(page, field: str) -> None:
    """Open the folded part a field is in, by its line, the way a person would."""
    page.locator("details.fold", has=page.locator(field)).locator("> summary").click()


@pytest.mark.parametrize("viewport", ["laptop", "phone"])
def test_the_save_bar_only_shows_after_an_edit(site, contexts, viewport):
    server, _, _ = site
    page = contexts("demo", viewport, "light").new_page()
    page.goto(server.url + "/admin/retention")
    save = page.get_by_role("button", name="Save for all clients")
    undo = page.get_by_role("button", name="Undo changes")
    assert not undo.is_visible() and not page.locator(".change-bar").count()
    box = page.locator("#keep_daily")
    assert not box.is_visible()  # folded away until it's wanted
    _open_fold(page, "#keep_daily")
    was = box.input_value()
    box.fill("90")
    assert page.locator(".change-count").inner_text() == "1 change not saved"
    seen = save.bounding_box()
    assert seen["y"] + seen["height"] <= page.viewport_size["height"]  # in view though the form is long
    assert "Nothing from before" in page.locator("#keep_daily-back").inner_text()
    if viewport == "laptop":
        assert not _axe(page)
    assert not _check_width(page)
    # The last field isn't hidden under the bar when it's reached.
    _open_fold(page, "#issued_days")
    page.locator("#issued_days").focus()
    field, bar = page.locator("#issued_days").bounding_box(), page.locator(".change-bar").bounding_box()
    assert field["y"] + field["height"] <= bar["y"]
    undo.click()
    expect(undo).to_be_hidden()  # a moment after the form is put back
    assert box.input_value() == was
    page.close()


def test_the_date_follows_the_number(site, contexts):
    server, _, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + "/admin/retention")
    _open_fold(page, "#history_audit_years")
    line = page.locator("#history_audit_years-back")
    before = line.inner_text()
    page.locator("#history_audit_years").fill("2")
    assert line.inner_text() != before and line.inner_text().endswith("is kept.")
    page.locator('[name="history_audit_years_forever"]').check()
    assert line.inner_text() == "Nothing is ever deleted."
    page.close()


def test_a_refused_period_keeps_every_edit(site, contexts):
    server, _, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + "/admin/retention")
    _open_fold(page, "#keep_daily")
    _open_fold(page, "#history_audit_years")
    page.locator("#keep_daily").fill("45")
    page.locator("#history_audit_years").fill("0")
    page.evaluate("document.querySelector('form[data-changes]').noValidate = true")
    page.get_by_role("button", name="Save for all clients").click()
    page.get_by_text("Not saved.", exact=True).wait_for()
    assert page.locator("#keep_daily").input_value() == "45"
    assert page.locator("#history_audit_years").evaluate("el => el === document.activeElement")
    assert page.locator("#k-history_audit_years .field-error").is_visible()
    page.get_by_role("button", name="Undo changes").click()
    page.wait_for_function("() => document.querySelector('#keep_daily').value !== '45'")
    page.close()


def test_a_webhook_address_isnt_kept_in_the_browser(site, contexts):
    server, _, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + "/admin/alerts")
    address = page.locator("form[data-changes] input[type=url]").first
    address.fill("https://example.com/hook/not-a-real-one")
    assert page.locator(".change-count").first.inner_text() == "1 change not saved"  # it still counts as a change
    # Sending the form keeps what was typed for a page that says no. Stop it there, so nothing is saved.
    page.evaluate("addEventListener('submit', e => e.preventDefault())")
    address.evaluate("el => el.form.requestSubmit()")
    kept = page.evaluate("sessionStorage.getItem('settings-typed')")
    assert "min_severity" in kept
    assert "not-a-real-one" not in kept
    page.close()


def test_the_portal_marks_what_differs(site, contexts):
    server, ids, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + f"/tenants/{ids[0]}/client-portal")
    only = page.get_by_role("button", name="Show only what differs")
    assert not only.is_visible()
    group = page.locator("#portal-form details", has_text="Sign-in and MFA").first
    counted = group.locator("[data-count]")
    before = counted.inner_text()
    group.locator("summary").click()
    group.locator('input[name="reports"]:not(:checked)').first.check()
    assert counted.inner_text() != before
    only.click()
    assert page.locator("#portal-form label.choice:visible:has(input[data-usual])").count() == 1
    assert not _axe(page)
    page.close()


def test_a_role_is_compared_as_it_is_ticked(site, contexts):
    server, _, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + "/admin/roles")
    page.get_by_role("link", name="Second line").first.click()
    page.locator("#compare-same").wait_for()
    assert not page.locator("#compare-lists").is_visible()
    files = page.get_by_label("Download files")
    files.uncheck()
    assert "Download files" in page.locator("#compare-less").inner_text()
    assert page.locator("#compare-more").inner_text() == "Nothing more"
    page.locator("#compare-with").select_option(label="First line")
    assert page.locator("#compare-more").inner_text() != "Nothing more"
    assert not _axe(page)
    page.close()


def test_the_branding_preview_follows_the_form(site, contexts):
    server, _, _ = site
    page = contexts("demo", "laptop", "light").new_page()
    page.goto(server.url + "/admin/branding")
    page.locator('#brand-form [name="name"]').fill("Larch Support")
    assert "Larch Support" in page.locator('[data-preview="report"]').text_content()
    assert not page.locator('[data-preview="email"]').is_visible()
    page.locator('#preview-pick input[value="email"]').check(force=True)
    assert page.locator('[data-preview="email"]').is_visible()
    assert "Larch Support" in page.locator('[data-preview="email"]').text_content()
    assert not _axe(page)
    page.close()
