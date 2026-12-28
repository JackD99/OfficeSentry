"""Who makes the changes (reports/specific/activity_people_tables.py): each person, app and service is called what
it is, what stands out does so for a reason, and what can't be told is never called ordinary."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import directory_people as people
from officesentry import emergency, events, formatting, store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from tests.adminactivitydata import event, target

OFFICE, HOME, FAR = "20.10.5.7", "81.2.69.142", "175.16.199.1"
PARTNER = "user_a1b2c3d4e5f6a1b2c3d4e5f6a1b2c3d4"
QUESTIONS = {e.key for e in ENTRIES.values() if e.report in ("log-who", "log-history")}


def weekday(back: int, hour: int = 11, minute: int = 0, second: int = 0) -> datetime:
    """A working day at least ``back`` days ago."""
    day = datetime.now(UTC).replace(hour=hour, minute=minute, second=second, microsecond=0) - timedelta(days=back)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def weekend(back: int) -> datetime:
    day = datetime.now(UTC).replace(hour=11, minute=0, second=0, microsecond=0) - timedelta(days=back)
    while day.weekday() < 5:
        day -= timedelta(days=1)
    return day


def by(name: str, ip: str = OFFICE, said: str | None = None) -> dict:
    user = {"id": f"id-{name}", "displayName": said, "userPrincipalName": name, "ipAddress": ip}
    return {"app": None, "user": user}


def app(name: str, object_id: str | None) -> dict:
    return {"user": None, "app": {"displayName": name, "servicePrincipalId": object_id, "appId": None}}


def change(at, who, activity="Update group", category="GroupManagement", kind="Group", on="Sales", **more) -> dict:
    return event(
        "e", category, activity, at.strftime("%Y-%m-%dT%H:%M:%SZ"), who, [target(kind, on, tid=f"id-{on}")], **more
    )


def user(name: str, **more) -> tuple[str, dict]:
    return f"id-{name}", {"userPrincipalName": name, "userType": "Member", "accountEnabled": True} | more


USERS = [
    *(user("boss@x.com"), user("plain@x.com"), user("blocked@x.com", accountEnabled=False), user("glass@x.com")),
    user("ann_out.example#EXT#@x.com", userType="Guest"),
]
ROLES = [(f"r-{n}", {"principalId": f"id-{n}", "principalType": "user"}) for n in ("boss@x.com", "glass@x.com")]
APPS = [("sp-hr", {"appId": "hr", "microsoft": False}), ("sp-ms", {"appId": "ms", "microsoft": True})]
COUNTRIES = [("GB", {"country": "GB", "succeeded": 900}), ("CN", {"country": "CN", "succeeded": 2})]


@pytest.fixture
def client(db, two_tenants):
    tenant = two_tenants[0]

    class Client:
        tenant_id = tenant

        def read(self, collector, **kinds):
            run = store.enqueue_run(db, tenant, collector)
            for kind, rows in kinds.items():
                store.add_objects(db, run, kind, rows)
            store.finish_run(db, run, "succeeded")

        def write(self, *found, days=400, gaps=(), lost=(), signins=()):
            self.read("admin_activity", audit_window=[("window", {"available": True})])
            self.read("users", user=USERS)
            self.read("admin_roles", role_assignment=ROLES)
            self.read("app_consents", service_principal=APPS)
            self.read("sign_ins", sign_in_country=COUNTRIES)
            self.read("tenant_profile", organization=[("org", {"countryLetterCode": "GB"})])
            base, key = events.root(db), events.tenant_key(db, tenant, create=True)
            events.add_audits(base, key, [e | {"id": f"{n}"} for n, e in enumerate(found)])
            events.add_signins(base, key, signins)
            now = int(datetime.now(UTC).timestamp())
            cov = events.coverage(db, tenant, "audits")
            cov.since, cov.read_to = now - days * 86400, now
            cov.gaps, cov.lost = [list(g) for g in gaps], [list(g) for g in lost]
            events.save_coverage(db, tenant, cov)

        def found(self, key):
            entry = ENTRIES[key]
            report = data_reports.build(
                db, store.get_tenant(db, tenant), entry.report, datetime.now(UTC) + timedelta(seconds=5),
                opens=data_reports.everything,
            )  # fmt: skip
            return judge(report, entry)

        def column(self, key, name):
            found = self.found(key)
            assert not found.problem, found.problem
            at = found.section.columns.index(name)
            return [str(found.section.rows[r][at]) for r in found.rows]

    return Client()


def signed_in(name: str, at: datetime, ip: str, country: str, n: int, code: int = 0) -> dict:
    return {
        "id": f"s{n}",
        "createdDateTime": at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "userPrincipalName": name,
        "userId": f"id-{name}",
        "appDisplayName": "Portal",
        "ipAddress": ip,
        "status": {"errorCode": code},
        "location": {"countryOrRegion": country, "city": ""},
    }


def test_each_is_called_what_it_is(client):
    at = weekday(5)
    client.write(
        change(at, by("boss@x.com")),
        change(at, by("boss@x.com"), on="Finance"),
        change(at, by("plain@x.com")),
        change(at, by("blocked@x.com")),
        change(at, by("gone@x.com")),
        change(at, by("ann_out.example#EXT#@x.com")),
        change(at, by(PARTNER, said="Contoso IT Technician")),
        change(at, by("Sync_DC1_abc@x.onmicrosoft.com")),
        change(at, app("HR Joiner", "sp-hr")),
        change(at, app("Microsoft Teams Services", "sp-ms")),
        change(at, app("Microsoft Something", "sp-unheard-of")),
    )
    found = client.found("changes-who").section
    who = {str(r[0]): str(r[1]) for r in found.rows}
    assert str(found.rows[0][0]) == "boss@x.com"  # the busiest first
    assert who["boss@x.com"] == people.ADMIN
    assert who["plain@x.com"] == people.NO_ROLE
    assert who["blocked@x.com"] == f"{people.BLOCKED}, {people.NO_ROLE}"
    assert who["gone@x.com"] == people.GONE
    assert who["ann_out.example#EXT#@x.com"] == f"{people.GUEST}, {people.NO_ROLE}"
    assert who["Contoso IT Technician (user_a1b2)"] == people.PARTNER
    assert who["Sync_DC1_abc@x.onmicrosoft.com"] == "Directory sync"
    assert who["HR Joiner"] == people.APP
    assert who["Microsoft Teams Services"] == people.MICROSOFT
    assert who["Microsoft Something"] == people.UNLISTED  # any app can be called that
    rest = client.column("changes-by-apps", "By")
    assert set(rest) == {"HR Joiner", "Microsoft Something"}
    every = [str(r[-3]) for r in client.found("changes-late").section.rows]
    assert "Sync_DC1_abc@x.onmicrosoft.com" not in every and "Microsoft Teams Services" not in every


def test_what_former_staff_changed(client):
    at = weekday(5)
    client.write(*(change(at, by(n)) for n in ("boss@x.com", "blocked@x.com", "gone@x.com")))
    assert set(client.column("changes-by-former", "By")) == {"blocked@x.com", "gone@x.com"}


def test_an_emergency_account_only_once_somebody_said_it_is_one(client, db):
    client.write(change(weekday(5), by("glass@x.com")))
    assert client.column("changes-by-emergency", "By") == []
    emergency.confirm(db, client.tenant_id, "id-glass@x.com", "somebody")
    assert client.column("changes-by-emergency", "By") == ["glass@x.com"]


def test_who_holds_a_role_is_not_guessed_when_a_groups_members_were_not_read(client):
    client.write(change(weekday(5), by("plain@x.com")), change(weekday(5), by("boss@x.com")))
    client.read("admin_roles", role_assignment=[*ROLES, ("g", {"principalId": "g1", "principalType": "group"})])
    found = client.found("changes-by-no-role")
    assert not found.rows and not found.known
    who = client.found("changes-who").section
    assert {str(r[0]): str(r[1]) for r in who.rows} == {"plain@x.com": "Not known", "boss@x.com": people.ADMIN}


def test_out_of_hours_is_in_the_installs_own_time_zone(client):
    client.write(
        change(weekday(10, 11), by("boss@x.com"), on="Eleven"),
        change(weekday(10, 2), by("boss@x.com"), on="Two"),
        change(weekend(10), by("boss@x.com"), on="Weekend"),
        change(weekday(10, 2), app("HR Joiner", "sp-hr"), on="An app"),
    )
    assert set(client.column("changes-late", "On")) == {"Two", "Weekend"}
    # Nine hours ahead, all year.
    with formatting.using(formatting.Display(zone="Asia/Tokyo")):
        assert set(client.column("changes-late", "On")) == {"Eleven", "Weekend"}


def test_a_new_address_and_a_first_change(client):
    # Two that follow each other can both be moved back to the same Friday, so the later is an hour later.
    client.write(
        change(weekday(200), by("boss@x.com"), on="Last summer"),
        change(weekday(30), by("boss@x.com"), on="First"),
        change(weekday(28), by("boss@x.com", "20.10.5.99"), on="Same network"),
        change(weekday(20), by("boss@x.com", HOME), on="From home"),
        change(weekday(10), by("boss@x.com", FAR), on="Somewhere else"),
        change(weekday(9, 12), by("boss@x.com", FAR), on="And again"),
        change(weekday(8), by("plain@x.com"), on="Never before"),
        change(weekday(7, 12), by("plain@x.com"), on="But now"),
        signins=[
            signed_in("boss@x.com", weekday(60), HOME, "GB", 1),
            signed_in("boss@x.com", weekday(61), OFFICE, "GB", 3),
            signed_in("boss@x.com", weekday(10, 10), FAR, "CN", 2),
        ],
    )
    assert client.column("changes-new-address", "On") == ["Somewhere else"]
    assert client.column("changes-first", "On") == ["Never before"]
    assert client.column("changes-abroad", "On") == ["And again", "Somewhere else"]


def test_what_nobody_read_far_enough_back_for_is_not_known(client):
    client.write(change(weekday(8), by("plain@x.com")), days=95)
    first, away = client.found("changes-first"), client.found("changes-abroad")
    assert not first.rows and not first.known
    assert not away.rows and not away.known


def test_many_at_once_by_one_and_not_the_same_thing_written_twice(client):
    at, later = weekday(6), weekday(4)
    client.write(
        *(change(at + timedelta(seconds=20 * n), by("boss@x.com"), on=f"G{n}") for n in range(25)),
        *(change(later + timedelta(seconds=n), by("plain@x.com"), on=f"Same {n // 3}") for n in range(30)),
        *(change(later + timedelta(seconds=n), by("Sync_DC1_abc@x.onmicrosoft.com"), on=f"S{n}") for n in range(40)),
        *(
            change(
                later + timedelta(minutes=5 * n), by("blocked@x.com"), "Delete user", "UserManagement", "User", f"U{n}"
            )
            for n in range(11)
        ),
    )
    found = client.found("changes-many").section
    said = [[str(v) for v in (r[5], *r[1:5])] for r in found.rows]
    assert said == [
        ["blocked@x.com", people.MANY_DELETED, "11", "50 minutes", "Delete user"],
        ["boss@x.com", people.MANY, "25", "8 minutes", "Update group"],
    ]


def test_what_people_do_for_themselves_is_not_a_change_they_made(client):
    at, me = weekday(5), "plain@x.com"
    client.write(
        change(at, by(me), "User registered security info", "UserManagement", "User", me),
        change(at, by(me), "Update user", "UserManagement", "User", me),
        change(at, by(me), "Register device", "Device", "Device", "Laptop"),
        change(at, by("boss@x.com"), "Add member to role", "RoleManagement", "User", "boss@x.com"),
        change(at, by("boss@x.com"), "User has elevated their access to User Access Administrator", "RoleManagement"),
    )
    assert client.column("changes-who", "Who") == ["boss@x.com"]
    assert client.column("changes-who", "Changes") == ["2"]


def test_failures_are_apart_from_what_was_changed(client):
    at = weekday(5)
    client.write(
        *(change(at, by("plain@x.com"), on=f"G{n}", result="failure", reason="Not allowed") for n in range(6)),
        change(at, by("plain@x.com"), "Add member to role", "RoleManagement", result="failure", reason="No"),
        change(at, app("HR Joiner", "sp-hr"), result="failure", reason="Expired"),
        change(at, by("boss@x.com")),
    )
    assert client.column("changes-by-no-role", "By") == []
    who = client.found("changes-who").section
    assert {str(r[0]): str(r[3]) for r in who.rows} == {"plain@x.com": "7", "HR Joiner": "1", "boss@x.com": "0"}
    assert len(client.column("changes-failed", "By")) == 8
    assert set(client.column("changes-failed", "Why it didn't work")) == {"Not allowed", "No", "Expired"}


def test_months_count_everything_and_gaps_are_told_apart(client):
    now = datetime.now(UTC)
    day = 86400
    ts = int(now.timestamp())
    client.write(
        change(weekday(40), by("boss@x.com")),
        change(weekday(40), by("boss@x.com"), on="Finance"),
        change(weekday(40), app("HR Joiner", "sp-hr"), "Add user", "UserManagement", "User", "new@x.com"),
        change(weekday(40), by("boss@x.com"), "User registered security info", "UserManagement", "User", "boss@x.com"),
        days=100,
        gaps=[(ts - 20 * day, ts - 19 * day)],
        lost=[(ts - 50 * day, ts - 48 * day)],
    )
    month = f"{weekday(40):%Y-%m}"
    assert [[str(v) for v in r] for r in client.found("changes-by-month").section.rows] == [
        [month, "Groups", "2", "1", "Update group"],
        [month, "Accounts", "1", "1", "Add user"],
    ]
    gaps = client.found("changes-gaps")
    assert [[str(v) for v in r[2:]] for r in gaps.section.rows][:2] == [
        ["24", "Still to be read"],
        ["48", "Microsoft no longer had it"],
    ]
    assert str(gaps.section.rows[2][3]) == "Before this client's history starts"


def test_a_log_read_all_year_has_no_gaps(client):
    client.write(change(weekday(5), by("boss@x.com")))
    gaps = client.found("changes-gaps")
    assert not gaps.rows and gaps.known


def test_one_client_never_has_anothers(client, db, two_tenants):
    client.write(change(weekday(5), by("boss@x.com")))
    for key in ("log-who", "log-history"):
        other = data_reports.build(
            db, store.get_tenant(db, two_tenants[1]), key, datetime.now(UTC), opens=data_reports.everything
        )
        assert other.unavailable
