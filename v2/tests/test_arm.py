"""Azure's own API (arm.py, endpoints.AZURE, msauth.py): GET only, only the addresses in the catalogue, and a token
that never goes anywhere but the cloud's own Azure host."""

import json
import re
from types import SimpleNamespace

import pytest
import requests
import responses

from officesentry import arm, clouds, endpoints, msauth
from officesentry.ratelimit import Telemetry
from tests import azuredata as az

LIST = f"/subscriptions/{az.LIVE}/resources"
FULL = az.ROOT + LIST


def _client(**more) -> tuple[arm.ArmClient, list[float]]:
    slept: list[float] = []
    return arm.ArmClient(lambda: "tok", sleep=slept.append, **more), slept


@responses.activate
def test_a_list_is_read_page_by_page_with_only_the_links_query():
    link = f"https://evil.example/subscriptions/{az.LIVE.upper()}//resources?api-version=2021-04-01&%24skiptoken=x%2By"
    responses.get(FULL, json={"value": [{"id": "1"}, "junk"], "nextLink": link})
    responses.get(FULL, json={"value": [{"id": "2"}]})
    client, _ = _client()
    assert [i["id"] for i in client.get_all(LIST).items] == ["1", "2"]
    asked = [c.request for c in responses.calls]
    assert {r.url.split("/subscriptions")[0] for r in asked} == {az.ROOT}  # never the host in the answer
    assert asked[1].params == {"api-version": "2021-04-01", "$skiptoken": "x+y"}
    assert {r.headers["Authorization"] for r in asked} == {"Bearer tok"}


@responses.activate
@pytest.mark.parametrize("link", [f"{az.ROOT}/subscriptions/{az.TEST}/resources?a=1", f"{az.ROOT}/tenants?a=1"])
def test_a_next_page_somewhere_else_is_refused(link):
    responses.get(FULL, json={"value": [], "nextLink": link})
    with pytest.raises(arm.ArmError, match="next page"):
        _client()[0].get_all(LIST)
    assert len(responses.calls) == 1


@responses.activate
def test_a_long_list_stops_and_says_so():
    again = {"value": [{"id": "1"}], "nextLink": FULL + "?$skiptoken=1"}
    responses.get(FULL, json=again)
    found = _client()[0].get_all(LIST, max_pages=2)
    assert found.truncated and len(found.items) == 2


@pytest.mark.parametrize(
    "path",
    [
        "/tenants",
        "/providers/Microsoft.ResourceGraph/resources",
        f"/subscriptions/{az.LIVE}/providers/Microsoft.CostManagement/query",
        f"/subscriptions/{az.LIVE}/providers/Microsoft.KeyVault/vaults",
        f"/subscriptions/{az.LIVE}/resources?api-version=2",
        f"/subscriptions/{az.LIVE}/resources#x",
        "/subscriptions/../resources",
        "https://evil.example/subscriptions",
        "//evil.example/subscriptions",
        "@evil.example/subscriptions",
    ],
)
@responses.activate
def test_nothing_outside_the_catalogue_is_asked(path):
    with pytest.raises(ValueError, match="isn't one of the Azure addresses"):
        _client()[0].get(path)
    assert not responses.calls


def test_the_catalogue_reads_and_never_reaches_whats_stored():
    for e in endpoints.AZURE:
        assert e.path.startswith("/subscriptions") and len(e.versions) == 1
        assert not re.search(r"listkeys|/secrets|/keys|query|/restore|blobServices", e.path, re.IGNORECASE)
    assert endpoints.azure_key(f"{az.ROOT}/subscriptions/{az.LIVE}/Resources") == endpoints.AZURE[1].key()
    assert az.LIVE not in endpoints.azure_key(f"/subscriptions/{az.LIVE}/other")


@responses.activate
def test_a_redirect_is_never_followed():
    responses.get(FULL, status=302, headers={"Location": "https://evil.example/"})
    with pytest.raises(arm.ArmError):
        _client()[0].get(LIST)
    assert len(responses.calls) == 1


@responses.activate
def test_busy_answers_are_tried_again_as_long_as_azure_asks():
    responses.get(FULL, status=429, headers={"Retry-After": "7"})
    responses.get(FULL, status=503)
    responses.get(FULL, body=requests.ConnectionError("reset"))
    responses.get(FULL, json={"value": []})
    told = Telemetry()
    client, slept = _client(telemetry=told)
    assert client.get_all(LIST).items == [] and slept == [7.0, 2.0, 4.0]
    assert len(responses.calls) == 4


@responses.activate
def test_giving_up_says_why():
    responses.get(FULL, body=requests.ConnectionError("reset"))
    client, slept = _client(max_retries=2)
    with pytest.raises(arm.ArmError) as caught:
        client.get(LIST)
    assert caught.value.status == 0 and len(slept) == 2
    responses.replace(responses.GET, FULL, body="<html>", status=200)
    with pytest.raises(arm.ArmError, match="couldn't be read"):
        client.get(LIST)


@responses.activate
@pytest.mark.parametrize(
    ("answer", "kind"),
    [
        (az.refused(), arm.ArmAccessDenied),
        (az.never_used(), arm.ArmNotRegistered),
        (az.NO_SECURITY, arm.ArmNotRegistered),
        ((400, {"error": {"code": "AadPremiumLicenseRequired", "message": "P2"}}), arm.ArmNotRegistered),
        ((404, {"code": "NotFound", "message": "no"}), arm.ArmError),
        ((500, ["odd"]), arm.ArmError),
    ],
)
def test_refusals_are_told_apart(answer, kind):
    responses.get(FULL, status=answer[0], body=json.dumps(answer[1]))
    with pytest.raises(arm.ArmError) as caught:
        _client(max_retries=0)[0].get(LIST)
    assert type(caught.value) is kind


def test_a_resources_id_is_taken_apart_and_put_back_escaped():
    found = arm.Resource.parse(az.rid("Microsoft.Sql/servers/databases", "sql/sales"))
    assert (found.type, found.name, found.parent) == ("Microsoft.Sql/servers/databases", "sales", "sql")
    odd = arm.Resource.parse(f"/subscriptions/{az.LIVE}/resourceGroups/a b?c/providers/Microsoft.Compute/vms/x%2F#y")
    assert odd.path("instanceView").endswith(
        "/resourceGroups/a%20b%3Fc/providers/Microsoft.Compute/vms/x%252F%23y/instanceView"
    )
    live = f"/subscriptions/{az.LIVE}"
    for bad in (
        None,
        "",
        live,
        f"{live}/resourceGroups/rg",
        f"{live}/resourceGroups/../providers/Microsoft.Compute/vms/x",
        f"{live}/resourceGroups/rg/providers/Microsoft.Compute/vms/..",
        f"{live}/resourceGroups//providers/Microsoft.Compute/vms/x",
        "/subscriptions/not-a-guid/resourceGroups/rg/providers/Microsoft.Compute/vms/x",
        "/providers/Microsoft.Management/managementGroups/x/y/z/a",
    ):
        assert arm.Resource.parse(bad) is None, bad
    assert arm.key("/Subscriptions/ABC/") == "subscriptions/abc" and arm.key(None) == ""


def test_each_cloud_signs_in_to_its_own_azure_and_nowhere_else():
    hosts = {c.azure for c in clouds.CLOUDS.values() if c.azure}
    assert hosts == {
        "https://management.azure.com",
        "https://management.usgovcloudapi.net",
        "https://management.chinacloudapi.cn",
    }
    for key, c in clouds.CLOUDS.items():
        assert arm.ArmClient(lambda: "t", cloud=key).root == c.azure
        msauth._check_resource(c.azure, key)
        for other in hosts - {c.azure}:
            with pytest.raises(ValueError, match="isn't a"):
                msauth._check_resource(other, key)
    with pytest.raises(ValueError, match="isn't a"):
        msauth._check_resource("https://management.azure.com.evil.example", None)


def test_the_token_is_asked_for_azure_alone():
    asked = []

    def tokens(resource):
        asked.append(resource)
        return lambda: "for azure"

    graph = SimpleNamespace(
        resource_tokens=tokens,
        cloud=clouds.get(None),
        _session=requests.Session(),
        _sleep=lambda s: None,
        limiter=None,
        telemetry=Telemetry(),
        app="app",
        tenant="t",
    )
    assert arm.beside(graph) is not None and asked == [az.ROOT]
    graph.resource_tokens = None
    assert arm.beside(graph) is None

    def broken():
        raise RuntimeError("certificate expired")

    graph.resource_tokens = lambda resource: broken
    with pytest.raises(arm.ArmAccessDenied, match="certificate expired"):
        arm.beside(graph).get(LIST)
