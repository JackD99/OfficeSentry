"""Conditional Access in practice: what Microsoft is asked for, how each policy's results are stored and counted, the
catch-up over sign-ins stored before 2.13, and what the report says."""

import html
import io
import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlsplit

import pytest
import responses
from openpyxl import load_workbook

from officesentry import client_portal, events, policy_results, retention, roles, store
from officesentry.graph import GRAPH_ROOT, GraphClient
from officesentry.reports import data_reports
from officesentry.reports.registry import DECLARED
from officesentry.worker import execute_run
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_api import issue
from tests.test_roles import role_user, store_user

KEY = "ca-in-practice"
LOG = f"{GRAPH_ROOT}/beta/auditLogs/signIns"
NOW = datetime.now(UTC).replace(microsecond=0)

MFA_ALL = gd.CA_MFA_ALL
DEVICES = {
    "id": "dev",
    "displayName": "Managed devices only",
    "state": "enabledForReportingButNotEnforced",
    "conditions": {"users": {"includeUsers": ["All"]}, "applications": {"includeApplications": ["All"]}},
    "grantControls": {"operator": "OR", "builtInControls": ["compliantDevice"]},
}
ADMIN_MFA = gd.CA_REPORT_ONLY


def iso(when: datetime) -> str:
    return when.strftime("%Y-%m-%dT%H:%M:%SZ")


def signin(n, who="ann", code=0, *, days=1.0, app="Microsoft Teams", results=None, **kwargs):
    """A sign-in ``days`` ago. ``results`` is each policy's result by its id; None leaves the field out, as
    Microsoft does for an app that can't read policies."""
    row = gd._signin(
        n, iso(NOW - timedelta(days=days, minutes=n)), f"{who}@x.com", f"id-{who}", code, app=app, **kwargs
    )
    row["conditionalAccessStatus"] = "success" if code == 0 else "failure"
    if results is not None:
        row["appliedConditionalAccessPolicies"] = gd.applied(**results)
    return row


def without(rows):
    """The same sign-ins as a version before 2.13 stored them."""
    return [{k: v for k, v in r.items() if k != "appliedConditionalAccessPolicies"} for r in rows]


class Microsoft:
    """The sign-in log over HTTP, newest first and ``page`` to a page, with the fields asked for in ``$select``.
    ``policies=False`` leaves out which policies applied, as for an app without permission to read them."""

    def __init__(self, rows, page=1000, policies=True, fail=None):
        self.rows, self.page, self.policies, self.fail = rows, page, policies, fail
        self.requests = []

    def __enter__(self):
        self.mock = responses.RequestsMock(assert_all_requests_are_fired=False)
        self.mock.start()
        self.mock.add_callback(responses.GET, LOG, callback=self.answer, content_type="application/json")
        return self

    def __exit__(self, *exc):
        self.mock.stop(allow_assert=False)
        self.mock.reset()

    def answer(self, request):
        query = {k: v[0] for k, v in parse_qs(urlsplit(request.url).query).items()}
        self.requests.append((query, request.headers.get("Prefer")))
        fields = query["$select"].split(",")
        if self.fail and self.fail(fields):
            return 504, {}, json.dumps({"error": {"code": "GatewayTimeout", "message": "Request timed out"}})
        limits = [c.split(" ") for c in query["$filter"].split(" and ")]
        found = [
            r
            for r in sorted(self.rows, key=lambda r: r["createdDateTime"], reverse=True)
            if all(r["createdDateTime"] >= v if op == "ge" else r["createdDateTime"] <= v for _, op, v in limits)
        ]
        skip = int(query.get("$skiptoken", 0))
        told = request.headers.get("Prefer") == "include-unknown-enum-members"
        body = {"value": [self.seen(r, fields, told) for r in found[skip : skip + self.page]]}
        if skip + self.page < len(found):
            body["@odata.nextLink"] = (
                f"{LOG}?$filter={query['$filter']}&$select={query['$select']}&$skiptoken={skip + self.page}"
            )
        return 200, {}, json.dumps(body)

    def seen(self, row, fields, told):
        out = {k: v for k, v in row.items() if k in fields}
        if not self.policies:
            out.pop("appliedConditionalAccessPolicies", None)
        elif not told and "appliedConditionalAccessPolicies" in out:
            out["appliedConditionalAccessPolicies"] = [
                {**p, "result": "unknownFutureValue"} if p["result"].startswith("reportOnly") else p
                for p in out["appliedConditionalAccessPolicies"]
            ]
        return out


def policies(db, tenant, items, defaults=False):
    run = store.enqueue_run(db, tenant, "conditional_access")
    store.add_objects(db, run, "ca_policy", [(p["id"], p) for p in items])
    store.add_objects(db, run, "security_defaults", [("security_defaults", {"isEnabled": defaults})])
    store.finish_run(db, run, "succeeded")


def registered(db, tenant, people):
    """Whether each of these people has MFA set up."""
    run = store.enqueue_run(db, tenant, "mfa_registration")
    rows = [
        (f"id-{who}", {"id": f"id-{who}", "userPrincipalName": f"{who}@x.com", "isMfaRegistered": has})
        for who, has in people.items()
    ]
    store.add_objects(db, run, "mfa_registration", rows)
    store.finish_run(db, run, "succeeded")


def collect(db, tenant):
    store.enqueue_run(db, tenant, "sign_ins")
    run = store.claim_next_run(db)
    status = execute_run(db, run, lambda t, c: GraphClient(lambda: "t", sleep=lambda s: None))
    return run["id"], status


def build(db, tenant):
    report = data_reports.build(db, store.get_tenant(db, tenant), KEY)
    assert "couldn't be built" not in (report.unavailable or "")
    return report


def tables(report):
    """Each table as a list of rows by heading."""
    return {s.title: [dict(zip(s.columns, r, strict=True)) for r in s.rows] for s in report.sections}


def figures(report):
    return {h.label: h.value for h in report.highlights}


def counted(db, run):
    return {r["policy"]: r for r in store.run_objects(db, run, "sign_in_policy")}


@pytest.fixture
def admin(client, db, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    return client


# -- What Microsoft is asked, and what's kept ---------------------------------------------------------------


def test_every_page_asks_for_the_policies_and_for_report_only_results(db, two_tenants):
    alpha, _ = two_tenants
    rows = [signin(n, results={"dev": "reportOnlyFailure"}) for n in range(5)]
    with Microsoft(rows, page=2) as ms:
        run, status = collect(db, alpha)
    assert status == "succeeded" and len(ms.requests) == 3
    for query, prefer in ms.requests:  # Microsoft hides report-only results from a request without the header
        assert prefer == "include-unknown-enum-members"
        assert "appliedConditionalAccessPolicies" in query["$select"].split(",")
    assert counted(db, run)["dev"]["wouldStop"] == 5


@pytest.mark.parametrize(
    ("result", "code", "effect"),
    [
        ("success", 0, "met"),
        ("failure", 53003, "stopped"),
        ("failure", 50074, "asked"),  # an MFA prompt: the sign-in after it is the one that got in
        ("reportOnlySuccess", 0, "wouldMeet"),
        ("reportOnlyFailure", 0, "wouldStop"),
        ("reportOnlyInterrupted", 0, "wouldAsk"),
        ("reportOnlyFailure", 50126, "failedAnyway"),  # the wrong password had already stopped it
        ("reportOnlyInterrupted", 50126, None),
        ("reportOnlyFailure", 50074, None),
        ("unknownFutureValue", 0, "untold"),
        ("somethingNew", 0, "untold"),
        ("notApplied", 0, None),
        ("notEnabled", 0, None),
        ("reportOnlyNotApplied", 0, None),
    ],
)
def test_what_each_result_means(db, two_tenants, result, code, effect):
    alpha, _ = two_tenants
    with Microsoft([signin(1, code=code, results={"p": result})]):
        run, _ = collect(db, alpha)
    row = counted(db, run).get("p", {})
    assert {e for e in policy_results.EFFECTS if row.get(e)} == ({effect} if effect else set())


def test_odd_answers_are_read_as_far_as_they_go():
    assert policy_results.read({}) is None
    assert policy_results.read({"appliedConditionalAccessPolicies": None}) is None
    listed = [None, "x", {}, {"id": 7}, {"id": "a\tb", "displayName": "One\n\ttwo", "result": "success"}]
    assert policy_results.read({"appliedConditionalAccessPolicies": listed}) == [("a b", "One two", "s")]


def test_a_sign_in_read_twice_counts_once(db, two_tenants):
    alpha, _ = two_tenants
    rows = [signin(n, days=n / 4, results={"dev": "reportOnlyFailure"}) for n in range(6)]
    with Microsoft(rows):
        collect(db, alpha)
        run, _ = collect(db, alpha)  # each run reads the last hours again
    assert counted(db, run)["dev"]["wouldStop"] == 6
    assert store.run_objects(db, run, "sign_in_policy_status")[0]["signIns"] == 6


def test_the_activity_history_still_shows_only_the_overall_result(admin, db, two_tenants):
    alpha, _ = two_tenants
    rows = [signin(1, results={"ca1": "success", "dev": "reportOnlyFailure"}), *without([signin(2)])]
    with Microsoft(rows):
        collect(db, alpha)
    stored = events.signins_between(db, alpha, NOW - timedelta(days=3), NOW)
    assert [s["conditionalAccessStatus"] for s in stored] == ["success", "success"]
    month = rows[0]["createdDateTime"][:7]
    text = admin.get(f"/tenants/{alpha}/activity/sign-ins-{month}.csv").get_data(as_text=True)
    assert "ann@x.com" in text and "success" in text and "Require MFA for all users" not in text


def test_another_client_has_only_its_own(db, two_tenants):
    alpha, bravo = two_tenants
    with Microsoft([signin(1, "ann", results={"dev": "reportOnlyFailure"})]):
        collect(db, alpha)
    with Microsoft([signin(1, "zoe", results={"other": "reportOnlySuccess"})]):
        run, _ = collect(db, bravo)
    assert set(counted(db, run)) == {"other"}
    assert "ann@x.com" not in json.dumps(tables(build(db, bravo)))


# -- Sign-ins stored before 2.13 ----------------------------------------------------------------------------


@pytest.fixture
def upgraded(db, two_tenants, monkeypatch):
    """A client whose month of sign-ins a version before 2.13 stored, and the same month as Microsoft has it."""
    alpha, _ = two_tenants
    rows = [signin(n, f"p{n % 3}", days=1 + n, results={"dev": "reportOnlyFailure"}) for n in range(20)]
    with Microsoft(rows, policies=False), monkeypatch.context() as old:
        old.setattr("officesentry.collectors.sign_ins.older_policies", lambda ctx, now: None)
        old.setattr("officesentry.collectors.sign_ins.count_policies", lambda ctx, now, missing: None)
        collect(db, alpha)
    return alpha, rows


def test_the_report_waits_for_a_collection_by_this_version(db, upgraded):
    alpha, _ = upgraded
    assert "hasn't been counted yet" in build(db, alpha).unavailable


def test_older_sign_ins_are_read_again_once_for_their_policies(db, upgraded):
    alpha, rows = upgraded
    rows = [*rows, signin(50, days=0, results={"dev": "reportOnlyFailure"})]
    with Microsoft(rows) as ms:
        run, status = collect(db, alpha)
    catch_up = [q for q, _ in ms.requests if "userPrincipalName" not in q["$select"]]
    assert status == "succeeded" and len(catch_up) == 1
    assert catch_up[0]["$select"] == "id,createdDateTime,conditionalAccessStatus,appliedConditionalAccessPolicies"
    assert counted(db, run)["dev"]["wouldStop"] == 21
    with Microsoft(rows) as ms:
        collect(db, alpha)
    assert all("userPrincipalName" in q["$select"] for q, _ in ms.requests)  # done: not asked for again


def test_a_large_client_catches_up_over_several_nights(db, upgraded, monkeypatch):
    alpha, rows = upgraded
    monkeypatch.setattr("officesentry.collectors.sign_ins.POLICY_PAGES", 2)
    rows = [*rows, signin(50, days=0, results={"dev": "reportOnlyFailure"})]
    known = []
    with Microsoft(rows, page=4):
        for _ in range(5):
            run, status = collect(db, alpha)
            assert status == "succeeded"
            known.append(store.run_objects(db, run, "sign_in_policy_status")[0]["known"])
            if len(known) == 1:
                policies(db, alpha, [DEVICES])
                [note] = [n for n in build(db, alpha).notes if n.startswith("This covers")]
                assert note.startswith(f"This covers {known[0]} of 21 sign-ins.")
    assert known[0] < known[1] < known[2] and known[-1] == 21
    assert not [n for n in build(db, alpha).notes if n.startswith("This covers")]


def test_a_catch_up_microsoft_times_out_on_is_tried_again(db, upgraded):
    alpha, rows = upgraded
    rows = [*rows, signin(50, days=0, results={"dev": "reportOnlyFailure"})]
    with Microsoft(rows, fail=lambda fields: "userPrincipalName" not in fields):
        run, status = collect(db, alpha)
    assert status == "succeeded" and counted(db, run)["dev"]["wouldStop"] < 21
    with Microsoft(rows):
        run, _ = collect(db, alpha)
    assert counted(db, run)["dev"]["wouldStop"] == 21


def test_without_the_permission_nothing_is_read_again_and_the_report_says_why(db, upgraded):
    alpha, rows = upgraded
    with Microsoft([*rows, signin(50, days=0, results={})], policies=False) as ms:
        _, status = collect(db, alpha)
    assert status == "succeeded" and all("userPrincipalName" in q["$select"] for q, _ in ms.requests)
    policies(db, alpha, [DEVICES])
    assert "Policy.Read.All" in build(db, alpha).unavailable


def test_a_new_client_reads_its_log_once(db, two_tenants):
    alpha, _ = two_tenants
    rows = [signin(n, days=n, results={"dev": "reportOnlyFailure"}) for n in range(20)]
    with Microsoft(rows) as ms:
        collect(db, alpha)
        collect(db, alpha)
    assert all("userPrincipalName" in q["$select"] for q, _ in ms.requests)


# -- The report ---------------------------------------------------------------------------------------------


def test_who_a_report_only_policy_would_stop(db, two_tenants):
    alpha, _ = two_tenants
    trying = {"dev": "reportOnlyFailure", "ca3": "reportOnlyNotApplied"}
    rows = [
        signin(1, "ann", results={"ca1": "success", "dev": "reportOnlySuccess", "ca3": "reportOnlySuccess"}),
        signin(2, "bob", results=trying, app="Outlook"),
        signin(3, "bob", results=trying, days=2),
        signin(4, "cat", results={"dev": "reportOnlySuccess", "ca3": "reportOnlyInterrupted"}),
        signin(5, "dan", results={"dev": "reportOnlySuccess", "ca3": "reportOnlyInterrupted"}),
        signin(6, "eve", 50126, results={"dev": "reportOnlyFailure"}, country="RU"),
        signin(7, "fay", 53003, results={"ca1": "failure"}, country="US"),
    ]
    policies(db, alpha, [MFA_ALL, DEVICES, ADMIN_MFA])
    registered(db, alpha, {"cat": True, "dan": False})
    with Microsoft(rows):
        collect(db, alpha)
    report = build(db, alpha)
    assert report.unavailable is None and not report.notes
    found = tables(report)
    devices, admins = found["Report-only policies"]
    assert (devices["Policy"], devices["If switched on"], devices["People stopped"]) == (
        "Managed devices only",
        "Would stop people",
        1,
    )
    assert (devices["Sign-ins it would stop"], devices["Already met it"], devices["Failed anyway"]) == (2, 3, 1)
    assert (admins["If switched on"], admins["People asked for more"]) == ("Would only ask for more", 2)
    [bob] = found["Who would be stopped"]
    assert (bob["Account"], bob["Sign-ins"]) == ("bob@x.com", 2) and "Outlook" in str(bob["Apps"])
    asked = {r["Account"]: r["MFA set up"] for r in found["Who would be asked for more"]}
    assert set(asked) == {"cat@x.com", "dan@x.com"} and asked["cat@x.com"] != asked["dan@x.com"]
    assert report.sections[2].flags == [None, "medium"]
    [mfa] = found["What the other policies did"]
    assert (mfa["State"], mfa["What it did"], mfa["Sign-ins stopped"], mfa["Times it was met"]) == (
        "On",
        "Stopped sign-ins",
        1,
        1,
    )
    [fay] = found["Who was stopped"]
    assert fay["Account"] == "fay@x.com" and fay["Reason"].startswith("Blocked by Conditional Access")
    assert figures(report) == {
        "Policies that would stop people": 1,
        "People they'd stop": 1,
        "Policies nobody would notice": 0,
        "Would set up MFA first": 1,
        "Policies that stopped people": 1,
    }


@pytest.mark.parametrize(
    ("results", "change", "verdict"),
    [
        ({"dev": "reportOnlySuccess"}, {}, "Nobody would notice"),
        ({}, {}, "Applied to nobody"),
        ({"dev": "unknownFutureValue"}, {}, "Can't tell"),
        (
            {},
            {"conditions": {"applications": {"includeUserActions": ["urn:user:registerdevice"]}}},
            "Can't tell",  # Microsoft doesn't try out a policy about an action
        ),
        ({}, {"conditions": {"signInRiskLevels": ["high"]}}, "Can't apply (needs Entra ID P2)"),
    ],
)
def test_the_other_verdicts(db, two_tenants, results, change, verdict):
    alpha, _ = two_tenants
    store.set_capabilities(db, alpha, {"entra_p1": True, "entra_p2": False})
    policies(db, alpha, [{**DEVICES, **change}])
    with Microsoft([signin(1, results=results)]):
        collect(db, alpha)
    [row] = tables(build(db, alpha))["Report-only policies"]
    assert row["If switched on"] == verdict


def test_a_policy_is_judged_by_its_latest_settings(db, two_tenants):
    alpha, _ = two_tenants
    changed = NOW - timedelta(days=5)
    policies(db, alpha, [{**DEVICES, "modifiedDateTime": iso(changed)}, MFA_ALL])
    rows = [signin(n, f"p{n}", days=n, results={"dev": "reportOnlyFailure", "ca1": "success"}) for n in range(1, 11)]
    with Microsoft(rows):
        run, _ = collect(db, alpha)
    found = counted(db, run)
    assert found["dev"]["wouldStop"] == 4 and found["dev"]["triedFrom"] == iso(changed)
    assert found["ca1"]["met"] == 10  # what a policy did is a fact, whatever has changed since
    report = build(db, alpha)
    assert tables(report)["Report-only policies"][0]["Counted since"] == iso(changed)[:10]
    assert len(tables(report)["Who would be stopped"]) == 4
    policies(db, alpha, [{**DEVICES, "modifiedDateTime": iso(datetime.now(UTC) + timedelta(minutes=5))}])
    assert any("changed since this was counted" in n for n in build(db, alpha).notes)


def test_policies_that_are_gone_off_or_back_in_report_only(db, two_tenants):
    alpha, _ = two_tenants
    now = [
        {**MFA_ALL, "id": "off", "displayName": "Off", "state": "disabled"},
        {**MFA_ALL, "id": "idle", "displayName": "Never on", "state": "disabled"},
        {**DEVICES, "id": "back", "displayName": "Back"},
        {**MFA_ALL, "id": "on", "displayName": "Renamed"},
    ]
    policies(db, alpha, now)
    with Microsoft([signin(1, results={"gone": "success", "off": "success", "back": "success", "on": "success"})]):
        collect(db, alpha)
    states = {r["Policy"]: r["State"] for r in tables(build(db, alpha))["What the other policies did"]}
    assert states == {"gone": "Removed", "Off": "Off now", "Back": "Report-only now", "Renamed": "On"}


def test_a_client_on_security_defaults(db, two_tenants):
    alpha, _ = two_tenants
    policies(db, alpha, [], defaults=True)
    rows = [signin(1, results={"SecurityDefaults": "success"})]
    rows[0]["appliedConditionalAccessPolicies"][0]["displayName"] = "Security Defaults"
    with Microsoft(rows):
        collect(db, alpha)
    report = build(db, alpha)
    [row] = tables(report)["What the other policies did"]
    assert (row["Policy"], row["State"], row["What it did"]) == ("Security Defaults", "On", "Everyone met it")
    assert report.sections[0].empty == "This client has no Conditional Access policies."


def test_too_many_people_to_list(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    monkeypatch.setattr(policy_results, "PEOPLE_PER_POLICY", 3)
    policies(db, alpha, [DEVICES])
    rows = [signin(n, f"p{n}", results={"dev": "reportOnlyFailure"}) for n in range(5)]
    rows.append(signin(9, "p4", results={"dev": "reportOnlyFailure"}))
    with Microsoft(rows):
        run, _ = collect(db, alpha)
    report = build(db, alpha)
    found = tables(report)
    assert found["Report-only policies"][0]["People stopped"] == 5
    assert len(found["Who would be stopped"]) == 3
    assert "p4@x.com" in [r["Account"] for r in found["Who would be stopped"]]  # stopped most, so listed
    assert any("Too many people" in n and "Managed devices only" in n for n in report.notes)
    assert {h.label: h.foot for h in report.highlights}["People they'd stop"].startswith("At least")
    monkeypatch.setattr(policy_results, "PEOPLE_LISTED", 2)
    with Microsoft(rows):
        run, _ = collect(db, alpha)
    assert len(store.run_objects(db, run, "sign_in_policy_person")) == 2


def test_why_theres_nothing_to_show(db, two_tenants):
    alpha, bravo = two_tenants
    assert "haven't been collected yet" in build(db, alpha).unavailable
    store.set_capabilities(db, alpha, {"entra_p1": False})
    assert "Entra ID P1" in build(db, alpha).unavailable  # before the first collection as well
    collect(db, alpha)
    assert "Entra ID P1" in build(db, alpha).unavailable
    with responses.RequestsMock() as rsps:
        rsps.get(LOG, status=403, json={"error": {"code": "Authorization_RequestDenied", "message": "No"}})
        collect(db, bravo)
    assert "AuditLog.Read.All" in build(db, bravo).unavailable


def test_nobody_signed_in(db, two_tenants):
    alpha, _ = two_tenants
    policies(db, alpha, [DEVICES])
    with Microsoft([]):
        assert collect(db, alpha)[1] == "succeeded"
    report = build(db, alpha)
    assert report.unavailable is None and "Nobody signed in" in report.notes[0]


def test_the_page_and_its_spreadsheet(admin, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    page = admin.get(f"/tenants/{alpha}/data/{KEY}")
    text = page.get_data(as_text=True)
    assert page.status_code == 200 and "MFA for admins (report only)" in text
    assert "ann@x.com" in text  # signed in to the Azure portal without MFA
    book = admin.get(f"/tenants/{alpha}/data/{KEY}.xlsx")
    assert book.status_code == 200 and book.data[:2] == b"PK"


def test_only_staff_with_the_client_see_it(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "vera", role="analyst", tenants=[alpha])
    login(client, "vera")
    assert client.get(f"/tenants/{alpha}/data/{KEY}").status_code == 200
    assert client.get(f"/tenants/{bravo}/data/{KEY}").status_code in (403, 404)


MFA_WORDS = ("MFA set up", "Would set up MFA first", "hasn't set it up")


@pytest.fixture
def asked(db, two_tenants):
    """A client where a report-only policy would ask two people for MFA, one of whom hasn't set it up."""
    alpha, _ = two_tenants
    policies(db, alpha, [ADMIN_MFA])
    registered(db, alpha, {"cat": True, "dan": False})
    rows = [signin(n, who, results={"ca3": "reportOnlyInterrupted"}) for n, who in enumerate(("cat", "dan"))]
    with Microsoft(rows):
        collect(db, alpha)
    return alpha


def _downloads(client, tenant, monkeypatch):
    """The page and every download of it as text, the PDF as the page it's made from."""
    monkeypatch.setattr("officesentry.reports.export.to_pdf", lambda html, *a, **k: html.encode())
    path = f"/tenants/{tenant}/data/{KEY}"
    found = {"page": client.get(path), "csv": client.get(f"{path}.csv?section=3")}
    found |= {k: client.get(f"{path}.pdf?as={k}") for k in ("summary", "detailed")}
    assert all(r.status_code == 200 for r in found.values())
    text = {k: html.unescape(r.get_data(as_text=True)) for k, r in found.items()}
    book = client.get(f"{path}.xlsx")
    assert book.status_code == 200
    sheets = load_workbook(io.BytesIO(book.data)).worksheets
    text["xlsx"] = str([[c.value for c in row] for sheet in sheets for row in sheet.iter_rows()])
    return text


@pytest.mark.parametrize("given", [{KEY}, {KEY, "sign-ins", "conditional-access"}])
def test_a_client_without_mfa_coverage_isnt_told_who_has_mfa(client, db, asked, monkeypatch, given):
    client_portal.save(db, client_portal.Choice(frozenset(), frozenset(given)), "admin", tenant_id=asked)
    make_user(db, "clare", role="client", tenants=(asked,))
    login(client, "clare")
    for way, text in _downloads(client, asked, monkeypatch).items():
        assert way == "summary" or "dan@x.com" in text, way  # the rest of the report is there
        assert not [w for w in MFA_WORDS if w in text], way
        if way != "csv":
            assert "you can't open it: MFA coverage" in text, way
    [cat, dan] = [
        r for r in client.get(f"/tenants/{asked}/data/{KEY}").get_data(as_text=True).split("<tr")[1:] if "@x.com" in r
    ]
    assert cat.count("<td") == dan.count("<td") and "Medium" not in dan  # nothing tells them apart


def test_a_client_with_mfa_coverage_and_staff_see_who_has_mfa(client, db, asked, monkeypatch):
    client_portal.save(db, client_portal.Choice(frozenset(), frozenset({KEY, "mfa"})), "admin", tenant_id=asked)
    make_user(db, "clare", role="client", tenants=(asked,))
    make_user(db, "ada", role="analyst", tenants=(asked,))
    for who in ("clare", "ada"):
        login(client, who)
        for way, text in _downloads(client, asked, monkeypatch).items():
            assert way == "summary" or (("MFA set up" in text or way == "detailed") and "dan@x.com" in text), (who, way)
        client.post("/logout")


def test_the_api_and_all_clients_leave_it_out_too(client, db, asked, monkeypatch):
    """Staff who open one open the other, so this is as if MFA coverage were in an area this person can't open."""
    monkeypatch.setitem(DECLARED, "mfa", replace(DECLARED["mfa"], capability="reports.email"))
    uid = role_user(db, "noemail", "second_line", tenants=[asked])
    _, bearer = issue(db, uid)
    path = f"/api/v1/clients/{asked}/reports/{KEY}"
    whole = client.get(path, headers=bearer).json["data"]
    assert [r["MFA set up"] for r in whole["tables"][2]["rows"]] == ["Yes", "No"]
    roles.set_overrides(db, "admin", store_user(db, uid), [roles.Override("reports.email", asked, False)])
    data = client.get(path, headers=bearer).json["data"]
    rows = data["tables"][2]["rows"]
    assert [r["Account"] for r in rows] == ["cat@x.com", "dan@x.com"]
    assert [(r["MFA set up"], r["Flag"]) for r in rows] == [(None, None)] * 2  # the API keeps every column's name
    assert "Would set up MFA first" not in str(data)
    login(client, "noemail")
    for page in (f"/across/{KEY}", f"/across/{KEY}.csv", f"/across/{KEY}/rows/who-would-be-asked-for-more"):
        answer = client.get(page)
        assert answer.status_code == 200, page
        assert not [w for w in MFA_WORDS if w in html.unescape(answer.get_data(as_text=True))], page


@pytest.mark.parametrize("typed", ["report-only", "what if", "who would be stopped", "conditional access impact"])
def test_found_by_the_words_people_use(admin, typed):
    rows = admin.get("/jump", query_string={"q": typed}).get_json()["rows"]
    assert f"/across/{KEY}" in [r["href"] for r in rows[:3]]


def test_its_people_are_deleted_with_the_rest_of_the_sign_in_data():
    assert {"sign_in_policy", "sign_in_policy_person", "sign_in_policy_status"} <= set(retention.SIGNIN_KINDS)
