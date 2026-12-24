"""What the newer reports say about one person, on that person's page (2.14): why they're among the people to look at
first, what a new starter still needs, a route to admin rights, their computers, and what a report-only policy would do.

Each is the report's own answer, so somebody who can't open the report never sees it here, on the page or in a
download, and what wasn't read, or was read long ago, is never shown as fine."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_portal as portal
from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports import profile as profiles
from tests import devicedata as dd
from tests import graphdata as gd
from tests import laptopdata as lap
from tests import test_ca_in_practice as ca
from tests import test_new_starters as ns
from tests import test_people_and_leavers as pl
from tests import test_routes_to_admin as rta
from tests import weaknessdata as wkd
from tests.conftest import login, make_user
from tests.seed import seed_tenant

microsoft, world, every_app_known = ns.microsoft, rta.world, pl.every_app_known  # fixtures
GATED = {
    "look_first": "people-first",
    "starter": "new-starters",
    "policies": "ca-in-practice",
    "routes": "routes-to-admin",
}
NOT_KNOWN = "Not known"


def build(db, tenant_id: int, user_id: str, opens=data_reports.everything, now=None):
    return profiles.build(db, store.get_tenant(db, tenant_id), user_id, now or datetime.now(UTC), opens=opens)


def part(profile, key: str):
    return next((p for p in profile.parts if p.key == key), None)


def said(profile, key: str) -> list[tuple[str, str]]:
    return [(a.severity, a.text) for a in profile.attention if a.part == key]


def table(p, title: str) -> list[dict]:
    t = next(t for t in p.tables if t.title == title)
    return [dict(zip(t.columns, map(str, r), strict=True)) for r in t.rows]


def text_of(report) -> str:
    """Everything a download holds, in one string."""
    book = load_workbook(BytesIO(data_reports.to_xlsx(report)))
    return "\n".join(str(c) for ws in book for row in ws.iter_rows(values_only=True) for c in row if c is not None)


def only(*keys: str):
    return lambda key: key in keys


def but(*keys: str):
    return lambda key: key not in keys


# -- People to look at first ----------------------------------------------------------------------------------


def test_why_to_look_at_somebody_first_is_in_the_reports_words(db, two_tenants):
    alpha, _ = two_tenants
    pl.seed(db, alpha)
    listed = pl.found(pl.build(db, alpha, "people-first"))["priya@x.com"]
    profile = build(db, alpha, "p1")
    first = part(profile, "look_first")
    assert profile.parts[0] is first and first.summary == pl.NOW and first.tone == "bad"
    assert dict(first.facts) == {"Why first": listed["Why first"], "What stands out": listed["What stands out"]}
    assert said(profile, "look_first") == [("high", f"One of the people to look at first. {pl.NOW}.")]
    assert not first.note

    sam = part(build(db, alpha, "p4"), "look_first")
    assert (sam.summary, sam.tone, sam.note) == ("Not on the list", None, "")
    assert part(build(db, alpha, "u2"), "look_first") is None  # blocked: the report is about people who can sign in


def test_somebody_not_on_the_list_when_not_everything_was_read_is_not_known(db, two_tenants):
    alpha, _ = two_tenants
    pl.seed(db, alpha)
    db.execute("UPDATE runs SET status = 'failed' WHERE collector = 'mfa_registration'")
    sam = part(build(db, alpha, "p4"), "look_first")
    assert sam.summary == NOT_KNOWN and sam.tone is None and "Not everything could be looked at" in sam.note


# -- New starters ---------------------------------------------------------------------------------------------


def test_what_a_new_starter_still_needs(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    ns.seed(db, alpha)
    left = [r for r in ns.rows(ns.build(db, alpha), ns.ITEMS) if r["Account"] == "max@x.com"]
    profile = build(db, alpha, "n2")
    starter = part(profile, "starter")
    columns = ("What", "What's missing", "What to do")
    assert left and table(starter, "What's left") == [{c: str(r[c]) for c in columns} for r in left]
    assert starter.summary == f"{len(left)} things left to do" and starter.tone == "warn"
    assert len(said(profile, "starter")) == 1

    ready = part(build(db, alpha, "n1"), "starter")
    assert (ready.summary, ready.tone, ready.tables) == (ns.READY, "ok", [])
    assert part(build(db, alpha, "a2"), "starter") is None  # added years ago
    assert part(build(db, alpha, "n9"), "starter") is None  # a guest


def test_an_all_set_starter_is_not_known_once_the_data_is_old(db, two_tenants, microsoft):
    alpha, _ = two_tenants
    ns.seed(db, alpha)
    starter = part(build(db, alpha, "n1", now=datetime.now(UTC) + timedelta(days=9)), "starter")
    assert starter.summary == NOT_KNOWN and starter.tone is None and "was last read 9 days ago" in starter.note


def test_the_starter_sheet_is_one_page_and_only_for_those_who_open_the_report(client, app, db, two_tenants, microsoft):
    alpha, bravo = two_tenants
    ns.seed(db, alpha)
    tenant = store.get_tenant(db, alpha)
    sheet = profiles.starter_sheet(db, tenant, "n2", data_reports.everything)
    assert sheet.name == "Max Bare" and sheet.checklist.tables[0].rows
    assert profiles.starter_sheet(db, tenant, "n2", but("new-starters")) is None
    assert profiles.starter_sheet(db, tenant, "a2", data_reports.everything) is None
    assert profiles.starter_sheet(db, tenant, "gone", data_reports.everything) is None

    from flask import render_template

    from officesentry.reports import branding

    with app.test_request_context("/"):
        html = render_template("reports/starter.html", sheet=sheet, brand=branding.load(db))
    assert "New starter checklist" in html and "tickbox" in html and "Max Bare" in html

    pl.reader(db, "tess", alpha)
    login(client, "tess")
    page = client.get(f"/tenants/{alpha}/users/n2").get_data(as_text=True)
    assert f"/tenants/{alpha}/users/n2/starter.pdf" in page and f"/tenants/{alpha}/data/new-starters" in page
    assert client.get(f"/tenants/{alpha}/users/n2/starter.pdf").mimetype == "application/pdf"
    assert client.get(f"/tenants/{alpha}/users/a2/starter.pdf").status_code == 404
    assert client.get(f"/tenants/{bravo}/users/n2/starter.pdf").status_code == 404


# -- Routes to admin ------------------------------------------------------------------------------------------


def test_a_route_to_admin_rights(db, two_tenants, world):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **world)
    listed = rta.build(db, alpha)
    rows = next(s for s in listed.sections if s.title == rta.PEOPLE)
    row = dict(zip(rows.columns, rows.rows[rows.keys.index("p1")], strict=True))
    profile = build(db, alpha, "p1")
    routes = part(profile, "routes")
    assert dict(routes.facts) == {c: row[c] for c in ("Could reach", "Route", "How", "What to do")}
    assert routes.summary == rta.FULL and routes.tone == "bad"
    assert said(profile, "routes") == [("high", "Could end up with full control without being given it.")]


def test_no_route_found_is_not_proof_and_unread_parts_are_not_known(db, two_tenants, world):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **world)
    nobody = part(build(db, alpha, "u3"), "routes")
    assert nobody.tone is None and "isn't proof" in nobody.empty
    db.execute("UPDATE runs SET status = 'failed' WHERE collector = 'admin_roles'")
    db.execute("DELETE FROM objects WHERE kind = 'role_assignment'")
    unread = part(build(db, alpha, "u3"), "routes")
    assert unread.unavailable or unread.summary == NOT_KNOWN


# -- Their computers ------------------------------------------------------------------------------------------


def test_antivirus_and_weaknesses_on_their_own_computers(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, laptops_kw={"antivirus": {"md1": lap.antivirus("md1", signatureUpdateOverdue=True)}})
    profile = build(db, alpha, "u1")
    mine = part(profile, "protection")
    assert [r["Computer"] for r in table(mine, "Antivirus")] == ["LAPTOP-ANN"]
    assert table(mine, "Antivirus")[0]["Protection"] == "Out of date"
    assert ("medium", "LAPTOP-ANN: Virus definitions or Defender itself out of date.") in said(profile, "protection")


def test_a_known_attack_on_their_computer_is_said(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    profile = build(db, alpha, "u1")
    rows = table(part(profile, "protection"), "Known weaknesses")
    assert rows and rows[0]["With a known attack"] == "1"
    assert any(s == "high" and "1 known weakness with a published attack" in t for s, t in said(profile, "protection"))


def test_each_half_needs_its_own_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    halves = {"laptop-protection": "Antivirus", "software-weaknesses": "Known weaknesses"}
    for key, title in halves.items():
        half = part(build(db, alpha, "u1", only(key)), "protection")
        assert {t.title for t in half.tables} <= {title} and half.reports == (key,) and half.tone != "ok"
    assert part(build(db, alpha, "u1", but(*halves)), "protection") is None


@pytest.mark.parametrize("broken", ["nothing", "old"])
def test_a_computer_nothing_is_known_about_is_never_fine(db, two_tenants, broken):
    alpha, _ = two_tenants
    fine = {"antivirus": {i: lap.antivirus(i) for i in ("md1", "md2", "md3")}, "threats": []}
    seed_tenant(db, alpha, laptops_kw=fine)
    now = datetime.now(UTC)
    if broken == "old":
        now += timedelta(days=30)
    else:
        db.execute("DELETE FROM runs WHERE collector IN ('device_health', 'software_weaknesses')")
    mine = part(build(db, alpha, "u1", now=now), "protection")
    assert mine.tone != "ok" and mine.summary != "No problem found" and mine.note


def _healthy(db, tenant_id: int, level: str | None = None) -> None:
    """Antivirus is fine everywhere, and Defender lists Ann's laptop with one weakness of this level, or none."""
    chrome = wkd.installed("m-ann", "google", "chrome", weaknesses=int(bool(level)))
    found = [wkd.weakness("m-ann", "google", "chrome", "CVE-2026-1001" if level else None, level, None)]
    fine = {"antivirus": {i: lap.antivirus(i) for i in ("md1", "md2", "md3", "md8")}, "threats": []}
    weak = {"software": [chrome], "weaknesses": found, "advice": []}
    seed_tenant(db, tenant_id, laptops_kw=fine, weaknesses_kw=weak)


@pytest.mark.parametrize(
    ("level", "summary", "tone"),
    [
        (None, "No problem found", "ok"),
        ("High", "Has weaknesses to update", None),
        ("Critical", "1 thing to fix", "bad"),
    ],
)
def test_a_known_weakness_is_never_no_problem_found(db, two_tenants, level, summary, tone):
    alpha, _ = two_tenants
    _healthy(db, alpha, level)
    profile = build(db, alpha, "u1")
    mine = part(profile, "protection")
    assert (mine.summary, mine.tone) == (summary, tone)
    assert any("1 critical weakness" in t for _, t in said(profile, "protection")) == (level == "Critical")


def test_one_fine_computer_does_not_speak_for_another(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    ann = next(d for d in dd.MANAGED_DEVICES if d["id"] == "md1")
    second = {**ann, "id": "md8", "deviceName": "SECOND-PC", "azureADDeviceId": "d-8", "serialNumber": "S8"}
    mac = {**ann, "id": "md9", "deviceName": "ANNS-MAC", "operatingSystem": "macOS", "azureADDeviceId": "d-9"}
    monkeypatch.setattr(dd, "MANAGED_DEVICES", [*dd.MANAGED_DEVICES, second, mac])
    _healthy(db, alpha)
    mine = part(build(db, alpha, "u1"), "protection")
    assert (mine.summary, mine.tone) == (NOT_KNOWN, None)
    assert "doesn't list ANNS-MAC, SECOND-PC" in mine.note and "it isn't known for ANNS-MAC" in mine.note


# -- Report-only policies -------------------------------------------------------------------------------------


def _signins(db, tenant_id: int, rows) -> None:
    people = [{**gd.INFO_USER, "id": f"id-{w}", "userPrincipalName": f"{w}@x.com"} for w in ("ann", "bob")]
    run = store.enqueue_run(db, tenant_id, "users")
    store.add_objects(db, run, "user", [(p["id"], {**p, "accountEnabled": True}) for p in people])
    store.finish_run(db, run, "succeeded")
    ca.policies(db, tenant_id, [ca.DEVICES])
    with ca.Microsoft(rows):
        ca.collect(db, tenant_id)


def test_what_a_report_only_policy_would_do_to_them(db, two_tenants):
    alpha, _ = two_tenants
    stopped, met = {"dev": "reportOnlyFailure"}, {"dev": "reportOnlySuccess"}
    _signins(
        db, alpha, [ca.signin(1, results=stopped), ca.signin(2, results=stopped), ca.signin(3, "bob", results=met)]
    )
    profile = build(db, alpha, "id-ann")
    policies = part(profile, "policies")
    assert policies.summary == "1 policy would stop them" and policies.tone == "warn"
    row = table(policies, "Would be stopped by")[0]
    assert row["Policy"] == "Managed devices only" and row["Sign-ins"] == "2"
    assert said(profile, "policies") == [("low", "A report-only policy would stop them if it was switched on.")]
    bob = part(build(db, alpha, "id-bob"), "policies")
    assert bob.summary in ("None found", NOT_KNOWN) and bob.tone is None and not bob.tables


def test_policies_that_were_never_read_are_not_known(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    db.execute("DELETE FROM runs WHERE collector = 'conditional_access'")
    policies = part(build(db, alpha, "u1"), "policies")
    assert (policies.summary, policies.tone, policies.tables) == (NOT_KNOWN, None, [])
    assert part(build(db, alpha, "u1", but("ca-in-practice")), "policies") is None


# -- Who sees what --------------------------------------------------------------------------------------------


def test_nothing_from_a_report_the_reader_cannot_open(db, two_tenants, world):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **world)
    for key, report in GATED.items():
        profile = build(db, alpha, "p1", but(report))
        assert part(profile, key) is None and not said(profile, key)
    # The plain call, for a page that names nobody's access, has none of them.
    assert not {*GATED, "protection"} & {p.key for p in build(db, alpha, "p1", None).parts}


def test_staff_without_an_area_see_what_is_left_out(client, db, two_tenants, world):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **world)
    pl.reader(db, "tess", alpha, "reports.identity")
    login(client, "tess")
    answer = client.get(f"/tenants/{alpha}/users/p1")
    page = answer.get_data(as_text=True)
    assert answer.status_code == 200 and 'id="part-routes"' not in page and "Tenant admins" not in page
    assert "you can&#39;t open" in page and "Routes to admin" in page
    book = load_workbook(BytesIO(client.get(f"/tenants/{alpha}/users/p1.xlsx").data))
    cells = [str(c) for ws in book for row in ws.iter_rows(values_only=True) for c in row if c]
    assert not any("could end up with" in c.lower() for c in cells)
    assert any("can't open" in c and "Routes to admin" in c for c in cells)


def test_a_clients_own_people_see_routes_only_when_picked_by_name(client, db, two_tenants, world):
    alpha, _ = two_tenants
    seed_tenant(db, alpha, **world)
    portal.save(db, portal.EVERYTHING, "admin")
    make_user(db, "jo", role="client", tenants=[alpha])
    login(client, "jo")
    url = f"/tenants/{alpha}/users/p1"

    def seen() -> tuple[bool, bool]:
        page = client.get(url)
        assert page.status_code == 200
        copy = load_workbook(BytesIO(client.get(f"{url}.xlsx").data))
        cells = " ".join(str(c) for ws in copy for r in ws.iter_rows(values_only=True) for c in r if c)
        return "Routes to admin" in page.get_data(as_text=True), "Routes to admin" in cells

    assert seen() == (False, False)
    assert "This page covers the reports that are shared with you." in client.get(url).get_data(as_text=True)
    portal.save(db, portal.Choice(frozenset({"users"}), frozenset({"routes-to-admin"})), "admin", alpha)
    assert seen() == (True, True)
    portal.save(db, portal.Choice(frozenset({"users"}), frozenset({"mfa"})), "admin", alpha)
    assert seen() == (False, False)


def test_a_copy_says_what_is_not_known(db, two_tenants):
    """A download has no pills or small print, so what a part couldn't look at is written out."""
    alpha, _ = two_tenants
    pl.seed(db, alpha)
    db.execute("UPDATE runs SET status = 'failed' WHERE collector = 'mfa_registration'")
    text = text_of(build(db, alpha, "p4").as_report())
    assert "Not known. Nothing that was looked at puts them on the list." in text
    assert "Not everything could be looked at" in text
