"""Data protection: the rules set up in Microsoft Purview, what they amount to in each place, and what is said when
they can't be read.

Purview is simulated with ``responses`` (``tests/purviewdata.py``), through a full seeded collection.
"""

import json

import pytest

from officesentry import data_protection as dp
from officesentry import store
from officesentry.collectors import data_protection as collector
from officesentry.reports import data_reports, rollups
from officesentry.snapshot import TenantSnapshot
from tests import graphdata as gd
from tests import purviewdata as pv
from tests import securitydata as sec
from tests.conftest import login, make_user
from tests.devicedata import days_ago
from tests.seed import seed_tenant

DENIED = (403, {"error": {"code": "Forbidden", "message": "Access denied."}})
BROKEN = (400, {"error": {"code": "BadRequest", "message": "Something went wrong."}})
COMMANDS = {part: command for part, command, *_ in collector.PARTS}


def _seed(db, tenant_id, answers=None, **kw):
    seed_tenant(db, tenant_id, exchange={**gd.EXCHANGE, **(answers or {})}, **kw)


def _report(db, tenant_id):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "data-protection")


def _table(report, title):
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): dict(zip(section.columns, row, strict=True)) for row in section.rows}


def _flags(report, title):
    section = next(s for s in report.sections if s.title == title)
    return {str(row[0]): flag for row, flag in zip(section.rows, section.flags, strict=True)}


def _tiles(report):
    return {t.label: t.value for t in report.tiles}


def _run(db, tenant_id):
    return db.execute(
        "SELECT * FROM runs WHERE tenant_id = ? AND collector = 'data_protection' ORDER BY id DESC", (tenant_id,)
    ).fetchone()


def test_what_each_place_has(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    places = _table(report, "What's protected where")
    assert {k: (v["Data loss rules"], v["How long it's kept"]) for k, v in places.items()} == {
        "Email": ("Stops it", "Kept for 7 years, then deleted"),
        "SharePoint sites": ("Stops it", "Kept forever (some)"),
        "OneDrive": ("Stops it", "Nothing"),
        "Teams messages": ("Testing only", "Nothing"),  # Workload says Teams too, but only the locations count
        "Microsoft 365 groups": ("With SharePoint and email", "Kept for 7 years, then deleted"),
        "Computers": ("Nothing", ""),
        "Copilot": ("Nothing", ""),
    }
    assert places["Email"]["By"] == "Card and passport numbers"  # the policy that is off counts for nothing
    assert "Needs E5" in places["Computers"]["Worth knowing"]
    assert _flags(report, "What's protected where")["Teams messages"] == "medium"
    assert [row["Answer"] for row in _table(report, "In short").values()] == [
        "In email, SharePoint and OneDrive, not fully in Teams messages",
        "Yes, with 2 labels",
        "In email, SharePoint and Microsoft 365 groups, not in OneDrive and Teams messages",
    ]
    assert _tiles(report) == {
        "Places protected": 3,
        "Policies only testing": 1,
        "Labels people can use": 2,
        "Places with nothing kept": 2,
    }


def test_what_the_rules_say(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    report = _report(db, alpha)
    policies = _table(report, "Data loss policies")
    assert policies["Card and passport numbers"]["Covers"] == "Email, SharePoint sites, OneDrive"
    assert policies["Old finance rules"]["State"] == "Off"
    rules = _table(report, "What each data loss rule does")
    assert rules["Shared outside"]["Looks for"] == "Credit Card Number, U.K. Passport Number"
    assert rules["Shared outside"]["When"] == "Shared outside"
    assert rules["Shared outside"]["What it does"].parts == (
        "Blocks people outside",
        "People can override",
        "Tells the person",
        "Alerts an admin",
    )
    # A rule made with Microsoft's rule builder holds its conditions as JSON.
    assert rules["National Insurance numbers"]["Looks for"] == "U.K. National Insurance Number (NINO)"
    assert rules["National Insurance numbers"]["Policy"] == "Staff records"

    labels = _table(report, "Sensitivity labels")
    assert set(labels) == {"Public", "Confidential / Finance only", "Personal"}  # Confidential is only a heading
    assert labels["Confidential / Finance only"]["Encrypts"] == "Yes"
    assert labels["Confidential / Finance only"]["Who can use it"] == "Finance team"
    assert labels["Personal"]["Who can use it"] == "Nobody"
    given = _table(report, "Who is given labels")["Everyone's labels"]
    assert (given["Must choose one"], given["Must say why to lower it"], given["Starts as"]) == ("Yes", "Yes", "Public")
    assert _table(report, "Labels put on automatically")["Label bank details"]["State"] == "Testing only"

    kept = _table(report, "Retention policies")
    assert (kept["Keep email"]["What happens"], kept["Keep email"]["Locked"]) == (
        "Kept for 7 years, then deleted",
        "Yes",
    )
    assert kept["Keep finance files"]["Covers"] == "SharePoint sites (1 chosen)"
    assert _table(report, "Retention labels")["Contract"]["What happens"] == "Kept for 6 years"
    alerts = _table(report, "Alert rules")
    assert alerts["Elevation of Exchange admin privilege"]["Emails"] == "The client's admins"
    assert _flags(report, "Alert rules")["Unusual volume of file deletion"] == "low"


def test_only_read_commands_are_asked(db, two_tenants):
    alpha, _ = two_tenants
    asked = {}

    def answer(command):
        def reply(params):
            asked.setdefault(command, []).append(params)
            return pv.ANSWERS[command]

        return reply

    _seed(db, alpha, {c: answer(c) for c in COMMANDS.values()})
    assert set(asked) == set(COMMANDS.values()) and all(c.startswith("Get-") for c in asked)
    assert asked.pop("Get-RetentionCompliancePolicy")[0] == {"DistributionDetail": True}
    assert all(params == {} for calls in asked.values() for params in calls)


@pytest.mark.parametrize("part", list(COMMANDS))
def test_a_part_that_fails_is_not_shown_as_none(db, two_tenants, part):
    alpha, _ = two_tenants
    _seed(db, alpha, {COMMANDS[part]: BROKEN})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert report.unavailable is None and report.parts[part] == "failed" and "couldn't be read" in report.notice
    tiles, places = _tiles(report), _table(report, "What's protected where")
    if part in ("dlp_policies", "dlp_rules"):
        assert tiles["Places protected"] == "Not known"
        assert places["Email"]["Data loss rules"] == "Not known"
    if part == "dlp_policies":
        assert tiles["Policies only testing"] == "Not known"
    if part in ("labels", "label_policies"):
        assert tiles["Labels people can use"] == "Not known"
    if part == "label_policies":
        assert _table(report, "Sensitivity labels")["Personal"]["Who can use it"] == "Not known"
    if part in ("retention_policies", "retention_rules"):
        assert tiles["Places with nothing kept"] == "Not known"
        assert places["OneDrive"]["How long it's kept"] == "Not known"
    if part == "auto_labels":
        assert places["Email"]["Labelled automatically"] == "Not known"
    if part not in ("auto_labels", "retention_labels", "alert_rules"):
        assert "Not known" in [row["Answer"] for row in _table(report, "In short").values()]
    for section in report.sections:
        assert section.rows or section.empty == "Couldn't be read; see the Data protection rules collection's log."


@pytest.mark.parametrize("part", list(COMMANDS))
def test_a_part_refused_on_its_own_is_not_a_failure_every_night(db, two_tenants, part):
    """What Business Premium answers for automatic labelling: the approval and the role are fine."""
    alpha, _ = two_tenants
    _seed(db, alpha, {COMMANDS[part]: DENIED})
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable is None and report.parts[part] == "not_offered"
    empty = [s.empty for s in report.sections if not s.rows]
    if part == "auto_labels":
        assert not report.notice
        assert _table(report, "What's protected where")["Email"]["Labelled automatically"] == "Not known"
        assert any("doesn't let Office Sentry read this" in e and "needs E5" in e for e in empty)
    else:
        assert "may not include them" in report.notice
    assert not any(e.startswith(("This client has no", "No ", "Nobody")) for e in empty)


def test_nothing_set_up_is_said_plainly(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, dict.fromkeys(COMMANDS.values(), []))
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert _tiles(report) == {
        "Places protected": 0,
        "Policies only testing": 0,
        "Labels people can use": 0,
        "Places with nothing kept": 5,
    }
    assert [row["Answer"] for row in _table(report, "In short").values()] == ["No", "No", "No"]
    empty = {s.title: s.empty for s in report.sections if not s.rows}
    assert empty["Data loss policies"] == "This client has no data loss policies."


def test_refused_waiting_and_never_collected(db, two_tenants, monkeypatch):
    alpha, beta = two_tenants
    assert "haven't been collected" in _report(db, alpha).unavailable
    _seed(db, alpha, dict.fromkeys(COMMANDS.values(), DENIED))
    assert _run(db, alpha)["status"] == "partial"
    assert "Global Reader" in _report(db, alpha).unavailable
    _seed(db, alpha, dict.fromkeys(COMMANDS.values(), BROKEN))
    assert "couldn't read" in _report(db, alpha).unavailable

    monkeypatch.setattr(collector, "awaiting", lambda ctx, *permissions: list(permissions))
    _seed(db, beta)
    assert _run(db, beta)["status"] == "succeeded"  # waiting isn't a failure
    assert "approve" in _report(db, beta).unavailable


def test_open_data_loss_alerts_are_the_ones_security_alerts_counts(db, two_tenants):
    alpha, _ = two_tenants
    more = [
        *sec.ALERTS,
        sec._alert("dlp1", "Card numbers sent outside", "low", "new", "dataLossPrevention", days_ago(1)),
        sec._alert("dlp2", "Card numbers shared", "low", "resolved", "dataLossPrevention", days_ago(3)),
    ]
    _seed(db, alpha, security_kw={"alerts": more})
    caught = _table(_report(db, alpha), "In short")["Has anything been caught?"]
    assert caught["Answer"] == "1 data loss alert still open"
    alerts = data_reports.build(db, store.get_tenant(db, alpha), "security-alerts")
    assert _tiles(alerts)["Data loss prevention"] == 1


def _policy(**more):
    return dp.dlp_policy(pv.dlp_policy(pv.CARDS, "P", **more))


def test_locations_as_microsoft_writes_them():
    everyone = _policy(ExchangeLocation=["All"])["places"]["email"]
    assert everyone == {"all": True, "only": [], "count": 0, "except": []}
    # "All" narrowed to a group isn't everyone, and a place left empty isn't covered.
    some = _policy(ExchangeLocation=pv.ALL, ExchangeSenderMemberOf=[{"DisplayName": "Finance"}])["places"]
    assert some["email"]["only"] == ["Finance"] and not some["email"]["all"] and set(some) == {"email"}
    left_out = _policy(SharePointLocation=pv.ALL, SharePointLocationException=["https://x.sharepoint.com/sites/a"])
    assert left_out["places"]["sharepoint"]["except"] == ["https://x.sharepoint.com/sites/a"]


def test_policy_states():
    states = {m: _policy(mode=m)["state"] for m in ("Enable", "TestWithNotifications", "Disable", "PendingDeletion")}
    assert states == {"Enable": "on", "TestWithNotifications": "testing", "Disable": "off", "PendingDeletion": "off"}


def test_copilot_policies(db, two_tenants):
    alpha, _ = two_tenants
    _seed(
        db,
        alpha,
        {
            "Get-DlpCompliancePolicy": [*pv.DLP_POLICIES, pv.COPILOT_POLICY],
            "Get-DlpComplianceRule": [*pv.DLP_RULES, pv.COPILOT_RULE],
        },
    )
    report = _report(db, alpha)
    assert _table(report, "What's protected where")["Copilot"]["Data loss rules"] == "Stops it"
    rule = _table(report, "What each data loss rule does")["Labelled finance"]
    assert rule["Looks for"] == "Label: Confidential / Finance only"
    assert rule["What it does"] == "Keeps it from Copilot"


def test_an_exception_is_not_what_a_rule_looks_for():
    rule = pv.dlp_rule(
        pv.CARDS,
        "P",
        "R",
        AdvancedRule=json.dumps(
            {
                "Condition": {
                    "Operator": "And",
                    "SubConditions": [
                        {
                            "ConditionName": "ContentContainsSensitiveInformation",
                            "Value": [{"groups": [{"Sensitivetypes": [{"Name": "IBAN"}]}]}],
                        },
                        {
                            "Operator": "Not",
                            "SubConditions": [
                                {
                                    "ConditionName": "ContentContainsSensitiveInformation",
                                    "Value": [{"groups": [{"Sensitivetypes": [{"Name": "Test cards"}]}]}],
                                }
                            ],
                        },
                    ],
                }
            }
        ),
    )
    assert dp.dlp_rule(rule)["kinds"] == ["IBAN"]


@pytest.mark.parametrize(
    ("days", "words"),
    [
        (2555, "7 years"),
        (2557, "7 years"),
        (90, "3 months"),
        (45, "45 days"),
        (1, "1 day"),
        (-1, "forever"),
        (None, ""),
    ],
)
def test_periods(days, words):
    assert dp.period(days) == words


def test_page_downloads_and_all_clients(client, db, two_tenants):
    alpha, beta = two_tenants
    _seed(db, alpha)
    _seed(db, beta, {"Get-DlpCompliancePolicy": BROKEN})
    make_user(db, "admin", "admin")
    login(client, "admin")
    page = client.get(f"/tenants/{alpha}/data/data-protection")
    assert page.status_code == 200 and b"Card and passport numbers" in page.data
    for ext in ("xlsx", "csv"):
        assert client.get(f"/tenants/{alpha}/data/data-protection.{ext}").status_code == 200
    rollup = rollups.build(db, [store.get_tenant(db, t) for t in (alpha, beta)], "data-protection")
    protected = next(c.key for c in rollup.columns if c.label == "Places protected")
    values = {row.tenant["id"]: row.values.get(protected) for row in rollup.rows}
    assert values == {alpha: 3, beta: "Not known"}  # never 0
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    assert dp.covered(snap, dp.EMAIL)[0] == dp.STOPS
