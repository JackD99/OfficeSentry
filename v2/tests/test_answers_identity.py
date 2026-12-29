"""What the reports on identity and access say under their titles (``reports.answers_identity``): the sentence, that
its numbers open their rows, and that it takes nothing from a report the reader can't open.

One client is collected from the simulated Microsoft Graph twice, and each test changes what was read on either day.
"""

import copy
import re
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import adminactivity, countries, outsiders, signins, store
from officesentry.reports import answers, answers_identity, data_reports
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.test_answers import month, said, since  # noqa: F401 (month is a fixture)
from tests.test_pim_activations import collect
from tests.test_risky_users import P2_SKUS

SEED = {"skus": P2_SKUS, "signins": list(gd.SIGNINS)}
NOW = datetime.now(UTC)


def ago(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def on(days: float) -> str:
    return answers.day((NOW - timedelta(days=days)).date())


@pytest.fixture
def client_as(month, monkeypatch, request):  # noqa: F811
    """A client, with what ``now`` and ``then`` change in what was read: {(collector, kind): change(objects)}. Each
    call starts again from what was collected. ``request.param`` is more sign-ins, there both times."""
    seed = SEED | {"signins": [*SEED["signins"], *getattr(request, "param", [])]}
    tenant, real, changes = month([], [], before=seed, **seed), TenantSnapshot.objects, {}

    def objects(snap, collector, kind):
        found = real(snap, collector, kind)
        change = changes["then" if snap.as_of else "now"].get((collector, kind))
        return change(copy.deepcopy(found or [])) if change else found

    monkeypatch.setattr(TenantSnapshot, "objects", objects)

    def read(now=None, then=None):
        changes.update(now=now or {}, then=then or {})
        return tenant

    read()
    return read


def each(**by_id):
    """Change some objects by their id, or leave one out with None."""

    def change(rows: list[dict]) -> list[dict]:
        kept = [r for r in rows if by_id.get(r["_id"], r) is not None]
        return [r | by_id.get(r["_id"], {}) for r in kept]

    return change


def nothing(rows: list[dict]) -> list[dict]:
    return []


def plus(*more):
    return lambda rows: [*rows, *more]


HAS_MFA = {"methodsRegistered": ["microsoftAuthenticatorPush"], "isMfaRegistered": True, "isMfaCapable": True}
KEY = {"methodsRegistered": ["fido2"], "isMfaRegistered": True, "isMfaCapable": True}
PHONE = {"methodsRegistered": ["mobilePhone"], "isMfaRegistered": True, "isMfaCapable": True}
NO_MFA = {"methodsRegistered": [], "isMfaRegistered": False, "isMfaCapable": False}
USERS_, ROLES = ("users", "user"), ("admin_roles", "role_assignment")
LOG = ("sign_ins", "sign_in_account")
REGISTERED, PLACES = ("mfa_registration", "mfa_registration"), ("sign_ins", "sign_in_location")


def holds(uid: str, name: str, role: str = "Global Administrator", **more) -> dict:
    return {
        "_id": f"new-{uid}-{role}",
        "_kind": "role_assignment",
        "accountEnabled": True,
        "assignment": "active",
        "directoryScopeId": "/",
        "displayName": name,
        "principalId": uid,
        "principalType": "user",
        "privileged": True,
        "roleDefinitionId": "role-ga" if role == "Global Administrator" else "role-exch",
        "roleName": role,
        "userPrincipalName": f"{name.lower()}@x.com",
        "userType": "Member",
    } | more


def without(*closed):
    return lambda key: key not in closed


def test_every_report_here_can_be_read_by_anyone(db, client_as):
    """Nothing breaks for anyone: with every report open, none of the others, and nobody reading."""
    tenant = client_as()
    for key in answers_identity.MINE:
        for opens in (data_reports.everything, lambda k, key=key: k == key, None):
            report, text = said(db, tenant, key, opens=opens)
            assert not re.search(r"\bNone\b|\bu\d\b|  |, ,|\.\.", text.replace("None of", "")), (key, text)
            if opens is None and report.answer:
                for name in ("Ann", "Bob", "Carl", "Breakglass", "x.com", "Project Falcon", "“"):
                    assert name not in "".join(p.text for p in (*report.answer.first, *report.answer.then)), (key, text)


# -- Sign-ins -----------------------------------------------------------------------------------------


def test_a_sign_in_somebody_else_may_have_made(db, client_as):
    text = said(db, client_as(), "sign-ins")[1]
    assert re.fullmatch(
        r"Ann got in on (.+), and Microsoft doubts it was them\. "
        r"They signed in from France on \1, and nobody here had before\.",
        text,
    )


def signed_in(n: int, country: str) -> dict:
    return gd._signin(900 + n, ago(2), "carl@x.com", "u6", ip=f"198.51.100.{n}", country=country, city="")


@pytest.mark.parametrize(
    ("client_as", "says", "sent"),
    [
        (
            [signed_in(1, "BR")],
            "Carl (Brazil) and Ann (France) signed in from countries nobody here had before.",
            "2 people signed in from countries nobody here had before.",
        ),
        ([signed_in(1, "ZZ")], "", ""),  # not a country with a name, so not one to say
    ],
    indirect=["client_as"],
)
def test_countries_new_to_people(db, client_as, says, sent, monkeypatch):
    monkeypatch.setattr(signins, "RARE_SHARE", 0.2)  # so few sign-ins that two are a lot of them
    tenant = client_as({("sign_ins", "risky_sign_in"): nothing})
    for opens, expected in ((data_reports.everything, says), (None, sent)):
        report = answers.build(db, tenant, "sign-ins", opens=opens)
        assert (report.answer.text if report.answer else "") == expected


def test_quiet_sign_ins(db, client_as):
    calm = {
        ("sign_ins", "risky_sign_in"): nothing,
        PLACES: lambda rows: [r for r in rows if r["country"] == "GB"],
        ("sign_ins", "sign_in_account"): lambda rows: [r | {"failed": 0, "credentialFailures": 0} for r in rows],
    }
    says = "Nobody signed in from an unusual country, and no account had 5 or more failed sign-ins."
    assert said(db, client_as(calm), "sign-ins")[1] == says
    cut = {("sign_ins", "sign_in_status"): lambda rows: [r | {"truncated": True} for r in rows]}
    assert says not in said(db, client_as(calm | cut), "sign-ins")[1]


def test_country_names():
    assert len(countries.NAMES) == 250 and all(re.fullmatch(r"[A-Z]{2}", c) and n for c, n in countries.NAMES.items())
    assert (countries.named("br"), countries.named("??"), countries.named(None)) == ("Brazil", "", "")


# -- MFA coverage -------------------------------------------------------------------------------------


def test_who_really_signed_in_on_a_password(db, client_as):
    off = {
        ("conditional_access", "ca_policy"): nothing,
        ("sign_ins", "sign_in_account"): lambda rows: (
            [r | {"singleFactor": 3 if r.get("userId") == "u6" else 0} for r in rows if r.get("userId") != "u6"]
            + [rows[0] | {"_id": "u6", "userId": "u6", "user": "carl@x.com", "singleFactor": 3}]
        ),
    }
    tenant = client_as(off, off)
    text = said(db, tenant, "mfa")[1]
    assert "A password alone" in text and ", and one was signed in to that way last week." in text
    # Sign-in activity's to say, and not known of a past week or when only part of it was read.
    for opens in (without("sign-ins"), None):
        assert "that way" not in said(db, tenant, "mfa", opens=opens)[1]
    cut = {("sign_ins", "sign_in_status"): lambda rows: [r | {"truncated": True} for r in rows]}
    assert "that way" not in said(db, client_as(off | cut, off), "mfa")[1]


# -- Admins -------------------------------------------------------------------------------------------


def test_admins_without_mfa(db, client_as):
    tenant = client_as({REGISTERED: each(u1=NO_MFA)})
    assert said(db, tenant, "admins")[1] == "Ann, a Global Administrator, has no MFA."
    # A copy that's sent counts the emergency account with them, because its rows do.
    assert said(db, tenant, "admins", opens=None)[1] == "2 Global Administrators have no MFA."


def test_admins_who_all_have_mfa(db, client_as):
    own = lambda rows: [r for r in rows if r["principalId"] in ("u1", "u4")]  # noqa: E731
    tenant = client_as({ROLES: own}, {ROLES: own})
    fine = "Everyone with an admin role has set up MFA except"
    assert said(db, tenant, "admins")[1] == f"{fine} the Breakglass account."
    sent = f"{fine} one account, which looks like the emergency account."
    assert said(db, tenant, "admins", opens=None)[1] == sent
    tenant = client_as({ROLES: own, REGISTERED: each(u4=HAS_MFA)}, {ROLES: own})
    assert said(db, tenant, "admins")[1] == "Both people with an admin role have set up MFA."
    # Not known isn't fine.
    tenant = client_as({ROLES: own, REGISTERED: each(u4=HAS_MFA, u1=None)}, {ROLES: own})
    assert not answers.build(db, tenant, "admins", opens=data_reports.everything).answer


def test_who_became_an_admin_and_who_stopped(db, client_as):
    tenant = client_as({ROLES: plus(holds("u6", "Carl"))}, {ROLES: plus(holds("u2", "Bob"))})
    text = said(db, tenant, "admins")[1]
    assert text == (
        "Carl, a Global Administrator, has no MFA. They have become a Global Administrator and "
        f"Bob has stopped being a Global Administrator since {since()}."
    )
    sent = said(db, tenant, "admins", opens=None)[1]
    assert f"One person has become a Global Administrator since {since()}." in sent and "Bob" not in sent
    # A role somebody could switch on all along isn't a new one while it's on.
    can = holds("u6", "Carl", _id="can", assignment="eligible")
    tenant = client_as({ROLES: plus(can, holds("u6", "Carl"))}, {ROLES: plus(can)})
    assert "Carl" not in said(db, tenant, "admins")[1].partition(".")[2]


def test_what_was_decided_about_never_leads(db, client_as):
    tenant = client_as()
    found = answers.build(db, tenant, "all-users", opens=data_reports.everything).answer.text
    assert found.startswith("Bob is blocked")
    db.execute("UPDATE findings SET snoozed_until = '2999-01-01' WHERE rule_key = 'blocked_manager'")
    report = answers.build(db, tenant, "all-users", opens=data_reports.everything)
    assert "Bob" not in (report.answer.text if report.answer else "")


# -- Conditional Access -------------------------------------------------------------------------------

POLICIES = ("conditional_access", "ca_policy")


def blocks_legacy(rows: list[dict]) -> list[dict]:
    block = copy.deepcopy(rows[0]) | {"_id": "ca9", "id": "ca9", "displayName": "Block old ways", "state": "enabled"}
    block["conditions"]["clientAppTypes"] = ["exchangeActiveSync", "other"]
    block["conditions"]["users"]["excludeUsers"] = []
    block["grantControls"] = {"builtInControls": ["block"], "operator": "OR"}
    return [*rows, block]


def test_what_conditional_access_leaves_out(db, client_as):
    old = "Old ways of signing in, which can't ask for MFA, aren't blocked by any policy that's on."
    assert said(db, client_as(), "conditional-access")[1] == old
    tenant = client_as({POLICIES: blocks_legacy}, {POLICIES: blocks_legacy})
    covered = "has to use MFA and can't sign in the old ways that skip it."
    assert said(db, tenant, "conditional-access")[1] == f"Everyone except the Breakglass account {covered}"
    assert covered not in said(db, tenant, "conditional-access", opens=None)[1]

    def everyone(rows):
        rows[0]["conditions"]["users"]["excludeUsers"] = []
        return blocks_legacy(rows)

    assert (
        said(db, client_as({POLICIES: everyone}, {POLICIES: everyone}), "conditional-access")[1]
        == f"Every account {covered}"
    )
    defaults = {
        POLICIES: nothing,
        ("conditional_access", "security_defaults"): lambda rows: [r | {"isEnabled": True} for r in rows],
    }
    assert said(db, client_as(defaults, defaults), "conditional-access")[1].startswith("Security Defaults is on")


def test_policies_switched_on_and_off(db, client_as):
    off = {POLICIES: each(ca1={"state": "disabled"})}
    text = said(
        db, client_as({POLICIES: blocks_legacy}, {POLICIES: each(ca1={"state": "disabled"})}), "conditional-access"
    )[1]
    assert (
        f"“Require MFA for all users” has been switched on and “Block old ways” has been added since {since()}." in text
    )
    sent = said(db, client_as({POLICIES: blocks_legacy}, off), "conditional-access", opens=None)[1]
    assert sent.endswith(f"One policy has been switched on and one policy has been added since {since()}.")


def test_a_policy_on_trial(db, client_as):
    stops = {
        ("sign_ins", "sign_in_policy"): lambda rows: [
            r | ({"wouldStop": 4, "people": r["people"] | {"wouldStop": 1}} if r["policy"] == "ca3" else {})
            for r in rows
        ],
        ("sign_ins", "sign_in_policy_person"): lambda rows: [
            r | ({"wouldStop": 4, "wouldAsk": 0} if r["policy"] == "ca3" else {}) for r in rows
        ],
    }
    tenant = client_as(stops)
    start = "Switching on “MFA for admins (report only)” would have stopped Ann"
    assert said(db, tenant, "ca-in-practice")[1] == f"{start}, a Global Administrator, last month."
    assert said(db, tenant, "ca-in-practice", opens=without("admins"))[1] == f"{start} last month."
    sent = said(db, tenant, "ca-in-practice", opens=None)[1]
    assert sent == "Switching on a report-only policy would have stopped one person last month."


# -- Accounts nobody uses, and at risk ----------------------------------------------------------------


def test_accounts_nobody_uses(db, client_as):
    recent = {"lastSignInDateTime": ago(3)}
    tenant = client_as(
        {USERS_: each(u1={"lastSignInDateTime": ago(200)}, u3=recent, u4=recent, u6=recent), LOG: nothing},
        {USERS_: each(u3=recent), LOG: nothing},
    )
    text = said(db, tenant, "inactive")[1]
    assert text.startswith("Ann holds an admin role and hasn't signed in for 90 days or more.")
    assert "Carl is in use again" in text
    # An emergency account is meant to sit unused.
    tenant = client_as({USERS_: each(u1=recent, u3=recent, u6=recent)}, {USERS_: each(u1=recent, u3=recent, u6=recent)})
    assert "Breakglass" not in said(db, tenant, "inactive")[1]
    tenant = client_as({USERS_: each(u1=recent, u3=recent, u4=recent, u6=recent)})
    fine = "Every account people can sign in to is new or has been used in the last 90 days."
    assert said(db, tenant, "inactive")[1].startswith(fine)


def test_somebody_who_has_gone_quiet(db, client_as):
    recent = {"lastSignInDateTime": ago(3)}
    others = {"u1": recent, "u3": recent, "u4": recent}
    tenant = client_as(
        {USERS_: each(u6={"lastSignInDateTime": ago(100)}, **others)},
        {USERS_: each(u6={"lastSignInDateTime": ago(100)}, **others)},
    )
    assert said(db, tenant, "inactive")[1] == f"Since {since()}, Carl has reached 90 days without a sign-in."


RISKY = ("risky_users", "risky_user")


def test_accounts_at_risk(db, client_as):
    text = said(db, client_as(), "risky-users")[1]
    assert text == "Of the 2 accounts at risk, one is a Global Administrator and one belongs to someone who has left."
    only_ann = {RISKY: lambda rows: [r for r in rows if r["_id"] == "u1"]}
    tenant = client_as(only_ann, only_ann)
    assert (
        said(db, tenant, "risky-users")[1]
        == "Ann, a Global Administrator, is at risk (a sign-in came from an unfamiliar place or device)."
    )
    # Why is Risk detections' to say, and who's an admin Admins'.
    assert said(db, tenant, "risky-users", opens=without("risk-detections", "admins"))[1] == "Ann is at risk."
    assert said(db, tenant, "risky-users", opens=None)[1] == "One account is at risk."
    bare = {**only_ann, REGISTERED: each(u1=NO_MFA)}
    tenant = client_as(bare, bare)
    assert "Ann, a Global Administrator with no MFA, is at risk" in said(db, tenant, "risky-users")[1]
    assert "MFA" not in said(db, tenant, "risky-users", opens=without("mfa"))[1]


def test_risk_that_came_and_went(db, client_as):
    clear = "Microsoft doesn't rate any account here as at risk."
    assert said(db, client_as({RISKY: nothing}, {RISKY: nothing}), "risky-users")[1] == clear
    only_ann = {RISKY: lambda rows: [r for r in rows if r["_id"] == "u1"]}
    assert said(db, client_as(only_ann, {RISKY: nothing}), "risky-users")[1].endswith(f"That is new since {since()}.")
    cleared = {
        RISKY: lambda rows: [
            r | ({"state": "remediated", "level": "none"} if r["_id"] == "u1" else {}) for r in rows if r["_id"] == "u1"
        ]
    }
    assert (
        said(db, client_as(cleared, only_ann), "risky-users")[1]
        == f"{clear} One account has been cleared since {since()}."
    )


# -- Methods and routes -------------------------------------------------------------------------------


def test_how_admins_prove_who_they_are(db, client_as):
    tenant = client_as({REGISTERED: each(u1=PHONE)})
    assert said(db, tenant, "auth-methods")[1] == "Ann, an admin, has only a phone to prove who they are."
    assert said(db, tenant, "auth-methods", opens=None)[1] == "One admin has only a phone to prove who they are."
    keys = {REGISTERED: each(u1=KEY, u4=KEY)}
    text = said(db, client_as(keys), "auth-methods")[1]
    assert text == (
        "Both admins have a passkey, security key or the like. "
        f"2 people have added a passkey or security key since {since()}."
    )
    lost = said(db, client_as({}, keys), "auth-methods")[1]
    assert lost == f"2 people have lost their passkey or security key since {since()}."


def test_the_way_round_to_admin_rights_needs_every_report_it_is_made_from(db, client_as):
    from officesentry.reports import routes_to_admin

    none = "No group, app or role was found that lets anyone make themselves an admin."
    own = {ROLES: nothing, ("admin_roles", "role_eligibility"): nothing}
    for key in ("admins", *sorted(routes_to_admin.REPORTS_READ if hasattr(routes_to_admin, "REPORTS_READ") else ())):
        assert said(db, client_as(own), "routes-to-admin", opens=without(key))[1] != none


def test_new_admins_of_a_unit(db, client_as):
    table = answers.build(db, client_as(), "admin-units", opens=data_reports.everything).sections[1]
    assert len(table.rows) == 2
    then = {ROLES: lambda rows: [r for r in rows if r["directoryScopeId"] != "/administrativeUnits/au-sales"]}
    tenant = client_as({}, then)
    text = said(db, tenant, "admin-units")[1]
    assert text == f"Ann has been made an admin of Sales since {since()}."
    assert (
        said(db, tenant, "admin-units", opens=None)[1] == f"One admin role has been given over a unit since {since()}."
    )


# -- People -------------------------------------------------------------------------------------------


def test_guests(db, client_as):
    guest = {
        "mail": "gail@partner.org",
        "externalUserState": "PendingAcceptance",
        "createdDateTime": "2026-02-03T09:00:00Z",
    }
    tenant = client_as({USERS_: each(u3=guest)})
    assert said(db, tenant, "guests")[1] == "gail@partner.org was invited in February 2026 and hasn't accepted."
    assert said(db, tenant, "guests", opens=None)[1] == "One guest was invited in February 2026 and hasn't accepted."
    seen = {"externalUserState": "Accepted", "lastSignInDateTime": ago(4)}
    tenant = client_as({USERS_: each(u3=seen)}, {USERS_: each(u3=None)})
    assert said(db, tenant, "guests")[1] == (
        "The one guest accepted the invitation and signed in within the last 90 days. "
        f"One guest has been added since {since()}."
    )


def test_an_outside_address_reads_as_its_owner_writes_it():
    address = outsiders.address
    assert address({"userPrincipalName": "ann_lee_partner.org#EXT#@x.onmicrosoft.com"}) == "ann_lee@partner.org"
    assert address({"userPrincipalName": "g#EXT#@x.com"}) == "g#EXT#@x.com"
    assert address({"mail": "a@b.org", "userPrincipalName": "a_b.org#EXT#@x.com"}) == "a@b.org"


def test_new_starters(db, client_as):
    new = {"createdDateTime": ago(20), "displayName": "Carl", "lastSignInDateTime": ago(1)}
    tenant = client_as({USERS_: each(u6=new)})
    assert said(db, tenant, "new-starters")[1] == f"Carl was added on {on(20)} and still hasn't set up MFA."
    assert "MFA" not in said(db, tenant, "new-starters", opens=without("mfa"))[1]
    # Within the first week nobody is late.
    assert "Carl" not in said(db, client_as({USERS_: each(u6=new | {"createdDateTime": ago(3)})}), "new-starters")[1]


def test_all_users(db, client_as):
    assert said(db, client_as(), "all-users")[1] == "Bob is blocked, and Ann still reports to them."
    tenant = client_as({}, {USERS_: each(u2={"accountEnabled": True}, u6=None)})
    assert said(db, tenant, "all-users")[1].endswith(f"Carl has been added and Bob has been blocked since {since()}.")


def test_old_ways_of_signing_in(db, client_as):
    row = {
        "_id": "1",
        "_kind": "legacy_signin",
        "user": "ann@x.com",
        "client": "Authenticated SMTP",
        "succeeded": 4,
        "failed": 0,
        "lastSuccess": ago(2),
    }
    signins = ("legacy_signins", "legacy_signin")
    tenant = client_as({signins: plus(row)}, {signins: plus(row, row | {"_id": "2", "user": "carl@x.com"})})
    assert said(db, tenant, "legacy-auth")[1] == (
        "Only Ann, a Global Administrator, has signed in the old way that can't ask for MFA "
        "in the last 30 days, to send mail. "
        f"Carl has stopped signing in the old way since {since()}."
    )
    assert said(db, tenant, "legacy-auth", opens=without("admins"))[1].startswith("Only Ann has signed in")
    assert "Carl" not in said(db, tenant, "legacy-auth", opens=None)[1]


def test_sync_that_has_stopped(db, client_as):
    status = ("directory_sync", "sync_status")
    late = {
        "enabled": True,
        "lastSyncDateTime": ago(6),
        "passwordSyncChecked": True,
        "lastPasswordSyncDateTime": ago(6),
    }
    says = said(db, client_as({status: lambda rows: [rows[0] | late]}), "hybrid")[1]
    assert says == f"Changes made on the client's own servers haven't reached Microsoft 365 since {on(6)}."
    fine = {"lastSyncDateTime": ago(0.02), "lastPasswordSyncDateTime": ago(0.02)}
    says = said(db, client_as({status: lambda rows: [rows[0] | late | fine]}), "hybrid")[1]
    assert says.startswith("Accounts and passwords are syncing")


def test_the_first_person_to_look_at(db, client_as):
    text = said(db, client_as(), "people-first")[1]
    assert text.startswith("Start with Ann: Microsoft thinks someone else may be using the account.")
    assert "Microsoft thinks" not in said(db, client_as(), "people-first", opens=without("risky-users"))[1]


def test_a_server_the_internet_can_reach(db, two_tenants):
    from tests import azuredata as az

    alpha, _ = two_tenants
    az.switched_on(db, alpha)
    az.collect(db, alpha, az.estate())
    report, text = said(db, store.get_tenant(db, alpha), "azure-security")
    assert text.startswith("Anyone on the internet can try to get into ")
    _, sent = said(db, store.get_tenant(db, alpha), "azure-security", opens=None)
    assert re.fullmatch(r"Anyone on the internet can try to get into (one address|\d+ addresses)\.", sent)


def test_who_switches_a_role_on_most(db, two_tenants):
    def switched_on(n: int) -> tuple[str, dict]:
        event = adminactivity.normalise(
            {
                "activityDateTime": ago(n + 1),
                "category": "RoleManagement",
                "activityDisplayName": "Add member to role completed (PIM activation)",
                "result": "success",
                "initiatedBy": {"app": {"displayName": "PIM service"}},
                "targetResources": [
                    {"type": "User", "userPrincipalName": "ann@x.com"},
                    {"type": "Role", "displayName": "Global Administrator"},
                ],
            }
        )
        return f"pim-{n}", event

    for tenant_id, times in zip(two_tenants, (4, 2), strict=True):
        collect(db, tenant_id, {"admin_event": [switched_on(n) for n in range(times)]})
    often, rarely = (store.get_tenant(db, t) for t in two_tenants)
    says = "ann@x.com has switched on Global Administrator 4 times in the last 30 days, more than anyone."
    assert said(db, often, "pim-activations")[1] == says
    for tenant, opens in ((often, None), (rarely, data_reports.everything)):
        assert not answers.build(db, tenant, "pim-activations", opens=opens).answer


def test_a_new_trusted_organisation(db, client_as):
    partners = ("tenant_policies", "cross_tenant_partner")
    tenant = client_as({}, {partners: lambda rows: rows[1:]})
    says = f"One organisation has been given access settings of its own since {since()}."
    assert said(db, tenant, "trusted-access")[1] == says
