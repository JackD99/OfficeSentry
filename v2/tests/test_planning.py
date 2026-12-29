"""Planning's pages as they're used (2.32): what goes out and stopping it, the short page a month is approved from,
asking an engineer, one reason at a time for what's left out, several projects at once, and who can't take a job."""

from __future__ import annotations

import re
from html import unescape

import pytest

from officesentry import delivery, formatting, issued, month_end, projects, review_questions, setup_guide, store
from officesentry.db import transaction
from officesentry.reports import kept_review
from officesentry.web import saving
from officesentry.web.home import refused
from tests import test_old_findings as old
from tests.conftest import login as sign_in
from tests.conftest import make_user
from tests.seed import seed_tenant
from tests.test_month_end import PERIOD, _plan
from tests.test_roles import role_user

JSON = {"Accept": "application/json"}


def login(client, username) -> None:
    client.post("/logout")
    sign_in(client, username)


def text(resp) -> str:
    assert resp.status_code == 200, resp.status_code
    return resp.get_data(as_text=True)


@pytest.fixture
def planned(db, client, two_tenants):
    """Alpha on a plan with old findings, seen by an engineer and an account manager who don't see Bravo."""
    alpha, bravo = two_tenants
    old.add(db, alpha)
    make_user(db, "boss", all_tenants=True)
    role_user(db, "ann", "account_manager", tenants=[alpha])
    role_user(db, "eng", "second_line", tenants=[alpha])
    role_user(db, "desk", "first_line", tenants=[alpha])
    role_user(db, "far", "second_line", tenants=[bravo])
    login(client, "boss")
    _plan(client, [alpha])
    return alpha


def uid(db, name) -> int:
    return db.execute("SELECT id FROM users WHERE username = ?", (name,)).fetchone()[0]


# -- What goes out, and stopping it ------------------------------------------------------------------------------


def test_stopping_a_clients_reports_holds_until_somebody_starts_them(client, db, planned):
    s = db.execute("SELECT * FROM email_schedules WHERE tenant_id = ?", (planned,)).fetchone()
    login(client, "ann")
    assert f"/schedules/{s['id']}/toggle" in text(client.get("/emails"))
    client.post(f"/schedules/{s['id']}/toggle", data={"to": "stop"})
    tenant = store.get_tenant(db, planned)
    assert month_end.stopped(db, planned)
    # Saving the plan again doesn't start it, and nothing is approved or sent meanwhile.
    login(client, "boss")
    plan = db.execute("SELECT * FROM report_plans").fetchone()
    with transaction(db):
        month_end.apply_plan(db, plan, [planned], "boss", "UTC")
    assert month_end.stopped(db, planned)
    assert month_end.nothing_to_send(db, tenant, plan)
    assert "are stopped" in text(client.get(f"/reporting/{PERIOD}/{planned}"))
    client.post(f"/schedules/{s['id']}/toggle", data={"to": "start"})
    assert not month_end.stopped(db, planned)


def test_retry_never_sends_what_somebody_stopped(client, db, planned, monkeypatch):
    for sender in ("send_schedule", "_send_copies"):
        monkeypatch.setattr(delivery, sender, lambda *a, **k: pytest.fail("sent"))
    schedule = db.execute(
        "INSERT INTO email_schedules (tenant_id, kind, frequency, hour, enabled, created_at)"
        " VALUES (?, 'report', 'monthly', 8, 0, '2026-01-01T00:00:00Z')",
        (planned,),
    ).lastrowid
    alert = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, enabled, created_at) VALUES (?, 'high', 0, '2026-01-01')",
        (planned,),
    ).lastrowid
    for column, value in (("schedule_id", schedule), ("alert_id", alert)):
        failed = db.execute(
            f"INSERT INTO email_deliveries (tenant_id, kind, {column}, subject, recipients, status,"  # noqa: S608
            " payload, retry_at, created_at)"
            " VALUES (?, 'alert', ?, 'Late', 'it@alpha.com', 'failed', '[1]', '2026-01-02T00:00:00Z',"
            " '2026-01-01T00:00:00Z')",
            (planned, value),
        ).lastrowid
        page = text(client.post(f"/deliveries/{failed}/retry", follow_redirects=True))
        assert "Somebody stopped this email, so nothing was sent." in page and "failed again" not in page
        # It's still down to be tried again, for when somebody starts it.
        assert db.execute("SELECT retry_at FROM email_deliveries WHERE id = ?", (failed,)).fetchone()[0]


def test_somebody_without_the_right_cant_stop_an_email(client, db, planned):
    s = db.execute("SELECT id FROM email_schedules WHERE tenant_id = ?", (planned,)).fetchone()[0]
    for who, code in (("desk", 403), ("far", 404)):
        login(client, who)
        assert client.post(f"/schedules/{s}/toggle", data={"to": "stop"}).status_code in (403, code)
    assert not month_end.stopped(db, planned)


# -- The review, and asking about it -----------------------------------------------------------------------------


def test_a_review_is_approved_from_one_page_and_its_evidence_is_a_click_away(client, db, planned):
    login(client, "ann")
    page = text(client.get(f"/reporting/{PERIOD}/{planned}"))
    evidence = f"/reporting/{PERIOD}/{planned}/evidence"
    for part in ("changed-since", "reads", "decide", "questions", "approve"):
        assert f'id="{part}"' in page
    assert f'href="{evidence}"' in page and f'data-evidence="{evidence}"' in page
    behind = text(client.get(evidence))
    assert 'id="notes"' in behind and 'id="contents"' in behind and 'id="approve"' not in behind
    login(client, "far")
    assert client.get(f"/reporting/{PERIOD}/{planned}").status_code == 404
    assert client.get(evidence).status_code == 404


def test_a_question_goes_to_somebody_who_can_open_the_review_and_the_answer_comes_back(client, db, planned):
    url = f"/reporting/{PERIOD}/{planned}"
    login(client, "ann")
    asked = re.search(r'<select name="of".*?</select>', text(client.get(url)), re.S)[0]
    assert ">eng<" in asked and ">boss<" in asked
    assert not any(f">{name}<" in asked for name in ("desk", "far", "ann"))  # can't open it, can't see the client, self
    for name in ("desk", "far", "ann"):
        client.post(f"{url}/ask", data={"of": uid(db, name), "question": "Is it safe?"})
    assert not db.execute("SELECT COUNT(*) FROM review_questions").fetchone()[0]
    client.post(f"{url}/ask", data={"of": uid(db, "eng"), "question": "Is it <b>safe</b>?"})
    q = db.execute("SELECT * FROM review_questions").fetchone()
    assert "Is it &lt;b&gt;safe&lt;/b&gt;?" in text(client.get(url)) and "Not answered yet" in text(client.get(url))

    # Only whoever was asked has it on My work, and only while they see the client.
    login(client, "boss")
    assert "Questions for you" not in text(client.get("/my-work"))
    login(client, "far")
    assert client.post(f"/review-questions/{q['id']}", data={"answer": "No"}).status_code == 404
    login(client, "desk")
    assert client.post(f"/review-questions/{q['id']}", data={"answer": "No"}).status_code == 403
    login(client, "eng")
    assert "Questions for you" in text(client.get("/my-work"))
    client.post(f"/review-questions/{q['id']}", data={"answer": "Yes, until Friday"})
    assert "Questions for you" not in text(client.get("/my-work"))
    client.post(f"/review-questions/{q['id']}", data={"answer": "Changed my mind"})
    assert review_questions.get(db, q["id"])["answer"] == "Yes, until Friday"  # the first answer stays
    login(client, "ann")
    assert "Yes, until Friday" in text(client.get(url))
    said = " ".join(r[0] or "" for r in db.execute("SELECT detail FROM audit_log WHERE action LIKE 'report_question%'"))
    assert "safe" not in said and "Friday" not in said


def test_a_question_stops_waiting_for_somebody_who_lost_the_client(client, db, planned):
    login(client, "ann")
    client.post(f"/reporting/{PERIOD}/{planned}/ask", data={"of": uid(db, "eng"), "question": "Is it safe?"})
    db.execute("DELETE FROM user_tenants WHERE user_id = ?", (uid(db, "eng"),))
    login(client, "eng")
    assert "Is it safe?" not in text(client.get("/my-work"))


# -- Leaving a serious problem out -------------------------------------------------------------------------------


def test_months_running_are_counted_back_from_this_one(db, two_tenants):
    alpha, _ = two_tenants
    old.add(db, alpha, key="admin_mfa", severity="high")
    for period, included in (("2026-04", 0), ("2026-05", 1), ("2026-06", 0), ("2026-07", 0)):
        db.execute(
            "INSERT INTO report_decisions (tenant_id, period, rule_key, included, reason, severity, about, decided_by,"
            " decided_at) VALUES (?, ?, 'admin_mfa', ?, 'On the next visit', 'high', '[]', 'ann', '')",
            (alpha, period, included),
        )
        db.execute(
            "INSERT OR IGNORE INTO report_hidden (tenant_id, period, item, created_by, created_at)"
            " VALUES (?, '2026-08', 'check:admin_mfa', 'ann', '')",
            (alpha,),
        )
    found = month_end.unseen(db, alpha, "2026-08")
    assert [(p.months, p.decided) for p in found if p.key == "admin_mfa"] == [(2, False)]


def test_only_one_problem_is_left_out_at_a_time(client, db, planned):
    login(client, "ann")
    form = {"do-admin_mfa": "out", "reason-admin_mfa": "x", "do-admin_routes": "out", "reason-admin_routes": "x"}
    page = client.post(f"/reporting/{PERIOD}/{planned}/decide", data=form, follow_redirects=True)
    assert "one at a time" in text(page)
    assert not db.execute("SELECT COUNT(*) FROM report_decisions").fetchone()[0]


# -- Projects ----------------------------------------------------------------------------------------------------


def statuses(db) -> dict:
    return {
        (r["tenant_id"], r["project_key"]): (r["status"], r["note"]) for r in db.execute("SELECT * FROM project_status")
    }


def test_several_projects_change_at_once_and_go_back(client, db, planned, two_tenants):
    alpha, bravo = two_tenants
    projects.set_status(db, alpha, "identity", "agreed", "Signed", "boss")
    login(client, "ann")
    picks = [f"{alpha}:identity", f"{alpha}:email", f"{bravo}:identity", f"{alpha}:nothing", "x:identity"]
    said = client.post("/projects/status", data={"status": "proposed", "pick": picks}, headers=JSON)
    keys = {k for k in ("identity", "email") if k in projects.PROJECTS}
    assert said.json["ok"] and f"{len(keys)} project" in said.json["said"]
    after = statuses(db)
    assert after[(alpha, "identity")] == ("proposed", "Signed")  # its note stays
    assert not [at for at in after if at[0] == bravo]  # not a client of theirs
    client.post("/projects/status", data={"status": "proposed", "pick": [f"{alpha}:identity:agreed"]}, headers=JSON)
    assert statuses(db)[(alpha, "identity")] == ("agreed", "Signed")
    login(client, "desk")
    assert client.post("/projects/status", data={"status": "proposed", "pick": picks}).status_code == 403


def test_a_change_says_what_was_saved_to_the_page_or_the_script(client, db, planned):
    login(client, "ann")
    url = f"/tenants/{planned}/projects/identity"
    assert client.post(url, data={"status": "proposed", "back": "all"}, headers=JSON).json == {
        "ok": True,
        "said": f"Alpha Ltd, {projects.PROJECTS['identity'].title}: Proposed.",
    }
    assert client.post(url, data={"status": "agreed", "back": "all"}).status_code == 302
    refused = client.post(f"/reporting/{PERIOD}/{planned}/assign", data={"reviewer": "far"}, headers=JSON)
    assert refused.status_code == 400 and not refused.json["ok"] and "far" not in refused.json["error"]


# -- Hand to -----------------------------------------------------------------------------------------------------


def test_hand_to_says_why_not_and_never_names_somebody_who_doesnt_see_the_client(app, client, db, planned):
    from flask import g

    from officesentry.db import connect
    from officesentry.web import home

    with app.test_request_context("/"):
        g.db = connect(app.extensions["officesentry.config"].db_path)
        holders, cannot = home.hands_of([(planned, "finding"), (planned, "leaver")])
        g.db.close()
        assert "eng" in {u["username"] for u in holders[(planned, "finding")]}
        assert [(c["name"], c["why"]) for c in cannot[(planned, "finding")]] == [
            ("desk", "their role doesn't open findings")
        ]
        assert "desk" in {u["username"] for u in holders[(planned, "leaver")]}
        assert "far" not in str([dict(u) for u in holders[(planned, "finding")]]) + str(cannot)
    login(client, "boss")
    team = text(client.get("/my-work/team"))
    assert "Can be handed people leaving only" in team


# -- Found by the names pages used to have -----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("typed", "url"),
    [
        ("renewals", "/renewals"),
        ("projects", "/projects"),
        ("email reports", "/emails"),
        ("costs by client", "/clients"),
    ],
)
def test_a_page_is_still_found_by_its_old_name(client, planned, typed, url):
    login(client, "boss")
    rows = client.get("/jump", query_string={"q": typed}).json["rows"]
    assert url in [r["href"] for r in rows], rows


# -- A company's own install -------------------------------------------------------------------------------------


@pytest.mark.parametrize("path", ["/clients", "/emails", "/admin/prices", "/account"])
def test_plannings_words_for_a_company_never_say_client(client, db, connection_id, path):
    """The words these pages have of their own (``company_words.json``)."""
    own = store.create_tenant(db, "Northwind Traders", "northwind.onmicrosoft.com", connection_id)
    seed_tenant(db, own)
    make_user(db, "boss")
    sign_in(client, "boss")

    def said() -> list[str]:
        page = re.sub(r"<(script|style).*?</\1>|<!--.*?-->", "", text(client.get(path)), flags=re.S)
        words = re.split(r"<[^>]*>", page) + re.findall(r'(?:title|aria-label|placeholder)="([^"]*)"', page)
        found = [" ".join(unescape(w).split()) for w in words]
        return [w for w in found if re.search(r"\b(this|the|your|every|each|all|a|to|put|by) clients?\b", w, re.I)]

    assert said()
    setup_guide.choose(db, "company")
    assert [w for w in said() if w != "By client"] == []


def test_a_change_that_isnt_saved_is_explained_in_a_companys_words(app):
    with app.test_request_context(headers=JSON), formatting.using(formatting.Display(company=True)):
        told, status = saving.answer(refused(None), None, ok=False)
    assert (told.get_json()["error"], status) == ("Pick someone who can open this.", 400)


# -- What the client sees until it's approved --------------------------------------------------------------------


def test_the_short_page_says_what_the_client_sees_until_its_approved(client, db, planned):
    def line(period: str) -> str:
        page = re.search(r'id="until-approved">(.*?)</p>', text(client.get(f"/reporting/{period}/{planned}")), re.S)
        return " ".join(unescape(page[1]).split()) if page else ""

    assert line(PERIOD) == "Until this is approved, Alpha Ltd is told that their review is on its way."
    before = month_end.shift_period(PERIOD, -1)
    kept_review.keep(db, planned, before, f"{before}-04T09:00:00Z", b"")
    said = line(PERIOD)
    assert said.startswith("Until this is approved, Alpha Ltd still sees ") and ", approved on 4 " in said
    assert f"{issued.period_label(before)}'s review" in said
    # Not on the month they have already, or on one before it: approving that changes nothing they see.
    assert line(before) == line(month_end.shift_period(before, -1)) == ""
    # Nor once this one is approved, or where reviews don't wait for it.
    month_end.update_review(db, planned, PERIOD, "boss", state="approved")
    assert line(PERIOD) == ""
    month_end.update_review(db, planned, PERIOD, "boss", state="draft")
    assert line(PERIOD)
    db.execute("UPDATE report_plans SET mode = 'auto'")
    assert line(PERIOD) == ""
