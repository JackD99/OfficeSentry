"""Site permissions: SharePoint groups and inheritance from SharePoint's own API
(client, collector, check and report). SharePoint is simulated at the HTTP level with ``responses``."""

import io
import json
import re
from datetime import UTC, datetime

import pytest
import requests
import responses
from openpyxl import load_workbook

from officesentry import clouds, endpoints, findings, msauth, store, tenant_health
from officesentry.certs import generate_certificate
from officesentry.checks.sharepoint import site_guest_full_control
from officesentry.collectors import site_permissions as sp
from officesentry.graph import GraphClient
from officesentry.reports import data_reports
from officesentry.reports.data_reports import DataReport
from officesentry.reports.site_permissions import site_permissions as site_permissions_report
from officesentry.rules import evaluate
from officesentry.sharepoint_api import SharePointAccessDenied, SharePointClient, SharePointError, beside
from officesentry.snapshot import TenantSnapshot
from officesentry.worker import execute_run
from tests import sharepoint_data as sd
from tests import stored
from tests.conftest import login, make_user
from tests.seed import graph_factory, mock_tenant, seed_tenant

HOST = "https://x.sharepoint.com"
SP = "site_permissions"


def _snap(db, tenant_id):
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "site-permissions")


def _section(report, title):
    return next(s for s in report.sections if s.title == title)


def _rows(section):
    return [[str(c) for c in r] for r in section.rows]


# -- The client ------------------------------------------------------------------------------------


def test_sharepoint_hosts_per_cloud():
    assert clouds.get("commercial").is_sharepoint("https://contoso.sharepoint.com")
    assert clouds.get("gcc_high").is_sharepoint("https://contoso.sharepoint.us")
    assert clouds.get("dod").is_sharepoint("https://contoso.sharepoint-mil.us")
    assert clouds.get("china").is_sharepoint("https://contoso.sharepoint.cn")
    for bad in (
        "https://contoso.sharepoint.us",  # another cloud's
        "https://evil.com/.sharepoint.com",
        "https://a.b.sharepoint.com",
        "http://contoso.sharepoint.com",
        "https://contoso.sharepoint.com/sites/x",
        "https://contoso.sharepoint.com.evil.com",
    ):
        assert not clouds.get("commercial").is_sharepoint(bad), bad
    msauth._check_resource("https://contoso.sharepoint.com", "commercial")  # a token may be asked for it
    with pytest.raises(ValueError):
        msauth._check_resource("https://contoso.sharepoint.us", "commercial")


def test_client_refuses_other_hosts_and_follows_paging():
    client = SharePointClient(HOST, lambda: "tok", sleep=lambda s: None)
    with pytest.raises(ValueError):
        client.url("https://y.sharepoint.com/sites/a", "/web")
    with pytest.raises(ValueError):
        SharePointClient("https://x.sharepoint.us", lambda: "t")
    with responses.RequestsMock() as rsps:
        rsps.get(
            f"{HOST}/sites/a/_api/web/sitegroups",
            json={"value": [{"Id": 1}], "odata.nextLink": f"{HOST}/sites/a/_api/web/sitegroups?$skiptoken=2"},
        )
        rsps.get(f"{HOST}/sites/a/_api/web/sitegroups?$skiptoken=2", json={"value": [{"Id": 2}]})
        result = client.get_all(f"{HOST}/sites/a", "/web/sitegroups")
        assert [g["Id"] for g in result.items] == [1, 2] and result.pages == 2
        sent = rsps.calls[0].request
        assert sent.method == "GET" and sent.headers["Authorization"] == "Bearer tok"
        assert sent.headers["Accept"] == "application/json;odata=nometadata"
    with responses.RequestsMock() as rsps:  # a next link to another host is never followed with the token
        rsps.get(f"{HOST}/sites/a/_api/web/lists", json={"value": [], "odata.nextLink": "https://evil.com/_api/web"})
        with pytest.raises(ValueError):
            client.get_all(f"{HOST}/sites/a", "/web/lists")


def test_client_retries_throttling_and_explains_refusals():
    sleeps = []
    client = SharePointClient(HOST, lambda: "t", sleep=sleeps.append)
    with responses.RequestsMock() as rsps:
        rsps.get(f"{HOST}/_api/web", status=429, headers={"Retry-After": "7"})
        rsps.get(f"{HOST}/_api/web", status=503, headers={"Retry-After": "2"})
        rsps.get(f"{HOST}/_api/web", json={"Title": "Home"})
        assert client.get(HOST, "/web")["Title"] == "Home" and sleeps == [7.0, 2.0]
        assert client.telemetry.endpoints["SharePoint /web"].calls == 3
    with responses.RequestsMock() as rsps:
        rsps.get(f"{HOST}/_api/web", status=401, json={"error_description": "Unsupported app only token."})
        with pytest.raises(SharePointAccessDenied):
            client.get(HOST, "/web")
        body = {"odata.error": {"code": "-1, Microsoft.SharePoint.SPException", "message": {"value": "Locked"}}}
        rsps.get(f"{HOST}/_api/web/lists", status=400, json=body)
        with pytest.raises(SharePointError, match="Locked"):
            client.get(HOST, "/web/lists")


def test_beside_signs_in_to_the_site_host_as_the_same_app():
    asked = []
    graph = GraphClient(lambda: "g", resource_tokens=lambda host: asked.append(host) or (lambda: "sp"))
    client = beside(graph, HOST)
    assert client.host == HOST and asked == [HOST] and client.telemetry is graph.telemetry
    assert beside(graph, "https://evil.com") is None  # never asks for a token for another host
    assert beside(GraphClient(lambda: "g"), HOST) is None  # a client from a secret can't sign in to SharePoint


def test_beside_tells_a_sign_in_that_cant_reach_microsoft_from_a_refused_one():
    """Not reaching Microsoft's sign-in service is a network failure, tried again later, not the client still to
    approve the SharePoint permission. Either way no request goes to SharePoint without a token."""

    def signing_in(code):
        def provider():
            raise msauth.TokenError(code, "no")

        return GraphClient(lambda: "g", resource_tokens=lambda host: provider)

    with responses.RequestsMock() as rsps:
        with pytest.raises(SharePointError) as raised:
            beside(signing_in("network_error"), HOST).get(HOST, "/web")
        assert raised.value.status == 0 and not isinstance(raised.value, SharePointAccessDenied)
        with pytest.raises(SharePointAccessDenied) as refused:
            beside(signing_in("invalid_client"), HOST).get(HOST, "/web")
        assert refused.value.status == 401
        assert not rsps.calls


def test_catalogue_names_each_rest_call():
    assert endpoints.sharepoint(f"{HOST}/sites/a/_api/web/sitegroups/getbyid(7)/users").key() == (
        "SharePoint /web/sitegroups/getbyid({group})/users"
    )
    assert endpoints.sharepoint(f"{HOST}/_api/web/sitegroups").limits == ("sharepoint",)
    assert endpoints.sharepoint(f"{HOST}/_api/web/folders") is None
    # Permission levels: SharePoint refuses these to every app with Sites.Read.All, so nothing may ask.
    assert endpoints.sharepoint(f"{HOST}/_api/web/roleassignments") is None


def test_principals():
    guest = sp.principal({"Title": "Pat", "LoginName": sd.PAT, "PrincipalType": 1, "Email": "Pat@Supplier.com"})
    assert guest == {"name": "Pat", "kind": "guest", "id": "pat@supplier.com", "outside": True}
    assert sp.principal({"LoginName": "c:0(.s|true", "PrincipalType": 4})["kind"] == "everyone"
    assert sp.principal({"LoginName": "SHAREPOINT\\system", "PrincipalType": 1}) is None
    assert sp.principal("nonsense") is None


# -- The collector ---------------------------------------------------------------------------------


def test_collector_reads_groups_lists_and_subsites(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    assert store.latest_run(db, alpha, "site_permissions")["status"] == "succeeded"
    snap = _snap(db, alpha)
    sites = {s["_id"]: s for s in snap.objects("site_permissions", "site")}
    assert set(sites) == {"site-fin", "site-old"}  # Ann's OneDrive isn't a team site

    fin = sites["site-fin"]
    assert [(g["name"], g["role"], g["memberCount"]) for g in fin["groups"]] == [
        ("Sales Owners", "owners", 2),  # the system account left out
        ("Sales Members", "members", 2),
        ("Sales Visitors", "visitors", 1),
        ("Board pack readers", None, 1),
    ]
    assert [m["kind"] for m in fin["groups"][0]["members"]] == ["group_owners", "guest"]
    assert [m["kind"] for m in fin["groups"][1]["members"]] == ["group_members", "guest"]
    assert [(x["title"], x["library"], x["items"]) for x in fin["lists"]] == [
        ("Board pack", True, 12),
        ("Expenses", False, 230),
    ]  # Documents inherits and Style Library is a system list
    assert fin["lists"][0]["url"] == sd.BOARD_URL
    assert fin["listCount"] == 3 and fin["uniqueListCount"] == 2
    assert [(w["title"], w["unique"]) for w in fin["subsites"]] == [("Archive", True), ("Team wiki", False)]
    status = snap.objects("site_permissions", "permissions_status")[0]
    assert status["available"] and status["sites"] == 2 and status["unreadable"] == 0 and status["complete"]
    assert snap.metric("site_permissions.unique_lists") == 2 and snap.metric("site_permissions.groups") == 6


def test_collector_asks_sharepoint_only_with_get_and_reuses_the_site_list(db, two_tenants):
    alpha, _ = two_tenants
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps)
        store.enqueue_run(db, alpha, "site_permissions")
        assert execute_run(db, store.claim_next_run(db), graph_factory) == "succeeded"
        rest = [c.request for c in rsps.calls if "/_api/" in c.request.url]
        below = [c.request.url.split("?")[0] for c in rsps.calls if c.request.url.split("?")[0].endswith("/sites")]
    assert rest and {r.method for r in rest} == {"GET"}
    paths = [endpoints.sharepoint_key(r.url) for r in rest]
    assert sorted(set(paths)) == ["SharePoint /web", *(f"SharePoint /web/{x}" for x in ("lists", "sitegroups"))]
    assert len(paths) == 8  # three calls a site, and one for each of Finance's two subsites
    assert len(below) == 4  # Graph lists what's below each site and each subsite; SharePoint refuses to
    assert not any("personal" in r.url for r in rest)
    run = store.latest_run(db, alpha, "site_permissions")
    made = {r["endpoint"] for r in db.execute("SELECT endpoint FROM run_requests WHERE run_id = ?", (run["id"],))}
    assert "SharePoint /web/sitegroups" in made


def _with_subsites(webs, sites=()) -> dict:
    """``SP_REST`` with these subsites below Finance, and sites of their own at the addresses ``sites``."""
    rest = json.loads(json.dumps(sd.SP_REST))
    rest[sd.FINANCE]["/web/webs"] = webs
    return rest | {url: json.loads(json.dumps(sd.SP_REST[sd.OLD])) for url in sites}


def _finance(db, tenant_id) -> dict:
    return next(s for s in _snap(db, tenant_id).objects("site_permissions", "site") if s["_id"] == "site-fin")


def _web(title, unique, *below) -> dict:
    return {
        "Title": title,
        "Url": f"{sd.FINANCE}/{title.lower()}",
        "HasUniqueRoleAssignments": unique,
        "/web/webs": list(below),
    }


def test_a_subsite_below_another_is_found(db, two_tenants):
    alpha, _ = two_tenants
    _collect_rest(db, alpha, _with_subsites([_web("Projects", False, _web("Closed", True))]), "site_permissions")
    assert [(w["title"], w["unique"]) for w in _finance(db, alpha)["subsites"]] == [
        ("Closed", True),
        ("Projects", False),
    ]
    report = _report(db, alpha)
    assert _rows(_section(report, "Subsites with their own permissions")) == [["Finance", "Closed"]]
    assert not any("subsite" in n for n in report.notes)


def test_a_subsite_graph_lists_as_a_site_too_is_only_gone_into_once(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    projects = _web("Projects", False, _web("Closed", True))
    own = {"id": projects["Url"].replace("/", "|"), "displayName": "Projects", "webUrl": projects["Url"]}
    monkeypatch.setattr(sd, "SITES", [*sd.SITES, own])
    rest = _with_subsites([projects], [projects["Url"]])
    rest[projects["Url"]]["/web/webs"] = projects["/web/webs"]
    _collect_rest(db, alpha, rest, "site_permissions")
    assert _rows(_section(_report(db, alpha), "Subsites with their own permissions")) == [["Projects", "Closed"]]


def test_subsites_that_werent_read_are_said(db, two_tenants):
    """One that SharePoint refuses, then a list Graph refuses: neither is a site whose subsites all follow it."""
    alpha, _ = two_tenants
    title = "Subsites with their own permissions"
    locked = _web("Locked", True)
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, sharepoint_kw={"rest": False})
        sd.mock_sharepoint_rest(rsps, rest=_with_subsites([locked]), statuses={locked["Url"]: 403})
        store.enqueue_run(db, alpha, "site_permissions")
        assert execute_run(db, store.claim_next_run(db), graph_factory) == "succeeded"
    assert _finance(db, alpha)["subsitesUnread"] == 1
    report = _report(db, alpha)
    assert _section(report, title).empty == (
        "Every subsite follows its parent site's permissions on the sites that could be read."
    )
    assert any(n.startswith("1 subsite couldn't be read in full") for n in report.notes)

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        denied = {"error": {"code": "accessDenied", "message": "Access denied"}}
        for _ in range(2):  # one for each site: an answer goes once another fits too
            rsps.get(re.compile(r".*/v1\.0/sites/[^/]+/sites(\?.*)?$"), status=403, json=denied)
        mock_tenant(rsps)
        store.enqueue_run(db, alpha, "site_permissions")
        assert execute_run(db, store.claim_next_run(db), graph_factory) == "succeeded"
    assert _finance(db, alpha)["subsiteCount"] is None
    report = _report(db, alpha)
    assert _section(report, title).empty == "Couldn't be read; see the notes above."
    assert any(n.startswith("The subsites of 2 sites couldn't be read") for n in report.notes)


def test_waiting_for_the_sharepoint_permission(db, two_tenants):
    """Until the client approves the SharePoint permission, the run succeeds quietly and the report says why."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha, sharepoint_kw={"rest": "consent"}, our_app={"missing": (sp.SITES_READ,)})
    run = store.latest_run(db, alpha, "site_permissions")
    assert run["status"] == "succeeded" and run["error"] is None
    assert _snap(db, alpha).objects("site_permissions", "permissions_status")[0]["reason"] == "consent"
    assert "Waiting for the client to approve the SharePoint permission" in _report(db, alpha).unavailable
    result = {r.key: r for r in evaluate(_snap(db, alpha))}["site_guest_full_control"]
    assert result.status == "unavailable" and "approve" in result.summary


def test_without_a_certificate_or_graph_permission(db, two_tenants):
    alpha, bravo = two_tenants
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps)
        store.enqueue_run(db, alpha, "site_permissions")
        plain = lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None)  # noqa: E731
        assert execute_run(db, store.claim_next_run(db), plain) == "succeeded"
    assert "certificate" in _report(db, alpha).unavailable
    seed_tenant(db, bravo, sharepoint_kw={"files": False})
    run = store.latest_run(db, bravo, "site_permissions")
    assert run["status"] == "partial" and "Sites.Read.All" in run["error"]
    assert "consent link" in _report(db, bravo).unavailable


def test_a_site_that_refuses_is_counted_not_fatal(db, two_tenants):
    alpha, _ = two_tenants
    rest = json.loads(json.dumps(sd.SP_REST))
    del rest[sd.OLD]  # 404 everywhere on Old Projects
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, sharepoint_kw={"rest": False})
        sd.mock_sharepoint_rest(rsps, rest=rest)
        store.enqueue_run(db, alpha, "site_permissions")
        assert execute_run(db, store.claim_next_run(db), graph_factory) == "partial"
    status = _snap(db, alpha).objects("site_permissions", "permissions_status")[0]
    assert status["sites"] == 1 and status["unreadable"] == 1
    assert any("couldn't be read" in n for n in _report(db, alpha).notes)


def _collect_answering(db, tenant_id, answers, **kwargs):
    """The connection check, then site permissions with SharePoint answering ``answers`` (site address ->
    HTTP status) for those sites and as usual for the others."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, sharepoint_kw={"rest": False}, **kwargs)
        sd.mock_sharepoint_rest(rsps, statuses=answers)
        for key in ("connection", "site_permissions"):
            store.enqueue_run(db, tenant_id, key)
            execute_run(db, store.claim_next_run(db), graph_factory)
    return store.latest_run(db, tenant_id, "site_permissions")


def _status(db, tenant_id):
    return _snap(db, tenant_id).objects("site_permissions", "permissions_status")[0]


def test_a_locked_site_is_unreadable_not_waiting_when_the_permission_is_granted(db, two_tenants):
    """The connection check says the SharePoint permission is granted, so a site refusing the app (sorted first)
    is that site locked, not the client still to approve."""
    alpha, _ = two_tenants
    assert _collect_answering(db, alpha, {sd.FINANCE: 403})["status"] == "partial"
    status = _status(db, alpha)
    assert status["available"] and status["sites"] == 1 and status["unreadable"] == 1
    assert _report(db, alpha).unavailable is None
    result = {r.key: r for r in evaluate(_snap(db, alpha))}["site_guest_full_control"]
    assert result.status == "pass" and result.summary == "1 site checked; no guest is in an owners group"


def test_a_site_whose_group_was_not_read_is_not_said_to_have_no_guests(db, two_tenants):
    """A team's site has the team's owners in its owners group: with nobody read there, a guest wouldn't show."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    sites = [{"_id": "a", "name": "A"}, {"_id": "b", "name": "B"}]
    nested = [{"role": "owners", "name": "A Owners", "members": [{"kind": "group_owners", "id": "G9"}]}]
    sites[0]["groups"], sites[1]["groups"] = nested, [{"role": "owners", "name": "B Owners", "members": []}]

    def judged(group: dict | None, only=sites):
        class Stored:
            def objects(self, collector, kind):
                return {"site": only, "group": [group] if group else [], "permissions_status": [{"available": True}]}[
                    kind
                ]

        return site_guest_full_control(Stored(), datetime.now(UTC))

    read = {"_id": "g9", "examined": True, "owners": []}
    assert judged(read)[1] == "2 sites checked; no guest is in an owners group"
    for unread in (None, {"_id": "g9", "examined": False}):
        status, summary, *_, open_still = judged(unread)
        assert status == "pass" and open_still == ["a"]
        assert summary.startswith("1 site checked") and "1 site couldn't be checked" in summary
        assert judged(unread, sites[:1])[0] == "unavailable"
    guest = {"_id": "g9", "examined": True, "owners": [{"upn": "pat_supplier.com#EXT#@x.onmicrosoft.com"}]}
    assert judged(guest)[0] == "fail"


def test_refusals_after_another_failure_still_mean_waiting(db, two_tenants):
    """Not approved yet: the first site fails some other way and the rest refuse the app."""
    alpha, _ = two_tenants
    run = _collect_answering(db, alpha, {sd.FINANCE: 503, sd.OLD: 401}, our_app={"missing": (sp.SITES_READ,)})
    assert run["status"] == "succeeded"
    assert _status(db, alpha)["reason"] == "consent"
    assert "Waiting for the client to approve" in _report(db, alpha).unavailable
    assert not tenant_health.assess(db, store.get_tenant(db, alpha)).failing  # waiting isn't failing


def test_a_sign_in_that_cant_reach_microsoft_fails_the_run_to_try_again(db, two_tenants):
    """The SharePoint sign-in can't reach Microsoft (the request to the token endpoint fails): that isn't the
    client still to approve the permission. The run fails as a network failure, keeps the last report, and is
    tried again by itself."""
    alpha, _ = two_tenants
    cert = generate_certificate("sharepoint")

    def factory(tenant, connection):
        def resource_tokens(host):
            return msauth.certificate_token_provider(tenant["tenant_ref"], "app", cert.key_pem, cert.thumbprint, host)

        return GraphClient(lambda: "t", sleep=lambda s: None, resource_tokens=resource_tokens)

    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps)
        login = re.compile(re.escape(clouds.get(None).login) + r"/.*")
        rsps.get(login, body=requests.ConnectionError("Network is unreachable"))
        rsps.post(login, body=requests.ConnectionError("Network is unreachable"))
        store.enqueue_run(db, alpha, "site_permissions")
        assert execute_run(db, store.claim_next_run(db), factory) == "failed"
        assert any(clouds.get(None).login in c.request.url for c in rsps.calls)
        assert not any("/_api/" in c.request.url for c in rsps.calls)
    run = store.latest_run(db, alpha, "site_permissions", successful=False)
    assert run["status"] == "failed" and "Couldn't reach Microsoft's sign-in service" in run["error"]
    assert run["retry_at"] and store.retry_pending(run, datetime.now(UTC))
    assert _snap(db, alpha).objects("site_permissions", "permissions_status") is None  # never "consent"
    assert "approve" not in (_report(db, alpha).unavailable or "")


def test_no_site_read_is_unavailable_never_a_pass(db, two_tenants):
    alpha, bravo = two_tenants
    _collect_answering(db, alpha, {sd.FINANCE: 403, sd.OLD: 403})  # granted, and SharePoint refuses every site
    assert {k: v for k, v in _status(db, alpha).items() if not k.startswith("_")} == {
        "available": False,
        "reason": "denied",
        "unreadable": 2,
    }
    assert "consent link again won't help" in _report(db, alpha).unavailable
    run = store.latest_run(db, alpha, "site_permissions")
    assert run["status"] == "partial" and "refused every site" in run["error"] and "/web" in run["error"]
    # The client's health counts a source that was refused everything as failed, wherever it's shown.
    health = tenant_health.assess(db, store.get_tenant(db, alpha))
    assert [key for key, _title, _error in health.failing] == ["site_permissions"]
    assert health.check("sources").state == "bad" and "Site permissions" in health.check("sources").summary
    _collect_answering(db, bravo, {sd.FINANCE: 503, sd.OLD: 404})
    assert _status(db, bravo)["reason"] == "unreadable"
    assert "No site's permissions could be read" in _report(db, bravo).unavailable
    for tenant_id in (alpha, bravo):
        result = {r.key: r for r in evaluate(_snap(db, tenant_id))}["site_guest_full_control"]
        assert result.status == "unavailable"


def test_an_older_collection_that_read_no_site_is_unavailable_too():
    """Older collections stored a run that read no site as available, with every site unreadable."""

    class Stored:
        tenant = {"id": 1, "name": "Alpha Ltd"}

        def objects(self, collector, kind):
            status = {"available": True, "sites": 0, "unreadable": 2, "complete": True}
            return {"permissions_status": [status], "site": []}.get(kind) if collector == "site_permissions" else None

    assert site_guest_full_control(Stored(), datetime.now(UTC))[0] == "unavailable"
    report = DataReport("site-permissions", "Site permissions", "", Stored.tenant, datetime.now(UTC))
    site_permissions_report(Stored(), datetime.now(UTC), report)
    assert "No site's permissions could be read" in report.unavailable and not report.tiles


def test_collector_stops_at_its_budget(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(sp, "MAX_REQUESTS", 3)
    seed_tenant(db, alpha)
    run = store.latest_run(db, alpha, "site_permissions")
    assert run["status"] == "partial" and "1 site of 2" in run["error"] and run["truncated"]
    assert any("stopped" in n for n in _report(db, alpha).notes)


# -- Check and report ------------------------------------------------------------------------------


def test_guest_full_control_check(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    result = {r.key: r for r in evaluate(_snap(db, alpha))}["site_guest_full_control"]
    assert result.status == "fail" and result.summary == "1 guest with full control of 1 site"
    assert [(f.severity, f.subject, f.detail, f.object_id) for f in result.findings] == [
        (
            "high",
            "dan@contractor.com on Finance",
            "Full Control, in Sales Owners",
            "site-fin|dan@contractor.com",
        )
    ]
    assert {r.key: r for r in evaluate(_snap(db, bravo))}["site_guest_full_control"].status == "unavailable"


def _collect_rest(db, tenant_id, rest, *keys):
    """Collect ``keys`` with SharePoint answering ``rest`` instead of ``SP_REST``."""
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        mock_tenant(rsps, sharepoint_kw={"rest": False})
        sd.mock_sharepoint_rest(rsps, rest=rest)
        for key in keys:
            store.enqueue_run(db, tenant_id, key)
            assert execute_run(db, store.claim_next_run(db), graph_factory) == "succeeded"
        return [endpoints.sharepoint_key(c.request.url) for c in rsps.calls if "/_api/" in c.request.url]


def test_the_simulated_sharepoint_refuses_permission_levels_as_the_real_one_does():
    """Sites.Read.All doesn't include SharePoint's Enumerate Permissions, so asking who holds which permission
    level fails for every client. The simulation has to say no too, or a report built on it only works here."""
    client = SharePointClient(HOST, lambda: "t", sleep=lambda s: None)
    with responses.RequestsMock(assert_all_requests_are_fired=False) as rsps:
        sd.mock_sharepoint_rest(rsps)
        assert client.get(sd.FINANCE, "/web")["Title"] == "Finance"
        for path in ("/web/roleassignments", "/web/lists(guid'l-board')/roleassignments"):
            with pytest.raises(SharePointAccessDenied, match="unauthorized operation"):
                client.get_all(sd.FINANCE, path)


def test_a_group_that_hides_its_members_is_unknown_not_empty(db, two_tenants):
    """One hidden group makes SharePoint refuse every group's members at once: they're read group by group, and
    only the hidden one goes unread. A site whose owners group is the hidden one isn't a site with no owner, and
    isn't one checked for guests either."""
    alpha, _ = two_tenants
    rest = json.loads(json.dumps(sd.SP_REST))
    rest[sd.OLD]["/web/sitegroups"][0]["OnlyAllowMembersViewMembership"] = True
    asked = _collect_rest(db, alpha, rest, "tenant_profile", "users", "groups", "site_permissions", "site_access")
    assert asked.count("SharePoint /web/sitegroups/getbyid({group})/users") == 2  # Old Projects' two, not Finance's
    snap = _snap(db, alpha)
    old = next(s for s in snap.objects("site_permissions", "site") if s["_id"] == "site-old")
    assert [(g["name"], g["members"] is None, g["memberCount"]) for g in old["groups"]] == [
        ("Old Projects Owners", True, None),
        ("Old Projects Members", False, 1),
    ]
    results = {r.key: r for r in evaluate(snap)}
    access = next(s for s in snap.objects("site_access", "site") if s["_id"] == "site-old")
    assert access["ownerSource"] is None and access["ownerCount"] is None and access["sharePointRead"]
    assert "site-old" not in {f.object_id for f in results["site_owners"].findings}
    assert results["site_guest_full_control"].status == "fail"  # Dan, on Finance

    report = _report(db, alpha)
    tile = next(t for t in report.tiles if t.label == "Groups hiding their members")
    assert tile.value == 1
    row = next(r for r in _rows(_section(report, "SharePoint groups")) if r[1] == "Old Projects Owners")
    assert row[2:5] == ["Owners", "Hidden by the group", "Unknown"]
    site_access = data_reports.build(db, store.get_tenant(db, alpha), "site-access")
    assert any("may have more owners than can be counted" in n for n in site_access.notes)
    assert not any(str(r[0]) == "Old Projects" for r in _section(site_access, "Sites needing an owner").rows)


def test_a_hidden_group_answered_with_nobody_is_still_unknown():
    """SharePoint may leave a hidden group's members out rather than refuse: nobody isn't believed either."""
    rows = [{**sd.SP_REST[sd.OLD]["/web/sitegroups"][0], "OnlyAllowMembersViewMembership": True, "Users": []}]
    (group,) = sp.SitePermissions._groups(lambda path, params: rows, None, sp._Budget(), {3: "owners"})
    assert group["members"] is None and group["memberCount"] is None


def _open(db, tenant_id, rule):
    return {
        row["object_id"]
        for row in db.execute(
            "SELECT object_id FROM findings WHERE tenant_id = ? AND rule_key = ? AND resolved_at IS NULL",
            (tenant_id, rule),
        )
    }


def test_findings_wait_for_a_site_that_cant_be_read_and_clear_for_one_thats_gone(db, two_tenants):
    """A site whose owners group became hidden, or that SharePoint refused, hasn't been fixed: its findings stay
    open. Once owners can be read again, a finding on a site that's no longer collected (deleted, or one of
    Microsoft's own such as /search) clears instead of staying open for good."""
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    findings.sync(db, store.get_tenant(db, alpha))
    guest, owners = "site_guest_full_control", "site_owners"
    dan = "site-fin|dan@contractor.com"
    assert _open(db, alpha, guest) == {dan} and _open(db, alpha, owners) == {"site-old"}
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " SELECT tenant_id, rule_key, 'site-search', severity, 'Search', detail, first_seen, last_seen"
        " FROM findings WHERE tenant_id = ? AND rule_key = ?",
        (alpha, owners),
    )
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " SELECT tenant_id, rule_key, 'site-gone|dan@contractor.com', severity, subject, detail, first_seen, last_seen"
        " FROM findings WHERE tenant_id = ? AND rule_key = ?",
        (alpha, guest),
    )
    db.commit()
    rest = json.loads(json.dumps(sd.SP_REST))
    rest[sd.FINANCE]["/web/sitegroups"][0]["OnlyAllowMembersViewMembership"] = True
    _collect_rest(db, alpha, rest, "site_permissions", "site_access")
    findings.sync(db, store.get_tenant(db, alpha))
    assert _open(db, alpha, guest) == {dan}  # Finance's owners are hidden now; the site that's gone is cleared
    assert _open(db, alpha, owners) == {"site-old"}

    _collect_answering(db, alpha, {sd.FINANCE: 403})
    assert _status(db, alpha)["unread"] == ["site-fin"]
    findings.sync(db, store.get_tenant(db, alpha))
    assert _open(db, alpha, guest) == {dan}

    _collect_rest(db, alpha, {**sd.SP_REST, sd.FINANCE: {**sd.SP_REST[sd.FINANCE], "/web/sitegroups": []}}, SP)
    findings.sync(db, store.get_tenant(db, alpha))
    assert _open(db, alpha, guest) == set()  # read again, and Dan is out of the group


def test_guest_check_says_which_sites_it_couldnt_check():
    def result(*sites):
        class Stored:
            def objects(self, collector, kind):
                rows = {"permissions_status": [{"available": True, "sites": len(sites)}], "site": list(sites)}
                return rows.get(kind) if collector == "site_permissions" else None

        return site_guest_full_control(Stored(), datetime.now(UTC))

    def site(n, members):
        return {"_id": f"s{n}", "name": f"Site {n}", "groups": [{"name": "O", "role": "owners", "members": members}]}

    ann = {"kind": "person", "id": "ann@x.com"}
    status, summary, *_ = result(site(1, [ann]), site(2, None))
    assert status == "pass" and summary == (
        "1 site checked; no guest is in an owners group. The owners group of 1 other site hides its members"
    )
    assert result(site(1, None), site(2, None))[0] == "unavailable"


def test_a_guest_owning_the_microsoft_365_group_counts_the_same_everywhere():
    """The group's owners are in the site's owners group, so a guest among them has full control: in the check,
    and in the report's figure and the rows it opens."""
    owners = [{"upn": "ann@x.com"}, {"upn": "pat_supplier.com#ext#@x.onmicrosoft.com"}]
    data = {
        ("site_permissions", "permissions_status"): [{"available": True, "sites": 1}],
        ("site_permissions", "site"): [
            {
                "_id": "s1",
                "name": "Finance",
                "groups": [
                    {"name": "O", "role": "owners", "members": [{"kind": "group_owners", "id": "g1", "name": "Sales"}]}
                ],
            }
        ],
        ("groups", "group"): [{"_id": "g1", "displayName": "Sales", "examined": True, "owners": owners}],
    }

    class Stored:
        tenant = {"id": 1, "name": "Alpha Ltd"}
        pictures = {}  # nothing was read since the night

        def objects(self, collector, kind):
            return data.get((collector, kind))

        def history(self, key, since):
            return []

    now = datetime.now(UTC)
    status, summary, findings, *_ = site_guest_full_control(Stored(), now)
    assert status == "fail" and [f.object_id for f in findings] == ["s1|pat@supplier.com"]
    report = DataReport("site-permissions", "Site permissions", "", Stored.tenant, now)
    site_permissions_report(Stored(), now, report)
    assert next(t for t in report.tiles if t.label == "Guests in an owners group").value == 1
    assert _rows(_section(report, "Access by person"))[0] == ["pat@supplier.com", "Yes", "1", "Owners", "Finance"]


def test_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert report.unavailable is None
    tiles = {t.label: (t.value, t.tone) for t in report.tiles}
    assert tiles == {
        "Guests in an owners group": (1, "bad"),
        "Guests in any group": (2, "warn"),
        "Sites open to everyone": (2, "warn"),
        "Lists and libraries with their own permissions": (2, None),
        "Sites": (2, None),
    }
    assert any("read-only" in n and "Site access" in n for n in report.notes)  # what it can't show, and where to look

    access = _section(report, "Who has access to each site")
    fin = [r[1:] for r in _rows(access) if r[0] == "Finance"]
    assert fin == [
        ["Owners of Sales", "Microsoft 365 group owners", "Sales Owners", "Owners", "No"],
        ["dan@contractor.com", "Guest", "Sales Owners", "Owners", "Yes"],
        ["Members of Sales", "Microsoft 365 group", "Sales Members", "Members", "No"],
        ["pat@supplier.com", "Guest", "Sales Members", "Members", "Yes"],
        ["Everyone except external users", "Everyone", "Sales Visitors", "Visitors", "No"],
        ["eve@x.com", "Person", "Board pack readers", "Other group", "No"],
    ]
    assert access.flags[:6] == [None, "high", None, "low", "low", None]
    assert access.rows[0][0].safe_href == sd.FINANCE

    groups = _section(report, "SharePoint groups")
    assert [r[1:5] for r in _rows(groups) if r[0] == "Finance"] == [
        ["Sales Owners", "Owners", "2", "dan@contractor.com"],
        ["Sales Members", "Members", "2", "pat@supplier.com"],
        ["Sales Visitors", "Visitors", "1", "None"],
        ["Board pack readers", "Other group", "1", "None"],
    ]
    lists = _section(report, "Lists and libraries with their own permissions")
    assert _rows(lists) == [["Finance", "Board pack", "Library", "12"], ["Finance", "Expenses", "List", "230"]]
    assert lists.drifts == ("Items",)
    assert _rows(_section(report, "Subsites with their own permissions")) == [["Finance", "Archive"]]

    people = _section(report, "Access by person")
    rows = _rows(people)
    assert rows[:2] == [
        ["dan@contractor.com", "Yes", "1", "Owners", "Finance"],
        ["pat@supplier.com", "Yes", "1", "Members", "Finance"],
    ]  # guests first
    assert ["bob@x.com", "No", "1", "Owners", "Old Projects"] in rows
    assert people.flags[:2] == ["high", "low"]


def test_report_before_collection(db, two_tenants):
    _, bravo = two_tenants
    assert "yet" in _report(db, bravo).unavailable


def test_page_and_exports(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/site-permissions")
    assert page.status_code == 200
    text = page.get_data(as_text=True)
    assert 'class="tiles"' in text and "Guests in an owners group" in text and "Board pack readers" in text
    wb = load_workbook(io.BytesIO(client.get(f"/tenants/{alpha}/data/site-permissions.xlsx").data))
    assert "Access by person" in wb.sheetnames
    assert client.get(f"/tenants/{bravo}/data/site-permissions").status_code == 200  # the empty state renders


def test_lists_and_subsites_that_werent_read_are_never_none(db, two_tenants):
    alpha, _ = two_tenants
    lists, subsites = "Lists and libraries with their own permissions", "Subsites with their own permissions"
    seed_tenant(db, alpha)
    run = store.latest_run(db, alpha, "site_permissions")["id"]
    stored.unpack(db, "site")
    rows = db.execute("SELECT rowid AS id, data FROM objects WHERE run_id = ? AND kind = 'site'", (run,)).fetchall()

    def without(sites) -> object:
        """The report when SharePoint wouldn't list what's in ``sites``."""
        unread = {"lists": [], "listCount": None, "uniqueListCount": None, "subsites": [], "subsiteCount": None}
        for r in sites:
            data = json.dumps({**json.loads(r["data"]), **unread})
            db.execute("UPDATE objects SET data = ? WHERE rowid = ?", (data, r["id"]))
        return _report(db, alpha)

    some = without(rows[:1])
    tile = next(t for t in some.tiles if t.label == lists)
    assert str(tile.value).startswith("At least") and tile.foot == "1 site couldn't be read"
    everything = without(rows)
    tile = next(t for t in everything.tiles if t.label == lists)
    assert tile.value == "Not read" and tile.foot == "2 sites couldn't be read"
    for title in (lists, subsites):
        assert _section(everything, title).empty == "Couldn't be read; see the notes above."
    assert [n for n in everything.notes if "2 sites" in n] == [
        f"The {what} of 2 sites couldn't be read; see the Site permissions collection's log."
        for what in ("lists and libraries", "subsites")
    ]
