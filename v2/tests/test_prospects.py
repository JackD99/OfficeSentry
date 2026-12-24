"""Prospect check (prospects.py, web/prospects.py): a domain that isn't a client yet, judged from public DNS and
Microsoft's public sign-in pages. DNS is answered by a fake resolver (dnscheck.lookup) and Microsoft by
``responses``, at the HTTP level."""

from __future__ import annotations

import json

import pytest
import responses

from officesentry import discovery, dnscheck, prospects, tasks
from officesentry.reports import export
from officesentry.severity import SEVERITY_RANK
from tests.conftest import login, make_user
from tests.test_roles import role_user

LOGIN = "https://login.microsoftonline.com"
GUID = "7c1e9a52-3b6d-4f08-9e21-5a4d8c0b6f13"
M365_MX = f"contoso-com.{dnscheck.M365_MX}"

# What a small firm on Microsoft 365 usually publishes: SPF softfail, DMARC monitor-only, no DKIM, no MTA-STS.
TYPICAL = {
    ("contoso.com", "MX"): [M365_MX],
    ("contoso.com", "TXT"): ["v=spf1 include:spf.protection.outlook.com ~all"],
    ("_dmarc.contoso.com", "TXT"): ["v=DMARC1; p=none"],
}
# Everything in place, mail through a gateway.
STRONG = {
    ("spf.protection.outlook.com", "TXT"): ["v=spf1 ip4:40.92.0.0/15 -all"],
    ("_netblocks.mimecast.com", "TXT"): ["v=spf1 ip4:91.220.42.0/24 -all"],
    ("fabrikam.com", "MX"): ["eu-smtp-inbound-1.mimecast.com"],
    ("fabrikam.com", "TXT"): ["v=spf1 include:spf.protection.outlook.com include:_netblocks.mimecast.com -all"],
    ("_dmarc.fabrikam.com", "TXT"): ["v=DMARC1; p=reject; rua=mailto:dmarc@fabrikam.com"],
    ("selector1._domainkey.fabrikam.com", "CNAME"): ["selector1-fabrikam-com._domainkey.fabrikam.onmicrosoft.com"],
    ("selector2._domainkey.fabrikam.com", "CNAME"): ["selector2-fabrikam-com._domainkey.fabrikam.onmicrosoft.com"],
    ("_mta-sts.fabrikam.com", "TXT"): ["v=STSv1; id=2026120101"],
    ("_smtp._tls.fabrikam.com", "TXT"): ["v=TLSRPTv1; rua=mailto:tls@fabrikam.com"],
}
POLICY = "version: STSv1\nmode: enforce\nmx: *.mimecast.com\nmax_age: 604800\n"


def _resolver(records: dict, failing=()):
    def resolve(name, rdtype):
        if (name, rdtype) in failing:
            raise dnscheck.DnsError(f"{name} {rdtype}: timed out")
        return list(records.get((name, rdtype), []))

    return resolve


def _microsoft(domain: str, tenant: str | None, realm: dict | None):
    """Microsoft's OpenID metadata and realm page for ``domain``."""
    url = f"{LOGIN}/{domain}/v2.0/.well-known/openid-configuration"
    if tenant:
        responses.get(
            url, json={"issuer": f"{LOGIN}/{tenant}/v2.0", "token_endpoint": f"{LOGIN}/{tenant}/oauth2/v2.0/token"}
        )
    else:
        responses.get(url, status=400, json={"error": "invalid_tenant"})
    responses.get(f"{LOGIN}/getuserrealm.srf", json=realm or {"NameSpaceType": "Unknown"})


@pytest.fixture
def typed(monkeypatch):
    """The fake resolver for every lookup the check makes, and the MTA-STS policy file."""
    records = {**TYPICAL, **STRONG}
    monkeypatch.setattr(dnscheck, "lookup", _resolver(records))
    monkeypatch.setattr(dnscheck, "fetch_mta_sts", lambda domain: POLICY)
    return records


# -- Reading a domain ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "text, domain",
    [
        ("contoso.com", "contoso.com"),
        ("  Contoso.COM. ", "contoso.com"),
        ("https://www.contoso.com/about-us?ref=x", "contoso.com"),
        ("jo.bloggs@contoso.co.uk", "contoso.co.uk"),
        ("http://contoso.com:8080", "contoso.com"),
        ("mail.contoso.com", "mail.contoso.com"),
        ("not a domain", None),
        ("contoso", None),
        ("", None),
        ("<script>.com", None),
    ],
)
def test_clean_domain(text, domain):
    assert prospects.clean_domain(text) == domain


def test_provider_names_who_receives_mail():
    assert prospects.provider([M365_MX]) == "Microsoft 365"
    assert prospects.provider(["aspmx.l.google.com"]) == "Google Workspace"
    assert prospects.provider(["eu-smtp-inbound-1.mimecast.com"]) == "Mimecast"
    assert prospects.provider(["mx.example.net"]) == "Another provider (mx.example.net)"
    assert prospects.provider([]) == ""


@responses.activate
def test_sign_in_realm():
    responses.get(
        f"{LOGIN}/getuserrealm.srf",
        json={
            "NameSpaceType": "Federated",
            "FederationBrandName": "Contoso",
            "AuthURL": "https://sts.contoso.com/adfs/ls/?x=1",
        },
    )
    assert discovery.sign_in_realm("contoso.com") == {
        "kind": "Federated",
        "brand": "Contoso",
        "host": "sts.contoso.com",
    }
    # It asks about a made-up address, never a real person's.
    assert responses.calls[0].request.params == {"login": "someone@contoso.com", "json": "1"}


@responses.activate
@pytest.mark.parametrize(
    "answer",
    [
        {"status": 500, "json": {}},
        {"status": 200, "json": ["not", "an", "object"]},
        {"status": 200, "json": {"NameSpaceType": "Something new"}},
        {"status": 200, "body": "<html>not json</html>"},
    ],
)
def test_sign_in_realm_that_cannot_be_read_is_none(answer):
    responses.get(f"{LOGIN}/getuserrealm.srf", **answer)
    assert discovery.sign_in_realm("contoso.com") is None


def test_sign_in_realm_never_asks_about_what_isnt_a_domain():
    with responses.RequestsMock() as mocked:  # any request would fail the test
        assert discovery.sign_in_realm("contoso.com/../x") is None
        assert discovery.sign_in_realm("") is None
        assert not mocked.calls


# -- What it means ------------------------------------------------------------------------------------------------


@responses.activate
def test_typical_microsoft_365_domain(typed):
    _microsoft("contoso.com", GUID, {"NameSpaceType": "Managed", "FederationBrandName": "Contoso Ltd"})
    data = prospects.check("contoso.com")
    assert data["tenant_id"] == GUID and data["sign_in"] == "Managed" and data["brand"] == "Contoso Ltd"
    result = prospects.result({"domain": "contoso.com", "company": "Contoso Ltd", "data": json.dumps(data)})

    assert result.on_microsoft_365 and not result.federated and result.provider == "Microsoft 365"
    areas = [p.area for p in result.to_fix]
    assert {"DMARC", "DKIM", "MTA-STS"} <= set(areas)
    assert result.points == sorted(result.points, key=lambda p: SEVERITY_RANK[p.severity])  # worst first
    dmarc = next(p for p in result.points if p.area == "DMARC")
    # In words for the meeting, naming the domain, with what to do.
    assert dmarc.why.startswith(
        "DMARC tells other mail servers what to do with mail that claims to be from contoso.com"
    )
    assert dmarc.fix.startswith("Start DMARC with reports")
    # One point per area, at its worst: the missing report address rides along with p=none.
    assert areas.count("DMARC") == 1 and dmarc.severity == "medium"
    assert dmarc.also == ["DMARC has no rua= address, so nobody sees the reports"]
    assert result.verdict.label == "Could be better"
    assert result.verdict.headline.startswith(f"{len(result.to_fix)} things to fix in Contoso Ltd's")
    assert result.good == [
        "Sign-in is handled by Microsoft Entra ID.",
        "SPF says which servers may send as contoso.com.",
    ]
    checked = dict((area, word) for area, word, *_ in result.checked)
    assert checked["Microsoft 365"] == "Yes" and checked["Sign-in"] == "Microsoft Entra ID"
    assert checked["Mail delivered to"] == "Microsoft 365" and checked["DMARC"] != "Pass"


@responses.activate
def test_well_run_domain_is_in_good_shape(typed):
    _microsoft("fabrikam.com", GUID, {"NameSpaceType": "Managed"})
    result = prospects.result(
        {"domain": "fabrikam.com", "company": "", "data": json.dumps(prospects.check("fabrikam.com"))}
    )

    assert result.to_fix == [] and result.verdict.tone == "ok" and result.verdict.label == "In good shape"
    assert result.verdict.headline == "Nothing to fix in fabrikam.com's public email set-up."
    assert result.provider == "Mimecast"
    assert not any(p.area == "Mail" for p in result.points)  # a gateway in front of Microsoft 365 is fine
    good = " ".join(result.good)
    assert "DMARC" in good and "DKIM" in good and "MTA-STS" in good


@responses.activate
def test_domain_not_on_microsoft_365(monkeypatch):
    monkeypatch.setattr(
        dnscheck,
        "lookup",
        _resolver(
            {
                ("northwind.com", "MX"): ["aspmx.l.google.com"],
                ("northwind.com", "TXT"): ["v=spf1 include:_spf.google.com ~all"],
            }
        ),
    )
    _microsoft("northwind.com", None, {"NameSpaceType": "Unknown"})
    result = prospects.result(
        {"domain": "northwind.com", "company": "", "data": json.dumps(prospects.check("northwind.com"))}
    )

    assert not result.on_microsoft_365
    first = result.points[-1]  # a note, after the things to fix
    assert first.severity == "info" and first.title == "Not on Microsoft 365" and "Google Workspace" in first.why
    assert result.verdict.label == "Needs work"  # no DMARC at all
    checked = dict((area, word) for area, word, *_ in result.checked)
    assert checked["Microsoft 365"] == "No" and checked["Sign-in"] == "Not on Microsoft 365"


@responses.activate
def test_federated_sign_in_is_raised(typed):
    _microsoft("contoso.com", GUID, {"NameSpaceType": "Federated", "AuthURL": "https://adfs.contoso.com/adfs/ls/"})
    result = prospects.result(
        {"domain": "contoso.com", "company": "", "data": json.dumps(prospects.check("contoso.com"))}
    )
    sign_in = next(p for p in result.points if p.area == "Sign-in")
    assert sign_in.severity == "medium"
    assert sign_in.title == "Sign-in is handed to another system (adfs.contoso.com)"
    assert "Sign-in is handled by Microsoft Entra ID." not in result.good


@responses.activate
def test_mail_still_elsewhere_is_a_note(monkeypatch):
    monkeypatch.setattr(dnscheck, "lookup", _resolver({("contoso.com", "MX"): ["mx1.hostedmail.example"]}))
    _microsoft("contoso.com", GUID, {"NameSpaceType": "Managed"})
    result = prospects.result(
        {"domain": "contoso.com", "company": "", "data": json.dumps(prospects.check("contoso.com"))}
    )
    note = next(p for p in result.points if p.area == "Mail")
    assert note.severity == "info" and "Another provider (mx1.hostedmail.example)" in note.title


@responses.activate
def test_failed_lookups_show_as_not_checked(monkeypatch):
    monkeypatch.setattr(dnscheck, "lookup", _resolver(TYPICAL, failing={("contoso.com", "MX")}))
    _microsoft("contoso.com", GUID, {"NameSpaceType": "Managed"})
    data = prospects.check("contoso.com")
    assert data["errors"] == ["contoso.com MX: timed out"]
    result = prospects.result({"domain": "contoso.com", "company": "", "data": json.dumps(data)})
    assert dict((a, w) for a, w, *_ in result.checked)["Mail delivered to"] == dnscheck.UNKNOWN


@pytest.mark.parametrize("data", ["{}", "", "not json", "[]", '{"health": "x"}'])
def test_a_check_not_read_yet_has_no_result(data):
    assert prospects.result({"domain": "contoso.com", "company": None, "data": data}) is None


# -- Pages --------------------------------------------------------------------------------------------------------


@responses.activate
def test_check_a_prospect_end_to_end(app, client, db, vault, cfg, typed):
    _microsoft("contoso.com", GUID, {"NameSpaceType": "Managed", "FederationBrandName": "Contoso Ltd"})
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    assert "Check a prospect" in client.get("/").get_data(as_text=True)  # from the Clients page
    assert "Check a prospect" in client.get("/projects").get_data(as_text=True)
    assert "No prospects checked yet" in client.get("/prospects").get_data(as_text=True)

    resp = client.post("/prospects", data={"domain": "https://www.contoso.com/", "company": "Contoso Ltd"})
    assert resp.status_code == 302
    page_url = resp.headers["Location"]
    prospect_id = int(page_url.rsplit("/", 1)[1])
    page = client.get(page_url).get_data(as_text=True)
    assert "Checking contoso.com" in page and "prospect-check" not in page  # no PDF before it's read
    assert client.get(f"/prospects/{prospect_id}/progress").get_json() == {
        "pending": 1,
        "finished": False,
        "text": "Checking contoso.com…",
    }
    downloads = "SELECT username, tenant_id, detail FROM audit_log WHERE action = 'report_downloaded'"
    assert client.get(f"/prospects/{prospect_id}.pdf").status_code == 404
    assert db.execute(downloads).fetchall() == []

    assert tasks.drain(app, db, vault, cfg) == 1
    assert client.get(f"/prospects/{prospect_id}/progress").get_json()["finished"] is True
    page = client.get(page_url).get_data(as_text=True)
    assert "Could be better" in page and "What to raise" in page and "Start DMARC with reports" in page
    assert "What we checked" in page and GUID in page
    # A long host name wraps after its dots rather than mid-word ("outlook.c" / "om").
    assert "contoso-com.<wbr>mail.<wbr>protection.<wbr>outlook.com" in page
    listing = client.get("/prospects").get_data(as_text=True)
    assert "Contoso Ltd" in listing and "Could be better" in listing

    resp = client.get(f"/prospects/{prospect_id}.pdf")
    assert resp.status_code == 200
    if export.pdf_available():
        assert resp.mimetype == "application/pdf" and resp.data.startswith(b"%PDF")
        assert "prospect-check" in resp.headers["Content-Disposition"]
    else:
        assert "What to raise" in resp.get_data(as_text=True)
    assert [tuple(r) for r in db.execute(downloads)] == [("admin", None, "prospect-check.pdf, contoso.com")]

    again = client.post(f"/prospects/{prospect_id}/again")
    assert again.status_code == 302 and again.headers["Location"] != page_url
    assert db.execute("SELECT COUNT(*) FROM prospect_assessments").fetchone()[0] == 2  # the first one stays

    assert client.post(f"/prospects/{prospect_id}/delete").status_code == 302
    assert client.get(page_url).status_code == 404
    actions = [r["action"] for r in db.execute("SELECT action FROM audit_log ORDER BY id")]
    assert actions.count("prospect_checked") == 2 and "prospect_deleted" in actions


def test_what_isnt_a_domain_is_turned_back(client, db):
    make_user(db, "admin", all_tenants=True)
    login(client, "admin")
    resp = client.post("/prospects", data={"domain": "not a domain"}, follow_redirects=True)
    page = resp.get_data(as_text=True)
    assert "That isn&#39;t a domain" in page and 'value="not a domain"' in page
    assert db.execute("SELECT COUNT(*) FROM prospect_assessments").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM tasks").fetchone()[0] == 0


def test_a_check_deleted_while_waiting_does_nothing(app, db, vault, cfg):
    prospect_id = prospects.start(db, "contoso.com", "", "admin")
    assert prospects.pending(db, prospect_id)
    assert prospects.remove(db, prospect_id, "admin")
    with responses.RequestsMock():  # nothing is looked up
        assert tasks.drain(app, db, vault, cfg) == 1
    assert json.loads(tasks.latest(db, f"prospect:{prospect_id}")["result"]) == {"gone": True}


def test_long_company_names_are_cut(db):
    prospect_id = prospects.start(db, "contoso.com", "x" * 500, "admin")
    row = db.execute("SELECT company FROM prospect_assessments WHERE id = ?", (prospect_id,)).fetchone()
    assert len(row["company"]) == prospects.COMPANY_MAX


def test_who_may_check_prospects(app, db):
    """Sales work: whoever updates projects, never first line or a client."""
    prospect_id = prospects.start(db, "contoso.com", "", "admin")
    for username, key, allowed in (
        ("am", "account_manager", True),
        ("second", "second_line", True),
        ("first", "first_line", False),
        ("viewer", "client_viewer", False),
    ):
        role_user(db, username, key)
        client = app.test_client()
        login(client, username)
        for url in ("/prospects", f"/prospects/{prospect_id}"):
            status = client.get(url).status_code
            assert (status == 200) if allowed else (status in (302, 403)), (username, url, status)
        clients_page = client.get("/", follow_redirects=True).get_data(as_text=True)
        assert ("Check a prospect" in clients_page) == allowed, username
