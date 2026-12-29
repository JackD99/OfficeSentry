"""Appearance under Account (web/appearance.py, static/themes.css, migration 0047): light, dark or the
device's setting for everyone, a colour theme for staff, and nothing of it on what clients receive."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from officesentry.reports import export
from officesentry.reports.branding import contrast
from officesentry.web import appearance
from tests.conftest import login, make_user

STATIC = Path(__file__).resolve().parents[1] / "officesentry" / "web" / "static"
SURFACES = ("bg", "surface", "surface-2", "sunken")


def _decls(block: str) -> dict[str, str]:
    block = re.sub(r"/\*.*?\*/", "", block, flags=re.S)
    return dict(re.findall(r"--([a-z0-9-]+)\s*:\s*([^;]+?)\s*;", block))


def _block(css: str, selector: str) -> dict[str, str]:
    start = css.index(selector)
    return _decls(css[css.index("{", start) : css.index("}", start)])


def _tokens() -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """tokens.css's light block, its dark block for a dark device, and its block for someone who chose Dark."""
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    media = css.index("@media (prefers-color-scheme: dark)")
    return (
        _block(css, ":root {"),
        _block(css, ':root:not([data-theme="light"])'),
        _block(css[media:], ':root[data-theme="dark"]'),
    )


def _themes() -> dict[str, tuple[dict[str, str], dict[str, str], dict[str, str]]]:
    css = (STATIC / "themes.css").read_text(encoding="utf-8")
    out = {}
    for key in appearance.THEMES:
        light = _block(css, f'\n[data-accent="{key}"]')
        device = _block(css, f':root:not([data-theme="light"])[data-accent="{key}"]')
        chosen = _block(css, f':root[data-theme="dark"][data-accent="{key}"]')
        out[key] = (light, device, chosen)
    return out


def test_chosen_dark_is_the_dark_block_word_for_word():
    _, device, chosen = _tokens()
    assert chosen == device
    for key, (_, device, chosen) in _themes().items():
        assert chosen == device, key


def test_every_theme_changes_only_the_accent_and_the_menu():
    light, dark, _ = _tokens()
    themes = _themes()
    assert set(themes) == set(appearance.THEMES)
    for key, (theme_light, theme_dark, _) in themes.items():
        assert set(theme_light) <= {n for n in light if n.startswith(("accent", "sidebar", "logo"))}, key
        assert set(theme_dark) == {n for n in dark if n.startswith(("accent", "sidebar", "logo"))}, key
    # The default is tokens.css's own colours, so its swatch shows what the menu looks like without a theme.
    default_light, default_dark, _ = themes[appearance.DEFAULT_THEME]
    assert default_light == {n: v for n, v in light.items() if n in default_light}
    assert default_dark == {n: v for n, v in dark.items() if n in default_dark}


@pytest.mark.parametrize("key", list(appearance.THEMES))
def test_every_theme_meets_the_contrast_rules(key):
    light, dark, _ = _tokens()
    theme_light, theme_dark, _ = _themes()[key]
    for colours in ({**light, **theme_light}, {**light, **dark, **theme_light, **theme_dark}):
        for name in ("accent", "accent-hover"):
            for background in (*SURFACES, "accent-soft"):
                assert contrast(colours[name], colours[background]) >= 4.5, (name, background)
            assert contrast(colours["accent-text"], colours[name]) >= 4.5, name
        for text in ("sidebar-text", "sidebar-muted", "sidebar-strong"):
            for background in ("sidebar", "sidebar-active"):
                assert contrast(colours[text], colours[background]) >= 4.5, (text, background)


def test_the_portal_draws_the_choice_and_reports_keep_their_own(client, db):
    make_user(db, "ana", role="analyst", all_tenants=True)
    login(client, "ana")
    page = client.get("/account").get_data(as_text=True)
    assert '<html lang="en" data-design="modern">' in page  # nothing chosen: the device decides, in ink
    assert 'data-accent="navy"' in page  # the swatches

    response = client.post("/account/appearance", data={"theme": "dark", "accent": "navy"})
    assert response.status_code == 302 and response.headers["Location"].endswith("/account#appearance")
    row = db.execute("SELECT theme, accent FROM users WHERE username = 'ana'").fetchone()
    assert (row["theme"], row["accent"]) == ("dark", "navy")
    page = client.get("/account").get_data(as_text=True)
    assert '<html lang="en" data-design="modern" data-theme="dark" data-accent="navy">' in page
    assert re.search(r'value="navy" checked', page) and re.search(r'value="dark" checked', page)
    assert "themes.css" in page

    # The style guide's sample report is a client report: light or dark as chosen, never the colour theme.
    report = client.get("/styleguide/report").get_data(as_text=True)
    assert 'data-theme="dark"' in report and "data-accent" not in report and "themes.css" not in report

    client.post("/account/appearance", data={"theme": "light", "accent": "ink"})
    page = client.get("/account").get_data(as_text=True)
    assert '<html lang="en" data-design="modern" data-theme="light" data-accent="ink">' in page

    client.post("/account/appearance", data={"theme": "light", "accent": "bottle"})
    page = client.get("/account").get_data(as_text=True)
    assert '<html lang="en" data-design="modern" data-theme="light" data-accent="bottle">' in page

    client.post("/account/appearance", data={"theme": "light", "accent": "bottle", "design": "previous"})
    page = client.get("/").get_data(as_text=True)
    assert 'data-design="compact"' in page and 'data-theme="light"' in page and 'data-accent="bottle"' in page
    assert "Fold the menu" in page and "Compare clients" not in page
    account = client.get("/account").get_data(as_text=True)
    assert 'value="previous" checked' in account and 'value="bottle" checked' in account
    assert "Compact" in account and "Modern" in account and "Previous UI" not in account
    other = client.application.test_client()
    other.set_cookie(appearance.COOKIE, "compare")  # The saved account preference takes priority.
    login(other, "ana")
    assert 'data-design="compact"' in other.get("/").get_data(as_text=True)
    switched = client.post("/design", data={"to": "compare", "next": "/"})
    assert switched.status_code == 302 and switched.headers["Location"] == "/"
    assert 'data-design="modern"' in client.get("/").get_data(as_text=True)
    for nxt in ("https://evil.example/", "//evil.example/x", "/\\evil.example", "javascript:alert(1)"):
        offsite = client.post("/design", data={"to": "compare", "next": nxt})
        assert offsite.status_code == 302
        location = offsite.headers["Location"]
        assert location.startswith("/") and not location.startswith("//")
        assert "evil.example" not in location and "javascript:" not in location
    row = db.execute("SELECT theme, accent FROM users WHERE username = 'ana'").fetchone()
    assert (row["theme"], row["accent"]) == ("light", "bottle")


def test_row_height_follows_the_person_and_standard_is_the_layouts_own(client, db, two_tenants):
    make_user(db, "ana", role="analyst", all_tenants=True)
    login(client, "ana")
    assert "data-rows" not in client.get("/account").get_data(as_text=True).split(">", 2)[1]
    for rows, stored in (("tight", "tight"), ("roomy", "roomy"), ("standard", None)):
        assert client.post("/account/appearance", data={"theme": "light", "rows": rows}).status_code == 302
        assert db.execute("SELECT row_height FROM users WHERE username = 'ana'").fetchone()[0] == stored
        page = client.get("/").get_data(as_text=True)
        opening = re.search(r"<html[^>]*>", page).group()
        assert (f'data-rows="{rows}"' in opening) == (stored is not None)
    # Saving something else keeps it, and so does a page from before the choice existed.
    client.post("/account/appearance", data={"theme": "light", "rows": "tight"})
    client.post("/account/appearance", data={"theme": "dark"})
    assert 'data-rows="tight"' in client.get("/").get_data(as_text=True)
    # The style guide's sample client report never takes it.
    assert "data-rows" not in client.get("/styleguide/report").get_data(as_text=True)


def test_saving_names_what_was_saved_beside_the_choices(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "ana", role="analyst", all_tenants=True)
    login(client, "ana")
    saved = client.post("/account/appearance", data={"theme": "dark", "accent": "bottle", "design": "previous"})
    assert saved.headers["Location"].endswith("/account#appearance")
    page = client.get("/account").get_data(as_text=True)
    section = page[page.index('id="appearance"') :]
    assert (
        "Saved: Compact, Standard rows, Dark, Bottle green." in section
        and "client reports keep your branding" in section
    )
    assert "Saved:" not in client.get("/account").get_data(as_text=True)  # once
    client.post("/logout")
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    client.post("/account/appearance", data={"theme": "light"})
    page = client.get("/account").get_data(as_text=True)
    assert "Saved: Light." in page and 'id="look-preview"' not in page


def test_nonsense_is_refused(client, db):
    make_user(db, "ana", role="analyst", all_tenants=True)
    login(client, "ana")
    for form in (
        {"theme": "sepia"},
        {"theme": "dark", "accent": "orange"},
        {"theme": "dark", "design": "neon"},
        {"theme": "dark", "rows": "huge"},
        {},
    ):
        assert client.post("/account/appearance", data=form).status_code == 400
    row = db.execute("SELECT theme, accent FROM users WHERE username = 'ana'").fetchone()
    assert (row["theme"], row["accent"]) == ("system", "green")


def test_a_client_chooses_light_or_dark_only(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = client.get("/account").get_data(as_text=True)
    assert (
        "Light or dark" in page
        and 'name="accent"' not in page
        and 'name="design"' not in page
        and 'name="rows"' not in page
    )
    posted = client.post(
        "/account/appearance", data={"theme": "dark", "accent": "plum", "design": "previous", "rows": "roomy"}
    )
    assert posted.status_code == 302
    row = db.execute("SELECT theme, accent, row_height FROM users WHERE username = 'client'").fetchone()
    assert (row["theme"], row["accent"], row["row_height"]) == ("dark", "harbour", None)
    assert client.post("/design", data={"to": "previous", "next": "/"}).status_code == 302
    assert 'data-design="modern"' in client.get("/").get_data(as_text=True)
    page = client.get("/account").get_data(as_text=True)
    assert 'data-theme="dark"' in page and 'data-accent="plum"' not in page and 'data-design="modern"' in page


def test_look_for_nobody_and_for_old_rows():
    assert appearance.look(None) == appearance.Look("", "")
    assert appearance.look({"role": "admin"}) == appearance.Look("", "")
    assert appearance.look({"role": "admin", "theme": "light", "accent": "claret"}) == appearance.Look(
        "light", "claret"
    )
    assert appearance.look({"role": "client", "theme": "dark", "accent": "claret"}) == appearance.Look("dark", "")
    assert appearance.look({"role": "admin", "theme": "neon", "accent": "neon"}) == appearance.Look("", "")
    # "green" is the column's default and was 2.4.0's default theme: it reads as today's default, Harbour.
    assert appearance.look({"role": "admin", "theme": "system", "accent": "green"}) == appearance.Look("", "")
    assert appearance.theme_of({"accent": "green"}) == "harbour"
    assert appearance.look({"role": "admin", "theme": "dark", "accent": "bottle"}) == appearance.Look("dark", "bottle")
    assert appearance.look({"role": "admin"}) == appearance.Look("", "")
    assert appearance.look({"role": "client"}) == appearance.Look("", "")


def test_each_layout_has_every_macro():
    """A page imports them by name from the layout's own file, and one that's missing is an error page there."""
    templates = STATIC.parent / "templates"

    def macros(path: Path) -> set[str]:
        # At the start of a line: one inside another macro is that macro's own, and can't be imported.
        return set(re.findall(r"^{%-? macro (\w+)", path.read_text(encoding="utf-8"), re.M))

    for own in (templates / "compact").glob("_*.html"):
        assert macros(own) == macros(templates / own.name) != set(), own.name


def test_a_persons_own_look_never_reaches_a_clients_reports(client, db, two_tenants, monkeypatch):
    """The page a PDF is made from is the same, whatever the person making it has chosen for their own screen."""
    make_user(db, "admin")
    login(client, "admin")
    made = []
    monkeypatch.setattr(export, "to_pdf", lambda html, base_url: made.append(html) or b"%PDF-")
    looks = (("light", "harbour", "compare"), ("dark", "plum", "previous"))
    for look in looks:
        client.post("/account/appearance", data=dict(zip(("theme", "accent", "design"), look, strict=True)))
        assert client.get(f"/tenants/{two_tenants[0]}/report.pdf").status_code == 200
    first, second = made
    assert first == second and 'data-theme="light"' in first and "plum" not in second
