"""Choosing what a PDF is: Summary or Detailed, the other looks, and the two ticks, wherever a PDF is asked for."""

import json
import re
from datetime import UTC, datetime

import pytest

from officesentry import client_settings, delivery, month_end, store
from officesentry.reports import export, stationery
from officesentry.reports import pdf_choice as pc

from .conftest import login, make_user
from .seed import seed_tenant
from .test_email import _schedule

LETTER = {"letter": True, "letter_on": "every", "letter_text": "Here it is.", "signer": "Morgan Hale"}


@pytest.fixture
def alpha(db, two_tenants, monkeypatch):
    seed_tenant(db, two_tenants[0])
    monkeypatch.setattr(export, "pdf_available", lambda: False)  # the PDF's own page, as the browser prints it
    return two_tenants[0]


@pytest.fixture
def staff(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    return client


def _save(db, **parts):
    db.execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (stationery.KEY, stationery.dump(stationery.clean(parts))),
    )
    db.commit()


def _drawn(client, tenant_id, query="", key="licences"):
    answer = client.get(f"/tenants/{tenant_id}/data/{key}.pdf{query}")
    assert answer.status_code == 200, answer.status_code
    page = answer.text
    return {
        "style": re.search(r"report-(\w+)\.css", page)[1],
        "letter": 'class="letter' in page,
        "legal": "Important information" in page,
        "page": page,
    }


def _menu(client, tenant_id, key="licences") -> str:
    page = client.get(f"/tenants/{tenant_id}/data/{key}").text
    return re.search(r'<form class="pdf-part".*?</form>', page, re.S)[0]


def _ticked(menu: str) -> dict:
    return {name: " checked" in rest for name, rest in re.findall(r'name="(letter|legal)" value="1"([^>]*)>', menu)}


def test_the_menu_has_both_styles_the_other_looks_and_the_ticks(staff, db, alpha):
    menu = _menu(staff, alpha)
    assert re.findall(r'name="as" value="(\w+)"', menu) == ["summary", "detailed", "number", "board"]
    assert "Set up a cover letter" in menu and _ticked(menu) == {"legal": True}
    _save(db, **LETTER, summary_look="board")
    menu = _menu(staff, alpha)
    assert re.findall(r'name="as" value="(\w+)"', menu) == ["summary", "detailed", "magazine", "number"]
    assert _ticked(menu) == {"letter": True, "legal": True}


def test_each_style_is_drawn_as_itself(staff, alpha):
    for asked, drawn in (("detailed", "detailed"), ("summary", "magazine"), ("number", "number"), ("board", "board")):
        assert _drawn(staff, alpha, f"?as={asked}")["style"] == drawn
    assert _drawn(staff, alpha)["style"] == _drawn(staff, alpha, "?as=nonsense")["style"] == "detailed"


def test_a_changed_tick_is_kept_for_that_person_until_it_matches_the_settings_again(staff, db, alpha):
    _save(db, **LETTER)
    assert _drawn(staff, alpha, "?as=summary&chosen=1&letter=1&legal=1")["letter"]
    kept = lambda: json.loads(db.execute("SELECT pdf FROM users WHERE username = 'admin'").fetchone()[0] or "{}")  # noqa: E731
    assert not kept()
    without = _drawn(staff, alpha, "?as=summary&chosen=1")
    assert not without["letter"] and not without["legal"]
    assert kept() == {"letter": False, "legal": False} and _ticked(_menu(staff, alpha)) == {
        "letter": False,
        "legal": False,
    }
    assert not _drawn(staff, alpha)["letter"]  # a plain link is as they last had it
    _drawn(staff, alpha, "?as=summary&chosen=1&letter=1&legal=1")
    assert not kept() and _ticked(_menu(staff, alpha)) == {"letter": True, "legal": True}


def test_a_client_gets_the_summary_as_the_msp_set_it_and_cannot_change_it(client, db, alpha):
    _save(db, **LETTER)
    make_user(db, "clare", role="client", tenants=(alpha,))
    login(client, "clare")
    menu = _menu(client, alpha)
    assert _ticked(menu) == {} and "Set up" not in menu
    for query in ("", "?chosen=1", "?as=summary&chosen=1&letter=&legal="):
        got = _drawn(client, alpha, query)
        assert got["letter"] and got["legal"], query
    assert _drawn(client, alpha)["style"] == "magazine" and _drawn(client, alpha, "?as=detailed")["letter"]
    assert not db.execute("SELECT pdf FROM users WHERE username = 'clare'").fetchone()[0]


def test_what_a_summary_looks_like_for_everyone_and_for_one_client(staff, db, alpha, two_tenants):
    _save(db, summary_look="number")
    assert _drawn(staff, alpha, "?as=summary")["style"] == "number"
    client_settings.save(db, alpha, client_settings.STATIONERY_KEY, stationery.dump({"summary_look": "board"}), "admin")
    db.commit()
    assert _drawn(staff, alpha, "?as=summary")["style"] == "board"
    assert _drawn(staff, two_tenants[1], "?as=summary")["style"] == "number"


def test_a_letter_goes_to_the_clients_only_named_contact(staff, db, alpha):
    _save(db, **LETTER)
    assert "Dear Alpha Ltd," in _drawn(staff, alpha, "?as=summary")["page"]
    contact = "INSERT INTO contacts (tenant_id, name, email, created_at) VALUES (?, ?, ?, '2026')"
    db.execute(contact, (alpha, "Priya Shah", "priya@alpha.example"))
    db.commit()
    assert "Dear Priya Shah," in _drawn(staff, alpha, "?as=summary")["page"]
    db.execute(contact, (alpha, "Sam Reid", "sam@alpha.example"))
    db.commit()
    assert "Dear Alpha Ltd," in _drawn(staff, alpha, "?as=summary")["page"]


def test_links_into_microsoft_are_only_in_a_detailed_pdf(staff, alpha):
    page = _drawn(staff, alpha, "?as=detailed", key="conditional-access")["page"]
    outside = set(re.findall(r'href="(https?://[^"]+)"', page))
    assert outside and all(re.match(r"https://[\w.-]+\.(microsoft|sharepoint|azure|office)\.com/", u) for u in outside)


def test_a_form_stores_only_what_differs_from_the_settings():
    own = stationery.Stationery(**LETTER)
    assert pc.parse(pc.from_form({"pdf_style": "detailed", "pdf_letter": "1", "pdf_legal": "1"}, own)) == pc.Choice(
        pc.DETAILED
    )
    left = pc.parse(pc.from_form({"pdf_style": "summary"}, own))
    assert (left.style, left.letter, left.legal) == (pc.SUMMARY, False, False)
    assert pc.parse(pc.from_form({"pdf_style": "../x"}, own)).style == pc.SUMMARY
    assert pc.emailed({"pdf": ""}).style == pc.DETAILED  # set up before there was a choice: as it was


def test_a_scheduled_pdf_is_made_as_the_schedule_says(app, db, alpha, monkeypatch):
    made = []
    monkeypatch.setattr(delivery.export, "pdf_available", lambda: True)
    monkeypatch.setattr(delivery.export, "to_pdf", lambda page, base: made.append(page) or b"%PDF")
    _save(db, **LETTER)
    sid = _schedule(db, alpha, [delivery.add_contact(db, alpha, "IT", "it@alpha.com")], include_xlsx=0)
    tenant = store.get_tenant(db, alpha)

    def sent(stored: str) -> dict:
        db.execute("UPDATE email_schedules SET pdf = ? WHERE id = ?", (stored, sid))
        choice = pc.emailed(db.execute("SELECT * FROM email_schedules WHERE id = ?", (sid,)).fetchone())
        made.clear()
        delivery._attachments(app, db, tenant, ["review"], False, datetime.now(UTC), pdf=choice)
        (page,) = made
        return {"style": re.search(r"report-(\w+)\.css", page)[1], "letter": 'class="letter' in page}

    assert sent("") == {"style": "detailed", "letter": True}  # from before there was a choice
    assert sent(pc.Choice("summary").dump()) == {"style": "magazine", "letter": True}
    assert sent(pc.Choice("summary", letter=False).dump()) == {"style": "magazine", "letter": False}


def test_a_report_about_several_clients_has_no_letter(staff, db, alpha):
    _save(db, **LETTER | {"letter_on": "every"})
    assert _drawn(staff, alpha)["letter"]
    for style in ("summary", "detailed"):
        for url in ("/upcoming.pdf", "/across/licences.pdf"):
            page = staff.get(f"{url}?as={style}")
            assert page.status_code == 200 and 'class="letter' not in page.text, (url, style)


def test_us_letter_fits_the_magazine_to_its_page(staff, db, alpha):
    assert "279.4mm" not in _drawn(staff, alpha, "?as=summary")["page"]
    _save(db, paper="letter")
    assert ".cover{height:279.4mm}" in _drawn(staff, alpha, "?as=summary")["page"]
    assert "279.4mm" not in _drawn(staff, alpha, "?as=detailed")["page"]


def test_only_the_msps_own_copies_link_into_a_clients_microsoft_365(app, staff, db, alpha, monkeypatch):
    into = re.compile(r'href="https://(?!learn\.)[\w.-]+\.(?:microsoft|azure)\.com/')
    assert into.search(_drawn(staff, alpha, "?as=detailed", key="mfa")["page"])
    make_user(db, "clare", role="client", tenants=(alpha,))
    clare = app.test_client()
    login(clare, "clare")
    for style in ("detailed", "summary"):
        assert not into.search(_drawn(clare, alpha, f"?as={style}", key="mfa")["page"]), style
        assert not into.search(clare.get(f"/tenants/{alpha}/report.pdf?as={style}").text), style

    made = []
    monkeypatch.setattr(delivery.export, "pdf_available", lambda: True)
    monkeypatch.setattr(delivery.export, "to_pdf", lambda page, base: made.append(page) or b"%PDF")
    team, client = delivery.add_contact(db, None, "Us", "us@msp.com"), delivery.add_contact(db, alpha, "IT", "it@a.com")
    for contacts, links in (([team], True), ([team, client], False)):
        sid = _schedule(db, alpha, contacts, reports=["review"], include_xlsx=0)
        row = db.execute("SELECT * FROM email_schedules WHERE id = ?", (sid,)).fetchone()
        made.clear()
        delivery.client_file(app, db, row, store.get_tenant(db, alpha), 0)
        assert made and bool(into.search("".join(made))) == links, contacts


@pytest.mark.parametrize("style", ["detailed", "summary", "number", "board"])
def test_what_was_left_out_of_a_months_glance_stays_out(staff, db, alpha, style):
    url = f"/tenants/{alpha}/report.pdf?as={style}"
    glance = re.compile(r"Where it is</h3>|class=\"legend\"|checks passed|serious problems? (?:is|are) still open")
    assert glance.search(staff.get(url).text)
    for part in ("breakdown", "summary"):
        month_end.leave_out(db, alpha, month_end.current_period("UTC"), f"part:{part}", "admin")
    db.commit()
    page = staff.get(url)
    assert page.status_code == 200 and not glance.search(page.text), glance.search(page.text)
