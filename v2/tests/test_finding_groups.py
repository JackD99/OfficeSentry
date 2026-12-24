"""Findings put together by who or what they're about: the same findings, under other headings."""

import csv
import io
from datetime import UTC, datetime

import pytest

from officesentry import findings, store
from officesentry.reports import finding_groups, findings_report, views
from officesentry.reports.data_reports import everything
from officesentry.snapshot import TenantSnapshot
from tests.changed import Changed, each
from tests.conftest import login, make_user
from tests.seed import seed_tenant

BY = "by=open-findings:thing"
NOW = datetime.now(UTC)


@pytest.fixture
def world(db, two_tenants):
    alpha, bravo = two_tenants
    seed_tenant(db, alpha)
    seed_tenant(db, bravo)
    return alpha, bravo


def _open(db, tenant_id):
    return findings.open_findings(db, tenant_id)


def _table(db, tenant_id, query=BY, **kwargs):
    kwargs.setdefault("opens", everything)
    report = findings_report.build(db, store.get_tenant(db, tenant_id), **kwargs)
    return views.table_view(report, 0, views.View.parse(query), "/p")


def test_grouping_moves_rows_and_never_adds_or_drops_one(db, world):
    alpha, _ = world
    plain, together = _table(db, alpha, ""), _table(db, alpha)
    assert sorted(plain.keys) == sorted(together.keys) == sorted(k for g in together.groups for *_, k in g.rows)
    assert plain.total == together.total
    assert sum(g.count for g in together.groups) == len(together.rows)
    assert len(together.groups) < len(together.rows)
    assert together.intro.startswith(f"{together.total} findings, about ")
    # The tiles say the same whichever way it's grouped: they come from the report, not the view.
    assert [o.active for o in together.ways] == [False, True] and [o.active for o in plain.ways] == [True, False]


def test_two_things_with_one_name_stay_apart_and_one_thing_with_two_ids_is_one(db, world):
    alpha, _ = world
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    things = finding_groups.Things(snap, NOW)
    both = [
        d
        for d in snap.objects("devices", "managed_device")
        if any(
            (e.get("deviceId") or "").lower() == (d.get("azureADDeviceId") or "-").lower()
            for e in snap.objects("devices", "entra_device")
        )
    ]
    assert both, "the seed has a computer in both Intune and Entra ID"
    for d in both:
        entra = next(
            e
            for e in snap.objects("devices", "entra_device")
            if (e.get("deviceId") or "").lower() == d["azureADDeviceId"].lower()
        )
        a = things.of({"rule_key": "device_compliance", "object_id": d["_id"], "subject": "PC"})
        b = things.of({"rule_key": "laps_backups", "object_id": entra["_id"], "subject": "PC"})
        assert a == b and a.kind == finding_groups.DEVICE
    # The name is never what they're put together on.
    one = things.of({"rule_key": "unassigned_licences", "object_id": "sku-1", "subject": "Same name"})
    two = things.of({"rule_key": "unassigned_licences", "object_id": "sku-2", "subject": "Same name"})
    assert one != two


def test_ids_with_something_added_are_cut_to_the_thing(db, world):
    alpha, _ = world
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    things = finding_groups.Things(snap, NOW)
    person = next(iter(things.users))

    def of(rule, object_id, subject):
        return things.of({"rule_key": rule, "object_id": object_id, "subject": subject})

    domain = {of("spf_record", "a.example:SPF", "a.example"), of("dmarc_policy", "a.example:DMARC", "a.example")}
    assert domain == {finding_groups.Thing(finding_groups.DOMAIN, "a.example")}
    assert of("domain_federation_changed", "a.example", "a.example") in domain
    assert of("spf_record", "b.example:SPF", "b.example") not in domain
    for rule, key in (
        ("external_forwarding", f"mailbox:{person}"),
        ("suspicious_inbox_rules", f"rule:{person}:rule-1"),
        ("stale_users", person),
    ):
        assert of(rule, key, "x") == finding_groups.Thing(finding_groups.PERSON, person)
    # A policy's id has a colon too, and isn't a domain.
    assert of("spam_allowed_domains", "anti_spam:Default", "Default").kind == finding_groups.ITEM


def test_every_finding_of_the_seed_about_a_setting_is_known_as_one(db, world):
    """A check that names the whole client by a word nobody listed would make a job of its own."""
    alpha, _ = world
    things = finding_groups.Things(TenantSnapshot(db, store.get_tenant(db, alpha)), NOW)
    for f in _open(db, alpha):
        if f["object_id"] == f["subject"] and f["rule_key"] != "domain_federation_changed":
            assert things.of(f).kind == finding_groups.CLIENT, (f["rule_key"], f["object_id"])


def test_the_view_the_page_and_the_downloads_agree(client, db, world):
    alpha, _ = world
    make_user(db, "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/findings?{BY}").get_data(as_text=True)
    tv = _table(db, alpha)
    assert page.count('class="group" id="about-') == len(tv.groups)
    assert "Group by: <strong>person, device or item</strong>" in page
    assert f"findings.pdf?{BY.replace(':', '%3A')}" in page  # the downloads carry it
    text = client.get(f"/tenants/{alpha}/findings.csv?section=1&{BY}").get_data(as_text=True).lstrip("\ufeff")
    rows = list(csv.DictReader(io.StringIO(text)))
    assert len(rows) == tv.total
    # In the page's order, each row under the name of what it's about.
    assert [r["Account or item"] for r in rows] == [
        g.heading.value or g.label for g in tv.groups for _ in range(g.count)
    ]
    assert client.get(f"/tenants/{alpha}/findings.pdf?{BY}").status_code == 200


def test_a_filter_and_a_sort_still_work(db, world):
    alpha, _ = world
    high = _table(db, alpha, f"{BY}&f=open-findings/flag:high")
    assert high.groups and {f for g in high.groups for _, f, _ in g.rows} == {"high"}
    assert not high.intro  # it's about every finding, and these are some
    first = _table(db, alpha, f"{BY}&top=open-findings:10")
    assert first.keys == [k for g in _table(db, alpha).groups for *_, k in g.rows][:10]
    ordered = _table(db, alpha, f"{BY}&sort=open-findings/first-seen:asc")
    assert not ordered.groups and "Account or item" in [c.name for c in ordered.shown]
    unknown = _table(db, alpha, "by=open-findings:nonsense")
    assert unknown.group_column.name == "Check"


def test_names_beside_a_heading_need_the_report_they_come_from(db, world):
    alpha, _ = world
    said = {g.heading.side for g in _table(db, alpha, opens=everything).groups}
    closed = {g.heading.side for g in _table(db, alpha, opens=lambda key: False).groups}
    assert any("Global Administrator" in s for s in said)
    assert not any("Global Administrator" in s or "Has left" in s for s in closed)
    devices = [g for g in _table(db, alpha, opens=lambda key: key != "devices").groups if "PC" in g.label]
    assert all(not g.heading.side for g in devices)


def test_what_is_left_out_of_the_client_s_copy_is_never_counted(db, world):
    alpha, _ = world
    every = _table(db, alpha)
    out = _open(db, alpha)[0]["rule_key"]
    less = _table(db, alpha, without={out})
    gone = {f["id"] for f in _open(db, alpha) if f["rule_key"] == out}
    assert set(less.keys) == set(every.keys) - gone
    assert less.intro.startswith(f"{len(less.keys)} findings")


def test_what_a_blocked_account_left_behind_goes_with_it(db, world):
    alpha, _ = world
    tenant = store.get_tenant(db, alpha)
    snap = TenantSnapshot(db, tenant)
    group = snap.objects("groups", "group")[0]["_id"]
    gone, colleague, other = [u["_id"] for u in snap.objects("users", "user")][:3]
    owners = [{"id": gone, "name": "Gone", "type": "user", "enabled": False}]
    team = {"rule_key": "ownerless_groups", "object_id": group, "subject": "Team"}
    report = {"rule_key": "blocked_manager", "object_id": colleague, "subject": "colleague"}

    def things(enabled=False, owners=owners):
        edits = {
            ("users", "user"): each(gone, accountEnabled=enabled),
            ("groups", "group"): each(group, owners=owners),
            ("user_details", "person"): lambda rows: [{"_id": colleague, "manager": {"id": gone}}],
        }
        return finding_groups.Things(Changed(db, tenant, edits), NOW)

    person = finding_groups.Thing(finding_groups.PERSON, gone)
    found = things()
    assert found.of(team) == found.of(report) == person
    assert found.names_another(team) and found.itself(team) == finding_groups.Thing(finding_groups.GROUP, group)
    # Somebody who can sign in caused nothing, and two owners are nobody's in particular.
    assert things(enabled=True).of(team) != person and things(enabled=True).of(report) != person
    assert things(owners=[*owners, {"id": other, "name": "Other", "type": "user"}]).of(team) != person


def test_a_client_account_can_group_its_own_findings_and_no_others(client, db, world):
    alpha, bravo = world
    make_user(db, "client", role="client", tenants=[alpha])
    login(client, "client")
    page = client.get(f"/tenants/{alpha}/findings?{BY}")
    assert page.status_code == 200 and 'id="about-' in page.get_data(as_text=True)
    assert client.get(f"/tenants/{bravo}/findings?{BY}").status_code == 404
