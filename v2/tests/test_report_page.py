"""One client's report page (templates/data_report.html): the report's name as the title, one date form, one
place for each action, and headline figures whose unit or words are set apart (_figure.html)."""

from __future__ import annotations

import re

import pytest

from officesentry.web import appearance
from officesentry.web.filters import figure_parts, is_said
from tests.conftest import login, make_user
from tests.seed import seed_tenant


@pytest.mark.parametrize(
    "value, parts",
    [
        ("+2.5 points", ("+2.5", "points")),
        ("483.2 GB", ("483.2", "GB")),
        ("£1,234.50", ("£1,234.50", "")),
        ("28 of 55", ("28 of 55", "")),  # a share is read whole
        ("51%", ("51%", "")),
        (7, ("7", "")),
        ("Not enough history", ("Not enough history", "")),
    ],
)
def test_a_figures_unit_is_told_from_its_number(value, parts):
    assert figure_parts(value) == parts


@pytest.mark.parametrize(
    "value, said",
    [("Not enough history", True), ("£1,234.50", False), ("No", False), ("1 Oct 2026", False), (1234567890123, False)],
)
def test_a_sentence_in_a_figures_place_is_text(value, said):
    assert is_said(value) is said


@pytest.fixture
def alpha(client, db, two_tenants):
    seed_tenant(db, two_tenants[0])
    make_user(db, "admin")
    login(client, "admin")
    return two_tenants[0]


@pytest.mark.parametrize("design", ["compare", "previous"])
def test_the_reports_name_is_the_page_title(client, alpha, design):
    client.set_cookie("officesentry_design", design)
    page = client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True)
    assert f'data-design="{appearance.Look("", "", design).layout}"' in page
    assert re.findall(r"<h1[^>]*>(.*?)</h1>", page) == ["MFA coverage"]
    assert re.search(r'<span class="client-name"[^>]*>Alpha Ltd</span>', page)  # whose report it is
    assert re.search(r'<div class="report-scope"><span>Last read <time ', page)
    assert page.count('type="date" name="on"') == 1
    assert page.count('class="downloads-menu') + page.count('class="menu downloads-menu') == 1


def test_other_client_pages_keep_the_client_as_their_title(client, alpha):
    page = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    assert re.findall(r"<h1[^>]*>(.*?)</h1>", page) == ["Alpha Ltd"] and "tenant-head slim" not in page


def test_the_more_menu_leaves_out_what_a_person_cannot_open(client, db, alpha):
    menu = r'<details class="menu more-actions"[^>]*>(.*?)</details>'
    page = client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True)
    assert "/across/mfa" in re.search(menu, page, re.S)[1]
    make_user(db, "reader", role="client", tenants=[alpha])
    client.post("/logout")
    login(client, "reader")
    page = client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True)
    assert "/across/" not in re.search(menu, page, re.S)[1] and "/across/mfa" not in page


def test_the_monthly_review_link_names_its_client(client, alpha):
    link = 'Monthly review<span class="sr-only"> for Alpha Ltd</span>'
    assert link in client.get(f"/tenants/{alpha}").get_data(as_text=True)
    assert client.get(f"/tenants/{alpha}/data/mfa").get_data(as_text=True).count(link) == 2  # and in the More menu
    assert "Review PDF for Alpha Ltd</span>" in client.get("/").get_data(as_text=True)


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_every_page_with_several_formats_has_one_download_menu(client, db, two_tenants, layout):
    """One menu at every width, which says what each format holds."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    client.set_cookie("officesentry_design", layout)
    for url in ("/findings", "/changes", "/evidence/insurance", "/timeline", "/data/mfa"):
        page = client.get(f"/tenants/{alpha}{url}").text
        wide, menu = page.count("downloads-wide"), page.count("menu downloads-menu")
        assert (wide, menu) == (0, 1), (url, wide, menu)
        items = page.split("menu downloads-menu")[1].split("</details>")[0]
        # A PDF's looks are buttons, since they go with the letter and the wording ticked above them.
        assert items.count("<a ") + items.count('name="as"') == items.count("<strong>") > 1, url


@pytest.mark.parametrize("layout", ["compare", "previous"])
def test_an_evidence_packs_name_is_its_heading(client, db, two_tenants, layout):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    client.set_cookie("officesentry_design", layout)
    for url, title in (("evidence/insurance", "Cyber insurance proposal"), ("evidence", "Evidence and certifications")):
        page = client.get(f"/tenants/{alpha}/{url}").text
        assert re.findall(r"<h1[^>]*>(.*?)</h1>", page) == [title]
        assert 'class="client-name"' in page
