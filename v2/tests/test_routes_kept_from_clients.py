"""Routes to admin is only shown to a client's people when somebody picks it for them (``client_portal.BY_NAME``), and
so is the check on new routes (2.13): nothing they can open, and nothing sent to them, says a route was found.

Every file is read by its contents: a workbook's cells, and the page a PDF is made from."""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal as portal
from officesentry import delivery, findings, month_end, store
from officesentry.alerts import Alerting, after_sync
from officesentry.checks import RULES
from officesentry.reports import data_reports, designs, schemes
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_email import _schedule, _smtp_ready, fake_smtp, sends  # noqa: F401
from tests.test_month_end import _plan, work
from tests.test_new_admin_routes import KEY, routes
from tests.test_report_designs import _block, _doc
from tests.test_routes_to_admin import world  # noqa: F401

TITLE = next(r.title for r in RULES if r.key == KEY)
PERIOD = month_end.current_period("UTC")
PICKED = portal.Choice(portal.EVERYTHING.pages, frozenset({"mfa", "routes-to-admin"}))
CHOICES = {"suggested": None, "everything": portal.EVERYTHING}


@pytest.fixture
def alpha(db, two_tenants, world, monkeypatch):  # noqa: F811
    """A client with three routes open and one closed, whose PDFs come back as the pages they're made from."""
    monkeypatch.setattr("officesentry.reports.export.pdf_available", lambda: True)
    monkeypatch.setattr("officesentry.reports.export.to_pdf", lambda html, base_url: html.encode())
    seed_tenant(db, two_tenants[0], **world)
    closed = next(iter(routes(db, two_tenants[0]).values()))
    db.execute("UPDATE findings SET resolved_at = first_seen WHERE id = ?", (closed["id"],))
    assert len(routes(db, two_tenants[0])) == 3
    return two_tenants[0]


def words(name: str, data: bytes) -> str:
    """What a file says."""
    if not name.endswith(".xlsx"):
        return unescape(data.decode("utf-8-sig"))
    book = load_workbook(BytesIO(data))
    return "\n".join(str(c) for sheet in book for row in sheet.iter_rows(values_only=True) for c in row if c)


def says(db, tenant_id: int, text: str) -> bool:
    """Whether a text gives away that a route was found: the check, a reference, or the report to open."""
    sql = "SELECT subject FROM findings WHERE tenant_id = ? AND rule_key = ?"
    told = [TITLE, "Routes to admin", *(f["subject"] for f in db.execute(sql, (tenant_id, KEY)))]
    return any(t in text for t in told)


PAGES = ("findings", "findings.csv", "findings.xlsx", "report", "report.pdf", "report.xlsx", "report.csv")
MORE = ("findings/resolved", "findings/resolved.csv", "changes", "changes.pdf", "changes.xlsx")


def opened(client, db, tenant_id: int, paths) -> dict[str, bool]:
    """What each page or file the client opens says about it."""
    out = {}
    for path in paths:
        answer = client.get(f"/tenants/{tenant_id}/{path}".rstrip("/"))
        assert answer.status_code == 200, path
        out[path or "home"] = says(db, tenant_id, words(path, answer.data))
    return out


@pytest.mark.parametrize("choice", CHOICES)
def test_a_clients_people_never_come_across_it(client, db, alpha, choice):
    if CHOICES[choice]:
        portal.save(db, CHOICES[choice], "admin")
    paths = ("", *PAGES, *(MORE if CHOICES[choice] else ()))
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    assert not any(opened(client, db, alpha, paths).values()), opened(client, db, alpha, paths)
    fid = next(iter(routes(db, alpha).values()))["id"]
    assert client.get(f"/tenants/{alpha}/findings/{fid}").status_code == 404
    assert client.get(f"/findings/{fid}/sheet").status_code == 404

    portal.save(db, PICKED, "admin", alpha)
    shown = opened(client, db, alpha, ("", *PAGES, *MORE))
    assert all(shown.values()), shown
    assert client.get(f"/findings/{fid}/sheet").status_code == 200


def test_the_team_sees_it_and_is_told_the_client_does_not(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    assert all(opened(client, db, alpha, ("findings", "findings.csv", "changes")).values())
    review = client.get(f"/reporting/{PERIOD}/{alpha}").text
    assert "routes to admin rights to review" in review and "see this check in the portal" in review
    page = unescape(client.get(f"/tenants/{alpha}/report").text)
    assert f"{TITLE}: this check has findings that Alpha Ltd doesn't see" in page
    assert "left out of Alpha Ltd's copy" not in page  # nobody left anything out themselves
    assert "Route " not in page

    client.post(f"/tenants/{alpha}/client-portal/preview")  # as the client would see it
    assert not any(opened(client, db, alpha, ("", "findings", "report")).values())
    client.post("/client-portal/exit")
    portal.save(db, PICKED, "admin", alpha)
    assert "see this check in the portal" not in client.get(f"/reporting/{PERIOD}/{alpha}").text
    page = unescape(client.get(f"/tenants/{alpha}/report").text)
    assert "this check has findings that" not in page and "Route " in page


# -- The month as it was approved -------------------------------------------------------------------------------


def _approve(client, db, vault, tenant_id: int):
    """Approve the month on a plan that sends the review and its workbook, and return the emails' files."""
    _smtp_ready(db)
    delivery.add_contact(db, tenant_id, "IT", "it@alpha.com")
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, [tenant_id])
    client.post(f"/reporting/{PERIOD}/{tenant_id}/approve")
    work(client)
    return sends()


def _copy(db) -> dict:
    return json.loads(db.execute("SELECT approved_copy FROM report_reviews").fetchone()[0])


def test_a_month_approved_before_leaves_it_out_and_need_not_be_approved_again(client, db, vault, alpha):
    (sent,) = _approve(client, db, vault, alpha)
    assert _files(sent[2]) and not says(db, alpha, _whole(sent[2]))
    assert _copy(db)["hidden"] == []  # as a month approved before the update has it
    assert not month_end.changed_since_approval(db, alpha, PERIOD)
    client.post("/logout")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    assert not any(opened(client, db, alpha, ("", *PAGES)).values())
    portal.save(db, PICKED, "admin", alpha)
    assert all(opened(client, db, alpha, ("", *PAGES)).values())
    assert not month_end.changed_since_approval(db, alpha, PERIOD)


def test_what_the_reviewer_left_out_is_still_kept_with_the_month(client, db, vault, alpha):
    month_end.leave_out(db, alpha, PERIOD, f"check:{KEY}", "admin")
    portal.save(db, PICKED, "admin", alpha)
    (sent,) = _approve(client, db, vault, alpha)
    assert not says(db, alpha, _whole(sent[2]))
    assert _copy(db)["hidden"] == [f"check:{KEY}"]
    month_end.put_back(db, alpha, PERIOD)
    assert month_end.changed_since_approval(db, alpha, PERIOD)


# -- What's emailed ----------------------------------------------------------------------------------------------


def _files(msg) -> dict[str, str]:
    return {p.get_filename(): words(p.get_filename(), p.get_payload(decode=True)) for p in msg.iter_attachments()}


def _whole(msg) -> str:
    """The email's own words, plain and HTML, and those of every file on it."""
    body = [unescape(msg.get_body((kind,)).get_content()) for kind in ("plain", "html")]
    return "\n".join([msg["Subject"], *body, *_files(msg).values()])


def test_nothing_emailed_to_the_client_says_it(app, db, vault, alpha):
    """The review and its summary, a report design with every block, and views of the open and the fixed findings."""
    _smtp_ready(db)
    blocks = [_block(k) for k in designs.WIDGETS if k not in ("data_table", "text")]
    design = designs.create(db, "Everything", "admin", _doc(*blocks))
    # One of them is an accepted risk to look at again soon, which a quarterly review lists as coming up.
    soon = (datetime.now(UTC) + timedelta(days=5)).strftime("%Y-%m-%dT%H:%M:%SZ")
    findings.accept(db, next(iter(routes(db, alpha).values()))["id"], "admin", "Planned", soon)
    contact = delivery.add_contact(db, alpha, "IT", "it@alpha.com")
    sid = _schedule(db, alpha, [contact], reports=("review", "review-summary", designs.key_of(design)))
    views = [
        delivery.ScheduledView(key, f"{key} {fmt}", "", fmt)
        for key in ("findings", "findings-resolved")
        for fmt in ("pdf", "xlsx")
    ]
    delivery.set_schedule_views(db, sid, views)

    def send() -> tuple:
        schedule = db.execute("SELECT * FROM email_schedules WHERE id = ?", (sid,)).fetchone()
        assert delivery.send_schedule(app, db, vault, schedule, trigger="manual") is None
        return sends()[-1][2]

    msg = send()
    told = {name: says(db, alpha, text) for name, text in _files(msg).items()}
    assert len(told) == 8 and not any(told.values()), told
    assert not says(db, alpha, _whole(msg))

    portal.save(db, PICKED, "admin", alpha)
    msg = send()
    told = {name: says(db, alpha, text) for name, text in _files(msg).items()}
    assert all(told.values()), told


def test_an_alert_that_goes_to_the_client_leaves_it_out(app, db, vault, cfg, alpha):
    _smtp_ready(db)
    ids = [f["id"] for f in routes(db, alpha).values()]
    # An alert never covers what the client's first collection found.
    db.execute(f"UPDATE findings SET first_seen = '2099-01-01T00:00:00Z' WHERE id IN ({','.join('?' * len(ids))})", ids)
    aid = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (?, 'high', '2026-10-01T00:00:00Z')",
        (alpha,),
    ).lastrowid
    team, theirs = delivery.add_contact(db, None, "", "me@msp.com"), delivery.add_contact(db, alpha, "", "it@alpha.com")

    def alerted(*contacts) -> int:
        before = len(sends())
        delivery.set_recipients(db, "alert", aid, list(contacts))
        after_sync(db, Alerting(cfg.base_url, vault, app), store.get_tenant(db, alpha), {"opened": ids})
        return len(sends()) - before

    assert alerted(team) == 1 and says(db, alpha, _whole(sends()[-1][2]))
    # One that failed to reach the team isn't tried again with the client on it.
    failed = db.execute("SELECT * FROM email_deliveries WHERE alert_id = ? ORDER BY id DESC", (aid,)).fetchone()
    assert alerted(theirs) == alerted(team, theirs) == 0
    assert delivery.retry_delivery(app, db, vault, failed, "admin") and len(sends()) == 1
    portal.save(db, PICKED, "admin", alpha)
    assert alerted(team, theirs) == 1


def test_only_the_checks_behind_such_a_report_are_held_back(db, alpha):
    held = portal.checks_held_back(db, alpha)
    assert held == {KEY} and set(portal.CHECKS_BY_NAME.values()) == portal.BY_NAME
    month = month_end.report_context(db, alpha, PERIOD, staff=False)["month_end"]
    assert month["hidden"] == month["held_back"] == {f"check:{KEY}"}
    view = delivery.ScheduledView("findings", "All", "", "csv")
    tenant = store.get_tenant(db, alpha)
    rows = [
        r for s in delivery.view_report(db, tenant, view, datetime.now(UTC), month["hidden"]).sections for r in s.rows
    ]
    others = db.execute(
        "SELECT COUNT(*) FROM findings WHERE tenant_id = ? AND rule_key <> ? AND resolved_at IS NULL", (alpha, KEY)
    ).fetchone()[0]
    assert len(rows) == others


def test_no_other_report_or_evidence_says_it(db, alpha):
    """A plan can send any of them, and an auditor's link opens the evidence. (What the licences cover names every
    report, found something or not.)"""
    now, tenant = datetime.now(UTC), store.get_tenant(db, alpha)
    for key in data_reports.REPORTS:
        report = data_reports.to_send(data_reports.build(db, tenant, key, now, opens=data_reports.everything))
        text = str([(s.title, s.intro, s.rows) for s in report.sections] + report.notes)
        assert TITLE not in text and not re.search("Route [A-Z2-7]{8}", text), key
    for scheme in schemes.SCHEMES:
        assert not says(db, alpha, str(schemes.assess(db, tenant, scheme, now))), scheme
