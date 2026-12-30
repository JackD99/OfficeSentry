"""A setting that looks right next to a record of what happened: old sign-ins, sign-ins without MFA or from a device
nobody manages, device codes, SMTP AUTH, apps people approved for themselves, and what they made or enrolled. Only what
got past a setting while it was in force counts, and a pass says what it rests on."""

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import adminactivity, events, findings, grades, happened, past_policy, standards, store, tenant_groups
from officesentry.checks import evaluate
from officesentry.reports import baseline_readings, evidence, monthly_review, our_standard, schemes
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd

NOW = datetime.now(UTC).replace(microsecond=0)
ANN, BOB, GLASS, GUEST = "u-ann", "u-bob", "u-glass", "u-guest"
EVERYONE = {"includeUsers": ["All"]}
ALL_APPS = {"includeApplications": ["All"]}


def iso(days: float) -> str:
    return (NOW - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")


def policy(name, grant, *, state="enabled", changed=300, users=EVERYONE, **conditions):
    return name, {
        "id": name,
        "displayName": name,
        "state": state,
        "createdDateTime": iso(400),
        "modifiedDateTime": iso(changed),
        "conditions": {"users": users, "applications": ALL_APPS, "clientAppTypes": ["all"], **conditions},
        "grantControls": {"operator": "OR", "builtInControls": list(grant)},
    }


def mfa(**more):
    return policy("MFA for all", ["mfa"], **more)


def legacy(**more):
    return policy("Block old sign-ins", ["block"], clientAppTypes=["exchangeActiveSync", "other"], **more)


def device(**more):
    return policy("Managed devices", ["compliantDevice", "domainJoinedDevice"], **more)


def codes(**more):
    return policy("Block codes", ["block"], authenticationFlows={"transferMethods": "deviceCodeFlow"}, **more)


class Client:
    def __init__(self, db, tenant_id):
        self.db, self.id = db, tenant_id
        store.set_capabilities(db, tenant_id, {"entra_p1": True, "intune": True, "exchange": True})

    def put(self, collector, days=0.0, status="succeeded", **kinds):
        """One data source as it was read ``days`` ago."""
        run = store.enqueue_run(self.db, self.id, collector)
        self.db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (run,))
        for kind, rows in kinds.items():
            store.add_objects(self.db, run, kind, rows)
        store.finish_run(self.db, run, status)
        self.db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (iso(days), run))
        self.db.commit()

    def people(self, *extra):
        rows = [(ANN, "ann@x.com", "Member"), (BOB, "bob@x.com", "Member"), (GUEST, "guest@y.com", "Guest"), *extra]
        self.put(
            "users",
            user=[(i, {"userPrincipalName": n, "userType": t, "accountEnabled": True}) for i, n, t in rows],
        )
        role = {
            "principalId": ANN,
            "principalType": "user",
            "roleName": "Global Administrator",
            "roleDefinitionId": "ga",
            "privileged": True,
            "assignment": "active",
            "userPrincipalName": "ann@x.com",
        }
        self.put("admin_roles", role_assignment=[("r1", role)])

    def policies(self, *rows, days=0.0, defaults=False, groups=()):
        self.put(
            "conditional_access",
            days,
            ca_policy=list(rows),
            security_defaults=[("d", {"isEnabled": defaults})],
            ca_group=[(g, {"displayName": g, "members": m}) for g, m in groups],
        )

    def old_sign_in(self, who=BOB, name="bob@x.com", days=3.0, succeeded=4, client="IMAP4", status="succeeded"):
        row = {"user": name, "userId": who, "client": client, "succeeded": succeeded, "failed": 9}
        row["lastSuccess"] = iso(days) if succeeded else None
        state = [("status", {"available": True, "since": iso(30)})]
        self.put("legacy_signins", status=status, legacy_signin_status=state, legacy_signin=[("l", row)])

    def got_in(self, *rows, asked=(), known=5, missing=False, since=30):
        """What the sign-in collector counted, for the policies in ``asked``."""
        what = {k: [n for n, p in asked if past_policy.asks(p, k)] for k in past_policy.KINDS}
        status = {
            "since": iso(30),
            "missing": missing,
            "asked": what,
            "known": dict.fromkeys(past_policy.KINDS, known),
            "knownFrom": dict.fromkeys(past_policy.KINDS, iso(since)) if known else {},
        }
        self.put(
            "sign_ins",
            sign_in_status=[("status", {"available": True})],
            sign_in_policy_status=[("status", {"knownFrom": iso(30)})],
            past_policy_status=[("status", status)],
            past_policy_sign_in=[(f"{r['what']}|{r['userId']}", r) for r in rows],
        )

    @property
    def tenant(self):
        return store.get_tenant(self.db, self.id)

    def results(self):
        return {r.key: r for r in evaluate(TenantSnapshot(self.db, self.tenant), NOW)}

    def answer(self, key):
        return next(a for a in evidence.build(self.db, self.tenant, NOW).answers if a.key == key)


def past(what, who=BOB, name="bob@x.com", days=3.0, n=2):
    return {"what": what, "user": name, "userId": who, "signIns": n, "last": iso(days), "apps": ["Exchange Online"]}


@pytest.fixture
def client(db, two_tenants):
    c = Client(db, two_tenants[0])
    c.people()
    return c


# -- Old ways of signing in --------------------------------------------------------------------------------


def test_an_old_sign_in_past_the_block_fails_the_check_and_says_both_facts(client):
    client.policies(legacy(), days=20)
    client.policies(legacy())
    client.old_sign_in()
    r = client.results()["legacy_auth_blocked"]
    assert r.status == "fail" and [f.subject for f in r.findings] == ["bob@x.com"]
    assert 'Blocked by "Block old sign-ins", but 1 account still signed in with an old protocol' in r.summary
    assert "Signed in with IMAP 4 times" in r.findings[0].detail and r.findings[0].seen
    assert r.findings[0].severity == "medium"
    client.old_sign_in(ANN, "ann@x.com")
    f = client.results()["legacy_auth_blocked"].findings[0]
    assert f.severity == "high" and "Holds an admin role" in f.detail


def test_its_not_a_pass_in_the_grade_the_standard_or_an_insurance_answer(client):
    client.policies(legacy(), days=20)
    client.policies(legacy())
    client.old_sign_in(ANN, "ann@x.com")
    answer = client.answer("legacy_auth")
    assert answer.answer == "Partly"
    assert "Blocked by" in answer.why and "but 1 account still" in answer.why and "No enabled policy" not in answer.why
    insurance = schemes.assess(client.db, client.tenant, "insurance", now=NOW)
    [gap] = [c.gap_summary for c in insurance.controls if "old protocol" in c.gap_summary]
    assert gap.count("1 account still signed in") == 1
    # Whoever a pack goes to reads how many, not who signed in and when: that's in the findings.
    for key in schemes.SCHEMES:
        pack = schemes.assess(client.db, client.tenant, key, now=NOW)
        said = str([(c.evidence, c.gaps, c.reason, c.answer and c.answer.text) for c in pack.controls])
        assert "Signed in with IMAP" not in said, key
    review = monthly_review.build(client.db, client.tenant, NOW)
    assert "legacy_auth_blocked" in {r.key for r in review.failing}
    group = tenant_groups.create(client.db, {"name": "All", "category": "Tier", "description": ""}, "sam")
    tenant_groups.set_members(client.db, group, [client.id])
    standards.save(client.db, None, "Ours", {"legacy_auth_blocked"}, [group], "sam")
    [row] = our_standard.build(client.db, [client.tenant], NOW).rows
    assert (row.result, [i.key for i in row.having(our_standard.MISSING)]) == ("below", ["legacy_auth_blocked"])
    assert "legacy_auth_blocked" in str(grades.assess(client.db, client.tenant, NOW))
    client.old_sign_in(succeeded=0)
    unread = client.answer("legacy_auth")  # no Exchange data yet, so nobody knows about SMTP AUTH
    assert unread.answer == "Not known" and "Not checked: SMTP AUTH" in unread.why
    exchange(client)
    assert client.answer("legacy_auth").answer == "Yes"


def test_a_blocked_sign_in_is_the_policy_working(client):
    client.policies(legacy(), days=20)
    client.policies(legacy())
    client.old_sign_in(succeeded=0)
    r = client.results()["legacy_auth_blocked"]
    assert (
        r.status == "pass"
        and r.summary.endswith(", and nobody has got in with an old protocol in the last 30 days")
        and "setting alone" not in r.summary
    )


def test_one_from_before_the_policy_was_on_doesnt_count(client):
    client.policies(legacy(state="disabled"), days=10)
    client.policies(legacy(state="disabled"), days=4)
    client.policies(legacy(changed=2), days=1)
    client.policies(legacy(changed=2))
    client.old_sign_in(days=3)
    r = client.results()["legacy_auth_blocked"]
    assert r.status == "pass" and "1 account last signed in with an old protocol on" in r.summary
    assert "before it was on" in r.summary
    client.old_sign_in(days=1.5)  # switched on half a day before: Microsoft may not have been asking yet
    assert client.results()["legacy_auth_blocked"].status == "pass"
    client.old_sign_in(days=0.1)
    assert client.results()["legacy_auth_blocked"].status == "pass"  # the last read a day before still has it on day 1


def test_a_policy_switched_off_for_a_few_days_let_them_in(client):
    client.policies(legacy(), days=10)
    client.policies(legacy(state="disabled"), days=5)
    client.policies(legacy(changed=2), days=1)
    client.policies(legacy(changed=2))
    client.old_sign_in(days=5.5)
    assert client.results()["legacy_auth_blocked"].status == "pass"


def test_a_new_client_goes_by_when_microsoft_says_the_policy_last_changed(client):
    client.policies(legacy(changed=60))
    client.old_sign_in()
    assert client.results()["legacy_auth_blocked"].status == "fail"
    client.policies(legacy(changed=2))
    client.db.execute("DELETE FROM runs WHERE collector = 'conditional_access' AND id < (SELECT MAX(id) FROM runs)")
    r = client.results()["legacy_auth_blocked"]
    assert r.status == "pass" and "can't tell whether it was on by then" in r.summary


def test_somebody_the_policy_leaves_out_isnt_blocked(client):
    glass = (GLASS, "scan@x.com", "Member")
    client.people(glass)
    client.policies(legacy(users={**EVERYONE, "excludeUsers": [GLASS]}))
    client.old_sign_in(GLASS, "scan@x.com", client="Authenticated SMTP")
    [f] = client.results()["legacy_auth_blocked"].findings
    assert f.detail.startswith('Left out of "Block old sign-ins". Signed in with SMTP AUTH')
    client.old_sign_in(GLASS, "scan@x.com", succeeded=0)
    assert client.results()["legacy_auth_blocked"].status == "pass"


@pytest.mark.parametrize("state", [None, False])
def test_without_a_sign_in_log_the_pass_says_its_the_setting_alone(client, state):
    client.policies(legacy())
    if state is not None:
        client.put("legacy_signins", legacy_signin_status=[("status", {"available": state})])
    r = client.results()["legacy_auth_blocked"]
    assert r.status == "pass" and "(from the setting alone: " in r.summary
    assert "from the setting alone" in client.answer("legacy_auth").why


def test_a_log_read_in_part_backs_nothing_up_and_still_says_who_got_in(client):
    client.policies(legacy())
    client.old_sign_in(succeeded=0, status="partial")
    assert "(from the setting alone: part of" in client.results()["legacy_auth_blocked"].summary
    client.old_sign_in(status="partial")
    assert client.results()["legacy_auth_blocked"].status == "fail"


def test_security_defaults_are_compared_too(client):
    client.policies(defaults=True, days=20)
    client.policies(defaults=True)
    client.old_sign_in()
    r = client.results()["legacy_auth_blocked"]
    assert r.status == "fail" and r.summary.startswith("Security Defaults block legacy authentication, but")


# -- MFA, devices and codes --------------------------------------------------------------------------------


def test_a_password_alone_past_an_mfa_policy_fails_for_the_person_and_the_admin(client):
    client.policies(mfa(), days=20)
    client.policies(mfa())
    client.got_in(past("mfa", ANN, "ann@x.com"), asked=[mfa()])
    results = client.results()
    for key, severity in (("mfa_enforced", "medium"), ("admins_ca_mfa", "high")):
        [f] = results[key].findings
        assert (f.subject, f.severity, f.seen) == ("ann@x.com", severity, True)
        assert "with only a password" in results[key].summary
    for key in ("mfa_remote", "mfa_privileged"):
        answer = client.answer(key)
        assert answer.answer == "Partly" and "But 1 account still signed in with only a password" in answer.why
    client.got_in(past("mfa"), asked=[mfa()])
    assert client.results()["admins_ca_mfa"].status == "pass"  # Bob holds no role
    client.got_in(asked=[mfa()])
    assert client.results()["mfa_enforced"].summary.endswith(
        "nobody has signed in with only a password in the last 30 days"
    )
    assert client.answer("mfa_remote").answer == "Yes"


def test_someone_in_the_excluded_group_when_it_happened_wasnt_asked(client):
    rule = mfa(users={**EVERYONE, "excludeGroups": ["pilots"]})
    client.policies(rule, days=20, groups=[("pilots", [BOB])])
    client.policies(rule, days=2, groups=[("pilots", [BOB])])
    client.policies(rule, groups=[("pilots", [])])
    client.got_in(past("mfa"), asked=[rule])
    assert not [f for f in client.results()["mfa_enforced"].findings if f.seen]
    client.policies(rule, days=0, groups=[("pilots", [BOB])])  # nor is he covered now
    assert not [f for f in client.results()["mfa_enforced"].findings if f.seen]


def test_a_policy_that_leaves_out_places_is_one_finding(client):
    rule = mfa(locations={"includeLocations": ["All"], "excludeLocations": ["AllTrusted"]})
    client.policies(rule, days=20)
    client.policies(rule)
    client.got_in(past("mfa"), past("mfa", ANN, "ann@x.com"), asked=[rule])
    [f] = client.results()["mfa_enforced"].findings
    assert f.subject == "MFA for all" and "ann@x.com and bob@x.com signed in with only a password" in f.detail


@pytest.mark.parametrize(
    "how, why",
    [
        ({"known": 0}, "no sign-in in the last 30 days says enough"),
        ({"missing": True}, "hasn't been read yet"),
        ({"since": 5}, "only been compared since"),
        ({"asked": []}, "newer than the sign-ins last read"),
    ],
)
def test_an_mfa_pass_nothing_backs_up_says_so(client, how, why):
    client.policies(mfa())
    client.got_in(**{"asked": [mfa()], **how})
    r = client.results()["mfa_enforced"]
    assert r.status == "pass" and "(from the setting alone: " in r.summary and why in r.summary


def test_a_device_nobody_manages_past_the_policy_that_asks_for_one(client):
    client.put("devices", intune_status=[("s", {"available": True})])
    client.policies(device(), days=20)
    client.policies(device())
    client.got_in(asked=[device()])
    assert client.results()["ca_device_required"].status == "pass"
    client.got_in(past("device"), past("device", GUEST, "guest@y.com"), asked=[device()])
    r = client.results()["ca_device_required"]
    assert r.status == "fail" and [f.subject for f in r.findings] == ["bob@x.com"]  # a guest uses their own


def test_a_device_code_past_its_block(client):
    client.policies(codes(), days=20)
    client.policies(codes())
    client.got_in(past("code"), asked=[codes()])
    r = client.results()["device_code_blocked"]
    assert r.status == "fail" and r.findings[0].subject == "bob@x.com"
    leaving = codes(users={**EVERYONE, "excludeUsers": [BOB]})  # which is what leaving an account out is for
    client.policies(leaving)
    assert client.results()["device_code_blocked"].status == "pass"


# -- What's counted from the sign-in log -------------------------------------------------------------------


def signin(n, applied, *, across="none", need="singleFactorAuthentication", app_id="app", **more):
    row = gd._signin(n, iso(2 + n / 100), f"p{n}@x.com", f"p{n}")
    row |= {"appId": app_id, "authenticationRequirement": need, "isInteractive": True, **more}
    row["deviceDetail"] = {**row["deviceDetail"], "isManaged": False, "isCompliant": False, "deviceId": ""}
    if across:
        row["crossTenantAccessType"] = across
    if applied is not None:
        row["appliedConditionalAccessPolicies"] = [{"id": i, "displayName": i, "result": r} for i, r in applied.items()]
    return row


def counted(db, tenant_id, policies, rows, what="mfa"):
    events.add_signins(events.root(db), events.tenant_key(db, tenant_id, create=True), rows)
    tally = past_policy.Tally([{**p, "_id": i} for i, p in policies])
    tally.count(events.got_in(db, tenant_id, NOW - timedelta(days=30), NOW))
    return {r["user"] for _, r in tally.rows() if r["what"] == what}, tally


def test_only_a_sign_in_no_mfa_policy_applied_to_counts(db, two_tenants):
    windows = next(iter(past_policy.SETS_UP))
    rows = [
        signin(1, {}),
        signin(2, {"MFA for all": "notApplied"}),
        signin(3, {"MFA for all": "success"}),  # they'd done it a moment ago
        signin(4, {"Risky": "success"}),  # met another policy that asks for MFA
        signin(5, None),  # Microsoft didn't say
        signin(6, {}, across="passthrough"),  # another organisation's policies count there
        signin(7, {}, across=None),  # stored before that was asked for
        signin(8, {}, app_id=windows),
        signin(9, {}, need="multiFactorAuthentication"),
        signin(10, {}, isInteractive=False),
        signin(11, {}, status={"errorCode": 53003, "failureReason": "Blocked"}),
    ]
    risky = policy("Risky", ["mfa"], signInRiskLevels=["high"])
    who, tally = counted(db, two_tenants[0], [mfa(), risky], rows)
    assert who == {"p1@x.com", "p2@x.com"}
    status = tally.status(NOW - timedelta(days=30), NOW, False)
    assert status["asked"]["mfa"] == ["MFA for all"] and status["known"]["mfa"] == 5
    assert not counted(db, two_tenants[1], [mfa()], [])[0]


def test_a_policy_that_leaves_an_app_out_proves_nothing(db, two_tenants):
    name, rule = mfa()
    rule["conditions"]["applications"] = {**ALL_APPS, "excludeApplications": ["d4ebce55-015a-49b5-a083-c84d1797ae8c"]}
    assert counted(db, two_tenants[0], [(name, rule)], [signin(1, {})])[0] == set()


# -- Exchange, apps and what people do for themselves ------------------------------------------------------


def exchange(client, days=0.0, off=True, own=()):
    client.put(
        "mailboxes",
        days,
        exchange_status=[("s", {"available": True})],
        mail_settings=[("s", {"SmtpClientAuthenticationDisabled": off})],
        cas_mailbox=[
            (i, {"PrimarySmtpAddress": n, "SmtpClientAuthenticationDisabled": False if n in own else None})
            for i, n in ((ANN, "ann@x.com"), (BOB, "bob@x.com"))
        ],
        mailbox=[],
    )


def test_smtp_auth_thats_off_and_used_all_the_same(client):
    exchange(client, days=20)
    exchange(client)
    client.old_sign_in(client="Authenticated SMTP")
    [f] = client.results()["smtp_auth"].findings
    assert f.severity == "low" and "though it should be off" in f.detail
    client.old_sign_in(client="IMAP4")
    assert client.results()["smtp_auth"].status == "pass"
    exchange(client, own=["bob@x.com"])
    client.old_sign_in(client="Authenticated SMTP", days=0.2)
    assert "switched on for this mailbox itself" in client.results()["smtp_auth"].findings[0].detail


def test_smtp_auth_used_before_it_was_turned_off(client):
    exchange(client, days=20, off=False)
    exchange(client, days=1)
    exchange(client)
    client.old_sign_in(client="Authenticated SMTP")
    assert client.results()["smtp_auth"].status == "pass"


def settings(client, days=0.0, consent=(), **more):
    row = {
        "permissionGrantPolicies": [f"ManagePermissionGrantsForSelf.{c}" for c in consent],
        "allowedToCreateApps": False,
        "allowInvitesFrom": "adminsAndGuestInviters",
        **more,
    }
    client.put("tenant_policies", days, authorization_policy=[("p", row)])


def audited(client, *rows, themselves=()):
    window = {"available": True, "selfService": True}
    client.put(
        "admin_activity", audit_window=[("window", window)], admin_event=list(rows), self_service=list(themselves)
    )


def approval(who=BOB, name="bob@x.com", days=3.0, personal=("Mail.Read",), app="other", **more):
    return (
        f"e-{who}",
        {
            "kind": "consent",
            "result": "success",
            "actor": name,
            "actor_type": "user",
            "actor_id": who,
            "for_id": who,
            "personal": list(personal),
            "targets": ["PDF Maker"],
            "app_ids": [app],
            "time": iso(days),
            **more,
        },
    )


def test_an_app_somebody_approved_although_consent_is_off(client):
    settings(client, days=20)
    settings(client)
    audited(client, approval())
    r = client.results()["user_consent"]
    assert r.status == "fail" and "PDF Maker" in r.findings[0].detail and r.findings[0].subject == "bob@x.com"
    for harmless in (
        approval(ANN, "ann@x.com"),
        approval(for_id=ANN),
        approval(result="failure"),
        approval(days=25),
        approval(consent="Admin consent"),
    ):
        audited(client, harmless)
        assert client.results()["user_consent"].status == "pass", harmless


def test_a_small_approval_is_what_limited_consent_allows(client):
    for days in (20, 0):
        settings(client, days, consent=["microsoft-user-default-low"])
    audited(client, approval(personal=()))
    assert client.results()["user_consent"].status == "pass"
    audited(client, approval())
    assert client.results()["user_consent"].status == "fail"


@pytest.mark.parametrize(
    "what, check", [(adminactivity.REGISTERED_APP, "app_registration"), (adminactivity.INVITED_GUEST, "guest_invites")]
)
def test_what_people_did_for_themselves_past_a_setting(client, what, check):
    settings(client, days=20)
    settings(client)
    row = {"what": what, "user": "bob@x.com", "userId": BOB, "times": 2, "last": iso(3), "made": ["Thing"]}
    audited(client, themselves=[("a", row)])
    r = client.results()[check]
    assert r.status == "fail" and r.findings[0].subject == "bob@x.com" and "Thing 2 times" in r.findings[0].detail
    audited(client, themselves=[("a", {**row, "user": "ann@x.com", "userId": ANN})])
    r = client.results()[check]
    assert r.status == "pass" and "nobody else has" in r.summary


def test_a_member_may_invite_a_guest_and_a_guest_may_not(client):
    for days in (20, 0):
        settings(client, days, allowInvitesFrom="adminsGuestInvitersAndAllMembers")
    row = {"what": "guest", "user": "bob@x.com", "userId": BOB, "times": 1, "last": iso(3), "made": []}
    audited(client, themselves=[("a", row)])
    assert client.results()["guest_invites"].status == "pass"
    audited(client, themselves=[("a", {**row, "userId": GUEST, "user": "guest@y.com"})])
    assert client.results()["guest_invites"].status == "fail"


def _event(activity, category, by=BOB, result="success", **target):
    return {
        "activityDisplayName": activity,
        "category": category,
        "activityDateTime": iso(1),
        "result": result,
        "initiatedBy": {"user": {"id": by, "userPrincipalName": f"{by}@x.com"}, "app": None},
        "targetResources": [{"displayName": "Thing", **target}],
    }


def test_what_the_audit_log_says_people_did_for_themselves():
    rows = adminactivity.self_service(
        [
            _event("Add application", "ApplicationManagement"),
            _event("Add application", "ApplicationManagement"),
            _event("Add application", "ApplicationManagement", result="failure"),
            _event("Add group", "GroupManagement", groupType="unifiedGroups"),
            _event("Add group", "GroupManagement", by=ANN, groupType="azureAD"),  # a security group
            _event("Invite external user", "UserManagement"),
            {**_event("Add application", "ApplicationManagement"), "initiatedBy": {"app": {"displayName": "Sync"}}},
        ]
    )
    assert {(r["what"], r["userId"], r["times"]) for _, r in rows} == {
        ("app", BOB, 2),
        ("group", BOB, 1),
        ("guest", BOB, 1),
    }


def enrolment(client, days=0.0, blocked=True):
    rule = {"blocked": False, "personalBlocked": blocked}
    row = {"default": True, "name": "Default", "platforms": {"windows": rule, "mac": rule, "androidForWork": rule}}
    client.put("autopilot", days, autopilot_status=[("s", {"restrictions": "read"})], enrolment_policy=[("d", row)])


def test_a_personal_computer_enrolled_since_they_were_blocked(client):
    enrolment(client, days=20)
    enrolment(client)

    def enrolled(days, system="Windows"):
        row = {"deviceName": "PC", "operatingSystem": system, "enrolledDateTime": iso(days)}
        row["managedDeviceOwnerType"] = "personal"
        client.put("devices", intune_status=[("s", {"available": True})], managed_device=[("m", row)])
        return client.results()["personal_enrolment"].status

    assert enrolled(3) == "fail"
    assert enrolled(3, "Android") == "pass"  # one with a work profile is personal whatever the policy says
    assert enrolled(25) == "pass" and enrolled(90) == "pass"  # from before


# -- Findings ----------------------------------------------------------------------------------------------


def test_an_upgrade_tells_nobody_and_a_new_one_is_news(client, monkeypatch):
    client.policies(legacy(), days=20)
    client.policies(legacy())
    client.old_sign_in(succeeded=0)
    findings.sync(client.db, client.tenant, NOW)
    client.db.execute("UPDATE check_revisions SET revised = '2.10'")
    client.old_sign_in()
    assert findings.sync(client.db, client.tenant, NOW, alert=True)["opened"] == []
    client.old_sign_in(ANN, "ann@x.com")
    assert len(findings.sync(client.db, client.tenant, NOW, alert=True)["opened"]) >= 1


def test_a_check_waits_for_the_first_sign_ins_to_be_compared(client):
    client.put("sign_ins", sign_in_status=[("status", {"available": True})])
    assert not happened.compared(TenantSnapshot(client.db, client.tenant))
    client.got_in()
    assert happened.compared(TenantSnapshot(client.db, client.tenant))


# -- Microsoft's baseline ----------------------------------------------------------------------------------


def baseline(client, reads):
    return reads(TenantSnapshot(client.db, client.tenant), NOW)


def test_microsofts_baseline_isnt_met_when_an_old_sign_in_got_past(client):
    for days in (20, 0):
        client.policies(legacy(), days=days)
    client.old_sign_in(succeeded=0)
    assert baseline(client, baseline_readings.legacy_sign_ins).state == schemes.PASS
    client.old_sign_in()
    for defaults in (False, True):
        if defaults:
            for days in (20, 0):
                client.policies(days=days, defaults=True)
        found = baseline(client, baseline_readings.legacy_sign_ins)
        assert found.state == schemes.PARTLY and found.reach
        assert found.gaps[-1].startswith("But 1 account still signed in with an old protocol, last on ")
        assert "bob" not in " ".join(found.gaps)


def test_microsofts_baseline_isnt_met_when_somebody_approved_an_app(client):
    settings(client, days=20)
    settings(client)
    audited(client)
    assert baseline(client, baseline_readings.user_consent).state == schemes.PASS
    audited(client, approval())
    found = baseline(client, baseline_readings.user_consent)
    assert found.state == schemes.PARTLY and found.gaps[-1].startswith("But 1 account still approved an app, last on ")


def test_microsofts_baseline_isnt_met_when_somebody_got_in_without_mfa_or_a_managed_device(client):
    rules = [mfa(), policy("Compliant devices", ["compliantDevice"])]
    for days in (20, 0):
        client.policies(*rules, days=days)
    client.put("devices", intune_status=[("status", {"available": True})], managed_device=[])
    reads = {"mfa": baseline_readings.enrolment_mfa, "device": baseline_readings.rooms_need_compliant_device}
    sku = {"skuId": "room", "skuPartNumber": "Microsoft_Teams_Rooms_Pro"}
    client.put("tenant_profile", subscribed_sku=[("room", sku)])
    room = {"userPrincipalName": "bob@x.com", "userType": "Member", "accountEnabled": True, "skuIds": ["room"]}
    client.put("users", user=[(BOB, room)])
    client.got_in(asked=rules)
    for reading in reads.values():
        assert baseline(client, reading).state == schemes.PASS
    client.got_in(past("mfa"), past("device"), asked=rules)
    for what, did in (("mfa", "signed in with only a password"), ("device", "signed in from another device")):
        found = baseline(client, reads[what])
        assert found.state == schemes.PARTLY and found.gaps == (found.gaps[0],)
        assert found.gaps[0].startswith(f"But 1 account still {did}, last on ")
