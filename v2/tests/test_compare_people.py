"""Two people side by side, or one person on two days (``reports/compare_people.py``, ``web/compare_people.py``): only
what's different, never "No" for what wasn't read, and no more than each person's own page and reports already show."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import day_pictures, store
from officesentry.reports import compare_people as cp
from officesentry.times import ISO
from officesentry.web import as_of
from tests.conftest import login, make_user
from tests.test_newer_checks import stored
from tests.test_roles import role_user

NOW = datetime.now(UTC)
FLO, IWAN, GUEST = "p-flo", "p-iwan", "p-guest"
PLANS = {"basic": ["EXCHANGE_S_STANDARD", "TEAMS1"], "premium": ["EXCHANGE_S_STANDARD", "TEAMS1", "OFFICE_BUSINESS"]}
PARTS = {"basic": "O365_BUSINESS_ESSENTIALS", "premium": "SPB"}


def user(uid: str, name: str, sku: str = "", **more) -> tuple[str, dict]:
    address = f"{name.split()[0].lower()}@x.com"
    row = {
        "displayName": name,
        "userPrincipalName": address,
        "mail": address,
        "userType": "Member",
        "accountEnabled": True,
        "skuIds": [sku] if sku else [],
        "licenceStates": [{"skuId": sku, "state": "Active"}] if sku else [],
    }
    return uid, row | more


def group(gid: str, name: str, members=None, **more) -> tuple[str, dict]:
    read = {"examined": True, "memberIds": members, "memberIdsComplete": True, "owners": [], "guests": []}
    kind = {"displayName": name, "kind": "microsoft365", "isTeam": False, "examined": False}
    return gid, kind | (read if members is not None else {}) | more


def policy(pid: str, name: str, **users) -> tuple[str, dict]:
    return pid, {
        "id": pid,
        "displayName": name,
        "state": "enabled",
        "conditions": {"users": users, "applications": {"includeApplications": ["All"]}, "clientAppTypes": ["all"]},
        "grantControls": {"operator": "OR", "builtInControls": ["mfa"]},
    }


def mailbox(uid: str, name: str, **more) -> tuple[str, dict]:
    row = {"DisplayName": name, "PrimarySmtpAddress": f"{uid}@x.com", "RecipientTypeDetails": "UserMailbox"}
    return uid, row | {"ExternalDirectoryObjectId": uid, "GrantSendOnBehalfTo": [], "ArchiveStatus": "None"} | more


def world(**change) -> dict:
    """Everything Flo and Iwan are compared on, by collector: {collector: {kind: rows}}."""
    base = {
        "users": {
            "user": [
                user(FLO, "Florence Iyer", "basic"),
                user(IWAN, "Iwan Ramsbottom", "premium"),
                user(GUEST, "Gwen Outside", userType="Guest"),
            ]
        },
        "user_details": {
            "person": [(uid, {"jobTitle": "Dental Nurse", "department": "Clinical"}) for uid in (FLO, IWAN)]
        },
        "tenant_profile": {
            "subscribed_sku": [
                (
                    sku,
                    {
                        "skuId": sku,
                        "skuPartNumber": PARTS[sku],
                        "capabilityStatus": "Enabled",
                        "prepaidUnits": {"enabled": 5},
                        "servicePlans": [
                            {"servicePlanName": p, "servicePlanId": p, "provisioningStatus": "Success"} for p in plans
                        ],
                    },
                )
                for sku, plans in PLANS.items()
            ]
        },
        "groups": {
            "group": [
                group("g-both", "Everyone", [FLO, IWAN]),
                group("g-iwan", "Clinical team", [IWAN], isTeam=True),
                group("g-flo", "Practice managers", [FLO]),
                group("g-unread", "Payroll"),
            ]
        },
        "admin_roles": {
            "role_assignment": [
                ("a1", {"principalId": IWAN, "roleName": "User Administrator", "assignment": "eligible"}),
            ],
            "role_definition": [],
        },
        "mfa_registration": {
            "mfa_registration": [
                (FLO, {"isMfaCapable": True, "methodsRegistered": ["microsoftAuthenticatorPush"]}),
                (IWAN, {"isMfaCapable": False, "methodsRegistered": []}),
            ]
        },
        "conditional_access": {
            "security_defaults": [("d", {"isEnabled": False})],
            "ca_policy": [
                policy("ca-all", "MFA for all", includeUsers=["All"]),
                policy("ca-not-flo", "MFA for most", includeUsers=["All"], excludeUsers=[FLO]),
            ],
            "ca_group": [],
        },
        "mailboxes": {
            "exchange_status": [],
            "mailbox": [
                mailbox(FLO, "Florence Iyer"),
                mailbox(IWAN, "Iwan Ramsbottom", ArchiveStatus="Active"),
                mailbox("m-desk", "Front desk", RecipientTypeDetails="SharedMailbox"),
            ],
            "mailbox_permission": [
                ("m-desk|iwan", {"mailboxId": "m-desk", "mailbox": "m-desk@x.com", "User": "iwan@x.com"}),
            ],
        },
    }
    for collector, kinds in change.items():
        if kinds is None:
            base.pop(collector)
        else:
            base[collector] = base.get(collector, {}) | kinds
    return base


def collect(db, tenant_id: int, data: dict, days_ago: float = 0) -> None:
    for collector, kinds in data.items():
        stored(db, tenant_id, collector, *kinds.items())
        when = (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
        last = db.execute("SELECT MAX(id) FROM runs").fetchone()[0]
        db.execute("UPDATE runs SET created_at = ?, finished_at = ? WHERE id = ?", (when, when, last))
        db.execute("UPDATE state_runs SET finished_at = ? WHERE run_id = ?", (when, last))
    db.commit()


@pytest.fixture
def alpha(db, two_tenants):
    return two_tenants[0]


def everything(key: str) -> bool:
    return True


def two(db, tenant_id: int, a=FLO, b=IWAN, opens=everything) -> cp.Comparison:
    return cp.two_people(db, store.get_tenant(db, tenant_id), a, b, opens, NOW)


def since(db, tenant_id: int, days_ago: int, uid=FLO, opens=everything) -> cp.Comparison | None:
    day = as_of.day(db, tenant_id, (NOW - timedelta(days=days_ago)).date().isoformat())
    return cp.one_person(db, store.get_tenant(db, tenant_id), uid, day.on, day.as_of, opens, NOW)


def rows(c: cp.Comparison, key: str = "") -> dict[str, tuple[str, str]]:
    return {r.label: (r.a, r.b) for g in c.groups for r in g.rows if key in ("", g.key)}


def everything_said(c: cp.Comparison) -> str:
    return c.as_text()


# -- Two people -------------------------------------------------------------------------------------------------


def test_only_what_is_different_is_listed(db, alpha):
    collect(db, alpha, world())
    c = two(db, alpha)
    assert rows(c, "groups") == {"Practice managers": ("Member", "No"), "Clinical team": ("No", "Member")}
    assert rows(c, "licences") == {
        "Microsoft 365 Business Basic": ("Yes", "No"),
        "Microsoft 365 Business Premium": ("No", "Yes"),
        "Office apps on a computer": ("Not included", "Included"),
    }
    assert rows(c, "roles") == {"User Administrator": ("No", "Eligible (PIM)")}
    assert rows(c, "policies") == {"MFA for most": ("Left out", "Applies")}
    assert rows(c, "mfa") == {"MFA set up": ("Yes", "No"), "Sign-in methods": ("Authenticator app", "None")}
    assert rows(c, "mailbox") == {"Archive": ("Off", "On")}
    assert rows(c, "access") == {"Front desk": ("No", "Full access")}
    assert c.said == [
        "Both have the job title Dental Nurse.",
        "Iwan is in 1 team or group that Florence isn't in, and Florence is in 1 that Iwan isn't in.",
        "Florence's licence doesn't include Office apps on a computer.",
    ]
    assert "1 team or group" in c.same and "1 Conditional Access policy" in c.same and "sign-in (allowed)" in c.same


def test_swapping_the_two_swaps_the_columns_and_nothing_else(db, alpha):
    collect(db, alpha, world())
    one, other = two(db, alpha), two(db, alpha, IWAN, FLO)
    assert rows(one) == {label: (b, a) for label, (a, b) in rows(other).items()}
    assert (sorted(one.same), sorted(one.unread)) == (sorted(other.same), sorted(other.unread))


def test_somebody_compared_with_their_double_has_nothing_different(db, alpha):
    data = world(admin_roles={"role_assignment": []})
    data["users"]["user"] = [user(FLO, "Florence Iyer", "basic"), user("p-two", "Flora Two", "basic")]
    data["groups"]["group"] = [group("g", "Everyone", [FLO, "p-two"])]
    data["user_details"]["person"] = []
    for collector in ("mfa_registration", "conditional_access", "mailboxes"):
        data.pop(collector)
    collect(db, alpha, data)
    c = two(db, alpha, FLO, "p-two")
    assert not c.groups and c.said == ["Nothing that was compared is different."]
    assert "admin roles (none)" in c.same


def test_a_blocked_account_is_said_first_and_no_licence_is_not_called_one(db, alpha):
    data = world()
    data["users"]["user"][0] = user(FLO, "Florence Iyer", accountEnabled=False)
    collect(db, alpha, data)
    c = two(db, alpha)
    assert c.said[0] == "Florence's sign-in is blocked." and c.said[-1] == "Florence has no licence."


def test_a_shared_mailbox_is_called_by_its_whole_name(db, alpha):
    data = world()
    data["users"]["user"].append(user("m-desk", "Front desk"))
    collect(db, alpha, data)
    assert "Front desk has no licence." in two(db, alpha, "m-desk", IWAN).said


# -- What wasn't read is never "No" -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    "collector, area, words",
    [
        ("groups", "groups", "teams and groups (not read yet)"),
        ("admin_roles", "roles", "admin roles (not read yet)"),
        ("mfa_registration", "mfa", "MFA (not read yet)"),
        ("conditional_access", "policies", "Conditional Access policies (not read yet)"),
        ("mailboxes", "mailbox", "mailbox (not read yet)"),
        ("tenant_profile", "licences", "licences (not read yet)"),
    ],
)
def test_a_source_never_read_is_said_and_not_compared(db, alpha, collector, area, words):
    collect(db, alpha, world(**{collector: None}))
    c = two(db, alpha)
    assert not rows(c, area) and words in c.unread
    assert not any(x.startswith(words.split(" (")[0]) for x in c.same)


def test_a_group_whose_members_were_not_all_read_is_not_a_no(db, alpha):
    data = world()
    data["groups"]["group"] = [
        group("g-big", "All staff", [IWAN], memberIdsComplete=False),
        group("g-policy", "MFA pilot"),
        group("g-unread", "Payroll"),
    ]
    data["conditional_access"]["ca_group"] = [("g-policy", {"displayName": "MFA pilot", "members": [IWAN]})]
    collect(db, alpha, data)
    c = two(db, alpha)
    assert rows(c, "groups") == {"MFA pilot": ("No", "Member, directly or through another group")}
    assert "All staff (not read for Florence)" in c.unread
    assert "Payroll" not in everything_said(c)  # neither is known, so there's nothing to say of either


def test_membership_through_another_group_says_so(db, alpha):
    data = world()
    data["groups"]["group"] = [group("g", "Clinical team", [FLO])]
    data["conditional_access"]["ca_group"] = [("g", {"displayName": "Clinical team", "members": [FLO, IWAN]})]
    collect(db, alpha, data)
    assert rows(two(db, alpha), "groups") == {"Clinical team": ("Member", "Member through another group")}


def test_a_policy_for_a_group_that_was_not_read_is_not_known(db, alpha):
    data = world()
    data["conditional_access"]["ca_policy"] = [policy("p", "MFA for pilots", includeUsers=[FLO], includeGroups=["g-x"])]
    data["conditional_access"]["ca_group"] = [("g-x", {"displayName": None, "members": None})]
    collect(db, alpha, data)
    c = two(db, alpha)
    assert not rows(c, "policies") and "MFA for pilots (not read)" in c.unread
    assert "Asked for MFA" not in rows(c)


def test_mfa_not_read_for_one_of_them_is_not_a_no(db, alpha):
    data = world()
    del data["mfa_registration"]["mfa_registration"][1]
    collect(db, alpha, data)
    c = two(db, alpha)
    assert not rows(c, "mfa") and "MFA set up and sign-in methods (not read for Iwan)" in c.unread


def test_a_mailbox_nobody_asked_about_is_not_a_no(db, alpha):
    then, now = world(), world()
    then["mailboxes"]["mailbox_permission_coverage"] = [("checked", {"checkedAt": {}})]
    then["mailboxes"]["mailbox_permission"] = []
    collect(db, alpha, then, 10)
    collect(db, alpha, now)
    c = since(db, alpha, 5, IWAN)
    assert not rows(c, "access") and any(x.startswith("Front desk (not read on ") for x in c.unread)


def test_a_licence_microsoft_gave_no_parts_for_is_not_known(db, alpha):
    data = world()
    data["tenant_profile"]["subscribed_sku"][0][1]["servicePlans"] = None
    collect(db, alpha, data)
    c = two(db, alpha)
    assert "Office apps on a computer" not in rows(c)
    assert any("Office apps on a computer" in x and "Florence" in x for x in c.unread)


def test_one_area_that_breaks_leaves_the_others(db, alpha):
    data = world()
    data["groups"]["group"][0][1]["owners"] = 7
    collect(db, alpha, data)
    c = two(db, alpha)
    assert "teams and groups (couldn't be worked out)" in c.unread and rows(c, "licences")


# -- One person on two days -------------------------------------------------------------------------------------


def test_what_is_different_since_a_day(db, alpha):
    then = world(
        inbox_rules={"inbox_rule": []},
    )
    now = world(inbox_rules={"inbox_rule": []})
    now["groups"]["group"][2] = group("g-flo", "Practice managers", [])
    now["users"]["user"][0] = user(FLO, "Florence Iyer", "premium")
    now["inbox_rules"]["inbox_rule"] = [("r1", {"mailboxId": FLO, "displayName": "Tidy", "actions": {"delete": True}})]
    collect(db, alpha, then, 10)
    collect(db, alpha, now)
    c = since(db, alpha, 5)
    assert rows(c, "groups") == {"Practice managers": ("Member", "No")}
    assert rows(c, "licences")["Office apps on a computer"] == ("Not included", "Included")
    assert rows(c, "rules")["Tidy"][0] == "No"
    assert c.said == [f"{c.total} things are different: teams and groups, licences and inbox rules."]
    assert c.columns[1] == "Now"


def test_a_source_not_read_again_since_is_not_called_the_same(db, alpha):
    collect(db, alpha, world(), 10)
    now = world(groups=None)
    collect(db, alpha, now)
    c = since(db, alpha, 5)
    assert any(x.startswith("teams and groups (not read again since") for x in c.unread)
    assert not any("team or group" in x for x in c.same)


def test_a_source_read_again_by_day_has_been_read_again(db, alpha):
    """A read by day keeps the run of the night before it, with a picture only when something changed."""
    collect(db, alpha, world(), 10)
    runs = {r["collector"]: r["id"] for r in db.execute("SELECT id, collector FROM runs WHERE tenant_id = ?", (alpha,))}
    assert any("not read again since" in x for x in since(db, alpha, 5).unread)
    for source in ("users", "groups"):
        db.execute(
            "INSERT INTO day_reads (tenant_id, collector, base_run_id, read_at, next_read_at) VALUES (?, ?, ?, ?, ?)",
            (alpha, source, runs[source], NOW.strftime(ISO), NOW.strftime(ISO)),
        )
    c = since(db, alpha, 5)
    assert not rows(c) and not any("teams and groups" in x or "signing in" in x for x in c.unread)
    found = {"group": {gid: data for gid, data in world()["groups"]["group"] if gid != "g-flo"}}
    day_pictures.save(db, alpha, "groups", runs["groups"], NOW, found, {})
    assert rows(since(db, alpha, 5), "groups") == {"Practice managers": ("Member", "No")}


def test_a_night_read_in_part_is_not_a_change(db, alpha):
    """As What changed does: the last night read in full stands in for one that wasn't."""
    collect(db, alpha, world(), 10)
    collect(db, alpha, world(), 1)
    cut = world()
    cut["admin_roles"]["role_assignment"] = []
    collect(db, alpha, {"admin_roles": cut["admin_roles"]})
    db.execute("UPDATE runs SET status = 'partial' WHERE id = (SELECT MAX(id) FROM runs)")
    assert not rows(since(db, alpha, 5, IWAN), "roles")


def test_somebody_who_was_not_there_yet_has_nothing_to_compare(client, db, alpha):
    then = world()
    then["users"]["user"].pop(0)
    collect(db, alpha, then, 10)
    collect(db, alpha, world())
    assert since(db, alpha, 5) is None
    make_user(db, "admin")
    login(client, "admin")
    day = (NOW - timedelta(days=5)).date().isoformat()
    page = client.get(f"/tenants/{alpha}/users/{FLO}/compare?on={day}")
    assert page.status_code == 200 and "in the list of accounts on" in page.data.decode()


# -- Who sees what ----------------------------------------------------------------------------------------------


def test_job_title_and_department_need_all_users_and_leave_no_trace(db, alpha):
    data = world()
    data["user_details"]["person"][0] = (FLO, {"jobTitle": "Dental Nurse", "department": "Reception"})
    collect(db, alpha, data)
    assert "Dental Nurse" in everything_said(two(db, alpha)) and rows(two(db, alpha), "job")
    closed = two(db, alpha, opens=lambda key: key != "all-users")
    # Exactly what a client whose job titles were never kept would show, but for the line that says so.
    for word in ("Dental Nurse", "Reception", "ob title", "epartment", "All users", "all-users"):
        assert word not in everything_said(closed), word
    tenant = store.get_tenant(db, alpha)
    _, people = cp.choices(db, tenant, FLO, lambda key: False)
    assert people and not any(p.job or p.alike for p in people)
    assert cp.choices(db, tenant, FLO, everything)[1][0].name == "Iwan Ramsbottom"


@pytest.mark.parametrize("entry", cp.AREAS, ids=lambda a: a.key)
def test_an_earlier_day_needs_every_report_that_shows_it(db, alpha, entry):
    """A report that's closed takes its area away before anything is compared, and nothing names it."""
    then, now = world(inbox_rules={"inbox_rule": []}), world(inbox_rules={"inbox_rule": []})
    then["groups"]["group"] = [group("g-secret", "Redundancy plans", [IWAN])]
    then["admin_roles"]["role_assignment"] = []
    collect(db, alpha, then, 10)
    collect(db, alpha, now)
    for closed in entry.reports:
        c = since(db, alpha, 5, IWAN, opens=lambda key, closed=closed: key != closed)
        assert entry.key not in {g.key for g in c.groups}
        if entry.only != "two" and entry.key not in ("job", "mailbox", "their_devices"):  # words in others
            said = "\n".join([*c.unread, *c.same]).lower()
            assert entry.title.lower() not in said
        assert c.always == since(db, alpha, 5, IWAN).always  # the small print is the same for everyone


def test_what_was_wrong_with_a_licence_needs_subscriptions(db, alpha):
    """All users says who held a licence on a day, and Subscriptions whether it worked."""
    then = world()
    then["tenant_profile"]["subscribed_sku"][0][1]["capabilityStatus"] = "Suspended"
    sku = then["tenant_profile"]["subscribed_sku"][0][0]
    then["users"]["user"][0][1]["skuIds"] = [sku]
    broken = {"skuId": "sku-other", "state": "Error", "error": "CountViolation"}
    then["users"]["user"][0][1]["licenceStates"] = [{"skuId": sku, "state": "Active"}, broken]
    now = world()
    now["users"]["user"][0][1]["skuIds"] = [sku]
    collect(db, alpha, then, 10)
    collect(db, alpha, now)
    assert "suspended" in everything_said(since(db, alpha, 5)) and "Not assigned" in everything_said(
        since(db, alpha, 5)
    )
    closed = since(db, alpha, 5, opens=lambda key: key != "subscriptions")
    assert not rows(closed, "licences") and "licence" not in "".join(closed.unread)


def test_nothing_open_for_an_earlier_day_says_nothing(db, alpha):
    collect(db, alpha, world(), 10)
    collect(db, alpha, world())
    c = since(db, alpha, 5, opens=lambda key: False)
    assert (c.groups, c.same, c.unread, c.said) == ([], [], [], ["There's nothing to compare yet."])


def test_the_helpdesk_sees_an_earlier_day_without_the_groups_they_cannot_open(client, db, alpha):
    then = world()
    then["groups"]["group"].append(group("g-secret", "Redundancy plans", [FLO]))
    then["users"]["user"][0] = user(FLO, "Florence Iyer", "premium")
    collect(db, alpha, then, 10)
    collect(db, alpha, world())
    day = (NOW - timedelta(days=5)).date().isoformat()
    make_user(db, "admin")
    role_user(db, "desk", "first_line", tenants=[alpha])
    url = f"/tenants/{alpha}/users/{FLO}/compare?on={day}"
    login(client, "admin")
    assert "Redundancy plans" in client.get(url).data.decode()
    client.post("/logout")
    login(client, "desk")
    assert client.get(f"/tenants/{alpha}/data/group-membership").status_code == 403
    page = client.get(url)
    assert page.status_code == 200 and "Microsoft 365 Business Premium" in page.data.decode()
    body = page.data.decode().split('class="toolbar report-title"')[-1]
    assert "Redundancy plans" not in body and "teams and groups" not in body.lower()


def test_both_people_must_be_the_clients_own(client, db, two_tenants):
    alpha, bravo = two_tenants
    collect(db, alpha, world())
    other = world()
    other["users"]["user"] = [user("p-bravo", "Bravo Secret", "basic")]
    collect(db, bravo, other)
    make_user(db, "admin")
    role_user(db, "desk", "first_line", tenants=[alpha])
    for who in ("admin", "desk"):  # even somebody who sees both clients
        login(client, who)
        for path in (
            f"/tenants/{alpha}/users/{FLO}/compare?with=p-bravo",
            f"/tenants/{alpha}/users/p-bravo/compare?with={FLO}",
            f"/tenants/{alpha}/users/p-bravo/compare",
            f"/tenants/{alpha}/users/{FLO}/compare?with=nobody",
        ):
            answer = client.get(path)
            assert answer.status_code == 404 and "Bravo Secret" not in answer.data.decode(), (who, path)
        assert "Bravo Secret" not in client.get(f"/tenants/{alpha}/users/{FLO}/compare").data.decode()
        client.post("/logout")
    login(client, "desk")
    assert client.get(f"/tenants/{bravo}/users/p-bravo/compare?with=p-bravo").status_code in (403, 404)


def test_a_clients_own_people_do_not_get_it(client, db, alpha, full_client_portal):
    collect(db, alpha, world())
    make_user(db, "theirs", role="client", tenants=[alpha])
    login(client, "theirs")
    page = client.get(f"/tenants/{alpha}/users/{FLO}")
    assert page.status_code == 200 and f"{FLO}/compare" not in page.data.decode()
    assert client.get(f"/tenants/{alpha}/users/{FLO}/compare?with={IWAN}").status_code == 403


# -- The pages --------------------------------------------------------------------------------------------------


def test_the_pages(client, db, alpha):
    data = world()
    data["users"]["user"][1] = user(IWAN, "Iwan <b>Rams</b>", "premium")
    collect(db, alpha, data)
    make_user(db, "admin")
    login(client, "admin")
    base = f"/tenants/{alpha}/users/{FLO}"
    assert f'href="{base}/compare"' in client.get(base).data.decode()
    pick = client.get(f"{base}/compare").data.decode()
    assert f"{base}/compare?with={IWAN}" in pick and f"{base}/compare?with={FLO}" not in pick
    assert client.get(f"{base}/compare?with={FLO}").status_code == 200  # themselves: pick again
    page = client.get(f"{base}/compare?with={IWAN}").data.decode()
    assert f"/users/{IWAN}/compare?with={FLO}" in page and "Clinical team" in page and "<b>Rams" not in page
    assert "missing" not in page.split('class="toolbar report-title"')[-1].lower()
    for raw in ("nonsense", (NOW + timedelta(days=3)).date().isoformat()):
        assert "Pick a day before today" in client.get(f"{base}/compare?on={raw}").data.decode()
