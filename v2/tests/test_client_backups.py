"""Backup products (client_backups.py, reports/client_backups.py, /across/client-backups): which clients have one, the
ones Office Sentry is told about, and what the insurance evidence says of it."""

import re
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from openpyxl import load_workbook

from officesentry import client_backups, known_apps, permissions, store
from officesentry.client_backups import CONNECTED, NEVER, NONE, OFF, QUIET, REPLACED, UNSURE
from officesentry.reports import client_backups as page
from officesentry.reports import evidence, evidence_backups, schemes, views
from officesentry.reports.evidence_base import NOT_KNOWN
from officesentry.snapshot import TenantSnapshot, own_app_ids
from tests.conftest import login, make_user
from tests.test_limited_roles import _limited
from tests.test_one_app import principal, reading

NOW = datetime.now(UTC)
BARRACUDA = "bea75f7a-2505-46e8-9bf6-d3f7da9c9da7"
ALCION = next(a.app_id for a in known_apps.APPS if a.name == "Alcion")
OLD_CONNECTWISE = next(iter(client_backups.RETIRED))
OTHER = "77777777-aaaa-4bbb-8ccc-123456789012"
URL = "/across/client-backups"
ADD = f"{URL}/products"


def app(app_id=BARRACUDA, name="Backup app", **fields):
    return principal(app_id, name, id=f"sp-{app_id[:8]}", **fields)


def signed_in(db, tenant_id, used=None, **status):
    """One run of App sign-ins: {app ID: days ago}, or not available."""
    rid = store.enqueue_run(db, tenant_id, "app_sign_ins")
    db.execute("UPDATE runs SET status = 'running' WHERE id = ?", (rid,))
    store.add_objects(db, rid, "app_sign_in_status", [("status", {"available": True} | status)])
    seen = [
        (i, {"appClient": (NOW - timedelta(days=d)).strftime("%Y-%m-%dT%H:%M:%SZ")}) for i, d in (used or {}).items()
    ]
    store.add_objects(db, rid, "app_activity", seen)
    store.finish_run(db, rid, "succeeded")


def permitted(db, tenant_id, sp_id, permission="Mail.Read"):
    rid = TenantSnapshot(db, store.get_tenant(db, tenant_id)).runs["app_consents"]["id"]
    row = {"clientId": sp_id, "permission": permission}
    store.add_objects(db, rid, "app_permission", [(f"{sp_id}-{permission}", row)])


def look(db, tenant_id, ours=None):
    return client_backups.look(
        TenantSnapshot(db, store.get_tenant(db, tenant_id)), client_backups.added(db), datetime.now(UTC), ours
    )


def build(db, *ids):
    return page.build(db, [store.get_tenant(db, i) for i in ids], datetime.now(UTC))


def rows(found):
    section = found.report.sections[0]
    return {str(r[0]): dict(zip(section.columns, r, strict=True)) for r in section.rows}


# -- The list of apps ------------------------------------------------------------------


def test_an_app_its_maker_replaced_is_still_a_backup_product():
    assert client_backups.RETIRED.keys() <= {a.app_id for a in known_apps.APPS if a.kind == known_apps.BACKUP}


# -- What one client has ---------------------------------------------------------------


@pytest.mark.parametrize(
    ("apps", "used", "state"),
    [
        ([app()], {BARRACUDA: 1}, CONNECTED),
        ([app(BARRACUDA.upper())], {BARRACUDA.upper(): 1}, CONNECTED),
        ([app()], {BARRACUDA: 6}, CONNECTED),
        ([app()], {BARRACUDA: 9}, QUIET),
        ([app()], {}, NEVER),
        ([app(accountEnabled=False)], {BARRACUDA: 1}, OFF),
        ([app(OLD_CONNECTWISE)], {OLD_CONNECTWISE: 0}, REPLACED),
        ([app(OTHER, "Barracuda Cloud-to-Cloud Backup")], {OTHER: 0}, NONE),  # a name proves nothing
        ([app(microsoft=True)], {BARRACUDA: 1}, NONE),
        ([], {}, NONE),
        ([app(accountEnabled=False), app(ALCION)], {ALCION: 1}, CONNECTED),  # the one that works speaks
    ],
)
def test_state(db, two_tenants, apps, used, state):
    alpha, _ = two_tenants
    reading(db, alpha, apps=apps)
    signed_in(db, alpha, used)
    assert look(db, alpha).state == state


def test_sign_ins_nobody_could_read_are_never_called_quiet(db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha, apps=[app()])
    assert look(db, alpha).state == UNSURE and look(db, alpha).signs == "unread"
    signed_in(db, alpha, available=False, reason="permission")
    assert look(db, alpha).state == UNSURE and look(db, alpha).signs == "permission"
    assert look(db, bravo) is None


def test_an_app_named_like_one_is_only_a_suggestion(db, two_tenants):
    alpha, _ = two_tenants
    ids = [f"{n}7777777-aaaa-4bbb-8ccc-123456789012" for n in range(4)]
    apps = [
        app(ids[0], "Veeam Data Cloud"),
        app(ids[1], "Backup photos"),  # can't read anything much
        app(ids[2], "Rubber ducks"),
        app(ids[3], "Backups", accountEnabled=False),
    ]
    reading(db, alpha, apps=apps)
    for i in (0, 2, 3):
        permitted(db, alpha, f"sp-{ids[i][:8]}")
    found = look(db, alpha, own_app_ids(db))
    assert found.state == NONE and [sp["appId"] for sp in found.possible] == [ids[0]]
    permitted(db, alpha, f"sp-{ids[2][:8]}", "BackupRestore-Configuration.Read.All")
    assert len(look(db, alpha, own_app_ids(db)).possible) == 2


# -- Every client ------------------------------------------------------------------------


def test_clients_without_one_are_listed_apart_from_those_not_checked(db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha)
    found = build(db, alpha, bravo)
    assert found.answer == "0 of 2 clients have a backup product connected."
    assert found.rest == "1 has none we recognise and 1 couldn't be checked."
    by = rows(found)
    assert [r["Status"] for r in by.values()] == [NONE, page.UNCHECKED]
    assert "haven't been read" in list(by.values())[1]["Backup product"]
    # Data too old to go by says nothing about today, whatever it held.
    reading(db, alpha, days_ago=5)
    reading(db, bravo, days_ago=5, apps=[app()])
    found = build(db, alpha, bravo)
    assert found.counts[page.UNCHECKED] == 2 and found.answer == "None of these clients could be checked."
    assert [str(r["Backup product"]) for r in rows(found).values()].count("Barracuda Cloud-to-Cloud Backup") == 1


def test_more_apps_than_could_be_read_only_casts_doubt_on_finding_none(db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha, truncated=1)
    reading(db, bravo, truncated=1, apps=[app()])
    signed_in(db, bravo, {BARRACUDA: 0})
    counts = build(db, alpha, bravo).counts
    assert counts[page.UNCHECKED] == counts[CONNECTED] == 1


def test_each_figure_opens_exactly_that_many_clients(db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha, apps=[app()])
    signed_in(db, alpha, {BARRACUDA: 30})
    reading(db, bravo)
    report = build(db, alpha, bravo).report
    assert sum(t.value for t in report.tiles) == 2
    for tile, href in zip(report.tiles, views.headline_links(report, URL)["tiles"], strict=True):
        if tile.value:
            view = views.View.parse(_args(href))
            assert len(views.apply(report, view).sections[0].rows) == tile.value, tile.label


def _args(href):
    from urllib.parse import parse_qsl, urlsplit

    from werkzeug.datastructures import MultiDict

    return MultiDict(parse_qsl(urlsplit(href).query))


def test_telling_it_about_a_product(client, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "admin")
    login(client, "admin")
    reading(db, alpha, apps=[app(OTHER, "Keepsafe Backup", publisherName="Keepsafe Ltd")])
    permitted(db, alpha, f"sp-{OTHER[:8]}")
    signed_in(db, alpha, {OTHER: 0})
    reading(db, bravo)
    html = client.get(URL).get_data(as_text=True)
    assert "not that a backup worked or can be restored" in html
    assert (
        "Apps that might be a backup product" in html and "Keepsafe Ltd" in html and "This is a backup product" in html
    )
    form = {"name": "Keepsafe  Backup", "app_ids": f"ID: {OTHER.upper()}"}
    html = client.post(ADD, data=form, follow_redirects=True).get_data(as_text=True)
    assert "Keepsafe Backup now counts as a backup product." in html and "1 of 2 clients has" in html
    assert "Apps that might be" not in html and "Products added here" in html
    assert look(db, alpha).state == CONNECTED
    audited = db.execute("SELECT detail FROM audit_log WHERE action = 'backup_product_added'").fetchall()
    assert [r["detail"] for r in audited] == [f"Keepsafe Backup: {OTHER}"]

    gone = {"name": "Keepsafe Backup"}
    assert "no longer counts" in client.post(f"{ADD}/remove", data=gone, follow_redirects=True).get_data(as_text=True)
    assert look(db, alpha).state == NONE


@pytest.mark.parametrize(
    ("name", "ids", "said"),
    [
        ("", OTHER, "name"),
        ("X", "not an id", "app ID"),
        ("X", BARRACUDA, "already recognises"),
        ("X", "11111111-2222-3333-4444-555555555555", "own app"),
    ],
)
def test_what_cannot_be_added(db, two_tenants, name, ids, said):
    with pytest.raises(client_backups.NotAdded, match=said):
        client_backups.add(db, name, ids, "admin")
    assert client_backups.added(db) == {}


def test_only_those_who_manage_every_client_change_the_list(client, db, two_tenants):
    alpha, bravo = two_tenants
    client_backups.add(db, "Hidden product", OTHER, "admin")
    reading(db, bravo, apps=[app(OTHER, "Bravo's backup")])
    reading(db, alpha)
    _limited(db, "some", [*permissions.SEE, "clients.manage"], tenants=[alpha])
    login(client, "some")
    html = client.get(URL).get_data(as_text=True)
    assert (
        "Alpha" in html and "Bravo" not in html and "Hidden product" not in html and "Add a backup product" not in html
    )
    form = {"name": "Mine", "app_ids": ALCION[:-1] + "0"}
    assert client.post(ADD, data=form).status_code == 403
    assert client.post(f"{ADD}/remove", data=form | {"name": "Hidden product"}).status_code == 403
    assert client_backups.added(db) == {OTHER: "Hidden product"}


def test_downloads(client, db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha, apps=[app()])
    signed_in(db, alpha, {BARRACUDA: 0})
    reading(db, bravo)
    make_user(db, "admin")
    login(client, "admin")
    html = client.get(URL).get_data(as_text=True)
    href = re.search(r'href="([^"]+)" data-view>None recognised', html)[1].replace("&amp;", "&")
    csv = client.get(href.split("#")[0].replace(URL, f"{URL}.csv")).get_data(as_text=True)
    assert "Bravo" in csv and "Alpha" not in csv
    assert client.get(f"{URL}.pdf").data.startswith(b"%PDF")
    book = load_workbook(BytesIO(client.get(f"{URL}.xlsx").data))
    said = " ".join(str(c.value) for ws in book for row in ws.iter_rows() for c in row if c.value)
    assert "Barracuda Cloud-to-Cloud Backup" in said and "not that a backup worked" in said


# -- The insurance evidence --------------------------------------------------------------


def answer(db, tenant_id):
    return evidence_backups.answer(TenantSnapshot(db, store.get_tenant(db, tenant_id)), {})


def test_evidence_names_the_product_and_never_answers(db, two_tenants):
    alpha, _ = two_tenants
    assert answer(db, alpha) == (NOT_KNOWN, evidence_backups.UNREAD)
    reading(db, alpha)
    known, why, seen = answer(db, alpha)
    assert known == NOT_KNOWN and "No backup product that Office Sentry recognises" in why and not seen.worry
    assert not seen.text  # the question's own template stands

    reading(db, alpha, apps=[app()])
    signed_in(db, alpha, {BARRACUDA: 0})
    known, why, seen = answer(db, alpha)
    assert known == NOT_KNOWN and "last signed in on" in why and evidence_backups.CAVEAT in seen.said
    assert (
        "by [Barracuda Cloud-to-Cloud Backup, once checked] to storage" in seen.text
        and "[date]" in seen.text
        and not seen.worry
    )
    tenant = store.get_tenant(db, alpha)
    judged = schemes.assess(db, tenant, "insurance").by_key["backups"]
    assert judged.verdict == schemes.MANUAL and any("Barracuda" in e for e in judged.evidence)
    pack = {c.control.key: c for c in evidence.build(db, tenant).controls}["backups"]
    assert pack.status == evidence.NOT_ASSESSED and any("Barracuda" in e for e in pack.evidence)


@pytest.mark.parametrize(
    ("fields", "days", "said"), [({}, 40, "but last signed"), ({"accountEnabled": False}, 2, "off")]
)
def test_evidence_worries_about_one_that_stopped(db, two_tenants, fields, days, said):
    alpha, _ = two_tenants
    reading(db, alpha, apps=[app(**fields)])
    signed_in(db, alpha, {BARRACUDA: days})
    _, why, seen = answer(db, alpha)
    assert said in why and seen.worry and not seen.text
