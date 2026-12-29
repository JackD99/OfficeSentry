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
from officesentry import delivery, findings, mailer, month_end, store
from officesentry.alerts import Alerting, after_sync
from officesentry.checks import RULES
from officesentry.reports import data_reports, designs, monthly_review, schemes
from tests.conftest import approve, login, make_user
from tests.seed import seed_tenant
from tests.test_email import _schedule, _smtp_ready, fake_smtp, sends  # noqa: F401
from tests.test_month_end import _plan, work
from tests.test_new_admin_routes import KEY, routes
from tests.test_report_designs import _block, _doc
from tests.test_routes_to_admin import world  # noqa: F401

TITLE = next(r.problem for r in RULES if r.key == KEY)
PERIOD = month_end.current_period("UTC")
PICKED = portal.Choice(portal.EVERYTHING.pages, frozenset({"mfa", *portal.CHECKS_BY_NAME.values()}))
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


PDFS = ("report.pdf?as=summary", "report.pdf?as=detailed")
PAGES = ("findings", "findings.csv", "findings.xlsx", "report", "report.xlsx", "report.csv", *PDFS)
MORE = ("findings/resolved", "findings/resolved.csv", "changes", "changes.pdf?as=detailed", "changes.xlsx")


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
    del shown[PDFS[0]]  # a Summary only names what matters most
    assert all(shown.values()), shown
    assert client.get(f"/findings/{fid}/sheet").status_code == 200


def test_the_team_sees_it_and_is_told_the_client_does_not(client, db, alpha):
    make_user(db, "admin")
    login(client, "admin")
    assert all(opened(client, db, alpha, ("findings", "findings.csv", "changes")).values())
    review = client.get(f"/reporting/{PERIOD}/{alpha}/evidence").text
    assert "routes to admin rights to review" in review and "see this check in the portal" in review
    page = unescape(client.get(f"/tenants/{alpha}/report").text)
    note = re.search(r"Alpha Ltd doesn't see the findings of \d+ checks[^:]*: ([^<]*)\.\n", page)[1]
    assert TITLE in note.split("; ")
    assert "left out of Alpha Ltd's copy" not in page  # nobody left anything out themselves
    assert "Route " not in page

    client.post(f"/tenants/{alpha}/client-portal/preview")  # as the client would see it
    assert not any(opened(client, db, alpha, ("", "findings", "report")).values())
    client.post("/client-portal/exit")
    portal.save(db, PICKED, "admin", alpha)
    assert "see this check in the portal" not in client.get(f"/reporting/{PERIOD}/{alpha}/evidence").text
    page = unescape(client.get(f"/tenants/{alpha}/report").text)
    note = re.search(r"Alpha Ltd doesn't see the findings of [^<]*", page)
    assert TITLE not in (note[0] if note else "") and "Route " in page


# -- The month as it was approved -------------------------------------------------------------------------------


def _approve(client, db, vault, tenant_id: int):
    """Approve the month on a plan that sends the review and its workbook, and return the emails' files."""
    _smtp_ready(db)
    delivery.add_contact(db, tenant_id, "IT", "it@alpha.com")
    make_user(db, "admin")
    login(client, "admin")
    _plan(client, [tenant_id])
    review = monthly_review.build(db, store.get_tenant(db, tenant_id), period=PERIOD)
    for problem in month_end.undecided(db, tenant_id, PERIOD, review.results):
        month_end.decide(db, tenant_id, PERIOD, problem, "admin", include=False, reason="Fixing it on Tuesday")
    approve(client, f"/reporting/{PERIOD}/{tenant_id}/approve")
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
    assert all(opened(client, db, alpha, ("", *(p for p in PAGES if p != PDFS[0]))).values())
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
    told = {name: said for name, said in told.items() if "review-summary" not in name}
    assert len(told) == 7 and all(told.values()), told


@pytest.fixture
def alert(app, db, vault, cfg, alpha):
    """The client's alert, which goes to one of its own people and one of the team, and an ordinary finding beside the
    routes. Called with the contacts, it sends what a collection would, and returns the emails."""
    _smtp_ready(db)
    ordinary = db.execute(
        "SELECT id FROM findings WHERE tenant_id = ? AND rule_key <> ? AND severity = 'high' AND resolved_at IS NULL",
        (alpha, KEY),
    ).fetchone()["id"]
    news = [f["id"] for f in routes(db, alpha).values()]
    # An alert never covers what the client's first collection found.
    for i in (ordinary, *news):
        db.execute("UPDATE findings SET first_seen = '2099-01-01T00:00:00Z' WHERE id = ?", (i,))
    aid = db.execute(
        "INSERT INTO email_alerts (tenant_id, min_severity, created_at) VALUES (?, 'high', '2026-10-01T00:00:00Z')",
        (alpha,),
    ).lastrowid
    contacts = {"team": (None, "me@msp.com"), "client": (alpha, "it@alpha.com")}

    def send(*to, routes_only: bool = False, once_key: str = "") -> dict:
        ids = [delivery.add_contact(db, contacts[t][0], "", contacts[t][1]) for t in to]
        delivery.set_recipients(db, "alert", aid, ids)
        before, found = len(sends()), news if routes_only else [ordinary, *news]
        alerting, tenant = Alerting(cfg.base_url, vault, app), store.get_tenant(db, alpha)
        after_sync(db, alerting, tenant, {"opened": found}, once_key=once_key)
        return {", ".join(s[3]): _whole(s[2]) for s in sends()[before:]}

    send.id = aid
    return send


TOLD = "Not sent to Alpha Ltd's own contacts: "


def test_the_team_gets_an_alert_of_its_own_when_something_is_kept_from_the_client(db, alpha, alert):
    sent = alert("client", "team")
    assert set(sent) == {"it@alpha.com", "me@msp.com"}
    assert not says(db, alpha, sent["it@alpha.com"]) and "1 new critical or high finding" in sent["it@alpha.com"]
    assert says(db, alpha, sent["me@msp.com"]) and "3 new critical or high findings" in sent["me@msp.com"]
    assert sent["me@msp.com"].count(TOLD) == 2 and TOLD not in sent["it@alpha.com"]
    rows = db.execute("SELECT recipients, status FROM email_deliveries ORDER BY id").fetchall()
    assert [tuple(r) for r in rows] == [("it@alpha.com", "sent"), ("me@msp.com", "sent")]

    assert set(alert("client", "team", routes_only=True)) == {"me@msp.com"}
    assert alert("client", routes_only=True) == {}
    (alone,) = alert("team").values()
    assert says(db, alpha, alone) and TOLD not in alone
    portal.save(db, PICKED, "admin", alpha)
    assert list(alert("client", "team")) == ["it@alpha.com, me@msp.com"]  # one email again, the team as a hidden copy


def test_somebody_on_the_alert_as_client_and_as_team_gets_the_clients_email(app, db, vault, cfg, alpha, alert):
    both = [(alpha, "it@alpha.com"), (None, "IT@alpha.com"), (None, "me@msp.com")]
    fake = mailer.smtplib.SMTP
    fake.fail_with = OSError("connection refused")
    alert("client", "team")
    fake.fail_with = None
    rows = db.execute("SELECT * FROM email_deliveries ORDER BY id").fetchall()
    delivery.set_recipients(db, "alert", alert.id, [delivery.add_contact(db, t, "", e) for t, e in both])
    assert delivery.tick(app, db, vault, cfg, datetime.now(UTC) + timedelta(hours=1)) == 2
    for row in rows:
        assert delivery.retry_delivery(app, db, vault, row, "admin") is None
    got = [(s[3], says(db, alpha, _whole(s[2]))) for s in sends()]
    assert got == [(["it@alpha.com"], False), (["me@msp.com"], True)] * 2


def test_a_retry_whose_other_email_is_gone_stops_waiting(app, db, vault, cfg, alpha, alert):
    fake = mailer.smtplib.SMTP
    portal.save(db, PICKED, "admin", alpha)
    fake.fail_with = OSError("connection refused")
    alert("client", "team")  # one email, which failed
    fake.fail_with = None
    portal.save(db, portal.EVERYTHING, "admin", alpha)
    failed = db.execute("SELECT id FROM email_deliveries").fetchone()["id"]
    # The worker sent the client's and stopped. Then the team was taken off the alert.
    db.execute(
        "INSERT INTO once (key, state, at) VALUES (?, 'done', '2099-01-01T00:00:00Z')", (f"alert-again:{failed}",)
    )
    delivery.set_recipients(db, "alert", alert.id, [delivery.add_contact(db, alpha, "", "it@alpha.com")])
    delivery.tick(app, db, vault, cfg, datetime.now(UTC) + timedelta(hours=1))
    assert not sends() and not db.execute("SELECT 1 FROM email_deliveries WHERE retry_at IS NOT NULL").fetchone()


def test_each_of_the_two_alerts_is_tried_again_by_itself(app, db, vault, cfg, alpha, alert):
    fake = mailer.smtplib.SMTP
    fake.fail_with = OSError("connection refused")
    assert alert("client", "team") == {}
    rows = db.execute("SELECT * FROM email_deliveries ORDER BY id").fetchall()
    assert [r["status"] for r in rows] == ["failed"] * 2 and all(r["retry_at"] for r in rows)
    fake.fail_with = None
    due = datetime.now(UTC) + timedelta(hours=1)
    assert delivery.tick(app, db, vault, cfg, due) == 2 and delivery.tick(app, db, vault, cfg, due) == 0
    sent = {", ".join(s[3]): _whole(s[2]) for s in sends()}
    assert len(sends()) == 2 and not says(db, alpha, sent["it@alpha.com"]) and TOLD in sent["me@msp.com"]
    # By hand, also once the client has been given the report: each still goes to the people it was for.
    portal.save(db, PICKED, "admin", alpha)
    for row, to in zip(rows, (["it@alpha.com"], ["me@msp.com"]), strict=True):
        assert delivery.retry_delivery(app, db, vault, row, "admin") is None and sends()[-1][3] == to
    assert not says(db, alpha, _whole(sends()[-2][2]))


def test_an_alert_to_the_team_tried_again_with_the_client_on_it_still_goes_to_the_team_alone(
    app, db, vault, alpha, alert
):
    alert("team", routes_only=True)
    row = db.execute("SELECT * FROM email_deliveries").fetchone()
    contacts = [delivery.add_contact(db, None, "", "me@msp.com"), delivery.add_contact(db, alpha, "", "it@alpha.com")]
    delivery.set_recipients(db, "alert", alert.id, contacts)
    assert delivery.retry_delivery(app, db, vault, row, "admin") is None
    assert [s[3] for s in sends()] == [["me@msp.com"]] * 2


def test_a_worker_that_stops_between_the_two_sends_only_the_other(db, alpha, alert):
    assert len(alert("client", "team", once_key="run:1")) == 2
    assert alert("client", "team", once_key="run:1") == {}
    db.execute("DELETE FROM once WHERE key LIKE '%:team'")
    assert set(alert("client", "team", once_key="run:1")) == {"me@msp.com"}


def test_the_alerts_preview_shows_both_emails(client, db, alpha, alert):
    make_user(db, "admin")
    login(client, "admin")
    alert("client", "team")
    url = f"/alerts/{alert.id}/preview"

    def shown(path: str) -> str:
        answer = client.get(path)
        assert answer.status_code == 200, path
        return unescape(answer.text)

    page = shown(url)
    assert "Alpha Ltd isn't told about new findings of" in page and "in an email of its own" in page
    assert f'href="{url}?to=client" aria-current="page"' in page and f'href="{url}?to=team"' in page
    assert "it@alpha.com" in page and "me@msp.com" not in page
    page = shown(f"{url}?to=team")
    assert "me@msp.com" in page and f'src="{url}/body?to=team"' in page
    assert not says(db, alpha, shown(f"{url}/body")) and not says(db, alpha, shown(f"{url}/body?to=client"))
    body = shown(f"{url}/body?to=team")
    assert "Route " in body and TOLD in body

    alert("client")
    page = shown(url)
    assert "Nobody on your team gets this alert either" in page and "?to=team" not in page
    db.execute("UPDATE findings SET resolved_at = first_seen WHERE rule_key <> ?", (KEY,))
    page = shown(url)
    assert "nothing to build an example from" in page and "good news" not in page and "isn't told about" in page
    alert("team")
    page = shown(url)
    assert "isn't told about" not in page and "?to=team" not in page
    portal.save(db, PICKED, "admin", alpha)
    alert("client", "team")
    assert "isn't told about" not in shown(url) and "Route " in shown(f"{url}/body")


def test_only_the_checks_behind_such_a_report_are_held_back(db, alpha):
    held = portal.checks_held_back(db, alpha)
    assert held == set(portal.CHECKS_BY_NAME) and set(portal.CHECKS_BY_NAME.values()) > portal.BY_NAME
    portal.save(db, portal.EVERYTHING, "admin", alpha)  # every report, but for the ones somebody has to tick
    assert portal.checks_held_back(db, alpha) == {KEY}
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
