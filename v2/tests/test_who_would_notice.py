"""Who would notice if a setting left open were turned off: only what was read is said, and a blank is never nobody."""

import html
from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import who_would_notice
from officesentry.reports.data_reports import REPORTS, everything
from tests.changed import Changed
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime.now(UTC)
READ, UNREAD = [{"_id": "status", "available": True}], [{"_id": "status", "available": False}]
LOG, LOG_STATE = ("legacy_signins", "legacy_signin"), ("legacy_signins", "legacy_signin_status")
FILES, FILES_STATE = ("shared_files", "shared_item"), ("shared_files", "scan_status")
GRANTS = ("app_consents", "delegated_grant")
DEVICES, INTUNE = ("devices", "managed_device"), ("devices", "intune_status")
USAGE = ("sharepoint_usage", "site")


def _signin(user, client="Authenticated SMTP", succeeded=1):
    return {"_id": f"{user}|{client}", "user": user, "client": client, "succeeded": succeeded, "failed": 3}


def _shared(n, type_="view"):
    return {"_id": f"d:{n}", "exposure": "anyone", "links": [{"scope": "anonymous", "type": type_}]}


OWN = [{"_id": "d1", "managedDeviceOwnerType": "personal"}, {"_id": "d2", "managedDeviceOwnerType": "company"}]
# (the check, the data with somebody in it, what that says, the data with nobody in it)
CASES = {
    "smtp_auth": (
        {
            LOG_STATE: READ,
            LOG: [_signin("scan@x.com"), _signin("ann@x.com", "IMAP4"), _signin("no@x.com", succeeded=0)],
        },
        "1 account signed in with SMTP AUTH: scan@x.com.",
        {LOG_STATE: READ, LOG: [_signin("ann@x.com", "IMAP4"), _signin("no@x.com", succeeded=0)]},
    ),
    "legacy_auth_blocked": (
        {LOG_STATE: READ, LOG: [_signin("scan@x.com"), _signin("scan@x.com", "IMAP4"), _signin("ann@x.com", "POP3")]},
        "2 accounts signed in with an old protocol: ann@x.com (POP3) and scan@x.com (Authenticated SMTP and IMAP4).",
        {LOG_STATE: READ, LOG: [_signin("no@x.com", succeeded=0)]},
    ),
    "sharepoint_sharing": (
        {FILES_STATE: READ, FILES: [_shared(1), _shared(2, "edit"), {"_id": "d:3", "exposure": "organisation"}]},
        "2 files and folders had an Anyone link, and 1 of them could be edited with it.",
        {FILES_STATE: READ, FILES: [{"_id": "d:3", "exposure": "organisation"}], USAGE: []},
    ),
    "user_consent": (
        {
            GRANTS: [
                {"_id": "g", "clientId": "sp-own", "consentType": "Principal", "principalId": "u1", "scopes": ["x"]}
            ]
        },
        "1 app from outside had access that people gave for themselves: Notes Helper. It keeps that access.",
        {GRANTS: [{"_id": "g", "clientId": "sp-own", "consentType": "AllPrincipals", "scopes": ["x"]}]},
    ),
    "personal_enrolment": (
        {INTUNE: READ, DEVICES: OWN},
        "1 personal device was enrolled. It stays enrolled. Only new ones are refused.",
        {INTUNE: READ, DEVICES: OWN[1:]},
    ),
}
APP = {"_id": "sp-own", "appId": "a-own", "displayName": "Notes Helper", "type": "Application", "microsoft": False}


@pytest.fixture
def tenant(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    return store.get_tenant(db, alpha)


def _told(db, tenant, rule, data, opens=everything, **run):
    """The line for ``rule`` from this data, its last collection as in ``run`` ("succeeded" and whole unless said)."""
    data = {("app_consents", "service_principal"): [APP]} | data
    snap = Changed(db, tenant, {source: lambda _, rows=rows: rows for source, rows in data.items()})
    collector = who_would_notice.ANSWERS[rule][1]
    snap.runs = snap.runs | {
        collector: dict(snap.runs[collector]) | {"status": "succeeded", "truncated": 0, "finished_at": NOW_TEXT} | run
    }
    return who_would_notice.of(snap, rule, NOW, opens)


NOW_TEXT = "2026-03-04T12:00:00Z"


def test_every_answer_is_tried_and_comes_from_a_report():
    assert CASES.keys() == who_would_notice.ANSWERS.keys()
    for report, collector, _ in who_would_notice.ANSWERS.values():
        assert report in REPORTS and collector in REPORTS[report][2]


@pytest.mark.parametrize("rule", CASES)
def test_who_it_reaches_and_when_it_was_read(db, tenant, rule):
    some, said, none = CASES[rule]
    assert said in (text := _told(db, tenant, rule, some).text)
    assert "4 Mar 2026" in text and "safe" not in text
    empty = _told(db, tenant, rule, none).text
    assert ", no " in empty and "4 Mar 2026" in empty


@pytest.mark.parametrize("rule", CASES)
@pytest.mark.parametrize("run", [{"status": "partial"}, {"truncated": 1}], ids=["partial", "cut short"])
def test_a_part_of_the_data_never_says_nobody(db, tenant, rule, run):
    some, _, none = CASES[rule]
    assert " at least " in _told(db, tenant, rule, some, **run).text
    assert _told(db, tenant, rule, none, **run) is None


@pytest.mark.parametrize("rule", [r for r in CASES if r != "user_consent"])
def test_what_could_not_be_read_says_nothing(db, tenant, rule):
    """No Entra ID P1, SharePoint or Intune: the lists are there and empty, which isn't nobody."""
    _, _, none = CASES[rule]
    state = next(source for source in none if none[source] == READ)
    assert _told(db, tenant, rule, none) is not None
    assert _told(db, tenant, rule, none | {state: UNREAD}) is None
    assert _told(db, tenant, rule, none | {state: []}) is None


def test_links_microsoft_counts_and_the_scan_missed_are_not_nobody(db, tenant):
    _, _, none = CASES["sharepoint_sharing"]
    assert _told(db, tenant, "sharepoint_sharing", none | {USAGE: [{"_id": "s", "anyoneLinks": 2}]}) is None


@pytest.mark.parametrize("rule", CASES)
def test_only_somebody_who_opens_the_report_is_told(db, tenant, rule):
    some, _, _ = CASES[rule]
    report = who_would_notice.ANSWERS[rule][0]
    assert _told(db, tenant, rule, some, opens=lambda key: key == report)
    assert _told(db, tenant, rule, some, opens=lambda key: key != report) is None


def test_the_sheet_and_the_ticket_carry_it(client, db, tenant):
    make_user(db, "admin")
    login(client, "admin")
    row = db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = 'user_consent'", (tenant["id"],))
    page = html.unescape(client.get(f"/findings/{row.fetchone()['id']}/sheet").get_data(as_text=True))
    assert "<h4>Who would notice</h4>" in page and f'href="/tenants/{tenant["id"]}/data/apps"' in page
    assert "Who would notice: On " in page.split('id="ticket-text">')[1]
    other = db.execute("SELECT id FROM findings WHERE tenant_id = ? AND rule_key = 'dkim_enabled'", (tenant["id"],))
    assert "Who would notice" not in client.get(f"/findings/{other.fetchone()['id']}/sheet").get_data(as_text=True)
