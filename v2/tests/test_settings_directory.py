"""The front page of Settings: every subject with how it's set, what needs somebody first, and a box that finds a
setting by what it does."""

import re
from html import unescape

import pytest

from officesentry import autotask
from officesentry.web import settings_now
from officesentry.web.settings_pages import OPTIONS, SETTINGS, SUBJECTS, WHO
from tests.conftest import login, make_user


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def _page(client, **query) -> str:
    return client.get("/admin/settings", query_string=query).get_data(as_text=True)


def _found(client, q: str) -> list[str]:
    """What the box finds, the best first, as the server answers without scripts."""
    part = _page(client, q=q).split('id="settings-found"')[1].split('id="settings-list"')[0]
    rows = re.findall(r'<li data-name="[^"]*" data-find="[^"]*"( hidden)?>.*?setting-name">([^<]+)<', part, re.S)
    return [unescape(name) for hidden, name in rows if not hidden]


def _subjects(client) -> dict[str, str]:
    """Each subject on the front page, with how it says it's set."""
    part = _page(client).split('class="settings-list"')[1]
    rows = re.findall(r'<li><a href="[^"]+"><span class="setting-name">([^<]+)</span>(.*?)</li>', part, re.S)
    said = {}
    for name, rest in rows:
        now = re.search(r'class="setting-now[^"]*">([^<]+)<', rest)
        said[unescape(name)] = unescape(now[1]) if now else ""
    return said


def test_every_page_is_in_one_subject():
    listed = [e for s in SUBJECTS for e in s.endpoints]
    assert sorted(listed) == sorted(s.endpoint for s in SETTINGS)
    assert all(s.who in WHO and s.question.endswith("?") for s in SETTINGS)
    assert len(SUBJECTS) <= 21


def test_the_front_page_says_how_each_subject_is_set(admin, db):
    said = _subjects(admin)
    assert said["Alerts"] == "Off" and said["Activity log"].startswith("Kept")
    db.execute("INSERT INTO settings (key, value) VALUES ('alerts.enabled', '1'), ('alerts.url_enc', 'x')")
    db.commit()
    assert _subjects(admin)["Alerts"] == "On, to Teams"
    # The same words are on the page itself.
    assert '<span class="muted">Now:</span> On, to Teams' in admin.get("/admin/alerts").get_data(as_text=True)


def test_what_needs_somebody_comes_first(admin):
    page = _page(admin)
    first = page.split('id="needs-title"')[1].split('class="settings-list"')[0]
    assert "Email delivery" in first and "Not set up, so no email is sent" in first
    assert "Alerts" not in first


def test_a_setting_that_cant_be_read_never_says_all_is_well(admin, monkeypatch):
    def broken():
        raise ValueError("no")

    monkeypatch.setitem(settings_now.NOW, "alerts.settings", broken)
    assert _subjects(admin)["Alerts"] == "Couldn't be read"
    assert admin.get("/admin/alerts").status_code == 200


# What people come to Settings for, and the line that has to come first.
LOOKED_FOR = {
    "change logo": "Logo",
    "stop emails to one client": "Stop or change a client's emails",
    "keep history longer": "Keep history longer or shorter",
    "add a colleague": "Add somebody to your team",
    "new certificate": "Replace the certificate",
    "slack": "Teams or Slack webhook",
    "backup time": "When backups are made",
    "currency": "Currency sign and number style",
    "tickets": "Ticketing",
    "hacked": "Signs of a break-in",
    "dark mode": "Appearance",
    "password": "Change your password",
    "stop alert emails": "What gets an alert",
    "who can sign in": "Who has a sign-in",
    "somebody has left": "Remove or reset somebody's sign-in",
    "lost phone": "Remove or reset somebody's sign-in",
    "mail server": "Mail server",
    "recovery key for the vault": "Recovery key",  # no line has every word: the nearest comes first
}


@pytest.mark.parametrize("typed", LOOKED_FOR)
def test_one_search_finds_what_people_look_for(admin, typed):
    assert _found(admin, typed)[:1] == [LOOKED_FOR[typed]]


def test_every_thing_inside_a_page_is_where_the_box_says(admin, db, two_tenants):
    """A result opens its page at the right part, so the part has to be there."""
    ids: dict[str, set[str]] = {}
    with admin.application.test_request_context():
        from flask import url_for

        targets = [(o, url_for(o.endpoint)) for o in OPTIONS]
    for o, url in targets:
        if url not in ids:
            answer = admin.get(url, follow_redirects=True)
            assert answer.status_code == 200, url
            ids[url] = set(re.findall(r'\bid="([^"]+)"', answer.get_data(as_text=True)))
        # These wait for something to be there first: a prepared app, or a way to sign in with Microsoft.
        waits = {("sso.settings_page", "clients"), ("audit_addon.settings", "switch")}
        assert not o.anchor or o.anchor in ids[url] or (o.endpoint, o.anchor) in waits, (o.label, o.anchor)


def test_nothing_found_says_so(admin):
    assert _found(admin, "zzz") == []
    assert re.search(r'id="settings-none" role="status">Nothing you can open', _page(admin, q="zzz"))


def test_nobody_is_told_of_a_page_they_cant_open(client, db):
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    page = _page(client)
    assert "My account" in page
    for name in (
        "Branding",
        "Users and sign-in",
        "Backups",
        "Activity log",
        "Something&#39;s wrong",
        "Needs attention",
    ):
        assert name not in page.split("<main")[1], name
    assert _found(client, "logo") == [] and _found(client, "lock everything down") == []


def test_somethings_wrong_is_one_press_away(admin):
    head = _page(admin).split('class="settings-find"')[0]
    assert 'href="/admin/trouble"' in head.split("<main")[1]
    assert 'href="/admin/trouble"' in admin.get("/admin/branding").get_data(as_text=True)


def test_a_clients_own_people_have_no_settings(client, db, two_tenants):
    make_user(db, "theirs", role="client", tenants=[two_tenants[0]])
    login(client, "theirs")
    assert client.get("/admin/settings").status_code == 403
    assert client.get("/admin/ticketing").status_code == 403


def test_ticketing_opens_on_the_system_in_use(admin, db):
    choice = admin.get("/admin/ticketing")
    page = choice.get_data(as_text=True)
    assert choice.status_code == 200 and all(
        f'href="/admin/{k}"' in page for k in ("autotask", "connectwise", "halopsa")
    )
    for c in autotask.DESK.credentials:
        db.execute("INSERT INTO settings (key, value) VALUES (?, 'x')", (f"autotask.{c.stored}",))
    db.commit()
    assert admin.get("/admin/ticketing").headers["Location"].endswith("/admin/autotask")
    parts = admin.get("/admin/autotask").get_data(as_text=True).split('aria-label="Ticketing"')[1].split("</nav>")[0]
    assert "Autotask" in parts and "Other systems" in parts and "HaloPSA" not in parts
    assert admin.get("/admin/ticketing?other=1").status_code == 200


def test_every_form_that_asks_before_leaving_has_the_script(admin):
    """form[data-changes] does nothing without changes.js on the same page."""
    for path in (
        "alerts",
        "retention",
        "branding",
        "backups",
        "data-collection",
        "documentation",
        "updates",
        "assistants",
    ):
        page = admin.get(f"/admin/{path}").get_data(as_text=True)
        assert "data-changes" in page and "changes.js" in page, path
