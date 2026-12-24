"""What email protection stopped: threats caught per day and how, dangerous links people clicked, settings weaker
than Microsoft's presets and what's allowed past the filter, and that nothing missing ever reads as nought.

Exchange is simulated with ``responses`` (``tests/emailthreatsdata.py``), through a full seeded collection.
"""

import json
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.collectors import email_threats as collector
from officesentry.reports import data_reports, month_changes, rollups, views
from officesentry.snapshot import TenantSnapshot
from tests import emailthreatsdata as etd
from tests import graphdata as gd
from tests import mailprotectiondata as mpd
from tests import seed
from tests.seed import seed_tenant
from tests.test_collectors import SKUS

DENIED = (403, {"error": {"code": "Forbidden", "message": "Access denied."}})
BROKEN = (400, {"error": {"code": "BadRequest", "message": "Something went wrong."}})
PREMIUM = [
    {
        **SKUS[0],
        "servicePlans": [
            *SKUS[0]["servicePlans"],
            {"servicePlanName": "ATP_ENTERPRISE", "provisioningStatus": "Success"},
        ],
    }
]
CMDLETS = tuple(etd.EXCHANGE)
KINDS = ("threat_day", "link_click", "link_total", "policy_gap", "filter_allow", "email_threats_status")


def _seed(db, tenant_id, *, defender=True, **answers):
    """Collect everything; ``answers`` replaces a cmdlet's answer, named without its ``Get-``."""
    mine = {f"Get-{name}": answer for name, answer in answers.items()}
    more = {"skus": PREMIUM} if defender else {}
    seed_tenant(db, tenant_id, exchange={**gd.EXCHANGE, **mpd.DEFENDER, **etd.EXCHANGE, **mine}, **more)


def _run(db, tenant_id):
    return store.latest_run(db, tenant_id, "email_threats")


def _report(db, tenant_id, now=None):
    return data_reports.build(db, store.get_tenant(db, tenant_id), "email-threats", now=now or datetime.now(UTC))


def _section(report, title):
    return next(s for s in report.sections if s.title == title)


def _table(report, title):
    section = _section(report, title)
    return [dict(zip(section.columns, row, strict=True)) for row in section.rows]


def _tiles(report):
    return {t.label: t.value for t in report.tiles}


def _tones(report):
    return {t.label: t.tone for t in report.tiles}


def _calls(db, tenant_id, cmdlet):
    row = db.execute(
        "SELECT calls FROM run_requests WHERE run_id = ? AND endpoint = ?",
        (_run(db, tenant_id)["id"], f"Exchange {cmdlet}"),
    ).fetchone()
    return row["calls"] if row else 0


def test_what_was_caught_and_how(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    assert _run(db, alpha)["status"] == "succeeded"
    report = _report(db, alpha)
    assert report.unavailable is None and not report.notice and not report.notes
    assert _tiles(report) == {
        "Phishing caught": 10,
        "Malware caught": 2,
        "Spam caught": 12,
        "Blocked links possibly opened": 1,
        "Settings below Standard": 1,
        "Allowed past the filter": 3,
    }
    how = {r["Caught by"]: (r["All"], r["Part of"]) for r in _table(report, "How it was caught")}
    assert how == {
        "Advanced filter": (7, "Built in"),
        "Bulk": (7, "Built in"),
        "Spoof external domain": (3, "Built in"),
        "File detonation": (2, "Defender for Office 365"),
        "URL detonation": (4, "Defender for Office 365"),
        "Something New": (1, ""),  # not known yet, so nothing is claimed about it
    }
    assert "6 messages were caught by Defender for Office 365" in _section(report, "How it was caught").intro
    # The tables add up to the figures above them.
    for title in ("How it was caught", "Where it was going"):
        rows = _table(report, title)
        assert [sum(r[c] for r in rows) for c in ("Phishing", "Malware", "Spam")] == [10, 2, 12]
    assert "<svg" in report.chart


def test_dangerous_clicks_and_microsofts_totals(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    report = _report(db, alpha)
    clicks = _table(report, "Dangerous links clicked")
    assert [(c["Person"], c["What happened"], c["Link to"], c["Clicked in"]) for c in clicks] == [
        ("bob@x.com", "Blocked, but may have gone on", "login.phish.example", "Email"),
        ("ann@x.com", "Went on before the check finished", "slow.example", "Teams"),
        ("ann@x.com", "Blocked", "login.phish.example", "Email"),
    ]
    assert _section(report, "Dangerous links clicked").flags == ["high", "low", None]
    assert _tones(report)["Blocked links possibly opened"] == "bad"
    tile = next(t for t in report.tiles if t.label == "Blocked links possibly opened")
    assert tile.foot == "1 more blocked in the 7 days read so far"  # not "in the last 90 days"
    links = {r["What happened"]: (r["Messages"], r["People"]) for r in _table(report, "All link clicks")}
    assert links == {"Opened, judged safe": (210, 9), "Blocked": (4, 3), "Blocked, but may have gone on": (1, 1)}


def test_settings_below_the_presets(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    rows = _table(_report(db, alpha), "Weaker than Microsoft recommends")
    assert [(r["Setting"], r["Now"], r["Standard"], r["Strict"], r["Applies to"]) for r in rows] == [
        ("High confidence spam detection action", "Junk folder", "Quarantine", "Quarantine", "12 people or domains"),
        ("Track user clicks", "Off", "On", "On", "Nobody"),  # its policy applies to nobody, so it isn't counted
        ("Phishing email threshold", "1", "Met", "4", "12 people or domains"),
    ]
    assert _section(_report(db, alpha), "Weaker than Microsoft recommends").flags == ["medium", None, None]


def test_a_preset_covering_everyone_makes_weaker_policies_a_side_note(db, two_tenants):
    alpha, _ = two_tenants
    preset = [{"Name": "Standard Preset Security Policy", "State": "Enabled", "Priority": 0}]
    _seed(db, alpha, EOPProtectionPolicyRule=preset, ATPProtectionPolicyRule=preset)
    report = _report(db, alpha)
    section = _section(report, "Weaker than Microsoft recommends")
    assert "covers everyone" in section.intro and section.flags[0] == "low"
    # The figure still opens the settings it counted, and only those.
    tile = next(t for t in report.tiles if t.label == "Settings below Standard")
    view, _ = views.rows_view(report, tile.rows)
    table = views.table_view(report, report.sections.index(section), view, "/r")
    assert tile.value == len(table.rows) == 1
    assert _tones(report)["Settings below Standard"] is None


def test_what_no_preset_sets_is_said_apart(db, two_tenants):
    """DKIM and Outlook's external tag are compared too, but no preset turns them on. Microsoft signs mail from
    onmicrosoft.com addresses itself, so DKIM being off there isn't a gap."""
    alpha, _ = two_tenants
    preset = [{"Name": "Standard Preset Security Policy", "State": "Enabled", "Priority": 0}]
    gaps = [
        etd.gap("Dkim Signing Config", "x.onmicrosoft.com", "DKIMSetup", "False", "True", "Domain", "Set up DKIM"),
        etd.gap("Dkim Signing Config", "x.com", "DKIMSetup", "False", "True", "Domain", "Set up DKIM"),
        etd.gap("Outlook", "Tag", "EnableOutlookExternalTags", "False", "True", "user", "External tag in Outlook"),
    ]
    _seed(
        db,
        alpha,
        EOPProtectionPolicyRule=preset,
        ATPProtectionPolicyRule=preset,
        ConfigAnalyzerPolicyRecommendation=etd.settings(gaps, gaps),
    )
    report = _report(db, alpha)
    rows = _table(report, "Weaker than Microsoft recommends")
    assert [(r["Setting"], r["Policy"], r["Kind"], r["Applies to"]) for r in rows] == [
        ("Set up DKIM", "x.com", "DKIM", "This domain"),
        ("External tag in Outlook", "Tag", "Outlook", "Everyone"),
    ]
    assert rows[0]["Microsoft's name"] == "DKIMSetup"
    section = _section(report, "Weaker than Microsoft recommends")
    assert section.flags == ["low", "low"] and "doesn't set DKIM or Outlook's external tag" in section.intro
    tile = next(t for t in report.tiles if t.label == "Settings below Standard")
    assert (tile.value, tile.foot, tile.tone) == (2, "Not part of a preset", "warn")
    assert TenantSnapshot(db, store.get_tenant(db, alpha)).metric("email_threats.below_standard") == 2


def test_what_is_allowed_past_the_filter(db, two_tenants):
    alpha, _ = two_tenants
    entries = [*etd.LISTS["Sender"], etd.entry("gmail.com"), etd.entry("*.x.com"), etd.entry("boss@old.example")]
    _seed(db, alpha, TenantAllowBlockListItems=etd.lists(Sender=entries, Url=etd.LISTS["Url"]))
    report = _report(db, alpha)
    section = _section(report, "Allowed past the filter")
    rows = _table(report, "Allowed past the filter")
    assert [(r["Allowed"], r["Kind"], f) for r, f in zip(rows, section.flags, strict=True)] == [
        ("*.x.com", "Sender", "high"),  # the client's own domain
        ("gmail.com", "Sender", "high"),
        ("boss@old.example", "Sender", "medium"),
        ("partner.example", "Sender", "medium"),
        ("invoices@supplier.example", "Sender", "low"),
        ("newsletter.example/offers", "Link", "low"),
    ]  # the one that ended two days ago isn't listed
    assert {r["Allowed"]: r["Ends"] for r in rows}["newsletter.example/offers"] == "45 days after last use"
    tile = next(t for t in report.tiles if t.label == "Allowed past the filter")
    assert (tile.value, tile.tone, tile.foot) == (6, "bad", "2 entries blocked")


def test_threats_sent_from_the_client_lead_the_page(db, two_tenants):
    alpha, _ = two_tenants
    sent = [
        etd.threat(2, "Advanced filter", "Phish", 4, "Outbound"),
        etd.threat(2, "General filter", "Spam", 9, "IntraOrg"),
    ]
    _seed(db, alpha, MailTrafficATPReport=etd.threats(etd.THREATS + sent))
    report = _report(db, alpha)
    assert report.notice.startswith("4 messages caught as phishing or malware were sent from this client")
    where = _section(report, "Where it was going")
    assert dict(zip([r[0] for r in where.rows], where.flags, strict=True)) == {
        "Coming in": None,
        "Between people here": None,
        "Going out": "medium",
    }


def test_never_keeps_links_messages_senders_or_ordinary_clicks(db, two_tenants):
    alpha, _ = two_tenants
    odd = {**etd.click(2.5, "ann@x.com", "Blocked"), "UrlDomain": "https://user:pw@odd.example/path/private-token?x=1"}
    _seed(db, alpha, SafeLinksDetailReport=etd.clicks([*etd.CLICKS, odd]))
    run = _run(db, alpha)["id"]
    stored = json.dumps([store.run_objects(db, run, kind) for kind in KINDS])
    assert "odd.example" in stored
    for secret in (
        "private-token",
        "reset",
        "secret-message",
        "bank@phish.example",
        "holiday-plans",
        "dc6ebe31",
        "pw@",
    ):
        assert secret not in stored
    assert "attacker@phish.example" not in stored  # blocked entries are only counted


def test_clicks_build_up_past_the_week_microsoft_keeps(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    # Tonight Microsoft lists one more, and no longer the first three.
    tonight = etd.clicks([etd.click(1.1, "cat@x.com", "ClickedEvenBlocked")])
    _seed(db, alpha, SafeLinksDetailReport=tonight)
    report = _report(db, alpha)
    assert _tiles(report)["Blocked links possibly opened"] == 2 and len(_table(report, "Dangerous links clicked")) == 4
    _seed(db, alpha, SafeLinksDetailReport=tonight)
    assert len(_table(_report(db, alpha), "Dangerous links clicked")) == 4  # the same click again counts once
    # Past 90 days they go, and with no days left there's nothing to say either way.
    later = _report(db, alpha, datetime.now(UTC) + timedelta(days=100))
    assert not _table(later, "Dangerous links clicked")
    assert _tiles(later)["Blocked links possibly opened"] == "Not read"


def test_a_later_verdict_replaces_the_earlier_one(db, two_tenants):
    alpha, _ = two_tenants
    first = [*etd.passed(range(90)), etd.threat(1, "General filter", "Spam", 3)]
    _seed(db, alpha, MailTrafficATPReport=etd.threats(first))
    second = [*etd.passed(range(90)), etd.threat(1, "General filter", "Phish", 3)]
    _seed(db, alpha, MailTrafficATPReport=etd.threats(second))
    tiles = _tiles(_report(db, alpha))
    assert (tiles["Phishing caught"], tiles["Spam caught"]) == (3, 0)


def test_reads_every_page_and_says_when_it_stops_short(db, two_tenants, monkeypatch):
    alpha, bravo = two_tenants
    monkeypatch.setattr(seed, "PAGE", 5000)  # one answer per page asked for
    monkeypatch.setattr(collector, "PAGE", 10)
    _seed(db, alpha)
    assert _tiles(_report(db, alpha))["Phishing caught"] == 10
    assert _calls(db, alpha, "Get-MailTrafficATPReport") == 10  # 98 rows
    monkeypatch.setattr(collector, "MAX_PAGES", 3)
    _seed(db, bravo)
    assert _run(db, bravo)["status"] == "partial"
    assert any("some days are short" in n for n in _report(db, bravo).notes)


# -- Nothing missing reads as nought, or as good news ----------------------------------------------------------


def test_without_defender_the_link_figures_say_so_and_are_never_asked_for(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, defender=False)
    assert _run(db, alpha)["status"] == "succeeded"
    assert _calls(db, alpha, "Get-SafeLinksDetailReport") == _calls(db, alpha, "Get-SafeLinksAggregateReport") == 0
    report = _report(db, alpha)
    tile = next(t for t in report.tiles if t.label == "Blocked links possibly opened")
    assert (tile.value, tile.tone) == ("Not included", None) and "Defender for Office 365" in tile.foot
    assert any("doesn't have Defender for Office 365" in n for n in report.notes)
    assert "Defender for Office 365" in _section(report, "Dangerous links clicked").empty
    assert _tiles(report)["Phishing caught"] == 10  # the built-in protection's figures still show


@pytest.mark.parametrize(
    ("cmdlet", "labels"),
    [
        ("MailTrafficATPReport", ["Phishing caught", "Malware caught", "Spam caught"]),
        ("SafeLinksDetailReport", ["Blocked links possibly opened"]),
        ("ConfigAnalyzerPolicyRecommendation", ["Settings below Standard"]),
        ("TenantAllowBlockListItems", ["Allowed past the filter"]),
    ],
)
@pytest.mark.parametrize("answer", [BROKEN, DENIED])
def test_a_part_that_fails_is_not_read_and_the_rest_still_show(db, two_tenants, cmdlet, labels, answer):
    alpha, _ = two_tenants
    _seed(db, alpha, **{cmdlet: answer})
    assert _run(db, alpha)["status"] == "partial"
    report = _report(db, alpha)
    assert report.unavailable is None and report.notes
    for label, value in _tiles(report).items():
        assert (value == "Not read") == (label in labels), label
    assert all(_tones(report)[label] is None for label in labels)
    for section in report.sections:
        assert section.rows or not section.empty.startswith(("Nothing", "Nobody", "Every"))


def test_no_figures_at_all_is_not_a_quiet_quarter(db, two_tenants):
    alpha, _ = two_tenants
    none = [etd.total(action, 0, 0) for action in ("Allowed", "Blocked", "ClickedEvenBlocked")]
    _seed(
        db,
        alpha,
        MailTrafficATPReport=etd.threats([]),
        SafeLinksDetailReport=etd.clicks([]),
        SafeLinksAggregateReport=etd.totals(none),
    )
    report = _report(db, alpha)
    tiles = _tiles(report)
    assert tiles["Phishing caught"] == tiles["Spam caught"] == tiles["Blocked links possibly opened"] == "No figures"
    assert _tones(report)["Blocked links possibly opened"] is None and not report.chart
    assert any("not even for mail that passed" in n for n in report.notes)
    assert any("no link clicks, safe or not" in n for n in report.notes)


def test_a_really_quiet_client_is_told_so(db, two_tenants):
    alpha, _ = two_tenants
    _seed(
        db,
        alpha,
        MailTrafficATPReport=etd.threats(etd.passed(range(90))),
        SafeLinksDetailReport=etd.clicks([]),
        SafeLinksAggregateReport=etd.totals([etd.total("Allowed", 80, 5)]),
        ConfigAnalyzerPolicyRecommendation=[],
        TenantAllowBlockListItems=[],
    )
    report = _report(db, alpha)
    assert set(_tiles(report).values()) == {0} and not report.notes
    assert _tones(report)["Blocked links possibly opened"] == _tones(report)["Settings below Standard"] == "ok"
    assert _section(report, "Dangerous links clicked").empty == (
        "Nobody clicked a dangerous link in the 7 days read so far."
    )


def test_days_without_figures_are_left_out(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha, MailTrafficATPReport=etd.threats([*etd.passed(range(20)), etd.threat(2, "Bulk", "Bulk", 4)]))
    report = _report(db, alpha)
    assert any(n.startswith("Microsoft has figures for 20 of the last 90 days.") for n in report.notes)
    assert next(t for t in report.tiles if t.label == "Spam caught").foot.startswith("Since ")
    assert report.chart.count('class="nodata"') == 70


def test_a_bad_night_keeps_the_figures_and_says_where_they_stop(db, two_tenants):
    alpha, _ = two_tenants
    _seed(db, alpha)
    _seed(db, alpha, MailTrafficATPReport=BROKEN, SafeLinksDetailReport=BROKEN)
    report = _report(db, alpha)
    assert _tiles(report)["Phishing caught"] == 10 and _tiles(report)["Blocked links possibly opened"] == 1
    assert any("couldn't be read last time, so they stop at" in n for n in report.notes)
    assert any(n.startswith("Link clicks couldn't be read last time. They stop at") for n in report.notes)


def test_clicks_that_are_not_recorded_are_pointed_out(db, two_tenants):
    alpha, _ = two_tenants
    policy = {**mpd.SAFE_LINKS[0], "TrackClicks": False}
    _seed(db, alpha, SafeLinksPolicy=[policy], SafeLinksDetailReport=etd.clicks([]))
    report = _report(db, alpha)
    assert any("doesn't record clicks for the people covered by Built-In Protection Policy" in n for n in report.notes)
    assert _tones(report)["Blocked links possibly opened"] is None  # nought, but nobody can say it's good news

    preset = [{"Name": "Standard Preset Security Policy", "State": "Enabled", "Priority": 0}]
    _seed(
        db,
        alpha,
        SafeLinksPolicy=[policy],
        SafeLinksDetailReport=etd.clicks([]),
        ATPProtectionPolicyRule=preset,
    )
    assert not any("doesn't record clicks" in n for n in _report(db, alpha).notes)  # nobody is on that policy


def test_unavailable_when_nothing_could_be_read(db, two_tenants):
    alpha, bravo = two_tenants
    assert "hasn't been collected" in _report(db, bravo).unavailable
    _seed(db, bravo, **{c.removeprefix("Get-"): DENIED for c in CMDLETS})
    assert "Access denied" in _report(db, bravo).unavailable
    rollup = rollups.build(db, db.execute("SELECT * FROM tenants").fetchall(), "email-threats")
    assert all(not isinstance(v, int) for r in rollup.rows for k, v in r.values.items() if k.startswith("c:"))
    no_exchange = [{**SKUS[0], "servicePlans": [{"servicePlanName": "AAD_PREMIUM", "provisioningStatus": "Success"}]}]
    seed_tenant(db, alpha, skus=no_exchange)
    assert "no Exchange Online" in _report(db, alpha).unavailable


def test_what_changed_ignores_headcount_and_use(db, two_tenants):
    """Somebody joining, or an allowed sender writing again, isn't a change to the client's email protection."""
    alpha, _ = two_tenants

    def tables(applied, used, now="MoveToJmf"):
        gap = {**etd.WEAK, "AppliedTo": applied, "CurrentConfiguration": now}
        allowed = etd.entry("invoices@supplier.example", expires=12, LastUsedDate=etd.ago(used) + "Z")
        answers = {
            "ConfigAnalyzerPolicyRecommendation": etd.settings([gap], [gap]),
            "TenantAllowBlockListItems": etd.lists(Sender=[allowed]),
        }
        _seed(db, alpha, **answers)
        report = _report(db, alpha)
        return [_section(report, t) for t in ("Weaker than Microsoft recommends", "Allowed past the filter")]

    before, after, weaker = tables("12", 9), tables("13", 2), tables("13", 2, now="AddXHeader")
    for old, new in zip(before, after, strict=True):
        assert old.rows != new.rows
        found = month_changes.compare_sections(old, new)
        assert not found or not found.changes
    assert [c.kind for c in month_changes.compare_sections(after[0], weaker[0]).changes] == ["changed"]
