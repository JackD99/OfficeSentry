"""``live-test --permissions`` (permission_probe.py): tries each new permission once, and prints nothing that names the
tenant. Microsoft is simulated at the HTTP level."""

import re
from datetime import UTC, datetime

import jwt
import pytest
import responses

from officesentry import livetest, permission_probe
from officesentry.graph import GRAPH_ROOT
from officesentry.msauth import TokenError
from officesentry.purview import PURVIEW_ROOT

NOW = datetime(2026, 12, 23, tzinfo=UTC)
DEFENDER = "https://api.security.microsoft.com"
HELD = {
    GRAPH_ROOT: ["TeamsTelephoneNumber.Read.All", "CallRecord-PstnCalls.Read.All"],
    PURVIEW_ROOT: ["Exchange.ManageAsApp"],
    "https://api.securitycenter.microsoft.com": [p for _, _, p in permission_probe.DEFENDER_CALLS],
}


def _token(roles):
    return jwt.encode({"roles": roles}, "microsofts-own-key-which-we-never-have", algorithm="HS256")


def _run(rsps, held=HELD, refuse=()):
    def tokens(resource):
        def token():
            if resource in refuse:
                raise TokenError("invalid_client", "AADSTS650052: contoso has no such service")
            return _token(held[resource])

        return token

    said = []
    code = permission_probe.run(tokens, "tid", say=said.append, now=NOW, sleep=lambda s: None)
    return code, "\n".join(said)


def _microsoft(rsps, calls=200):
    rsps.get(
        f"{GRAPH_ROOT}/v1.0/organization",
        json={"value": [{"verifiedDomains": [{"name": "contoso.onmicrosoft.com", "isInitial": True}]}]},
    )
    rsps.get(
        f"{GRAPH_ROOT}/v1.0/admin/teams/telephoneNumberManagement/numberAssignments",
        json={"value": [{"telephoneNumber": "+441632960001", "city": "Leeds"}]},
    )
    refused = {"error": {"code": "Forbidden", "message": "Denied for contoso"}}
    for name in ("getPstnCalls", "getDirectRoutingCalls"):
        rsps.get(
            re.compile(
                re.escape(f"{GRAPH_ROOT}/v1.0/communications/callRecords/{name}(fromDateTime=2026-10-24,") + ".*"
            ),
            status=calls,
            json={"value": []} if calls == 200 else refused,
        )
    rsps.post(f"{PURVIEW_ROOT}/adminapi/beta/tid/InvokeCommand", json={"value": [{"Name": "Payroll rule"}]})
    rsps.get(re.compile(re.escape(DEFENDER) + "/api/.*"), json={"value": [{"computerDnsName": "ann-laptop"}]})


def test_it_says_what_answered_and_nothing_from_the_tenant():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        _microsoft(rsps)
        code, said = _run(rsps)
        sent = [c.request for c in rsps.calls]
    assert code == 0 and "Everything answered." in said
    assert "phone numbers: 1 row; fields: city, telephoneNumber" in said
    assert "Get-DlpCompliancePolicy: 1 row; fields: Name" in said and "careful" not in said
    for private in ("+44", "Leeds", "Payroll", "ann-laptop", "contoso", "tid"):
        assert private not in said
    # Each token only went where it was for, and nothing but Purview's commands was sent.
    for request in sent:
        assert request.method == ("POST" if request.url.startswith(PURVIEW_ROOT) else "GET")
        resource = "https://api.securitycenter.microsoft.com" if request.url.startswith(DEFENDER) else None
        resource = resource or next(r for r in (GRAPH_ROOT, PURVIEW_ROOT) if request.url.startswith(r))
        assert request.headers["Authorization"] == f"Bearer {_token(HELD[resource])}"


def test_a_refusal_and_a_service_the_tenant_doesnt_have():
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        _microsoft(rsps, calls=403)
        code, said = _run(rsps, refuse=("https://api.securitycenter.microsoft.com",))
    assert code == 3  # both call logs, and signing in to Defender
    assert "refused  calls through Microsoft: 403 Forbidden" in said and "refused  signing in: AADSTS650052" in said
    assert "contoso" not in said


def test_a_broader_permission_is_called_out():
    held = {**HELD, GRAPH_ROOT: [*HELD[GRAPH_ROOT], "CallRecords.Read.All"]}
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        _microsoft(rsps)
        _, said = _run(rsps, held=held)
    assert "careful: the app also holds CallRecords.Read.All" in said


@pytest.mark.parametrize("bad", [0, 2])
def test_from_the_command_line(cfg, monkeypatch, bad):
    for k in livetest.ENV:
        monkeypatch.setenv(k, "x")
    seen = []
    monkeypatch.setattr(permission_probe, "run", lambda tokens, ref, cloud: seen.append((ref, cloud)) or bad)
    assert livetest.run(cfg, permissions=True) == (1 if bad else 0)
    assert seen == [("x", "commercial")]


def test_sharepoint_still_only_takes_a_certificate():
    tokens = livetest._resources("t", "c", "s", "commercial")
    assert tokens("https://contoso.sharepoint.com") is None and callable(tokens(PURVIEW_ROOT))
