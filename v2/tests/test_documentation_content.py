"""What a client's record in Hudu or IT Glue says (documentation/content.py), and what it must never give away."""

from __future__ import annotations

import copy
import re

import pytest

from officesentry import store
from officesentry.documentation import content
from officesentry.reports import data_reports
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant

ALL = tuple(content.PARTS)


def _record(db, tenant_id, parts=ALL):
    tenant = store.get_tenant(db, tenant_id)
    return content.build(db, tenant, parts=parts, link="https://portal.example/tenants/1", install="abc123")


def _change(monkeypatch, change) -> None:
    """Have every report and part read the stored objects through ``change(collector, kind, rows)``."""
    real = TenantSnapshot.objects

    def objects(self, collector, kind):
        rows = real(self, collector, kind)
        return change(collector, kind, copy.deepcopy(rows)) if rows is not None else None

    monkeypatch.setattr(TenantSnapshot, "objects", objects)


@pytest.fixture
def alpha(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return two_tenants[0]


def test_every_part_documents_the_setup(db, alpha):
    record = _record(db, alpha)
    assert {p.key: p.missing for p in record.parts} == dict.fromkeys(ALL, "")
    assert record.name == "Microsoft 365: Alpha Ltd"
    said = {p.key: p.html for p in record.parts}
    assert "Tenant ID" in said["tenant"] and "Directory sync" in said["tenant"]
    assert "<th>Domain</th>" in said["domains"] and "Microsoft Entra ID" in said["domains"]
    assert "<th>Bought</th>" in said["licences"]
    assert "Global Administrator" in said["admins"]
    assert "Security defaults" in said["sign_in"] and "Conditional Access" in said["sign_in"]
    assert record.values["reference"] == f"office-sentry:abc123:{alpha}"
    assert content.worth_sending(record)


def test_admins_and_sign_in_protection_start_unticked():
    assert set(content.SENT_AT_FIRST) == set(ALL) - {"admins", "sign_in"}


def test_nothing_collected_is_not_worth_sending(db, two_tenants):
    record = _record(db, two_tenants[1])
    assert not content.worth_sending(record)
    assert all(p.missing for p in record.parts)


# -- The worst client ---------------------------------------------------------------------------------------------


def _policy(name, state="enabled"):
    return {
        "_id": name,
        "id": name,
        "displayName": name,
        "state": state,
        "conditions": {
            "users": {"includeUsers": ["All"]},
            "applications": {"includeApplications": ["All"]},
            "clientAppTypes": ["all"],
        },
        "grantControls": {"operator": "OR", "builtInControls": ["mfa"]},
    }


def _tidy(collector, kind, rows):
    if kind == "ca_policy":
        return [_policy("Require MFA"), _policy("Block risky sign-ins")]
    return rows


SECRET = "zz-weak-spot"


def _worst(collector, kind, rows):
    """The same client with everything wrong with it that a record mustn't show."""
    rows = _tidy(collector, kind, rows)
    if kind == "ca_policy":
        for p in rows:
            who = p["conditions"]["users"]
            who |= {"excludeUsers": ["break-glass-id"], "excludeGroups": [SECRET], "excludeRoles": [SECRET]}
            who |= {"excludeGuestsOrExternalUsers": {"guestOrExternalUserTypes": "b2bCollaborationGuest"}}
            p["conditions"]["applications"]["excludeApplications"] = [SECRET]
            p["conditions"]["platforms"] = {"includePlatforms": ["android"], "excludePlatforms": ["iOS"]}
            p["conditions"]["locations"] = {"includeLocations": ["All"], "excludeLocations": [SECRET]}
        rows[1]["conditions"]["signInRiskLevels"] = ["high"]  # needs Entra ID P2, so it never applies
        rows += [_policy(f"{SECRET} report-only", "enabledForReportingButNotEnforced")]
        rows += [_policy(f"{SECRET} off", "disabled")]
    elif kind == "user":
        for u in rows:
            u["lastPasswordChangeDateTime"] = "2015-01-01T00:00:00Z"
            u["signInActivity"] = {}
    elif collector == "mfa_registration":
        for r in rows:
            r |= {"isMfaRegistered": False, "isMfaCapable": False, "methodsRegistered": []}
    elif kind == "auth_method_config":
        for c in rows:
            c["excludeTargets"] = [{"targetType": "group", "id": SECRET}]
            c["includeTargets"] = [{"targetType": "group", "id": SECRET}]
    elif collector == "domain_health":
        for d in rows:
            d |= {"spf": None, "dmarc": None, "dkim": {}, "tls_rpt": None}
    elif kind == "connector":
        for c in rows:
            c |= {"RequireTls": False, "TlsSettings": None, "SmartHosts": [SECRET], "SenderIPAddresses": ["0.0.0.0/0"]}
    elif kind in ("transport_rule", "protection_policy", "secure_score"):
        return []
    elif kind == "status" and isinstance(rows, list):
        for s in rows:
            s["lastSyncDateTime"] = "2015-01-01T00:00:00Z"
    return rows


def _without_p2(db, tenant_id):
    """Neither client has Entra ID P2, so a policy that needs it never applies."""
    capabilities = store.tenant_capabilities(store.get_tenant(db, tenant_id))
    store.set_capabilities(db, tenant_id, capabilities | {"entra_p2": False})


def test_the_worst_client_has_the_same_record(db, alpha):
    _without_p2(db, alpha)
    with pytest.MonkeyPatch.context() as mp:
        _change(mp, _tidy)
        tidy = _record(db, alpha)
    db.execute("DELETE FROM findings WHERE tenant_id = ?", (alpha,))
    with pytest.MonkeyPatch.context() as mp:
        _change(mp, _worst)
        worst = _record(db, alpha)
        # The reports here do show it, so the test has something to hide.
        shown = data_reports.build(db, store.get_tenant(db, alpha), "conditional-access")
        cells = str([s.rows for s in shown.sections])
    assert "never applies" in cells and SECRET in cells
    assert tidy.values == worst.values and tidy.digest == worst.digest
    said = "".join(worst.values.values()).lower()
    assert SECRET not in said and "never applies" not in said and "report-only" not in said
    assert "require mfa" in said and "block risky sign-ins" in said


def test_what_it_leaves_out_is_said_on_every_record(db, alpha):
    for change in (_tidy, _worst, lambda c, kind, rows: [] if kind == "ca_policy" else rows):
        with pytest.MonkeyPatch.context() as mp:
            _change(mp, change)
            assert content.POLICY_NOTE.replace("'", "&#x27;") in _record(db, alpha).values["sign_in"]


def test_a_role_switched_on_for_an_hour_does_not_change_the_record(db, alpha):
    held = {
        "principalId": "p1",
        "principalType": "user",
        "userPrincipalName": "pat@alpha.example",
        "roleName": "User Administrator",
        "privileged": True,
        "directoryScopeId": "/",
    }

    def role(*rows):
        return lambda c, kind, was: list(rows) if kind == "role_assignment" else was

    eligible = held | {"assignment": "eligible"}
    active = held | {"assignment": "active", "membershipEnds": "2026-12-24T12:00:00Z", "activated": True}
    said = []
    for rows in ((eligible,), (eligible, active)):
        with pytest.MonkeyPatch.context() as mp:
            _change(mp, role(*rows))
            said.append(_record(db, alpha, ("admins",)).values["admins"])
    assert said[0] == said[1] and "User Administrator (eligible)" in said[0]


# -- What is in it -----------------------------------------------------------------------------------------------


def test_names_from_the_tenant_cannot_add_markup(db, alpha):
    bad = '<img src=x onerror=alert(1)>"\u202e'

    def change(collector, kind, rows):
        for row in rows:
            for key in ("displayName", "Name", "roleName", "userPrincipalName"):
                if key in row:
                    row[key] = bad
        return rows

    with pytest.MonkeyPatch.context() as mp:
        _change(mp, change)
        record = _record(db, alpha)
    html = "".join(p.html for p in record.parts)
    assert "&lt;img" in html and "\u202e" not in html
    assert set(re.findall(r"<(/?\w+)[^>]*>", html)) <= {
        f"{end}{tag}" for end in ("", "/") for tag in ("p", "strong", "table", "thead", "tbody", "tr", "th", "td")
    }
    assert not re.findall(r"<\w+ ", html)  # and no attributes


def test_words_from_a_fixed_list_only(db, alpha):
    """A value Microsoft adds later doesn't reach the record as it is."""

    def change(collector, kind, rows):
        for row in rows:
            row |= {
                key: "SomethingNew"
                for key in ("authenticationType", "capabilityStatus", "ConnectorType", "principalType")
                if key in row
            }
            if "supportedServices" in row:
                row["supportedServices"] = ["SomethingNew"]
            if isinstance(row.get("grantControls"), dict):
                row["grantControls"]["builtInControls"] = ["SomethingNew"]
        return rows

    with pytest.MonkeyPatch.context() as mp:
        _change(mp, change)
        assert "SomethingNew" not in "".join(_record(db, alpha).values.values())


def test_a_large_client_stays_within_the_size_of_a_text_box(db, alpha):
    def change(collector, kind, rows):
        if kind == "role_assignment":
            return [rows[0] | {"principalId": str(i), "userPrincipalName": f"{i:05}{'é' * 250}"} for i in range(5000)]
        return rows

    with pytest.MonkeyPatch.context() as mp:
        _change(mp, change)
        said = _record(db, alpha, ("admins",)).values["admins"]
    assert len(said.encode()) < 60_000 and "more in Office Sentry." in said and said.count("<table>") == 1


def test_only_the_date_leaves_the_digest_alone(db, alpha):
    """The date is when it was collected, not when it was written."""
    said = []
    for day in ("2026-12-01T02:00:00Z", "2026-12-02T02:00:00Z"):
        db.execute("UPDATE runs SET finished_at = ?", (day,))
        said.append(_record(db, alpha))
    one, two = said
    assert one.values["confirmed"] == "1 December 2026" and one.values != two.values and one.digest == two.digest
    db.execute("UPDATE tenants SET name = 'Alpha Group' WHERE id = ?", (alpha,))
    assert _record(db, alpha).digest != one.digest
    # Of parts collected on different days, the oldest.
    db.execute("UPDATE runs SET finished_at = '2026-11-20T02:00:00Z' WHERE collector = 'directory_sync'")
    assert _record(db, alpha).values["confirmed"] == "20 November 2026"
    assert _record(db, alpha, ("licences",)).values["confirmed"] == "2 December 2026"


def test_an_emptied_record_names_nobody(db, alpha):
    values = content.emptied("abc123")
    assert set(values) == {f.key for f in content.FIELDS}
    assert {k for k, v in values.items() if v} == {"state", "kept_by", "reference"}
    assert "Alpha" not in content.CLEARED_NAME and values["reference"] == "office-sentry:abc123:emptied"
