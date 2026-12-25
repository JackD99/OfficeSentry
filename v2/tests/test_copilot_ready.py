"""Ready for Copilot: what everyone can open, sites nobody looks after, and what keeps sensitive files out.

Microsoft is simulated with ``responses``, through a full seeded collection.
"""

import json

import pytest

from officesentry import store
from officesentry.collectors import data_protection as purview_collector
from officesentry.collectors.sharepoint import describe_permissions
from officesentry.reports import data_reports
from officesentry.reports.copilot_ready import check_first
from tests import graphdata as gd
from tests import purviewdata as pv
from tests import sharepoint_data as sp
from tests import stored
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_copilot import _seed as seed_copilot


def _report(db, tenant_id, key="copilot-ready"):
    return data_reports.build(db, store.get_tenant(db, tenant_id), key)


def _section(report, title):
    return next(s for s in report.sections if s.title == title)


def _table(report, title):
    section = _section(report, title)
    return {str(row[0]): dict(zip(section.columns, row, strict=True)) for row in section.rows}


def _tiles(report):
    return {t.label: t.value for t in report.tiles}


def _edit(db, collector, kind, object_id, **fields):
    """Change stored fields of one object, as if Microsoft had answered that way."""
    stored.unpack(db, kind)
    rows = db.execute(
        "SELECT o.rowid, o.data FROM objects o JOIN runs r ON r.id = o.run_id "
        "WHERE r.collector = ? AND o.kind = ? AND o.object_id = ?",
        (collector, kind, object_id),
    ).fetchall()
    assert rows
    for row in rows:
        db.execute("UPDATE objects SET data = ? WHERE rowid = ?", (json.dumps(json.loads(row[1]) | fields), row[0]))
    db.commit()


def _direct(login_name, title):
    return {"id": "p", "roles": ["read"], "grantedToV2": {"siteUser": {"displayName": title, "loginName": login_name}}}


def test_what_everyone_can_open(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    assert _tiles(report) == {
        "Sites anyone here can open": 2,
        "Files shared with everyone": 3,
        "Sites with no owner": 1,
        "People with Copilot": 0,
    }
    sites = _table(report, "Sites anyone here can open")
    assert sites["Finance"]["Check first"] == "Money" and sites["Finance"]["Why"] == "Shared with everyone"
    files = _table(report, "Files shared with everyone")
    # A link only gives access once it's opened, so Copilot doesn't find these for everyone.
    assert {f["Copilot finds it"] for f in files.values()} == {"Once they open the link"}
    assert files["Policy.docx"]["How it's shared"] == "Link for the whole organisation"
    assert _table(report, "Sites nobody looks after")["Old Projects"]["Open to everyone"] == "Yes"
    # The figures other reports show for the same thing are the same.
    access = _tiles(_report(db, alpha, "site-access"))
    assert access["Sites with no owner"] == 1 and access["Open to everyone in the organisation"] == 2


def test_a_file_given_to_everyone_is_found_straight_away(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    item = db.execute(
        "SELECT 1 FROM runs WHERE tenant_id = ? AND collector = 'shared_files' AND status = 'succeeded'", (alpha,)
    ).fetchone()
    assert item
    stored.unpack(db, "shared_item")
    policy = next(
        r["object_id"]
        for r in db.execute("SELECT object_id, data FROM objects WHERE kind = 'shared_item'")
        if json.loads(r["data"]).get("name") == "Policy.docx"
    )
    # A German site's name for it, told by its login.
    found = describe_permissions([_direct(sp.EVERYONE_BUT_GUESTS, "Alle, außer externen Benutzern")], {"x.com"})
    assert found["grants"][0]["everyone"] == "members"
    _edit(db, "shared_files", "shared_item", policy, grants=found["grants"], name="Payroll.xlsx", path="Payroll.xlsx")
    report = _report(db, alpha)
    row = _table(report, "Files shared with everyone")["Payroll.xlsx"]
    assert row["Copilot finds it"] == "Straight away" and "Pay" in row["Check first"].parts
    assert _section(report, "Files shared with everyone").flags[0] == "high"  # worst first
    first = _table(report, "Before you switch it on")
    assert first["Files given to everyone directly"]["Where it stands"] == "1 file or folder"
    assert first["Files everyone can open with a link"]["Where it stands"] == "2 files and folders"


def test_everyone_is_told_by_login_not_by_a_person_called_that():
    grants = describe_permissions(
        [_direct("i:0#.f|membership|ann@x.com", "Everyone"), _direct("c:0(.s|true", "Jeder")], {"x.com"}
    )["grants"]
    assert [g.get("everyone") for g in grants] == [None, "all"]


def test_public_teams_are_open_to_everyone(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    group = next(
        r["group"]["id"]
        for r in store.run_objects(db, store.latest_run(db, alpha, "site_access")["id"], "site")
        if r.get("group")
    )
    _edit(db, "groups", "group", group, visibility="Public")
    why = _table(_report(db, alpha), "Sites anyone here can open")["Finance"]["Why"]
    assert why.parts[0] == "Shared with everyone" and why.parts[1].startswith("Public")


def test_what_keeps_files_out(db, two_tenants):
    alpha, beta = two_tenants
    more = {
        "Get-DlpCompliancePolicy": [*pv.DLP_POLICIES, pv.COPILOT_POLICY],
        "Get-DlpComplianceRule": [*pv.DLP_RULES, pv.COPILOT_RULE],
    }
    seed_tenant(db, alpha, exchange={**gd.EXCHANGE, **more})
    first = _table(_report(db, alpha), "Before you switch it on")
    assert first["Sensitivity labels"]["Where it stands"] == "2 labels people can use, 1 that encrypts"
    assert first["Data loss rules for Copilot"]["Where it stands"] == "Stops it: Keep finance out of Copilot"
    seed_tenant(db, beta)
    first = _table(_report(db, beta), "Before you switch it on")
    assert first["Data loss rules for Copilot"]["Where it stands"] == "No rule covers it"


def test_not_known_is_never_none(db, two_tenants, monkeypatch):
    alpha, beta = two_tenants
    monkeypatch.setattr(purview_collector, "awaiting", lambda ctx, *permissions: list(permissions))
    seed_tenant(db, alpha)
    report = _report(db, alpha)
    first = _table(report, "Before you switch it on")
    for what in ("Sensitivity labels", "Data loss rules for Copilot"):
        assert first[what]["Where it stands"] == "Not known"
    assert report.parts["protection"] == "waiting" and any("aren't known yet" in n for n in report.notes)

    _edit(db, "site_access", "access_status", "status", available=False, reason="permission")
    report = _report(db, alpha)
    assert _tiles(report)["Sites anyone here can open"] == _tiles(report)["Sites with no owner"] == "Not known"
    assert _tiles(report)["Files shared with everyone"] == 3
    assert "couldn't be read" in _section(report, "Sites anyone here can open").empty.lower()
    _edit(db, "shared_files", "scan_status", "status", available=False, reason="permission")
    assert "Sites.Read.All" in _report(db, alpha).unavailable
    assert _report(db, beta).unavailable  # nothing collected at all


def test_who_has_copilot_matches_the_copilot_report(db, two_tenants):
    alpha, _ = two_tenants
    seed_copilot(db, alpha)
    ready = _report(db, alpha)
    assert _tiles(ready)["People with Copilot"] == _tiles(_report(db, alpha, "copilot"))["People with Copilot"] > 0
    # Who they are is another report's to show: not everyone who opens this one may open that.
    assert not any("Copilot" in s.title or "Licence" in s.columns for s in ready.sections)


@pytest.mark.parametrize(
    ("name", "about"),
    [
        ("HR/Payroll 2026.xlsx", ["Staff records", "Pay"]),
        ("Board pack.pdf", ["The board"]),
        ("Christmas party.docx", []),
        ("Keyboard shortcuts.docx", []),  # whole words only
        (None, []),
    ],
)
def test_check_first(name, about):
    assert check_first(name) == about


def test_page(client, db, two_tenants):
    alpha, beta = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/copilot-ready").get_data(as_text=True)
    assert "Sites anyone here can open" in page and "Old Projects" in page
    assert client.get(f"/tenants/{beta}/data/copilot-ready").status_code == 200
    assert client.get(f"/tenants/{alpha}/data/copilot-ready.xlsx").status_code == 200
