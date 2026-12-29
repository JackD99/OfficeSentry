"""A client's first report is a starting point: when it may go, what it says, and what the second one compares with."""

import json
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import db as db_module
from officesentry import delivery, emergency, first_reports, month_end, store
from officesentry.db import connect, migrate, utcnow
from officesentry.reports import monthly_review, summary
from officesentry.web import home as home_page
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_email import SENT, _schedule, _smtp_ready, fake_smtp  # noqa: F401

DEC = datetime(2026, 12, 2, 9, tzinfo=UTC)
JAN = datetime(2027, 1, 2, 9, tzinfo=UTC)

pytestmark = pytest.mark.usefixtures("nothing_unpicked")


@pytest.fixture
def new_client(db, two_tenants):
    """Alpha has never had a report, everything is collected, and the MSP has given its name."""
    alpha, _ = two_tenants
    db.execute("DELETE FROM first_reports")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    seed_tenant(db, alpha)
    _smtp_ready(db)
    return alpha


def _to_client(db, tenant_id, **kwargs):
    contact = delivery.add_contact(db, tenant_id, "Pat", "pat@alpha.example")
    return _schedule(db, tenant_id, [contact], **kwargs)


def _tick(app, db, vault, cfg, now):
    delivery.tick(app, db, vault, cfg, now=now)


def _emails():
    return [m for m in SENT if m[0] == "send"]


def _errors(db):
    return [r[0] for r in db.execute("SELECT error FROM email_deliveries WHERE status = 'failed' ORDER BY id")]


def _tenant(db, tenant_id):
    return store.get_tenant(db, tenant_id)


@pytest.fixture
def fresh_enough(monkeypatch):
    """These send at made-up times, so nothing is collected again first."""
    monkeypatch.setattr(delivery.schedule, "refresh_for_report", lambda *a, **k: True)


# -- Whether it can go ----------------------------------------------------------------------------------


def test_a_first_report_waits_for_the_msps_name_and_then_goes_once(app, db, vault, cfg, new_client, fresh_enough):
    sid = _to_client(db, new_client, last_period="2026-11")
    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    for minutes in range(3):
        _tick(app, db, vault, cfg, DEC + timedelta(minutes=minutes))
    assert not _emails()
    [error] = _errors(db)  # said once, not every minute
    assert error.startswith("Held back: Your company name is missing") and "goes by itself" in error
    row = db.execute("SELECT * FROM email_schedules WHERE id = ?", (sid,)).fetchone()
    assert row["last_period"] == "2026-11" and row["attempts"] == 0

    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    for minutes in range(3, 6):
        _tick(app, db, vault, cfg, DEC + timedelta(minutes=minutes))
    assert len(_emails()) == 1


def test_today_says_a_first_report_is_waiting_to_whoever_sees_the_client(
    client, db, two_tenants, new_client, monkeypatch
):
    _to_client(db, new_client, last_period="2020-01")
    make_user(db, "boss")
    make_user(db, "other", role="analyst", tenants=[two_tenants[1]])
    login(client, "boss")
    assert 'id="held"' not in client.get("/today").get_data(as_text=True)
    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    page = client.get("/today").get_data(as_text=True)
    assert "first report is waiting to go" in page and "Your company name is missing" in page
    client.post("/logout")
    login(client, "other")
    assert 'id="held"' not in client.get("/today").get_data(as_text=True)
    # Somebody whose role sees the emails, but not this client's.
    client.post("/logout")
    make_user(db, "partly")
    monkeypatch.setattr(home_page, "can", lambda cap, tid=None: not (cap == "emails.view" and tid == new_client))
    login(client, "partly")
    assert 'id="held"' not in client.get("/today").get_data(as_text=True)


def test_a_first_report_waits_for_the_first_collection(app, db, vault, cfg, new_client, fresh_enough):
    _to_client(db, new_client, last_period="2026-11")
    run = db.execute("SELECT id FROM runs WHERE tenant_id = ? AND collector = 'users'", (new_client,)).fetchone()["id"]
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
    waits = first_reports.held(db, _tenant(db, new_client))
    assert waits.why == first_reports.COLLECTING and waits.done == waits.every - 1
    _tick(app, db, vault, cfg, DEC)
    assert not _emails() and "hasn't finished" in _errors(db)[0]
    db.execute("UPDATE runs SET status = 'failed' WHERE id = ?", (run,))  # tried once is enough: it isn't held for good
    _tick(app, db, vault, cfg, DEC)
    assert len(_emails()) == 1


def test_a_month_that_went_by_while_it_waited_isnt_sent_as_well(app, db, vault, cfg, new_client, fresh_enough):
    _to_client(db, new_client, last_period="2026-11")
    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    _tick(app, db, vault, cfg, DEC)
    _tick(app, db, vault, cfg, JAN)
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    _tick(app, db, vault, cfg, JAN)
    _tick(app, db, vault, cfg, JAN)
    assert len(_emails()) == 1


def test_a_client_that_has_had_reports_is_never_held(db, two_tenants):
    assert first_reports.held(db, _tenant(db, two_tenants[0])) is None  # no name, nothing collected


def test_downloads_wait_too_for_staff_and_client(client, db, new_client):
    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    make_user(db, "boss")
    make_user(db, "pat", role="client", tenants=[new_client])
    for who, words in (("boss", "Your company name is missing"), ("pat", "Your first report isn&#39;t ready yet")):
        client.post("/logout")
        login(client, who)
        for file in ("report.pdf", "report.pdf?appendix=0", "report.xlsx"):
            resp = client.get(f"/tenants/{new_client}/{file}")
            assert resp.status_code == 409
        page = resp.get_data(as_text=True)
        assert words.replace("&#39;", "'") in page
        assert who == "boss" or "company name" not in page
    assert not db.execute("SELECT 1 FROM audit_log WHERE action = 'report_downloaded'").fetchone()


def test_the_page_says_when_the_first_collection_is_still_running(client, db, new_client):
    db.execute("UPDATE runs SET status = 'queued' WHERE tenant_id = ? AND collector = 'users'", (new_client,))
    make_user(db, "pat", role="client", tenants=[new_client])
    login(client, "pat")
    assert "for the first time" in client.get(f"/tenants/{new_client}/report").get_data(as_text=True)
    assert "for the first time" in client.get("/", follow_redirects=True).get_data(as_text=True)


# -- Send now ---------------------------------------------------------------------------------------------


def test_send_now_shows_it_first(client, db, new_client):
    sid = _to_client(db, new_client)
    make_user(db, "boss")
    login(client, "boss")
    listed = client.get(f"/tenants/{new_client}/schedules").get_data(as_text=True)
    assert f'action="/schedules/{sid}/send"' not in listed and f"/schedules/{sid}/preview#send" in listed
    resp = client.post(f"/schedules/{sid}/send")
    assert resp.status_code == 302 and resp.location.endswith(f"/schedules/{sid}/preview") and not _emails()
    page = client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    assert "Nothing has been sent yet" in page and "pat@alpha.example" in page and "first report" in page
    client.post(f"/schedules/{sid}/send", data={"from": "preview"})
    assert len(_emails()) == 1


def test_a_missing_name_is_said_before_any_email_goes_but_stops_only_a_first_one(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    _smtp_ready(db)
    sid = _to_client(db, alpha)
    _plan(db, alpha)
    make_user(db, "boss")
    login(client, "boss")
    review = f"/reporting/{month_end.current_period('UTC')}/{alpha}"
    for page in (f"/schedules/{sid}/preview", review):
        assert 'id="unnamed"' in client.get(page).get_data(as_text=True)
    # On a plan, it waits for the month to be approved too.
    assert "Open the review" in client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    client.post(f"/schedules/{sid}/send", data={"from": "preview"})
    assert not _emails()
    month_end.update_review(db, alpha, month_end.current_period("UTC"), "boss", state="approved")
    assert "Send this to Alpha" in client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    client.post(f"/schedules/{sid}/send", data={"from": "preview"})
    assert len(_emails()) == 1
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    for page in (f"/schedules/{sid}/preview", review):
        assert 'id="unnamed"' not in client.get(page).get_data(as_text=True)


def test_send_now_and_retry_refuse_while_it_isnt_ready(client, db, new_client):
    sid = _to_client(db, new_client)
    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    make_user(db, "boss")
    login(client, "boss")
    assert "Send this to" not in client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    page = client.post(f"/schedules/{sid}/send", data={"from": "preview"}, follow_redirects=True)
    assert "company name is missing" in page.get_data(as_text=True)
    failed = db.execute(
        "INSERT INTO email_deliveries (kind, schedule_id, tenant_id, subject, recipients, status, error, created_at)"
        " VALUES ('report', ?, ?, 'x', 'pat@alpha.example', 'failed', 'x', ?)",
        (sid, new_client, utcnow()),
    ).lastrowid
    assert client.post(f"/deliveries/{failed}/retry").location.endswith(f"/schedules/{sid}/preview")
    assert not _emails()


def test_the_files_can_be_opened_before_they_go(client, db, new_client):
    sid = _to_client(db, new_client)
    make_user(db, "boss")
    login(client, "boss")
    names = [n for _, n in delivery.attachment_plan(_tenant(db, new_client), ["review"], True, db)]
    for n, name in enumerate(names):
        resp = client.get(f"/schedules/{sid}/preview/files/{n}")
        assert resp.status_code == 200 and name in resp.headers["Content-Disposition"]
    assert client.get(f"/schedules/{sid}/preview/files/{len(names)}").status_code == 404
    kept = db.execute("SELECT detail FROM audit_log WHERE action = 'report_downloaded' ORDER BY id").fetchall()
    assert [r["detail"] for r in kept] == names
    assert not _emails()


def test_it_only_goes_to_the_people_its_page_showed(client, db, new_client):
    sid = _to_client(db, new_client)
    make_user(db, "boss")
    login(client, "boss")
    page = client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    shown = re.search(r'name="to" value="([^"]*)"', page).group(1)
    db.execute("UPDATE contacts SET email = 'new@alpha.example' WHERE tenant_id = ?", (new_client,))
    page = client.post(f"/schedules/{sid}/send", data={"from": "preview", "to": shown}, follow_redirects=True)
    assert "Who it goes to has changed" in page.get_data(as_text=True) and not _emails()


# -- What it says -------------------------------------------------------------------------------------------


def _reviews(db, tenant_id):
    """The same review as a first report and as any other."""
    first = monthly_review.build(db, _tenant(db, tenant_id))
    db.execute("INSERT INTO first_reports (tenant_id, source) VALUES (?, 'before')", (tenant_id,))
    other = monthly_review.build(db, _tenant(db, tenant_id))
    db.execute("DELETE FROM first_reports")
    return first, other


def test_only_the_framing_changes(db, new_client):
    first, other = _reviews(db, new_client)
    assert first.stage.kind == first_reports.FIRST and other.stage is None
    assert first.counts == other.counts and [k.value for k in first.kpis] == [k.value for k in other.kpis]
    assert [r.key for r in first.failing] == [r.key for r in other.failing]
    a, b = summary.monthly(first), summary.monthly(other)
    assert a.verdict.label == "Starting point" and "should be fixed now" not in a.verdict.headline
    critical = sum(r.severity == "critical" for r in first.failing)
    assert not critical or f"{critical} critical" in a.verdict.headline
    assert a.verdict.detail == b.verdict.detail and a.tally == b.tally and a.paragraphs[0] == b.paragraphs[0]
    assert summary.monthly(first, framed=False).verdict == b.verdict  # the team's own pages judge every client alike


def test_the_worst_three_lead_with_whats_planned_beside_them(client, db, new_client):
    db.execute(
        "INSERT INTO report_actions (tenant_id, title, detail, status, position, created_by, created_at, updated_at)"
        " VALUES (?, 'New firewall', '', 'planned', 1, 'boss', ?, ?)",
        (new_client, utcnow(), utcnow()),
    )
    sid = _to_client(db, new_client)
    make_user(db, "boss")
    login(client, "boss")
    worst = [r.key for r in monthly_review.build(db, _tenant(db, new_client)).failing[:3]]
    page = client.get(f"/schedules/{sid}/preview").get_data(as_text=True)
    assert all(f'name="when-{key}"' in page for key in worst)
    month = month_end.shift_period(month_end.current_period("UTC"), 1)
    # A check that isn't one of the three, and one that doesn't exist, are left alone.
    data = {"schedule": sid, f"when-{worst[1]}": month, "when-nonsense": month}
    for _ in range(2):  # a double press plans it once
        resp = client.post(f"/tenants/{new_client}/first-report/plan", data=data)
    assert resp.location.endswith(f"/schedules/{sid}/preview")
    rows = db.execute("SELECT rule_key, target_month FROM report_actions WHERE rule_key IS NOT NULL").fetchall()
    assert [tuple(r) for r in rows] == [(worst[1], month)]

    me = month_end.report_context(db, new_client, month_end.current_period("UTC"), staff=False)["month_end"]
    asked = summary.decisions(monthly_review.build(db, _tenant(db, new_client)), me["actions"])
    assert asked.heading == "What to do first" and [d.check for d in asked.lead] == worst
    assert asked.lead[1].status_label == "Planned" and asked.lead[1].target and not asked.lead[1].request
    assert [d.title for d in asked.rest] == ["New firewall"]
    page = client.get(f"/tenants/{new_client}/report").get_data(as_text=True)
    assert "What else we plan to do" in page and "New firewall" in page and "Starting point" in page


def test_an_emergency_account_isnt_one_of_the_first_steps(app, client, db, new_client):
    """The three to do first leave out what's that way on purpose, and every copy says why (``summary.on_purpose``)."""

    def asked():
        report = monthly_review.build(db, _tenant(db, new_client))
        return summary.decisions(monthly_review.leave_out(report, hidden))

    unpack(db)
    db.execute(
        "UPDATE objects SET data = json_set(data, '$.isMfaCapable', json('true'), '$.methodsRegistered',"
        " json('[\"fido2SecurityKey\"]')) WHERE kind = 'mfa_registration' AND object_id = 'u4'"
    )
    failing = [r.key for r in monthly_review.build(db, _tenant(db, new_client)).failing]
    keep = ["admins_ca_mfa", *[k for k in failing if k != "admins_ca_mfa"][:3]]
    hidden = {f"check:{k}" for k in failing if k not in keep}
    before = [d.check for d in asked().lead]
    assert "admins_ca_mfa" in before and len(before) == 3

    emergency.confirm(db, new_client, "u4", "boss")
    after = asked()
    assert {d.check for d in after.lead} == set(keep[1:])  # and the next worst takes its place
    assert len(after.notes) == 1 and "on purpose" in after.notes[0]
    s = db.execute("SELECT * FROM email_schedules WHERE id = ?", (_to_client(db, new_client),)).fetchone()
    built = delivery.build_report_email(app, db, s, _tenant(db, new_client), [], attach=False).email
    make_user(db, "pat", role="client", tenants=[new_client])
    login(client, "pat")
    page = client.get(f"/tenants/{new_client}/report").get_data(as_text=True)
    for copy in (built.html, built.text, page):
        assert "out of the second sign-in step on purpose" in copy


def test_a_planned_first_step_is_on_the_clients_home_once(client, db, new_client):
    worst = monthly_review.build(db, _tenant(db, new_client)).failing[0]
    month_end.add_action(db, new_client, "Turn that on", "", "boss", rule_key=worst.key)
    month_end.update_review(db, new_client, month_end.current_period("UTC"), "boss", state="approved")
    make_user(db, "pat", role="client", tenants=[new_client])
    login(client, "pat")
    page = client.get("/").get_data(as_text=True)
    assert "Turn that on" in page and f"check:{worst.key}" not in page


# -- The second one -------------------------------------------------------------------------------------------


def test_the_second_report_says_what_improved_and_the_third_doesnt(app, db, vault, cfg, new_client, fresh_enough):
    _to_client(db, new_client, last_period="2026-11")
    _tick(app, db, vault, cfg, DEC)
    kept = json.loads(db.execute("SELECT facts FROM first_reports").fetchone()[0])
    assert kept["failing"] and len(kept["steps"]) == 3
    assert monthly_review.build(db, _tenant(db, new_client), DEC).stage.kind == first_reports.FIRST  # still December's

    # One check is put right, by saying the first report had one more that now passes.
    now_passes = kept["passed"].pop()
    kept["failing"][now_passes] = 2
    kept["steps"][0] = {"item": f"check:{now_passes}", "check": now_passes, "title": "Put this right"}
    db.execute("UPDATE first_reports SET facts = ?", (json.dumps(kept),))
    report = monthly_review.build(db, _tenant(db, new_client), JAN)
    done = first_reports.progress(report)
    assert done.was == len(kept["failing"]) and done.passed >= 1
    assert done.passed + done.accepted + done.better + done.same + done.worse + done.unknown == done.was
    assert (done.steps[0].title, done.steps[0].state) == ("Put this right", "Done")

    # A check that now finds more than it did isn't said to need the same attention.
    key, found = next((r.key, len(r.findings)) for r in report.failing if r.key in kept["failing"])
    for was, line in ((found - 1, "with more accounts"), (found, "the same attention"), (found + 1, "with fewer")):
        report.stage.facts["failing"] = {key: was}
        assert line in " ".join(first_reports.progress(report).lines), line

    _tick(app, db, vault, cfg, JAN)
    text = _emails()[-1][2].get_body(("plain",)).get_content()
    assert "Since your starting point on 2 Dec 2026" in text and "Put this right. Done." in text
    assert summary.STARTING_POINT not in text
    _tick(app, db, vault, cfg, datetime(2027, 2, 2, 9, tzinfo=UTC))
    assert len(_emails()) == 3
    assert "starting point" not in _emails()[-1][2].get_body(("plain",)).get_content().lower()


def test_whats_left_out_of_a_report_isnt_named_in_what_improved(db, new_client):
    report = monthly_review.build(db, _tenant(db, new_client), DEC)
    asked = summary.decisions(report)
    first_reports.given(db, new_client, "2026-12", first_reports.facts(report, asked), DEC)
    hidden = asked.lead[0].check
    later = monthly_review.leave_out(monthly_review.build(db, _tenant(db, new_client), JAN), {f"check:{hidden}"})
    done = first_reports.progress(later)
    assert asked.lead[0].title not in [s.title for s in done.steps] and done.unknown >= 1


def test_the_email_leaves_out_the_parts_its_report_does(app, db, new_client, monkeypatch):
    report = monthly_review.build(db, _tenant(db, new_client), DEC)
    first_reports.given(db, new_client, "2026-12", first_reports.facts(report, summary.decisions(report)), DEC)
    sid = _to_client(db, new_client)
    s = db.execute("SELECT * FROM email_schedules WHERE id = ?", (sid,)).fetchone()
    context = month_end.report_context

    def email(*parts):
        def without(*args, **kwargs):
            out = context(*args, **kwargs)
            out["month_end"]["hidden"] = {*out["month_end"]["hidden"], *parts}
            return out

        monkeypatch.setattr(month_end, "report_context", without)
        with app.test_request_context():
            built = delivery.build_report_email(app, db, s, _tenant(db, new_client), [], now=JAN, attach=False)
        return built.email.text + built.email.html

    step = f"{summary.decisions(report).lead[0].title}: <strong>Still to do"
    assert "Since your starting point" in email() and step in email()
    assert "Since your starting point" in email("part:next") and step not in email("part:next")
    assert "Since your starting point" not in email("part:did")


def test_a_copy_for_the_team_isnt_the_clients_first(app, db, vault, cfg, new_client, fresh_enough):
    team = delivery.add_contact(db, None, "Sam", "sam@msp.example")
    _schedule(db, new_client, [team], last_period="2026-11")
    _tick(app, db, vault, cfg, DEC)
    assert len(_emails()) == 1 and first_reports.is_first(db, new_client)


def test_weekly_reports_and_a_late_first(db, new_client):
    given = datetime(2027, 1, 3, 9, tzinfo=UTC)  # the December email, sent by hand before January's send time
    first_reports.given(db, new_client, "2026-12", {"failing": {}}, given)
    kind = lambda now, period=None: getattr(first_reports.stage(db, new_client, now, period), "kind", None)  # noqa: E731
    assert kind(given) == kind(given, "2026-12") == first_reports.FIRST
    assert kind(given, "2027-01") == first_reports.SECOND
    db.execute("DELETE FROM first_reports")
    first_reports.given(db, new_client, "2026-W52", {"failing": {}}, datetime(2026, 12, 21, 9, tzinfo=UTC))
    assert kind(datetime(2026, 12, 28, 9, tzinfo=UTC), "2026-W53") == first_reports.SECOND


# -- Month-end ------------------------------------------------------------------------------------------------


def _plan(db, tenant_id, **kwargs):
    values = {
        "name": "Monthly",
        "reports": ["review"],
        "include_xlsx": 1,
        "day_of_month": 1,
        "hour": 8,
        "timezone": "UTC",
        "subject": "",
        "message": "",
        "mode": "approval",
        "delivery": "portal",
        "bcc_team": 0,
        "include_appendix": 1,
    } | kwargs
    plan = month_end.save_plan(db, values, "boss")
    month_end.apply_plan(db, month_end.get_plan(db, plan), [tenant_id], "boss", "UTC")


def test_approving_waits_and_a_bulk_approval_leaves_first_ones_to_be_seen(app, client, db, vault, new_client):
    _plan(db, new_client)
    period = month_end.current_period("UTC")
    make_user(db, "boss")
    login(client, "boss")
    page = approve(client, f"/reporting/{period}/approve", data={"tenants": new_client}, follow_redirects=True)
    assert "left for you to look at" in page.get_data(as_text=True)
    assert not db.execute("SELECT 1 FROM tasks WHERE kind = 'approve'").fetchone()
    page = client.get(f"/reporting/{period}/{new_client}").get_data(as_text=True)
    assert "first report" in page and "when-" in page

    db.execute("DELETE FROM settings WHERE key = 'brand_name'")
    with pytest.raises(month_end.ApprovalError, match="company name"):
        month_end.approve(app, db, vault, _tenant(db, new_client), period, "boss")
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    assert month_end.approve(app, db, vault, _tenant(db, new_client), period, "boss") is None
    row = db.execute("SELECT * FROM first_reports").fetchone()
    assert row["first_period"] == period and json.loads(row["facts"])["steps"]


# -- What Office Sentry can't know ----------------------------------------------------------------------------


def test_somebody_can_say_it_went_another_way_and_take_that_back(client, db, new_client):
    make_user(db, "boss")
    login(client, "boss")
    url = f"/tenants/{new_client}/first-report"
    client.post(url, data={"what": "sent"})
    assert first_reports.stage(db, new_client).kind == first_reports.FIRST and not first_reports.is_first(
        db, new_client
    )
    client.post(url, data={"what": "undo"})
    assert first_reports.is_first(db, new_client)
    client.post(url, data={"what": "before"})
    assert first_reports.stage(db, new_client) is None
    client.post(url, data={"what": "undo"})
    first_reports.given(db, new_client, "2026-12", {}, DEC)
    client.post(url, data={"what": "undo"})  # Office Sentry sent it, so that stays
    assert not first_reports.is_first(db, new_client)
    assert client.post(url, data={"what": "nonsense"}).status_code == 400


# -- The update --------------------------------------------------------------------------------------------------


def test_the_update_leaves_clients_that_have_had_a_report_as_they_are(tmp_path, monkeypatch):
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [f for f in every if f[0] < 103])
    conn = connect(tmp_path / "old.db")
    migrate(conn)
    conn.execute("INSERT INTO audit_log (ts, action) VALUES ('2026-06-01T00:00:00Z', 'login')")
    names = ["emailed", "maybe", "issued", "downloaded", "portal", "forgotten", "never", "failed"]
    ids = {}
    for name in names:
        ids[name] = store.create_tenant(conn, name, f"{name}.onmicrosoft.com", None)
        conn.execute("UPDATE tenants SET created_at = '2026-07-01T00:00:00Z' WHERE id = ?", (ids[name],))
    conn.execute("UPDATE tenants SET created_at = '2025-01-01T00:00:00Z' WHERE id = ?", (ids["forgotten"],))
    at = "2026-08-01T00:00:00Z"
    for name, status, error in (
        ("emailed", "sent", None),
        ("maybe", "failed", "Not confirmed: the connection was lost, so it may have arrived."),
        ("failed", "failed", "Refused"),
    ):
        conn.execute(
            "INSERT INTO email_deliveries (kind, tenant_id, subject, recipients, status, error, created_at)"
            " VALUES ('report', ?, 'x', 'x', ?, ?, ?)",
            (ids[name], status, error, at),
        )
    conn.execute(
        "INSERT INTO issued_reports (tenant_id, kind, title, filename, content_type, data, size, sha256, period,"
        " version, trigger, issued_at) VALUES (?, 'review', 'x', 'x', 'x', x'00', 1, 'x', '2026-08', 1, 'approval', ?)",
        (ids["issued"], at),
    )
    conn.execute(
        "INSERT INTO audit_log (ts, action, tenant_id, detail) VALUES (?, 'report_downloaded', ?, 'pdf')",
        (at, ids["downloaded"]),
    )
    user = conn.execute(
        "INSERT INTO users (username, password_hash, role, created_at, last_login_at)"
        " VALUES ('p', 'x', 'client', ?, ?)",
        (at, at),
    ).lastrowid
    conn.execute("INSERT INTO user_tenants (user_id, tenant_id) VALUES (?, ?)", (user, ids["portal"]))
    conn.commit()
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    migrate(conn)
    first = {name for name in names if first_reports.is_first(conn, ids[name])}
    assert first == {"never", "failed"}
    assert all(first_reports.stage(conn, ids[n]) is None for n in names if n not in first)
    conn.close()
