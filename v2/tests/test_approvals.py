"""One sign-in makes every Microsoft app, and one link takes a client through approving them (web/approvals.py)."""

import html
import json
import re
from urllib.parse import parse_qs, urlsplit

import pytest
import responses

from officesentry import app_setup, defender_app, store
from officesentry.auditlog import addon
from officesentry.auditlog.feed import CONTENT_TYPES
from officesentry.entra import DEFENDER_APP_ID, DEFENDER_PERMISSIONS, MANAGEMENT_APP_ID
from tests import test_defender_app as defender
from tests import test_setup_wizard as wizard
from tests.auditdata import CLIENT_ID, addon_on
from tests.conftest import login, make_user

admin = wizard.admin


@pytest.fixture
def both(db, vault, two_tenants, monkeypatch):
    """The audit log's and Defender's apps are made, and only Alpha has a licence for Defender."""
    addon_on(db, vault)
    defender.make_app(db, vault)
    monkeypatch.setattr(defender_app, "has_licence", lambda conn, tenant_id: tenant_id == two_tenants[0])
    return two_tenants


def _links(page: str) -> list[dict]:
    """The state and app of every approval link on a page."""
    found = {html.unescape(u) for u in re.findall(r"https://login[^\"\s<]+adminconsent[^\"\s<]+", page)}
    return [{k: v[0] for k, v in parse_qs(urlsplit(u).query).items()} for u in sorted(found)]


def _returned(app, state: str, **query) -> str:
    answer = {"admin_consent": "True", "state": state} | query
    return app.test_client().get("/consent/callback", query_string=answer).get_data(as_text=True)


def _first_link(app, db, tenant_id: int, connection_id: int) -> str:
    from officesentry.web import onboarding

    with app.test_request_context("/"):
        app.preprocess_request()
        link = onboarding.client_link(store.get_tenant(db, tenant_id), store.get_connection(db, connection_id))
    return parse_qs(urlsplit(link).query)["state"][0]


def test_one_link_leads_through_every_app(app, db, both, connection_id):
    alpha, bravo = both
    page = _returned(app, _first_link(app, db, alpha, connection_id))
    (link,) = _links(page)
    assert "Two more to approve" in page and link["client_id"] == CLIENT_ID
    page = _returned(app, link["state"])
    (link,) = _links(page)
    assert "One more to approve" in page and link["client_id"] == defender.APP_ID
    page = _returned(app, link["state"])
    assert not _links(page) and "nothing else to do" in page
    assert addon.row_for(db, alpha)["approved_at"] and defender_app.row_for(db, alpha)["approved_at"]
    # Bravo has no licence for Defender, so it's asked for the audit log alone.
    page = _returned(app, _first_link(app, db, bravo, connection_id))
    assert "One more to approve" in page
    assert not _links(_returned(app, _links(page)[0]["state"]))


def test_nobody_is_led_on_who_said_no_or_is_switched_off(app, db, both, connection_id):
    alpha, bravo = both
    state = _first_link(app, db, alpha, connection_id)
    assert not _links(_returned(app, state, admin_consent="", error="access_denied"))
    addon.switch_off(db, store.get_tenant(db, bravo), "priya")
    assert not _links(_returned(app, _first_link(app, db, bravo, connection_id)))


def test_whats_collected_offers_what_is_left(admin, db, both):
    alpha, bravo = both
    page = admin.get(f"/tenants/{alpha}/extra-data").get_data(as_text=True)
    assert "Still to approve" in page and "2 more read-only apps" in page
    assert "Defender for Endpoint" in page and "No licence here includes" not in page
    admin.post(f"/tenants/{alpha}/extra-data/sent")
    assert addon.row_for(db, alpha)["sent_at"] and defender_app.row_for(db, alpha)["sent_at"]
    assert addon.row_for(db, bravo) is None
    addon.switch_off(db, store.get_tenant(db, bravo), "admin")
    page = admin.get(f"/tenants/{bravo}/extra-data").get_data(as_text=True)
    assert "Still to approve" not in page and "No licence here includes" in page
    page = admin.get("/admin/extra-data").get_data(as_text=True)
    assert page.count("Send the link</a>") == 1  # Alpha's


def test_staff_without_the_client_cannot_open_or_send(client, db, both):
    alpha, bravo = both
    make_user(db, "bob", role="analyst", tenants=[bravo])
    login(client, "bob")
    for path in ("extra-data", "extra-data/sent", "extra-data/stop"):
        answer = (
            client.get(f"/tenants/{alpha}/{path}") if path == "extra-data" else client.post(f"/tenants/{alpha}/{path}")
        )
        assert answer.status_code in (403, 404)
    assert addon.row_for(db, alpha) is None


def test_a_client_that_removed_the_app_and_approves_again_is_read_again(db, vault, two_tenants):
    alpha, bravo = two_tenants
    addon_on(db, vault, two_tenants)
    addon.mark_removed(db, alpha)
    addon.switch_off(db, store.get_tenant(db, bravo), "priya")
    for t in two_tenants:
        addon.client_approved(db, store.get_tenant(db, t))
    assert addon.state(addon.row_for(db, alpha)).key == "approved"
    assert addon.state(addon.row_for(db, bravo)).key == "off"


def test_a_feed_microsoft_turned_off_is_not_started_by_opening_the_link_again(db, vault, two_tenants):
    alpha = two_tenants[0]
    addon_on(db, vault, [alpha])
    addon.check_running(db, store.get_tenant(db, alpha), dict.fromkeys(CONTENT_TYPES, "disabled"))
    addon.client_approved(db, store.get_tenant(db, alpha))
    assert addon.state(addon.row_for(db, alpha)).key == "off"


def test_switched_off_while_its_feed_is_being_started_it_is_stopped_again(db, vault, two_tenants, monkeypatch):
    alpha = two_tenants[0]
    addon_on(db, vault)
    db.execute("UPDATE tenants SET consented_at = '2026-01-01T00:00:00Z'")
    addon.client_approved(db, store.get_tenant(db, alpha))

    class Feed:
        asked = 0

        def subscriptions(self):
            return {}

        def start(self, content_type):
            self.asked += 1
            if self.asked == len(CONTENT_TYPES):  # the stop is over before Microsoft hears the last start
                addon.switch_off(db, store.get_tenant(db, alpha), "priya")
                db.execute("UPDATE tasks SET status = 'succeeded' WHERE kind = 'audit_stop'")
            return "enabled"

    monkeypatch.setattr(addon, "client_for", lambda *args, **kwargs: feed)
    feed = Feed()
    assert not addon.confirm(db, vault, store.get_tenant(db, alpha)).ok
    assert addon.left_off(addon.row_for(db, alpha))
    (left,) = db.execute("SELECT payload FROM tasks WHERE kind = 'audit_stop' AND status = 'queued'").fetchall()
    assert json.loads(left["payload"])["stop"] == list(CONTENT_TYPES)
    assert not db.execute("SELECT 1 FROM runs WHERE tenant_id = ?", (alpha,)).fetchone()


# -- One sign-in ----------------------------------------------------------------------------------------------------


def _graph_with_everything():
    services = [
        {"id": "sp-feed", "appId": MANAGEMENT_APP_ID, "appRoles": wizard._roles(["ActivityFeed.Read"], [])},
        {"id": "sp-mde", "appId": DEFENDER_APP_ID, "appRoles": wizard._roles(DEFENDER_PERMISSIONS, [])},
    ]

    def service(request):
        asked = parse_qs(urlsplit(request.url).query).get("$filter", [""])[0]
        return 200, {}, json.dumps({"value": [s for s in services if s["appId"] in asked]})

    responses.add_callback("GET", f"{wizard.GRAPH}/servicePrincipals", callback=service)
    made = iter(("app-one", "app-two", "app-three"))
    return responses.add_callback(
        "POST",
        f"{wizard.GRAPH}/applications",
        callback=lambda request: (201, {}, json.dumps({"id": "o", "appId": next(made)})),
    )


@responses.activate
@pytest.mark.parametrize("refused", [False, True])
def test_the_button_makes_every_app_that_is_missing(admin, db, connection_id, refused):
    if refused:  # the MSP switched it off for good
        db.execute("INSERT INTO settings (key, value) VALUES ('audit_addon', '0')")
    db.execute("UPDATE app_connections SET client_id = 'main' WHERE id = ?", (connection_id,))
    page = admin.get("/admin/extra-data").get_data(as_text=True)
    assert "Set up " in page and ("Office Sentry makes both" in page) is not refused
    wizard._device_code()
    where = "defender" if refused else "audit-addon"
    assert f'action="/admin/{where}/setup"' in page
    assert admin.post(f"/admin/{where}/setup", data={"cloud": "commercial"}).status_code == 302
    wizard._token(wizard.SIGNED_IN)
    _graph_with_everything()
    assert admin.post(f"/admin/{where}/setup/check", headers=wizard.JSON).get_json()["status"] == "done"
    assert len(store.list_connections(db, store.DEFENDER)) == 1
    assert len(store.list_connections(db, store.AUDIT)) == (0 if refused else 1)
    assert addon.enabled(db) is not refused and not app_setup.missing_apps(db, "commercial")
    each = [json.loads(c.request.body) for c in responses.calls if c.request.url.endswith("/applications")]
    assert all(len(b["requiredResourceAccess"]) == 1 for b in each)  # neither asks for the other's
    assert "Set up " not in admin.get("/admin/extra-data", follow_redirects=True).get_data(as_text=True)
