"""The groups people pick reports from (``registry.SECTIONS``), the areas that decide who opens them
(``registry.GROUP_TITLES``), and the lists that show them: the Reports page, a client's Reports tab and the menus."""

from __future__ import annotations

import re
from pathlib import Path

from officesentry import permissions
from officesentry.reports import data_reports, designs, library, registry
from officesentry.reports.specific import CATEGORIES
from officesentry.web import jump
from officesentry.web.reports import report_capability
from tests.conftest import login, make_user
from tests.seed import seed_tenant


def _html(client, url: str) -> str:
    resp = client.get(url)
    assert resp.status_code == 200, url
    return resp.get_data(as_text=True)


def test_every_report_is_in_one_short_group():
    placed = [key for _group, _title, keys in registry.SECTIONS for key in keys]
    assert len(placed) == len(set(placed))
    # A new report goes in a group of registry.SECTIONS, or the menus list it under "More reports".
    assert set(placed) == {key for key in data_reports.REPORTS if registry.main_of(key) == key}
    assert all(len(keys) <= registry.SECTION_MOST for _group, _title, keys in registry.SECTIONS)
    titles = [title for _group, title, _keys in registry.SECTIONS]
    assert len(titles) == len(set(titles)) and "More reports" not in titles
    assert "more" not in {g.key for g in data_reports.grouped()}


def test_a_group_is_a_category_of_the_library_with_the_same_name():
    """Somebody who knows one of the two lists knows the other."""
    assert {key: title for key, title, _keys in registry.SECTIONS} == {c.key: c.title for c in CATEGORIES}


def test_a_report_nobody_placed_still_lists(monkeypatch):
    monkeypatch.setattr(registry, "SECTIONS", registry.SECTIONS[1:])
    more = data_reports.grouped()[-1]
    assert (more.key, more.title) == ("more", "More reports")
    assert "all-users" in [key for key, _title, _about in more.reports]


def test_groups_dont_decide_who_opens_a_report():
    """A group takes reports from more than one area; a role goes by the report's own."""
    for area in data_reports.by_area():
        for key, _title, _about in area.reports:
            declared = registry.DECLARED[key]
            assert declared.group == area.key
            assert report_capability(key) == (declared.capability or permissions.AREA_CAPABILITY[area.key])
    listed = [key for area in data_reports.by_area() for key, _title, _about in area.reports]
    assert sorted(listed) == sorted(data_reports.REPORTS)
    alerts = next(keys for group, _title, keys in registry.SECTIONS if group == "security")
    assert len({registry.DECLARED[key].group for key in alerts}) > 1


def test_a_role_sees_its_own_reports_in_each_group(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "kit", role="client", tenants=[alpha])
    for url in (f"/tenants/{alpha}/data", "/reports"):
        login(client, "kit")
        page = _html(client, url)
        for key in re.findall(rf'href="/tenants/{alpha}/data/([a-z0-9-]+)"', page):
            assert client.get(f"/tenants/{alpha}/data/{key}").status_code == 200, key


def test_old_group_names_still_find_reports():
    entry = next(e for a in library.catalogue() for e in a.entries if e.key == "mfa")
    assert "sign-in and mfa" in entry.search and "identity and access" in entry.search


def test_the_reports_page_lists_groups_questions_and_whats_new(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = _html(client, "/reports")
    for title in ("Sign-in and MFA", "Email security and delivery", "Licences and usage"):
        assert re.search(rf'<h2><svg.*?</svg>{title}<span class="n">', page), title
    assert re.search(r'id="area-questions" data-search-only hidden', page)
    asked = _html(client, f"/reports?by=question&tenant={alpha}")
    assert 'id="area-questions">' in asked and re.search(r'id="area-sign-in" data-search-only hidden', asked)
    assert f"/reports?tenant={alpha}&amp;use=offboarding" in asked
    use = next(u for u in library.USES if u.key == "offboarding")
    one = _html(client, f"/reports?use=offboarding&tenant={alpha}")
    assert f"<h2>{use.title}</h2>" in one
    hrefs = re.findall(rf'<li data-name="[^"]*"[^>]*><a href="/tenants/{alpha}/data/([a-z0-9-]+)"', one)
    assert hrefs[:3] == [key for key in use.reports if key in hrefs][:3]  # in the question's own order


def test_the_reports_page_and_a_clients_tab_count_the_same(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    designs.create(db, "Board pack", "admin")
    every = int(re.search(r"(\d+) reports,", _html(client, f"/reports?tenant={alpha}"))[1])
    page = _html(client, f"/tenants/{alpha}/data")
    tabs, planning = 2, 4  # findings and changes; projects, renewals, the year plan and seats
    assert int(re.search(r'>Everything<span class="n">(\d+)<', page)[1]) == every - tabs + planning


def test_favourites_open_from_the_reports_page(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    client.post("/reports/licences/favourite", data={"on": "1"})
    every = _html(client, "/reports").split(">Your favourites<")[1].split("</div>")[0]
    assert 'href="/across/licences"' in every
    one = _html(client, f"/reports?tenant={bravo}").split(">Your favourites<")[1].split("</div>")[0]
    assert f'href="/tenants/{bravo}/data/licences"' in one


def test_a_report_the_licences_dont_cover_is_marked_in_a_few_words(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = _html(client, f"/reports?tenant={alpha}")
    without = re.findall(r'<li data-name="[^"]*" class="without"><a [^>]*><span class="title">([^<]+)<', page)
    assert without
    about = page.split(f'<span class="title">{without[0]}<')[-1].split("</li>")[0]
    assert "<strong>Needs " in about and "licences don" in about
    menu = _html(client, f"/tenants/{alpha}/data/mfa").split('id="report-list"')[1].split("</nav>")[0]
    marked = re.search(r'title="Needs [^"]+" class="without">([^<]+?) <svg.*?<span class="sr-only">needs ', menu)
    assert marked and marked[1] in without


def test_custom_reports_with_one_name_can_be_told_apart(client, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    first, second, third = (designs.create(db, name, "admin") for name in ("Board pack", "board pack ", "Other"))
    db.execute("UPDATE report_designs SET created_at = '2026-11-02T09:00:00Z' WHERE id = ?", (first,))
    db.execute("UPDATE report_designs SET created_at = '2026-11-19T09:00:00Z' WHERE id = ?", (second,))
    apart = designs.apart(designs.list_designs(db))
    assert apart == {first: "made 2 Nov 2026", second: "made 19 Nov 2026"} and third not in apart
    db.execute("UPDATE report_designs SET created_at = '2026-11-02T14:30:00Z' WHERE id = ?", (second,))
    same_day = designs.apart(designs.list_designs(db))
    assert same_day[first] != same_day[second] and all("2 Nov 2026" in made for made in same_day.values())
    for url in ("/reports", f"/tenants/{alpha}/data", f"/tenants/{alpha}/designs"):
        page = _html(client, url)
        assert same_day[first] in page and same_day[second] in page, url


def test_a_new_custom_report_gets_a_name_of_its_own(client, db):
    assert designs.free_name(db, "Executive summary") == "Executive summary"
    designs.create(db, "Executive summary", "admin")
    designs.create(db, "executive summary 2", "admin")
    assert designs.free_name(db, "Executive summary") == "Executive summary 3"


def test_a_question_typed_whole_is_its_other_words():
    assert jump.tokens_of("Who hasn\u2019t used their licence?") == ["used", "licence"]
    assert jump.tokens_of("who") == ["who"]
    script = (Path(jump.__file__).parent / "static" / "tables.js").read_text(encoding="utf-8")
    words = re.search(r"var LINKING = \((.*?)\)\.split", script, re.S)[1]
    assert set(" ".join(re.findall(r'"([^"]*)"', words)).split()) == jump.LINKING


def test_forms_count_only_what_they_offer(client, db, two_tenants):
    """An add-on's report isn't offered while the add-on is off, so its group doesn't count it."""
    make_user(db, "admin")
    login(client, "admin")
    page = _html(client, "/reporting/plans/new")
    groups = re.findall(r'<details class="report-choices".*?</details>', page, re.S)
    assert len(groups) > 10
    for group in groups:
        said = int(re.search(r">(\d+) reports?<", group)[1])
        assert said == group.count('type="checkbox"') > 0
