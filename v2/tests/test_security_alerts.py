"""Microsoft Defender alerts and incidents (2.4): the collector, the Security alerts report, its check, and the
waiting, refused and national cloud states."""

import json
import re
from datetime import UTC, datetime

import pytest
import responses

from officesentry import store
from officesentry.collectors import security_alerts
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.rules import evaluate
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import intunedata as idata
from tests import securitydata as sec
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant

ALERTS = "SecurityAlert.Read.All"
INCIDENTS = "SecurityIncident.Read.All"


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "security-alerts", datetime.now(UTC))


def _table(report, title) -> dict[str, dict]:
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): dict(zip(section.columns, row, strict=True)) for row in section.rows}


def _flags(report, title) -> dict[str, str | None]:
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): flag for row, flag in zip(section.rows, section.flags, strict=True)}


def _check(db, tenant_id):
    return {r.key: r for r in evaluate(TenantSnapshot(db, store.get_tenant(db, tenant_id)))}["defender_alerts"]


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'security_alerts' ORDER BY id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()


def test_collector_keeps_whats_open_and_recently_resolved(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    run = _run(db, alpha)
    assert run["status"] == "succeeded"
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    alerts = {r["_id"]: r for r in snap.objects("security_alerts", "security_alert")}
    assert sorted(alerts) == ["a1", "a2", "a3", "a4", "a5"]  # not a6, resolved two months ago
    assert alerts["a1"]["users"] == ["ann@x.com"]  # the account and its mailbox, once
    assert alerts["a2"]["devices"] == ["LAPTOP-BOB"] and alerts["a2"]["users"] == ["LAPTOP-BOB\\bob"]
    incidents = {r["_id"]: r for r in snap.objects("security_alerts", "security_incident")}
    assert sorted(incidents) == ["101", "102", "103"]  # not the old one or the one merged into another
    assert (snap.metric("defender.alerts_open"), snap.metric("defender.alerts_open_high")) == (4, 1)
    assert snap.metric("defender.incidents_open") == 2
    # Only accounts and devices are kept from the evidence: never a mail's subject, a command line or
    # Microsoft's description.
    stored = json.dumps(store.run_objects(db, run["id"], "security_alert"))
    for text in (sec.COMMAND_LINE, "Your invoice is overdue", "Microsoft's description", "Microsoft's advice"):
        assert text not in stored
    endpoints = [r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))]
    assert sorted(set(endpoints)) == ["v1.0 /security/alerts_v2", "v1.0 /security/incidents"]


def test_an_address_is_named_once_whatever_its_case():
    evidence = [
        {"@odata.type": "#microsoft.graph.security.userEvidence", "userAccount": {"userPrincipalName": "Ann@X.com"}},
        {"@odata.type": "#microsoft.graph.security.mailboxEvidence", "primaryAddress": "ann@x.com"},
        {
            "@odata.type": "#microsoft.graph.security.userEvidence",
            "userAccount": {"accountName": "Bob", "domainName": "PC"},
        },
        {"@odata.type": "#microsoft.graph.security.deviceEvidence", "deviceDnsName": "pc.x.local"},
    ]
    assert security_alerts.named(evidence) == (["ann@x.com", "PC\\Bob"], ["pc.x.local"])


def test_report_lists_incidents_and_alerts_by_severity(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert [s.title for s in report.sections] == ["Open incidents", "Open alerts", "Recently resolved"]
    incidents = _table(report, "Open incidents")
    assert list(incidents) == ["Phishing involving one user", "Execution incident on one endpoint"]
    assert incidents["Phishing involving one user"]["Alerts"] == 1
    assert str(incidents["Phishing involving one user"]["Link"]).startswith("Open in Defender")
    alerts = _table(report, "Open alerts")
    assert list(alerts) == [
        "Email messages containing malicious URL removed after delivery",
        "Suspicious PowerShell command line",
        "Unfamiliar sign-in properties",
        "eDiscovery search started or exported",
    ]
    phish = alerts["Email messages containing malicious URL removed after delivery"]
    assert (phish["Severity"], phish["Status"], phish["Picked up"]) == ("High", "New", "No")
    assert phish["Source"] == "Defender for Office 365" and phish["Category"] == "Initial access"
    powershell = alerts["Suspicious PowerShell command line"]
    assert (powershell["Picked up"], powershell["Assigned to"]) == ("Yes", "helpdesk@msp.example")
    assert list(_flags(report, "Open alerts").values()) == ["high", "medium", "low", None]
    resolved = _table(report, "Recently resolved")
    assert resolved["User clicked a malicious link"]["Outcome"] == "Real threat (phishing)"

    tiles = {t.label: t for t in report.tiles}
    assert [tiles[k].value for k in ("Open alerts", "High severity", "Not picked up", "Open security incidents")] == [
        4,
        1,
        3,
        2,
    ]
    assert tiles["Open alerts"].tone == "bad" and tiles["Not picked up"].rows.where == {"Picked up": "No"}

    make_user(db, "admin")
    login(client, "admin")
    for ext in ("", ".csv", ".xlsx"):
        assert client.get(f"/tenants/{alpha}/data/security-alerts{ext}").status_code == 200


def test_check_raises_open_high_and_medium_alerts(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    result = _check(db, alpha)
    assert result.status == "fail"
    assert result.summary == "2 high or medium severity alerts open in Defender, 1 not picked up"
    assert [(f.severity, f.subject) for f in result.findings] == [
        ("high", "Email messages containing malicious URL removed after delivery"),
        ("medium", "Suspicious PowerShell command line"),
    ]
    assert result.findings[0].detail.startswith("Defender for Office 365, nobody has picked it up, since ")
    assert result.findings[0].detail.endswith("; names ann@x.com")
    assert re.search(r", since \d{1,2} [A-Z][a-z]{2} 20\d\d;", result.findings[0].detail)  # a day, not ISO
    assert result.findings[1].detail.startswith("Defender for Endpoint, in progress with helpdesk@msp.example")

    seed_tenant(db, bravo, security_kw={"alerts": [a for a in sec.ALERTS if a["severity"] in ("low", "informational")]})
    result = _check(db, bravo)
    assert result.status == "pass" and result.summary == "No high or medium severity alerts are open"


def test_waits_for_approval(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, our_app={"missing": (ALERTS, INCIDENTS)})
    run = _run(db, alpha)
    assert run["status"] == "succeeded"
    endpoints = [r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))]
    assert not [e for e in endpoints if "/security/" in e]
    report = _report(db, alpha)
    assert ALERTS in report.notice and "added in Office Sentry 2.4" in report.notice
    assert not report.tiles and report.sections[1].empty.endswith("once the client approves the new permission.")
    assert _check(db, alpha).status == "unavailable"


def test_a_refusal_after_approval_means_defender_has_nothing_for_the_tenant(db, two_tenants):
    """Granted, but refused: no service that reports to Defender is set up. Not a failure, and not waiting."""
    alpha, bravo = two_tenants
    refused = {"status": {sec.ALERTS_URL: (403, idata.DENIED), sec.INCIDENTS_URL: (403, idata.DENIED)}}
    seed_tenant(db, alpha, security_kw=refused)
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable.startswith("Microsoft Defender has no alerts to give for this tenant")
    assert _check(db, alpha).summary == "Microsoft Defender has no alerts for this tenant"

    # Refused before the connection check has seen it granted: waiting for approval.
    seed_tenant(db, bravo, security_kw=refused, our_app={"missing": (INCIDENTS,)})
    status = TenantSnapshot(db, store.get_tenant(db, bravo)).objects("security_alerts", "security_alert_status")[0]
    assert status["parts"] == {"alerts": "unavailable", "incidents": "waiting"}


def test_not_offered_in_21vianet(db, two_tenants):
    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET cloud = 'china' WHERE id = ?", (alpha,))
    report = _report(db, alpha)
    assert "21Vianet" in report.unavailable
    assert "21Vianet" in _check(db, alpha).summary


def test_data_loss_and_insider_risk_stand_apart(db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    # None so far: Microsoft doesn't say whether the client has them set up, so no figure says 0.
    assert not {"Data loss prevention", "Insider risk management"} & {t.label for t in report.tiles}
    more = [
        *sec.ALERTS,
        sec._alert("dlp1", "Card numbers sent outside", "low", "new", "dataLossPrevention", days_ago(1)),
        sec._alert("dlp2", "Card numbers shared", "low", "resolved", "dataLossPrevention", days_ago(3)),
        sec._alert("ir1", "Unusual downloads", "medium", "new", "microsoftInsiderRiskManagement", days_ago(1)),
    ]
    seed_tenant(db, beta, security_kw={"alerts": more})
    report = _report(db, beta)
    tiles = {t.label: t for t in report.tiles}
    assert tiles["Data loss prevention"].value == 1 and tiles["Insider risk management"].value == 1
    # Both are still open alerts: the total counts them, and each figure opens its own rows.
    alerts = next(s for s in report.sections if s.title == "Open alerts")
    assert tiles["Open alerts"].value == len(alerts.rows)
    source = alerts.columns.index("Source")
    for label in ("Data loss prevention", "Insider risk management"):
        assert tiles[label].rows.where == {"Source": label}
        assert sum(r[source] == label for r in alerts.rows) == tiles[label].value


INSIDER, WAITS, UNSAID = "microsoftInsiderRiskManagement", "awaitingAction", "unknownFutureValue"


def _microsoft(url, items, field, newer, listens):
    """Answers a page at a time, with "unknownFutureValue" for a newer value unless the request asks for them all."""

    def reply(request):
        told = listens and request.headers.get("Prefer") == "include-unknown-enum-members"
        seen = [i if told or i[field] != newer else {**i, field: UNSAID} for i in items]
        if "$skiptoken" in request.url:
            return 200, {}, json.dumps({"value": seen[1:]})
        return 200, {}, json.dumps({"value": seen[:1], "@odata.nextLink": f"{url}?$skiptoken=2"})

    return reply


@pytest.mark.parametrize("listens", [True, False])
def test_an_alert_about_staff_never_counts_them_with_people_who_were_attacked(db, two_tenants, listens):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    about = {"evidence": [sec._user("leaver@x.com")]}
    alerts = [
        sec._alert(
            "a1", "Phish", "low", "new", "microsoftDefenderForOffice365", days_ago(1), evidence=[sec._user("ann@x.com")]
        ),
        sec._alert("ir1", "Unusual downloads", "medium", "new", INSIDER, days_ago(1), **about),
    ]
    incidents = [
        sec._incident("101", "Phish", "low", "active", days_ago(1)),
        sec._incident("102", "Your answer is needed", "high", WAITS, days_ago(1)),
    ]
    with responses.RequestsMock() as rsps:
        for url, items, field, newer in (
            (sec.ALERTS_URL, alerts, "serviceSource", INSIDER),
            (sec.INCIDENTS_URL, incidents, "status", WAITS),
        ):
            rsps.add_callback("GET", url, _microsoft(url, items, field, newer, listens))
        store.enqueue_run(db, alpha, "security_alerts")
        graph = GraphClient(lambda: "t", sleep=lambda s: None)
        assert execute_run(db, store.claim_next_run(db), lambda t, c: graph) == "succeeded"
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    kept = {r["_id"]: r for r in snap.objects("security_alerts", "security_alert")}
    assert kept["ir1"]["source"] == (INSIDER if listens else UNSAID)
    people = data_reports.build(db, store.get_tenant(db, alpha), "alert-people", datetime.now(UTC))
    assert [row[0] for row in people.sections[0].rows] == ["ann@x.com"]
    if listens:  # an incident that waits for the client's own answer is one of the open ones
        assert snap.metric("defender.incidents_open") == 2
        assert "Insider risk management" in {t.label for t in _report(db, alpha).tiles}
    # Nor does anything that can be sent, or that a client can open, say who it's about.
    report = _report(db, alpha)
    rows = next(s for s in report.sections if s.title == "Open alerts").rows
    assert {row[0]: row[6] for row in rows} == {"Phish": "ann@x.com", "Unusual downloads": ""}
    found = evaluate(TenantSnapshot(db, store.get_tenant(db, alpha)))
    alerts = next(r for r in found if r.key == "defender_alerts")
    assert alerts.findings and "leaver@x.com" not in str(alerts.findings)
