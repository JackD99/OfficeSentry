"""One client's open findings add up to the same total on every page, whenever it's opened."""

import re
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import client_portal, dnscheck, findings, grades, store
from officesentry.checks import Finding, RuleResult
from officesentry.reports import findings_report, monthly_review, rollups
from officesentry.snapshot import TenantSnapshot
from tests.conftest import login, make_user
from tests.seed import seed_tenant

NOW = datetime.now(UTC)


def _table(db, tenant, now) -> set:
    """What the Findings page lists as open: (check, account or item, severity)."""
    rows = db.execute("SELECT * FROM findings WHERE tenant_id = ? AND resolved_at IS NULL", (tenant["id"],))
    return {(f["rule_key"], f["object_id"], f["severity"]) for f in rows if not findings_report.is_accepted(f, now)}


def _review(db, tenant, now) -> tuple[monthly_review.Report, list]:
    report = monthly_review.build(db, tenant, now)
    return report, [(r.key, findings.finding_key(f), f.severity) for r in report.results for f in r.findings]


def _no_dns(name, rdtype):
    raise dnscheck.DnsError(f"{name} {rdtype}: no answer")


@pytest.mark.parametrize("later", [0, 1, 8, 45])
def test_the_total_doesnt_drift_between_collections(db, two_tenants, later):
    """Checks that count days ("no sign-in for 90 days") found more on each page view than the last collection
    had stored, so a link saying "All 29 findings" opened a table of 31."""
    seed_tenant(db, two_tenants[0])
    tenant, now = store.get_tenant(db, two_tenants[0]), NOW + timedelta(days=later, minutes=5)
    report, listed = _review(db, tenant, now)
    assert len(listed) == len(set(listed)) == report.open_count  # and each account or item counts once
    assert set(listed) == _table(db, tenant, now)
    assert report.open_count == findings_report.build(db, tenant, now=now).tiles[0].value
    # The check matrix and the grade read the same results.
    matrix = rollups.check_matrix(db, [tenant], now)
    failing = {key: cell.count for key, cell in matrix.rows[0].cells.items() if cell.status == "fail"}
    assert failing == {r.key: len(r.findings) for r in report.failing}
    assert grades.assess(db, tenant, now).letter == grades.grade(report.results).letter


def test_an_accepted_risk_and_a_fix_leave_every_total(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    tenant = store.get_tenant(db, two_tenants[0])
    before = _review(db, tenant, NOW + timedelta(minutes=5))[0].open_count
    ids = [r["id"] for r in db.execute("SELECT id FROM findings ORDER BY id LIMIT 2")]
    findings.accept(db, ids[0], "jo", "Known", None)
    report, listed = _review(db, tenant, NOW + timedelta(minutes=5))
    assert report.open_count == before - 1 and set(listed) == _table(db, tenant, NOW)


def test_findings_that_couldnt_be_checked_again_stay_in_every_total(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    tenant, now = store.get_tenant(db, two_tenants[0]), NOW + timedelta(minutes=5)
    before = {row for row in _table(db, tenant, now) if row[0] in ("spf_record", "dmarc_policy")}
    assert before
    seed_tenant(db, two_tenants[0], dns=_no_dns)  # every lookup fails: nothing was fixed, nothing was checked
    report, listed = _review(db, tenant, now)
    assert before <= set(listed) == _table(db, tenant, now)
    assert report.unchecked_count and report.open_count == len(listed)
    assert all(r.status == "unavailable" for r in report.results if r.key in {k for k, _, _ in before})


def test_a_check_that_passes_the_rest_still_fails_on_what_it_couldnt_check(db, two_tenants, monkeypatch):
    alpha, stamp = two_tenants[0], NOW.strftime(findings.ISO)
    for domain in ("kept.com", "fixed.com"):
        db.execute(
            "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
            " VALUES (?, 'spf_record', ?, 'high', ?, '+all', ?, ?)",
            (alpha, f"{domain}:SPF", domain, stamp, stamp),
        )
    passed = RuleResult("spf_record", "SPF", "Email", "pass", "Every domain has SPF", keep=["kept.com:SPF"])
    monkeypatch.setattr(findings, "evaluate", lambda snap, now, only=None: [passed])
    [spf] = findings.standing(TenantSnapshot(db, store.get_tenant(db, alpha)))
    assert spf.status == "fail" and [f.subject for f in spf.findings] == ["kept.com"]
    assert spf.summary == "1 earlier finding still open, since it couldn't be checked again"


def test_the_pages_say_the_same_number(client, db, two_tenants):
    alpha, _ = two_tenants
    seed_tenant(db, alpha)
    client_portal.save(db, client_portal.EVERYTHING, "admin", alpha)  # no check is kept from the client's copy
    make_user(db, "admin")
    login(client, "admin")
    tenant = store.get_tenant(db, alpha)
    total = len(_table(db, tenant, NOW))
    overview = client.get(f"/tenants/{alpha}").get_data(as_text=True)
    assert f'>All {total}<span class="wide-words"> open findings</span></a>' in overview
    split = re.search(r'aria-label="(\d+) critical, (\d+) high, (\d+) medium, (\d+) low"', overview)
    assert sum(map(int, split.groups())) == total
    listed = client.get(f"/tenants/{alpha}/findings?list=1").get_data(as_text=True)
    assert (
        f'Open <span class="n">{total}</span>' in listed
        and f'<span class="count-badge" title="Rows">{total}<' in listed
    )
    assert _on_clients(client, "Alpha Ltd") == total
    rows = client.get(f"/tenants/{alpha}/report.csv").get_data(as_text=True)
    assert rows.count("\n") >= total


def _on_clients(client, name: str) -> int:
    """The open findings in this client's row of the Clients page, whatever their severity."""
    row = re.search(rf'<tr data-name="{name.lower()} .*?</tr>', client.get("/").get_data(as_text=True), re.S).group()
    return sum(int(n) for n in re.findall(r'<td class="num sev-n [^"]*" data-sort="(\d+)"', row))


def _say_the_same(client, db, tenant_id: int, expected: set) -> None:
    """Clients (its stored row and its page), the client's Findings page and the findings table agree."""
    tenant, total = store.get_tenant(db, tenant_id), len(expected)
    assert _table(db, tenant, NOW) == expected
    counts = monthly_review.rollup_row(db, tenant, cached=True)["counts"]
    assert {s: n for s, n in counts.items() if n} == Counter(severity for _, _, severity in expected)
    assert _on_clients(client, tenant["name"]) == total
    listed = client.get(f"/tenants/{tenant_id}/findings").get_data(as_text=True)
    assert f'Open <span class="n">{total}</span>' in listed


def test_sites_with_no_owner_still_count_once_no_sites_owners_can_be_read(client, db, two_tenants):
    """A live client had 28 open findings on Clients and 31 on its Findings page. The three between them were
    sites found with no owner before SharePoint stopped saying who is in their groups: the check could no longer
    run, so Clients left them out, although nobody had fixed them."""
    alpha = two_tenants[0]
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    before = _table(db, store.get_tenant(db, alpha), NOW)
    assert ("site_owners", "site-old", "high") in before
    _say_the_same(client, db, alpha, before)
    run = store.latest_run(db, alpha, "site_access")
    unknown = {"owners": [], "ownerSource": None, "ownerCount": None}
    sites = [
        (s["_id"], {k: v for k, v in s.items() if k not in ("_id", "_kind")} | unknown)
        for s in store.run_objects(db, run["id"], "site")
    ]
    store.add_objects(db, run["id"], "site", sites)
    findings.sync(db, store.get_tenant(db, alpha))
    db.execute("DELETE FROM rollup_cache")
    _say_the_same(client, db, alpha, before)


def test_a_site_whose_owners_cant_be_read_isnt_fixed(client, db, two_tenants):
    """The same with another site still readable: the check runs, and closed the unread site's finding as fixed."""
    alpha = two_tenants[0]
    seed_tenant(db, alpha)
    make_user(db, "admin")
    login(client, "admin")
    seed_tenant(db, alpha, sharepoint_kw={"rest": "consent"}, our_app={"missing": ("SharePoint Sites.Read.All",)})
    now_open = _table(db, store.get_tenant(db, alpha), NOW)
    assert ("site_owners", "site-old", "high") in now_open
    _say_the_same(client, db, alpha, now_open)


@pytest.mark.parametrize(
    "tonight, earlier, said",
    [
        (
            "low",
            "high",
            "1 earlier finding, more serious, is still open, since it couldn't be checked again. 1 site with one owner",
        ),
        ("low", "low", "1 site with one owner, and 1 earlier finding still open, since it couldn't be checked again"),
    ],
)
def test_a_headline_counts_an_earlier_finding_its_list_has(db, two_tenants, monkeypatch, tonight, earlier, said):
    """A site nobody could count the owners of tonight had none before: a headline about the others hid it."""
    alpha, stamp = two_tenants[0], NOW.strftime(findings.ISO)
    db.execute(
        "INSERT INTO findings (tenant_id, rule_key, object_id, severity, subject, detail, first_seen, last_seen)"
        " VALUES (?, 'site_owners', 'kept', ?, 'Finance', 'No enabled owner', ?, ?)",
        (alpha, earlier, stamp, stamp),
    )
    failing = lambda: RuleResult(  # noqa: E731
        "site_owners",
        "Owners",
        "Sharing",
        "fail",
        "1 site with one owner",
        findings=[Finding(tonight, "Sales", "One owner", "s1")],
        keep=["kept"],
    )
    monkeypatch.setattr(findings, "evaluate", lambda snap, now, only=None: [failing()])
    [owners] = findings.standing(TenantSnapshot(db, store.get_tenant(db, alpha)))
    assert owners.summary == said and len(owners.findings) == 2
