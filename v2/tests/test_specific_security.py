"""The library's security and tenant entries (reports/specific/security.py): the same figures as the reports they come
from, and never "none" for something nobody could read."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from officesentry import deadlines, domain_names, extra_data, store
from officesentry.reports import azure_backup, azure_security, data_reports, registry
from officesentry.reports.specific import ENTRIES, security_tables
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot
from tests import azuredata as az
from tests import domaindata as dd
from tests import securitydata as sec
from tests.devicedata import days_ago
from tests.seed import seed_tenant

OURS = {
    "secure-score",
    "security-alerts",
    "data-protection",
    "domain-names",
    "hybrid",
    "service-health",
    "message-revisions",
    "microsoft-deadlines",
    "tenant-settings",
    "trusted-access",
    "azure-security",
    "azure-backup",
    *(k for k, s in registry.SOURCES.items() if s.builder.__module__ == security_tables.__name__),
}
MOVED = {
    "posts-changed": {"MC1", "MC2"},
    "posts-date-moved": {"MC1"},
    "posts-removed": {"MC3"},
}  # these need two nights
ELSEWHERE = ("trusted-access", "named-locations")  # sign-in's table on our report: test_library_rows.py has its entries
FILTERED = [
    e.key
    for e in ENTRIES.values()
    if e.report in OURS and e.view.reads and e.key not in MOVED and (e.report, e.table) != ELSEWHERE
]


@pytest.fixture
def seeded(db, two_tenants):
    extra_data.told(db, two_tenants[0], [i.key for i in extra_data.offered(db, two_tenants[0])], "priya")
    seed_tenant(db, two_tenants[0])
    return two_tenants


def _report(db, tenant_id, key):
    tenant = store.get_tenant(db, tenant_id)
    return data_reports.build(db, tenant, key, datetime.now(UTC), opens=data_reports.everything)


@pytest.mark.parametrize(
    ("key", "tile"),
    [
        ("alerts-open", "Open alerts"),
        ("alerts-high", "High severity"),
        ("alerts-not-picked-up", "Not picked up"),
        ("alerts-resolved", "Alerts recently resolved"),
        ("incidents-open", "Open security incidents"),
        ("health-incidents", "Open service incidents"),
        ("posts-to-act-on", "Action needed"),
        ("posts-major", "Major changes"),
        ("deadlines-to-check", "To check"),
        ("deadlines-clear", "Nothing to do"),
    ],
)
def test_an_entry_and_its_reports_headline_give_the_same_number(db, seeded, key, tile):
    entry = ENTRIES[key]
    report = _report(db, seeded[0], entry.report)
    said = {t.label: t.value for t in report.tiles}
    assert len(judge(report, entry).rows) == said[tile]


def test_what_counts_as_trouble_is_what_the_reports_count():
    def words(*keys):
        return {w for k in keys for picked in ENTRIES[k].view.filters.values() for w in picked}

    top = {azure_security.MAY[azure_security.facts.FULL], azure_security.MAY[azure_security.facts.ACCESS]}
    assert words("azure-full-control") == top
    assert words("azure-exposed") == set(azure_security.RISKY)
    assert words("azure-servers-no-backup", "azure-servers-backup-trouble") == set(azure_backup.BAD_BACKUP)
    assert words("domain-names-stopped", "domain-names-check-paid") == set(domain_names.PROBLEMS)
    assert words("domain-names-no-date") == set(domain_names.UNDATED)


@pytest.mark.parametrize(
    ("collected", "kind", "keys"),
    [
        (
            "security_alerts",
            "security_alert_status",
            ("alerts-open", "alerts-high", "alerts-resolved", "incidents-open"),
        ),
        (
            "service_health",
            "service_health_status",
            ("health-open", "health-services", "posts-to-act-on", "posts-major"),
        ),
        ("data_protection", "data_protection_status", ("dlp-policies", "labels", "retention-policies", "alert-rules")),
    ],
)
@pytest.mark.parametrize("state", ["failed", "waiting"])
def test_what_could_not_be_read_is_never_none(db, seeded, monkeypatch, collected, kind, keys, state):
    """Every part of the collection failed, or isn't approved yet, so nothing it holds came back."""
    real = TenantSnapshot.objects

    def objects(self, collector, wanted, *args, **kwargs):
        rows = real(self, collector, wanted, *args, **kwargs)
        if collector != collected or rows is None:
            return rows
        return [{**rows[0], "parts": dict.fromkeys(rows[0]["parts"], state)}] if wanted == kind else []

    assert _report(db, seeded[0], ENTRIES[keys[0]].report).sections  # read, before it's broken
    monkeypatch.setattr(TenantSnapshot, "objects", objects)
    for key in keys:
        found = judge(_report(db, seeded[0], ENTRIES[key].report), ENTRIES[key])
        assert not found.known, f"{key} says none"


# -- Every filter, against rows it should find and rows it shouldn't -------------------------------


def _place(*only, leaving_out=()):
    return {"all": not only, "count": len(only), "only": list(only), "except": list(leaving_out)}


def _loss(name, state="on", place=None):
    return {"_id": name, "guid": name, "name": name, "state": state, "places": {"email": place or _place()}}


def _loss_rule(name, policy, on=True, **does):
    return {"_id": name, "name": name, "policy": policy, "policyId": policy, "on": on, "kinds": ["Card"], **does}


def _keep(name, state="on", place=None, locked=False):
    return {**_loss(name, state, place), "placesKnown": True, "locked": locked}


def _keep_rule(policy, action):
    return {"_id": f"{policy} rule", "name": policy, "policyId": policy, "on": True, "action": action, "days": 365}


def _alert(name, days, **more):
    return {"_id": name, "title": name, "severity": "low", "status": "new", "created": days_ago(days), **more}


def _role(name, **more):
    at = {"_id": name, "who": "u2", "sort": "User", "subscription": az.LIVE, "level": "change", "role": name}
    return {**at, **more}


def _address(name, **more):
    return {"_id": name, "address": name, "on": "server", "onName": name, "subscription": az.LIVE, **more}


def _control(name, score):
    return {"_id": name, "controlName": name, "controlCategory": "Apps", "score": score}


def _profile(name, impact, effort, *threats, tier="Core", marked=None):
    profile = {"_id": name, "title": name, "maxScore": 5, "userImpact": impact, "implementationCost": effort}
    return {**profile, "threats": list(threats), "tier": tier, "marked": marked}


def _mark(state, days, by="u1"):
    return {"state": state, "by": by, "when": days_ago(days)}


def _seen(name, days=3, **more):
    """An alert read since its investigation, methods and names have been kept."""
    kept = dict.fromkeys(("investigation", "firstActivity", "threat", "family", "actor", "detector"))
    return _alert(name, days, **{**kept, "techniques": [], **more})


MADE_UP = {
    ("secure_score", "secure_score_control"): [
        _control("Easy", 0),
        _control("Noticed", 2),
        _control("Dropped", 1),
        _control("Finished", 5),
    ],
    ("secure_score", "secure_score_control_profile"): [
        _profile("Easy", "Low", "Low", "Account breach", "Password cracking", "Malicious Insider"),
        _profile("Noticed", "High", "Low", "Account Breach", "Data Exfiltration", marked=_mark("Ignored", 10)),
        _profile("Dropped", "Low", "High", "Data Deletion", "Elevation of Privilege", tier="Defense In Depth"),
        _profile("Finished", "Low", "Low", "Account breach", marked=_mark("thirdParty", 500)),
    ],
    ("secure_score", "secure_score_average"): [
        {
            "_id": "AllTenants",
            "basis": "AllTenants",
            "apps": 40,
            "appsMax": 100,
            "identity": 41.66,
            "identityMax": 60.98,
        },
        {
            "_id": "TotalSeats",
            "basis": "TotalSeats",
            "from": "1",
            "to": "100",
            "apps": 45.0,
            "appsMax": 60.0,
            "identity": 1.0,
            "identityMax": 100.0,
        },
    ],
    ("secure_score", "secure_score_control_past"): [
        {"_id": name, "controlName": name, "score": score, "date": days_ago(30)[:10]}
        for name, score in (("Noticed", 1), ("Dropped", 3), ("Easy", 0), ("Gone", 2))
    ],
    ("conditional_access", "named_location"): [{"_id": "loc-used", "name": "In a policy", "kind": "ip"}],
    ("conditional_access", "ca_policy"): [
        {"_id": "uses", "displayName": "Uses a place", "conditions": {"locations": {"includeLocations": ["loc-used"]}}}
    ],
    ("security_alerts", "security_alert"): [
        _alert("Six weeks old", 42, users=["ann@x.com"], devices=["NOT-OURS"]),
        _alert("Six weeks old", 9, users=["ann@x.com"], devices=["not-ours"], incident="901"),
        _alert("Took a month", 33, status="resolved", resolved=days_ago(2)),
        _alert("Shared a file", 2, users=["ann@x.com", "dlp@x.com"], source="dataLossPrevention"),
        _alert("Really was one", 3, status="resolved", classification="truePositive", determination="phishing"),
        _alert("Wasn't one", 3, status="resolved", classification="falsePositive"),
        _alert("Nobody said", 3, status="resolved", classification="unknown"),
        _seen(
            "Asks first", investigation="pendingApproval", users=["ann@x.com"], techniques=["T1566.002", "T1566.001"]
        ),
        _seen("Gave up", investigation="innerFailure", users=["bob@x.com"], techniques=["T1566"], actor="Storm-1"),
        _seen("Old system", investigation="unsupportedOs", status="resolved", techniques=["T9999"], threat="Emotet"),
        _seen("Sorted", investigation="successfullyRemediated", firstActivity=days_ago(5), family="Emotet"),
        _seen("Quick", firstActivity=days_ago(3)),
        _seen("Leaver", source="microsoftInsiderRiskManagement", techniques=["T1530"], investigation="running"),
    ],
    ("security_alerts", "security_incident"): [
        {"_id": "900", "name": "Six weeks old", "severity": "low", "status": "active", "created": days_ago(42)},
        {"_id": "902", "name": "Do it now", "severity": "low", "status": "active", "priority": 86},
        {"_id": "903", "name": "Not so bad", "severity": "low", "status": "inProgress", "priority": 85},
        {"_id": "904", "name": "No score", "severity": "low", "status": "active", "priority": None},
        {"_id": "905", "name": "Was bad", "severity": "low", "status": "resolved", "priority": 99},
        {"_id": "901", "name": "Over", "severity": "low", "status": "resolved", "classification": "truePositive"},
    ],
    ("service_health", "service_message"): [
        {"_id": "MC90", "title": "Late", "actBy": days_ago(3), "start": days_ago(50), "tags": ["Retirement"]},
        {"_id": "MC91", "title": "New look", "start": days_ago(5), "tags": ["User impact"]},
    ],
    ("secure_score", "secure_score_daily"): [
        {"_id": f"d{n}", "date": days_ago(n)[:10], "currentScore": score, "maxScore": 100}
        for n, score in ((300, 50), (299, 40), (298, 45))
    ],
    ("service_health", "service_issue"): [
        {"_id": "EX1", "title": "Slow", "classification": "advisory", "start": days_ago(42), "resolved": False},
        {"_id": "EX2", "title": "Slow", "classification": "advisory", "start": days_ago(9), "resolved": True},
    ],
    ("data_protection", "dlp_policy"): [
        _loss("Only warns"),
        _loss("Blocks"),
        _loss("Off", "off"),
        _loss("All but one", place=_place(leaving_out=["boss@x.com"])),
        _loss("Three people", place=_place("a@x.com", "b@x.com", "c@x.com")),
    ],
    ("data_protection", "dlp_rule"): [
        _loss_rule("Warning", "Only warns", tells=True),
        _loss_rule("Silent", "Only warns"),
        _loss_rule("Idle", "Off", kinds=["Passport"], tells=True),
        _loss_rule("Blocking", "Blocks", blocks="outside", tells=True),
        _loss_rule("Switched off", "Blocks", on=False, alerts=True),
        _loss_rule("From Copilot", "Blocks", blocksCopilot=True, alerts=True),
    ],
    ("data_protection", "sensitivity_label"): [
        {"_id": "old", "guid": "old", "name": "Retired", "on": False, "encrypts": False},
        {"_id": "unused", "guid": "unused", "name": "Unused", "on": True, "encrypts": False},
    ],
    ("data_protection", "retention_policy"): [
        _keep("Off", "off"),
        _keep("All but one", place=_place(leaving_out=["boss@x.com"])),
        _keep("Three people", place=_place("a@x.com", "b@x.com", "c@x.com")),
    ],
    ("data_protection", "retention_rule"): [
        _keep_rule("All but one", "keep"),
        _keep_rule("Three people", "delete"),
        {**_keep_rule("All but one", "keep"), "publishes": "Given out"},
    ],
    ("data_protection", "retention_label"): [
        {"_id": "given", "name": "Given out", "action": "keep", "days": 365, "record": False},
        {"_id": "plain", "name": "Keep a year", "action": "keep", "days": 365, "record": False},
    ],
    ("data_protection", "alert_rule"): [
        {"_id": "quiet", "name": "Quiet", "on": True, "severity": "low", "tells": []},
        {"_id": "to", "name": "To a few", "on": True, "tells": ["bob@x.com", "gone@x.com", "ann@x.com"]},
    ],
    ("directory_sync", "domain"): [
        {"_id": "half.example", "authenticationType": "Managed", "isVerified": False, "supportedServices": ["Email"]},
        {"_id": "adfs.example", "authenticationType": "Federated", "isVerified": True, "supportedServices": ["Email"]},
    ],
    ("users", "user"): [{"_id": "pim", "userPrincipalName": "pim@x.com", "userType": "Member", "accountEnabled": True}],
    ("azure_security", "azure_role"): [
        _role("Made here", custom=True),
        _role("Runs out", ends=days_ago(-20)),
        _role("Switched on", who="pim", eligible=True),
    ],
    ("azure_security", "azure_address"): [_address("20.9.9.9", guard="none", open={"TCP": [[0, 65535]]})],
    ("azure_estate", "azure_vault"): [{"_id": "locked", "name": "locked", "immutable": "Locked", "softDelete": True}],
    ("azure_estate", "azure_server"): [
        {
            "_id": "restart-1",
            "name": "restart-1",
            "subscription": az.LIVE,
            "looked": True,
            "checked": az.ago(1),
            "checkStatus": "Succeeded",
            "missingSecurity": 0,
            "missingOther": 0,
            "restart": True,
        }
    ],
}
# What each has to find among them, by the first column. Every other filter has rows on both sides in the test tenant.
FINDS = {
    "alert-people-admins": {"ann@x.com"},
    "alert-items-repeated": {"login.pay-secure.example"},
    "alert-items-to-do": {"files.pay-secure.example", sec.HASH, sec.ATTACKERS_ADDRESS},
    "alert-items-apps": {"Mail Backup Pro"},
    "alert-people-again": {"ann@x.com"},
    "alert-devices-again": {"NOT-OURS"},
    "alert-devices-unmanaged": {"NOT-OURS"},
    "alerts-time-slow": {"Took a month"},
    "incidents-closed": {"Over"},
    "score-controls-done": {"Finished"},
    "score-controls-extra": {"Dropped"},
    "score-threat-accounts": {"Easy", "Noticed"},
    "score-threat-data": {"Noticed"},
    "score-threat-passwords": {"Easy"},
    "score-threat-insider": {"Easy"},
    "score-threat-deletion": {"Dropped"},
    "score-threat-admin": {"Dropped"},
    "score-behind": {"Apps"},
    "score-marked-ignored": {"Noticed"},
    "score-marked-elsewhere": {"Finished"},
    "score-marked-old": {"Finished"},
    "alerts-fix-waiting": {"Asks first"},
    "alerts-fix-failed": {"Gave up"},
    "alerts-not-investigated": {"Old system"},
    "alerts-fixed": {"Sorted"},
    "alerts-delay-day": {"Sorted"},
    "attack-methods-open": {"Phishing"},
    "attack-methods-people": {"Phishing"},
    "named-attackers": {"Storm-1"},
    "named-threats-open": {"Storm-1", "Emotet"},
    "incidents-by-priority": {"Do it now", "Not so bad", "No score"},
    "incidents-top-priority": {"Do it now"},
    "dlp-kinds-idle": {"Passport"},
    "retention-labels-unused": {"Keep a year"},
    "microsoft-contacts-left": {"eve@x.com"},
    "microsoft-contacts-elsewhere": {"support@it-company.example"},
    "contact-details-missing": {"Privacy statement", "Security phone number"},
    "privacy-contact": {"Privacy contact", "Privacy statement"},
    "alert-recipients-blocked": {"bob@x.com"},
    "alert-recipients-others": {"gone@x.com"},
    "domain-people-none": {"half.example"},
    "posts-late": {"MC90"},
    "posts-retiring": {"MC90"},
    "posts-people-notice": {"MC91"},
    "score-quick-wins": {"Easy"},
    "score-people-notice": {"Noticed"},
    "score-half-done": {"Noticed", "Dropped"},
    "score-lost": {"Dropped"},
    "score-gained": {"Noticed"},
    "score-microsoft-changed": {"Gone"},
    "deadlines-passed": {"Went last week"},
    "deadlines-to-check": {"Look at it"},
    "azure-switched-on": {"pim@x.com"},
    "azure-roles-custom": {"bob@x.com"},
    "alerts-old": {"Six weeks old"},
    "alerts-real": {"Really was one"},
    "alerts-false": {"Wasn't one"},
    "alerts-no-outcome": {"Nobody said"},
    "incidents-old": {"Six weeks old"},
    "health-long": {"EX1"},
    "dlp-policies-block-nothing": {"Only warns"},
    "dlp-policies-some-left-out": {"All but one"},
    "dlp-policies-only-chosen": {"Three people"},
    "dlp-rules-only-watch": {"Warning", "Silent", "Idle"},
    "dlp-rules-tell-nobody": {"Silent"},
    "dlp-rules-off": {"Switched off"},
    "dlp-rules-copilot": {"From Copilot"},
    "labels-off": {"Retired"},
    "labels-nobody-has": {"Unused"},
    "retention-off": {"Off"},
    "retention-some-left-out": {"All but one"},
    "retention-only-chosen": {"Three people"},
    "retention-that-deletes": {"Three people"},
    "alert-rules-email-nobody": {"Quiet"},
    "m365-domains-unverified": {"half.example"},
    "m365-domains-federated": {"adfs.example"},
    "azure-no-rules": {"20.9.9.9"},
    "azure-servers-restart": {"restart-1"},
}


@pytest.fixture
def made_up(db, seeded, monkeypatch):
    """The test tenant with Azure on, and the rows above beside its own."""
    alpha, _ = seeded
    az.switched_on(db, alpha)
    az.collect(db, alpha)
    monkeypatch.setitem(MADE_UP, (domain_names.COLLECTOR, domain_names.KIND), _names())
    dd.switch_on(db)
    dd.store_rows(db, alpha, {})
    check = deadlines.check
    monkeypatch.setattr(deadlines, "check", lambda *a, **k: [*check(*a, **k), *_deadlines()])
    real = TenantSnapshot.objects

    def objects(self, collector, kind):
        extra = MADE_UP.get((collector, kind), [])
        return [*(real(self, collector, kind) or []), *({"_kind": kind, **r} for r in extra)] or real(
            self, collector, kind
        )

    monkeypatch.setattr(TenantSnapshot, "objects", objects)
    return alpha


ANN = deadlines.Affected("ann@x.com", "Person", "Because")


def _deadlines():
    today = datetime.now(UTC).date()
    for title, days, state in (("Went last week", -7, deadlines.AFFECTED), ("Look at it", 200, deadlines.CHECK)):
        what = deadlines.Deadline(title, title, today + timedelta(days=days), "It stops.", "Move.", "https://x", None)
        yield deadlines.Result(what, deadlines.Match(state, "1 person", (ANN,)))


def _names():
    rows = {
        "fine.example": dd.row("fine.example"),
        "soon.example": dd.row("soon.example", ends=40),
        "late.example": dd.row("late.example", ends=-5),
        "undated.example": dd.row("undated.example", ends=None),
        "moved.example": {**dd.row("moved.example"), "nameServersChanged": days_ago(5)[:10]},
        "unpaid.example": dd.row("unpaid.example", status=("auto renew period",)),
    }
    return [{"_id": name, **row} for name, row in rows.items()]


def test_every_filter_finds_some_rows_and_leaves_some(db, made_up):
    built, wrong = {}, {}
    for e in map(ENTRIES.get, FILTERED):
        report = built.get(e.report) or built.setdefault(e.report, _report(db, made_up, e.report))
        found = judge(report, e)
        if found.problem or not 0 < len(found.rows) < len(found.section.rows):
            wrong[e.key] = found.problem or f"{len(found.rows)} of {len(found.section.rows)}"
        elif missed := FINDS.get(e.key, set()) - (names := {str(found.section.rows[r][0]) for r in found.rows}):
            wrong[e.key] = f"missed {missed}, found {names}"
    assert not wrong, "\n".join(f"{k}: {v}" for k, v in wrong.items())


def test_a_person_is_counted_for_attacks_not_for_what_staff_did(db, made_up):
    """Data loss and insider risk alerts are about conduct, so nobody is listed or counted for one."""
    rows = {r[0]: r for r in _report(db, made_up, "alert-people").sections[0].rows}
    assert "dlp@x.com" not in rows
    assert rows["ann@x.com"][1:3] == [4, 4]  # the seeded one and three made up here


def test_incidents_come_in_microsofts_order(db, made_up):
    found = judge(_report(db, made_up, "incident-contents"), ENTRIES["incidents-by-priority"])
    assert [found.section.rows[r][0] for r in found.rows][:3] == [
        "Phishing involving one user",  # 91
        "Do it now",  # 86
        "Not so bad",  # 85
    ]


def test_one_way_in_is_counted_once_for_each_alert(db, made_up):
    ways = {r[1]: r for r in _report(db, made_up, "alert-causes").sections[2].rows}
    assert ways["T1566"][:5] == ["Phishing", "T1566", 4, 3, 3]  # one of the four alerts shows two kinds of it
    assert ways["T9999"][0] == "Another method"
    assert "T1530" not in ways  # about a leaver's own conduct, so it isn't an attack


def test_an_alert_from_before_the_details_were_kept_is_never_a_none(db, seeded, monkeypatch):
    """A daytime read only brings what changed, so the rest stay as they were until the night."""
    real = TenantSnapshot.objects
    held = [_alert("Read before", 3)]
    monkeypatch.setattr(
        TenantSnapshot, "objects", lambda self, c, kind: held if kind == "security_alert" else real(self, c, kind)
    )
    keys = ("alerts-investigated", "alerts-fix-waiting", "alerts-delay-day", "attack-methods", "named-attackers")
    for new in ([], [_seen("Read since")]):
        held += new
        report = _report(db, seeded[0], "alert-causes")
        for key in keys:
            assert not judge(report, ENTRIES[key]).known, (key, new)
    del held[0]
    report = _report(db, seeded[0], "alert-causes")
    assert judge(report, ENTRIES["alerts-fix-waiting"]).known
    assert not judge(report, ENTRIES["alerts-delay-day"]).known  # it doesn't say when it started


def test_controls_from_before_the_details_were_kept_are_never_a_none(db, seeded, monkeypatch):
    real = TenantSnapshot.objects

    def objects(self, collector, kind):
        rows = real(self, collector, kind)
        if kind == "secure_score_average":
            return []
        if kind != "secure_score_control_profile":
            return rows
        return [{k: v for k, v in p.items() if k not in ("threats", "tier", "actionUrl", "marked")} for p in rows]

    monkeypatch.setattr(TenantSnapshot, "objects", objects)
    keys = ("score-threats", "score-threat-accounts", "score-controls-extra", "score-compared", "score-behind")
    for key in (*keys, "score-marked", "score-marked-ignored"):
        assert not judge(_report(db, seeded[0], ENTRIES[key].report), ENTRIES[key]).known, key


def test_a_mark_says_who_made_it(db, made_up):
    rows = {r[0]: r for r in _report(db, made_up, "score-marks").sections[0].rows}
    assert rows["Noticed"][2:5] == ["Ignored", 5, "ann@x.com"]


def test_what_a_source_shows_needs_everything_its_rows_are_from():
    needs = {k: set(s.needs) for k, s in registry.SOURCES.items() if k in OURS}
    assert needs["alert-people"] == needs["alert-recipients"] == {"reports.tenant", "reports.identity"}
    assert needs["alert-devices"] == {"reports.tenant", "reports.devices"}
    for key, held in needs.items():
        reads = registry.SOURCES[key].collectors
        assert "users" not in reads or "reports.identity" in held, key
        assert "devices" not in reads or key == "deadline-people" or "reports.devices" in held, key


def test_nothing_read_is_never_an_empty_table(db, two_tenants):
    for key in OURS & registry.SOURCES.keys():
        report = _report(db, two_tenants[0], key)
        assert report.unavailable, key


def _contacts(monkeypatch, org, gone=(), **rows):
    """The seeded client with these contacts, extra rows of a kind, and what these data sources read missing."""
    real, read = TenantSnapshot.objects, TenantSnapshot.has

    def objects(self, collector, kind, *args, **kwargs):
        if collector in gone:
            return None
        if kind == "organization":
            return [{"_id": "t", "verifiedDomains": [{"name": "X.com"}], **org}]
        return [*(real(self, collector, kind, *args, **kwargs) or []), *rows.get(kind, ())]

    monkeypatch.setattr(TenantSnapshot, "objects", objects)
    monkeypatch.setattr(TenantSnapshot, "has", lambda self, c: c not in gone and read(self, c))


WHOSE = {
    "ann@x.com": "Somebody here",
    "ANN@x.com ": "Somebody here",
    "blocked@x.com": "Blocked account",
    "shared@x.com": "Shared mailbox",  # its account is blocked by design
    "staff@x.com": "Group",
    "eve@x.com": "Deleted account",
    "back@x.com": "Somebody here",  # somebody new has a deleted account's address
    "left@x.com": "Deleted account",  # only by the name it signed in with
    "never@x.com": "Nobody found",
    "support@msp.example": "Another company",
}
ROWS = {
    "user": [
        {"_id": "b", "userPrincipalName": "blocked@x.com", "mail": None, "accountEnabled": False},
        {"_id": "s", "userPrincipalName": "shared@x.com", "mail": "shared@x.com", "accountEnabled": False},
        {"_id": "n", "userPrincipalName": "back@x.com", "mail": "back@x.com", "accountEnabled": True},
    ],
    "mailbox": [{"_id": "s", "PrimarySmtpAddress": "Shared@x.com", "RecipientTypeDetails": "SharedMailbox"}],
    "group": [{"_id": "g", "mail": "staff@x.com"}],
    "deleted_user": [
        {"_id": "d1", "mail": "back@x.com", "userPrincipalName": "f" * 32 + "back@x.com"},
        {"_id": "d2", "mail": None, "userPrincipalName": "0123456789abcdef0123456789ABCDEF" + "left@x.com"},
    ],
}


@pytest.mark.parametrize(("address", "whose"), WHOSE.items())
def test_whose_each_address_microsoft_has_is(db, seeded, monkeypatch, address, whose):
    _contacts(monkeypatch, {"technicalNotificationMails": [address]}, **ROWS)
    report = _report(db, seeded[0], "microsoft-contacts")
    ((shown, state, uses),) = report.sections[0].rows
    assert any("aliases" in note for note in report.notes) == (whose == "Nobody found")
    assert (shown, state, uses) == (address.strip(), whose, "Technical contact")


@pytest.mark.parametrize("gone", ["users", "mailboxes", "groups", "deleted_items"])
def test_nobody_is_said_to_have_left_before_everybody_was_read(db, seeded, monkeypatch, gone):
    _contacts(monkeypatch, {"technicalNotificationMails": ["never@x.com"]}, gone=(gone,))
    report = _report(db, seeded[0], "microsoft-contacts")
    assert report.sections[0].rows[0][1] == "Not known"
    found = judge(report, ENTRIES["microsoft-contacts-left"])
    assert not found.rows and not found.known


def test_one_address_for_everything_is_one_row(db, seeded, monkeypatch):
    org = {"technicalNotificationMails": ["a@b.example"], "securityComplianceNotificationMails": ["A@b.example"]}
    _contacts(monkeypatch, org | {"privacyProfile": {"contactEmail": "a@b.example"}})
    ((address, _, uses),) = _report(db, seeded[0], "microsoft-contacts").sections[0].rows
    assert (address, uses.count("contact")) == ("a@b.example", 3)


def test_a_contact_microsoft_did_not_send_is_not_known_and_an_empty_one_is_not_filled_in(db, seeded, monkeypatch):
    _contacts(monkeypatch, {"technicalNotificationMails": [], "securityPhoneSet": None, "privacyProfile": None})
    report = _report(db, seeded[0], "microsoft-contacts")
    assert {r[0]: r[1] for r in report.sections[1].rows} == {
        "Technical contact": "No",
        "Security contact": "Not known",
        "Security phone number": "Not known",
        "Privacy contact": "No",
        "Privacy statement": "No",
    }
    assert not judge(report, ENTRIES["microsoft-contacts"]).known  # no address, but one part wasn't read


def test_contacts_from_before_they_were_kept_are_not_none(db, seeded, monkeypatch):
    _contacts(monkeypatch, {})
    assert "next collection" in _report(db, seeded[0], "microsoft-contacts").unavailable


def test_posts_that_moved_and_went(db, two_tenants):
    alpha, _ = two_tenants
    dated = {"title": "Moved", "actBy": "2027-01-01"}
    nights = (
        {"MC1": dated, "MC2": {"title": "Renamed"}, "MC3": {"title": "Taken down"}},
        {"MC1": {**dated, "actBy": "2027-02-01"}, "MC2": {"title": "New name"}},
    )
    for posts in nights:
        run = store.enqueue_run(db, alpha, "service_health")
        store.add_objects(db, run, "service_health_status", [("status", {"parts": {"messages": "read"}})])
        store.add_objects(db, run, "service_message", list(posts.items()))
        store.finish_run(db, run, "succeeded")
    report = _report(db, alpha, "message-revisions")
    for key, ids in MOVED.items():
        found = judge(report, ENTRIES[key])
        assert {str(found.section.rows[r][1]) for r in found.rows} == ids, key


@pytest.mark.parametrize(
    ("server", "company"),
    [
        ("ada.ns.cloudflare.com", "cloudflare"),
        ("ns-1536.awsdns-00.co.uk", "awsdns"),
        ("ns-12.awsdns-01.com", "awsdns"),
        ("ns1-07.azure-dns.com", "azure-dns"),
        ("ns1.dns.example", "dns"),
        ("localhost", "localhost"),
    ],
)
def test_one_company_is_one_line_however_many_name_servers_it_has(server, company):
    assert security_tables._who_runs(server) == company


def test_who_and_what_alerts_name_is_for_staff_and_never_emailed():
    for key in ("alert-people", "alert-devices", "incident-contents", "alert-causes", "alert-items"):
        source = registry.source_of(key)
        assert source.staff_only and not source.sent, key
