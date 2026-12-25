"""A portal kept off the internet: how that's known, what the check finds, and what clients are sent instead of links
they can't open (officesentry/reach.py, docs/deploy/private.md)."""

import json
import re
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch

import pytest
import requests
import responses

from officesentry import address_check, onboarding, outbound, reach, share_links, store, tasks, updates, worker
from officesentry.config import load_config
from officesentry.schedule import TickContext
from tests.conftest import login, make_user

ADDRESS = "https://sentry.northwind-it.co.uk"
GUIDE = Path(__file__).resolve().parents[1] / "docs" / "deploy" / "private.md"


@pytest.fixture
def at(cfg):
    """The portal at its own address, reached as ``setting`` says."""

    def set_to(setting="", address=ADDRESS):
        cfg.base_url, cfg.reach, cfg.secure_cookies = address, setting, True
        return cfg

    kept = cfg.secure_cookies
    yield set_to
    cfg.secure_cookies = kept


def checked(db, cfg, resolves=("10.20.0.5",), **answers):
    """A check with every service answering, except the addresses in ``answers`` (by host)."""
    found = {"return_value": list(resolves)} if resolves else {"side_effect": outbound.LookupFailed("x")}
    with patch.object(outbound, "resolve", **found), responses.RequestsMock(assert_all_requests_are_fired=False) as r:
        r.get(f"{ADDRESS}/health", **answers.pop("health", {"json": {"ok": True, "version": "2.21.0"}}))
        for path in ("login", "brand.css"):
            r.get(f"{ADDRESS}/{path}", **answers.pop(path.partition(".")[0], {"status": 200}))
        for _, url in reach.outgoing(db):
            r.get(url, **answers.pop(url.split("//")[1].split(".")[0], {"status": 404}))
        assert not answers
        result = reach.check(db, cfg)
        for call in r.calls:  # nothing but a plain GET leaves the server
            assert (
                call.request.method == "GET" and not call.request.body and "Authorization" not in call.request.headers
            )
    return {f.title: f for f in result.found}, result


def test_the_setting_is_one_of_three(monkeypatch, tmp_path):
    monkeypatch.setenv("OFFICESENTRY_REACH", " Private ")
    assert load_config(data_dir=tmp_path).reach == "private"
    monkeypatch.setenv("OFFICESENTRY_REACH", "vpn")
    with pytest.raises(ValueError, match="OFFICESENTRY_REACH must be one of internet, approvals, private"):
        load_config(data_dir=tmp_path)


def test_a_guess_is_never_taken_for_what_someone_said(db, at):
    cfg = at()
    assert reach.of(db, cfg) == reach.Reach("", False)
    _, result = checked(db, cfg)
    with patch.object(reach, "check", return_value=result):
        reach._run(TickContext(None, db, None, cfg, datetime.now(UTC)))
    guess = reach.of(db, cfg)
    assert guess.closed and not guess.told and "private network" in guess.why
    assert not reach.clients_shut_out(cfg) and not reach.no_way_back(cfg)  # so nothing clients get changes
    assert reach.of(db, at(address="https://other.northwind-it.co.uk")).key == ""  # that check was of another address
    assert reach.of(db, at(address="https://sentry.tail1234.ts.net")).closed
    cfg = at()
    db.execute("DELETE FROM settings WHERE key = ?", (reach.STORED,))
    cfg.portal_ips = "198.51.100.7/32"
    assert reach.of(db, cfg).closed
    cfg.portal_ips = "0.0.0.0/0"
    assert not reach.of(db, cfg).closed
    cfg.portal_ips = ""
    assert reach.of(db, at("internet")) == reach.Reach("internet", True)


@pytest.mark.parametrize(
    "address, private",
    [("10.0.0.5", True), ("100.101.102.103", True), ("fd7a:115c:a1e0::1", True), ("::ffff:192.168.1.2", True)]
    + [("203.0.112.7", False), ("100.128.0.1", False), ("2a00:1450::1", False)],
)
def test_which_addresses_are_private(address, private):
    assert reach.is_private(address) is private


def test_the_check_says_where_the_name_points(db, at):
    name = "Where its name points"
    assert checked(db, at("private"))[0][name].status == "ok"
    public = checked(db, at("private"), ("203.0.112.7",))[0][name]
    assert public.status == "warn" and "on a phone with Wi-Fi and VPN off" in public.text  # never "it's closed"
    assert "approval pages" in checked(db, at("approvals"))[0][name].text
    assert checked(db, at("internet"))[0][name].status == "warn"
    assert checked(db, at("private"), ("10.0.0.5", "203.0.112.7"))[0][name].status == "warn"
    unknown, _ = checked(db, at("private"), ())
    assert unknown[name].status == "unknown" and "Opening it from this server" not in unknown


def test_the_check_tries_the_portal_as_the_stranger_it_is(db, at):
    title, public = "Opening it from this server", ("203.0.112.7",)
    refused = {"status": 404, "body": "Not found"}
    door = checked(db, at("approvals"), public, health=refused, login=refused)[0][title]
    assert door.status == "ok" and "it's a stranger too" in door.text
    # The sign-in page opens, or the approval pages don't: no claim that the list works.
    for answers in ({"login": {"status": 200}}, {"login": refused, "brand": refused}):
        found = checked(db, at("approvals"), public, health=refused, **answers)[0][title]
        assert found.status == "unknown" and "stranger" not in found.text
    own = checked(db, at("private"), health={"body": requests.exceptions.SSLError("unknown authority")})[0][title]
    assert own.status == "unknown" and "your own authority" in own.text and "port 80" not in own.text


def test_the_check_names_the_service_a_firewall_blocks(db, at, connection_id):
    store.create_tenant(db, "Alpha Ltd", "alpha.onmicrosoft.com", connection_id)
    found, _ = checked(
        db,
        at("private"),
        graph={"body": requests.exceptions.ConnectionError("blocked")},
        outlook={"body": requests.exceptions.SSLError("inspected")},
    )
    assert found["Microsoft sign-in"].status == "ok"
    graph = found["Microsoft Graph, for most reports"]
    assert graph.status == "warn" and re.search(r"\bgraph\.microsoft\.com\b.*port 443", graph.text, re.S)
    assert "inspect" in found["Exchange Online, for mailbox reports"].text
    assert "The list of releases" in found
    updates.set_checking(db, False)
    assert "The list of releases" not in checked(db, at("private"))[0]  # GitHub isn't asked once that's off
    db.execute("UPDATE tenants SET cloud = 'gcc_high'")
    assert {u for _, u in reach.outgoing(db)} == {
        "https://login.microsoftonline.us",
        "https://graph.microsoft.us",
        "https://outlook.office365.us",
    }


def test_it_checks_daily_only_where_the_portal_is_closed(app, db, at):
    now = datetime.now(UTC)
    assert not reach.due(db, at(), now) and not reach.due(db, at("internet"), now)
    cfg = at("private")
    reach._daily(TickContext(app, db, None, cfg, now))
    assert reach.checking(db) and not reach.due(db, cfg, now)
    db.execute("UPDATE tasks SET status = 'failed'")
    assert not reach.due(db, cfg, now + timedelta(hours=1))  # a failure isn't tried again every minute
    assert reach.due(db, cfg, now + timedelta(hours=25))
    db.execute("UPDATE tasks SET status = 'succeeded'")
    assert reach.due(db, cfg, now)  # a check that was about another address or setting
    assert "officesentry.reach" in worker.JOB_MODULES and "officesentry.reach" in worker.TASK_MODULES


def test_the_page_leads_with_what_stops(app, client, db, at, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    at()
    page = client.get("/admin/reach").text
    assert "can't tell who can open it" in page.replace("&#39;", "'") and "What closing it would stop" in page
    at("private")
    make_user(db, "jo@alpha.com", role="client", tenants=[two_tenants[0]])
    page = client.get("/admin/reach").text
    assert "1 client account" in page and page.index('id="stops"') < page.index('id="works"')
    assert client.post("/admin/reach/check").status_code == 302
    waiting = client.get("/admin/reach")
    assert "Checking now" in waiting.text and waiting.headers["Refresh"] == "5"
    _, result = checked(db, at("private"), graph={"body": requests.exceptions.ConnectionError("blocked")})
    task = tasks.pending(db, reach.KIND)
    db.execute("UPDATE tasks SET status = 'succeeded' WHERE id = ?", (task["id"],))
    with patch.object(reach, "check", return_value=result):
        assert reach._run(TickContext(app, db, None, at("private"), datetime.now(UTC))) == {"problems": 1}
    done = client.get("/admin/reach")
    assert (
        "Needs a look" in done.text
        and re.search(r"\bgraph\.microsoft\.com\b", done.text)
        and "Refresh" not in done.headers
    )
    assert json.loads(db.execute("SELECT value FROM settings WHERE key = ?", (reach.STORED,)).fetchone()[0])


def test_every_feature_says_how_it_fares_in_both_setups():
    for key in ("private", "approvals"):
        fares = reach.fares(key)
        assert sum(map(len, fares.values())) == len(reach.FEATURES) and all(t for v in fares.values() for _, t in v)
    assert "Clients approving Office Sentry" in dict(reach.fares("private")["changes"])
    assert "Clients approving Office Sentry" in dict(reach.fares("approvals")["works"])


def test_a_client_is_told_what_they_see_after_approving(client, db, at, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    alpha, _ = two_tenants
    db.execute("UPDATE tenants SET consented_at = NULL")
    url, told = f"/admin/onboarding/{alpha}", "our reporting server isn&#39;t on the internet"
    for setting, says in (("", False), ("approvals", False), ("private", True)):
        at(setting)
        page = client.get(url).text
        assert (told in page) is says and ("skip Mark as sent" in page) is says, setting
        assert "Press Accept.\n\n3. In the Microsoft" in page or says
    client.post(url + "/sent", data={"sent": "1"})
    assert "skip Mark as sent" not in client.get(url).text
    # Nobody comes back, and the worker still looks for the approval by itself.
    assert onboarding.due(db, datetime.now(UTC)) == [alpha]


def test_links_nobody_outside_can_open_say_so(client, db, at, two_tenants):
    make_user(db, "admin")
    login(client, "admin")
    alpha, _ = two_tenants
    share_links.switch(db, True, "admin")
    warning = "closed to the internet"
    pack = f"/tenants/{alpha}/evidence/cyber-essentials/share"
    for url in (f"/tenants/{alpha}/sign-in", "/admin/status", "/admin/assistants", pack):
        at("internet")
        assert warning not in client.get(url).text, url
        at("private")
        assert warning in client.get(url).text, url
    assert "Unless you let these links through" not in client.get(pack).text
    at("approvals")
    assert "Unless you let these links through" in client.get(pack).text


def test_only_clients_who_cannot_open_the_portal_lose_its_links(cfg, at):
    client_contact, team = {"tenant_id": 1}, {"tenant_id": None}
    for setting in ("", "internet"):
        assert reach.links_open(at(setting), [client_contact])
    for setting in ("private", "approvals"):
        assert reach.links_open(at(setting), [team]) and not reach.links_open(at(setting), [team, client_contact])


def test_setup_link_doesnt_ask_for_open_ports_on_a_closed_portal(at):
    for body in (requests.exceptions.SSLError("x"), requests.exceptions.ConnectionError("x")):
        with patch.object(outbound, "resolve", return_value=["10.20.0.5"]), responses.RequestsMock() as r:
            r.get(f"{ADDRESS}/health", body=body)
            said = address_check.test(at("private"))
            assert not said.works and "ports 80 and 443" not in said.text
            assert "computers" in said.text or "VPN" in said.text
    with patch.object(outbound, "resolve", side_effect=outbound.LookupFailed("x")):
        assert "public address" not in address_check.test(at("private")).text


# -- The guide's Caddyfile ---------------------------------------------------------------------------------------


def _door() -> re.Pattern:
    """The paths strangers may open, from the Caddyfile in the guide."""
    text = GUIDE.read_text(encoding="utf-8")
    return re.compile(re.search(r"vars_regexp \{path\} (\S+)", text)[1])


def test_a_stranger_gets_the_approval_pages_and_nothing_else(app):
    """The guide's rule against every page there is. It was also run in Caddy with paths written to slip past it."""
    door = _door()
    opened = set()
    for rule in app.url_map.iter_rules():
        path = re.sub(r"<[^>]+>", "1", rule.rule)
        if door.fullmatch(path):
            opened.add(rule.endpoint)
    assert opened <= {"static", "branding.brand_css", "branding.logo", "tenants.consent_callback", "approval.page"}
    assert {"static", "branding.brand_css", "branding.logo", "tenants.consent_callback"} <= opened
    for path in ("/static/../login", "/static/a/../../login", "/approval/../login", "/approval/a/b", "/static/.env"):
        assert not door.fullmatch(path), path
    for path in ("/login", "/shared/x", "/health/ready", "/mcp", "/consent/callback/x", "/static/", "/"):
        assert not door.fullmatch(path), path
