"""Fixes from the October browser review: the settings menu, the month-end review screen, contrast,
long pages on phones and tagged PDFs."""

from __future__ import annotations

import re
import zlib
from datetime import UTC, datetime
from pathlib import Path

import pytest

from officesentry import month_end
from officesentry.reports import export, registry
from tests.conftest import login, make_user
from tests.seed import seed_tenant

STATIC = Path(__file__).resolve().parents[1] / "officesentry" / "web" / "static"
NOW = datetime.now(UTC)
PERIOD = f"{NOW.year}-{NOW.month:02d}"
# Each subject of Settings by the page it opens on, with the other pages of it.
SETTINGS_AREAS = {
    "Clients": {
        "/admin/tenants": ("/admin/onboarding",),
        "/admin/groups": (),
        "/admin/standards": ("/admin/own-checks",),
        "/admin/client-portal": ("/admin/auditor-links",),
        "/admin/connections": ("/admin/data-collection", "/admin/extra-data", "/admin/domain-lookups"),
    },
    "Reports and email": {
        "/admin/branding": ("/admin/branding/reports", "/admin/report-defaults"),
        "/admin/prices": ("/admin/seats",),
        "/admin/standard-answers": (),
        "/admin/email": (),
        "/admin/alerts": (),
        "/admin/ticketing": (),
        "/admin/documentation": (),
    },
    "Team": {
        "/admin/users": ("/admin/roles", "/admin/sign-in"),
        "/admin/api": ("/admin/assistants",),
        "/admin/activity": (),
    },
    "System": {
        "/admin/setup-guide": (),
        "/admin/status": ("/admin/real-clients", "/admin/reach"),
        "/admin/backups": (),
        "/admin/retention": (),
        "/admin/updates": ("/admin/support",),
        "/admin/trouble": ("/admin/trouble/our-app", "/admin/trouble/keys"),
    },
}


# -- Sidebar -----------------------------------------------------------------------------------


def test_settings_are_one_menu_entry_with_every_subject_beside_the_open_page(client, db):
    make_user(db, "admin")
    login(client, "admin")
    home = client.get("/").get_data(as_text=True)
    listed = home[home.index('<nav class="nav" aria-label="Main"') :]  # the phone's list, which leaves nothing out
    listed = listed[: listed.index("</nav>")]
    assert listed.count(">Settings</span></a>") == 1
    assert '<a href="/admin/settings" data-go="s"' in listed  # Settings opens the front page
    assert "Client settings" not in listed and "Activity log" not in listed
    assert 'class="settings-nav"' not in home  # only on settings pages
    subjects = [path for paths in SETTINGS_AREAS.values() for path in paths]
    for area, paths in SETTINGS_AREAS.items():
        for lead, others in paths.items():
            for path in (lead, *others):
                page = client.get(path).get_data(as_text=True)
                nav = page[page.index('<nav class="settings-nav"') :]
                nav = nav[: nav.index("</nav>")]
                assert re.findall(r"<p id=[^>]*>([^<]+)</p>", nav) == list(SETTINGS_AREAS), path
                assert re.findall(r'<li><a href="([^"]+)"', nav) == subjects, path
                assert re.findall(r'<a href="([^"]+)" class="active"', nav) == [lead], path
                # Where there's no room beside the page, the area's own subjects are behind its name.
                group = page[
                    page.index('<details class="menu settings-group">') : page.index('<nav class="settings-nav"')
                ]
                assert f'aria-label="{area} settings"' in group, path
                assert re.findall(r'<a href="([^"]+)"', group.split("<details")[1]) == list(paths), path
                # The pages of the open subject are above it, with the open one marked.
                body = page[page.index('<div class="settings-body">') : page.index("page-title")]
                beside = re.findall(
                    r'<a href="([^"]+)"( class="active" aria-current="page")?', body.split("page-head")[0]
                )
                assert [href for href, _ in beside] == ([lead, *others] if others else []), path
                assert [href for href, on in beside if on] == ([path] if others else []), path
                listed = page[page.index('<nav class="nav" aria-label="Main"') : page.index("</header>")]
                assert re.findall(r'<a href="([^"]+)"[^>]*aria-current="page"', listed) == ["/admin/settings"], path
                # The way back to the front page, and the page's own name as its one main heading.
                main = page[page.index("<main") :]
                assert main.count("<h1") == 1 and main.count('<h1 class="page-title">') == 1, path
                assert '<a class="settings-back" href="/admin/settings">' in main, path


def test_editing_a_user_keeps_users_selected(client, db):
    make_user(db, "admin")
    other = make_user(db, "someone", role="analyst")
    login(client, "admin")
    page = client.get(f"/admin/users/{other}").get_data(as_text=True)
    assert 'href="/admin/users" class="active" aria-current="page">Users<' in page
    # A page opened from another says which page it was opened from, like a person's page.
    assert '<div class="crumbs"><a href="/admin/users">&larr; Users</a></div>' in page
    assert '<h1 class="page-title">someone</h1>' in page
    roles = client.get("/admin/roles").get_data(as_text=True)
    assert 'href="/admin/roles" class="active" aria-current="page">Roles<' in roles
    role = client.get("/admin/roles/4").get_data(as_text=True)
    assert '<div class="crumbs"><a href="/admin/roles">&larr; Roles</a></div>' in role
    onboarding = client.get("/admin/onboarding").get_data(as_text=True)
    assert 'href="/admin/onboarding" class="active" aria-current="page">Onboarding<' in onboarding


def test_staff_who_are_not_admins_see_no_settings(client, db):
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    page = client.get("/").get_data(as_text=True)
    assert ">Settings</span>" not in page and "settings-nav" not in page


def test_the_menu_stays_in_view():
    css = (STATIC / "menu.css").read_text(encoding="utf-8")
    for menu in ("topbar", "sidebar"):
        assert re.search(rf"^ *\.{menu} \{{ position: sticky; top: 0;", css, re.M), menu


# -- Month-end review screen ----------------------------------------------------------------------


def _review(client, db, tenant_id):
    client.post(
        "/reporting/plans/new",
        data={
            "name": "Monthly",
            "reports": ["review"],
            "include_xlsx": "1",
            "day_of_month": "1",
            "hour": "8",
            "timezone": "UTC",
            "subject": "{client} report",
            "message": "Hello",
            "mode": "approval",
            "delivery": "email",
            "tenants": [str(tenant_id)],
        },
    )
    return client.get(f"/reporting/{PERIOD}/{tenant_id}/evidence").get_data(as_text=True)


def test_suggestion_buttons_say_what_they_add(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = _review(client, db, alpha)
    suggestions = page[page.index('<ul class="suggest-list">') :]
    suggestions = suggestions[: suggestions.index("</ul>")]
    buttons = re.findall(r"<button[^>]*>", suggestions)
    assert buttons and all('aria-label="Add: ' in b for b in buttons)


def test_approve_bar_submits_the_approve_form(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    _review(client, db, alpha)
    # A serious problem the client's reports don't show is decided about first.
    for problem in month_end.undecided(db, alpha, PERIOD):
        month_end.decide(db, alpha, PERIOD, problem, "admin", include=True)
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert 'id="approve-form"' in page
    bar = page[page.index('<div class="approve-bar">') :]
    assert 'form="approve-form"' in bar[: bar.index("</div>")]


def test_analysts_get_no_approve_bar(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    _review(client, db, alpha)
    client.post("/logout")
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    resp = client.get(f"/reporting/{PERIOD}/{alpha}")
    page = resp.get_data(as_text=True)
    assert resp.status_code == 200 and "An admin approves and sends it." in page
    assert "approve-bar" not in page


# -- Contrast ------------------------------------------------------------------------------------


def _tokens(block: str) -> dict[str, str]:
    return dict(re.findall(r"--([a-z0-9-]+):\s*(#[0-9a-f]{6})", block))


def _luminance(colour: str) -> float:
    def channel(c):
        return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4

    r, g, b = (channel(int(colour[i : i + 2], 16) / 255) for i in (1, 3, 5))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _ratio(a: str, b: str) -> float:
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_text_colours_meet_wcag_aa():
    css = (STATIC / "tokens.css").read_text(encoding="utf-8")
    light = _tokens(css[css.index(":root {") : css.index("}", css.index(":root {"))])
    dark_start = css.index(":root:not(", css.index("@media (prefers-color-scheme: dark)"))
    dark = {**light, **_tokens(css[dark_start : css.index("}", dark_start)])}
    for theme in (light, dark):
        for text in ("text", "text-2", "muted", "faint"):
            for background in ("bg", "surface", "surface-2", "sunken"):
                assert _ratio(theme[text], theme[background]) >= 4.5, (text, background, theme[text])
        for background in ("sidebar", "sidebar-active"):
            assert _ratio(theme["sidebar-muted"], theme[background]) >= 4.5, background


def test_check_matrix_squares_carry_a_letter():
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    for severity, letter in (("critical", "C"), ("high", "H"), ("medium", "M"), ("low", "L")):
        assert f'.chk.fail.{severity}::after {{ content: "{letter}"; }}' in css
    assert '.chk.pass::after { content: "\\2713"; }' in css


def test_headline_figures_are_one_size_and_worded_ones_stay_compact():
    """Every figure in a row of tiles is the same size (no larger lead figure), and a worded one ('Sun 1 Nov,
    08:00') is smaller in a line as tall as a figure's, on a laptop and on a phone, so the notes line up."""
    css = (STATIC / "app.css").read_text(encoding="utf-8")
    assert ".tile:first-child .value" not in css
    assert "--fs-lead" not in css
    assert ".tile .value.small-value { font-size: var(--fs-lg); line-height: 1.75; }" in css
    phone = css[css.index("  .tile .value { font-size: var(--fs-xl); }") :]
    worded = "  .tile .value.small-value { font-size: var(--fs-md); line-height: 1.75; }"
    assert phone.index(worded) < phone.index("\n}")


# -- Wording -------------------------------------------------------------------------------------


def test_no_footnote_mentions_arrows(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for path in ("/", "/changes"):
        page = client.get(path).get_data(as_text=True)
        assert "Arrows show" not in page and "green is better, red is worse" in page, path


# -- Phones and the Changes tab -------------------------------------------------------------------


def test_every_page_loads_the_shared_scripts_once(client, db):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/across/checks").get_data(as_text=True)  # also loads tables.js itself
    assert page.count("/static/app.js") == 1
    assert "window.officeSentryTables" in (STATIC / "tables.js").read_text(encoding="utf-8")


def test_changes_tab_groups_detail_reports_by_area(client, db, two_tenants):
    from tests.test_collectors import USERS
    from tests.test_rollups import _backdate

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _backdate(db, alpha, 40)
    seed_tenant(db, alpha, users=[u for u in USERS if u["id"] != "u3"])
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/changes").get_data(as_text=True)
    areas = re.findall(r'<details class="card flush change-area"[^>]*>\s*<summary><h2>([^<]+?) <', page)
    assert areas and len(areas) == len(set(areas))
    assert set(areas) <= {title for _key, title, _reports in registry.SECTIONS}
    assert page.count('class="change-report"') >= len(areas)


# -- PDFs ----------------------------------------------------------------------------------------


@pytest.mark.skipif(not export.pdf_available(), reason="WeasyPrint isn't installed")
def test_pdfs_are_tagged(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    pdf = client.get(f"/tenants/{alpha}/report.pdf").get_data()
    assert pdf.startswith(b"%PDF")
    # The catalogue may sit in a compressed object stream: inflate every stream to read it.
    parts = [pdf]
    for raw in re.findall(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            parts.append(zlib.decompress(raw))
        except zlib.error:
            pass
    text = b"".join(parts)
    assert b"/StructTreeRoot" in text and b"/Marked true" in text
    assert b"/Lang" in text


def test_long_check_cards_may_split_across_pages():
    css = (STATIC / "report.css").read_text(encoding="utf-8")
    avoid = re.search(r"^body\.pdf \.kpi, [^{]*\{ break-inside: avoid; \}", css, re.M).group(0)
    assert ".check," not in avoid
    assert "body.pdf .check { break-inside: auto; box-decoration-break: clone;" in css
