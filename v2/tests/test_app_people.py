"""Who can use each app, and who owns the apps registered here, on Apps and consents."""

from officesentry import store
from officesentry.reports import data_reports, views
from tests import adminroutesdata as ard
from tests import graphdata as gd
from tests.seed import seed_tenant

MAY_USE, REGISTERED = "Who can use each app", "App registrations and their credentials"


def _principals(limited=("sp-zoom",)):
    return [sp | {"appRoleAssignmentRequired": sp["id"] in limited} for sp in gd.SERVICE_PRINCIPALS]


def _who(uid, name, kind="User"):
    return {"principalId": uid, "principalType": kind, "principalDisplayName": name}


def _report(db, tenant_id, monkeypatch, *, given=(), owners=None, principals=None, before=None):
    monkeypatch.setattr(gd, "SERVICE_PRINCIPALS", principals or _principals())
    monkeypatch.setattr(ard, "GIVEN", {"sp-zoom": list(given)})
    monkeypatch.setattr(ard, "OWNERS", owners or {})
    seed_tenant(db, tenant_id)
    if before:
        before()
    report = data_reports.build(db, store.get_tenant(db, tenant_id), "apps")
    tables = {s.title: s for s in report.sections}
    return report, {r[0]: r for r in tables[MAY_USE].rows}, tables


def test_an_app_is_open_to_everyone_or_only_to_whoever_it_was_given_to(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    # Bob has two roles in it, and an app that may call it isn't somebody who can sign in.
    given = [_who("u2", "Bob"), _who("u2", "Bob"), _who("g1", "Sales", "Group"), _who("s", "Sync", "ServicePrincipal")]
    _, apps, _ = _report(db, alpha, monkeypatch, given=given)
    assert apps["Zoom"][1:5] == ["Only who it's given to", 1, 1, "Sales, Bob"]
    assert apps["Survey Tool"][1:5] == ["Everyone here", "", "", ""]
    assert "Microsoft Graph" not in apps


def test_only_apps_that_are_limited_cost_a_request(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    _report(db, alpha, monkeypatch)
    run = store.latest_run(db, alpha, "app_people")
    assert {r["_id"] for r in store.run_objects(db, run["id"], "app_user")} == {"sp-zoom"}


def test_registered_apps_say_who_owns_them_and_the_figure_opens_those_without(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    owners = {"app1": [ard.owner("u1", "Ann", "ann@x.com")]}
    report, _, tables = _report(db, alpha, monkeypatch, owners=owners)
    regs = tables[REGISTERED]
    column = regs.columns.index("Owners")
    assert {r[0]: r[column] for r in regs.rows} == {"Old connector": "Ann", "Current connector": "None"}
    tile = next(t for t in report.tiles if t.label == "Registered apps with no owner")
    view, _ = views.rows_view(report, tile.rows)
    opened = next(s for s in views.apply(report, view).sections if s.title == REGISTERED)
    assert tile.value == len(opened.rows) == 1


def test_what_was_not_read_is_never_nobody_or_none(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    report, apps, tables = _report(
        db, alpha, monkeypatch, before=lambda: db.execute("DELETE FROM runs WHERE collector = 'app_people'")
    )
    assert apps["Zoom"][2:5] == ["Not checked"] * 3
    column = tables[REGISTERED].columns.index("Owners")
    assert {r[column] for r in tables[REGISTERED].rows} == {"Not checked"}
    assert not any(t.label == "Registered apps with no owner" for t in report.tiles)
