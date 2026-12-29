"""Audit log alerts: what the audit log add-on reads that needs a look (forwarding, mass deletes, mailboxes opened
by an admin, auditing turned off, mailbox exports, malware, Anyone links), posted once each; and changes and audit
log alerts emailed to the team contacts.

Microsoft's feed and the webhook are simulated with ``responses``, the mail server with the email tests' fake.
"""

from __future__ import annotations

import json
import socket
from datetime import UTC, datetime, timedelta
from html import unescape

import pytest
import responses

from officesentry import activity_alerts, alert_email, alerts, audit_alerts, autotask, delivery, lifecycle, store
from officesentry.auditlog import ledger, watch
from tests.auditdata import SITE, _ex, _params, _sp, addon_on, collect, iso, sample
from tests.conftest import login, make_user
from tests.test_email import SENT, _smtp_ready, fake_smtp, sends  # noqa: F401 - fake_smtp is used by name

HOOK = "https://hooks.example.com/workflows/abc/triggers/manual/run?api-version=1&sig=TOPSECRETSIG"


@pytest.fixture(autouse=True)
def public_dns(monkeypatch):
    monkeypatch.delenv(alerts.ALLOW_PRIVATE_ENV, raising=False)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda host, port, *a, **k: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("52.1.2.3", port))],
    )


@pytest.fixture
def now():
    return datetime.now(UTC).replace(microsecond=0)


@pytest.fixture
def alerting(app, cfg, vault):
    return alerts.Alerting(cfg.base_url, vault, app)


def webhook(db, vault, **settings):
    alerts.save_settings(
        db, {"alerts.enabled": "1", "alerts.format": "generic", "alerts.url_enc": vault.encrypt(HOOK), **settings}
    )


def latest_run(db, tenant_id):
    return db.execute(
        "SELECT id FROM runs WHERE tenant_id = ? AND collector = 'audit_activity' ORDER BY id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()["id"]


def posted(db, alerting, tenant_id):
    """Run the alert step for the client's latest collection, as the worker does; the payload posted, or None."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as mock:
        mock.add(responses.POST, HOOK, status=200)
        audit_alerts.after_run(db, alerting, latest_run(db, tenant_id), "succeeded")
        calls = [c for c in mock.calls if c.request.url == HOOK]
    assert len(calls) <= 1
    return json.loads(calls[0].request.body) if calls else None


def kinds(payload) -> list[str]:
    return sorted(e["type"] for e in payload["events"]) if payload else []


# -- What alerts, once each ------------------------------------------------------------------------------------


def test_forwarding_and_an_admin_in_a_mailbox_alert_once(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    webhook(db, vault)
    assert collect(db, alpha, sample(now), now)[0] == "succeeded"
    payload = posted(db, alerting, alpha)
    assert payload["event"] == "audit.activity" and payload["tenant"]["name"] == "Alpha Ltd"
    # The rule that forwards, forwarding set on a mailbox, the admin in the CEO's mailbox; the Anyone link only
    # when chosen.
    assert kinds(payload) == ["forwarding", "forwarding", "mailbox_opened"]
    texts = {e["text"] for e in payload["events"]}
    assert "Inbox rule created on jo@contoso.com: Move it" in texts
    assert "Mail forwarding changed on sam@contoso.com" in texts
    assert "ceo@contoso.com's mailbox opened by admin@contoso.com" in texts
    assert payload["url"].endswith(f"/tenants/{alpha}/data/files-and-mailboxes")
    # Read again the next night, the same records are stored once and alert nothing more.
    assert collect(db, alpha, sample(now), now + timedelta(hours=1))[0] == "succeeded"
    assert posted(db, alerting, alpha) is None


def test_only_the_kinds_chosen_alert(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    webhook(db, vault, **{"alerts.audit": "anyone_link,mailbox_opened"})
    collect(db, alpha, sample(now), now)
    assert kinds(posted(db, alerting, alpha)) == ["anyone_link", "mailbox_opened"]
    alerts.save_settings(db, {"alerts.audit": ""})
    run_id = latest_run(db, alpha)
    assert audit_alerts.after_run(db, alerting, run_id, "succeeded") is None


def test_nothing_alerts_while_the_addon_is_off_or_the_client_is_paused(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    webhook(db, vault)
    collect(db, alpha, sample(now), now)
    run_id = latest_run(db, alpha)
    lifecycle.pause(db, store.get_tenant(db, alpha), "admin")
    assert audit_alerts.after_run(db, alerting, run_id, "succeeded") is None
    lifecycle.resume(db, store.get_tenant(db, alpha), "admin", "UTC")
    db.execute("UPDATE settings SET value = '0' WHERE key = 'audit_addon'")
    assert audit_alerts.after_run(db, alerting, run_id, "succeeded") is None
    db.execute("UPDATE settings SET value = '1' WHERE key = 'audit_addon'")
    assert audit_alerts.after_run(db, alerting, run_id, "failed") is None


def test_records_read_more_than_a_week_late_dont_alert(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(days=9)))
    webhook(db, vault)
    old = (now - timedelta(days=8)).replace(tzinfo=None)
    batches = {"Audit.Exchange": [(now.replace(tzinfo=None) - timedelta(hours=2), [_export(1, old)])]}
    assert collect(db, alpha, batches, now)[0] == "succeeded"
    assert posted(db, alerting, alpha) is None


def _export(n, at, who="admin@contoso.com"):
    return _ex(
        100 + n,
        at,
        "New-MailboxExportRequest",
        who,
        ObjectId="ceo@contoso.com",
        Parameters=_params(Mailbox="ceo@contoso.com", FilePath="\\\\server\\share\\ceo.pst"),
    )


def test_auditing_turned_off_an_export_and_malware_alert_as_high(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    webhook(db, vault)
    at = (now - timedelta(hours=1)).replace(tzinfo=None)
    exchange = [
        _ex(
            1,
            at,
            "Set-AdminAuditLogConfig",
            "admin@contoso.com",
            Parameters=_params(UnifiedAuditLogIngestionEnabled="False"),
        ),
        _ex(
            2,
            at,
            "Set-MailboxAuditBypassAssociation",
            "admin@contoso.com",
            ObjectId="svc@contoso.com",
            Parameters=_params(Identity="svc@contoso.com", AuditBypassEnabled="True"),
        ),
        _export(3, at),
    ]
    sharepoint = [_sp(1, at, "FileMalwareDetected", "jo@contoso.com")]
    batches = {
        "Audit.Exchange": [(at + timedelta(minutes=20), exchange)],
        "Audit.SharePoint": [(at + timedelta(minutes=20), sharepoint)],
    }
    assert collect(db, alpha, batches, now)[0] == "succeeded"
    payload = posted(db, alerting, alpha)
    assert kinds(payload) == ["audit_off", "audit_off", "mailbox_export", "malware"]
    assert {e["severity"] for e in payload["events"]} == {"high"}
    texts = {e["text"] for e in payload["events"]}
    assert "The audit log was turned off" in texts
    assert "A mailbox or account was excluded from auditing: svc@contoso.com" in texts
    assert "Mailbox export requested on ceo@contoso.com" in texts
    assert payload["title"] == "Alpha Ltd: 4 things to check in mail and files"


def _deletes(start, first, count, who="jo@contoso.com"):
    return [
        _sp(
            first + i,
            start + timedelta(seconds=i),
            "FileRecycled",
            who,
            ObjectId=f"{SITE}/Shared Documents/File {first + i}.pdf",
            SourceFileName=f"File {first + i}.pdf",
        )
        for i in range(count)
    ]


def test_a_mass_delete_alerts_once_when_late_records_take_the_hour_past_100(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=6)))
    webhook(db, vault)
    hour = (now - timedelta(hours=3)).replace(minute=0, second=0, tzinfo=None)
    first = {"Audit.SharePoint": [(hour + timedelta(minutes=50), _deletes(hour, 0, 60))]}
    assert collect(db, alpha, first, now)[0] == "succeeded"
    assert posted(db, alerting, alpha) is None  # 60 in the hour so far
    # Microsoft makes more of the same hour's records available later.
    made = now.replace(tzinfo=None)
    later = {"Audit.SharePoint": [(made + timedelta(minutes=10), _deletes(hour + timedelta(minutes=5), 60, 50))]}
    assert collect(db, alpha, later, now + timedelta(minutes=30))[0] == "succeeded"
    payload = posted(db, alerting, alpha)
    (event,) = payload["events"]
    assert (event["type"], event["severity"], event["text"]) == (
        "mass_delete",
        "high",
        "jo@contoso.com deleted 110 files within an hour",
    )
    # More of the same hour read later is the same mass delete.
    more = {"Audit.SharePoint": [(made + timedelta(minutes=40), _deletes(hour + timedelta(minutes=10), 110, 20))]}
    assert collect(db, alpha, more, now + timedelta(hours=1))[0] == "succeeded"
    assert posted(db, alerting, alpha) is None


def test_an_admin_in_the_same_mailbox_alerts_again_only_after_a_day_away(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(days=3)))
    webhook(db, vault)

    def opened(n, at):
        return _ex(
            200 + n,
            at,
            "MailItemsAccessed",
            "admin@contoso.com",
            LogonType=1,
            MailboxOwnerUPN="ceo@contoso.com",
            Folders=[{"Path": "\\Inbox"}],
        )

    def read(records, created, at):
        batch = {"Audit.Exchange": [(created.replace(tzinfo=None), records)]}
        assert collect(db, alpha, batch, at)[0] == "succeeded"
        return posted(db, alerting, alpha)

    two_days = now - timedelta(days=2)
    first = read(
        [opened(1, two_days.replace(tzinfo=None)), opened(2, two_days.replace(tzinfo=None))],
        two_days,
        two_days + timedelta(hours=1),
    )
    assert [e["detail"] for e in first["events"]] == ["2 records, as an admin"]
    # Back in it 6 hours later: the same visit.
    again = two_days + timedelta(hours=6)
    assert read([opened(3, again.replace(tzinfo=None))], again, again + timedelta(hours=1)) is None
    # The next day, after more than a day away: posted again.
    later = now - timedelta(hours=2)
    assert kinds(read([opened(4, later.replace(tzinfo=None))], later, now)) == ["mailbox_opened"]


def test_what_a_run_found_waits_until_its_sent(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    webhook(db, vault)
    collect(db, alpha, sample(now), now)
    assert {r["kind"] for r in ledger.waiting(db, alpha)} == {"forwarding", "mailbox_opened", "anyone_link"}
    posted(db, alerting, alpha)
    left = db.execute("SELECT kind, state FROM audit_alerts").fetchall()
    # What was sent is remembered, so it's never sent twice; what nobody asked to hear about isn't kept.
    assert {tuple(r) for r in left} == {("forwarding", "sent"), ("mailbox_opened", "sent")}


def test_every_kind_has_a_label_and_reason():
    assert set(watch.LABELS) == set(watch.KINDS) == {kind for kind, _ in watch.REASONS.values()} | {"mass_delete"}
    assert alerts.AUDIT_ALERTS is watch.KINDS
    assert alerts.audit_kinds(alerts.DEFAULTS) == set(watch.KINDS) - {"anyone_link"}
    assert autotask.kind("audit.activity") == "audit.activity"  # Autotask can make tickets of them too


# -- By email, to the team contacts ----------------------------------------------------------------------------


def _team_email(db):
    _smtp_ready(db)
    delivery.add_contact(db, None, "Ops", "ops@msp.example")
    alerts.save_settings(db, {"alerts.email": "1"})


def test_audit_alerts_reach_the_team_by_email_without_a_webhook(db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    _team_email(db)
    collect(db, alpha, sample(now), now)
    assert audit_alerts.after_run(db, alerting, latest_run(db, alpha), "succeeded") is True
    (sent,) = sends()
    msg = sent[2]
    assert sent[3] == ["ops@msp.example"]
    assert msg["Subject"] == "Alert: Alpha Ltd: 3 things to check in mail and files"
    body = unescape(msg.get_body(("html",)).get_content())
    body = body.replace("\u200a", "")  # a name can't turn into a link (mail_text.py)
    assert "Mail forwarding changed on sam@contoso.com" in body and "Open Files and mailbox access" in body
    row = db.execute("SELECT * FROM email_deliveries ORDER BY id DESC LIMIT 1").fetchone()
    assert (row["kind"], row["tenant_id"], row["status"]) == ("alert", alpha, "sent")


def test_changes_go_by_email_but_findings_and_failures_dont_take_this_way(db, vault, alerting, two_tenants):
    alpha, _ = two_tenants
    _team_email(db)
    tenant = store.get_tenant(db, alpha)
    change = activity_alerts._alert("admin_role", "high", "eve@x.com made Global Administrator", {"_id": "e1"})
    assert alerts.deliver(db, alerting, activity_alerts.message(alerting.base_url, tenant, [change])) is True
    assert len(sends()) == 1
    finding = alerts.Item("high", "Every admin has MFA", "bob@x.com", "No MFA", key="finding:1")
    findings = alerts.findings_message(alerts.tenant_link(alerting.base_url, tenant), tenant, [finding])
    assert alerts.deliver(db, alerting, findings) is None  # this way takes only changes; no webhook is set up
    assert len(sends()) == 1


def test_a_client_never_sees_the_teams_alert_emails(app, db, vault, alerting, two_tenants, now):
    alpha, _ = two_tenants
    addon_on(db, vault, [alpha], started_at=iso(now - timedelta(hours=3)))
    _team_email(db)
    collect(db, alpha, sample(now), now)
    audit_alerts.after_run(db, alerting, latest_run(db, alpha), "succeeded")
    make_user(db, "client1", role="client", tenants=[alpha])
    c = app.test_client()
    login(c, "client1")
    page = unescape(c.get(f"/tenants/{alpha}/schedules").get_data(as_text=True))
    assert "ops@msp.example" not in page and "things to check" not in page


def test_email_waits_for_a_team_contact_and_email_set_up(db, vault, alerting, two_tenants):
    alerts.save_settings(db, {"alerts.email": "1"})
    s = alerts.settings(db)
    assert not alert_email.ready(db, s)
    delivery.add_contact(db, None, "Ops", "ops@msp.example")
    assert not alert_email.ready(db, s)  # no mail server yet
    _smtp_ready(db)
    assert alert_email.ready(db, s)
    assert not alert_email.ready(db, {**s, "alerts.email": "0"})


# -- Settings ----------------------------------------------------------------------------------------------------


def test_the_settings_page_offers_the_addons_alerts_only_while_its_on(client, db, vault):
    make_user(db, "admin")
    login(client, "admin")
    page = client.get("/admin/alerts").get_data(as_text=True)
    assert "Files and mailboxes" not in page and "Email changes in a client's tenant to the team contacts too" in page
    assert (
        "Email changes in a client's tenant, and alerts about files and mailboxes, to the team contacts too" not in page
    )
    addon_on(db, vault)
    page = unescape(client.get("/admin/alerts").get_data(as_text=True))
    assert "Files and mailboxes" in page and "Someone deletes 100 or more files within an hour" in page
    assert "Email changes in a client's tenant, and alerts about files and mailboxes, to the team contacts too" in page
    assert '<option value="day" selected>' in page and "usually hear within about two hours" in page
    form = {"format": "generic", "min_severity": "high", "audit": ["mass_delete"], "email": "1"}
    assert client.post("/admin/alerts", data={**form, "audit_when": "never"}).status_code == 400
    form["audit_when"] = "night"
    assert client.post("/admin/alerts", data=form).status_code == 302
    s = alerts.settings(db)
    assert (s["alerts.audit"], s["alerts.audit_when"], s["alerts.email"]) == ("mass_delete", "night", "1")
    # Switched off, the page doesn't offer them, and saving keeps the choice for when it's on again.
    db.execute("UPDATE settings SET value = '0' WHERE key = 'audit_addon'")
    client.post("/admin/alerts", data={"format": "generic", "min_severity": "high"})
    s = alerts.settings(db)
    assert (s["alerts.audit"], s["alerts.audit_when"]) == ("mass_delete", "night")
    detail = db.execute(
        "SELECT detail FROM audit_log WHERE action = 'alert_settings_updated' ORDER BY id DESC"
    ).fetchone()
    assert "audit_when=night" in detail[0]  # checking less often is on the record
    assert "audit=mass_delete" in detail[0] and "email=0" in detail[0]


def test_a_sample_change_can_be_emailed_to_the_team(client, db):
    make_user(db, "admin")
    login(client, "admin")
    _team_email(db)
    page = unescape(
        client.post("/admin/alerts/test", data={"sample": "email"}, follow_redirects=True).get_data(as_text=True)
    )
    assert "Sample change emailed to the team contacts." in page
    (sent,) = sends()
    assert "Contoso (example)" in sent[2]["Subject"]
    assert SENT and fake_smtp is not None
