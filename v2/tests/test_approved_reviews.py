"""Where a client's reviews wait for approval, its people see the last approved one from every page, download and
email, whatever has changed since, and nothing of one nobody has approved. One test for each way in."""

from __future__ import annotations

import io
import re
from html import unescape

import pytest
from openpyxl import load_workbook

from officesentry import client_portal, delivery, first_reports, grades, month_end, store
from officesentry.reports import designs, export, kept_review, monthly_review
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.stored import unpack
from tests.test_email import SENT, _row, _schedule, _smtp_ready, fake_smtp  # noqa: F401 (autouse fixture)
from tests.test_month_end import _admin, _plan, this_month, work
from tests.test_no_false_all_clear import _keep_out

NEW = "only-since@alpha.example"  # somebody a check found after the review was approved
NOTE = "Only in the draft."


def _text(resp, status=200) -> str:
    assert resp.status_code == status, resp.status_code
    return re.sub(r"<wbr ?/?>|\u200b", "", resp.get_data(as_text=True))  # where a long address may break


@pytest.fixture(autouse=True)
def printed(monkeypatch):
    """The pages the PDFs were made from."""
    pages: list[str] = []
    monkeypatch.setattr(export, "to_pdf", lambda page, base: pages.append(page) or b"%PDF-1.7")
    return pages


@pytest.fixture
def alpha(client, db, two_tenants):
    """A client on a plan that waits for approval, with somebody there who signs in and gets its emails."""
    tenant_id, _ = two_tenants
    seed_tenant(db, tenant_id)
    _smtp_ready(db)
    db.execute("INSERT INTO settings (key, value) VALUES ('brand_name', 'Harbour IT')")
    client_portal.save(db, client_portal.EVERYTHING, "admin", tenant_id)
    delivery.add_contact(db, tenant_id, "Pat", "pat@alpha.example")
    make_user(db, "pat", role="client", tenants=[tenant_id])
    _admin(client, db)
    assert _plan(client, [tenant_id]).status_code == 302
    return tenant_id


def _as(client, user):
    client.post("/logout")
    login(client, user)
    return client


def _approve(client, db, tenant_id) -> None:
    period = this_month()
    approve(client, f"/reporting/{period}/{tenant_id}/approve")
    work(client)
    assert month_end.state_of(db, tenant_id, period) in ("approved", "sent")


def _something_new(db, tenant_id) -> None:
    """A problem somebody has now that they hadn't when the review was approved, and a note nobody has approved."""
    tenant = store.get_tenant(db, tenant_id)
    was = next(f.subject for r in monthly_review.build(db, tenant).failing for f in r.findings if "@" in f.subject)
    unpack(db)
    db.execute("UPDATE objects SET data = replace(data, ?, ?)", (was, NEW))
    month_end.update_review(db, tenant_id, this_month(), "admin", commentary=NOTE)
    assert NEW in {f.subject for r in monthly_review.build(db, tenant).failing for f in r.findings}


def _next_month(monkeypatch) -> str:
    """The month after the approved one has begun."""
    from officesentry.web import client_review, reporting

    later = month_end.shift_period(this_month(), 1)
    for page in (client_review, reporting):
        monkeypatch.setattr(page, "period_now", lambda: later)
    return later


def _cells(resp) -> str:
    assert resp.status_code == 200
    book = load_workbook(io.BytesIO(resp.data), read_only=True)
    return "\n".join(str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row if c)


# -- Before anything was approved -------------------------------------------------------------------------


def test_the_pages_say_its_on_its_way(client, db, alpha):
    top = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    _as(client, "pat")
    for address in ("/", f"/tenants/{alpha}/report"):
        page = _text(client.get(address))
        assert "review is on its way" in page and top.name not in page and "Your grade" not in page, address


@pytest.mark.parametrize(
    "name", ["report.pdf", "report.pdf?as=summary", "report.pdf?as=detailed", "report.xlsx", "report.csv"]
)
def test_no_download_is_made(client, alpha, printed, name):
    _as(client, "pat")
    page = _text(client.get(f"/tenants/{alpha}/{name}"), 409)
    assert "review is on its way" in page and not printed


def test_a_reply_says_nothing_about_what_was_found(client, db, alpha):
    top = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    _as(client, "pat")
    form = {"item": f"check:{top.key}", "kind": "question", "message": "Is this open?"}
    assert client.post(f"/tenants/{alpha}/client-portal/reply", data=form).status_code == 404


def test_nothing_else_a_client_opens_is_the_review():
    """A page added to the review's part of the portal needs a test here."""
    review = {e for e, part in client_portal.PAGE_ENDPOINTS.items() if part == "review"}
    assert review == {
        "reports.tenant_report",
        "reports.tenant_report_pdf",
        "reports.tenant_report_xlsx",
        "across.review_csv",
    }


def test_a_person_with_two_clients_sees_only_the_approved_ones_grade(client, db, two_tenants, alpha):
    _, bravo = two_tenants
    seed_tenant(db, bravo)
    client_portal.save(db, client_portal.EVERYTHING, "admin", bravo)
    make_user(db, "both", role="client", tenants=[alpha, bravo])
    _as(client, "both")
    card = lambda: next(c for c in _text(client.get("/")).split("<section") if "Open Alpha Ltd" in c)  # noqa: E731
    assert 'class="grade ' not in card()
    assert "review is on its way" in _text(client.get(f"/tenants/{alpha}"))
    assert "review is on its way" not in _text(client.get(f"/tenants/{bravo}"))
    _approve(_as(client, "admin"), db, alpha)
    _as(client, "both")
    assert 'class="grade ' in card()


def test_the_team_still_sees_it_and_is_told_the_client_doesnt(client, alpha):
    page = _text(client.get(f"/tenants/{alpha}/report"))
    assert "see this one yet" in page and 'id="decide"' in page


def test_looking_as_the_client_shows_what_the_client_sees(client, db, alpha):
    client.post(f"/tenants/{alpha}/client-portal/preview")
    page = _text(client.get(f"/tenants/{alpha}/report"))
    assert "review is on its way" in page and 'id="decide"' not in page


# -- After: the approved one, whatever has changed ---------------------------------------------------------


def test_the_pages_show_the_approved_one(client, db, alpha, monkeypatch):
    _approve(client, db, alpha)
    _something_new(db, alpha)
    assert NEW in _text(client.get(f"/tenants/{alpha}/report"))  # the team's is as it is now
    for step in ("this month", "the next, before it's approved"):
        _as(client, "pat")
        for address in ("/", f"/tenants/{alpha}/report"):
            page = _text(client.get(address))
            assert "review is on its way" not in page and NEW not in page and NOTE not in page, (step, address)
        _next_month(monkeypatch)


def test_every_download_is_the_approved_one(client, db, alpha, printed, monkeypatch):
    _approve(client, db, alpha)
    _something_new(db, alpha)
    _next_month(monkeypatch)
    printed.clear()
    _as(client, "pat")
    for style in ("summary", "detailed"):
        assert client.get(f"/tenants/{alpha}/report.pdf?as={style}").status_code == 200
    assert len(printed) == 2 and all(NEW not in page and NOTE not in page for page in printed)
    assert NEW not in _cells(client.get(f"/tenants/{alpha}/report.xlsx"))
    assert NEW not in _text(client.get(f"/tenants/{alpha}/report.csv"))
    # The team's own copies have it, so the ones above would have too.
    _as(client, "admin")
    assert NEW in _cells(client.get(f"/tenants/{alpha}/report.xlsx"))
    assert NEW in _text(client.get(f"/tenants/{alpha}/report.csv"))


def test_a_copy_that_cant_be_read_shows_nothing_rather_than_todays(client, db, alpha):
    _approve(client, db, alpha)
    db.execute("UPDATE approved_reviews SET report = x'00'")
    _as(client, "pat")
    assert "review is on its way" in _text(client.get(f"/tenants/{alpha}/report"))


def test_an_older_month_issued_again_doesnt_replace_a_later_one(db, alpha):
    tenant = store.get_tenant(db, alpha)
    data = kept_review.pack(monthly_review.build(db, tenant))
    kept_review.keep(db, alpha, "2026-10", "2026-11-01T08:00:00Z", data)
    kept_review.keep(db, alpha, "2026-09", "2026-11-02T08:00:00Z", data)
    assert kept_review.when(db, alpha)["period"] == "2026-10"


def test_a_kept_review_reads_the_same_as_the_one_it_was_made_from(db, alpha):
    tenant = store.get_tenant(db, alpha)
    report = monthly_review.build(db, tenant)
    back = kept_review.unpack(kept_review.pack(report), tenant)
    for name in (
        "results",
        "kpis",
        "licences",
        "graded",
        "fixed",
        "months",
        "generated_at",
        "period_start",
        "freshness",
    ):
        assert getattr(back, name) == getattr(report, name), name


def test_a_plan_that_doesnt_wait_shows_todays(client, db, alpha):
    db.execute("UPDATE report_plans SET mode = 'auto', delivery = 'email'")
    _something_new(db, alpha)
    _as(client, "pat")
    assert NEW in _text(client.get(f"/tenants/{alpha}/report"))


# -- Emails ----------------------------------------------------------------------------------------------


def _own_schedule(db, tenant_id, reports=("review",)):
    contact = db.execute("SELECT id FROM contacts WHERE tenant_id = ?", (tenant_id,)).fetchone()[0]
    return _row(db, "email_schedules", _schedule(db, tenant_id, [contact], reports=reports))


def _mail() -> list:
    return [m[2] for m in SENT if m[0] == "send"]


def test_a_scheduled_email_waits_for_the_approval_then_goes(client, db, alpha, app, vault, cfg, monkeypatch):
    monkeypatch.setattr(delivery.schedule, "refresh_for_report", lambda *a, **k: True)
    s = _own_schedule(db, alpha)
    db.execute(
        "UPDATE email_schedules SET last_period = NULL, created_at = '2020-01-01T00:00:00Z' WHERE id = ?", (s["id"],)
    )
    delivery.tick(app, db, vault, cfg)
    assert not _mail()
    said = db.execute("SELECT error FROM email_deliveries WHERE schedule_id = ?", (s["id"],)).fetchone()[0]
    assert said.startswith(first_reports.HELD) and "hasn't been approved" in said
    _approve(client, db, alpha)
    sent = len(_mail())
    _something_new(db, alpha)
    delivery.tick(app, db, vault, cfg)
    assert len(_mail()) == sent + 1
    assert NEW not in _mail()[-1].as_string() and NOTE not in _mail()[-1].as_string()


def test_send_now_waits_too(client, db, alpha):
    s = _own_schedule(db, alpha)
    page = _text(client.post(f"/schedules/{s['id']}/send", data={"from": "preview"}, follow_redirects=True))
    assert "hasn&#39;t been approved" in page and not _mail()


@pytest.mark.parametrize("reports", [("summary",), ("review", "data:users"), ()])
def test_every_email_with_the_review_in_waits(db, alpha, reports):
    s = _own_schedule(db, alpha, tuple(monthly_review.SUMMARY_KEY if r == "summary" else r for r in reports))
    assert delivery.held(db, s, store.get_tenant(db, alpha), "UTC").why == first_reports.APPROVAL


def test_an_email_waits_when_the_approved_copy_cant_be_read(client, db, alpha):
    """Rather than going with today's review, which nobody has approved."""
    _approve(client, db, alpha)
    s, tenant = _own_schedule(db, alpha), store.get_tenant(db, alpha)
    assert delivery.held(db, s, tenant, "UTC") is None
    db.execute("UPDATE approved_reviews SET report = x'00'")
    assert delivery.held(db, s, tenant, "UTC").why == first_reports.APPROVAL


@pytest.mark.parametrize("starter", ["executive", "full", "quarterly"])
def test_a_custom_report_in_an_email_is_drawn_from_the_approved_review(client, db, alpha, app, printed, starter):
    design = designs.create(db, "Ours", "admin", designs.STARTERS[starter][2])
    _approve(client, db, alpha)
    _something_new(db, alpha)
    s, tenant = _own_schedule(db, alpha, (designs.key_of(design),)), store.get_tenant(db, alpha)
    printed.clear()
    delivery.build_report_email(app, db, s, tenant, [], period=this_month())
    (page,) = printed
    assert "Alpha Ltd" in page and NEW not in re.sub(r"<wbr ?/?>|\u200b", "", page) and NOTE not in page


def test_other_reports_go_without_a_word_of_the_review(client, db, alpha):
    s = _own_schedule(db, alpha, ("data:users",))
    client.post(f"/schedules/{s['id']}/send", data={"from": "preview", "to": "pat@alpha.example; "})
    (mail,) = _mail()
    text = mail.get_body(("plain",)).get_content() + mail.get_body(("html",)).get_content()
    assert "Attached:" in text and "Grade" not in text and "decide" not in text and "Most urgent" not in text


def test_the_approval_email_and_its_files_say_the_same_after_new_data(client, db, alpha, app):
    """The email goes after the files were made, so it's read from the review they were made from."""
    _approve(client, db, alpha)
    _something_new(db, alpha)
    tenant = store.get_tenant(db, alpha)
    s = _own_schedule(db, alpha)
    kept = kept_review.load(db, tenant)
    built = delivery.build_report_email(app, db, s, tenant, [], period=this_month())
    assert (
        built.graded
        == monthly_review.client_copy(
            kept, month_end.report_context(db, alpha, this_month(), staff=False, approved_only=True)["month_end"]
        ).graded
    )
    assert NEW not in built.email.html + built.email.text


def test_the_team_gets_its_own_copy_without_waiting(db, alpha):
    contact = delivery.add_contact(db, None, "Service desk", "desk@msp.example")
    s = _row(db, "email_schedules", _schedule(db, alpha, [contact], reports=("review",)))
    assert delivery.held(db, s, store.get_tenant(db, alpha), "UTC") is None


def test_a_grade_switched_off_since_the_approval_is_gone(client, db, alpha):
    _approve(client, db, alpha)
    tenant = store.get_tenant(db, alpha)
    assert kept_review.load(db, tenant).grade_shown
    grades.set_shown(db, False, False)
    assert not kept_review.load(db, tenant).grade_shown
    _as(client, "pat")
    assert "Your grade" not in _text(client.get(f"/tenants/{alpha}/report"))


# -- What the team left out ------------------------------------------------------------------------------


def test_a_serious_problem_left_out_is_said_to_the_team_and_not_the_client(client, db, alpha):
    left = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    assert left.severity in ("critical", "high")
    month_end.leave_out(db, alpha, this_month(), f"check:{left.key}", "admin")
    page = _text(client.get(f"/reporting/{this_month()}/{alpha}"))
    assert "Put it in, or leave it out and say why" in page and left.summary.strip(".") in unescape(page)
    client.post(f"/reporting/{this_month()}/{alpha}/approve", data={})
    work(client)
    assert month_end.state_of(db, alpha, this_month()) == "draft"
    _keep_out(db, alpha, this_month())
    _approve(client, db, alpha)
    _as(client, "pat")
    assert left.name not in _text(client.get(f"/tenants/{alpha}/report"))


def test_a_check_left_out_of_the_review_they_see_stays_off_their_findings(client, db, alpha, monkeypatch):
    left = monthly_review.build(db, store.get_tenant(db, alpha)).failing[0]
    month_end.leave_out(db, alpha, this_month(), f"check:{left.key}", "admin")
    _keep_out(db, alpha, this_month())
    _approve(client, db, alpha)
    _next_month(monkeypatch)
    _as(client, "pat")
    assert f'id="check-{left.key}"' not in _text(client.get(f"/tenants/{alpha}/findings"))
