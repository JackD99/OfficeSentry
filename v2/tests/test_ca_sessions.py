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


SOURCE, KEY = "conditional_access", "ca-sessions"


def test_modes_and_policy_states(db, two_tenants):
    tenant, other = two_tenants
    collect(
        db,
        tenant,
        {
            "ca_policy": [
                (
                    "a",
                    {
                        "displayName": "Applications",
                        "state": "enabledForReportingButNotEnforced",
                        "sessionControls": {
                            "signInFrequency": {"isEnabled": True, "frequencyInterval": "everyTime"},
                            "persistentBrowser": {"isEnabled": True, "mode": "never"},
                            "applicationEnforcedRestrictions": {"isEnabled": True},
                            "cloudAppSecurity": {"isEnabled": True, "cloudAppSecurityType": "blockDownloads"},
                            "disableResilienceDefaults": True,
                        },
                    },
                ),
                (
                    "b",
                    {
                        "displayName": "Browser",
                        "state": "enabled",
                        "sessionControls": {
                            "signInFrequency": {"isEnabled": True, "type": "hours", "value": 1},
                            "persistentBrowser": {"isEnabled": False, "mode": "always"},
                            "disableResilienceDefaults": False,
                        },
                    },
                ),
                ("c", {"displayName": "Clients", "state": "disabled", "sessionControls": None}),
            ]
        },
    )
    report = build(db, tenant)
    rows = report.sections[0].rows
    assert rows[0] == ["Applications", "Report-only", "Every time", "Never", "On", "Block downloads", "Off"]
    assert rows[1] == ["Browser", "On", "Every 1 hour", "Off", "Not set", "Not set", "On"]
    assert len(rows) == 2 and report.sections[1].rows == [["Clients", "Off"]]
    assert (report.highlights[0].label, report.highlights[0].value) == ("Policies that control sessions", 2)
    assert report.highlights[0].foot == "of 3"
    assert [h.value for h in report.highlights[1:]] == [1, 1, 0]  # On, Report-only, Off: of those two
    assert build(db, other).unavailable


def test_no_policies_is_different_from_unavailable(db, two_tenants):
    tenant, _ = two_tenants
    run = collect(db, tenant, {})
    assert build(db, tenant).unavailable
    store.add_metric(db, run, tenant, "ca.policies_total", 0)
    assert build(db, tenant).sections[0].rows == []
    store.set_capabilities(db, tenant, {"entra_p1": False})
    assert "P1" in build(db, tenant).unavailable


def test_a_policy_that_can_never_apply_isnt_counted_as_on(db, two_tenants):
    """Coverage says the same policy never applies: it goes by risk, which needs Entra ID P2."""
    tenant, _ = two_tenants
    hours = {"signInFrequency": {"isEnabled": True, "type": "hours", "value": 1}}
    policies = [
        ("a", {"displayName": "Browser", "state": "enabled", "sessionControls": hours}),
        (
            "b",
            {
                "displayName": "Risky",
                "state": "enabled",
                "sessionControls": hours,
                "conditions": {"signInRiskLevels": ["high"]},
            },
        ),
    ]
    collect(db, tenant, {"ca_policy": policies})
    db.execute("UPDATE tenants SET capabilities = ? WHERE id = ?", ('{"entra_p1": true, "entra_p2": false}', tenant))
    report = build(db, tenant)
    never = "On, but never applies (needs Entra ID P2)"
    assert [row[:2] for row in report.sections[0].rows] == [["Browser", "On"], ["Risky", never]]
    assert {h.label: h.value for h in report.highlights[1:]} == {"On": 1, never: 1, "Report-only": 0, "Off": 0}
