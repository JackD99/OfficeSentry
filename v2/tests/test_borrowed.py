"""A column from another report (reports/borrowed.py): matched on Microsoft's id, and only ever shown, saved, downloaded
or sent to somebody who opens the report it's from."""

from __future__ import annotations

import csv
import io
import json
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, delivery, issued, mailer, new_rows, report_access, roles, store
from officesentry import permissions as p
from officesentry.db import utcnow
from officesentry.reports import borrowed, data_reports, defaults, rollups, timeline, views
from officesentry.reports.data_reports import DataReport, Section, UserLink
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import SENT, FakeSMTP, _smtp_ready
from tests.test_limited_roles import _group, _limited

DEPARTMENT = "with=forwarding:all-users/department"
SLUG = "department-from-all-users"
ONLY = f"f=forwarding/{SLUG}:Sales"
HEADING = "Department (All users)"
EMAIL_ONLY = [c for c in p.SEE if c != "reports.identity"]  # opens mailboxes, not who people are


@pytest.fixture(autouse=True)
def _smtp(monkeypatch):
    SENT.clear()
    FakeSMTP.fail_with = None
    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(mailer.smtplib, "SMTP_SSL", FakeSMTP)


def _csv(resp) -> list[list[str]]:
    return list(csv.reader(io.StringIO(resp.get_data().decode("utf-8-sig"))))


def _text(resp) -> str:
    return unescape(resp.get_data(as_text=True))


def _built(db, tenant_id, key="mailboxes", **kwargs):
    t = store.get_tenant(db, tenant_id)
    return t, data_reports.build(db, t, key, datetime.now(UTC), opens=data_reports.everything, **kwargs)


def _lender(db, t, opens=data_reports.everything, **kwargs):
    return borrowed.Lender(db, t, datetime.now(UTC), opens=opens, **kwargs)


def _save(db, user_id, query, key="mailboxes", name="With department") -> int:
    return db.execute(
        "INSERT INTO saved_views (user_id, report_key, name, query, created_at) VALUES (?, ?, ?, ?, ?)",
        (user_id, key, name, views.View.parse(query).query(), utcnow()),
    ).lastrowid


# -- The column itself ---------------------------------------------------------------------------------------


def test_a_column_is_added_and_works_like_any_other(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t, report = _built(db, alpha)
    view = views.View.parse(f"{DEPARTMENT}&{ONLY}&count=forwarding:{SLUG}&sort=forwarding/{SLUG}:asc")
    shown = _lender(db, t).add(report, view)
    assert HEADING not in report.sections[0].columns and not report.sections[0].borrowed  # the report isn't changed
    table = shown.sections[0]
    assert table.columns[-1] == HEADING and table.borrowed[HEADING].by == "Mailbox"
    assert {(str(r[0]), str(r[-1])) for r in table.rows} == {("ann@x.com", "Sales"), ("info@x.com", "Not listed")}
    made = views.apply(shown, view)
    assert {str(r[0]) for r in made.sections[0].rows} == {"ann@x.com"} and "Sales" in made.sections[0].figure
    tv = views.table_view(shown, 0, view, "/x")
    assert tv.columns[-1].lent.title == "All users" and [c.label for c in tv.chips] == [f"{HEADING}: Sales"]
    # Taking the column out takes what it was filtered, sorted and counted by with it.
    assert "all-users" not in tv.columns[-1].toggle_href and "Sales" not in tv.columns[-1].toggle_href


def test_rows_are_matched_on_the_id_never_the_name(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t, report = _built(db, alpha, "devices")
    asked = views.View.parse("with=t:devices/compliance")
    linked = next(s for s in report.sections if s.title == "Managed devices").rows
    laptop, other = next(r for r in linked if str(r[0]) == "LAPTOP-ANN"), "/tenants/1/devices/another-id"
    rows = [
        [UserLink("Renamed", laptop[0].page_href), "a"],
        [UserLink("LAPTOP-ANN", other), "b"],  # the same name, on another computer
        ["LAPTOP-ANN", "c"],  # only a name: nobody can say which it is
    ]
    host = DataReport(
        "autopilot", "T", "", {"id": alpha}, datetime.now(UTC), sections=[Section("T", ["Device", "X"], rows)]
    )
    lent = _lender(db, t).add(host, asked).sections[0]
    assert [str(r[-1]) for r in lent.rows] == [str(laptop[4]), "Not listed", ""]


def test_what_was_never_read_is_not_known(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t, report = _built(db, alpha)
    view = views.View.parse(DEPARTMENT)
    for collector in data_reports.REPORTS["all-users"][2]:
        db.execute("DELETE FROM runs WHERE collector = ?", (collector,))
    unread = _lender(db, t).add(report, view)
    assert {str(r[-1]) for r in unread.sections[0].rows} == {"Not known"}
    assert any("All users" in note for note in unread.notes)


def test_a_past_day_is_joined_on_what_was_read_then(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    now = datetime.now(UTC) + timedelta(minutes=1)
    t, report = _built(db, alpha, as_of=now)
    assert not getattr(report.sections[0].rows[0][0], "page_href", "")  # a past day's report has no links
    lent = _lender(db, t, as_of=now).add(report, views.View.parse(DEPARTMENT)).sections[0]
    assert "Sales" in {str(r[-1]) for r in lent.rows}
    assert not getattr(report.sections[0].rows[0][0], "page_href", "")


def test_what_cannot_be_lent_leaves_a_note_and_a_filter_that_keeps_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t, report = _built(db, alpha)
    view = views.View.parse(f"{DEPARTMENT}&{ONLY}")
    for opens in (None, lambda key: key == "mailboxes"):
        kept = _lender(db, t, opens).add(report, view)
        assert HEADING not in kept.sections[0].columns and "you can't open that report" in kept.notes[-1]
        assert views.apply(kept, view).sections[0].rows == []
        assert not views.table_view(kept, 0, view, "/x").rows
    for query in ("with=forwarding:nope/department", "with=forwarding:all-users/nope"):
        gone = _lender(db, t).add(report, views.View.parse(query))
        assert len(gone.sections[0].columns) == len(report.sections[0].columns) and gone.notes


def test_a_report_that_draws_on_one_you_cannot_open_lends_nothing(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    t = store.get_tenant(db, alpha)
    checked = 0
    for key in data_reports.REPORTS:
        for other in report_access.DECLARED[key].draws_on:
            lender = _lender(db, t, lambda k, other=other: k != other)
            assert lender.refuses(key), (key, other)
            checked += 1
    assert checked


def test_a_private_table_lends_nothing(db, two_tenants):
    row = [UserLink("Ann", "/tenants/1/users/a"), "secret"]
    report = DataReport("k", "K", "", {}, datetime.now(UTC))
    report.sections = [Section("One", ["Who", "What"], [row], private=True)]
    assert borrowed._tables(report) == []
    report.sections[0].private = False
    assert borrowed._tables(report)


# -- Who sees one: every way a report leaves the server --------------------------------------------------------


def test_only_somebody_who_opens_the_other_report_sees_its_column(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "opens-both", role="analyst", tenants=[alpha])
    _limited(db, "mail-only", EMAIL_ONLY, [alpha])
    make_user(db, "their-own", role="client", tenants=[alpha])
    base = f"/tenants/{alpha}/data/mailboxes"

    def sees() -> dict[str, bool]:
        found = {}
        for name, query in {"plain": DEPARTMENT, "only": f"{DEPARTMENT}&{ONLY}"}.items():
            page = client.get(f"{base}?{query}")
            assert page.status_code == 200
            found[f"page {name}"] = "from All users</span></th>" in _text(page)
            rows = _csv(client.get(f"{base}.csv?{query}"))
            found[f"csv {name}"] = HEADING in rows[0]
            if name == "only":
                assert len(rows) == (3 if found["csv only"] else 1)  # nothing kept by a filter nobody applied
            book = load_workbook(io.BytesIO(client.get(f"{base}.xlsx?{query}").get_data()))
            cells = {str(c.value) for sheet in book for row in sheet.iter_rows() for c in row}
            found[f"xlsx {name}"] = "Sales" in cells and HEADING in cells
        return found

    login(client, "opens-both")
    assert set(sees().values()) == {True}
    assert "columns from all-users" in db.execute("SELECT detail FROM audit_log ORDER BY id DESC").fetchone()[0]
    for who in ("mail-only", "their-own"):
        client.post("/logout")
        login(client, who)
        assert set(sees().values()) == {False}, who
        assert "Sales" not in _text(client.get(f"{base}?{DEPARTMENT}")).split("<main")[1], who


def test_the_page_to_choose_one_offers_only_what_you_open(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "opens-both", role="analyst", tenants=[alpha])
    _limited(db, "mail-only", EMAIL_ONLY, [alpha])
    make_user(db, "their-own", role="client", tenants=[alpha])
    url = f"/tenants/{alpha}/data/mailboxes/columns/forwarding"
    login(client, "opens-both")
    page = _text(client.get(f"/tenants/{alpha}/data/mailboxes?sort=forwarding/mailbox:asc"))
    assert f"{url}?sort=" in page
    offered = _text(client.get(f"{url}?sort=forwarding/mailbox:asc&default=off"))
    href = next(h for h in offered.split('href="')[1:] if "all-users%2Fdepartment" in h).split('"')[0]
    assert "sort=" in href and "default=off" in href and "from All users" in _text(client.get(href))
    assert client.get(url.replace(f"/{alpha}/", f"/{bravo}/")).status_code == 404
    assert client.get(url.replace("forwarding", "nope")).location.endswith("/data/mailboxes")
    client.post("/logout")
    login(client, "mail-only")
    page = _text(client.get(url))
    assert "All users" not in page.split("Columns to add")[1] and "Sign-ins" not in page.split("Columns to add")[1]
    client.post("/logout")
    login(client, "their-own")
    assert client.get(url).status_code in (403, 404)
    assert "/columns/" not in _text(client.get(f"/tenants/{alpha}/data/mailboxes"))


def test_in_every_clients_rows_each_client_is_asked_about_by_itself(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    tenants = [store.get_tenant(db, t) for t in two_tenants]
    now, view = datetime.now(UTC), views.View.parse(DEPARTMENT)

    def rows(opens):
        lends = lambda t, snap: _lender(db, t, opens(t["id"]), snap=snap)  # noqa: E731
        return rollups.all_rows(db, tenants, "mailboxes", now, table="forwarding", view=view, lends=lends)

    both = rows(lambda _: data_reports.everything).report.sections[0]
    assert both.columns[-1] == HEADING and [str(r[-1]) for r in both.rows].count("Sales") == 4
    found = rows(lambda t: data_reports.everything if t == alpha else (lambda key: key == "mailboxes"))
    one = found.report.sections[0]
    assert {(r[0], str(r[-1])) for r in one.rows} == {
        ("Alpha Ltd", "Sales"),
        ("Alpha Ltd", "Not listed"),
        ("Bravo Inc", "Not known"),
    }
    assert found.lending == ["Bravo Inc: Department (All users) is “Not known”, because you can't open that report."]
    none = rows(lambda _: lambda key: key == "mailboxes")
    assert HEADING not in none.report.sections[0].columns and "left out" in none.lending[0]
    # And on the page and in its files.
    make_user(db, "opens-both", role="analyst", all_tenants=True)
    _limited(db, "mail-only", EMAIL_ONLY, [alpha, bravo])
    for who, seen in (("opens-both", True), ("mail-only", False)):
        login(client, who)
        page = _text(client.get(f"/across/mailboxes/rows/forwarding?{DEPARTMENT}"))
        assert ("from All users</span></th>" in page) is seen
        got = _csv(client.get(f"/across/mailboxes/rows/forwarding.csv?{DEPARTMENT}&{ONLY}"))
        assert (HEADING in got[0]) is seen and len(got) == (5 if seen else 1)
        client.post("/logout")


def test_the_api_adds_one_or_refuses(client, db, two_tenants):
    from tests.test_api import BASE, issue

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    url = f"{BASE}/clients/{alpha}/reports/mailboxes?table=forwarding&{DEPARTMENT}"
    both = make_user(db, "opens-both", role="analyst", tenants=[alpha])
    got = client.get(f"{url}&{ONLY}", headers=issue(db, both)[1])
    table = got.json["data"]["tables"][0]
    assert table["columns"][-1] == HEADING and table["rows_total"] == 2
    mail_only = _limited(db, "mail-only", [*EMAIL_ONLY, "api.tokens"], [alpha])
    refused = client.get(url, headers=issue(db, mail_only)[1])
    assert refused.status_code == 400 and refused.json["error"]["code"] == "bad_view" and "Sales" not in refused.text


# -- Saved, set as a default, emailed ----------------------------------------------------------------------------


def test_a_team_default_leaves_them_out(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    query = f"{DEPARTMENT}&{ONLY}&hide=forwarding/set-by&count=forwarding:{SLUG}"
    page = client.post("/admin/report-defaults/mailboxes", data={"query": query}, follow_redirects=True)
    assert "Columns from other reports aren't in it" in _text(page)
    assert defaults.query(db, "mailboxes") == "hide=forwarding%2Fset-by"


def _schedule(db, alpha, contact, query, by="owner", fmt="csv") -> int:
    schedule_id = db.execute(
        "INSERT INTO email_schedules (kind, tenant_id, reports, frequency, day_of_month, hour, enabled, created_at)"
        " VALUES ('report', ?, '[]', 'monthly', 1, 8, 1, ?)",
        (alpha, utcnow()),
    ).lastrowid
    user = db.execute("SELECT id FROM users WHERE username = ?", (by,)).fetchone()
    view_id = _save(db, user["id"], query)
    delivery.set_recipients(db, "schedule", schedule_id, [contact])
    view = delivery.ScheduledView("mailboxes", "With department", query, fmt, view_id)
    delivery.set_schedule_views(db, schedule_id, [view])
    return schedule_id


def _row(db, schedule_id):
    return db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule_id,)).fetchone()


def test_an_email_goes_only_to_people_who_open_both(app, db, vault, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _smtp_ready(db)
    make_user(db, "owner")
    make_user(db, "both@msp.com", role="analyst", tenants=[alpha])
    _limited(db, "mail-only@msp.com", EMAIL_ONLY, [alpha])
    ids = [delivery.add_contact(db, None, "", a) for a in ("both@msp.com", "mail-only@msp.com")]
    plain = _schedule(db, alpha, ids[0], "sort=forwarding/mailbox:asc", fmt="xlsx")
    delivery.set_recipients(db, "schedule", plain, ids)
    assert len(delivery.who_gets(db, _row(db, plain))[0]) == 2
    query = f"{DEPARTMENT}&{ONLY}"
    delivery.set_schedule_views(db, plain, [delivery.ScheduledView("mailboxes", "V", query, "csv")])
    gets, left = delivery.who_gets(db, _row(db, plain))
    assert [c["email"] for c in gets] == ["both@msp.com"] and [x.email for x in left] == ["mail-only@msp.com"]
    with app.app_context():
        assert delivery.send_schedule(app, db, vault, _row(db, plain), trigger="manual", user="owner") is None
    (msg,) = [sent[2] for sent in SENT if sent[0] == "send"]
    (part,) = msg.iter_attachments()
    rows = list(csv.reader(io.StringIO(part.get_payload(decode=True).decode("utf-8-sig"))))
    assert rows[0][-1] == HEADING and [r[1] for r in rows[1:]] == ["ann@x.com", "ann@x.com"]
    # The copy kept in the report history says what it holds, and both ways of reading that ask for both reports.
    kinds = [r["kind"] for r in db.execute("SELECT kind FROM issued_reports")]
    assert kinds == ["view:mailboxes+all-users"]


def test_a_kept_file_opens_only_for_those_who_open_both(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    kind = report_access.view_kind("mailboxes", ["all-users", "mailboxes"])
    assert kind == "view:mailboxes+all-users"
    assert report_access.sent_report_capabilities(db, kind) == {"reports.email", "reports.identity"}
    assert report_access.sent_report_capabilities(db, "view:mailboxes+gone") == set(p.KEYS)
    assert timeline._file_opens(db, kind, lambda key: True)
    assert not timeline._file_opens(db, kind, lambda key: key == "mailboxes")
    assert not timeline._file_opens(db, kind, lambda key: key == "all-users")
    file = issued.IssuedFile(kind, "Mailboxes: With department", "kept-copy.csv", "text/csv", b"Sales")
    issued.archive(db, alpha, [file], period="2026-10", trigger="manual", user="x", to=[], bcc=[], now=utcnow())
    n = db.execute("SELECT id FROM issued_reports").fetchone()[0]
    make_user(db, "opens-both", role="analyst", tenants=[alpha])
    _limited(db, "mail-only", EMAIL_ONLY, [alpha])
    make_user(db, "their-own", role="client", tenants=[alpha])

    def opens(who) -> bool:
        login(client, who)
        listed = "With department" in _text(client.get(f"/tenants/{alpha}/report-history"))
        got = client.get(f"/tenants/{alpha}/report-history/{n}").status_code == 200
        client.post("/logout")
        assert listed == got, who
        return got

    assert opens("opens-both") and not opens("mail-only")
    client_portal.save(db, client_portal.EVERYTHING, "x")
    assert opens("their-own")
    client_portal.save(
        db, client_portal.Choice(pages=frozenset({"reports", "emails"}), reports=frozenset({"mailboxes"})), "x", alpha
    )
    assert not opens("their-own")


def test_an_email_follows_a_saved_view_only_while_its_owner_opens_every_report_in_it(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _limited(db, "mail-only", [*EMAIL_ONLY, "emails.manage"], [alpha])
    contact = delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    schedule_id = _schedule(db, alpha, contact, "sort=forwarding/mailbox:asc", by="mail-only")
    db.execute(
        "INSERT INTO contact_choices (contact_id, reason, choice, schedule_id, decided_at, decided_by)"
        " VALUES (?, 'access', 'keep', ?, ?, 'x')",
        (contact, schedule_id, utcnow()),
    )
    login(client, "mail-only")

    def saved(query):
        form = {"tenant_id": alpha, "query": query, "name": "With department"}
        text = _text(client.post("/reports/mailboxes/views", data=form, follow_redirects=True))
        return text, delivery.schedule_views(db, schedule_id)[0].query

    text, sent = saved("sort=forwarding/mailbox:desc")
    assert "sort=forwarding%2Fmailbox%3Adesc" == sent
    text, sent = saved(DEPARTMENT)
    assert sent == "sort=forwarding%2Fmailbox%3Adesc" and "keeps the version from before" in text
    view_id = db.execute("SELECT id FROM saved_views").fetchone()[0]
    form = _text(client.get(f"/tenants/{alpha}/schedules/new"))
    assert f'value="s{view_id}"' not in form
    # Somebody who does open both can, and then the email is no longer one for whoever only opens the mailboxes.
    client.post("/logout")
    uid = make_user(db, "opens-both", role="admin")
    db.execute("UPDATE saved_views SET user_id = ?", (uid,))
    login(client, "opens-both")
    text, sent = saved(DEPARTMENT)
    assert "all-users" in sent and "will use the new version" in text
    assert not db.execute("SELECT 1 FROM contact_choices").fetchone()  # asked about again: it sends more now
    client.post("/logout")
    login(client, "mail-only")
    assert "can change it" in _text(client.get(f"/schedules/{schedule_id}/edit", follow_redirects=True))
    page = client.get(f"/schedules/{schedule_id}/preview", follow_redirects=True)
    assert "can preview it" in _text(page) and client.get(f"/schedules/{schedule_id}/preview/body").status_code == 403


def test_a_views_email_across_clients_asks_the_same(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    uid = make_user(db, "owner")
    view_id = _save(db, uid, DEPARTMENT)
    schedule_id = db.execute(
        "INSERT INTO email_schedules (kind, reports, frequency, day_of_week, hour, enabled, created_at)"
        " VALUES ('digest', ?, 'weekly', 0, 8, 1, ?)",
        (json.dumps([delivery.VIEWS_KEY]), utcnow()),
    ).lastrowid
    chosen = [delivery.ScheduledView("mailboxes", "V", DEPARTMENT, "csv", view_id)]
    delivery.set_schedule_views(db, schedule_id, chosen)
    needs = delivery.schedule_needs(db, _row(db, schedule_id))
    assert needs.clients[bravo] == {"reports.email", "reports.identity"}
    data = delivery.views_data(db, delivery.schedule_views(db, schedule_id), None, datetime.now(UTC))
    section = data["views"][0].report.sections[0]
    assert section.columns[-1] == HEADING and [str(r[-1]) for r in section.rows].count("Sales") == 4
    _limited(db, "settings", [*EMAIL_ONLY, "settings.manage", "emails.manage"], [alpha, bravo])
    login(client, "settings")
    assert client.get(f"/schedules/{schedule_id}/edit").status_code in (302, 403, 404)


def test_a_list_of_whats_new_cant_have_one():
    assert new_rows.why_not(views.View.parse(DEPARTMENT)) and not new_rows.why_not(views.View.parse("hide=a/b"))


def test_a_clients_own_people_are_only_sent_columns_from_reports_their_portal_shows(
    client, app, db, vault, two_tenants
):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _smtp_ready(db)
    make_user(db, "admin")
    theirs, team = (
        delivery.add_contact(db, alpha, "IT", "it@alpha.com"),
        delivery.add_contact(db, None, "", "us@msp.com"),
    )
    schedule_id = _schedule(db, alpha, theirs, f"{DEPARTMENT}&{ONLY}", by="admin")

    def shows(*reports):
        client_portal.save(db, client_portal.Choice(frozenset(), frozenset(reports)), "admin", tenant_id=alpha)

    def sent(*contacts) -> list[list[str]]:
        delivery.set_recipients(db, "schedule", schedule_id, contacts)
        with app.app_context():
            assert delivery.send_schedule(app, db, vault, _row(db, schedule_id), trigger="manual", user="admin") is None
        (part,) = [s[2] for s in SENT if s[0] == "send"][-1].iter_attachments()
        text = part.get_payload(decode=True).decode("utf-8-sig")
        kept = delivery.client_file(app, db, _row(db, schedule_id), store.get_tenant(db, alpha), 0)[2]
        assert (HEADING in kept.decode("utf-8-sig")) is (HEADING in text)  # the file looked at first is the same
        return list(csv.reader(io.StringIO(text)))

    login(client, "admin")
    preview = f"/schedules/{schedule_id}/preview"
    shows("mailboxes")
    rows = sent(theirs, team)
    assert HEADING not in rows[0] and not any("Sales" in r or "ann@x.com" in r for r in rows)
    assert "Columns from All users are left out" in _text(client.get(preview))
    assert HEADING in sent(team)[0] and "are left out" not in _text(client.get(preview))
    shows("mailboxes", "all-users")
    assert HEADING in sent(theirs, team)[0] and "are left out" not in _text(client.get(preview))


def test_a_views_email_isnt_widened_to_a_client_where_you_cant_open_the_other_report(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    uid = _limited(db, "settings", [*p.SEE, "settings.manage", "emails.manage"])
    db.execute("UPDATE users SET all_tenants = 1 WHERE id = ?", (uid,))
    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    roles.set_overrides(db, "admin", user, [roles.Override("reports.identity", bravo, False)])
    group = _group(db, "Alpha only", [alpha])
    schedule_id = _schedule(db, alpha, delivery.add_contact(db, None, "", "us@msp.com"), DEPARTMENT, by="settings")
    db.execute(
        "UPDATE email_schedules SET kind = 'digest', tenant_id = NULL, group_id = ?, reports = ? WHERE id = ?",
        (group, json.dumps([delivery.VIEWS_KEY]), schedule_id),
    )
    login(client, "settings")
    kept = delivery.schedule_views(db, schedule_id)[0].id
    contact = delivery.recipients(db, "schedule", schedule_id)[0]["id"]
    form = {"views": [f"k{kept}"], "contacts": [contact], "frequency": "weekly", "day_of_week": 0, "hour": 8}
    page = client.post(f"/schedules/{schedule_id}/edit", data={**form, "group_id": ""}, follow_redirects=True)
    assert "can't open for every client here" in _text(page)
    assert _row(db, schedule_id)["group_id"] == group
