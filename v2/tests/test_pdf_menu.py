"""Choosing what a PDF is: Summary or Detailed, the other looks, and the two ticks, wherever a PDF is asked for."""

import json
import re
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest

from officesentry import client_settings, delivery, month_end, standards, store
from officesentry.reports import detailed, export, monthly_review, paper_names, review_papers, stationery, summary
from officesentry.reports import pdf_choice as pc
from officesentry.times import ISO

from .conftest import login, make_user
from .seed import seed_tenant
from .test_email import _schedule

LETTER = {"letter": True, "letter_on": "every", "letter_text": "Here it is.", "signer": "Morgan Hale"}

ACTION = {"id": 1, "title": "Move the archive", "status": "planned", "status_label": "Planned"}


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
            assert "for All clients" not in page.text and "Important information" not in page.text, (url, style)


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
    glance = re.compile(
        r"Where it is</h3>|class=\"legend\"|checks passed|serious problems?(?: in this report)? (?:is|are) still open"
    )
    assert glance.search(staff.get(url).text)
    for part in ("breakdown", "summary"):
        month_end.leave_out(db, alpha, month_end.current_period("UTC"), f"part:{part}", "admin")
    db.commit()
    page = staff.get(url)
    assert page.status_code == 200 and not glance.search(page.text), glance.search(page.text)


def test_a_month_says_what_was_done_and_what_is_still_owed(staff, db, alpha):
    """In both, as the web page has them, and each leaves with its own part of the month."""
    now = datetime.now(UTC).strftime(ISO)
    group = db.execute("INSERT INTO tenant_groups (name, created_at) VALUES ('Gold clients', ?)", (now,)).lastrowid
    db.execute("INSERT INTO tenant_group_members (group_id, tenant_id) VALUES (?, ?)", (group, alpha))
    failing = [
        r["rule_key"]
        for r in db.execute(
            "SELECT DISTINCT rule_key FROM findings WHERE tenant_id = ? AND resolved_at IS NULL LIMIT 6", (alpha,)
        )
    ]
    assert len(failing) == 6
    standards.save(db, None, "Gold care", set(failing), {group}, "admin", True)
    for title, status in (("Turned on the audit log", "done"), ("Replace two laptops", "planned")):
        db.execute(
            "INSERT INTO report_actions (tenant_id, title, status, created_at, updated_at, done_at) VALUES"
            " (?, ?, ?, ?, ?, ?)",
            (alpha, title, status, now, now, now if status == "done" else None),
        )
    db.commit()
    parts = {
        "did": ("Turned on the audit log", "Turned on the audit log"),
        "standard": ("Promised, and not right yet", "What we promised"),
    }
    said = {style: staff.get(f"/tenants/{alpha}/report.pdf?as={style}").text for style in ("summary", "detailed")}
    for of_summary, of_detailed in parts.values():
        assert of_summary in said["summary"] and of_detailed in said["detailed"]
    owed = said["summary"].split(parts["standard"][0])[1].split("</ul>")[0]
    assert 1 <= owed.count("<li>") <= 4
    for part, (of_summary, of_detailed) in parts.items():
        month_end.leave_out(db, alpha, month_end.current_period("UTC"), f"part:{part}", "admin")
        db.commit()
        assert of_summary not in staff.get(f"/tenants/{alpha}/report.pdf?as=summary").text
        assert of_detailed not in staff.get(f"/tenants/{alpha}/report.pdf?as=detailed").text


@pytest.mark.parametrize("part, title", [("month_chart", "Problems found and fixed"), ("secure_score", "Secure Score")])
def test_a_months_charts_can_be_left_out(part, title):
    known = SimpleNamespace(found=3, fixed=1, month=datetime(2026, 11, 1))
    score = [(date(2026, 11, 1), 34.0), (date(2026, 11, 2), 38.0)]
    report = SimpleNamespace(months=[known, known], months_columns=lambda **_: "<svg/>", secure_score=score)
    month = SimpleNamespace(report=report, off=[], on=lambda p: p not in month.off)
    drawn = lambda: [t for t, *_ in review_papers.Month.charts.fget(month)]  # noqa: E731
    assert any(title in t for t in drawn())
    month.off = [part]
    assert drawn() and not any(title in t for t in drawn())


def test_a_summary_has_peoples_names_and_no_admin_pages(staff, db, alpha):
    page = _drawn(staff, alpha, "?as=summary", "mfa")["page"]
    people = paper_names.of(db, store.get_tenant(db, alpha))()
    assert people
    assert not [a for a in people if a in page.lower()]
    assert not re.search(r'href="https://(?:entra|admin|intune|security)\.', page)


@pytest.mark.parametrize("style", ["magazine", "board", "number", "detailed"])
def test_a_month_puts_whats_serious_before_what_the_msp_typed(staff, db, alpha, style):
    """The cover is about the worst thing open, so what we recommend can't open with cheaper storage. A list somebody
    typed is never said to be in order of how serious it is."""
    now = "2026-07-01T00:00:00Z"

    def add(title, status, rule=None):
        db.execute(
            "INSERT INTO report_actions (tenant_id, title, status, rule_key, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (alpha, title, status, rule, now, now),
        )
        db.commit()

    add("Move the archive to cheaper storage", "planned")
    drawn = lambda: staff.get(f"/tenants/{alpha}/report.pdf?as={style}").text  # noqa: E731
    page = drawn()
    top = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    assert top.severity in ("critical", "high")
    first = summary.fix_first(monthly_review.build(db, store.get_tenant(db, alpha)), [ACTION]).lead[0]
    assert page.index(first.title) < page.index("What else we recommend") < page.index("Move the archive")
    assert "Nothing is waiting on a decision" not in page

    add("Buy two laptops", "waiting")
    page = drawn()
    assert page.index(first.title) < page.index("What needs a decision") < page.index("Buy two laptops")
    assert page.index("Buy two laptops") < page.index("Move the archive")


def test_only_a_month_with_something_serious_is_put_in_order(db, alpha):
    report = monthly_review.build(db, store.get_tenant(db, alpha))
    assert summary.fix_first(report, []) is None
    made = summary.fix_first(report, [ACTION])
    assert all(d.severity in ("critical", "high") and not d.request for d in made.lead)
    assert [d.title for d in made.rest] == ["Move the archive"]
    report.results = [r for r in report.results if r.severity not in ("critical", "high")]
    assert summary.fix_first(report, [ACTION]) is None
    month = review_papers.owner(report, {"actions": [ACTION]}, "Us")
    assert not any("most serious" in foot for _, foot in month.feet) and month.then is None


def test_a_reviews_links_stay_on_one_line():
    sheet = detailed.Detailed()
    sheet.jobs = [detailed.Sheet(f"j{n}", "Fix", "Fix", "Fix these", [], 1, "red", True) for n in range(15)]
    assert 8 > len(sheet.one_line("Monthly review, " + "A" * 60)) > len(sheet.one_line("A" * 110)) > 0
    assert len(sheet.nav) > 8
