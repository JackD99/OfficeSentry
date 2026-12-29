"""What one fix answers. Every entry of the list is made to happen in stored data and all the checks are run again:
exactly the findings it names have to close, and nothing may open."""

from datetime import UTC, datetime, timedelta
from json import dumps

import pytest

from officesentry import findings, store
from officesentry.checks import evaluate
from officesentry.reports import finding_groups, one_fix
from officesentry.reports.data_reports import everything
from tests.changed import Changed
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime.now(UTC)
OLD = (NOW - timedelta(days=400)).strftime("%Y-%m-%dT%H:%M:%SZ")
WHO = "who-1"
ROLE = {"principalType": "user", "privileged": True, "assignment": "active", "roleName": "User Administrator"}


def _account(name="new.person", methods=(), role=False, box="", **user):
    """The stored records of one more account: {(collector, kind): its record}."""
    upn = f"{name}@x.com"
    user = {
        "_id": WHO,
        "userPrincipalName": upn,
        "displayName": name,
        "userType": "Member",
        "accountEnabled": True,
        "licensed": False,
        "skuIds": [],
        "signInActivityAvailable": True,
        "lastSignInDateTime": OLD,
        "createdDateTime": OLD,
    } | user
    known = {"_id": WHO, "userPrincipalName": upn, "userType": user["userType"].lower()}
    known |= {"methodsRegistered": list(methods), "isMfaRegistered": bool(methods), "isMfaCapable": bool(methods)}
    records = {("users", "user"): user, ("mfa_registration", "mfa_registration"): known}
    if role:
        records["admin_roles", "role_assignment"] = {"_id": "r-1", "principalId": WHO, "userPrincipalName": upn} | ROLE
    if box:
        records["mailboxes", "mailbox"] = {
            "_id": WHO,
            "ExternalDirectoryObjectId": WHO,
            "PrimarySmtpAddress": upn,
            "RecipientTypeDetails": box,
        }
    return records


SEEN = {"lastSignInDateTime": NOW.strftime("%Y-%m-%dT%H:%M:%SZ")}
KEY = {"methodsRegistered": ["fido2SecurityKey"], "isMfaRegistered": True, "isMfaCapable": True}
USER, MFA = ("users", "user"), ("mfa_registration", "mfa_registration")
BLOCKED = {USER: {"accountEnabled": False}}
UNLICENSED = {USER: {"accountEnabled": False, "licensed": False, "skuIds": []}}
GONE = {USER: None, MFA: None}
TEAM = {"_id": "g-9", "displayName": "Team", "kind": "microsoft365", "isTeam": True, "examined": True}
LEFT = {"enabledOwnerCount": 0, "owners": [{"id": WHO, "type": "user", "enabled": False}]}
SITE = {"_id": "s-9", "name": "Site", "url": "https://x.sharepoint.com/sites/s9", "ownerSource": "sharepoint"}
# (the entry, the account as it is, the one change, the checks whose findings it answers)
CASES = {
    "a key for an admin with nothing": (
        "security_key",
        _account(role=True, **SEEN),
        {MFA: KEY},
        {"admin_mfa", "users_mfa_registered", "admin_phishing_resistant"},
    ),
    "a key for an emergency account": (
        "security_key",
        _account("breakglass", role=True, **SEEN),
        {MFA: KEY},
        {"admin_mfa", "users_mfa_registered", "admin_phishing_resistant"},
    ),
    "a key for an admin with only a phone": (
        "security_key",
        _account(methods=["mobilePhone"], role=True, **SEEN),
        {MFA: KEY},
        {"phone_only_mfa", "admin_phishing_resistant"},
    ),
    "a shared mailbox nobody signs in to": (
        "shared_mailbox",
        _account("info", box="SharedMailbox"),
        BLOCKED,
        {"shared_mailbox_signin", "stale_users", "users_mfa_registered"},
    ),
    "a shared mailbox with only a phone": (
        "shared_mailbox",
        _account("info", methods=["mobilePhone"], box="SharedMailbox", **SEEN),
        BLOCKED,
        {"shared_mailbox_signin", "phone_only_mfa"},
    ),
    "an invitation nobody took up": (
        "guest",
        _account("pat_supplier#EXT#", userType="Guest", externalUserState="PendingAcceptance"),
        GONE,
        {"pending_guests", "stale_users"},
    ),
    "an unused account": ("unused", _account(), BLOCKED, {"stale_users", "users_mfa_registered"}),
    "an unused account with only a phone": (
        "unused",
        _account(methods=["mobilePhone"]),
        BLOCKED,
        {"stale_users", "phone_only_mfa"},
    ),
    "an unused account with a licence": (
        "unused_licensed",
        _account(licensed=True, skuIds=["sku-bp"]),
        UNLICENSED,
        {"stale_users", "users_mfa_registered"},
    ),
    "an unused account with a licence and only a phone": (
        "unused_licensed",
        _account(licensed=True, skuIds=["sku-bp"], methods=["mobilePhone"]),
        UNLICENSED,
        {"stale_users", "phone_only_mfa"},
    ),
}


@pytest.fixture
def tenant(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    return store.get_tenant(db, alpha)


def _with(db, tenant, records, change=None):
    """The client's snapshot with this account in it, after ``change`` ({records: what's put right, or None})."""
    change = change or {}

    def adds(source, record):
        put = change.get(source, {})
        return lambda rows: rows if put is None else [*rows, record | put]

    return Changed(db, tenant, {source: adds(source, record) for source, record in records.items()})


def _found(snap):
    return {(r.key, f.object_id): f for r in evaluate(snap, NOW) for f in r.findings}


def _group(snap, found, opens=everything):
    """The account's group of findings, as the page makes it from the stored ones."""
    rows = [
        {"id": n, "rule_key": rule, "object_id": oid, "subject": f.subject, "severity": f.severity}
        for n, ((rule, oid), f) in enumerate(found.items(), 1)
    ]
    things = finding_groups.Things(snap, NOW, opens)
    person = finding_groups.Thing(finding_groups.PERSON, WHO)
    return things, next(g for g in things.group(rows) if g.thing == person)


@pytest.mark.parametrize("case", CASES)
def test_the_fix_answers_exactly_what_it_says(db, tenant, case):
    key, records, change, closes = CASES[case]
    before = _found(snap := _with(db, tenant, records))
    things, group = _group(snap, before)
    fix, answered = one_fix.answers(things, group)
    assert fix and fix.key == key
    assert {r["rule_key"] for r in answered} == closes
    after = _found(_with(db, tenant, records, change))
    assert before.keys() - after.keys() == {(r["rule_key"], r["object_id"]) for r in answered}
    assert not after.keys() - before.keys()  # and it leaves nothing new to do
    assert str(len(closes)) in one_fix.line(things, group) or "both" in one_fix.line(things, group)


def test_every_entry_and_every_check_it_names_is_tried():
    tried = {}
    for key, _, _, closes in CASES.values():
        tried.setdefault(key, set()).update(closes)
    assert tried == {f.key: set(f.closes) for f in one_fix.FIXES}


@pytest.mark.parametrize(
    "records",
    [
        _account("svc-backup", box="SharedMailbox"),  # something may be using it
        _account("breakglass"),  # an emergency account is meant to be unused
        _account("svc-sync", role=True, **SEEN),  # nobody's there to touch a key
        _account("info", box="SharedMailbox", licensed=True, skuIds=["sku-bp"]),  # leaves a licence on a blocked one
        _account(methods=["microsoftAuthenticatorPush"]),  # one finding is one job already
    ],
    ids=["service", "emergency", "sync", "licensed shared mailbox", "one finding"],
)
def test_no_line_where_the_fix_could_break_something_or_leave_more(db, tenant, records):
    snap = _with(db, tenant, records)
    things, group = _group(snap, _found(snap))
    assert not one_fix.line(things, group)


@pytest.mark.parametrize(
    "source, record",
    [
        (
            ("groups", "group"),
            TEAM | {"enabledOwnerCount": 1, "owners": [{"id": WHO, "type": "user", "enabled": True}]},
        ),
        (("user_details", "person"), {"_id": "u1", "manager": {"id": WHO}}),
        (("site_access", "site"), SITE | {"ownerCount": 2, "owners": [{"upn": "new.person@x.com", "enabled": True}]}),
        (("cloud_pcs", "cloud_pc"), {"_id": "pc-9", "user": "new.person@x.com", "status": "provisioned"}),
    ],
    ids=["a group's only owner", "a manager", "a site's owner", "a Cloud PC"],
)
def test_no_line_when_blocking_the_account_would_leave_something_behind(db, tenant, source, record):
    records = _account() | {source: record}
    snap = _with(db, tenant, records)
    before = _found(snap)
    things, group = _group(snap, before)
    assert len(group.rows) == 2 and not one_fix.line(things, group)
    assert (
        _found(
            _with(
                db, tenant, records, BLOCKED | {("groups", "group"): LEFT, ("site_access", "site"): {"ownerCount": 1}}
            )
        ).keys()
        - before.keys()
    )  # it would have: something new opens


def test_what_could_not_be_checked_again_never_counts(db, tenant):
    _, records, _, _ = CASES["a key for an admin with nothing"]
    snap = _with(db, tenant, records)
    things, group = _group(snap, _found(snap))
    assert one_fix.line(things, group) == "A security key on this account answers all 3."
    ids = {r["rule_key"]: r["id"] for r in group.rows}
    assert one_fix.line(things, group, {ids["admin_mfa"]}) == "A security key on this account answers 2 of the 3."
    assert not one_fix.line(things, group, {ids["admin_mfa"], ids["admin_phishing_resistant"]})


def test_loose_ends_need_somebody_who_has_left(db, tenant):
    blocked = _account(accountEnabled=False, licensed=True, skuIds=["sku-bp"])
    records = blocked | {("groups", "group"): TEAM | LEFT}
    snap = _with(db, tenant, records)
    found = _found(snap)
    assert one_fix.line(*_group(snap, found)) == "2 loose ends from one person leaving."
    # Only Leavers says somebody has left: a reader who can't open it isn't told.
    assert not one_fix.line(*_group(snap, found, lambda key: key != "leavers"))
    # A room is blocked by design. Nobody left.
    room = records | {("mailboxes", "mailbox"): _account(box="RoomMailbox")["mailboxes", "mailbox"]}
    snap = _with(db, tenant, room)
    assert not one_fix.line(*_group(snap, _found(snap)))


def test_the_page_the_sheet_and_the_ticket_say_the_same(client, db, tenant):
    """The seed's emergency account, once Users lists it too."""
    record = _account("bg", **SEEN)[USER] | {"_id": "u4"}
    run = db.execute(
        "SELECT MAX(id) FROM runs WHERE tenant_id = ? AND collector = 'users'", (tenant["id"],)
    ).fetchone()[0]
    db.execute("INSERT INTO objects (run_id, kind, object_id, data) VALUES (?, 'user', 'u4', ?)", (run, dumps(record)))
    findings.sync(db, tenant)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{tenant['id']}/findings?by=open-findings:thing").get_data(as_text=True)
    said = "A security key on this account answers 3 of the 5."
    assert f'<p class="group-line">{said}</p>' in page
    first = db.execute("SELECT id FROM findings WHERE rule_key = 'admin_mfa' AND object_id = 'u4'").fetchone()["id"]
    sheet = client.get(f"/findings/{first}/together").get_data(as_text=True)
    assert f"<strong>{said}</strong>" in sheet and said in sheet.split('id="ticket-text">')[1]
    # With only some of its findings showing, a sentence about all of them would be wrong.
    some = client.get(f"/tenants/{tenant['id']}/findings?by=open-findings:thing&f=open-findings/flag:high")
    assert "answers 3 of" not in some.get_data(as_text=True)
