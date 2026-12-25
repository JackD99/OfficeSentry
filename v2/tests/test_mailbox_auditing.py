from officesentry import store
from officesentry.reports import data_reports


def collect(db, tenant, objects, status="succeeded"):
    run = store.enqueue_run(db, tenant, SOURCE)
    for kind, items in objects.items():
        store.add_objects(db, run, kind, items)
    store.finish_run(db, run, status)
    return run


def build(db, tenant, **kwargs):
    result = data_reports.build(db, store.get_tenant(db, tenant), KEY, **kwargs)
    assert "couldn't be built" not in (result.unavailable or "")
    return result


SOURCE, KEY = "mailboxes", "mailbox-auditing"


def test_org_check_can_pass_with_off_and_unknown_flags(db, two_tenants):
    from officesentry.checks import evaluate
    from officesentry.snapshot import TenantSnapshot

    tenant, other = two_tenants
    collect(
        db,
        tenant,
        {
            "mail_settings": [("org", {"AuditDisabled": False})],
            "mailbox": [("one", {"AuditEnabled": True}), ("two", {"AuditEnabled": False}), ("three", {})],
        },
    )
    report = build(db, tenant)
    assert report.sections[0].rows[0][1] == "On"
    assert {row[0]: row[-1] for row in report.sections[1].rows} == {"one": "On", "two": "Off", "three": "Unknown"}
    assert report.sections[1].rows[0][0] == "two"
    snap = TenantSnapshot(db, store.get_tenant(db, tenant))
    assert evaluate(snap, only={"mailbox_auditing"})[0].status == "pass"
    assert build(db, other).unavailable


def test_missing_or_disabled_org_does_not_replace_mailbox_value(db, two_tenants):
    tenant, _ = two_tenants
    for settings, expected in [({}, "Unknown"), ({"AuditDisabled": True}, "Off")]:
        collect(db, tenant, {"mail_settings": [("org", settings)], "mailbox": [("shared", {"AuditEnabled": True})]})
        assert build(db, tenant).sections[1].rows[0][-2:] == [expected, "On"]


def test_exchanges_own_mailboxes_are_left_out_and_types_are_in_words(db, two_tenants):
    tenant, _ = two_tenants
    boxes = [
        ("ann", {"RecipientTypeDetails": "UserMailbox", "AuditEnabled": True}),
        ("info", {"RecipientTypeDetails": "SharedMailbox", "AuditEnabled": True}),
        ("find", {"RecipientTypeDetails": "DiscoveryMailbox", "AuditEnabled": False}),
    ]
    collect(db, tenant, {"mail_settings": [("org", {"AuditDisabled": False})], "mailbox": boxes})
    report = build(db, tenant)
    assert {row[0]: row[2] for row in report.sections[1].rows} == {"ann": "User", "info": "Shared"}
    assert "1 mailbox Exchange keeps for itself, such as the Discovery Search Mailbox, is left out" in (
        report.sections[1].intro
    )


def test_a_rows_details_say_what_the_two_settings_mean_together():
    from officesentry.reports.mailbox_auditing import _meanings

    assert "agrees with the organisation default" in _meanings("On")["On"]
    assert "Exchange didn't give this mailbox's own flag" in _meanings("On")["Unknown"]
    assert "isn't audited" in _meanings("Off")["Off"]
    assert "nobody can say" in _meanings("Unknown")["Unknown"]
    assert all("can't show which actions" in text for d in ("On", "Off", "Unknown") for text in _meanings(d).values())
