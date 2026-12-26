"""The report library's reports on who can use each app and who owns them, each seen finding the rows it should."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests.devicedata import days_ago
from tests.seed import seed_tenant
from tests.specificdata import some, tell


def _given(*who: tuple[str, str, str], since: str = "2025-01-01T00:00:00Z", app: str = "sp-zoom") -> dict:
    """Zoom only lets in these people and groups: their ID, their name and whether each is a User or a Group."""
    return {
        "service_principal": {app: {"assignmentRequired": True}},
        "app_user": {
            app: {
                "like": None,
                "users": sum(kind == "User" for _, _, kind in who),
                "groups": sum(kind == "Group" for _, _, kind in who),
                "given": [{"id": i, "name": n, "type": k, "since": since} for i, n, k in who],
                "cut": False,
            }
        },
    }


def _two(one: dict, other: dict) -> dict:
    return {kind: one[kind] | other[kind] for kind in one}


def _owned(*who: tuple[str, str], app: str = "app1") -> dict:
    owners = [{"id": i, "name": n, "upn": f"{n.lower()}@x.com", "type": "user"} for i, n in who]
    return {"app_owner": {app: {"owners": owners, "ownerCount": len(owners)}}}


# The registration is of the app that reads everybody's mail.
POWERFUL = {"application": {"app1": {"appId": "app-evil", "displayName": "Mail Sync Pro"}}}
ANN, BOB, GUEST = ("u1", "Ann", "User"), ("u2", "Bob", "User"), ("u3", "Guest", "User")
SALES = ("g1", "Sales", "Group")

# What Microsoft says (its kind, then its ID), and the names of the rows the report should then find.
CASES = {
    "app-access-limited": (_given(ANN), ["Zoom"]),
    "app-access-nobody": (_given(), ["Zoom"]),
    "app-access-no-group": (_given(ANN, BOB), ["Zoom"]),
    "app-given-groups": (_given(ANN, SALES), ["Zoom"]),
    "app-given-blocked": (_given(ANN, BOB, ("gone", "Cat", "User")), ["Zoom", "Zoom"]),
    "app-given-guests": (_given(ANN, GUEST), ["Zoom"]),
    "app-given-empty": (
        _given(SALES, ("g9", "Nobody yet", "Group")) | {"group": {"g9": {"like": "g1", "memberCount": 0}}},
        ["Zoom"],
    ),
    "app-given-new": (_two(_given(ANN, since=days_ago(3)), _given(BOB, app="sp-survey")), ["Zoom"]),
    "app-owned-left": (_owned(("u2", "Bob")), ["Old connector"]),
    "app-owned-guests": (_owned(("u3", "Guest")), ["Old connector"]),
    "app-owned-powerful": (_owned(("u1", "Ann")) | POWERFUL, ["Mail Sync Pro"]),
    "app-owned-not-admins": (
        _owned(("u1", "Ann"), ("u9", "Dan")) | POWERFUL | {"user": {"u9": {"like": "u1"}}},
        ["Mail Sync Pro"],
    ),
    "app-owners-several": (
        {
            "application": {"app3": {"like": "app1", "appId": "a3"}},
            "app_owner": {
                **_owned(("u1", "Ann"), ("u2", "Bob"))["app_owner"],
                **_owned(("u1", "Ann"), app="app2")["app_owner"],
                "app3": {"like": None, **_owned(("u1", "Ann"))["app_owner"]["app1"]},
            },
        },
        ["ann@x.com"],
    ),
    "app-owners-left": (_owned(("u1", "Ann"), ("u2", "Bob")), ["bob@x.com"]),
    "app-owned-single": (_owned(("u1", "Ann")), ["Old connector"]),
}


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


def _tables(db, tenant) -> dict[str, list[dict]]:
    built = data_reports.build(db, tenant, "app-people", datetime.now(UTC), opens=data_reports.everything)
    return {s.title: [dict(zip(s.columns, row, strict=True)) for row in s.rows] for s in built.sections}


@pytest.mark.parametrize("key", CASES)
def test_a_report_the_demo_has_nothing_for_finds_its_rows_and_no_others(db, seeded, monkeypatch, key):
    changes, names = CASES[key]
    tell(monkeypatch, changes)
    assert some(db, seeded, key) == names


@pytest.mark.parametrize("key", ["app-access-nobody", "app-given", "app-owned-nobody", "app-owned-left", "app-owners"])
def test_none_is_never_said_while_who_uses_or_owns_an_app_is_unread(db, seeded, monkeypatch, key):
    """Zoom is limited and one registration's owners couldn't be read, so neither has a row."""
    changes = {"service_principal": {"sp-zoom": {"assignmentRequired": True}}}
    tell(monkeypatch, changes)
    monkeypatch.setattr(TenantSnapshot, "objects", _without(TenantSnapshot.objects, "app_owner", "app1"))
    entry = ENTRIES[key]
    built = data_reports.build(db, seeded, "app-people", datetime.now(UTC), opens=data_reports.everything)
    found = judge(built, entry)
    assert found.problem or found.partly or found.unsure


def _without(real, kind: str, id_: str):
    def objects(snap, collector, asked):
        rows = real(snap, collector, asked)
        return [r for r in rows if r["_id"] != id_] if asked == kind and rows else rows

    return objects


def test_the_tables_agree_with_apps_and_consents(db, seeded, monkeypatch):
    tell(monkeypatch, _given(ANN, SALES) | _owned(("u1", "Ann")))
    ours = {r["App"]: r for r in _tables(db, seeded)["Who each app is open to"]}
    built = data_reports.build(db, seeded, "apps", datetime.now(UTC), opens=data_reports.everything)
    theirs = next(s for s in built.sections if s.title == data_reports.MAY_USE)
    rows = {row[0]: dict(zip(theirs.columns, row, strict=True)) for row in theirs.rows}
    assert ours.keys() == rows.keys()
    for name, row in rows.items():
        assert (row["Who can sign in"], row["People"], row["Groups"]) == tuple(
            ours[name][c] for c in ("Open to", "People", "Groups")
        )
    owners = {r["App"]: r["Owner"] for r in _tables(db, seeded)["Who owns each app"]}
    assert owners == {"Old connector": "ann@x.com", "Current connector": "Nobody"}
