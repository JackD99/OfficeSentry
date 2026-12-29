"""A client group's own value for a setting that otherwise applies to all clients: it reaches the group's clients and
nobody else, a client's own value comes first, then the group higher up in the order somebody chose. Whatever changes a
client's settings through a group (its settings, its members, the order, deleting it) asks first when that isn't what
the form says, and before any history goes."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest

from officesentry import (
    alerts,
    carry_over,
    client_settings,
    daytime,
    domain_lookups,
    laptops,
    licences,
    phone_numbers,
    retention,
    seats,
    share_links,
    store,
    tenant_groups,
)
from officesentry.client_settings import InGroup, Inherits
from officesentry.documentation import settings as documentation
from officesentry.reports import branding, precomputed
from tests import test_autotask as at
from tests.conftest import confirmed, login, make_user
from tests.test_client_settings import audits, text_of
from tests.test_restoring import install  # noqa: F401 (a fixture)
from tests.test_retention import finding, iso, run_with
from tests.test_roles import role_user

SEVERITY = "alerts.min_severity"


@pytest.fixture
def admin(client, db):
    make_user(db, "admin")
    login(client, "admin")
    return client


@pytest.fixture
def grouped(db, two_tenants):
    """Alpha is in Gold and North, Bravo in Gold only. Neither group sets anything yet."""
    alpha, bravo = two_tenants
    gold, north = (group(db, "Gold", alpha, bravo), group(db, "North", alpha))
    return alpha, bravo, gold, north


def group(db, name, *tenants) -> int:
    group_id = tenant_groups.create(db, {"name": name, "category": "", "description": ""}, "admin")
    tenant_groups.set_members(db, group_id, tenants)
    return group_id


def say(db, group_id, key, value):
    client_settings.save(db, InGroup(group_id), key, value, "admin")


def page_of(group_id) -> str:
    return f"/admin/groups/{group_id}/settings"


def give(admin, group_id, key, **form):
    resp = admin.post(page_of(group_id), data={"key": key, "action": "save"} | form)
    assert resp.status_code == 302, text_of(resp)


# -- Which value is in force -----------------------------------------------------------------------------


def _reads(db, cfg):
    """Every setting a group may have that isn't one of a PSA's: (key, what to store, how its module reads it)."""
    contact = json.dumps({"name": "Jo Field", "email": "", "phone": ""})
    yield SEVERITY, "critical", lambda t: alerts.settings(db, t)[SEVERITY]
    yield "retention.findings_days", "90", lambda t: retention.load(db, cfg, t).findings_days
    yield "retention.findings_days", "90", lambda t: retention.plan(db, cfg).policy(t).findings_days
    yield laptops.PRICE_KEY, "899.00", lambda t: laptops.price(db, t)
    yield laptops.YEARS_KEY, "3", lambda t: laptops.replace_years(db, t)
    yield phone_numbers.FULL_KEY, "1", lambda t: phone_numbers.show_full(db, t)
    yield phone_numbers.FULL_KEY, "1", lambda t: t in phone_numbers.in_full(db, [t])
    yield client_settings.LOOKUP_KEY, "off", lambda t: domain_lookups.left_out(db, t)
    yield client_settings.LOOKUP_KEY, "off", lambda t: t in domain_lookups.all_left_out(db)
    yield client_settings.SHARE_KEY, "off", lambda t: share_links.left_out(db, t)
    yield client_settings.DAYTIME_KEY, daytime.NIGHT, lambda t: daytime.choice(db, t)
    yield client_settings.PARTS_KEY, "tenant", lambda t: documentation.chosen_parts(documentation.load(db, t))
    yield client_settings.SUPPORT_KEY, contact, lambda t: branding.load(db, t).support_name
    yield "seats.guests", "1", lambda t: seats.rules(db, t).guests
    yield "seats.guests", "1", lambda t: seats.every_rules(db, [t])[t].guests
    yield client_settings.MARGIN_KEY, "-5", lambda t: licences.price_book(db, store.get_tenant(db, t)).margin


def test_every_reader_of_a_setting_follows_the_clients_group(db, cfg, grouped):
    _, bravo, gold, _ = grouped
    alone = store.create_tenant(db, "Alone", "alone.onmicrosoft.com", None)
    for key, value, read in _reads(db, cfg):
        default = read(bravo)
        say(db, gold, key, value)
        assert read(bravo) != default == read(alone), key
        client_settings.clear(db, InGroup(gold), key)
        assert read(bravo) == default, key


def test_a_clients_own_value_then_the_group_higher_up_then_all_clients(db, grouped):
    alpha, bravo, gold, north = grouped
    read = lambda t: alerts.settings(db, t)[SEVERITY]  # noqa: E731
    say(db, north, SEVERITY, "low")
    say(db, gold, SEVERITY, "critical")  # set later, so it doesn't overrule the group that was there
    assert (read(alpha), read(bravo)) == ("low", "critical")
    assert client_settings.move_up(db, gold) and not client_settings.move_up(db, gold)
    assert (read(alpha), read(bravo)) == ("critical", "critical")
    client_settings.save(db, alpha, SEVERITY, "medium", "admin")
    assert (read(alpha), read(bravo), read(Inherits(alpha)), read(InGroup(north))) == (
        "medium",
        "critical",
        "critical",
        "low",
    )
    # A group with nothing left to say that gets a setting again goes last again.
    client_settings.clear(db, alpha, SEVERITY)
    client_settings.clear(db, InGroup(gold), SEVERITY)
    say(db, gold, SEVERITY, "critical")
    assert [g["name"] for g in client_settings.ranked(db)] == ["North", "Gold"] and read(alpha) == "low"


def test_reading_every_client_at_once_says_the_same_as_one_by_one(db, grouped):
    alpha, bravo, gold, north = grouped
    say(db, gold, SEVERITY, "critical")
    say(db, gold, "alerts.email", "1")
    say(db, north, SEVERITY, "low")
    say(db, north, "laptops.replace_years", "3")
    client_settings.save(db, bravo, "alerts.email", "0", "admin")
    for up in (None, north):
        if up:
            client_settings.move_up(db, up)
        every = client_settings.given_every(db, client_settings.GROUP_KEYS)
        for t in (alpha, bravo):
            assert every[t] == client_settings.given(db, t, client_settings.GROUP_KEYS)


def test_only_clients_still_read_by_day_are_due(db, grouped):
    alpha, bravo, gold, north = grouped
    db.executemany(
        "INSERT INTO day_reads (tenant_id, collector, next_read_at, base_run_id)"
        " VALUES (?, 'users', '2026-01-01T00:00:00Z', ?)",
        [(t, run_with(db, t, "users", 1, ("user",))) for t in (alpha, bravo)],
    )
    due = lambda: {t for t, _ in daytime._due(db, datetime.now(UTC))}  # noqa: E731
    assert due() == {alpha, bravo} and daytime.status(db).clients == 2
    say(db, gold, client_settings.DAYTIME_KEY, daytime.NIGHT)
    assert due() == set() and daytime.status(db).clients == 0
    client_settings.save(db, alpha, client_settings.DAYTIME_KEY, daytime.STANDARD, "admin")
    assert due() == {alpha} and daytime.status(db).clients == 1


def test_a_groups_ticket_fields_go_with_the_account(db, vault, grouped):
    alpha, bravo, gold, _ = grouped
    at.connect(db, vault)
    s = at.autotask.settings(db)
    queue = next(str(v) for v, _, _ in at.autotask.DESK.choices(s)["queueID"] if str(v) != s["autotask.queue"])
    say(db, gold, "autotask.queue", queue)
    client_settings.save(db, alpha, "autotask.queue", "no longer offered", "admin")
    assert [at.autotask.settings(db, t)["autotask.queue"] for t in (alpha, bravo)] == [queue, queue]
    at.autotask.DESK.forget_account(db)
    assert at.autotask.settings(db, bravo)["autotask.queue"] == at.autotask.settings(db)["autotask.queue"]


def test_kept_rows_are_built_again_when_the_group_changes_what_they_read(db, grouped):
    _, bravo, gold, _ = grouped

    def stamp():
        return precomputed.Rows(db, "projects", [store.get_tenant(db, bravo)], datetime.now(UTC)).fingerprint(
            store.get_tenant(db, bravo)
        )

    stamps = [stamp()]
    for key, value in ((laptops.PRICE_KEY, "899.00"), (client_settings.MARGIN_KEY, "12")):
        say(db, gold, key, value)
        stamps.append(stamp())
    assert len(set(stamps)) == 3


# -- The pages -------------------------------------------------------------------------------------------


def test_each_setting_saves_for_the_group_and_goes_back(admin, db, grouped):
    alpha, bravo, gold, _ = grouped
    for key, form, words in (
        (SEVERITY, {"value": "critical"}, "Critical only"),
        ("alerts.activity", {"value": []}, "None"),
        ("retention.history_audit_years", {"history_audit_years": "9"}, "9 years"),
        (client_settings.SUPPORT_KEY, {"support_name": "Jo Field"}, "Jo Field"),
        (client_settings.DAYTIME_KEY, {"value": daytime.NIGHT}, daytime.CHOICES[daytime.NIGHT]),
        ("seats.names", {"value": "scanner"}, "scanner"),
        ("seats.stale_days", {"value": "30"}, "Left out after 30 days"),
        (client_settings.MARGIN_KEY, {"value": "-5"}, "-5%"),
        (phone_numbers.FULL_KEY, {"value": "1"}, "In full"),
    ):
        give(admin, gold, key, **form)
        assert f"{words} This group admin" in text_of(admin.get(page_of(gold))), key
        assert "From Gold" in text_of(admin.get(f"/tenants/{bravo}/overrides")), key
        assert client_settings.given(db, bravo, (key,)), key
        assert admin.post(page_of(gold), data={"key": key, "action": "clear"}).status_code == 302
        assert not client_settings.own(db, InGroup(gold), (key,)), key
    assert [r["tenant_id"] for r in audits(db, "group_setting_changed")] == [None] * 9
    assert audits(db, "group_setting_changed")[0]["detail"] == "Gold, New findings that alert: Critical only"


@pytest.mark.parametrize(
    "key, form",
    [
        ("report_stationery", {"value": "{}"}),
        ("standard.in_review", {"value": "on"}),
        ("autotask.queue", {"value": "8"}),
        ("share_links", {"value": "on"}),
        ("seats.people", {"value": "everyone"}),
        ("alerts.url_enc", {"value": "https://evil.example"}),
        (SEVERITY, {"value": "info"}),
    ],
)
def test_what_a_group_cannot_set_is_refused(admin, db, grouped, key, form):
    assert admin.post(page_of(grouped[2]), data={"key": key, "action": "save"} | form).status_code == 400
    assert db.execute("SELECT COUNT(*) FROM group_settings").fetchone()[0] == 0


def test_a_clients_page_says_which_group_and_what_the_other_one_says(admin, db, grouped):
    alpha, bravo, gold, north = grouped
    say(db, gold, SEVERITY, "critical")
    say(db, north, SEVERITY, "low")
    words = text_of(admin.get(f"/tenants/{alpha}/overrides"))
    assert "Critical only From Gold North says Low or worse, but Gold comes first." in words
    assert "1 setting comes from Alpha Ltd's groups." in words
    assert "Not Alpha Ltd: a client's own value" in text_of(admin.get(page_of(north)))
    client_settings.save(db, alpha, SEVERITY, "medium", "admin")
    assert "Follow Gold" in text_of(admin.get(f"/tenants/{alpha}/overrides"))
    assert "Not Alpha Ltd: a client's own value" in text_of(admin.get(page_of(gold)))
    admin.post(f"/tenants/{alpha}/overrides", data={"key": SEVERITY, "action": "clear"})
    assert "Alpha Ltd follows Gold again." in text_of(admin.get(f"/tenants/{alpha}/overrides"))
    # The page for all clients lists the groups, and opens the same setting of one.
    words = text_of(admin.get("/admin/alerts"))
    assert "Gold Group New findings that alert: Critical only" in words
    there = admin.get(f"/admin/one-client?tenant=group-{gold}&what={SEVERITY}").location
    assert there.endswith(f"{page_of(gold)}#alerts-min-severity")
    assert admin.get(f"/admin/one-client?tenant=group-{gold}&what=client_portal").status_code == 400


@pytest.mark.parametrize("key", [client_settings.SHARE_KEY, client_settings.LOOKUP_KEY])
def test_one_client_can_be_put_back_in_where_its_group_is_left_out(admin, db, grouped, key):
    alpha, bravo, gold, _ = grouped
    db.executemany(
        "INSERT INTO settings (key, value) VALUES (?, '1') ON CONFLICT (key) DO UPDATE SET value = '1'",
        [(share_links.SETTING,), (domain_lookups.SETTING,)],
    )
    out = {client_settings.SHARE_KEY: share_links.left_out, client_settings.LOOKUP_KEY: domain_lookups.left_out}[key]
    give(admin, gold, key)
    assert out(db, alpha) and out(db, bravo)
    assert "Put this client back in?" in text_of(admin.get(f"/tenants/{alpha}/overrides"))
    admin.post(f"/tenants/{alpha}/overrides", data={"key": key, "action": "save", "value": "on"})
    assert not out(db, alpha) and out(db, bravo)


# -- Asking first ----------------------------------------------------------------------------------------


def old_findings(db, *tenants):
    for t in tenants:
        finding(db, t, "first", iso(1000))
        for n in range(3):
            finding(db, t, f"k{n}", iso(900), resolved_at=iso(200))


def test_a_shorter_period_for_a_group_asks_first_and_deletes_only_its_clients_history(admin, db, cfg, grouped):
    alpha, bravo, gold, _ = grouped
    alone = store.create_tenant(db, "Alone", "alone.onmicrosoft.com", None)
    old_findings(db, alpha, bravo, alone)
    client_settings.save(db, alpha, "retention.findings_days", "365", "admin")  # its own, so nothing of its goes
    form = {"key": "retention.findings_days", "action": "save", "findings_days": "90"}
    asked = admin.post(page_of(gold), data=form)
    words = text_of(asked)
    assert "Delete older history for clients in “Gold”?" in words and "About 3 resolved findings" in words
    assert "Bravo Inc" in words and "Alpha Ltd" not in words
    assert not client_settings.own(db, InGroup(gold), client_settings.GROUP_KEYS)
    assert confirmed(admin, asked, page_of(gold), form).status_code == 302
    assert [r["tenant_id"] for r in audits(db, "retention_shortened")] == [bravo]
    retention.apply(db, cfg)
    left = dict(db.execute("SELECT tenant_id, COUNT(*) FROM findings GROUP BY tenant_id").fetchall())
    assert left == {alpha: 4, bravo: 1, alone: 4}


def test_what_one_client_keeps_longer_doesnt_hide_what_another_loses(db, cfg, grouped):
    alpha, bravo, *_ = grouped
    old_findings(db, alpha, bravo)
    policies = {
        n: retention.plan(
            db, cfg, stored={alpha: {"retention.findings_days": a}, bravo: {"retention.findings_days": b}}
        )
        for n, a, b in (("old", "90", "365"), ("new", "365", "90"))
    }
    (loss,) = retention.losses_among(db, cfg, policies["old"], policies["new"], [alpha, bravo])
    assert (loss.count, loss.old, loss.new) == (3, "365 days", "90 days")
    third = store.create_tenant(db, "Third", "third.onmicrosoft.com", None)
    old_findings(db, third)
    to = {t: {"retention.findings_days": "90"} for t in (bravo, third)}
    new = retention.plan(db, cfg, stored={alpha: {"retention.findings_days": "365"}, **to})
    (loss,) = retention.losses_among(db, cfg, policies["old"], new, [alpha, bravo, third])
    assert (loss.count, loss.old, loss.new) == (6, "365 days or forever", "90 days")


def test_every_way_of_changing_a_clients_group_asks_when_its_settings_change(admin, db, cfg, grouped):
    alpha, bravo, gold, north = grouped
    old_findings(db, alpha, bravo)
    say(db, gold, SEVERITY, "critical")
    say(db, north, SEVERITY, "low")
    say(db, north, "retention.findings_days", "90")
    read = lambda t: alerts.settings(db, t)[SEVERITY]  # noqa: E731

    def asks(url, form, *said):
        before = (read(alpha), read(bravo))
        resp = admin.post(url, data=form)
        words = text_of(resp)
        assert all(s in words for s in ("Nothing has been saved yet", *said)), words
        assert (read(alpha), read(bravo)) == before
        assert confirmed(admin, resp, url, form).status_code == 302

    url = f"/admin/groups/{north}"
    asks(url, {"name": "North", "tenants": [str(alpha), str(bravo)]}, "Bravo Inc", "About 3 resolved findings")
    assert (read(bravo), retention.load(db, cfg, bravo).findings_days) == ("critical", 90)
    asks(f"/admin/groups/{north}/settings/first", {}, "Critical only", "Low or worse", "Alpha Ltd, Bravo Inc")
    assert read(alpha) == read(bravo) == "low"
    asks(f"/tenants/{alpha}/groups", {"groups": [str(gold)]}, "New findings that alert", "Critical only")
    assert read(alpha) == "critical"
    asks(f"/admin/groups/{north}/delete", {}, "Critical only")
    assert read(bravo) == "critical" and db.execute("SELECT COUNT(*) FROM group_settings").fetchone()[0] == 1
    # Nothing it would change: saved at once.
    assert admin.post(f"/admin/groups/{gold}", data={"name": "Gold+", "tenants": [str(alpha), str(bravo)]}).location


def test_agreeing_covers_only_what_was_shown(admin, db, grouped):
    alpha, bravo, gold, _ = grouped
    say(db, gold, SEVERITY, "critical")
    url, form = f"/tenants/{alpha}/groups", {}
    asked = admin.post(url, data=form)
    say(db, gold, SEVERITY, "low")
    again = confirmed(admin, asked, url, form)
    assert "Nothing has been saved yet" in text_of(again) and "Low or worse" in text_of(again)
    assert gold in {g["id"] for g in tenant_groups.of_tenants(db, [alpha])[alpha]}


# -- Who may ---------------------------------------------------------------------------------------------


def test_who_may_open_and_change_a_groups_settings(client, db, grouped):
    alpha, _, gold, north = grouped
    say(db, gold, SEVERITY, "critical")
    say(db, north, "alerts.email", "1")
    form = {"key": SEVERITY, "action": "save", "value": "low"}
    role_user(db, "reader", "client_viewer", [alpha])
    make_user(db, "analyst", role="analyst", all_tenants=True)
    for name in ("reader", "analyst"):
        login(client, name)
        assert client.get(page_of(gold)).status_code == 403
        assert client.post(page_of(gold), data=form).status_code == 403
        assert client.post(f"{page_of(north)}/first").status_code == 403
        client.post("/logout")
    assert client_settings.own(db, InGroup(gold), (SEVERITY,)) == {SEVERITY: "critical"}
    assert client_settings.ranked(db)[0]["id"] == gold


def test_moving_a_client_needs_settings_when_that_changes_them(client, db, grouped):
    """Whoever manages clients but not settings can't change one's settings by the groups it's in."""
    from officesentry import permissions, roles

    alpha, bravo, gold, north = grouped
    say(db, gold, SEVERITY, "critical")
    role = roles.create(db, "x", "Onboarder", "", permissions.STAFF, permissions.ALL_CLIENTS, ("clients.manage",))
    uid = make_user(db, "olly", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (getattr(role, "id", role), uid))
    login(client, "olly")
    assert client.get(page_of(gold)).status_code == 200
    assert client.post(page_of(gold), data={"key": SEVERITY, "action": "clear"}).status_code == 403
    for url, form in (
        (f"/tenants/{alpha}/groups", {"groups": [str(north)]}),
        (f"/admin/groups/{gold}", {"name": "Gold", "tenants": [str(bravo)]}),
        (f"/admin/groups/{gold}/delete", {}),
    ):
        assert client.post(url, data=form).status_code == 302
        assert "ask someone who can change settings" in text_of(client.get("/admin/groups"))
        assert tenant_groups.members(db, gold) == {alpha, bravo}
    client.post(f"/admin/groups/{north}", data={"name": "North", "tenants": [str(alpha), str(bravo)]})
    assert tenant_groups.members(db, north) == {alpha, bravo}  # it sets nothing


@pytest.mark.parametrize("taken", ["billing.manage", "clients.manage"])
def test_a_group_changes_nothing_for_a_client_they_couldnt_change_it_for(client, db, grouped, taken):
    """What was taken away from somebody on one client holds when the change comes by way of a group."""
    from officesentry import permissions, roles

    alpha, bravo, gold, north = grouped
    caps = ("clients.manage", "settings.manage", "billing.view", "billing.manage")
    role = roles.create(db, "x", "Lead", "", permissions.STAFF, permissions.ALL_CLIENTS, caps)
    uid = make_user(db, "lee", role="analyst", all_tenants=True)
    db.execute("UPDATE users SET role_id = ? WHERE id = ?", (getattr(role, "id", role), uid))
    db.execute(
        "INSERT INTO user_access (user_id, tenant_id, capability, allow, created_at) VALUES (?, ?, ?, 0, '')",
        (uid, bravo, taken),
    )
    say(db, north, "seats.guests", "1")
    login(client, "lee")
    client.post(f"/admin/groups/{north}", data={"name": "North", "tenants": [str(alpha), str(bravo)]})
    assert "so ask someone who can" in text_of(client.get("/admin/groups"))
    assert tenant_groups.members(db, north) == {alpha}
    client.post(page_of(gold), data={"key": "seats.people", "action": "save", "value": "enabled"})
    assert not client_settings.own(db, InGroup(gold), client_settings.GROUP_KEYS)
    client.post(page_of(north), data={"key": "seats.guests", "action": "clear"})  # only Alpha's
    assert not client_settings.own(db, InGroup(north), client_settings.GROUP_KEYS)


def test_nobody_starts_sending_what_they_cannot_open_through_a_group(admin, db, grouped, monkeypatch):
    from officesentry.web import client_overrides

    alpha, bravo, gold, _ = grouped
    documentation.save(db, {"documentation.parts": "tenant"})
    monkeypatch.setattr(client_overrides, "opens_on", lambda tenant_id: lambda report: report != "admins")
    db.execute(
        "INSERT INTO documentation_clients (tenant_id, company_id, company_name, matched_at, on_at, checked_at)"
        " VALUES (?, '1', 'Alpha', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z', '2026-01-01T00:00:00Z')",
        (alpha,),
    )
    form = {"key": client_settings.PARTS_KEY, "action": "save", "value": ["tenant", "admins"]}
    admin.post(page_of(gold), data=form)
    assert "can't open everything that would be sent" in text_of(admin.get(page_of(gold)))
    assert not client_settings.own(db, InGroup(gold), client_settings.GROUP_KEYS)
    admin.post(page_of(gold), data=form | {"value": ["tenant", "licences"]})
    assert documentation.chosen_parts(documentation.load(db, alpha)) == ("tenant", "licences")
    assert db.execute("SELECT checked_at FROM documentation_clients").fetchone()[0] is None  # looked at again now


# -- A restore -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("why", [carry_over.LOST, carry_over.BROKE_IN, carry_over.UNDO])
def test_what_a_group_keeps_private_stays_private_after_a_restore(install, db, grouped, why):  # noqa: F811
    alpha, bravo, gold, north = grouped
    say(db, north, phone_numbers.FULL_KEY, "1")
    client_settings.save(db, bravo, client_settings.SHARE_KEY, "on", "boss")
    name = install.backup()
    client_settings.clear(db, InGroup(north), phone_numbers.FULL_KEY)
    client_settings.clear(db, bravo, client_settings.SHARE_KEY)
    later = group(db, "Later", alpha, bravo)  # a group the copy doesn't have
    say(db, later, client_settings.SHARE_KEY, "off")
    say(db, gold, client_settings.LOOKUP_KEY, "off")
    assert install.restore(name, why)["state"] == "done"
    assert phone_numbers.in_full(db, (alpha, bravo)) == set()
    assert share_links.left_out(db, alpha) and share_links.left_out(db, bravo)
    assert domain_lookups.all_left_out(db) == {alpha, bravo}


def test_a_groups_record_and_ticket_choices_are_todays_after_a_restore(install, db, grouped):  # noqa: F811
    alpha, bravo, gold, north = grouped
    say(db, north, client_settings.PARTS_KEY, "tenant,admins")
    name = install.backup()
    client_settings.clear(db, InGroup(north), client_settings.PARTS_KEY)
    say(db, gold, client_settings.PARTS_KEY, "tenant")
    say(db, gold, "autotask.queue", "9")
    assert install.restore(name)["state"] == "done"
    assert client_settings.every_groups(db, (client_settings.PARTS_KEY, "autotask.queue")) == {
        gold: {client_settings.PARTS_KEY: "tenant", "autotask.queue": "9"}
    }
    assert client_settings.every(db, client_settings.KEYS) == {}  # still the group's, not a copy on each client


def test_a_restore_keeps_history_as_long_as_the_groups_longer_time(install, db, cfg, grouped):  # noqa: F811
    alpha, bravo, gold, _ = grouped
    say(db, gold, "retention.findings_days", "90")
    name = install.backup()
    say(db, gold, "retention.findings_days", "400")
    assert install.restore(name)["state"] == "done"
    assert [retention.load(db, cfg, t).findings_days for t in (alpha, bravo)] == [400, 400]
