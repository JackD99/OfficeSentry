"""One app, every client (reports/one_app.py, /across/one-app): who has an app, who couldn't be checked, and nothing
about a client the person can't see."""

import copy
import json
import re
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import patch

import pytest
from openpyxl import load_workbook

from officesentry import roles, search_index, state_history, store
from officesentry.app_access import keys_text
from officesentry.reports import data_reports, one_app, views
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests.conftest import login, make_user
from tests.seed import seed_tenant
from tests.test_roles import role_user

NOW = datetime.now(UTC)
APP = "5f3c1a52-0b1d-4c6e-9a77-1d2e3f405162"
SECRET = {
    "keyId": "3d1f0c11-1111-4a4a-8b8b-0123456789ab",
    "startDateTime": "2026-10-03T09:00:00Z",
    "endDateTime": "2090-10-03T09:00:00Z",
    "displayName": "a name someone typed",
    "hint": "SECRET-HINT",
    "secretText": "SECRET-TEXT",
}
CERTIFICATE = {
    "keyId": "9c1f0c11-2222-4a4a-8b8b-0123456789ab",
    "startDateTime": "2024-01-02T09:00:00Z",
    "endDateTime": "2025-01-02T09:00:00Z",
    "type": "AsymmetricX509Cert",
    "usage": "Verify",
    "key": "PUBLIC-KEY",
}


def zoom(**fields):
    """Every tenant's apps, with Zoom under a real form of app ID and the credentials Microsoft lists on each."""
    apps = copy.deepcopy(gd.SERVICE_PRINCIPALS)
    for sp in apps:
        sp |= {"passwordCredentials": [], "keyCredentials": []}
        if sp["id"] == "sp-zoom":
            sp |= {"appId": APP} | fields
    return apps


def collect(db, tenant_id, apps, **kwargs):
    with patch.object(gd, "SERVICE_PRINCIPALS", apps):
        used = [gd._activity(APP, delegatedClient=3)]
        seed_tenant(db, tenant_id, app_sign_ins=used, **kwargs)


def reading(db, tenant_id, days_ago=0.0, apps=(), status="succeeded", truncated=0):
    """One run of Apps and consents holding ``apps``, without the rest of a collection."""
    rid = store.enqueue_run(db, tenant_id, "app_consents")
    db.execute("UPDATE runs SET status = 'running', truncated = ? WHERE id = ?", (truncated, rid))
    if status != "failed":
        store.add_objects(db, rid, "service_principal", [(sp["id"], sp) for sp in apps])
    store.finish_run(db, rid, status)
    at = (NOW - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M:%SZ")
    db.execute("UPDATE runs SET finished_at = ? WHERE id = ?", (at, rid))
    state_history.record_finished(db, rid)
    return at


def principal(app_id=APP, name="Zoom", **fields):
    return {"id": "sp1", "appId": app_id, "displayName": name, "type": "Application", "accountEnabled": True} | fields


def build(db, *tenant_ids, app_id=APP):
    return one_app.build(db, [store.get_tenant(db, t) for t in tenant_ids], app_id, NOW)


def rows(one, title):
    section = next(s for s in one.report.sections if s.title == title)
    return [dict(zip(section.columns, r, strict=True)) for r in section.rows]


def test_every_client_with_the_app_and_what_it_can_do_there(db, two_tenants):
    alpha, bravo = two_tenants
    collect(db, alpha, zoom(passwordCredentials=[SECRET], keyCredentials=[CERTIFICATE]))
    collect(db, bravo, [sp for sp in zoom() if sp["id"] != "sp-zoom"])
    one = build(db, alpha, bravo, app_id=APP.upper())
    assert (one.name, one.have, one.unchecked, one.clients) == ("Zoom", 1, 0, 2)
    assert one.answer == "At 1 of 2 clients." and one.made_by == "Zoom Video Communications (verified)"
    (row,) = rows(one, one_app.HAVE)
    assert row["Client"] == "Alpha Ltd" and row["Switched on"] == "Yes"
    assert row["Application permissions"] == "User.Read.All"
    assert row["Last sign-in"] == (NOW - timedelta(days=3)).date().isoformat()
    assert row["First seen"].endswith(" or earlier")  # it was there the first time anyone looked
    assert row[one_app.KEYS].parts == (
        "Secret from 3 Oct 2026 to 3 Oct 2090",
        "Certificate from 2 Jan 2024 to 2 Jan 2025 (expired)",
    )
    assert [r["Client"] for r in rows(one, one_app.WITHOUT)] == ["Bravo Inc"]


def test_only_ids_and_dates_of_keys_are_stored(db, two_tenants):
    alpha, _ = two_tenants
    collect(db, alpha, zoom(passwordCredentials=[SECRET], keyCredentials=[CERTIFICATE]))
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    stored = snap.objects("app_consents", "service_principal")
    found = next(sp for sp in stored if sp["appId"] == APP)["credentials"]
    assert found == [
        {"type": "secret", **{k: SECRET[k] for k in ("keyId", "startDateTime", "endDateTime")}},
        {"type": "certificate", **{k: CERTIFICATE[k] for k in ("keyId", "startDateTime", "endDateTime", "usage")}},
    ]
    assert not re.search("SECRET-|PUBLIC-KEY|someone typed", json.dumps(stored))


def test_keys_nobody_read_are_unknown_not_none(db, two_tenants):
    alpha, _ = two_tenants
    reading(db, alpha, apps=[principal()])  # collected before Office Sentry asked for them
    assert rows(build(db, alpha), one_app.HAVE)[0][one_app.KEYS] == "Not read yet"
    assert keys_text([], NOW) == "None"


def test_one_sign_in_certificate_reads_as_one():
    dates = {"startDateTime": "2026-01-01T00:00:00Z", "endDateTime": "2029-01-01T00:00:00Z"}
    held = [
        {"type": "secret", "keyId": "a", **dates},
        {"type": "certificate", "keyId": "a", "usage": "Sign", **dates},
        {"type": "certificate", "keyId": "b", "usage": "Verify", **dates},
        {"type": "secret", "keyId": "c", **dates},  # one that only shares the dates
    ]
    assert keys_text(held, NOW) == [
        "Sign-in certificate from 1 Jan 2026 to 1 Jan 2029",
        "Secret from 1 Jan 2026 to 1 Jan 2029",
    ]


@pytest.mark.parametrize("case", ["never", "failed", "old", "cut short", "paused"])
def test_a_client_that_couldnt_be_read_is_never_one_without_the_app(db, two_tenants, case):
    alpha, bravo = two_tenants
    reading(db, alpha, apps=[principal()])
    if case == "failed":
        reading(db, bravo, status="failed")
    elif case == "old":
        reading(db, bravo, days_ago=3)
    elif case == "cut short":
        reading(db, bravo, truncated=1, status="partial")
    elif case == "paused":
        reading(db, bravo)
        db.execute("UPDATE tenants SET enabled = 0 WHERE id = ?", (bravo,))
    one = build(db, alpha, bravo)
    assert (one.have, one.unchecked) == (1, 1) and not rows(one, one_app.WITHOUT)
    (row,) = rows(one, one_app.UNCHECKED)
    assert row["Client"] == "Bravo Inc" and row["Why"]
    assert (row["Last read"] == "Never") == (case in ("never", "failed"))
    assert build(db, bravo).answer == "None of these clients could be checked."


def test_an_app_in_old_data_is_still_listed_with_its_date(db, two_tenants):
    alpha, _ = two_tenants
    at = reading(db, alpha, days_ago=5, apps=[principal()])
    one = build(db, alpha)
    assert one.have == 1 and one.unchecked == 0 and one.report.notes
    assert rows(one, one_app.HAVE)[0]["Data from"] == at[:10]
    assert "Data from" not in one.report.sections[0].optional  # so the page shows it


def test_first_seen_is_the_first_reading_that_held_it(db, two_tenants):
    alpha, _ = two_tenants
    reading(db, alpha, days_ago=9)
    first = reading(db, alpha, days_ago=4, apps=[principal()])
    reading(db, alpha, apps=[principal(accountEnabled=False)])
    (row,) = rows(build(db, alpha), one_app.HAVE)
    assert row["First seen"] == first[:10] and row["Switched on"] == "No"


def test_permissions_that_werent_read_say_so(db, two_tenants):
    alpha, bravo = two_tenants
    reading(db, alpha, apps=[principal(permissionsUnread=True)])
    reading(db, bravo, apps=[principal(microsoft=True)])
    one = build(db, alpha, bravo)
    assert [r["Application permissions"] for r in rows(one, one_app.HAVE)] == ["Not read", "Not read"]


def test_a_name_that_is_another_apps_id_isnt_that_app(db, two_tenants):
    alpha, _ = two_tenants
    other = "00000000-1111-4222-8333-444455556666"
    reading(db, alpha, apps=[principal(app_id=other, name=APP)])
    for indexed in (False, True):
        if indexed:
            assert search_index.refresh(db, store.get_tenant(db, alpha))
        assert build(db, alpha).have == 0 and build(db, alpha, app_id=other).have == 1


def test_the_index_and_a_scan_find_the_same_apps(db, two_tenants):
    alpha, bravo = two_tenants
    collect(db, alpha, zoom())
    collect(db, bravo, zoom(displayName="Zoöm for Bravo"))
    tenants = [store.get_tenant(db, t) for t in two_tenants]

    def found(q):
        return [(m.app_id, m.name, m.made_by, len(m.clients)) for m in one_app.find(db, tenants, q, NOW).matches]

    scanned = {q: found(q) for q in ("zoo", "Zoöm for", "survey", APP[:8], "nothing like it")}
    for t in tenants:
        search_index.refresh(db, t)
    assert len(search_index.current(db, tenants)) == 2
    assert {q: found(q) for q in scanned} == scanned
    assert scanned["zoo"] == [(APP, "Zoom", "Zoom Video Communications (verified)", 2)]
    assert scanned["Zoöm for"] == [(APP, "Zoöm for Bravo", "Zoom Video Communications (verified)", 1)]
    assert scanned[APP[:8]][0][0] == APP and not scanned["nothing like it"]


def test_paste_an_id_or_a_name_and_open_the_row_at_the_client(client, db, two_tenants):
    alpha, bravo = two_tenants
    collect(db, alpha, zoom(passwordCredentials=[SECRET]))
    collect(db, bravo, zoom(displayName="Zoom for Bravo"))
    make_user(db, "admin")
    login(client, "admin")
    address = f"/across/one-app?app={APP}"
    for q in (APP, f"  Application (client) ID: {APP.upper()} ", "zoom"):
        assert client.get("/across/one-app", query_string={"q": q}).headers["Location"] == address
    page = client.get(address).get_data(as_text=True)
    assert "At 2 of 2 clients." in page and "Also called Zoom for Bravo" in page
    href = re.search(rf'href="(/tenants/{alpha}/data/apps\?[^"]+)"', page)[1].replace("&amp;", "&")
    report = client.get(href).get_data(as_text=True)
    assert APP in report and "1 of 2" in report  # the third-party table, kept to this app
    picked = client.get("/across/one-app?q=s").get_data(as_text=True)
    assert "at least 2 characters" in picked
    several = client.get("/across/one-app?q=o").status_code, client.get("/across/one-app?q=su").status_code
    assert several == (200, 302)
    assert "No app found" in client.get("/across/one-app?q=nothing+like+it").get_data(as_text=True)
    assert "Look up an app" in client.get("/across/one-app").get_data(as_text=True)
    search = client.get("/search?q=zoom").get_data(as_text=True)
    assert f'href="{address}"' in search


def test_downloads_hold_what_the_page_shows(client, db, two_tenants):
    alpha, bravo = two_tenants
    collect(db, alpha, zoom(passwordCredentials=[SECRET]))
    make_user(db, "admin")
    login(client, "admin")
    csv = client.get(f"/across/one-app.csv?app={APP}").get_data(as_text=True)
    assert "Alpha Ltd" in csv and "Secret from 3 Oct 2026 to 3 Oct 2090" in csv and "Bravo" not in csv
    assert "Bravo Inc" in client.get(f"/across/one-app.csv?app={APP}&section=2").get_data(as_text=True)
    book = load_workbook(BytesIO(client.get(f"/across/one-app.xlsx?app={APP}").data))
    text = " ".join(str(c.value) for sheet in book for row in sheet for c in row if c.value)
    assert "Alpha Ltd" in text and "Bravo Inc" in text and "SECRET" not in text
    assert client.get(f"/across/one-app.pdf?app={APP}").data.startswith(b"%PDF")
    assert client.get("/across/one-app.csv").status_code == 404
    assert client.get(f"/across/one-app.csv?app={APP}&section=9").status_code == 404


def test_nothing_says_a_client_someone_cant_see_has_the_app(client, db, two_tenants):
    alpha, bravo = two_tenants
    hidden = principal(name="Bravo's name for it")
    reading(db, alpha, apps=[principal("11111111-2222-4333-8444-555566667777", "Other")])
    reading(db, bravo, apps=[hidden, principal("99999999-2222-4333-8444-555566667777", "Only at Bravo", id="sp2")])
    for t in two_tenants:
        search_index.refresh(db, store.get_tenant(db, t))
    role_user(db, "tech", "second_line", tenants=[alpha])
    login(client, "tech")
    nowhere = "77777777-2222-4333-8444-555566667777"
    pages = [client.get(f"/across/one-app?app={a}").get_data(as_text=True) for a in (APP, nowhere)]
    same = [
        re.sub(r"nonce=\"[^\"]+\"|csrf[^>]+>|<wbr>", "", p).replace(a, "ID")
        for p, a in zip(pages, (APP, nowhere), strict=True)
    ]
    assert same[0] == same[1]  # an app only Bravo has reads exactly like one nobody has
    assert "Not at the one client we checked." in pages[0] and "Bravo" not in pages[0]
    names = client.get("/across/one-app?q=only+at").get_data(as_text=True)
    assert "No app found" in names and "Bravo" not in names
    for ext in ("csv", "xlsx"):
        assert b"Bravo" not in client.get(f"/across/one-app.{ext}?app={APP}").data


def test_a_client_whose_app_reports_are_closed_to_someone_is_left_out(client, db, two_tenants):
    alpha, bravo = two_tenants
    for t in two_tenants:
        reading(db, t, apps=[principal()])
    uid = role_user(db, "tech", "second_line", tenants=[alpha, bravo])
    user = db.execute("SELECT * FROM users WHERE id = ?", (uid,)).fetchone()
    roles.set_overrides(db, "admin", user, [roles.Override("reports.devices", bravo, False)])
    login(client, "tech")
    page = client.get(f"/across/one-app?app={APP}").get_data(as_text=True)
    assert "At 1 of 1 client." in page and "Bravo" not in page


def test_every_app_has_a_row_to_open_in_the_clients_report(db, two_tenants):
    alpha, _ = two_tenants
    apps = zoom()
    apps[0]["passwordCredentials"] = [SECRET]  # Microsoft Graph, which nobody should be adding one to
    apps.append(principal("22222222-2222-4333-8444-555566667777", "Idle", id="sp-idle"))
    apps[-1] |= {"passwordCredentials": [], "keyCredentials": [], "servicePrincipalType": "Application"}
    collect(db, alpha, apps)
    report = data_reports.build(db, store.get_tenant(db, alpha), "apps")
    other = next(s for s in report.sections if s.title == data_reports.OTHER_APPS)
    assert [r[0] for r in other.rows] == ["Idle", "Microsoft Graph", "Survey Tool"]
    assert not other.compare  # so the update doesn't read as changes at every client
    for sp in apps:
        one = build(db, alpha, app_id=sp["appId"])
        query = one.report.sections[0].rows[0][0].page_href.partition("?")[2].partition("#")[0]
        shown = views.apply(report, views.View.parse(query))
        table = next(
            s
            for s, whole in zip(shown.sections, report.sections, strict=True)
            if len(s.rows) < len(whole.rows) or len(whole.rows) == 1
        )
        assert table.rows[0][0] == sp["displayName"], sp["displayName"]
