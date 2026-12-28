"""Hudu and IT Glue: the connection, matching clients to companies, and who may do what. The stand-ins are in
tests/documentationdata.py; what a record says is in test_documentation_content.py."""

# ruff: noqa: F811 - fixtures from other test files

from __future__ import annotations

import html
import re
import socket
from dataclasses import replace
from urllib.parse import urlsplit

import pytest
import responses

from officesentry import outside_services, store, support, tasks
from officesentry.db import transaction
from officesentry.documentation import content, settings, sync, tools
from tests.conftest import login, make_user
from tests.documentationdata import HUDU, ITGLUE, KEY, FakeHudu, FakeITGlue
from tests.seed import seed_tenant
from tests.test_alerts import audit_rows, public_dns  # noqa: F401

PAGE = "/admin/documentation"
COMPANIES = ((11, "Alpha Ltd"), (12, "Bravo Limited"), (13, "Charlie"))
FIELDS = {
    "hudu": [(f.name, "RichText" if f.rich else "Text") for f in content.FIELDS],
    "itglue": [("Name", "Text"), *((f.name, "Textbox" if f.rich else "Text") for f in content.FIELDS)],
}


@pytest.fixture(params=["hudu", "itglue"])
def service(request, public_dns):
    """Each of the two in turn, with three companies and our record type."""
    fake = {"hudu": FakeHudu, "itglue": FakeITGlue}[request.param](*COMPANIES)
    fake.key = request.param
    with responses.mock:
        fake.add_type(content.TYPE_NAME, FIELDS[request.param])
        yield fake.start()


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def connect(db, vault, service, **values) -> None:
    """Connected and checked, with every part ticked."""
    settings.save(
        db,
        {
            "documentation.tool": service.key,
            "documentation.address": HUDU if service.key == "hudu" else "eu",
            "documentation.checked_at": "2026-12-24T08:00:00Z",
            "documentation.type_id": str(service.types[0]["id"]),
            "documentation.parts": ",".join(content.PARTS),
            **values,
        },
    )
    outside_services.save_key(db, vault, service.key, settings.API_KEY, service.base, KEY)
    settings.keep_companies(db, [(str(i), n) for i, n in service.companies.items()])


def text(resp) -> str:
    return html.unescape(resp.get_data(as_text=True))


def matched(db, tenant_id):
    row = settings.client(db, tenant_id)
    return row and row["company_id"]


# -- The connection ----------------------------------------------------------------------------------------------


def _form(service, **values):
    return {"tool": service.key, "address": HUDU, "region": "eu", "key": KEY, **values}


def test_connecting_reads_the_companies_and_writes_nothing(admin, app, db, vault, cfg, service, two_tenants):
    page = text(admin.get(PAGE))
    assert "not yet tried on a real account" in page and "Not set up" in page
    there = admin.post(PAGE, data=_form(service)).headers["Location"]
    assert service.asked == []  # the portal never calls it: only the worker can open the key
    page = text(admin.get(there))
    assert "Waiting for the background worker" in page and KEY not in page
    progress = re.search(r'data-progress="([^"]+)"', page)[1]
    assert admin.get(progress).json["pending"] == 1
    assert tasks.drain(app, db, vault, cfg) == 1
    assert admin.get(progress).json["finished"]
    page = text(admin.get(there))
    assert (
        f"Connected to {tools.TOOLS[service.key].label}: 3" in page
        and "Bravo Limited" in page
        and f"“{content.TYPE_NAME}” is there" in page
        and KEY not in page
    )
    assert service.writes == []
    assert KEY not in str([tuple(r) for r in db.execute("SELECT * FROM audit_log")])
    assert KEY not in str([tuple(r) for r in db.execute("SELECT * FROM settings")])
    assert KEY not in str([tuple(r) for r in db.execute("SELECT * FROM service_keys")])
    assert KEY not in str([tuple(r) for r in db.execute("SELECT * FROM tasks")])


def test_a_new_address_needs_the_key_again_and_forgets_the_matches(admin, db, vault, two_tenants, public_dns):
    fake = FakeHudu(*COMPANIES)
    fake.key = "hudu"
    fake.add_type(content.TYPE_NAME, FIELDS["hudu"])
    connect(db, vault, fake)
    settings.match(db, two_tenants[0], settings.companies(db)[0], "admin")
    form = {"tool": "hudu", "address": "https://elsewhere.example", "key": ""}
    assert "Enter the API key again" in text(admin.post(PAGE, data=form, follow_redirects=True))
    assert settings.load(db)["documentation.address"] == HUDU and matched(db, two_tenants[0]) == "11"
    admin.post(PAGE, data=form | {"key": "another"})
    assert settings.load(db)["documentation.address"] == "https://elsewhere.example"
    assert matched(db, two_tenants[0]) is None and settings.companies(db) == []


def test_removing_the_connection_forgets_the_key(admin, db, vault, service, two_tenants):
    connect(db, vault, service)
    assert "revoke the key" in text(admin.get(PAGE))
    admin.post(PAGE, data={"disconnect": "1"})
    s = settings.load(db)
    assert s["key"] == "" and not settings.saved(s)
    assert db.execute("SELECT COUNT(*) FROM service_keys").fetchone()[0] == 0


@pytest.mark.parametrize("typed", ["http://docs.msp.example", "https://u:p@docs.msp.example", f"{HUDU}/admin", ""])
def test_an_address_that_cannot_be_used(admin, db, typed):
    admin.post(PAGE, data={"tool": "hudu", "address": typed, "key": KEY})
    s = settings.load(db)
    assert s["documentation.tool"] == "" and s["key"] == ""


def test_a_key_that_cannot_be_one_changes_nothing(admin, db, vault, service, two_tenants):
    connect(db, vault, service)
    settings.match(db, two_tenants[0], settings.companies(db)[0], "admin")
    was = settings.load(db)
    page = text(admin.post(PAGE, data=_form(service, address=f"{HUDU}:8443", key="\u201ckey"), follow_redirects=True))
    assert "characters" in page or "curly quote" in page
    assert settings.load(db) == was and matched(db, two_tenants[0]) == "11"


def _check(admin, app, db, vault, cfg) -> str:
    there = admin.post(f"{PAGE}/check").headers["Location"]
    tasks.drain(app, db, vault, cfg)
    return text(admin.get(there))


def test_an_internal_address_is_not_called(admin, app, db, vault, cfg, service, monkeypatch):
    connect(db, vault, service)
    inside = [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("169.254.169.254", 443))]
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: inside)
    assert "internal address" in _check(admin, app, db, vault, cfg)
    assert service.asked == []
    # The address isn't in the activity log, which goes in the support package.
    assert urlsplit(service.base).hostname not in str([tuple(r) for r in db.execute("SELECT * FROM audit_log")])


@pytest.mark.parametrize(
    ("answer", "said"),
    [
        ((401, {}, {}), "refused the API key"),
        ((403, {}, {}), "refused the API key"),
        ((302, "", {"Location": "http://169.254.169.254/"}), "isn't followed"),
        ((429, {}, {"Retry-After": "60"}), "slow down"),
        ((500, {}, {}), "had a problem"),
        ((200, "<html>", {}), "wasn't what its API documentation says"),
        ((200, "[1]", {}), "wasn't what its API documentation says"),
    ],
)
def test_a_check_that_fails_says_why(admin, app, db, vault, cfg, service, answer, said):
    connect(db, vault, service)
    service.answers = [answer]
    page = _check(admin, app, db, vault, cfg)
    assert said in page
    assert len(service.asked) == 1 and KEY not in page
    assert settings.companies(db)  # what was read before is kept


def test_a_record_type_somebody_else_made_is_never_used(admin, app, db, vault, cfg, service):
    connect(db, vault, service)
    service.types[0]["fields"].pop()
    page = _check(admin, app, db, vault, cfg)
    assert "but not as Office Sentry makes it" in page
    assert settings.load(db)["documentation.type_id"] == "" and service.writes == []


def test_more_companies_than_a_page(admin, app, db, vault, cfg, service):
    service.companies = {i: f"Company {i}" for i in range(1, 251)}
    connect(db, vault, service)
    settings.keep_companies(db, [])
    _check(admin, app, db, vault, cfg)
    assert len(settings.companies(db)) == 250


# -- Matching ----------------------------------------------------------------------------------------------------


def _match(admin, **values):
    return admin.post(f"{PAGE}/clients", data={k.replace("_", "-"): v for k, v in values.items()})


def _why(resp) -> str:
    return text(resp) if resp.status_code == 200 else ""


def test_a_suggestion_is_only_saved_once_it_is_ticked(admin, db, vault, service, two_tenants):
    alpha, bravo = two_tenants
    connect(db, vault, service)
    page = text(admin.get(PAGE))
    assert "Use Alpha Ltd" in page and "Use Bravo Limited" in page
    assert re.search(rf'name="company-{alpha}"[^>]*value=""', page)  # the box itself is empty
    _match(admin, **{f"company_{alpha}": "", f"company_{bravo}": ""})
    assert matched(db, alpha) is None and matched(db, bravo) is None
    _match(admin, **{f"company_{alpha}": "", f"offered_{alpha}": "11", f"company_{bravo}": ""})
    assert matched(db, alpha) == "11" and matched(db, bravo) is None


def test_a_name_that_differs_is_asked_about_once_more(admin, db, vault, service, two_tenants):
    _, bravo = two_tenants  # Bravo Inc, which isn't Bravo Limited
    connect(db, vault, service)
    asked = _why(_match(admin, **{f"company_{bravo}": "", f"offered_{bravo}": "12"}))
    assert "The names aren't the same." in asked and matched(db, bravo) is None
    # Ticked for another company than the one shown isn't a yes.
    _match(admin, **{f"company_{bravo}": "Bravo Limited (#12)", f"sure_{bravo}": "13"})
    assert matched(db, bravo) is None
    _match(admin, **{f"company_{bravo}": "Bravo Limited (#12)", f"sure_{bravo}": "12"})
    assert matched(db, bravo) == "12"


def test_a_company_another_client_has_is_asked_about(admin, db, vault, service, two_tenants):
    alpha, bravo = two_tenants
    connect(db, vault, service)
    # Both in one go: the second is told of the first.
    asked = _why(_match(admin, **{f"company_{alpha}": "Alpha Ltd (#11)", f"company_{bravo}": "Alpha Ltd (#11)"}))
    assert "Already used for Alpha Ltd." in asked
    assert matched(db, alpha) == "11" and matched(db, bravo) is None


def test_each_match_has_its_own_line_in_the_activity_log(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, service)
    _match(admin, **{f"company_{alpha}": "Alpha Ltd (#11)"})
    _match(admin, **{f"company_{alpha}": "Charlie (#13)", f"sure_{alpha}": "13"})
    said = [r["detail"] for r in audit_rows(db, "documentation_matched")]
    assert said == ["none to Alpha Ltd (#11)", "Alpha Ltd (#11) to Charlie (#13)"]


def test_a_company_that_is_not_in_the_list(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, service)
    _match(admin, **{f"company_{alpha}": "Nobody (#99)"})
    _match(admin, **{f"company_{alpha}": "Alph"})
    assert matched(db, alpha) is None


def _on(db, tenant_id, record="700", company="11"):
    row = next(c for c in settings.companies(db) if c["company_id"] == company)
    settings.match(db, tenant_id, row, "admin")
    sync.switch_on(db, store.get_tenant(db, tenant_id), "admin")
    sync.update(
        db, tenant_id, record_id=record, record_url=f"{HUDU}/a/{record}", seen="x", sent_at="2026-12-24T08:00:00Z"
    )


def test_correcting_a_match_empties_the_old_record(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, service)
    _on(db, alpha)
    assert "is emptied first" in _why(_match(admin, **{f"company_{alpha}": "Charlie (#13)"}))
    assert sync.leftovers(db) == []
    _match(admin, **{f"company_{alpha}": "Charlie (#13)", f"sure_{alpha}": "13"})
    (left,) = sync.leftovers(db)
    assert (left["what"], left["record_id"], left["company_id"]) == ("empty", "700", "11")
    row = settings.client(db, alpha)
    assert row["company_id"] == "13" and row["on_at"] and row["record_id"] is None
    page = text(admin.get(f"/tenants/{alpha}/documentation"))
    assert "Its old record in Alpha Ltd still holds this client's details." in page


@pytest.mark.parametrize(("empty", "what"), [("", "mark"), ("1", "empty")])
def test_clearing_a_match_asks_what_becomes_of_the_record(admin, db, vault, service, two_tenants, empty, what):
    alpha, _ = two_tenants
    connect(db, vault, service)
    _on(db, alpha)
    assert "Empty its record too" in _why(_match(admin, **{f"company_{alpha}": ""}))
    assert matched(db, alpha) == "11"
    _match(admin, **{f"company_{alpha}": "", f"sure_{alpha}": "none", f"empty_{alpha}": empty})
    assert matched(db, alpha) is None and [r["what"] for r in sync.leftovers(db)] == [what]


def test_a_company_with_a_new_name_waits_for_a_person(admin, db, vault, service, two_tenants, monkeypatch):
    from officesentry.web import client_overrides

    alpha, _ = two_tenants
    connect(db, vault, service)
    _on(db, alpha)
    settings.keep_companies(db, [("11", "Alpha Group")])
    url = f"/tenants/{alpha}/documentation"
    assert "Now called Alpha Group" in text(admin.get(PAGE)) and "Is it still the right" in text(admin.get(url))
    admin.post(f"{url}/same-company", data={"name": "Alpha Ltd"})  # not the name there now
    assert settings.client(db, alpha)["company_name"] == "Alpha Ltd"
    with monkeypatch.context() as m:  # it starts sending again, so not by somebody who can't open what's sent
        m.setattr(client_overrides, "opens_on", lambda tenant_id: lambda report: report != "admins")
        admin.post(f"{url}/same-company", data={"name": "Alpha Group"})
        assert settings.client(db, alpha)["company_name"] == "Alpha Ltd"
    admin.post(f"{url}/same-company", data={"name": "Alpha Group"})
    assert settings.client(db, alpha)["company_name"] == "Alpha Group"
    assert "Is it still the right" not in text(admin.get(url))


# -- One client ----------------------------------------------------------------------------------------------------


def test_the_preview_then_switching_on_and_off(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    url = f"/tenants/{alpha}/documentation"
    assert "Connect Hudu or IT Glue" in text(admin.get(url))
    connect(db, vault, service)
    settings.match(db, alpha, settings.companies(db)[0], "admin")
    page = text(admin.get(url))
    assert "Read the names before you send them" in page and "Microsoft 365: Alpha Ltd" in page
    assert "Exceptions and conditions aren't listed here." in page and "Global Administrator" in page
    admin.post(f"{url}/on")
    assert settings.client(db, alpha)["on_by"] == "admin"
    assert "Not made yet." in text(admin.get(url))
    sync.update(db, alpha, record_id="700")
    admin.post(f"{url}/off")
    row = settings.client(db, alpha)
    assert row["on_at"] is None and row["record_id"] == "700"  # switching it on again goes on with the same one
    assert [r["what"] for r in sync.leftovers(db)] == ["mark"]
    admin.post(f"{url}/on")
    assert sync.leftovers(db) == [] and settings.client(db, alpha)["on_at"]
    admin.post(f"{url}/off", data={"empty": "1"})
    assert settings.client(db, alpha)["record_id"] is None and [r["what"] for r in sync.leftovers(db)] == ["empty"]
    assert service.asked == []


@pytest.mark.parametrize(("rows", "sent"), [(180, 180), (260, 200)])
def test_every_row_that_is_sent_is_on_the_page(admin, db, vault, service, two_tenants, monkeypatch, rows, sent):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    connect(db, vault, service)
    many = [[f"name{n:03}.example"] for n in range(rows)]
    part = replace(content.PARTS["domains"], build=lambda src: [content.Table(("Domain",), many)])
    monkeypatch.setitem(content.PARTS, "domains", part)
    page = text(admin.get(f"/tenants/{alpha}/documentation"))
    record = _record_of(db, alpha)
    shown, said = (sorted(set(re.findall(r"name\d+\.example", t))) for t in (page, record.values["domains"]))
    assert shown == said and len(said) == sent
    assert ("And 60 more in Office Sentry." in page) == (rows > sent)
    # The size of a part can end it sooner.
    monkeypatch.setattr(content, "PART_BYTES", 2000)
    page = text(admin.get(f"/tenants/{alpha}/documentation"))
    said = re.findall(r"name\d+\.example", _record_of(db, alpha).values["domains"])
    assert sorted(set(re.findall(r"name\d+\.example", page))) == said and len(said) < 100
    assert f"And {rows - len(said)} more in Office Sentry." in page


def _record_of(db, tenant_id):
    return content.build(db, store.get_tenant(db, tenant_id), parts=tuple(content.PARTS), link="", install="x")


def test_the_page_says_whether_it_is_what_the_record_says_now(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    connect(db, vault, service)
    _on(db, alpha)
    url = f"/tenants/{alpha}/documentation"
    assert "What it says after the next update" in text(admin.get(url))
    link = re.search(r"<dt>Office Sentry link</dt><dd>([^<]+)", text(admin.get(url)))[1]
    install = settings.load(db)["documentation.install"]
    record = content.build(db, store.get_tenant(db, alpha), parts=tuple(content.PARTS), link=link, install=install)
    sync.update(db, alpha, digest=record.digest)
    assert "What it says now" in text(admin.get(url))


def test_the_support_package_hides_companies_matched_before(admin, db, cfg, vault, service, two_tenants):
    alpha, bravo = two_tenants
    connect(db, vault, service)
    for tenant_id, company in ((alpha, "Zebrafish to Go (#21)"), (bravo, "Bravo Limited (#12)")):
        db.execute("INSERT OR IGNORE INTO documentation_companies VALUES ('21', 'Zebrafish to Go')")
        _match(admin, **{f"company_{tenant_id}": company, f"sure_{tenant_id}": company[-3:-1]})
    _on(db, bravo, company="12")
    _match(admin, **{f"company_{alpha}": "Charlie (#13)", f"sure_{alpha}": "13"})
    _match(admin, **{f"company_{bravo}": "", f"sure_{bravo}": "none"})
    settings.keep_companies(db, [])
    with transaction(db):
        sync.disconnect(db)
    said = support.build(db, cfg).files["activity.json"].decode()
    assert "documentation_matched" in said
    assert not [n for n in ("Zebrafish", "Bravo Limited", "Charlie") if n in said]


def test_not_switched_on_before_it_is_ready(admin, db, vault, service, two_tenants):
    alpha, _ = two_tenants
    connect(db, vault, service, **{"documentation.type_id": ""})
    settings.match(db, alpha, settings.companies(db)[0], "admin")
    admin.post(f"/tenants/{alpha}/documentation/on")
    assert settings.client(db, alpha)["on_at"] is None


def test_nobody_sends_what_they_cannot_open(client, db, vault, service, two_tenants, monkeypatch):
    """Somebody who manages settings, but may not open the Admins report."""
    from officesentry.web import client_overrides, documentation

    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    for module in (documentation, client_overrides):  # the page, and who may send it
        monkeypatch.setattr(module, "opens_on", lambda tenant_id: lambda report: report != "admins")
    connect(db, vault, service)
    settings.match(db, alpha, settings.companies(db)[0], "admin")
    url = f"/tenants/{alpha}/documentation"
    page = text(client.get(url))
    assert "Hidden: your account can't open this" in page and "Global Administrator" not in page
    client.post(f"{url}/on")
    assert settings.client(db, alpha)["on_at"] is None
    # With that part left out it's fine, and then the part can't be added...
    client.post(f"{PAGE}/parts", data={"parts": ["tenant"]})
    client.post(f"{url}/on")
    assert settings.client(db, alpha)["on_at"]
    client.post(f"{PAGE}/parts", data={"parts": ["tenant", "admins"]})
    assert settings.load(db)["documentation.parts"] == "tenant"
    client.post(f"{PAGE}/parts", data={"parts": ["tenant", "licences"]})
    assert settings.load(db)["documentation.parts"] == "tenant,licences"
    # ...nor the client sent to another company while somebody else has it on.
    settings.save(db, {"documentation.parts": "tenant,admins"})
    _match(client, **{f"company_{alpha}": "Charlie (#13)", f"sure_{alpha}": "13"})
    assert matched(db, alpha) == "11"


@pytest.mark.parametrize("layout", ["previous", "compare"])
def test_a_clients_page_is_in_its_settings_in_both_layouts(admin, db, vault, service, two_tenants, layout):
    connect(db, vault, service)
    db.execute("UPDATE users SET layout = ?", (layout,))
    page = text(admin.get(f"/tenants/{two_tenants[0]}/collection"))
    assert f'<a href="/tenants/{two_tenants[0]}/documentation">Documentation ' in page
    page = text(admin.get(f"/tenants/{two_tenants[0]}/documentation"))
    assert f'<a href="/tenants/{two_tenants[0]}/documentation" class="active" aria-current="page">' in page


def test_it_is_off_until_somebody_connects_one(admin, db, two_tenants):
    assert "Documentation</a>" not in text(admin.get(f"/tenants/{two_tenants[0]}/collection"))
    assert not settings.ready(settings.load(db)) and settings.clients(db) == {}


def test_itglue_regions_are_the_documented_ones():
    assert ITGLUE in {address for _, address in tools.ITGLUE_REGIONS.values()}
    assert all(re.fullmatch(r"https://api\.((eu|au)\.)?itglue\.com", a) for _, a in tools.ITGLUE_REGIONS.values())


def test_one_client_sends_its_own_parts_and_nobody_adds_what_they_cannot_open(
    admin, db, vault, service, two_tenants, monkeypatch
):
    from officesentry.web import client_overrides

    alpha, bravo = two_tenants
    connect(db, vault, service, **{"documentation.parts": "tenant,licences"})
    _on(db, alpha)
    page = f"/tenants/{alpha}/overrides"
    admin.post(page, data={"key": "documentation.parts", "action": "save", "value": ["tenant"]})
    parts = [settings.chosen_parts(settings.load(db, t)) for t in (alpha, bravo, None)]
    assert parts == [("tenant",), ("tenant", "licences"), ("tenant", "licences")]
    monkeypatch.setattr(client_overrides, "opens_on", lambda tenant_id: lambda report: report != "admins")
    admin.post(page, data={"key": "documentation.parts", "action": "save", "value": ["tenant", "admins"]})
    assert settings.chosen_parts(settings.load(db, alpha)) == ("tenant",)
    settings.save(db, {"documentation.parts": "tenant,admins"})  # nor by going back to a default that has it
    admin.post(page, data={"key": "documentation.parts", "action": "clear"})
    assert settings.chosen_parts(settings.load(db, alpha)) == ("tenant",)
