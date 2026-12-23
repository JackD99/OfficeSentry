"""The Settings directory: one page naming every setting someone may open, who a change there affects, and a box
that finds a page by what it holds."""

import re

from officesentry.web.settings_pages import SETTINGS, WHO
from tests.conftest import login, make_user


def _listed(client, q: str = "") -> list[tuple[str, str]]:
    """(name, who it affects) of each page shown, in order."""
    page = client.get("/admin/settings", query_string={"q": q} if q else {}).get_data(as_text=True)
    rows = re.findall(
        r'<li( hidden)? data-find="[^"]*"><a href="[^"]+">\s*<span class="setting-name">([^<]+)</span>'
        r'.*?<span class="setting-who">([^<]+)</span>',
        page,
        re.S,
    )
    return [(name.replace("&#39;", "'"), who) for hidden, name, who in rows if not hidden]


def test_the_directory_lists_every_page_with_a_question_and_who_it_affects(client, db):
    make_user(db, "admin")
    login(client, "admin")
    listed = dict(_listed(client))
    assert {s.title for s in SETTINGS} <= set(listed)
    assert listed["Appearance"] == "Only you" and listed["Client portal"] == "Team default"
    assert all(s.who in WHO and s.question.endswith("?") for s in SETTINGS)
    page = client.get("/admin/settings").get_data(as_text=True)
    assert page.count("<h1>Settings</h1>") == 1 and "What can a client&#39;s own people see?" in page


def test_the_box_finds_a_page_by_what_it_holds(client, db):
    make_user(db, "admin")
    login(client, "admin")
    assert [name for name, _ in _listed(client, "logo")] == ["Branding"]
    # "history" may mean how long it's kept, who did what, or which reports were sent.
    assert {name for name, _ in _listed(client, "history")} == {"Activity log", "Data retention", "Email reports"}
    assert [name for name, _ in _listed(client, "dark")] == ["Appearance"]
    assert _listed(client, "zzz") == []
    assert 'role="status">Nothing you can open matches that' in client.get("/admin/settings?q=zzz").get_data(
        as_text=True
    )


def test_nobody_is_told_of_a_page_they_cant_open(client, db):
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    listed = [name for name, _ in _listed(client)]
    assert "My account" in listed and "Client settings" in listed
    assert not {"Branding", "Users", "Backups", "Activity log"} & set(listed)
    assert _listed(client, "logo") == []


def test_a_clients_own_people_have_no_settings(client, db, two_tenants):
    make_user(db, "theirs", role="client", tenants=[two_tenants[0]])
    login(client, "theirs")
    assert client.get("/admin/settings").status_code == 403
