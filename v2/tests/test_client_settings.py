"""A client's own value for a setting that otherwise applies to all clients (client_settings.py): each one reaches
that client and nobody else, a shorter retention period asks before it deletes and deletes only that client's
history, and nothing shows a client's people more than they saw without the person making the change agreeing."""

from __future__ import annotations

import ast
import json
import re
from datetime import UTC, datetime, timedelta
from html import unescape
from pathlib import Path

import pytest
import responses

from officesentry import (
    alerts,
    client_portal,
    client_settings,
    events,
    licences,
    retention,
    state_history,
    store,
    tenant_groups,
)
from officesentry.api import assistants
from officesentry.reports import branding
from tests import test_autotask as at
from tests import test_state_history as history
from tests.conftest import confirmed, login, make_user
from tests.test_alerts import HOOK, add_finding, add_run, configure, posted, public_dns  # noqa: F401
from tests.test_retention import FORM, finding, iso, issued, kinds_of, run_with
from tests.test_roles import role_user

PACKAGE = Path(retention.__file__).parent
NOW = datetime.now(UTC)


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


def own(db, tenant, **values):
    """Give a client its own retention periods."""
    for key, value in values.items():
        client_settings.save(db, tenant, f"retention.{key}", retention.stored_value(key, value), "admin")


def scanned(db, *tenants):
    """Each client's first scan, whose findings are always kept."""
    for t in tenants:
        finding(db, t, "first", iso(1000))


def page_of(tenant) -> str:
    return f"/tenants/{tenant}/overrides"


def text_of(resp) -> str:
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", resp.get_data(as_text=True))))


def audits(db, action) -> list:
    return db.execute("SELECT tenant_id, detail FROM audit_log WHERE action = ? ORDER BY id", (action,)).fetchall()


# -- One client's history --------------------------------------------------------------------------------


def _signin(n, when, who):
    return {
        "id": f"{who}-{n}",
        "createdDateTime": when.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "userPrincipalName": f"{who}@x.example",
        "appDisplayName": "Outlook",
        "status": {"errorCode": 0},
        "location": {"countryOrRegion": "GB"},
    }


AGES = (5, 100, 400)  # days


def fill(db, tenant, who) -> dict:
    """The same history for a client in every store there is, a row of each at each age."""
    scanned(db, tenant)
    base, key = events.root(db), events.tenant_key(db, tenant, create=True)
    when = [NOW - timedelta(days=d) for d in AGES]
    events.add_signins(base, key, [_signin(n, w, who) for n, w in enumerate(when)])
    events.rebuild_daily(base, key, [w.strftime("%Y-%m-%d") for w in when])
    events.add_audits(
        base,
        key,
        [
            {"id": f"{who}-a{n}", "activityDateTime": w.strftime("%Y-%m-%dT%H:%M:%SZ"), "category": "Policy"}
            for n, w in enumerate(when)
        ],
    )
    events.add_activity(
        base,
        key,
        [
            events.Activity(f"{who}-f{n}", int(w.timestamp()), "FileDeleted", who, "", "f", "", "", "")
            for n, w in enumerate(when)
        ],
        [],
        "batch",
    )
    db.executemany(
        "INSERT INTO seat_months (tenant_id, month, version, currency, figures, rules, items, recorded_by, recorded_at)"
        " VALUES (?, ?, 1, 'GBP', '{}', '{}', X'00', 'x', ?)",
        [(tenant, f"{w:%Y-%m}", f"{w:%Y-%m-%dT%H:%M:%SZ}") for w in when],
    )
    for days in reversed(AGES):
        history._collect(db, tenant, {"user": [("u", history.person(f"{who} {days}"))]}, days_ago=days)
    return {
        "signins": [run_with(db, tenant, "sign_ins", d, ("sign_in_account", "item")) for d in reversed(AGES)],
        "findings": [finding(db, tenant, f"k{d}", iso(900), resolved_at=iso(d)) for d in AGES],
        "issued": [issued(db, tenant, "review", d) for d in (800, 500, 1)],
    }


def held(db, tenant, rows) -> dict:
    """How much of ``fill`` a client still has."""
    start, end = NOW - timedelta(days=900), NOW + timedelta(days=1)
    days = (start.strftime("%Y-%m-%d"), end.strftime("%Y-%m-%d"))
    marks = lambda ids: ",".join(str(i) for i in ids)  # noqa: E731
    count = lambda sql: db.execute(sql).fetchone()[0]  # noqa: E731
    return {
        "history_signin_days": len(list(events.signins_between(db, tenant, start, end))),
        "history_daily_months": len(events.daily_between(db, tenant, *days)),
        "history_audit_years": len(list(events.audits_between(db, tenant, start, end))),
        "history_activity_months": len(list(events.activity_between(db, tenant, start, end))),
        "state_months": count(
            "SELECT COUNT(*) FROM state_runs r JOIN runs x ON x.id = r.run_id"
            f" WHERE x.tenant_id = {tenant} AND x.collector = 'users'"
        ),
        "seat_months": count(f"SELECT COUNT(*) FROM seat_months WHERE tenant_id = {tenant} AND items IS NOT NULL"),
        "signin_days": sum("sign_in_account" in kinds_of(db, r) for r in rows["signins"]),
        "findings_days": count(f"SELECT COUNT(*) FROM findings WHERE id IN ({marks(rows['findings'])})"),
        "issued_days": count(f"SELECT COUNT(*) FROM issued_reports WHERE id IN ({marks(rows['issued'])})"),
    }


SHORT = {
    "history_signin_days": 30,
    "history_daily_months": 1,
    "history_audit_years": 1,
    "history_activity_months": 6,
    "state_months": 6,
    "seat_months": 2,
    "signin_days": 60,
    "findings_days": 30,
    "issued_days": 365,
    "keep_daily": 3650,
}
LONG = {
    "history_signin_days": 3650,
    "history_daily_months": None,
    "history_audit_years": None,
    "history_activity_months": None,
    "state_months": None,
    "seat_months": None,
    "signin_days": None,
    "findings_days": None,
    "issued_days": None,
    "keep_daily": 3650,
}
LEFT = {
    "history_signin_days": 1,
    "history_daily_months": 1,
    "history_audit_years": 2,
    "history_activity_months": 2,
    "state_months": 2,
    "seat_months": 1,
    "signin_days": 1,
    "findings_days": 1,
    "issued_days": 1,
}


def set_default(db, cfg, values):
    retention.save(db, retention.Policy(**{**retention.asdict(retention.load(db, cfg)), **values}))


@pytest.mark.parametrize("short_is_own", [True, False], ids=["one client shorter", "one client longer"])
def test_each_clients_history_is_pruned_at_its_own_period_in_every_store(db, cfg, two_tenants, short_is_own):
    """The shorter client's old rows go from every store and the longer one's all stay, whichever of them is the
    default, though the two share monthly files. What the page counted is what goes."""
    alpha, bravo = two_tenants
    rows = {t: fill(db, t, who) for t, who in ((alpha, "ann"), (bravo, "bob"))}
    set_default(db, cfg, LONG if short_is_own else SHORT)
    short, long = (alpha, bravo) if short_is_own else (bravo, alpha)
    before = {t: held(db, t, rows[t]) for t in rows}
    assert before[alpha] == before[bravo] == dict.fromkeys(LEFT, 3)

    own(db, alpha, **(SHORT if short_is_own else LONG))
    plan = retention.plan(db, cfg)
    counts = {t: retention.dry_run(db, plan, cfg.timezone, tenant_id=t) for t in rows}
    together = retention.dry_run(db, plan, cfg.timezone)
    retention.apply(db, cfg)

    assert held(db, long, rows[long]) == before[long]
    assert held(db, short, rows[short]) == LEFT
    for key, left in LEFT.items():
        assert counts[short][key] == 3 - left == together[key], key
        assert counts[long][key] == 0, key


def test_a_months_shared_file_forgets_the_names_of_the_client_that_is_done_with_it(db, cfg, two_tenants):
    alpha, bravo = two_tenants
    for t, who in ((alpha, "ann"), (bravo, "bob")):
        fill(db, t, who)
    own(db, alpha, history_signin_days=30)
    set_default(db, cfg, {"history_signin_days": 3650})
    retention.apply(db, cfg)
    month = (NOW - timedelta(days=400)).strftime("%Y-%m")
    raw = b"".join(p.read_bytes() for p in (events.root(db) / "signins").glob(f"{month}.db*"))
    assert b"bob@x.example" in raw and b"ann@x.example" not in raw


def test_the_latest_state_always_stays(db, cfg, two_tenants):
    alpha, _ = two_tenants
    history._collect(db, alpha, {"user": [("u", history.person("Ann"))]}, days_ago=700)
    own(db, alpha, state_months=1, keep_daily=1, keep_monthly=0)
    retention.apply(db, cfg)
    (run,) = db.execute("SELECT id FROM runs WHERE tenant_id = ?", (alpha,)).fetchall()
    assert state_history.run_objects(db, run["id"], "user") and kinds_of(db, run["id"]) == {"user"}


def test_a_period_that_cant_be_read_deletes_nothing(db, cfg, two_tenants):
    """Damaged by hand, say: following a shorter default would delete what was promised to the client."""
    alpha, bravo = two_tenants
    rows = {t: fill(db, t, who) for t, who in ((alpha, "ann"), (bravo, "bob"))}
    set_default(db, cfg, SHORT)
    for key in client_settings.RETENTION_KEYS:
        client_settings.save(db, alpha, key, "soon", "admin")
    retention.apply(db, cfg)
    assert held(db, alpha, rows[alpha]) == dict.fromkeys(LEFT, 3)
    assert held(db, bravo, rows[bravo]) == LEFT


def test_a_default_that_cant_be_read_deletes_nothing(db, cfg, two_tenants, caplog):
    alpha, bravo = two_tenants
    rows = {t: fill(db, t, who) for t, who in ((alpha, "ann"), (bravo, "bob"))}
    set_default(db, cfg, SHORT)
    own(db, alpha, **SHORT)
    db.execute("UPDATE settings SET value = 'soon' WHERE key LIKE 'retention.%'")
    retention.apply(db, cfg)
    assert held(db, alpha, rows[alpha]) == LEFT  # its own periods still hold
    assert held(db, bravo, rows[bravo]) == dict.fromkeys(LEFT, 3)
    assert "The retention setting for findings_days can't be read" in caplog.text


def test_a_setting_left_alone_follows_a_later_default(db, cfg, two_tenants):
    alpha, bravo = two_tenants
    own(db, alpha, findings_days=90)
    set_default(db, cfg, {"history_signin_days": 45, "findings_days": 400})
    mine, theirs = retention.load(db, cfg, alpha), retention.load(db, cfg, bravo)
    assert (mine.findings_days, mine.history_signin_days) == (90, 45)
    assert theirs == retention.load(db, cfg)


# -- Asking before history is deleted -------------------------------------------------------------------


def test_a_shorter_period_asks_first_and_says_what_goes(admin, db, cfg, two_tenants):
    alpha, bravo = two_tenants
    scanned(db, *two_tenants)
    for t in two_tenants:
        for n in range(3):
            finding(db, t, f"k{n}", iso(900), resolved_at=iso(200))
    form = {"key": "retention.findings_days", "action": "save", "findings_days": "90"}
    asked = admin.post(page_of(alpha), data=form)
    words = text_of(asked)
    assert "Delete older history for Alpha Ltd?" in words and "No other client is affected" in words
    assert "About 3 resolved findings" in words and "Forever" in words and "90 days" in words
    assert retention.load(db, cfg, alpha).findings_days is None and not audits(db, "client_setting_changed")

    assert confirmed(admin, asked, page_of(alpha), form).status_code == 302
    assert retention.load(db, cfg, alpha).findings_days == 90
    assert retention.load(db, cfg, bravo).findings_days is None
    ((tenant, detail),) = audits(db, "client_setting_changed")
    assert tenant == alpha and detail == "Resolved findings: forever → 90 days"
    retention.apply(db, cfg)
    left = dict(db.execute("SELECT tenant_id, COUNT(*) FROM findings GROUP BY tenant_id").fetchall())
    assert left == {alpha: 1, bravo: 4}


def test_a_period_that_deletes_nothing_saves_at_once(admin, db, cfg, two_tenants):
    alpha, _ = two_tenants
    form = {"key": "retention.findings_days", "action": "save", "findings_days": "90"}
    assert admin.post(page_of(alpha), data=form).status_code == 302
    assert retention.load(db, cfg, alpha).findings_days == 90
    finding(db, alpha, "k", iso(900), resolved_at=iso(60))
    longer = {"key": "retention.findings_days", "action": "save", "findings_days_forever": "1"}
    assert admin.post(page_of(alpha), data=longer).status_code == 302
    assert retention.load(db, cfg, alpha).findings_days is None


def test_going_back_to_a_shorter_default_asks_too(admin, db, cfg, two_tenants):
    alpha, _ = two_tenants
    scanned(db, alpha)
    finding(db, alpha, "k", iso(900), resolved_at=iso(200))
    set_default(db, cfg, {"findings_days": 90})
    own(db, alpha, findings_days=None)
    form = {"key": "retention.findings_days", "action": "clear"}
    asked = admin.post(page_of(alpha), data=form)
    assert "About 1 resolved finding" in text_of(asked)
    assert client_settings.own(db, alpha, client_settings.KEYS)
    assert confirmed(admin, asked, page_of(alpha), form).status_code == 302
    assert not client_settings.own(db, alpha, client_settings.KEYS)
    assert [tuple(r) for r in audits(db, "client_setting_cleared")] == [
        (alpha, "Resolved findings: back to the default")
    ]


def test_agreeing_covers_only_the_change_that_was_shown(admin, db, cfg, two_tenants):
    alpha, bravo = two_tenants
    scanned(db, *two_tenants)
    for t in two_tenants:
        finding(db, t, "k", iso(900), resolved_at=iso(200))
        finding(db, t, "k2", iso(900), resolved_at=iso(50))
    form = {"key": "retention.findings_days", "action": "save", "findings_days": "90"}
    asked = admin.post(page_of(alpha), data=form)
    token = re.search(r'name="confirm" value="(\w+)"', asked.get_data(as_text=True))[1]
    # A shorter period than the page showed, and a made-up token: asked again.
    for changed in ({"findings_days": "30", "confirm": token}, {"confirm": "yes"}):
        assert "Nothing has been saved yet" in text_of(admin.post(page_of(alpha), data=form | changed))
    # So is the same change once what it replaces has moved.
    set_default(db, cfg, {"findings_days": 300})
    assert "Nothing has been saved yet" in text_of(admin.post(page_of(alpha), data=form | {"confirm": token}))
    assert not client_settings.own(db, alpha, client_settings.KEYS)


def test_shortening_the_default_asks_and_leaves_out_clients_with_their_own(admin, db, cfg, two_tenants):
    alpha, bravo = two_tenants
    scanned(db, *two_tenants)
    for t in two_tenants:
        finding(db, t, "k", iso(900), resolved_at=iso(300))
    own(db, alpha, findings_days=None)
    form = FORM | {"keep_daily": "30", "keep_monthly": "12"}
    asked = admin.post("/admin/retention", data=form)
    words = text_of(asked)
    assert "Delete older history for all clients?" in words and "About 1 resolved finding" in words
    assert retention.load(db, cfg).findings_days is None
    assert confirmed(admin, asked, "/admin/retention", form).status_code == 302
    assert retention.load(db, cfg).findings_days == 180
    retention.apply(db, cfg)
    assert [r[0] for r in db.execute("SELECT tenant_id FROM findings WHERE rule_key = 'k'")] == [alpha]


@pytest.mark.parametrize("value", ["29", "3651", "", "soon", "-1", "1.5"])
def test_a_period_out_of_range_is_refused(admin, db, two_tenants, value):
    alpha, _ = two_tenants
    form = {"key": "retention.findings_days", "action": "save", "findings_days": value}
    page = admin.post(page_of(alpha), data=form, follow_redirects=True)
    assert "Resolved findings must be between" in text_of(page) or "Enter a whole number" in text_of(page)
    assert not client_settings.own(db, alpha, client_settings.KEYS)


# -- Alerts, tickets, contact and margin ----------------------------------------------------------------


@responses.activate
def test_a_client_alerts_at_its_own_severity(db, vault, cfg, two_tenants):
    alpha, bravo = two_tenants
    configure(db, vault, fmt="generic", severity="high")
    client_settings.save(db, alpha, "alerts.min_severity", "low", "admin")
    responses.post(HOOK, status=202)
    alerting = alerts.Alerting(cfg.base_url, vault)
    for tenant, sent in ((alpha, True), (bravo, None)):
        ids = [add_finding(db, tenant, severity="low", object_id="x")]
        assert alerts.after_sync(db, alerting, store.get_tenant(db, tenant), {"opened": ids}) is sent
    assert len(responses.calls) == 1 and posted(responses)["title"].startswith("Alpha Ltd")


def test_a_client_can_turn_every_change_alert_off(db, two_tenants):
    alpha, bravo = two_tenants
    client_settings.save(db, alpha, "alerts.activity", "", "admin")
    assert alerts.activity_kinds(alerts.settings(db, alpha)) == set()
    assert alerts.activity_kinds(alerts.settings(db, bravo)) == set(alerts.ACTIVITY_ALERTS)


@responses.activate
def test_a_client_gets_tickets_at_its_own_severity(db, vault, cfg, two_tenants):
    alpha, bravo = two_tenants
    at.connect(db, vault, **{"autotask.min_severity": "critical", "autotask.unmapped": "own"})
    client_settings.save(db, alpha, "autotask.min_severity", "medium", "admin")
    at.accepts_tickets()
    alerting = alerts.Alerting(cfg.base_url, vault)
    for tenant in two_tenants:
        ids = [add_finding(db, tenant, severity="medium", object_id="x")]
        alerts.after_sync(db, alerting, store.get_tenant(db, tenant), {"opened": ids})
    assert [t["tenant_id"] for t in at.tickets(db)] == [alpha]


def test_a_clients_people_see_its_own_contact_whole(client, db, two_tenants):
    alpha, bravo = two_tenants
    for key, value in (("name", "Service desk"), ("email", "help@msp.example"), ("phone", "01234 567890")):
        db.execute("INSERT INTO settings (key, value) VALUES (?, ?)", (f"brand_support_{key}", value))
    make_user(db, "admin")
    login(client, "admin")
    form = {"key": "support_contact", "action": "save", "support_name": "Jo Field", "support_email": "", "value": "x"}
    assert client.post(page_of(alpha), data=form).status_code == 302
    ((tenant, detail),) = audits(db, "client_setting_changed")
    assert tenant == alpha and detail == "Who its people contact: name"  # never whose details they are
    client.post("/logout")
    for name, tenant in (("ann", alpha), ("bob", bravo)):
        make_user(db, name, role="client", tenants=[tenant])
        login(client, name)
        home = text_of(client.get("/", follow_redirects=True))
        # The default's phone never sits beside this client's own contact.
        assert ("Jo Field" in home) is (tenant == alpha) and ("01234 567890" in home) is (tenant == bravo)
        client.post("/logout")


@pytest.mark.parametrize("bad", [{"support_email": "not an address"}, {}, {"support_name": "  "}])
def test_a_contact_needs_something_in_it(admin, db, two_tenants, bad):
    alpha, _ = two_tenants
    admin.post(page_of(alpha), data={"key": "support_contact", "action": "save"} | bad)
    assert branding.own_support(db, alpha) is None


def test_the_margin_is_the_one_licence_prices_uses(admin, db, two_tenants):
    alpha, _ = two_tenants
    form = {"key": "price_margin", "action": "save", "value": "12.5"}
    assert admin.post(page_of(alpha), data=form).status_code == 302
    assert licences.own_margin(store.get_tenant(db, alpha)) == 12.5
    assert admin.post(page_of(alpha), data={"key": "price_margin", "action": "clear"}).status_code == 302
    assert licences.own_margin(store.get_tenant(db, alpha)) is None
    assert [r["detail"] for r in audits(db, "price_margin_changed")] == ["12.5%", "follows yours"]


# -- The pages ------------------------------------------------------------------------------------------


def test_the_client_page_says_what_is_the_default_and_what_is_not(admin, db, cfg, two_tenants):
    alpha, bravo = two_tenants
    assert "Alpha Ltd follows the settings for all clients" in text_of(admin.get(page_of(alpha)))
    own(db, alpha, findings_days=90)
    words = text_of(admin.get(page_of(alpha)))
    assert "1 setting is set for Alpha Ltd only" in words
    assert re.search(r"Resolved findings 90 days This client only admin, .* Forever Change for this client", words)
    assert "Use the default" in words and "Run logs" not in words and "Activity log" not in words
    assert "Use the default" not in text_of(admin.get(page_of(bravo)))


def test_settings_for_something_switched_off_are_left_out_unless_set(admin, db, two_tenants):
    alpha, bravo = two_tenants
    client_settings.save(db, alpha, "autotask.min_severity", "low", "admin")
    assert "make a ticket" in text_of(admin.get(page_of(alpha)))
    words = text_of(admin.get(page_of(bravo)))
    assert "make a ticket" not in words and "Files and mailbox" not in words


def test_each_all_clients_page_names_the_clients_that_differ(admin, db, two_tenants):
    alpha, _ = two_tenants
    own(db, alpha, findings_days=90)
    for key, value in (
        ("alerts.min_severity", "critical"),
        ("autotask.min_severity", "low"),
        ("support_contact", json.dumps({"name": "Jo Field"})),
    ):
        client_settings.save(db, alpha, key, value, "admin")
    client_portal.save(db, client_portal.NOTHING, "admin", tenant_id=alpha)
    for path, value in (
        ("/admin/retention", "Resolved findings: 90 days"),
        ("/admin/alerts", "New findings that alert: Critical only"),
        ("/admin/autotask", "New findings that make a ticket: Low or worse"),
        ("/admin/branding", "Who its people contact: Jo Field"),
        ("/admin/client-portal", "Sees: The home page only"),
    ):
        words = text_of(admin.get(path))
        assert "Clients with their own" in words and f"Alpha Ltd {value}" in words, path
        assert "Bravo Inc " + value.split(":")[0] not in words, path


def test_who_may_open_and_change_overrides(client, db, two_tenants):
    alpha, _ = two_tenants
    form = {"key": "alerts.min_severity", "action": "save", "value": "low"}
    role_user(db, "reader", "client_viewer", [alpha])
    make_user(db, "analyst", role="analyst", all_tenants=True)
    for name in ("reader", "analyst"):
        login(client, name)
        assert client.get(page_of(alpha)).status_code == 403
        assert client.post(page_of(alpha), data=form).status_code == 403
        client.post("/logout")
    assert not client_settings.own(db, alpha, client_settings.KEYS)


@pytest.mark.parametrize(
    "form",
    [
        {"key": "retention.audit_days", "action": "save", "audit_days": "400"},
        {"key": "retention.run_log_days", "action": "save", "run_log_days": "30"},
        {"key": "alerts.url_enc", "action": "save", "value": "https://evil.example"},
        {"key": "", "action": "save"},
        {"key": "alerts.min_severity", "action": "save", "value": "info"},
        {"key": "alerts.min_severity", "action": "drop"},
    ],
)
def test_only_the_listed_settings_can_be_set_for_one_client(admin, db, two_tenants, form):
    assert admin.post(page_of(two_tenants[0]), data=form).status_code == 400
    assert db.execute("SELECT COUNT(*) FROM client_settings").fetchone()[0] == 0


def test_deleting_a_client_forgets_its_values(db, two_tenants):
    alpha, _ = two_tenants
    own(db, alpha, findings_days=90)
    db.execute("DELETE FROM tenants WHERE id = ?", (alpha,))
    assert db.execute("SELECT COUNT(*) FROM client_settings").fetchone()[0] == 0


# -- What a client's people see -------------------------------------------------------------------------

LITTLE = client_portal.Choice(frozenset({"review"}), frozenset(), frozenset())


def portal_form(pages=(), reports=None):
    return {
        "action": "save",
        "pages": list(pages),
        "reports_mode": "pick",
        "reports": list(reports or ()),
        "schemes_mode": "pick",
    }


def test_showing_a_clients_people_more_asks_first(admin, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    client_portal.save(db, LITTLE, "admin")
    url = f"/tenants/{alpha}/client-portal"
    form = portal_form(["review", "findings"], ["mfa"])
    asked = admin.post(url, data=form)
    words = text_of(asked)
    assert "Show Alpha Ltd more?" in words and "Alpha Ltd 1 client account" in words and "Bravo Inc 1" not in words
    assert client_portal.stored(db, alpha) is None and not audits(db, "client_portal_changed")
    # Agreeing to that doesn't cover showing more still.
    token = re.search(r'name="confirm" value="(\w+)"', asked.get_data(as_text=True))[1]
    more = portal_form(["review", "findings", "grade"], ["mfa"]) | {"confirm": token}
    assert "Nothing has been saved yet" in text_of(admin.post(url, data=more))
    assert client_portal.stored(db, alpha) is None

    assert confirmed(admin, asked, url, {k: v for k, v in form.items() if v}).status_code == 302
    assert client_portal.stored(db, alpha).pages == {"review", "findings"}
    ((tenant, detail),) = audits(db, "client_portal_changed")
    assert tenant == alpha and detail.startswith("client save: shows ") and "no longer" not in detail


def test_showing_less_says_what_goes_and_a_client_with_no_accounts_doesnt_ask(admin, db, two_tenants):
    alpha, bravo = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    url, less = f"/tenants/{alpha}/client-portal", portal_form(["review"], ["mfa"])
    asked = admin.post(url, data=less)
    words = text_of(asked)
    assert "Nobody would see more than they do now" in words and "No longer shown" in words and "Findings" in words
    assert confirmed(admin, asked, url, less).status_code == 302
    everything = portal_form(client_portal.PAGE_KEYS)
    assert admin.post(f"/tenants/{bravo}/client-portal", data=everything).status_code == 302
    assert audits(db, "client_portal_changed")[0]["detail"].startswith("client save: no longer shows ")


def test_every_other_way_of_showing_more_asks_too(admin, db, two_tenants):
    """The default, a group's choice, dropping a choice, joining or leaving a group and deleting one."""
    alpha, bravo = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    values = {"name": "Small", "category": "", "description": ""}
    group = tenant_groups.create(db, values, "admin")
    tenant_groups.set_members(db, group, [alpha])
    client_portal.save(db, LITTLE, "admin")
    client_portal.save(db, client_portal.NOTHING, "admin", group_id=group)

    def seen():
        return client_portal.for_tenant(db, alpha).choice

    def asks(url, data):
        asked = admin.post(url, data=data)
        assert "Nothing has been saved yet" in text_of(asked), url
        assert seen() == client_portal.NOTHING
        return asked

    asks(f"/admin/client-portal?group={group}", portal_form(["grade"]))
    asks(f"/admin/client-portal?group={group}", {"action": "inherit"})
    asks(f"/admin/groups/{group}", values)  # nobody ticked: Alpha leaves it
    asks(f"/tenants/{alpha}/groups", {})
    asked = asks(f"/admin/groups/{group}/delete", {})
    assert tenant_groups.get(db, group) and tenant_groups.members(db, group) == {alpha}
    assert not audits(db, "tenant_group_deleted") and not audits(db, "tenant_groups_changed")

    assert confirmed(admin, asked, f"/admin/groups/{group}/delete", {}).status_code == 302
    assert tenant_groups.get(db, group) is None and seen() == LITTLE
    asked = admin.post("/admin/client-portal", data=portal_form(["review", "grade"]))
    assert "Change what every client can see?" in text_of(asked) and seen() == LITTLE


def test_a_portal_choice_that_cant_be_read_shows_the_home_page_only(admin, db, two_tenants):
    alpha, bravo = two_tenants
    client_portal.save(db, client_portal.EVERYTHING, "admin")
    client_portal.save(db, LITTLE, "admin", tenant_id=alpha)
    db.execute("UPDATE client_portal SET shows = '{\"pages\": [' WHERE tenant_id = ?", (alpha,))
    assert client_portal.for_tenant(db, alpha).choice == client_portal.NOTHING
    assert client_portal.for_tenant(db, bravo).choice == client_portal.EVERYTHING
    assert "The choice saved here can't be read" in text_of(admin.get(f"/tenants/{alpha}/client-portal"))


def test_changing_several_clients_or_dropping_a_choice_asks_once_even_when_nobody_sees_more(admin, db, two_tenants):
    alpha, _ = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    url = "/admin/client-portal"
    form = portal_form(["review"])
    asked = admin.post(url, data=form)
    words = text_of(asked)
    assert "Change what every client can see?" in words and "Nobody would see more than they do now." in words
    assert client_portal.stored(db) is None and not audits(db, "client_portal_changed")
    assert confirmed(admin, asked, url, {k: v for k, v in form.items() if v}).status_code == 302
    assert client_portal.stored(db).pages == {"review"}
    page = admin.get(url).get_data(as_text=True)
    assert (
        "Save for every client" in page and "data-confirm" not in page.split('<form method="post" action="/admin/')[1]
    )

    own = f"/tenants/{alpha}/client-portal"
    client_portal.save(db, client_portal.Choice(frozenset({"review", "grade"})), "admin", tenant_id=alpha)
    asked = admin.post(own, data={"action": "inherit"})
    assert "Drop the settings saved for Alpha Ltd?" in text_of(asked) and client_portal.stored(db, alpha)
    assert confirmed(admin, asked, own, {"action": "inherit"}).status_code == 302
    assert client_portal.stored(db, alpha) is None


def test_the_comparison_page_counts_as_new_only_once_its_ticked(admin, db, two_tenants):
    """A choice made before *How they compare* existed never lists it, so saving it again changes nothing."""
    alpha, _ = two_tenants
    make_user(db, "ann", role="client", tenants=[alpha])
    before = sorted(client_portal.EVERYTHING.pages)
    assert "compare" in client_portal.PAGE_KEYS and "compare" not in before
    shows = json.dumps({"pages": before, "reports": "all", "schemes": "all"})
    db.execute(
        "INSERT INTO client_portal (tenant_id, shows, updated_at, updated_by) VALUES (?, ?, ?, 'admin')",
        (alpha, shows, "2026-12-01T00:00:00Z"),
    )
    assert not client_portal.for_tenant(db, alpha).shows_page("compare")
    url = f"/tenants/{alpha}/client-portal"
    form = {"action": "save", "pages": before, "reports_mode": "all", "schemes_mode": "all"}
    assert admin.post(url, data=form).status_code == 302
    assert audits(db, "client_portal_changed")[-1]["detail"].endswith("the same pages and reports")

    asked = admin.post(url, data=form | {"pages": [*before, "compare"]})
    assert "Alpha Ltd 1 client account How they compare" in text_of(asked)
    assert not client_portal.for_tenant(db, alpha).shows_page("compare")


def test_the_client_page_says_whether_assistants_may_read_it(admin, db, two_tenants):
    alpha, bravo = two_tenants
    url = f"/tenants/{alpha}/overrides"
    assert "AI assistants" not in text_of(admin.get(url)).split("Defaults and overrides", 1)[1]
    assistants.save(db, assistants.ALLOWED, {bravo}, {alpha, bravo}, "admin")
    words = text_of(admin.get(url))
    off = "Assistants are off for every client at the moment."
    assert f"Read by AI assistants {off} Left out Set for each client New clients: allowed Open Manage" in words


# -- One way to work a client's value out ---------------------------------------------------------------

# Where the settings for all clients are the right ones: the pages that edit them, alerts that aren't about one
# client, and checks that something is set up at all.
FOR_ALL_CLIENTS = {
    ("alerts.py", "_their_own"),  # whether the alert that tells of every client at once is on
    ("alerts.py", "destinations"),
    ("alerts.py", "send"),
    ("auditlog/day.py", "_due"),  # reads every client's own beside it, in one go
    ("autotask.py", "check"),
    ("carry_over.py", "kept_for"),  # a database from before clients had their own
    ("cert_lifecycle.py", "warn"),
    ("client_tools.py", "_desk"),  # whether the desk is on, for every client at once
    ("connectwise.py", "check"),
    ("desks.py", "connected"),
    ("halopsa.py", "check"),
    ("key_checklist.py", "_the_rest"),  # whether there is a webhook or an Autotask API user to replace
    ("phone_numbers.py", "in_full"),  # reads every client's own beside it
    ("portal_alerts.py", "look"),  # alerts about Office Sentry itself
    ("portal_alerts.py", "warn_first"),
    ("recovery.py", "also_replace"),
    ("system_alerts.py", "_send"),
    ("system_alerts.py", "channels"),  # who hears about Office Sentry itself
    ("system_alerts.py", "tell_once"),
    ("ticketing.py", "_ready"),
    ("ticketing.py", "for_log"),  # only where it's connected to
    ("ticketing.py", "test_ticket"),
    ("ticketing.py", "retry_due"),  # tickets already decided on: only the connection is read
    ("ticketing.py", "retry_one"),
    ("web/alerts.py", "*"),
    ("web/client_overrides.py", "*"),  # shows both
    ("web/data_retention.py", "*"),
    ("web/reports.py", "prices"),  # the all-clients page
    ("web/settings_now.py", "*"),  # how the page for all clients is set
    ("web/settings_pages.py", "_connected"),  # whether the install has the desk at all
    ("web/settings_pages.py", "_parts"),
    ("web/ticketing.py", "*"),
}


def _default_loads() -> set[tuple[str, str]]:
    """Every call of ``alerts.settings``, a ticketing desk's ``settings`` and the like that names no client."""
    needs = {("alerts", "settings"): 2, ("retention", "load"): 3}
    needs |= {("laptops", "price"): 2, ("laptops", "replace_years"): 2, ("phone_numbers", "show_full"): 2}
    needs |= {(desk, "settings"): 2 for desk in ("autotask", "desk", "d", "self", "DESK")}
    found = set()
    for path in PACKAGE.rglob("*.py"):
        name = path.relative_to(PACKAGE).as_posix()
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for function in ast.walk(tree):
            if not isinstance(function, ast.FunctionDef):
                continue
            for call in ast.walk(function):
                if not isinstance(call, ast.Call):
                    continue
                f = call.func
                if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name):
                    what = (f.value.id, f.attr)
                elif isinstance(f, ast.Name) and "/" not in name:
                    what = (path.stem, f.id)  # a module calling its own
                else:
                    continue
                if what in needs and len(call.args) + len(call.keywords) < needs[what]:
                    found.add((name, function.name))
    return found


def test_code_with_a_client_in_hand_names_it():
    """A new caller that loads a default for one client would quietly ignore its own value. Name the client, or
    add the function to FOR_ALL_CLIENTS when no client is involved."""
    found = _default_loads()
    assert found, "the scan found nothing: did the functions move?"
    stray = {(f, n) for f, n in found if (f, n) not in FOR_ALL_CLIENTS and (f, "*") not in FOR_ALL_CLIENTS}
    assert not stray
    assert not {x for x in FOR_ALL_CLIENTS if x[1] != "*"} - found, "no longer there: take it off the list"


def test_only_the_sign_in_page_shows_the_contact_for_all_clients():
    """Everywhere a client is known, templates use the contact loaded for it."""
    using = {
        p.name
        for p in (PACKAGE / "web" / "templates").rglob("*.html")
        if re.search(r"\bbrand\.(has_)?support", p.read_text(encoding="utf-8"))
    }
    assert using == {"login.html"}


# -- What 2.32 added -------------------------------------------------------------------------------------


def give(admin, tenant, key, **form):
    resp = admin.post(page_of(tenant), data={"key": key, "action": "save"} | form)
    assert resp.status_code == 302, text_of(resp)


def test_every_setting_a_client_may_have_is_on_a_page(app):
    """A key somebody can only set by hand in the database is no use to anyone."""
    from officesentry.web import client_overrides as page

    grouped = {k for group in page.GROUPS.values() for k in group.keys}
    elsewhere = {
        *client_settings.SEAT_KEYS,
        client_settings.STANDARD_KEY,
        client_settings.STATIONERY_KEY,
    }  # each on a page of the client's own
    assert client_settings.KEYS == (page.SAVED_HERE - {page.MARGIN, *page.GROUPS}) | grouped | elsewhere
    from officesentry.desks import DESKS

    for desk in DESKS:
        choices = set(desk.client_choices)
        assert choices <= set(desk.client_keys), "add the field to client_settings.TICKET_KEYS"
        assert set(desk.client_keys) <= set(desk.defaults)


def test_each_new_choice_saves_reaches_only_its_client_and_goes_back(admin, db, two_tenants):
    from officesentry import laptops, phone_numbers

    alpha, bravo = two_tenants
    cases = (
        ("alerts.on_failures", "0", lambda t: alerts.settings(db, t)["alerts.on_failures"], "0", "1"),
        ("alerts.on_recovery", "1", lambda t: alerts.settings(db, t)["alerts.on_recovery"], "1", "0"),
        ("alerts.on_reports", "1", lambda t: alerts.settings(db, t)["alerts.on_reports"], "1", "0"),
        ("alerts.email", "1", lambda t: alerts.settings(db, t)["alerts.email"], "1", "0"),
        ("laptops.price", "899", lambda t: laptops.price(db, t), 899.0, None),
        ("laptops.replace_years", "3", lambda t: laptops.replace_years(db, t), 3, laptops.DEFAULT_YEARS),
        ("phone_numbers.full", "1", lambda t: phone_numbers.show_full(db, t), True, False),
    )
    for key, value, read, own, default in cases:
        assert own != default, key
        give(admin, alpha, key, value=value)
        assert (read(alpha), read(bravo)) == (own, default), key
        assert "This client only" in text_of(admin.get(page_of(alpha))), key
        admin.post(page_of(alpha), data={"key": key, "action": "clear"})
        assert read(alpha) == default, key
    assert phone_numbers.in_full(db, two_tenants) == set()


@pytest.mark.parametrize(
    "key, value",
    [
        ("alerts.email", "yes"),
        ("laptops.replace_years", "99"),
        ("phone_numbers.full", ""),
        ("autotask.queue", "8"),
        ("standard.in_review", "on"),
        ("seats.people", "1"),
    ],
)
def test_a_choice_that_isnt_offered_is_refused(admin, db, two_tenants, key, value):
    alpha, _ = two_tenants
    assert admin.post(page_of(alpha), data={"key": key, "action": "save", "value": value}).status_code == 400
    assert not client_settings.own(db, alpha, client_settings.KEYS)


@responses.activate
def test_a_client_with_failures_off_is_never_told_of(db, vault, cfg, two_tenants):
    configure(db, vault, fmt="generic")
    responses.post(HOOK, status=202)
    client_settings.save(db, two_tenants[0], "alerts.on_failures", "0", "admin")
    alerting = alerts.Alerting(cfg.base_url, vault)
    for tenant in two_tenants:
        add_run(db, tenant, "failed", error="Timed out")
        run = db.execute("SELECT * FROM runs WHERE tenant_id = ? ORDER BY id DESC", (tenant,)).fetchone()
        alerts._tell_of_run(db, alerting, run, True, False)
    assert [posted(responses)["title"].split(":")[0]] == ["Bravo Inc"] and len(responses.calls) == 1


@responses.activate
def test_a_clients_tickets_have_its_own_fields_and_the_rest_from_the_default(admin, db, vault, cfg, two_tenants):
    alpha, bravo = two_tenants
    at.connect(db, vault, **{"autotask.min_severity": "low", "autotask.unmapped": "own"})
    s = at.autotask.settings(db)
    found = at.autotask.DESK.choices(s)
    queue = next(str(v) for v, _, _ in found["queueID"] if str(v) != s["autotask.queue"])
    priority = next(str(v) for v, _, _ in found["priority"] if str(v) != s["autotask.priority_high"])
    give(admin, alpha, "autotask.fields", **{"autotask.queue": queue})
    give(admin, alpha, "autotask.priorities", **{"autotask.priority_high": priority})
    give(admin, alpha, "autotask.due_hours", value="4")
    give(admin, alpha, "autotask.text", value="link")
    own = client_settings.own(db, alpha, client_settings.TICKET_KEYS)
    assert own == {  # the fields left on "Same as all clients" still follow it
        "autotask.queue": queue,
        "autotask.priority_high": priority,
        "autotask.due_hours": "4",
        "autotask.text": "link",
    }
    at.accepts_tickets()
    for tenant in two_tenants:
        ids = [add_finding(db, tenant, severity="high", object_id="x")]
        alerting = alerts.Alerting(cfg.base_url, vault)
        alerts.after_sync(db, alerting, store.get_tenant(db, tenant), {"opened": ids})
    sent = {t["tenant_id"]: json.loads(t["payload"]) for t in at.tickets(db)}
    assert sent[alpha]["queueID"] == int(queue) and sent[bravo].get("queueID") != int(queue)
    assert sent[alpha]["priority"] == int(priority) != sent[bravo]["priority"]
    assert "dueDateTime" in sent[alpha] and "dueDateTime" not in sent[bravo]
    assert "The details are there" in sent[alpha]["description"] not in sent[bravo]["description"]

    # Every ticket for it would be refused once Autotask drops that queue, so it follows the default again.
    found["queueID"] = [c for c in found["queueID"] if str(c[0]) != queue]
    at.autotask.save_settings(db, {"autotask.choices": json.dumps(found)})
    assert at.autotask.settings(db, alpha)["autotask.queue"] == s["autotask.queue"]
    # Another account's IDs are something else's.
    at.autotask.DESK.forget_account(db)
    assert set(client_settings.own(db, alpha, client_settings.TICKET_KEYS)) == {"autotask.due_hours", "autotask.text"}


def test_a_client_without_tickets_still_leaves_office_sentrys_own(db, vault, two_tenants):
    alpha, _ = two_tenants
    at.connect(db, vault)
    client_settings.save(db, alpha, "autotask.events", "", "admin")
    s = at.autotask.settings(db, alpha)
    assert at.autotask.DESK.chosen_events(s) == {"system"}


def test_the_box_on_a_settings_page_opens_that_setting_for_the_client(admin, db, two_tenants):
    alpha, _ = two_tenants
    page = admin.get("/admin/alerts").get_data(as_text=True)
    assert 'action="/admin/one-client"' in page and "Alpha Ltd" in page
    go = lambda what, t=alpha: admin.get(f"/admin/one-client?tenant={t}&what={what}")  # noqa: E731
    assert go("alerts.min_severity").location.endswith(f"/tenants/{alpha}/overrides#alerts-min-severity")
    assert go("answers").location.endswith(f"/tenants/{alpha}/answers")
    assert go("client_portal").location.endswith(f"/tenants/{alpha}/client-portal")
    assert go("//evil.example").status_code == 400 and go("answers", 9999).status_code == 404


def test_the_box_opens_no_client_somebody_doesnt_see(client, db, two_tenants):
    alpha, bravo = two_tenants
    role_user(db, "tess", "first_line", tenants=[alpha])
    login(client, "tess")
    assert client.get(f"/admin/one-client?tenant={bravo}&what=answers").status_code in (403, 404)
