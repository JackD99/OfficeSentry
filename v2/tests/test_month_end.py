"""Month-end reporting: report plans, coverage, the review queue, commentary and notes, approval."""

from datetime import UTC, datetime, timedelta

import pytest
import responses

from officesentry import delivery, lifecycle, mailer, month_end, store, tasks
from officesentry.db import connect
from officesentry.reports import monthly_review
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.test_email import (  # noqa: F401 (autouse fixture)
    GRAPH_SEND,
    THROTTLED,
    _graph_db,
    _smtp_ready,
    fake_smtp,
    paced,
    sends,
)


def this_month() -> str:
    now = datetime.now(UTC)
    return f"{now.year}-{now.month:02d}"  # the server timezone in tests is UTC


PERIOD = this_month()


pytestmark = pytest.mark.usefixtures("nothing_unpicked")


@pytest.fixture(autouse=True)
def _this_month():
    """This month as the test starts, not as the module loaded: a run may pass midnight at a month's end."""
    global PERIOD
    PERIOD = this_month()


def _plan(client, tenants, mode="approval", delivery_="email", **extra):
    data = {
        "name": "Monthly",
        "reports": ["review"],
        "include_xlsx": "1",
        "pdf_style": "detailed",
        "pdf_legal": "1",
        "day_of_month": "1",
        "hour": "8",
        "timezone": "UTC",
        "subject": "{client} report for {month}",
        "message": "Hello {client}",
        "mode": mode,
        "delivery": delivery_,
        "tenants": [str(t) for t in tenants],
    }
    data.update(extra)
    return client.post("/reporting/plans/new", data=data)


def _admin(client, db):
    make_user(db, "admin")
    login(client, "admin")


def work(client) -> int:
    """What the worker's task threads do: run every queued task to the end. Says how many approvals ran, not the rows
    a page asked for."""
    app = client.application
    cfg = app.extensions["officesentry.config"]
    conn = connect(cfg.db_path)
    try:
        waiting = conn.execute("SELECT COUNT(*) FROM tasks WHERE status = 'queued' AND kind = 'precompute'").fetchone()[
            0
        ]
        return tasks.drain(app, conn, app.extensions["officesentry.vault"], cfg) - waiting
    finally:
        conn.close()


def test_plan_creates_schedules_and_coverage_counts_gaps(client, db, two_tenants, connection_id):
    alpha, bravo = two_tenants
    charlie = store.create_tenant(db, "Charlie Co", "charlie.onmicrosoft.com", connection_id)
    a_contact = delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _admin(client, db)
    assert _plan(client, [alpha, bravo]).status_code == 302
    rows = db.execute("SELECT * FROM email_schedules ORDER BY tenant_id").fetchall()
    assert [r["tenant_id"] for r in rows] == [alpha, bravo]
    for r in rows:
        assert r["frequency"] == "monthly" and r["on_approval"] == 1 and r["plan_id"]
        assert r["subject"] == "{client} report for {month}" and r["last_period"]  # never sends straight away
    assert [c["id"] for c in delivery.recipients(db, "schedule", rows[0]["id"])] == [a_contact]
    assert delivery.recipients(db, "schedule", rows[1]["id"]) == []
    # A contact added later joins the plan email.
    client.post(f"/tenants/{bravo}/contacts", data={"name": "", "email": "it@bravo.com"})
    assert [c["email"] for c in delivery.recipients(db, "schedule", rows[1]["id"])] == ["it@bravo.com"]

    cov = month_end.coverage(db, db.execute("SELECT * FROM tenants ORDER BY id").fetchall())
    assert (cov.total, cov.covered) == (3, 2)
    gaps = {r.tenant["id"]: r.gaps for r in cov.gaps}
    assert gaps == {charlie: ["no_report", "no_contacts"]}
    assert cov.headline == "2 of 3 clients have a monthly report; 1 has no contacts"
    page = client.get("/emails").get_data(as_text=True)
    assert "2 of 3 clients have a monthly report" in page and f"/reporting/plans/new?tenant={charlie}" in page
    assert f"/tenants/{charlie}/schedules#contacts" in page

    plans_page = client.get("/reporting/plans").get_data(as_text=True)
    assert "Monthly" in plans_page and "Send on approval" in plans_page and "2 of 3 clients" in plans_page
    form = client.get(f"/reporting/plans/new?tenant={charlie}").get_data(as_text=True)
    assert f'value="{charlie}" checked' in form and "No contacts yet" in form
    assert "To approve" in client.get(f"/tenants/{alpha}/schedules").get_data(as_text=True)

    # Re-applying with one tenant removes the other's plan schedule; editing re-times the rest.
    plan_id = db.execute("SELECT id FROM report_plans").fetchone()[0]
    client.post(
        f"/reporting/plans/{plan_id}",
        data={
            "name": "Monthly",
            "reports": ["review"],
            "day_of_month": "3",
            "hour": "9",
            "timezone": "",
            "subject": "",
            "message": "",
            "mode": "auto",
            "delivery": "email",
            "tenants": [str(alpha)],
        },
    )
    rows = db.execute("SELECT * FROM email_schedules").fetchall()
    assert [(r["tenant_id"], r["day_of_month"], r["on_approval"]) for r in rows] == [(alpha, 3, 0)]
    assert db.execute("SELECT COUNT(*) FROM audit_log WHERE action LIKE 'report_plan_%'").fetchone()[0] == 2


def test_subject_and_message_placeholders(app, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    plan_id = month_end.save_plan(
        db,
        {
            "name": "P",
            "reports": ["review"],
            "include_xlsx": 0,
            "day_of_month": 1,
            "hour": 8,
            "timezone": "UTC",
            "subject": "{client}: {month} review",
            "message": "Dear {client}",
            "mode": "auto",
            "delivery": "email",
            "bcc_team": 0,
        },
        "admin",
    )
    month_end.apply_plan(db, month_end.get_plan(db, plan_id), [alpha], "admin", "UTC")
    s = db.execute("SELECT * FROM email_schedules").fetchone()
    t = store.get_tenant(db, alpha)
    built = delivery.build_report_email(app, db, s, t, [], now=datetime(2026, 10, 2, tzinfo=UTC), attach=False)
    assert built.email.subject == "Alpha Ltd: October 2026 review"
    assert "Dear Alpha Ltd" in built.email.text


def test_send_on_approval_schedule_does_not_send_on_timer(app, db, two_tenants, vault, cfg, monkeypatch):
    alpha, bravo = two_tenants
    pdf_html = []
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: pdf_html.append(html) or b"%PDF-1.7")
    # An automatic plan's PDF carries the month's commentary too.
    month_end.update_review(db, bravo, "2026-10", "admin", commentary="Bravo had a good month.")
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    _smtp_ready(db)
    for tenant_id in (alpha, bravo):
        delivery.add_contact(db, tenant_id, "", f"it@{tenant_id}.com")
    plan = {
        "name": "P",
        "reports": ["review"],
        "include_xlsx": 0,
        "day_of_month": 1,
        "hour": 0,
        "timezone": "UTC",
        "subject": "",
        "message": "",
        "delivery": "email",
        "bcc_team": 0,
    }
    approval = month_end.save_plan(db, dict(plan, mode="approval"), "admin")
    auto = month_end.save_plan(db, dict(plan, name="Q", mode="auto"), "admin")
    month_end.apply_plan(
        db, month_end.get_plan(db, approval), [alpha], "admin", "UTC", now=datetime(2026, 9, 15, tzinfo=UTC)
    )
    month_end.apply_plan(
        db, month_end.get_plan(db, auto), [bravo], "admin", "UTC", now=datetime(2026, 9, 15, tzinfo=UTC)
    )
    now = datetime(2026, 10, 2, 9, 0, tzinfo=UTC)
    db.execute("UPDATE runs SET finished_at = ?", (now.strftime("%Y-%m-%dT%H:%M:%SZ"),))  # fresh: no refresh
    assert delivery.tick(app, db, vault, cfg, now) == 1
    ((_, _, msg, _),) = sends()
    assert msg["To"] == f"it@{bravo}.com"
    assert len(pdf_html) == 1 and "Bravo had a good month." in pdf_html[0]
    # Its Send now and Retry don't bypass approval either.
    s = db.execute("SELECT * FROM email_schedules WHERE tenant_id = ?", (alpha,)).fetchone()
    assert "approved" in delivery.retry_delivery(app, db, vault, {"schedule_id": s["id"]}, "admin")


def test_queue_lists_planned_tenants_with_states_and_flags(client, db, two_tenants, connection_id):
    alpha, bravo = two_tenants
    store.create_tenant(db, "Not Planned", "np.onmicrosoft.com", connection_id)
    seed_tenant(db, alpha)
    _admin(client, db)
    _plan(client, [alpha, bravo])
    month_end.update_review(db, alpha, PERIOD, "admin", state="in_review", reviewer="admin")
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" in page and "Not Planned" not in page
    assert "In review" in page and "Draft" in page
    assert "No data collected yet" in page  # Bravo has never been collected
    rows = {r.tenant["name"]: r for r in month_end.queue(db, db.execute("SELECT * FROM tenants").fetchall(), PERIOD)}
    # The menu's figure reads only the states, and they're the same ones.
    light = month_end.queue(db, db.execute("SELECT * FROM tenants").fetchall(), PERIOD, states_only=True)
    assert {(r.tenant["name"], r.state, r.reviewer, r.edited, r.approving) for r in light} == {
        (name, r.state, r.reviewer, r.edited, r.approving) for name, r in rows.items()
    }
    assert rows["Alpha Ltd"].state == "in_review" and rows["Bravo Inc"].state == "draft"
    assert rows["Alpha Ltd"].verdict.label
    assert rows["Bravo Inc"].flags == ["No data collected yet", "Nobody to email"]
    mine = client.get(f"/reporting/{PERIOD}?show=mine").get_data(as_text=True)
    assert "Alpha Ltd" in mine and "Bravo Inc" not in mine
    assert client.get("/reporting").headers["Location"].endswith(f"/reporting/{PERIOD}")
    assert client.get("/reporting/2026-13").status_code == 404


def test_the_queue_never_says_nothing_beside_a_new_high_finding(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _admin(client, db)
    _plan(client, [alpha])
    db.execute("UPDATE findings SET first_seen = '2020-01-01T00:00:00Z'")
    db.execute(  # a client for a while, so what's found now is new
        "INSERT INTO runs (id, tenant_id, collector, status, trigger, created_at, finished_at)"
        " VALUES (-1, ?, 'users', 'succeeded', 'schedule', '2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')",
        (alpha,),
    )
    now = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'admin_mfa', 'new', 'high', 'zoe', 'No MFA', ?, ?)",
        (alpha, now, now),
    )
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "Nothing else" in page and "Nothing flagged" not in page


def test_month_end_calls_data_old_when_every_other_page_does(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _auto_plan(db, alpha)
    tenants = db.execute("SELECT * FROM tenants WHERE id = ?", (alpha,)).fetchall()
    at = datetime.fromisoformat(db.execute("SELECT MIN(finished_at) FROM runs").fetchone()[0].replace("Z", "+00:00"))
    for hours, old in ((30, False), (37, True)):
        now = at + timedelta(hours=hours)
        (row,) = month_end.queue(db, tenants, PERIOD, now)
        assert ("Data more than 36 hours old" in row.flags) == old
        assert any(f.stale for f in monthly_review.build(db, tenants[0], now).freshness) == old


def test_a_data_source_never_collected_is_flagged(client, db, two_tenants):
    """A client whose Exchange refuses the app has everything else collected each night, so its data is never
    more than 36 hours old; the month still mustn't look Ready when its report says mailboxes weren't collected."""
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    for tenant in (alpha, bravo):
        delivery.add_contact(db, tenant, "IT", f"it@{tenant}.com")
    _admin(client, db)
    _plan(client, [alpha, bravo])
    db.execute("UPDATE findings SET first_seen = '2020-01-01T00:00:00Z'")  # nothing new this month
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector = 'mailboxes'", (alpha,))
    db.execute(
        "UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector IN ('mail_flow', 'mobile_devices')",
        (bravo,),
    )
    tenants = db.execute("SELECT * FROM tenants").fetchall()
    for cached in (False, True, True):  # built, stored, then read from what was stored
        rows = {r.tenant["id"]: r for r in month_end.queue(db, tenants, PERIOD, cached=cached)}
        assert rows[alpha].flags == ["Mailboxes not collected"] and not rows[alpha].ready
        assert rows[bravo].flags == ["2 data sources not collected"] and not rows[bravo].ready
    assert "Mailboxes not collected" in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "Mailboxes not collected" in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    db.execute("UPDATE runs SET status = 'succeeded' WHERE status = 'failed'")
    assert all(r.ready for r in month_end.queue(db, tenants, PERIOD, cached=False))

    # A client that removed the app: sign-in fails, and only a source that needed nothing from Microsoft
    # finished, so its report would say no check could run. That's never Ready either.
    db.execute("UPDATE runs SET status = 'failed' WHERE tenant_id = ? AND collector != 'inbox_rules'", (bravo,))
    rows = {r.tenant["id"]: r for r in month_end.queue(db, tenants, PERIOD, cached=False)}
    assert rows[bravo].flags == ["No checks could run"] and not rows[bravo].ready and rows[alpha].ready


def test_reviews_counts_itself_from_the_list_it_shows(client, db, two_tenants, monkeypatch):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _admin(client, db)
    _plan(client, [alpha, bravo])
    built, real = [], month_end.queue
    monkeypatch.setattr(month_end, "queue", lambda *a, **k: built.append(a[2]) or real(*a, **k))
    now = datetime.now(UTC).strftime("%Y-%m")
    assert "2 reviews still need a look" in client.get(f"/reporting/{now}").get_data(as_text=True)
    assert built == [now]
    # Another month's page still counts this month's.
    month_end.update_review(db, alpha, now, "admin", state="approved")
    assert "1 review still needs a look" in client.get(f"/reporting/{month_end.shift_period(now, -1)}").get_data(
        as_text=True
    )


def test_a_paused_clients_month_is_named_under_the_queue_not_listed(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    _admin(client, db)
    _plan(client, [alpha, bravo])
    lifecycle.pause(db, store.get_tenant(db, bravo), "admin")
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    table, below = page.split('id="paused"')
    assert "Alpha Ltd" in table and "Bravo Inc" not in table and "No data collected yet" not in table
    assert "Bravo Inc" in below
    assert "1 of 1 review still needs a look" in page

    # A month already acted on stays listed, paused or not.
    month_end.update_review(db, bravo, PERIOD, "admin", state="approved")
    assert 'id="paused"' not in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    lifecycle.pause(db, store.get_tenant(db, alpha), "admin")
    month_end.update_review(db, bravo, PERIOD, "admin", state="draft")
    assert "Every client on a report plan is paused" in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)


def test_review_suggests_projects_then_quick_fixes(client, db, two_tenants):
    """Projects are half a day or more; smaller fixes are offered separately, and nothing is offered twice."""
    from officesentry import projects

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    offered = month_end.suggestions(db, store.get_tenant(db, alpha))
    assert [s["rule_key"] for s in offered if s["kind"] == "project"] == [
        "project:email_security",
        "project:identity",
        "project:device_management",
    ]
    quick = [s for s in offered if s["kind"] == "quick"]
    assert quick[0]["rule_key"] == "admin_mfa" and quick[0]["severity"] == "critical"
    assert "legacy_auth_blocked" not in {s["rule_key"] for s in quick}  # part of the identity project
    review = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    assert (
        review.index("Projects to propose")
        < review.index("Project: Identity and Conditional Access")
        < review.index("Quick fixes")
        < review.index("Have every admin without MFA register a strong method")
    )
    client.post(f"/tenants/{alpha}/report-actions", data={"rule_key": "project:identity", "period": PERIOD})
    action = month_end.actions(db, alpha)[0]
    assert action["title"] == "Project: Identity and Conditional Access"
    assert action["detail"] == projects.PROJECTS["identity"].pitch and action["rule_key"] == "project:identity"
    review = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    assert 'value="project:identity"' not in review and 'value="project:email_security"' in review
    # A declined project isn't offered.
    projects.set_status(db, alpha, "email_security", "declined", "", "ann")
    offered = month_end.suggestions(db, store.get_tenant(db, alpha))
    assert "project:email_security" not in {s["rule_key"] for s in offered}
    assert (
        client.post(f"/tenants/{alpha}/report-actions", data={"rule_key": "project:nope", "period": PERIOD}).status_code
        == 400
    )


def test_commentary_actions_and_notes_on_report(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "analyst", role="analyst", all_tenants=True)
    login(client, "analyst")
    client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "A quiet month overall."})
    assert month_end.state_of(db, alpha, PERIOD) == "in_review"
    review = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    report = month_end.monthly_review.build(db, store.get_tenant(db, alpha))
    rule = report.failing[0]
    assert rule.action in review  # suggestions use the check's action wording
    client.post(f"/tenants/{alpha}/report-actions", data={"rule_key": rule.key, "period": PERIOD})
    client.post(
        f"/tenants/{alpha}/report-actions",
        data={"title": "Book a licence review", "period": PERIOD, "target_month": "2026-12"},
    )
    first, second = month_end.actions(db, alpha)
    assert first["title"] == rule.action and first["rule_key"] == rule.key
    client.post(f"/report-actions/{second['id']}", data={"op": "up"})
    client.post(f"/report-actions/{first['id']}", data={"op": "save", "status": "waiting", "target_month": ""})
    assert [a["title"] for a in month_end.actions(db, alpha)] == ["Book a licence review", rule.action]
    client.post(
        f"/tenants/{alpha}/finding-notes",
        data={"rule_key": rule.key, "body": "Client is buying P1", "visibility": "client"},
    )
    client.post(
        f"/tenants/{alpha}/finding-notes",
        data={"rule_key": rule.key, "body": "Chase Dave internally", "visibility": "staff"},
    )

    # Each note sits under a heading that says who reads it, in words.
    page = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").get_data(as_text=True)
    staff, commentary = page.index("<h3>Staff discussion"), page.index("<h3>Commentary for the client")
    assert staff < page.index("Chase Dave internally") < commentary < page.index("Client is buying P1")
    assert "Staff only</span>" in page[staff:commentary] and "Visible to client" not in page[staff:commentary]
    assert "Visible to client</span>" in page[commentary:]
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    assert "A quiet month overall." in page and "Book a licence review" in page and "once you&#39;ve decided" in page
    assert "Client is buying P1" in page and "Chase Dave internally" in page and "Review and annotate" in page
    client.post("/logout")

    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    # Clients don't read the month's work in progress until it's approved.
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    assert "A quiet month overall." not in page and "Client is buying P1" not in page
    assert "Book a licence review" not in page
    month_end.update_review(db, alpha, PERIOD, "admin", state="approved")
    page = client.get(f"/tenants/{alpha}/report").get_data(as_text=True)
    assert "A quiet month overall." in page and "Client is buying P1" in page
    assert "Chase Dave internally" not in page and "Review and annotate" not in page
    # The PDF never has staff-only notes, even for staff.
    ctx = month_end.report_context(db, alpha, PERIOD, staff=False)["month_end"]
    assert [n["body"] for n in ctx["notes"][rule.key]] == ["Client is buying P1"]


def test_approve_freezes_sends_and_reissue_increments_version(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    pdf_html = []
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: pdf_html.append(html) or b"%PDF-1.7 frozen")
    _admin(client, db)
    client.post(
        "/admin/email",
        data={
            "mail_transport": "smtp",
            "smtp_host": "smtp.example.com",
            "smtp_port": "587",
            "smtp_security": "starttls",
            "smtp_user": "r@msp.com",
            "smtp_password": "x",
            "smtp_from": "r@msp.com",
        },
    )
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _plan(client, [alpha], include_xlsx="")
    client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "Signed off."})
    rule = month_end.monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    for body, visibility in (("Visible to the client", "client"), ("Internal only", "staff")):
        client.post(
            f"/tenants/{alpha}/finding-notes", data={"rule_key": rule.key, "body": body, "visibility": visibility}
        )
    approve(client, f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha)]})
    assert pdf_html == [] and sends() == []  # the request only queues it
    assert work(client) == 1
    (html,) = pdf_html  # the PDF has the commentary and client notes, never staff-only ones
    assert "Signed off." in html and "Visible to the client" in html and "Internal only" not in html
    ((_, _, msg, _),) = sends()
    assert msg["Subject"].startswith("Alpha Ltd report for ")
    rows = db.execute("SELECT * FROM issued_reports").fetchall()
    attached = {p.get_filename(): p.get_payload(decode=True) for p in msg.iter_attachments()}
    assert {r["filename"]: bytes(r["data"]) for r in rows} == attached
    assert all(
        r["trigger"] == "approval"
        and r["approved_by"] == "admin"
        and r["version"] == 1
        and r["period"] == PERIOD
        and r["recipients"] == "it@alpha.com"
        for r in rows
    )
    r = month_end.review(db, alpha, PERIOD)
    assert r["state"] == "sent" and r["approved_by"] == "admin" and r["sent_at"]
    schedule = db.execute("SELECT * FROM email_schedules").fetchone()
    assert schedule["last_period"] == PERIOD and schedule["last_status"] == "sent"

    # Approving again needs a reason, and makes version 2.
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve", data={})
    assert work(client) == 0 and len(sends()) == 1
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve", data={"reason": "Corrected the licence figures"})
    assert work(client) == 1 and len(sends()) == 2
    latest = month_end.frozen_files(db, alpha, PERIOD)
    assert [f["version"] for f in latest] == [2] * len(latest)
    assert latest[0]["reason"] == "Corrected the licence figures"
    actions = [a[0] for a in db.execute("SELECT action FROM audit_log WHERE action LIKE 'report_%' ORDER BY id")]
    assert "report_approved" in actions and "report_reissued" in actions and "report_sent" in actions
    assert "Version 2" in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)


@responses.activate
def test_bulk_approval_waits_out_microsofts_sending_limit(client, db, two_tenants, vault, monkeypatch):
    """Exchange Online takes 30 messages a minute from one mailbox. A month-end approving more clients than
    that at once had the rest refused (429) and left Approved but unsent; the approval waits its turn now."""
    fake = paced(monkeypatch)
    monkeypatch.setattr(mailer, "_graph_token", lambda s, v: "mail-token")
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7 frozen")
    _graph_db(db, vault)
    for tenant, address in zip(two_tenants, ("it@alpha.com", "it@bravo.com"), strict=True):
        seed_tenant(db, tenant)
        delivery.add_contact(db, tenant, "IT", address)
    responses.post(GRAPH_SEND, status=429, json=THROTTLED, headers={"Retry-After": "45"})
    responses.post(GRAPH_SEND, status=202)
    _admin(client, db)
    _plan(client, two_tenants, include_xlsx="")
    approve(client, f"/reporting/{PERIOD}/approve", data={"tenants": [str(t) for t in two_tenants]})
    assert work(client) == 2
    assert [month_end.state_of(db, t, PERIOD) for t in two_tenants] == ["sent", "sent"]
    assert len(responses.calls) == 3 and fake.slept == [45]
    assert db.execute("SELECT COUNT(*) FROM email_deliveries WHERE status = 'sent'").fetchone()[0] == 2


def test_portal_plan_publishes_without_email(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _admin(client, db)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _plan(client, [alpha], mode="auto", delivery_="portal", include_xlsx="")
    assert db.execute("SELECT on_approval FROM email_schedules").fetchone()[0] == 1
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve")
    work(client)
    assert sends() == []
    assert month_end.state_of(db, alpha, PERIOD) == "sent"
    rows = db.execute("SELECT * FROM issued_reports").fetchall()
    assert rows and all(r["recipients"] == "" for r in rows)
    make_user(db, "client", role="client", tenants=[alpha])
    client.post("/logout")
    login(client, "client")
    assert rows[0]["filename"] in client.get(f"/tenants/{alpha}/report-history").get_data(as_text=True)


def test_roles_and_tenant_isolation(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, [alpha, bravo])
    client.post("/logout")

    make_user(db, "analyst", role="analyst", tenants=[alpha])
    login(client, "analyst")
    assert client.get("/reporting/plans").status_code == 403
    assert client.post(f"/reporting/{PERIOD}/{alpha}/approve").status_code == 403
    assert client.post(f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha)]}).status_code == 403
    page = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert "Alpha Ltd" in page and "Bravo Inc" not in page
    assert client.get(f"/reporting/{PERIOD}/{bravo}").status_code == 404
    assert client.post(f"/reporting/{PERIOD}/{bravo}/commentary", data={"commentary": "x"}).status_code == 404
    assert (
        client.post(
            f"/tenants/{bravo}/finding-notes", data={"rule_key": "mfa", "body": "x", "visibility": "client"}
        ).status_code
        == 404
    )
    bravo_action = month_end.add_action(db, bravo, "Theirs", "", "admin")
    assert client.post(f"/report-actions/{bravo_action}", data={"op": "delete"}).status_code == 404
    client.post("/logout")

    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    for url in (f"/reporting/{PERIOD}", f"/reporting/{PERIOD}/{alpha}", "/reporting/plans"):
        assert client.get(url).status_code == 403
    assert client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "x"}).status_code == 403
    assert (
        client.post(
            f"/tenants/{alpha}/finding-notes", data={"rule_key": "mfa", "body": "x", "visibility": "client"}
        ).status_code
        == 403
    )


def test_deleting_a_tenant_deletes_its_month_end_rows(db, two_tenants):
    alpha, bravo = two_tenants
    plan_id = month_end.save_plan(
        db,
        {
            "name": "P",
            "reports": ["review"],
            "include_xlsx": 0,
            "day_of_month": 1,
            "hour": 8,
            "timezone": "",
            "subject": "",
            "message": "",
            "mode": "approval",
            "delivery": "email",
            "bcc_team": 0,
        },
        "admin",
    )
    month_end.apply_plan(db, month_end.get_plan(db, plan_id), [alpha, bravo], "admin", "UTC")
    for t in (alpha, bravo):
        month_end.update_review(db, t, PERIOD, "admin", commentary="x")
        month_end.add_action(db, t, "Do it", "", "admin")
        db.execute(
            "INSERT INTO finding_notes (tenant_id, rule_key, body, visibility, created_at)"
            " VALUES (?, 'mfa', 'n', 'client', '2026-10-01T00:00:00Z')",
            (t,),
        )
    lifecycle.delete_tenant(db, store.get_tenant(db, alpha), "admin")
    for table in ("report_plan_tenants", "report_reviews", "report_actions", "finding_notes"):
        assert [r[0] for r in db.execute(f"SELECT tenant_id FROM {table}")] == [bravo]


def _auto_plan(db, tenant_id, mode="auto", delivery_="email", now=None, day=1):
    plan_id = month_end.save_plan(
        db,
        {
            "name": "P",
            "reports": ["review"],
            "include_xlsx": 0,
            "day_of_month": day,
            "hour": 0,
            "timezone": "UTC",
            "subject": "",
            "message": "",
            "mode": mode,
            "delivery": delivery_,
            "bcc_team": 0,
        },
        "admin",
    )
    month_end.apply_plan(db, month_end.get_plan(db, plan_id), [tenant_id], "admin", "UTC", now=now)
    return db.execute("SELECT * FROM email_schedules WHERE tenant_id = ?", (tenant_id,)).fetchone()


def test_commenting_on_a_month_the_timer_sent_keeps_it_sent(db, two_tenants):
    alpha, bravo = two_tenants
    schedule = _auto_plan(db, alpha)
    pdf = month_end.issued.IssuedFile("review", "Monthly review", "review.pdf", "application/pdf", b"%PDF")
    month_end.issued.archive(
        db, alpha, [pdf], period="2026-09", trigger="schedule", user=None, schedule_id=schedule["id"]
    )
    # Another schedule's report for the month doesn't make the plan's month Sent.
    month_end.issued.archive(db, alpha, [pdf], period="2026-08", trigger="manual", user="admin")
    assert month_end.state_of(db, alpha, "2026-08") == "draft"

    assert month_end.state_of(db, alpha, "2026-09") == "sent"
    month_end.update_review(db, alpha, "2026-09", "admin", commentary="Late note")
    month_end.update_review(db, alpha, "2026-09", "admin", reviewer="admin")
    month_end.start_review(db, alpha, "2026-09", "admin")
    assert month_end.review(db, alpha, "2026-09")["state"] == "sent"
    # A month nothing went out for still starts as a draft.
    month_end.update_review(db, alpha, "2026-10", "admin", commentary="x")
    assert month_end.review(db, alpha, "2026-10")["state"] == "draft"
    month_end.update_review(db, bravo, "2026-09", "admin", commentary="x")
    assert month_end.review(db, bravo, "2026-09")["state"] == "draft"


def test_issuing_an_earlier_month_never_moves_the_schedule_back(app, db, two_tenants, vault, cfg, monkeypatch):
    alpha, bravo = two_tenants
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    _smtp_ready(db)
    delivery.add_contact(db, alpha, "", "it@alpha.com")
    oct5 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
    email_schedule = _auto_plan(db, alpha, now=oct5)
    portal_schedule = _auto_plan(db, bravo, delivery_="portal", now=oct5)
    assert email_schedule["last_period"] == portal_schedule["last_period"] == "2026-10"
    for tenant_id in (alpha, bravo):
        tenant = store.get_tenant(db, tenant_id)
        month_end.freeze(app, db, tenant, "2026-09", "admin", now=oct5)
        assert month_end.deliver(app, db, vault, tenant, "2026-09", "admin", now=oct5) is None
    assert len(sends()) == 1
    # Approved in October, but it's September's report and says so.
    assert sends()[0][2]["Subject"] == "Alpha Ltd: 3 things for you to decide · September 2026"
    assert [r[0] for r in db.execute("SELECT last_period FROM email_schedules ORDER BY tenant_id")] == [
        "2026-10",
        "2026-10",
    ]
    db.execute("UPDATE runs SET finished_at = ?", (oct5.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    assert delivery.tick(app, db, vault, cfg, oct5) == 0  # October isn't sent again

    # A month approved ahead of its send time counts as done when the slot comes round.
    db.execute("UPDATE email_schedules SET day_of_month = 28")
    month_end.freeze(app, db, store.get_tenant(db, alpha), "2026-10", "admin", now=oct5)
    month_end.deliver(app, db, vault, store.get_tenant(db, alpha), "2026-10", "admin", now=oct5)
    assert len(sends()) == 2
    assert delivery.tick(app, db, vault, cfg, datetime(2026, 10, 28, 1, 0, tzinfo=UTC)) == 0
    assert delivery.period_done("2026-11", "2026-10") and not delivery.period_done("2026-09", "2026-10")
    assert not delivery.period_done("2026-W41", "2026-10") and not delivery.period_done(None, "2026-10")


def test_switching_a_plan_to_automatic_does_not_email_an_unapproved_month(
    app, db, two_tenants, vault, cfg, monkeypatch
):
    alpha, _ = two_tenants
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    seed_tenant(db, alpha)
    _smtp_ready(db)
    delivery.add_contact(db, alpha, "", "it@alpha.com")
    schedule = _auto_plan(db, alpha, mode="approval", now=datetime(2026, 9, 15, tzinfo=UTC))
    assert schedule["last_period"] == "2026-09"
    oct5 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)  # October's month-end is waiting for approval
    plan = month_end.get_plan(db, schedule["plan_id"])
    db.execute("UPDATE report_plans SET mode = 'auto' WHERE id = ?", (plan["id"],))
    month_end.apply_plan(db, month_end.get_plan(db, plan["id"]), [alpha], "admin", "UTC", now=oct5)
    s = db.execute("SELECT * FROM email_schedules").fetchone()
    assert s["on_approval"] == 0 and s["last_period"] == "2026-10"
    db.execute("UPDATE runs SET finished_at = ?", (oct5.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    assert delivery.tick(app, db, vault, cfg, oct5) == 0 and sends() == []


def test_an_automatic_plan_with_nobody_to_email_says_so_on_its_day(app, db, two_tenants, vault, cfg, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    seed_tenant(db, alpha)
    _smtp_ready(db)
    schedule = _auto_plan(db, alpha, now=datetime(2026, 9, 15, tzinfo=UTC))
    sep30, oct1 = datetime(2026, 9, 30, 9, 0, tzinfo=UTC), datetime(2026, 10, 1, 9, 0, tzinfo=UTC)
    db.execute("UPDATE runs SET finished_at = ?", (oct1.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    assert delivery.tick(app, db, vault, cfg, sep30) == 0  # not its day yet
    assert db.execute("SELECT COUNT(*) FROM email_deliveries").fetchone()[0] == 0
    for _ in range(2):  # the timer comes round every minute; it's said once
        assert delivery.tick(app, db, vault, cfg, oct1) == 0
    (row,) = db.execute("SELECT * FROM email_deliveries").fetchall()
    assert row["status"] == "failed" and row["period"] == "2026-10" and row["schedule_id"] == schedule["id"]
    assert "Alpha Ltd has no contacts" in row["error"] and sends() == []
    s = db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule["id"],)).fetchone()
    assert s["last_status"] == "failed" and s["last_period"] == "2026-09"

    # A contact added joins the plan's email, and the month goes out at the next tick.
    month_end.contact_added(db, alpha, delivery.add_contact(db, alpha, "", "it@alpha.com"))
    assert delivery.tick(app, db, vault, cfg, oct1) == 1 and len(sends()) == 1
    s = db.execute("SELECT * FROM email_schedules WHERE id = ?", (schedule["id"],)).fetchone()
    assert s["last_status"] == "sent" and s["last_period"] == "2026-10"


def test_send_now_after_an_early_approval_does_not_send_the_month_again(app, db, two_tenants, vault, cfg, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    seed_tenant(db, alpha)
    _smtp_ready(db)
    delivery.add_contact(db, alpha, "", "it@alpha.com")
    schedule = _auto_plan(db, alpha, now=datetime(2026, 9, 15, tzinfo=UTC), day=28)
    tenant = store.get_tenant(db, alpha)
    # October is approved and sent early, on the 5th; on the 10th someone presses Send now.
    assert (
        month_end.approve(app, db, vault, tenant, "2026-10", "admin", now=datetime(2026, 10, 5, 9, 0, tzinfo=UTC))
        is None
    )
    assert (
        delivery.send_schedule(
            app,
            db,
            vault,
            db.execute("SELECT * FROM email_schedules").fetchone(),
            user="admin",
            now=datetime(2026, 10, 10, 9, 0, tzinfo=UTC),
        )
        is None
    )
    assert len(sends()) == 2
    assert (
        db.execute("SELECT last_period FROM email_schedules WHERE id = ?", (schedule["id"],)).fetchone()[0] == "2026-10"
    )
    # On the 28th the timer has nothing to send: October went out, reviewed, on the 5th.
    oct28 = datetime(2026, 10, 28, 9, 0, tzinfo=UTC)
    db.execute("UPDATE runs SET finished_at = ?", (oct28.strftime("%Y-%m-%dT%H:%M:%SZ"),))
    assert delivery.tick(app, db, vault, cfg, oct28) == 0 and len(sends()) == 2


def test_plan_recipients_keep_the_team_copy_and_say_who_is_left_off(client, db, two_tenants):
    alpha, bravo = two_tenants
    limit = delivery.mailer.MAX_RECIPIENTS
    clients = [delivery.add_contact(db, alpha, f"Person {i:02d}", f"p{i:02d}@alpha.com") for i in range(limit + 3)]
    team = [delivery.add_contact(db, None, name, f"{name.lower()}@msp.com") for name in ("Ann", "Bob")]
    _admin(client, db)
    _plan(client, [alpha, bravo], bcc_team="1")
    alpha_schedule, bravo_schedule = (
        r["id"] for r in db.execute("SELECT id FROM email_schedules ORDER BY tenant_id").fetchall()
    )
    # The first 20 client contacts by name, and the team's hidden copy is never the part cut.
    got = [c["id"] for c in delivery.recipients(db, "schedule", alpha_schedule)]
    assert got == clients[:limit] + team
    assert delivery.split_recipients(delivery.recipients(db, "schedule", alpha_schedule))[1] == [
        "ann@msp.com",
        "bob@msp.com",
    ]

    cov = month_end.coverage(db, db.execute("SELECT * FROM tenants ORDER BY id").fetchall())
    row = next(r for r in cov.rows if r.tenant["id"] == alpha)
    assert row.gaps == ["left_off"] and row.left_off == 3
    assert "1 has more contacts than one email can go to" in cov.headline
    page = client.get("/reporting/plans").get_data(as_text=True)
    assert "3 contacts left off" in page and "Review contacts" in page
    form = client.get(f"/reporting/plans/{db.execute('SELECT id FROM report_plans').fetchone()[0]}")
    assert f"23 contacts: the first {limit} get it" in form.get_data(as_text=True)

    # Another contact keeps the limit and the team copy.
    client.post(f"/tenants/{alpha}/contacts", data={"name": "Aaron", "email": "aaron@alpha.com"})
    got = [c["email"] for c in delivery.recipients(db, "schedule", alpha_schedule)]
    assert len(got) == limit + 2 and got[0] == "aaron@alpha.com" and got[-2:] == ["ann@msp.com", "bob@msp.com"]
    # A client's first contact brings the team's hidden copy with it, as applying the plan would have.
    assert delivery.recipients(db, "schedule", bravo_schedule) == []
    client.post(f"/tenants/{bravo}/contacts", data={"name": "", "email": "it@bravo.com"})
    assert [c["email"] for c in delivery.recipients(db, "schedule", bravo_schedule)] == [
        "it@bravo.com",
        "ann@msp.com",
        "bob@msp.com",
    ]


def test_approving_with_nobody_to_email_is_not_called_sent(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7 frozen")
    _smtp_ready(db)
    _admin(client, db)
    _plan(client, [alpha], include_xlsx="")
    review_page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert "nobody to email yet" in review_page and "Add a contact" in review_page
    assert "Nobody to email" in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)

    approve(client, f"/reporting/{PERIOD}/{alpha}/approve")
    work(client)
    assert sends() == []
    # Approved and kept in the report history, but not Sent: nobody got it.
    assert month_end.state_of(db, alpha, PERIOD) == "approved"
    r = month_end.review(db, alpha, PERIOD)
    assert r["error"].startswith("Nobody to email: Alpha Ltd has no contacts") and r["sent_at"] is None
    frozen = month_end.frozen_files(db, alpha, PERIOD)
    assert frozen and all(f["recipients"] == "" for f in frozen)
    # The month is done, so an automatic timer never emails a live copy of it later.
    assert db.execute("SELECT last_period FROM email_schedules").fetchone()[0] == PERIOD
    row = month_end.queue(db, db.execute("SELECT * FROM tenants").fetchall(), PERIOD)[0]
    assert row.state_label == "Approved" and row.error
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert "Approved, but the email didn't send." in page and "Send again" in page
    actions = [a[0] for a in db.execute("SELECT action FROM audit_log WHERE action LIKE 'report_%'")]
    assert "report_send_failed" in actions and "report_sent" not in actions

    # Once the client has a contact, Send again emails those same files and the month is Sent.
    client.post(f"/tenants/{alpha}/contacts", data={"name": "IT", "email": "it@alpha.com"})
    client.post(f"/reporting/{PERIOD}/{alpha}/send")
    work(client)
    ((_, _, msg, to),) = sends()
    assert to == ["it@alpha.com"]
    assert {p.get_filename(): p.get_payload(decode=True) for p in msg.iter_attachments()} == {
        f["filename"]: bytes(f["data"]) for f in frozen
    }
    assert month_end.state_of(db, alpha, PERIOD) == "sent" and month_end.review(db, alpha, PERIOD)["error"] is None


def test_failed_sends_go_again_from_the_queue_in_one_go(client, db, two_tenants, monkeypatch):
    alpha, bravo = two_tenants
    for t in (alpha, bravo):
        seed_tenant(db, t)
    pdfs = []
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: pdfs.append(html) or b"%PDF-1.7 frozen")
    _smtp_ready(db)
    _admin(client, db)
    _plan(client, [alpha, bravo], include_xlsx="")
    approve(client, f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha), str(bravo)]})
    work(client)
    assert sends() == [] and len(pdfs) == 2  # nobody to email yet: both Approved, Send failed
    queue = client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    assert queue.count('name="tenants"') == 2 and "Send failed" in queue

    for t, email in ((alpha, "it@alpha.com"), (bravo, "it@bravo.com")):
        client.post(f"/tenants/{t}/contacts", data={"name": "IT", "email": email})
    approve(client, f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha), str(bravo)]})
    work(client)
    assert sorted(to[0] for _, _, _, to in sends()) == ["it@alpha.com", "it@bravo.com"]
    assert len(pdfs) == 2  # the frozen files, not new ones
    assert all(month_end.state_of(db, t, PERIOD) == "sent" for t in (alpha, bravo))
    assert 'name="tenants"' not in client.get(f"/reporting/{PERIOD}").get_data(as_text=True)
    # A month that went out isn't sent again by ticking it (that's a re-issue, with a reason, one at a time).
    approve(client, f"/reporting/{PERIOD}/approve", data={"tenants": [str(alpha)]})
    assert work(client) == 0 and len(sends()) == 2


def test_reissue_form_says_the_client_sees_the_reason(client, db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    _smtp_ready(db)
    _admin(client, db)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _plan(client, [alpha], include_xlsx="")
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve")
    work(client)
    page = client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    assert "The client sees this next to the new version in their report history" in page
    db.execute("UPDATE issued_reports SET issued_at = '2026-10-01T08:00:00Z'")  # the first version, earlier
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve", data={"reason": "Corrected the licence count"})
    work(client)
    make_user(db, "client", role="client", tenants=[alpha])
    client.post("/logout")
    login(client, "client")
    assert "Corrected the licence count" in client.get(f"/tenants/{alpha}/report-history").get_data(as_text=True)


def _client_report(client, db, tenant_id: int) -> str:
    """The client's live monthly review, read as a client account."""
    if not db.execute("SELECT 1 FROM users WHERE username = 'client'").fetchone():
        make_user(db, "client", role="client", tenants=[tenant_id])
    client.post("/logout")
    login(client, "client")
    page = client.get(f"/tenants/{tenant_id}/report").get_data(as_text=True)
    client.post("/logout")
    login(client, "admin")
    return page


def test_changes_after_approval_wait_for_a_new_version(client, db, two_tenants, monkeypatch):
    """Once a month is approved, the client's report shows what was approved. Commentary, recommendations and
    notes changed since reach them with a new version, as the issued files do, and the review screen and the
    queue say the month has changed."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    _smtp_ready(db)
    _admin(client, db)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _plan(client, [alpha], include_xlsx="")
    client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "Signed off."})
    approve(client, f"/reporting/{PERIOD}/{alpha}/approve")
    assert work(client) == 1
    assert not month_end.changed_since_approval(db, alpha, PERIOD)
    assert "Signed off." in _client_report(client, db, alpha)

    rule = month_end.monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    resp = client.post(
        f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "Rewritten later."}, follow_redirects=True
    )
    assert "Alpha Ltd sees it once the month is issued again." in resp.get_data(as_text=True)
    client.post(f"/tenants/{alpha}/report-actions", data={"title": "Added later", "period": PERIOD})
    client.post(
        f"/tenants/{alpha}/finding-notes", data={"rule_key": rule.key, "body": "Noted later", "visibility": "client"}
    )
    assert month_end.changed_since_approval(db, alpha, PERIOD)
    assert "Changed since it was approved." in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    queue = client.get(f"/reporting/{PERIOD}?show=review").get_data(as_text=True)
    assert "Alpha Ltd" in queue and "Changed since approval" in queue
    page = _client_report(client, db, alpha)
    assert "Signed off." in page
    assert "Rewritten later." not in page and "Added later" not in page and "Noted later" not in page
    # Nor does another of the client's emails carry the changes before they're approved.
    context = month_end.report_context(db, alpha, PERIOD, staff=False, approved_only=True)["month_end"]
    assert context["commentary"] == "Signed off."

    approve(client, f"/reporting/{PERIOD}/{alpha}/approve", data={"reason": "Updated our commentary"})
    assert work(client) == 1
    assert not month_end.changed_since_approval(db, alpha, PERIOD)
    assert "Changed since it was approved." not in client.get(f"/reporting/{PERIOD}/{alpha}").get_data(as_text=True)
    page = _client_report(client, db, alpha)
    assert "Rewritten later." in page and "Added later" in page and "Noted later" in page
    assert "Signed off." not in page


def test_the_approved_copy_is_what_the_files_were_built_from(client, db, two_tenants, monkeypatch):
    """Commentary edited while the approval builds the files isn't in them, so it isn't in the approved copy
    either: the client's report matches their PDF, and the month shows as changed since approval."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    pdf_html = []
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: pdf_html.append(html) or b"%PDF-1.7")
    _smtp_ready(db)
    _admin(client, db)
    delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    _plan(client, [alpha], include_xlsx="")
    client.post(f"/reporting/{PERIOD}/{alpha}/commentary", data={"commentary": "As approved."})
    real = month_end.render_files

    def edited_meanwhile(*args, **kwargs):
        files = real(*args, **kwargs)
        month_end.update_review(db, alpha, PERIOD, "analyst", commentary="Typed while it was building.")
        return files

    monkeypatch.setattr(month_end, "render_files", edited_meanwhile)
    # Without what the page showed, as one queued before an update: with it, the edit would stop the approval.
    month_end.queue_approval(db, store.get_tenant(db, alpha), PERIOD, "admin")
    assert work(client) == 1
    (html,) = pdf_html
    assert "As approved." in html and "Typed while it was building." not in html
    page = _client_report(client, db, alpha)
    assert "As approved." in page and "Typed while it was building." not in page
    assert month_end.changed_since_approval(db, alpha, PERIOD)


def test_reissue_after_a_report_left_the_plan_sends_only_the_plans_files(app, db, two_tenants, vault, cfg, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(delivery.export, "to_pdf", lambda html, base: b"%PDF-1.7")
    seed_tenant(db, alpha)
    _smtp_ready(db)
    delivery.add_contact(db, alpha, "", "it@alpha.com")
    schedule = _auto_plan(db, alpha, mode="approval", now=datetime(2026, 9, 15, tzinfo=UTC))
    db.execute(
        "UPDATE report_plans SET reports = ? WHERE id = ?", ('["review", "data:mailboxes"]', schedule["plan_id"])
    )
    tenant = store.get_tenant(db, alpha)
    oct5 = datetime(2026, 10, 5, 9, 0, tzinfo=UTC)
    assert month_end.approve(app, db, vault, tenant, "2026-10", "admin", now=oct5) is None
    ((_, _, first, _),) = sends()
    assert len(list(first.iter_attachments())) == 2
    # Mailboxes leaves the plan, the tenant is renamed, and the month is issued again.
    db.execute("UPDATE report_plans SET reports = '[\"review\"]' WHERE id = ?", (schedule["plan_id"],))
    db.execute("UPDATE tenants SET name = 'Alpha Group' WHERE id = ?", (alpha,))
    tenant = store.get_tenant(db, alpha)
    assert (
        month_end.approve(app, db, vault, tenant, "2026-10", "admin", reason="Renamed", now=oct5.replace(hour=10))
        is None
    )
    second = sends()[-1][2]
    names = [p.get_filename() for p in second.iter_attachments()]
    assert names == ["security-review-alpha-group.pdf"]
    assert [f["filename"] for f in month_end.frozen_files(db, alpha, "2026-10")] == names
