"""One page per device: what every report says about it, by whichever ID, what it leaves out for someone who can't
open those reports, links to it from the reports, the person's page and search, and who may open it."""

import copy
from html import unescape
from io import BytesIO

from openpyxl import load_workbook

from officesentry import devices, store
from officesentry.reports import data_reports, device_page
from officesentry.snapshot import TenantSnapshot
from tests import devicedata as dd
from tests import seed
from tests.conftest import login, make_user
from tests.seed import seed_tenant

EVERY = lambda key: True  # noqa: E731


def _page(db, tenant_id, device_id, opens=EVERY, **kwargs):
    return device_page.build(db, store.get_tenant(db, tenant_id), device_id, opens, **kwargs)


def _parts(page):
    return {p.key: p for p in page.parts}


def test_a_device_page_says_what_every_report_does(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    page = _page(db, alpha, "md1")
    assert page.name == "LAPTOP-ANN" and page.path == f"/tenants/{alpha}/devices/md1"
    assert page.list_path == f"/tenants/{alpha}/data/devices"
    parts = _parts(page)
    intune = dict(parts["intune"].facts)
    assert intune["Compliance"] == "Compliant" and intune["Encrypted"] == "Yes" and "Device" not in intune
    assert intune["User"].page_href.startswith(f"/tenants/{alpha}/users/")  # the person it's about is one press away
    keys = dict(parts["keys"].facts)
    assert keys["BitLocker recovery key saved"] == "Yes" and keys["Local admin password backed up"] == "Yes"
    assert dict(parts["entra"].facts)["Join type"] == "Entra joined"
    assert dict(page.about)["Person"].page_href.startswith(f"/tenants/{alpha}/users/")

    bob = _page(db, alpha, "md2")
    said = " ".join(a.text for a in bob.attention)
    assert (
        "Not compliant: BitLocker isn't on, System is older than the policy allows." in said
        and "Not encrypted." in said
        and "Windows 10 past support." in said
    )
    assert bob.findings and all(f["object_id"] in ("md2", "ed2") for f in bob.findings)
    assert all(t.part == "attention" or t.part in _parts(bob) for t in bob.tiles)  # each figure opens its part
    assert copy.deepcopy(bob.as_report()).sections


def test_either_services_id_opens_the_same_page(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    for known_as in ("md1", "MD1", "ed1", "d-ann"):
        assert _page(db, alpha, known_as).path == f"/tenants/{alpha}/devices/md1", known_as
    alone = _page(db, alpha, "ed3")  # only Entra ID has it
    assert alone.name == "OLD-PC" and _parts(alone)["intune"].summary == "Not enrolled"
    assert "it has probably gone" in " ".join(a.text for a in alone.attention)
    assert _page(db, alpha, "nobody") is None


def test_two_devices_with_one_name_are_told_apart(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    twins = copy.deepcopy(dd.MANAGED_DEVICES)
    twins[1]["deviceName"] = "LAPTOP-ANN"
    monkeypatch.setattr(seed.dd, "MANAGED_DEVICES", twins)
    seed_tenant(db, alpha)
    tenant = store.get_tenant(db, alpha)
    report = data_reports.build(db, tenant, "devices")
    every = next(s for s in report.sections if s.title == "Managed devices")
    links = [r[0].page_href for r in every.rows if r[0] == "LAPTOP-ANN"]
    assert sorted(links) == [f"/tenants/{alpha}/devices/md1", f"/tenants/{alpha}/devices/md2"]
    # A table that only has the name can't say which, so it doesn't guess.
    assert "laptop-ann" not in devices.pages(TenantSnapshot(db, tenant)).by_name
    assert dict(_parts(_page(db, alpha, "md2"))["intune"].facts)["Compliance"] == "Not compliant"


def test_a_name_left_behind_in_entra_means_the_computer_in_intune(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    old = {**dd.ENTRA_DEVICES[2], "displayName": "LAPTOP-ANN"}  # the record from before it was set up again
    monkeypatch.setattr(seed.dd, "ENTRA_DEVICES", [*dd.ENTRA_DEVICES[:2], old])
    seed_tenant(db, alpha)
    found = devices.pages(TenantSnapshot(db, store.get_tenant(db, alpha)))
    assert found.by_name["laptop-ann"] == "md1" and found.by_id["ed3"] == "ed3"


def test_it_says_nothing_of_reports_the_reader_cant_open(db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    everything = _page(db, alpha, "md1")
    closed = _page(db, alpha, "md1", opens=lambda key: key == "devices", findings=False)
    beyond = {"antivirus", "weaknesses", "replacement", "autopilot"}
    assert beyond & set(_parts(everything)) and not beyond & set(_parts(closed))
    assert everything.nothing != closed.nothing == "Nothing stands out in the reports you can open."
    assert closed.findings is None and [title for title, _ in closed.reports] == ["Devices"]
    # A serial number is only in the laptop replacement plan.
    assert dd.MANAGED_DEVICES[0]["serialNumber"] not in str([p.facts for p in closed.parts] + [closed.about])


def test_history_says_what_changed(db, two_tenants, monkeypatch):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    later = copy.deepcopy(dd.MANAGED_DEVICES)
    later[0]["complianceState"] = "noncompliant"
    monkeypatch.setattr(seed.dd, "MANAGED_DEVICES", later)
    seed_tenant(db, alpha)
    history = _page(db, alpha, "md1").history
    assert [(e.area, e.text, e.tone) for e in history] == [
        ("Compliance", "Changed from Compliant to Not compliant", "warn")
    ]


def test_names_open_it_from_reports_people_and_search(app, client, db, two_tenants):
    from officesentry.web.search import search_tenant

    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    link = f'href="/tenants/{alpha}/devices/md1"'
    for path in ("data/devices", "data/laptop-protection", "data/laptop-replacement", "users/u1"):
        assert link in client.get(f"/tenants/{alpha}/{path}").get_data(as_text=True), path
    with app.test_request_context():
        hits = search_tenant(db, store.get_tenant(db, alpha), "laptop-ann").hits
    assert {h.href for h in hits if h.label == "Device"} <= {f"/tenants/{alpha}/devices/{i}" for i in ("md1", "ed1")}
    assert any(h.label == "Device" for h in hits)


def test_the_page_and_its_downloads(client, db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    make_user(db, "elsewhere", role="client", tenants=[bravo])
    login(client, "admin")
    path = f"/tenants/{alpha}/devices/md1"
    html = unescape(client.get(path).get_data(as_text=True))
    for said in (
        "LAPTOP-ANN",
        "Needs attention",
        "Recovery key and local admin password",
        "Entra ID record",
        "History",
    ):
        assert said in html, said
    sheets = load_workbook(BytesIO(client.get(f"{path}.xlsx").data)).sheetnames
    assert "Device" in sheets and "Intune" in sheets
    assert client.get(f"{path}.pdf").status_code == 200
    assert client.get(f"/tenants/{alpha}/devices/nobody").status_code == 404
    client.post("/logout")
    login(client, "elsewhere")
    for ext in ("", ".pdf", ".xlsx"):
        assert client.get(path + ext).status_code == 404, ext
