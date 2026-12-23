"""Microsoft Purview's read-only commands (``purview.py``): its own list of commands, its own hosts, and redirects to a
tenant's region followed by hand. Microsoft is simulated at the HTTP level."""

import json

import pytest
import responses

from officesentry import clouds, endpoints, exchange, purview, store
from officesentry.collectors.base import Collector, RunContext
from officesentry.exchange import ExchangeAccessDenied, ExchangeClient, ExchangeError
from officesentry.graph import GraphClient
from officesentry.msauth import TokenError
from officesentry.purview import PURVIEW_ROOT, PurviewAccessDenied, PurviewClient, PurviewError, beside
from officesentry.worker import execute_run
from tests.seed import exchange_factory

PATH = "/adminapi/beta/tid/InvokeCommand"
URL = PURVIEW_ROOT + PATH
REGION = "https://eur01b.ps.compliance.protection.outlook.com"


def client(**kwargs):
    return PurviewClient("tid", lambda: "tok", sleep=lambda s: None, **kwargs)


# -- Only its own commands -----------------------------------------------------------------------------


def test_every_command_only_reads_and_is_in_the_catalogue():
    assert all(c.startswith("Get-") for c in purview.READ_ONLY_CMDLETS)
    assert purview.READ_ONLY_CMDLETS == {e.path for e in endpoints.PURVIEW}
    # Neither list lets the other's commands through.
    assert not purview.READ_ONLY_CMDLETS & exchange.READ_ONLY_CMDLETS


@pytest.mark.parametrize(
    "cmdlet",
    [
        "Set-DlpCompliancePolicy",
        "Remove-Label",
        "New-ComplianceSearch",
        "Get-ComplianceCase",
        "Get-ComplianceSearch",
        "Get-ComplianceSearchAction",
        "Export-ActivityExplorerData",
        "Export-ContentExplorerData",
        "Get-Mailbox",
        "get-label",
        "Get-Label; Remove-Label",
    ],
)
@responses.activate
def test_anything_else_is_refused_before_a_request_is_made(cmdlet):
    with pytest.raises(ValueError, match="not an allowed read-only Purview cmdlet"):
        client().invoke(cmdlet)
    assert len(responses.calls) == 0


@responses.activate
def test_exchange_refuses_purviews_commands():
    with pytest.raises(ValueError, match="not an allowed read-only Exchange cmdlet"):
        ExchangeClient("tid", lambda: "tok").invoke("Get-DlpCompliancePolicy")
    assert len(responses.calls) == 0


# -- Reading -------------------------------------------------------------------------------------------


@responses.activate
def test_a_command_is_sent_with_its_parameters_and_every_page_is_read():
    responses.post(URL, json={"value": [{"Name": "A"}], "@odata.nextLink": URL + "?$skiptoken=2"})
    responses.post(URL + "?$skiptoken=2", json={"value": [{"Name": "B"}]})
    found = client(domain="contoso.onmicrosoft.com").invoke(
        "Get-RetentionCompliancePolicy", {"DistributionDetail": True}
    )
    assert found == [{"Name": "A"}, {"Name": "B"}]
    sent = responses.calls[0].request
    assert json.loads(sent.body)["CmdletInput"] == {
        "CmdletName": "Get-RetentionCompliancePolicy",
        "Parameters": {"DistributionDetail": True},
    }
    assert sent.headers["Authorization"] == "Bearer tok"
    assert sent.headers["X-AnchorMailbox"] == "UPN:OAuthUser@contoso.onmicrosoft.com"


@responses.activate
def test_a_next_page_at_the_regions_other_address_is_asked_for_at_its_own():
    region = "https://gbr01b.ps.compliance.protection.outlook.com" + PATH
    more = "https://gbr01b.admin.protection.outlook.com:446" + PATH + "?$skiptoken=2"
    responses.post(URL, json={"value": [{"Name": "A"}], "@odata.nextLink": more})
    responses.post(region + "?$skiptoken=2", json={"value": [{"Name": "B"}]})
    assert client().invoke("Get-Label") == [{"Name": "A"}, {"Name": "B"}]


@responses.activate
def test_a_long_answer_is_cut_and_noted():
    for n in (1, 2, 3):
        responses.post(
            URL + (f"?$skiptoken={n}" if n > 1 else ""),
            json={"value": [{"n": n}], "@odata.nextLink": URL + f"?$skiptoken={n + 1}"},
        )
    c = client()
    assert c.invoke("Get-Label", max_pages=2) == [{"n": 1}, {"n": 2}]
    assert c.truncated == {"Get-Label": 2}


# -- The token only goes to Purview --------------------------------------------------------------------


@responses.activate
def test_a_redirect_to_the_tenants_region_is_followed_with_the_token_and_remembered():
    # Its back end names a port of its own, which nothing outside can reach.
    location = REGION + ":446" + PATH
    responses.post(URL, status=302, headers={"Location": location})
    responses.post(REGION + PATH, json={"value": [{"Name": "A"}], "@odata.nextLink": REGION + PATH + "?$skiptoken=2"})
    responses.post(REGION + PATH + "?$skiptoken=2", json={"value": [{"Name": "B"}]})
    c = client()
    assert c.invoke("Get-Label") == [{"Name": "A"}, {"Name": "B"}]
    assert [call.request.url.split("?")[0] for call in responses.calls] == [URL, REGION + PATH, REGION + PATH]
    assert all(call.request.headers["Authorization"] == "Bearer tok" for call in responses.calls)
    # A redirected POST stays one, with its command: requests would have turned it into a GET.
    assert json.loads(responses.calls[1].request.body)["CmdletInput"]["CmdletName"] == "Get-Label"
    responses.post(REGION + PATH, json={"value": []})
    c.invoke("Get-Label")
    assert responses.calls[3].request.url == REGION + PATH


@responses.activate
def test_a_region_named_by_its_other_host_is_asked_at_its_own():
    """What a real tenant answers. The host it names refuses an app, so the token never goes there."""
    named = "https://gbr01b.admin.protection.outlook.com:446" + PATH
    region = "https://gbr01b.ps.compliance.protection.outlook.com" + PATH
    responses.post(URL, status=302, headers={"Location": named})
    responses.post(region, json={"value": [{"Name": "A"}]})
    c = client()
    assert c.invoke("Get-Label") == c.invoke("Get-Label") == [{"Name": "A"}]
    assert [call.request.url for call in responses.calls] == [URL, region, region]


ELSEWHERE = [
    "http://gbr01b.admin.protection.outlook.com" + PATH,
    "https://admin.protection.outlook.com" + PATH,
    "https://a.b.admin.protection.outlook.com" + PATH,
    "https://gbr01b.admin.protection.outlook.com.evil.example" + PATH,
    "https://evil.example/.admin.protection.outlook.com" + PATH,
    "https://gbr01b.mail.protection.outlook.com" + PATH,
    "https://evil.example" + PATH,
    "http://ps.compliance.protection.outlook.com" + PATH,
    "https://ps.compliance.protection.outlook.com.evil.example" + PATH,
    "https://evilps.compliance.protection.outlook.com" + PATH,
    "https://ps.compliance.protection.outlook.com@evil.example" + PATH,
    "https://evil.example\\@ps.compliance.protection.outlook.com" + PATH,
    "https://outlook.office365.com" + PATH,
    "https://ps.compliance.protection.outlook.com/other/path",
    "https://ps.compliance.protection.outlook.com:bad" + PATH,
    "/adminapi/beta/tid/InvokeCommand",
    "",
]


@pytest.mark.parametrize("location", ELSEWHERE)
@responses.activate
def test_a_redirect_anywhere_else_is_refused(location):
    responses.post(URL, status=307, headers={"Location": location})
    with pytest.raises(PurviewError, match="address that isn't its own"):
        client().invoke("Get-Label")
    assert len(responses.calls) == 1


@pytest.mark.parametrize("link", [u for u in ELSEWHERE if u.startswith("http")])
@responses.activate
def test_a_next_page_anywhere_else_is_refused(link):
    responses.post(URL, json={"value": [], "@odata.nextLink": link})
    with pytest.raises(PurviewError, match="address that isn't its own"):  # which fails this command, not the run
        client().invoke("Get-Label")
    assert len(responses.calls) == 1


@responses.activate
def test_endless_redirects_stop():
    responses.post(URL, status=302, headers={"Location": REGION + PATH})
    responses.post(REGION + PATH, status=302, headers={"Location": URL})
    with pytest.raises(PurviewError, match="kept sending"):
        client().invoke("Get-Label")
    assert len(responses.calls) == purview.MAX_REDIRECTS + 1


@pytest.mark.parametrize("cloud", [c.key for c in clouds.CLOUDS.values()])
def test_every_cloud_only_accepts_its_own_purview(cloud):
    c = client(cloud=cloud)
    assert c.accepts(clouds.get(cloud).purview + PATH)
    for other in clouds.CLOUDS.values():
        assert c.accepts(other.purview + PATH) == (other.key == cloud)
        for url in (other.graph, other.exchange):
            assert not c.accepts(url + PATH)


# -- Refusals ------------------------------------------------------------------------------------------


@pytest.mark.parametrize("status", [401, 403])
@responses.activate
def test_a_refusal_says_whats_needed_and_is_purviews_not_exchanges(status):
    responses.post(URL, status=status, json={"error": {"code": "Denied", "message": "No role."}})
    with pytest.raises(ExchangeAccessDenied) as caught:
        client().invoke("Get-Label")
    assert isinstance(caught.value, PurviewAccessDenied)
    assert str(caught.value).startswith(f"Purview {status} Denied") and "Global Reader" in str(caught.value)


def _graph(problem=None):
    def tokens(resource):
        assert resource == PURVIEW_ROOT  # signed in for Purview, not Graph or Exchange

        def token():
            if problem:
                raise problem
            return "purview-token"

        return token

    return GraphClient(lambda: "graph-token", tenant="tid", sleep=lambda s: None, resource_tokens=tokens)


@responses.activate
def test_a_token_that_isnt_given_is_a_refusal_and_no_answer_is_a_network_failure():
    with pytest.raises(PurviewAccessDenied):
        beside(_graph(TokenError("unauthorized_client", "AADSTS650052"))).invoke("Get-Label")
    with pytest.raises(PurviewError) as caught:
        beside(_graph(TokenError("network_error", "no answer"))).invoke("Get-Label")
    assert caught.value.status == 0 and not isinstance(caught.value, ExchangeAccessDenied)
    assert len(responses.calls) == 0


@responses.activate
def test_graphs_token_never_goes_to_purview():
    responses.post(URL, json={"value": []})
    beside(_graph()).invoke("Get-Label")
    assert responses.calls[0].request.headers["Authorization"] == "Bearer purview-token"


# -- In a collection -----------------------------------------------------------------------------------


def _collect(db, tenant_id, monkeypatch, graph, collect):
    """One run of a collector that only does ``collect``, in the connection check's place."""
    from officesentry.collectors import REGISTRY

    responses.get("https://graph.microsoft.com/v1.0/organization", json={"value": []})
    key = "connection"
    monkeypatch.setitem(REGISTRY, key, type("Trial", (Collector,), {"key": key, "title": "Trial", "collect": collect}))
    store.enqueue_run(db, tenant_id, key)
    status = execute_run(db, store.claim_next_run(db), lambda t, c: graph, exchange_factory)
    return status, store.latest_run(db, tenant_id, key)


@responses.activate
def test_a_collector_reads_purview_and_a_cut_answer_makes_the_run_partial(db, two_tenants, monkeypatch):
    monkeypatch.setattr(exchange, "MAX_PAGES", 1)
    responses.post(URL, json={"value": [{"Name": "A"}], "@odata.nextLink": URL + "?$skiptoken=2"})
    read = []
    status, run = _collect(
        db, two_tenants[0], monkeypatch, _graph(), lambda self, ctx: read.extend(ctx.purview.invoke("Get-Label"))
    )
    assert read == [{"Name": "A"}] and status == "partial"


@responses.activate
def test_a_purview_refusal_a_collector_handles_doesnt_fail_the_run(db, two_tenants, monkeypatch):
    def collect(self, ctx: RunContext):
        with pytest.raises(ExchangeError):
            ctx.purview.invoke("Get-Label")

    status, _ = _collect(db, two_tenants[0], monkeypatch, _graph(TokenError("unauthorized_client", "no")), collect)
    assert status == "succeeded"


@responses.activate
def test_the_command_names_the_tenants_first_domain(db, two_tenants, monkeypatch):
    run = db.execute(
        "INSERT INTO runs (tenant_id, collector, status, trigger, created_at, finished_at) "
        "VALUES (?, 'tenant_profile', 'succeeded', 'schedule', '2026-12-01T00:00:00Z', '2026-12-01T00:00:00Z')",
        (two_tenants[0],),
    ).lastrowid
    domains = [{"name": "alpha.co.uk", "isInitial": False}, {"name": "alpha.onmicrosoft.com", "isInitial": True}]
    store.add_objects(db, run, "organization", [("org", {"verifiedDomains": domains})])
    responses.post(URL, json={"value": []})
    _collect(db, two_tenants[0], monkeypatch, _graph(), lambda self, ctx: ctx.purview.invoke("Get-Label"))
    assert responses.calls[0].request.headers["X-AnchorMailbox"] == "UPN:OAuthUser@alpha.onmicrosoft.com"


@responses.activate
def test_a_new_clients_first_domain_is_asked_for(db, two_tenants, monkeypatch):
    """Its profile may not have been collected yet, and without the domain Purview answers every command with 500."""
    domains = [{"name": "alpha.co.uk", "isInitial": False}, {"name": "alpha.onmicrosoft.com", "isInitial": True}]
    responses.get("https://graph.microsoft.com/v1.0/organization", json={"value": [{"verifiedDomains": domains}]})
    responses.post(URL, json={"value": []})
    _collect(db, two_tenants[0], monkeypatch, _graph(), lambda self, ctx: ctx.purview.invoke("Get-Label"))
    assert responses.calls[-1].request.headers["X-AnchorMailbox"] == "UPN:OAuthUser@alpha.onmicrosoft.com"
