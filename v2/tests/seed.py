"""Run every collector for a tenant against recorded-style Graph responses."""

import json
import re
from unittest.mock import patch
from urllib.parse import parse_qs, unquote, urlencode, urlsplit, urlunsplit

import requests
import responses

from officesentry import store
from officesentry.collectors import core
from officesentry.exchange import EXCHANGE_ROOT, ExchangeClient
from officesentry.graph import GRAPH_ROOT, GraphClient
from officesentry.purview import PURVIEW_ROOT
from officesentry.worker import execute_run
from tests import adminactivitydata as ad
from tests import adminroutesdata, computerappsdata, intuneappsdata
from tests import agentdata as agd
from tests import autopilotdata as apd
from tests import baselinedata as bsd
from tests import cloudpcdata as cpd
from tests import deadlinesdata as dld
from tests import devicedata as dd
from tests import exchangedata as xd
from tests import graphdata as gd
from tests import groupdata as grp
from tests import hybriddata as hd
from tests import identitydata as idd
from tests import intunedata as idata
from tests import laptopdata as lap
from tests import licencedata as ld
from tests import phishingdata as phd
from tests import phonedata as pnd
from tests import securitydata as sec
from tests import tenantsettingsdata as tsd
from tests import trustdata as trust
from tests import weaknessdata as wkd
from tests.sharepoint_data import mock_sharepoint
from tests.teamsdata import mock_teams
from tests.test_collectors import SKUS, USERS
from tests.usagedata import mock_usage

V1 = f"{GRAPH_ROOT}/v1.0"
BETA = f"{GRAPH_ROOT}/beta"

# Microsoft answers a list a page at a time (100 to 999 items, by endpoint) with an ``@odata.nextLink`` to
# the next page, and so does the seed: every list here is cut into pages this small, so a collector that
# reads one page and stops, or an Exchange call that ignores its next link, loses most of the seed and the
# tests that count it fail. Hand-built logs in the collector tests still cover the odd shapes of paging
# (an empty last page, a delta token, a budget running out).
PAGE = 2


def _page(request) -> int:
    """Where the page a request asks for starts: the ``$skiptoken`` the previous page's link carried."""
    return int(parse_qs(urlsplit(request.url).query).get("$skiptoken", ["0"])[0])


def page_of(url: str, items: list, start: int, **extra) -> dict:
    """One page of ``items`` from ``start``, with the link to the next while there is one: the request's own
    URL (its ``$select``, ``$filter`` and ``$top`` kept, as Microsoft keeps them) with the next skip token.
    ``extra`` is anything else the body carries on every page (a delta link, an ``@odata.context``)."""
    body = {**extra, "value": items[start : start + PAGE]}
    if start + PAGE < len(items):
        parts = urlsplit(url)
        query = [(k, v) for k, v in parse_qs(parts.query).items() if k != "$skiptoken"]
        query = [(k, v[0]) for k, v in query] + [("$skiptoken", str(start + PAGE))]
        body["@odata.nextLink"] = urlunsplit(parts._replace(query=urlencode(query, safe="$,")))
    return body


def paged(rsps, url: str, items: list, **extra) -> None:
    """Mock ``url`` answering ``items`` in pages (``PAGE`` a time), as ``rsps.get(url, json={"value": items})``
    would in one go, whatever query the request carries."""
    items = list(items)

    def callback(request):
        return 200, {}, json.dumps(page_of(request.url, items, _page(request), **extra))

    rsps.add_callback(responses.GET, url, callback=callback, content_type="application/json")


def listed(rsps, kind: str, items: list) -> None:
    """``/users``, ``/groups`` or ``/contacts``: all of them, or those with a sync clash when that's the ``$filter``."""
    items = list(items)

    def callback(request):
        asked = parse_qs(urlsplit(request.url).query).get("$filter", [""])[0]
        found = hd.CLASHES[kind] if "onPremisesProvisioningErrors" in asked else items
        return 200, {}, json.dumps(page_of(request.url, found, _page(request)))

    rsps.add_callback(responses.GET, f"{V1}/{kind}", callback=callback, content_type="application/json")


def exchange_callback(data):
    def callback(request):
        body = json.loads(request.body)["CmdletInput"]
        name, params = body["CmdletName"], body.get("Parameters") or {}
        # Answers from the same command about something else: deleted mailboxes, or archives.
        for switch in ("InactiveMailboxOnly", "SoftDeletedMailbox", "Archive"):
            if params.get(switch):
                name = f"{name} -{switch}"
        result = data.get(name, [])
        if callable(result):  # answers from the parameters, as Microsoft would
            result = result(params)
        if isinstance(result, dict):  # keyed by Identity (or Mailbox)
            result = result.get(params.get("Identity") or params.get("Mailbox"), [])
        if isinstance(result, tuple):  # (status, error body)
            return result[0], {}, json.dumps(result[1])
        return 200, {}, json.dumps(page_of(request.url, list(result), _page(request)))

    return callback


def mock_exchange(rsps, data=None):
    rsps.add_callback(
        responses.POST,
        re.compile(rf"({re.escape(EXCHANGE_ROOT)}|{re.escape(PURVIEW_ROOT)})" + r"/adminapi/beta/[^/]+/InvokeCommand"),
        callback=exchange_callback(gd.EXCHANGE if data is None else data),
        content_type="application/json",
    )


def _filter(request, field: str) -> str | None:
    """The value in a ``$filter=<field> eq '<value>'`` query, if there is one."""
    found = re.search(field + r" eq '([^']*)'", parse_qs(urlsplit(request.url).query).get("$filter", [""])[0])
    return found.group(1) if found else None


# One service principal by ID, but not a list cast to a kind of them (``mock_agents``), which would match too.
NOT_A_CAST = r"/servicePrincipals/(?!microsoft\.graph\.)"


def mock_our_app(rsps, *, found=True, missing=(), roles=None):
    """Office Sentry's own app in the tenant, for the connection collector: by default every permission is
    granted and it holds Global Reader. ``roles`` replaces its directory role assignments."""
    our_roles = gd.OUR_ROLE_ASSIGNMENTS if roles is None else roles

    def principals(request):  # /servicePrincipals, or one app by appId
        app_id = _filter(request, "appId")
        if app_id is None:
            return 200, {}, json.dumps({"value": gd.SERVICE_PRINCIPALS})
        every = gd.SERVICE_PRINCIPALS + ([gd.OUR_SP] if found else [])
        return 200, {}, json.dumps({"value": [sp for sp in every if sp["appId"] == app_id]})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/servicePrincipals(\?.*)?$"),
        callback=principals,
        content_type="application/json",
    )

    def assignments(request):  # an (HTTP status, body) answer in place of the list fails that read
        sid = request.path_url.split("/")[3]
        ours = {gd.OUR_SP["id"]: gd.our_assignments(missing)}
        found = {**gd.APP_ROLE_ASSIGNMENTS, **agd.ASSIGNMENTS, **ours}.get(sid, [])
        if isinstance(found, tuple):
            return found[0], {}, json.dumps(found[1])
        return 200, {}, json.dumps({"value": found})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + NOT_A_CAST + r"[^/?]+/appRoleAssignments"),
        callback=assignments,
        content_type="application/json",
    )

    # The groups and directory roles it's a member of: none. A role it holds itself is in the assignments below.
    rsps.get(f"{V1}/servicePrincipals/{gd.OUR_SP['id']}/transitiveMemberOf", json={"value": []})

    def resource(request):  # a resource app's roles, e.g. Microsoft Graph's permissions
        sid = request.path_url.split("?")[0].split("/")[3]
        return 200, {}, json.dumps(gd.RESOURCE_APP_ROLES.get(sid, gd.GRAPH_APP_ROLES))

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + NOT_A_CAST + r"[^/?]+(\?.*)?$"),
        callback=resource,
        content_type="application/json",
    )

    def role_assignments(request):  # every directory role assignment, or one principal's
        principal = _filter(request, "principalId")
        if principal is None:
            return 200, {}, json.dumps({"value": gd.ROLE_ASSIGNMENTS})
        return (
            200,
            {},
            json.dumps({"value": [a for a in gd.ROLE_ASSIGNMENTS + our_roles if a["principalId"] == principal]}),
        )

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/roleManagement/directory/roleAssignments(\?.*)?$"),
        callback=role_assignments,
        content_type="application/json",
    )


def mock_phase4(
    rsps, *, exchange=None, inbox_rules=None, sharepoint=None, auth_policy=None, our_app=None, auto_replies=None
):
    rsps.get(f"{V1}/policies/authorizationPolicy", json=gd.AUTHORIZATION_POLICY if auth_policy is None else auth_policy)
    rsps.get(
        f"{V1}/admin/sharepoint/settings",
        json={
            "isLegacyAuthProtocolsEnabled": bsd.LEGACY_SHAREPOINT,
            **(gd.SHAREPOINT_SETTINGS if sharepoint is None else sharepoint),
        },
    )
    paged(rsps, f"{V1}/oauth2PermissionGrants", gd.DELEGATED_GRANTS)
    paged(rsps, f"{V1}/applications", gd.APPLICATIONS)
    mock_our_app(rsps, **(our_app or {}))

    rules = gd.INBOX_RULES if inbox_rules is None else inbox_rules

    def messages(request):
        uid = request.path_url.split("/")[3]
        return 200, {}, json.dumps({"value": rules.get(uid, [])})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/users/[^/]+/mailFolders/inbox/messageRules"),
        callback=messages,
        content_type="application/json",
    )
    paged(rsps, f"{V1}/auditLogs/signIns", gd.LEGACY_SIGNINS)
    xd.mock_auto_replies(rsps, auto_replies)
    if exchange is not False:
        mock_exchange(rsps, exchange)


def mock_tenant(
    rsps,
    *,
    users=USERS,
    skus=SKUS,
    ca=None,
    defaults=False,
    registration=None,
    sharepoint_kw=None,
    secure_scores=None,
    per_user=None,
    usage_kw=None,
    signins=None,
    auth_methods_policy=None,
    subscriptions=None,
    groups=None,
    deleted_users=None,
    deleted_groups=None,
    risky_users=None,
    risk_detections=None,
    access_reviews=None,
    app_sign_ins=None,
    audits=None,
    admin_units=None,
    teams_kw=None,
    intune_kw=None,
    recovery_keys=None,
    laps=None,
    security_kw=None,
    locations=None,
    cross_tenant=None,
    partners=None,
    detected_apps=None,
    intune_apps_kw=None,
    computer_apps_kw=None,
    on_devices=None,
    agents_kw=None,
    autopilot_kw=None,
    cloud_pcs_kw=None,
    admin_apps_kw=None,
    laptops_kw=None,
    deadlines_kw=None,
    phishing_kw=None,
    weaknesses_kw=None,
    phones_kw=None,
    calls_kw=None,
    baseline_kw=None,
    **phase4,
):
    paged(rsps, f"{V1}/organization", [gd.ORGANIZATION])
    paged(rsps, f"{V1}/subscribedSkus", skus)
    paged(rsps, f"{V1}/directory/subscriptions", ld.SUBSCRIPTIONS if subscriptions is None else subscriptions)
    listed(rsps, "users", users)
    listed(rsps, "contacts", [])
    paged(rsps, f"{V1}/roleManagement/directory/roleDefinitions", gd.ROLE_DEFINITIONS)
    paged(rsps, f"{V1}/roleManagement/directory/roleEligibilitySchedules", gd.ROLE_ELIGIBILITY)
    rsps.get(f"{V1}/policies/identitySecurityDefaultsEnforcementPolicy", json={"isEnabled": defaults})
    paged(rsps, f"{V1}/identity/conditionalAccess/policies", [gd.CA_MFA_ALL, gd.CA_REPORT_ONLY] if ca is None else ca)
    paged(
        rsps,
        f"{V1}/identity/conditionalAccess/namedLocations",
        trust.NAMED_LOCATIONS if locations is None else locations,
    )
    paged(
        rsps,
        f"{V1}/reports/authenticationMethods/userRegistrationDetails",
        gd.REGISTRATION_DETAILS if registration is None else registration,
    )
    rsps.get(
        f"{V1}/policies/authenticationMethodsPolicy",
        json=gd.AUTH_METHODS_POLICY if auth_methods_policy is None else auth_methods_policy,
    )
    scores = gd.SECURE_SCORES if secure_scores is None else secure_scores
    paged(rsps, f"{V1}/security/secureScores", scores)
    paged(rsps, f"{V1}/security/secureScoreControlProfiles", gd.SECURE_SCORE_PROFILES)
    states = gd.PER_USER_MFA if per_user is None else per_user

    def requirements(request):
        return 200, {}, json.dumps({"perUserMfaState": states.get(request.path_url.split("/")[3], "disabled")})

    rsps.add_callback(
        responses.GET,
        re.compile(
            re.escape(f"{GRAPH_ROOT}/beta") + r"/users/[^/]+/authentication/"
            r"requirements"
        ),
        callback=requirements,
        content_type="application/json",
    )
    rsps.get(re.compile(re.escape(V1) + r"/users/[^/]+/authentication/methods"), json={"value": []})

    def group(request):  # its name, or everyone in it; a group no fixture names is Conditional Access's exclusion
        gid, *members = request.path_url.split("?")[0].split("/")[3:]
        if members:
            people = idd.GROUP_PEOPLE.get(gid, [{"@odata.type": "#microsoft.graph.user", "id": "u4"}])
            return 200, {}, json.dumps({"value": people})
        return 200, {}, json.dumps({"displayName": idd.GROUP_NAMES.get(gid, "Break glass")})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/groups/[^/?]+(/transitiveMembers)?(\?.*)?$"),
        callback=group,
        content_type="application/json",
    )
    paged(rsps, f"{V1}/devices", dd.ENTRA_DEVICES)
    paged(rsps, f"{V1}/deviceManagement/managedDevices", dd.MANAGED_DEVICES)
    mock_compliance_reasons(rsps)
    paged(rsps, f"{V1}/deviceManagement/detectedApps", trust.DETECTED_APPS if detected_apps is None else detected_apps)
    for app, found in (on_devices or {}).items():  # which devices have it, asked for AI tools; a number: an error
        url = f"{V1}/deviceManagement/detectedApps/{app}/managedDevices"
        if isinstance(found, int):
            rsps.add(responses.GET, url, status=found, json={"error": {"code": "Forbidden", "message": "No"}})
        else:
            paged(rsps, url, found)
    paged(
        rsps,
        f"{V1}/informationProtection/bitlocker/recoveryKeys",
        dd.RECOVERY_KEYS if recovery_keys is None else recovery_keys,
    )
    paged(rsps, f"{V1}/directory/deviceLocalCredentials", dd.LAPS_BACKUPS if laps is None else laps)
    mock_intune(rsps, **(intune_kw or {}))
    intuneappsdata.mock(rsps, paged, **(intune_apps_kw or {}))
    computerappsdata.mock(rsps, **(computer_apps_kw or {}))
    mock_security(rsps, **(security_kw or {}))
    mock_group_eligibility(rsps, gd.GROUP_ELIGIBILITY)
    mock_group_eligibility(rsps, gd.GROUP_ASSIGNMENTS, "assignmentScheduleInstances")
    mock_intune_roles(rsps)
    mock_access_reviews(rsps, **(access_reviews or {}))
    listed(rsps, "groups", grp.GROUPS if groups is None else groups)

    def people(request):  # /v1.0/groups/<id>/owners or /members
        gid, kind = request.path_url.split("?")[0].split("/")[3:5]
        found = getattr(grp, kind.upper()).get(gid, [])
        if isinstance(found, int):  # the status Microsoft refuses this group with
            return found, {}, json.dumps({"error": {"code": "Refused", "message": "Refused"}})
        return 200, {}, json.dumps({"value": found})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/groups/[^/]+/(owners|members)"),
        callback=people,
        content_type="application/json",
    )
    paged(
        rsps,
        f"{V1}/directory/deletedItems/microsoft.graph.user",
        gd.DELETED_USERS if deleted_users is None else deleted_users,
    )
    paged(
        rsps,
        f"{V1}/directory/deletedItems/microsoft.graph.group",
        gd.DELETED_GROUPS if deleted_groups is None else deleted_groups,
    )
    paged(rsps, f"{V1}/directory/administrativeUnits", gd.ADMIN_UNITS if admin_units is None else admin_units)

    def unit_members(request):
        uid = request.path_url.split("?")[0].split("/")[4]
        return 200, {}, json.dumps(page_of(request.url, gd.ADMIN_UNIT_MEMBERS.get(uid, []), _page(request)))

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(V1) + r"/directory/administrativeUnits/[^/]+/members"),
        callback=unit_members,
        content_type="application/json",
    )
    paged(rsps, f"{V1}/groupSettings", grp.GROUP_SETTINGS)
    paged(rsps, f"{V1}/groupLifecyclePolicies", grp.LIFECYCLE_POLICIES)
    paged(rsps, f"{BETA}/organization", [gd.ORGANIZATION])
    paged(rsps, f"{V1}/domains", hd.DOMAINS)
    rsps.get(f"{V1}/policies/adminConsentRequestPolicy", json=tsd.ADMIN_CONSENT_POLICY)
    rsps.get(
        f"{V1}/policies/crossTenantAccessPolicy/default",
        json=trust.CROSS_TENANT_DEFAULT if cross_tenant is None else cross_tenant,
    )
    paged(rsps, f"{V1}/policies/crossTenantAccessPolicy/partners", trust.PARTNERS if partners is None else partners)
    paged(rsps, f"{V1}/auditLogs/directoryAudits", ad.DIRECTORY_AUDITS if audits is None else audits)
    # The whole sign-in log, legacy clients included: the legacy sign-in collector reads them from the stored
    # log once it covers 30 days (the /v1.0 query above is its fallback until then).
    paged(rsps, f"{BETA}/auditLogs/signIns", [*gd.SIGNINS, *gd.LEGACY_SIGNINS] if signins is None else signins)
    paged(
        rsps,
        f"{BETA}/reports/servicePrincipalSignInActivities",
        gd.APP_SIGN_INS if app_sign_ins is None else app_sign_ins,
    )
    paged(rsps, f"{V1}/identityProtection/riskyUsers", gd.RISKY_USERS if risky_users is None else risky_users)
    paged(rsps, idd.DETECTIONS_URL, idd.RISK_DETECTIONS if risk_detections is None else risk_detections)
    mock_phase4(rsps, **phase4)
    mock_sharepoint(rsps, **(sharepoint_kw or {}))
    mock_usage(rsps, **(usage_kw or {}))
    mock_teams(rsps, **(teams_kw or {}))
    mock_agents(rsps, **(agents_kw or {}))
    mock_autopilot(rsps, **(autopilot_kw or {}))
    bsd.mock_baseline(rsps, **(baseline_kw or {}))
    mock_cloud_pcs(rsps, **(cloud_pcs_kw or {}))
    adminroutesdata.mock_admin_apps(rsps, **(admin_apps_kw or {}))
    mock_phone_numbers(rsps, **(phones_kw or {}))
    mock_phone_calls(rsps, **(calls_kw or {}))
    lap.mock_laptops(rsps, **(laptops_kw or {}))
    dld.mock_deadlines(rsps, **(deadlines_kw or {}))
    mock_phishing(rsps, **(phishing_kw or {}))
    wkd.mock_weaknesses(rsps, **(weaknesses_kw or {}))


def mock_security(rsps, *, alerts=None, incidents=None, health=None, issues=None, messages=None, status=None) -> None:
    """Defender's alerts and incidents, and Microsoft 365 service health and message centre posts
    (``securitydata``). ``status`` maps a list's URL to an (HTTP status, body) answer instead."""
    status = status or {}
    for url, given, default in (
        (sec.ALERTS_URL, alerts, sec.ALERTS),
        (sec.INCIDENTS_URL, incidents, sec.INCIDENTS),
        (sec.HEALTH_URL, health, sec.HEALTH),
        (sec.ISSUES_URL, issues, sec.ISSUES),
        (sec.MESSAGES_URL, messages, sec.MESSAGES),
    ):
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            paged(rsps, url, default if given is None else given)


def mock_agents(rsps, *, agents=None, status=None) -> None:
    """The AI agents with their own identity (``agentdata``); their permissions are answered by
    ``mock_our_app``. ``status`` is an (HTTP status, body) answer instead, as before the client approves."""
    if status:
        rsps.get(agd.AGENTS_URL, status=status[0], json=status[1])
    else:
        paged(rsps, agd.AGENTS_URL, agd.AGENTS if agents is None else agents)


def mock_autopilot(rsps, *, computers=None, policies=None, notices=None, assignments=None, status=None) -> None:
    """Autopilot computers, and enrolment restrictions in beta and v1.0 (``autopilotdata``). ``status`` maps a
    list's URL to an (HTTP status, body) answer instead. The notices sent when a device is enrolled are in the same
    list (``baselinedata``)."""
    status = status or {}
    bsd.mock_notices(rsps, assignments)
    beta = apd.POLICIES if policies is None else policies
    for url, items in (
        (apd.COMPUTERS_URL, apd.COMPUTERS if computers is None else computers),
        (apd.POLICIES_URL, [*beta, *(bsd.NOTICES if notices is None else notices)]),
        (apd.POLICIES_V1_URL, [apd.as_v1(p) for p in beta]),
    ):
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            paged(rsps, url, items)


def mock_cloud_pcs(rsps, *, cloud_pcs=None, status=None, v1_status=None) -> None:
    """Windows 365 Cloud PCs in beta, and v1.0's shorter list (``cloudpcdata``). ``status`` and ``v1_status`` are
    an (HTTP status, body) answer instead."""
    pcs = cpd.CLOUD_PCS if cloud_pcs is None else cloud_pcs
    short = [{k: v for k, v in p.items() if k not in cpd.BETA_ONLY} for p in pcs]
    for url, items, answer in ((cpd.URL, pcs, status), (cpd.V1_URL, short, v1_status)):
        if answer:
            rsps.get(url, status=answer[0], json=answer[1])
        else:
            paged(rsps, url, items)


def mock_phone_numbers(rsps, *, numbers=None, status=None, link=False) -> None:
    """Teams phone numbers (``phonedata``), a page at a time by ``$skip`` as Microsoft documents them, or with a next
    link (``link``). ``status`` is an (HTTP status, body) answer instead."""
    numbers = pnd.NUMBERS if numbers is None else numbers
    if status:
        rsps.get(pnd.URL, status=status[0], json=status[1])
    elif link:
        paged(rsps, pnd.URL, numbers)
    else:

        def callback(request):
            start = int(parse_qs(urlsplit(request.url).query).get("$skip", ["0"])[0])
            return 200, {}, json.dumps({"value": numbers[start : start + PAGE]})

        rsps.add_callback(responses.GET, pnd.URL, callback=callback, content_type="application/json")


def mock_phone_calls(rsps, *, calls=None, direct=None, status=None, asked=None) -> None:
    """The two call logs (``phonedata``): the calls that started in the days asked for, in pages. ``status`` is an
    (HTTP status, body) answer instead; each request's address is added to ``asked``."""
    logs = {
        "getPstnCalls": pnd.calls() if calls is None else calls,
        "getDirectRoutingCalls": pnd.direct_calls() if direct is None else direct,
    }

    def callback(request):
        if asked is not None:
            asked.append(request.url)
        if status:
            return status[0], {}, json.dumps(status[1])
        log, first, last = pnd.ASKED.search(unquote(request.url)).groups()
        # The last day is one of those wanted in the first log, and the day after them in the second.
        rows = [c for c in logs[log] if first <= c["startDateTime"][:10] <= last]
        if log == "getDirectRoutingCalls":
            rows = [c for c in rows if c["startDateTime"][:10] < last]
        return 200, {}, json.dumps(page_of(request.url, rows, _page(request)))

    rsps.add_callback(responses.GET, pnd.CALLS_URL, callback=callback, content_type="application/json")


def mock_phishing(rsps, *, simulations=None, repeat=None, training=None, status=None) -> None:
    """Attack simulation training (``phishingdata``): the simulations, each one's results (its ``RESULTS``), the
    repeat offenders and everyone's training. ``status`` maps a list's URL to an (HTTP status, body) answer."""
    status = status or {}
    simulations = phd.SIMULATIONS if simulations is None else simulations
    lists = [
        (phd.SIMULATIONS_URL, simulations),
        (phd.REPEAT_URL, phd.REPEAT if repeat is None else repeat),
        (phd.TRAINING_URL, phd.TRAINING if training is None else training),
        *((phd.results_url(s["id"]), phd.RESULTS.get(s["id"], [])) for s in simulations),
    ]
    for url, items in lists:
        if url in status:
            rsps.get(url, status=status[url][0], json=status[url][1])
        else:
            paged(rsps, url, items)


SETTING_STATES = f"{V1}/deviceManagement/deviceCompliancePolicySettingStateSummaries"


def mock_compliance_reasons(rsps, fails=None, managed=None, status=None, settings_status=None, filters=True) -> None:
    """Which compliance settings devices fail (``devicedata.COMPLIANCE_FAILS``). ``status`` is an (HTTP status, body)
    answer to the list of settings, ``settings_status`` one for each setting, by its ID; without ``filters``
    Microsoft refuses the filter on a setting's devices."""
    fails = dd.COMPLIANCE_FAILS if fails is None else fails
    managed = dd.MANAGED_DEVICES if managed is None else managed
    if status:
        rsps.get(SETTING_STATES, status=status[0], json=status[1])
        return
    paged(rsps, SETTING_STATES, dd.compliance_settings(fails))

    def callback(request):
        parts = urlsplit(request.url)
        setting = unquote(parts.path.split("/")[-2])
        if setting in (settings_status or {}):
            code, body = settings_status[setting]
            return code, {}, json.dumps(body)
        asked = parse_qs(parts.query).get("$filter")
        if asked and not filters:
            return 400, {}, json.dumps({"error": {"code": "BadRequest", "message": "Filter isn't supported"}})
        rows = [s for s in dd.compliance_states(setting, fails, managed) if not asked or s["state"] != "compliant"]
        return 200, {}, json.dumps(page_of(request.url, rows, _page(request)))

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(SETTING_STATES) + r"/[^/?]+/deviceComplianceSettingStates(\?.*)?$"),
        callback=callback,
        content_type="application/json",
    )


def mock_intune(rsps, *, compliance=None, configurations=None, settings=None, ios=None, android=None, status=None):
    """Intune's policy lists (``intunedata``). ``status`` maps a list's last path segment
    (``deviceCompliancePolicies``) to an (HTTP status, body) answer instead, as Microsoft gives one before the
    client approves the permission or without an Intune licence."""
    status = status or {}
    given = {
        f"{V1}/deviceManagement/deviceCompliancePolicies": (compliance, idata.COMPLIANCE_POLICIES),
        f"{V1}/deviceManagement/deviceConfigurations": (configurations, idata.CONFIGURATIONS),
        f"{BETA}/deviceManagement/configurationPolicies": (settings, idata.SETTINGS_POLICIES),
        f"{V1}/deviceAppManagement/iosManagedAppProtections": (ios, idata.IOS_APP_PROTECTION),
        f"{V1}/deviceAppManagement/androidManagedAppProtections": (android, idata.ANDROID_APP_PROTECTION),
    }
    for url, (items, seeded) in given.items():
        answer = status.get(url.rsplit("/", 1)[-1])
        if answer:
            rsps.get(url, status=answer[0], json=answer[1])
        else:
            paged(rsps, url, seeded if items is None else items)


def mock_access_reviews(rsps, reviews=None, rounds=None, decisions=None) -> None:
    """Access reviews, the times each ran and each time's decisions. ``decisions`` maps a round to its list, or
    to an (HTTP status, body) answer."""
    ran = idd.REVIEW_ROUNDS if rounds is None else rounds
    made = idd.REVIEW_DECISIONS if decisions is None else decisions
    paged(rsps, idd.REVIEWS_URL, idd.ACCESS_REVIEWS if reviews is None else reviews)

    def callback(request):
        parts = request.path_url.split("?")[0].split("/")[5:]
        found = made.get(parts[2], []) if len(parts) > 2 else ran.get(parts[0], [])
        if isinstance(found, tuple):
            return found[0], {}, json.dumps(found[1])
        return 200, {}, json.dumps(page_of(request.url, found, _page(request)))

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(idd.REVIEWS_URL) + r"/[^/?]+/instances"),
        callback=callback,
        content_type="application/json",
    )


def mock_intune_roles(rsps, roles=None, assignments=None, by_role=None) -> None:
    """Intune's own admin roles, who they're given to, and which assignments Microsoft lists under each role."""
    given = idd.INTUNE_ASSIGNMENTS if assignments is None else assignments
    under = idd.INTUNE_ROLE_ASSIGNMENTS if by_role is None else by_role
    paged(rsps, idd.INTUNE_ROLES_URL, idd.INTUNE_ROLES if roles is None else roles)
    paged(rsps, idd.INTUNE_ASSIGNMENTS_URL, given)

    def callback(request):  # as Microsoft documents it: the assignment, without who holds it
        ids = under.get(request.path_url.split("/")[4], [])
        rows = [{k: a[k] for k in ("id", "displayName", "resourceScopes")} for a in given if a["id"] in ids]
        return 200, {}, json.dumps({"value": rows})

    rsps.add_callback(
        responses.GET,
        re.compile(re.escape(idd.INTUNE_ROLES_URL) + r"/[^/?]+/roleAssignments"),
        callback=callback,
        content_type="application/json",
    )


def mock_group_eligibility(rsps, by_group: dict[str, list[dict]], kind: str = "eligibilitySchedules") -> None:
    """PIM for groups: who can activate membership of each group (or, for ``assignmentScheduleInstances``, who
    is a member and until when), by the ``groupId`` in the ``$filter``."""

    def callback(request):
        group = parse_qs(urlsplit(request.url).query).get("$filter", ["''"])[0].split("'")[1]
        return 200, {}, json.dumps(page_of(request.url, by_group.get(group, []), _page(request)))

    rsps.add_callback(
        responses.GET,
        f"{V1}/identityGovernance/privilegedAccess/group/{kind}",
        callback=callback,
        content_type="application/json",
    )


def graph_factory(tenant, connection):
    """A Graph client that can also sign in to SharePoint, as one made from a certificate can."""
    return GraphClient(
        lambda: "t", sleep=lambda s: None, tenant=tenant["tenant_ref"], resource_tokens=lambda host: lambda: "t"
    )


def exchange_factory(tenant, connection):
    return ExchangeClient(tenant["tenant_ref"], lambda: "t", sleep=lambda s: None)


# An object whose display name is someone's or something's: people (and the manager inside a person),
# groups, devices, mailboxes and sites. Policies, roles, apps and settings keep theirs, since collectors
# and checks look some of those up by name.
NAMED_BY = {"userPrincipalName", "UserPrincipalName", "groupTypes", "deviceId", "webUrl", "PrimarySmtpAddress"}


def mark_names(data, mark: str) -> None:
    """Add ``mark`` to every person's, group's, device's, mailbox's and site's display name in a response."""
    if isinstance(data, dict):
        if NAMED_BY & data.keys():
            for key in ("displayName", "DisplayName"):
                if isinstance(data.get(key), str) and data[key]:
                    data[key] += f" {mark}"
        for value in data.values():
            mark_names(value, mark)
    elif isinstance(data, list):
        for value in data:
            mark_names(value, mark)


def _marking_session(mark: str) -> requests.Session:
    """A session whose responses carry ``mark`` in every display name, rewritten at the HTTP level, so
    the collectors read it as Microsoft's answer."""

    def rewrite(resp, **kwargs):
        if "json" not in resp.headers.get("content-type", "") or not resp.content:
            return
        data = resp.json()
        mark_names(data, mark)
        resp._content = json.dumps(data).encode()

    session = requests.Session()
    session.hooks["response"].append(rewrite)
    return session


def seed_tenant(db, tenant_id, dns=None, precompute=False, mark: str | None = None, **kwargs):
    """Collect every source for the tenant from ``graphdata``, as the worker would. The collection
    queues the tenant's precomputed rows; they're dropped unless ``precompute``, so tests of other
    background tasks see only their own. With ``mark``, every person, group, device, mailbox and site is
    named "<name> <mark>" (``mark_names``), so this tenant's data can be told from another's seeded from the
    same ``graphdata``."""
    session = _marking_session(mark) if mark else requests.Session()
    session.trust_env = False  # don't look for a proxy before each request: none of them leaves the test

    def factory(tenant, connection):  # can also sign in to SharePoint and Purview, as one made from a certificate can
        return GraphClient(
            lambda: "t",
            session=session,
            sleep=lambda s: None,
            tenant=tenant["tenant_ref"],
            resource_tokens=lambda host: lambda: "t",
        )

    def exchange(tenant, connection):
        return ExchangeClient(tenant["tenant_ref"], lambda: "t", session=session, sleep=lambda s: None)

    with (
        responses.RequestsMock(assert_all_requests_are_fired=False) as rsps,
        patch("officesentry.dnscheck.lookup", dns or gd.fake_dns),
    ):
        mock_tenant(rsps, **kwargs)
        for key in core():  # the audit log add-on's source is seeded by tests/auditdata.py
            store.enqueue_run(db, tenant_id, key)
        while (run := store.claim_next_run(db)) is not None:
            assert execute_run(db, run, factory, exchange) in ("succeeded", "partial"), run["collector"]
    if not precompute:
        db.execute("DELETE FROM tasks WHERE kind = 'precompute' AND status = 'queued'")
