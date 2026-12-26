"""People from outside, guest or member (2.13): one rule decides it, so every page counts the same people.

Microsoft is simulated at the HTTP level (``tests.seed``). An outside account set up as a member is common and often
meant (companies share people between their tenants), so it's named as a fact and only an admin role is a problem."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import access_reviews, changes, outsiders, store
from officesentry.checks import evaluate
from officesentry.documentation import content
from officesentry.reports import data_reports, evidence_base, group_page
from officesentry.reports.profile import page as profile_page
from officesentry.reports.profile.directory import directory
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import groupdata as grp
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.test_collectors import SKUS, USERS
from tests.test_outside_organisations import IVY, LEE, PAT, ZOE, as_member, guest
from tests.test_people_and_leavers import EXCHANGE

OUTSIDE = outsiders.OUTSIDE_MEMBER
# From outside but set up as members: one with an admin role, one unused for 200 days, one invited and never seen.
IVY_HERE, PAT_HERE = as_member(IVY), as_member(PAT)
ZOE_HERE = as_member(ZOE)
EVERYONE = [*USERS, LEE, IVY_HERE, PAT_HERE, ZOE_HERE]
GUESTS = [u for u in EVERYONE if "#EXT#" in u["userPrincipalName"]]
HERE = [IVY_HERE, PAT_HERE, ZOE_HERE]


@pytest.fixture
def microsoft(monkeypatch):
    role = {**gd.ROLE_ASSIGNMENTS[0], "id": "ra-ivy", "principalId": "gx5"}
    role["principal"] = {
        "@odata.type": "#microsoft.graph.user",
        "id": "gx5",
        "displayName": "Ivy Admin",
        "userPrincipalName": IVY["userPrincipalName"],
        "userType": "Member",
        "accountEnabled": True,
    }
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS, role])
    pat = {**grp._guest("gx1", "pat@supplier.com"), "userType": "Member"}
    monkeypatch.setattr(grp, "MEMBERS", {**grp.MEMBERS, "g1": [grp._member("u1"), grp._member("u5"), pat]})


def seed(db, tenant_id: int, users=None, **more) -> None:
    seed_tenant(db, tenant_id, users=users or EVERYONE, skus=SKUS, exchange=EXCHANGE, **more)


@pytest.fixture
def alpha(db, two_tenants, microsoft):
    seed(db, two_tenants[0])
    return two_tenants[0]


def build(db, tenant_id: int, key: str):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key, datetime.now(UTC))


def rows(report, title: str) -> list[dict]:
    section = next(s for s in report.sections if s.title == title)
    return [dict(zip(section.columns, map(str, row), strict=True)) for row in section.rows]


def tile(report, label: str):
    return next(t for t in [*report.tiles, *report.highlights] if t.label == label)


def snapshot(db, tenant_id: int) -> TenantSnapshot:
    return TenantSnapshot(db, store.get_tenant(db, tenant_id))


def checks(snap: TenantSnapshot) -> dict:
    return {r.key: r for r in evaluate(snap)}


@pytest.mark.parametrize(
    ("user", "kind"),
    [
        ({"userType": "Guest", "userPrincipalName": "a@x.com"}, "Guest"),
        ({"userType": "Guest", "userPrincipalName": "a_b.com#EXT#@x.com"}, "Guest"),
        ({"userType": "Member", "userPrincipalName": "a_b.com#EXT#@x.com"}, OUTSIDE),
        ({"userType": "Member", "userPrincipalName": "a@x.com", "externalUserState": "Accepted"}, OUTSIDE),
        ({"userType": None, "userPrincipalName": "a@x.com"}, "Member"),
        ({"userType": "Member", "userPrincipalName": None, "externalUserState": None}, "Member"),
    ],
)
def test_the_rule(user, kind):
    assert outsiders.kind(user) == kind
    assert outsiders.from_outside(user) is (kind != "Member")


def test_guest_totals_agree_wherever_they_appear(db, alpha):
    n, members = len(GUESTS), len(EVERYONE) - len(GUESTS)
    said = f"{members} members, {n} guests (3 set up as members)"
    guests = tile(build(db, alpha, "guests"), "Guests")
    assert (guests.value, guests.foot) == (n, "3 set up as members")
    assert tile(build(db, alpha, "all-users"), "Accounts").foot == said
    _, tiles = directory(db, store.get_tenant(db, alpha))
    assert next(t for t in tiles if t.label == "Accounts").foot == said
    source = {r["Accounts"]: r["Total"] for r in rows(build(db, alpha, "hybrid"), "Accounts by source")}
    assert (source["Members"], source["Guests"]) == (str(members), str(n))
    snap = snapshot(db, alpha)
    assert snap.metric("users.from_outside") == n
    why = evidence_base._guests_kept_up(snap, checks(snap))[1]
    assert why.startswith(f"{n} guest accounts (3 set up as members): ")


def test_guests_and_sharing_shows_how_each_is_set_up(db, alpha):
    listed = {r["Name"]: r for r in rows(build(db, alpha, "guests"), "Guest accounts")}
    assert {n: r["Set up as"] for n, r in listed.items() if n in ("Lee Partner", "Ivy Admin", "Pat Supplier")} == {
        "Lee Partner": "Guest",
        "Ivy Admin": "Member",
        "Pat Supplier": "Member",
    }
    assert listed["Ivy Admin"]["From"] == "itfirm.example"


def test_inactive_accounts_and_its_check_name_the_same_people(db, alpha):
    report = build(db, alpha, "inactive")
    guests = {r["Guest"]: r for r in rows(report, "Inactive guests")}
    assert guests["pat@supplier.com"]["Set up as"] == "Member"
    assert "pat@supplier.com" not in str(rows(report, "Inactive members"))
    assert tile(report, "Inactive guests").value == len(guests)
    snap = snapshot(db, alpha)
    found = checks(snap)
    total = tile(report, "Inactive members").value + tile(report, "Inactive guests").value
    assert total == len(found["stale_users"].findings)
    detail = {f.object_id: f.detail for f in found["stale_users"].findings}
    assert detail["gx1"].startswith(f"{OUTSIDE}, last signed in")
    # An invitation nobody accepted is as old whichever way the account is set up.
    waiting = {f.object_id for f in found["pending_guests"].findings}
    assert "gx3" in waiting and tile(report, "Invitations never accepted").value == len(waiting)


def test_an_outside_admin_nobody_uses_still_stands_out(db, two_tenants, microsoft):
    seed(db, two_tenants[0], [*USERS, as_member(guest("gx5", "ivy@itfirm.example", "Ivy Admin", last=300))])
    section = next(s for s in build(db, two_tenants[0], "inactive").sections if s.title == "Inactive guests")
    ivy = next(i for i, r in enumerate(section.rows) if r[0] == "ivy@itfirm.example")
    assert section.flags[ivy] == "high"
    assert "Global Administrator" in str(dict(zip(section.columns, section.rows[ivy], strict=True))["Admin roles"])


def test_an_admin_role_is_the_one_problem(db, alpha):
    result = checks(snapshot(db, alpha))["guest_admins"]
    assert result.status == "fail" and "1 member from outside" in result.summary
    found = {f.object_id: f for f in result.findings}
    assert found["gx5"].severity == "high"
    assert found["gx5"].detail == f"{OUTSIDE} holding Global Administrator"
    ivy = next(r for r in rows(build(db, alpha, "admins"), "Privileged role holders") if r["Kind"] == OUTSIDE)
    assert "Account from outside with an admin role" in ivy["What to check"]
    profile = profile_page.build(db, store.get_tenant(db, alpha), "gx5")
    assert (OUTSIDE, None) in profile.badges
    assert any("An account from another organisation holds" in a.text for a in profile.attention)


def test_the_record_in_hudu_or_it_glue_says_so_too(db, alpha):
    record = content.build(db, store.get_tenant(db, alpha), parts=("admins",), link="", install="x")
    row = next(r for r in record.values["admins"].split("<tr>") if IVY["userPrincipalName"] in r)
    assert f"<td>{OUTSIDE}</td>" in row


def test_a_role_that_does_not_say_is_looked_up_on_the_account(db, two_tenants, microsoft, monkeypatch):
    """Cross-tenant sync can give somebody an ordinary sign-in name, and a role only has the name."""
    plain = {**IVY_HERE, "userPrincipalName": "ivy@x.com"}
    role = gd.ROLE_ASSIGNMENTS[-1]
    role = {**role, "principal": {**role["principal"], "userPrincipalName": "ivy@x.com"}}
    monkeypatch.setattr(gd, "ROLE_ASSIGNMENTS", [*gd.ROLE_ASSIGNMENTS[:-1], role])
    seed(db, two_tenants[0], [*USERS, plain])
    assert "gx5" in {f.object_id for f in checks(snapshot(db, two_tenants[0]))["guest_admins"].findings}


def test_accounts_and_policies_say_who_is_from_outside(db, alpha):
    kinds = {r["Name"]: r["Type"] for r in rows(build(db, alpha, "all-users"), "Every account")}
    assert (kinds["Ivy Admin"], kinds["Lee Partner"]) == (OUTSIDE, "Guest")
    coverage = {r["Account"]: r["Type"] for r in rows(build(db, alpha, "conditional-access"), "Coverage by account")}
    assert coverage[IVY["userPrincipalName"]] == OUTSIDE
    assert coverage[LEE["userPrincipalName"]] == "Guest"


def test_policies_still_go_by_microsofts_own_mark(db, two_tenants, microsoft):
    """A policy for guests doesn't cover an outside member, so the page mustn't say it does."""
    conditions = {**gd.CA_MFA_ALL["conditions"], "users": {"includeUsers": ["GuestsOrExternalUsers"]}}
    policy = {**gd.CA_MFA_ALL, "displayName": "MFA for guests", "conditions": conditions}
    seed(db, two_tenants[0], ca=[policy])
    report = build(db, two_tenants[0], "conditional-access")
    required = {r["Account"]: r["MFA required by"] for r in rows(report, "Coverage by account")}
    assert required[LEE["userPrincipalName"]] == "MFA for guests"
    assert required[IVY["userPrincipalName"]] == "Nothing"


def test_teams_and_groups_count_them_without_calling_it_a_problem(db, alpha):
    report = build(db, alpha, "group-membership")
    people = {r["Name"]: r for r in rows(report, "By person")}
    assert people["Pat Supplier"]["Type"] == OUTSIDE
    figure = tile(report, "Guests in groups")
    opened = [
        r
        for r in rows(report, "By person")
        if r["Type"] in figure.rows.where["Type"] and r["Teams and groups"] in figure.rows.where["Teams and groups"]
    ]
    assert figure.value == len(opened) and "1 set up as a member" in figure.foot
    group = next(g for g in snapshot(db, alpha).objects("groups", "group") if g["_id"] == "g1")
    assert (group["guestCount"], group["outsideMemberCount"]) == (1, 1)
    listed, _ = group_page.directory(db, store.get_tenant(db, alpha))
    row = next(r for r in listed if r.id == "g1")
    assert (row.guests, row.marked_guests) == (1, 0)


def test_a_group_counts_somebody_only_their_account_gives_away(db, two_tenants, microsoft, monkeypatch):
    plain = {**grp._member("gx5"), "userPrincipalName": "ivy@x.com", "externalUserState": "Accepted"}
    monkeypatch.setattr(grp, "MEMBERS", {**grp.MEMBERS, "g1": [grp._member("u1"), plain]})
    seed(db, two_tenants[0], [*USERS, {**IVY_HERE, "userPrincipalName": "ivy@x.com"}])
    group = next(g for g in snapshot(db, two_tenants[0]).objects("groups", "group") if g["_id"] == "g1")
    assert (group["guestCount"], group["outsideMemberCount"]) == (1, 1)


def test_data_from_before_the_update_reads_as_the_same_people(db, alpha):
    """Earlier releases left members from outside out of a group's guests, so What changed said they were all added."""
    keys = ("groups", "group-membership", "site-access", "site-permissions")
    tenant = store.get_tenant(db, alpha)

    def shown() -> dict:
        reports = {key: build(db, alpha, key) for key in keys}
        return {key: [(s.title, s.rows) for s in r.sections] for key, r in reports.items()}

    groups, sites = (snapshot(db, alpha).objects(*k) for k in (("groups", "group"), ("site_access", "site")))
    now, here = shown(), {u["userPrincipalName"].lower() for u in HERE} | {u["mail"].lower() for u in HERE}
    of_group = {g["_id"]: {a.lower() for a in g.get("guests") or []} & here for g in groups}
    assert of_group["g1"]  # Pat is there, and on the group's site
    for collector, kind, rows_ in (("groups", "group", groups), ("site_access", "site", sites)):
        before = []
        for row in rows_:
            old = {k: v for k, v in row.items() if k not in ("_id", "_kind", "outsideMemberCount")}
            gone = of_group.get(row["_id"] if kind == "group" else (row.get("group") or {}).get("id"), set())
            old["guests"] = [a for a in row.get("guests") or [] if a.lower() not in gone]
            old["guestCount"] = len(old["guests"])
            before.append((row["_id"], old))
        store.add_objects(db, store.latest_run(db, alpha, collector)["id"], kind, before)
    assert not any(
        "outsideMemberCount" in g for g in store.run_objects(db, store.latest_run(db, alpha, "groups")["id"], "group")
    )
    assert shown() == now
    long = [g | {"memberIdsComplete": False} for g in TenantSnapshot(db, tenant).objects("groups", "group")]
    for g in long:
        g.pop("outsideMemberCount", None)
    assert outsiders.counted_in_groups(long, []) == long  # not every member is known, so it isn't counted again


def before_the_update(db, tenant_id: int, group: dict, **was) -> dict:
    """A group as an earlier release stored it: only guests counted, and not every member's ID kept."""
    run = store.latest_run(db, tenant_id, "groups")["id"]
    old = {k: v for k, v in group.items() if k not in ("_id", "_kind", "outsideMemberCount")}
    old |= {"guests": [], "guestCount": 0, "memberIdsComplete": False} | was
    store.add_objects(db, run, "group", [(group["_id"], old)])
    db.execute("DELETE FROM state_runs WHERE run_id = ?", (run,))  # the day's history had it as it's read now
    db.execute("UPDATE runs SET started_at = ?, finished_at = ? WHERE id = ?", (days_ago(3), days_ago(3), run))
    return old


@pytest.mark.parametrize("kept", [True, False])
def test_a_long_group_from_before_the_update_has_who_was_found_there_next(db, alpha, kept):
    """Not all of its member IDs were kept, so What changed said that everybody from outside had just been added."""
    tenant = store.get_tenant(db, alpha)
    get = lambda snap: next(g for g in snap.objects("groups", "group") if g["_id"] == "g1")  # noqa: E731
    now = get(snapshot(db, alpha))
    assert now["outsideMemberCount"]
    old = before_the_update(db, alpha, now, **({} if kept else {"memberIds": []}))
    assert get(snapshot(db, alpha))["guestCount"] == 0  # not read since: it stays as it was
    db.execute("UPDATE runs SET started_at = ?, finished_at = ?", (days_ago(3), days_ago(3)))
    past = datetime.now(UTC) - timedelta(days=2)
    assert "outsideMemberCount" not in get(TenantSnapshot(db, tenant, past))
    seed(db, alpha)
    then = get(TenantSnapshot(db, tenant, past))
    assert (then["guests"], then["guestCount"]) == (now["guests"], now["guestCount"])
    assert then["outsideMemberCount"] == now["outsideMemberCount"] and old["guestCount"] == 0
    # With more of them than addresses kept, the count is what the next read found.
    many = now | {"guestCount": 80, "outsideMemberCount": 70}
    counted = outsiders.counted_in_groups(
        [{**old, "_id": "g1"}], snapshot(db, alpha).objects("users", "user"), lambda _: many
    )
    assert (counted[0]["guestCount"], counted[0]["outsideMemberCount"]) == (70, 70)


def test_the_trend_does_not_show_members_from_outside_arriving_on_the_day_of_the_update(db, two_tenants, microsoft):
    """Earlier releases only counted those Microsoft marks as guests, so the two aren't drawn as one line."""

    def days_before(tenant_id: int) -> None:
        run = db.execute("SELECT MAX(id) FROM runs WHERE tenant_id = ? AND collector = 'users'", (tenant_id,))
        run_id = run.fetchone()[0]
        for days in (3, 2, 1):
            db.execute(
                "INSERT INTO metrics (tenant_id, run_id, key, value, captured_at) VALUES (?, ?, 'users.guests', 1, ?)",
                (tenant_id, run_id, days_ago(days)),
            )

    mixed, plain = two_tenants
    seed(db, mixed)
    seed(db, plain, USERS)
    days_before(mixed)
    days_before(plain)
    assert tile(build(db, mixed, "guests"), "Guests").trend is None
    assert set(tile(build(db, plain, "guests"), "Guests").trend.values) == {1}


def test_a_review_of_guests_says_who_it_would_miss(db, two_tenants, microsoft):
    own = [u for u in USERS if u.get("userType") != "Guest"]
    seed(db, two_tenants[0], [*own, IVY_HERE])
    assert access_reviews.no_guests(snapshot(db, two_tenants[0])) == (
        "There are no guest accounts to review. 1 account from outside is set up as a member, which a review of "
        "guests doesn't cover"
    )
    seed(db, two_tenants[1], own)
    assert access_reviews.no_guests(snapshot(db, two_tenants[1])) == "There are no guest accounts to review"


def test_what_changed_names_them(db, two_tenants, microsoft):
    alpha = two_tenants[0]
    seed(db, alpha, USERS)
    db.execute("UPDATE runs SET finished_at = ?, started_at = ?", (days_ago(3), days_ago(3)))
    seed(db, alpha, [*USERS, IVY_HERE])
    found = changes.user_changes(db, alpha, days_ago(2))
    assert [c.detail for c in found if "ivy" in c.subject.lower()] == ["New account for a member from outside"]


def test_the_pages_show_it(client, db, alpha):
    make_user(db, "boss", role="admin")
    login(client, "boss")
    for path in ("users", "data/all-users", "data/group-membership", "data/conditional-access"):
        page = client.get(f"/tenants/{alpha}/{path}")
        assert page.status_code == 200 and OUTSIDE in page.text, path
