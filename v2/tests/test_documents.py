"""Pages that aren't reports, as the reports their PDFs are drawn from (``reports/documents.py``): every figure is the
page's own, nothing is left out without a word, and a PDF without names has none."""

import re
from datetime import UTC, date, datetime

from officesentry.changes import Change
from officesentry.reports import detailed, documents, owner
from officesentry.reports.month_changes import Figure, ReportChanges, RowChange, SectionChanges, Summary, TenantChanges
from officesentry.reports.our_work import CheckWork, ClientWork, MonthWork, OurWork, PersonWork
from officesentry.reports.paper_links import Links
from officesentry.reports.rollups import Column, Rollup, RollupRow

NOW = datetime(2026, 12, 1, tzinfo=UTC)
CLIENT = {"id": 1, "name": "Alpha Ltd", "tenant_ref": "t-1"}


def said(report) -> dict:
    return {t.label: t.value for t in report.highlights}


def table(report, title):
    return next(s for s in report.sections if s.title == title)


def printed(report, title) -> tuple[int, int]:
    """How many of a table's rows its Detailed PDF prints, and how many it says are elsewhere."""
    sheets = [s for s in detailed.of(report, Links(None)).pages if s.table == title]
    return sum(len(g.rows) for s in sheets for g in s.groups), sum(g.more for s in sheets for g in s.groups)


def finding(n: int, severity: str = "high") -> dict:
    return {
        "id": n,
        "severity": severity,
        "rule_key": "admin_mfa",
        "subject": f"p{n}@x.com",
        "detail": "No MFA",
        "first_seen": "2026-11-20",
        "reopened_at": None,
    }


def changed(rows: int = 3, baseline: str | None = "2026-11-01") -> TenantChanges:
    moved = [RowChange("added", [f"row {i}"], columns=["Name"]) for i in range(rows)]
    return TenantChanges(
        CLIENT,
        datetime(2026, 11, 1, tzinfo=UTC),
        NOW,
        [Figure("secure_score.pct", "Secure Score", "%", "up", 40.0, 44.5)],
        [finding(1), finding(2, "low")],
        [],
        [Change("Accounts", "added", "ann@x.com", "New account")],
        [
            ReportChanges("apps", "Apps", [SectionChanges("Apps", ["Name"], moved)]),
            ReportChanges("mfa", "MFA", note="Not read then"),
        ],
        baseline,
        collected="2026-12-01",
    )


def test_changes_count_what_the_page_does():
    report = documents.changes(changed(), "What changed in the last 30 days")
    assert said(report) == {"Changes": 4, "New findings": 2, "Fixed findings": 0, "Secure Score": "44.5%"}
    assert table(report, "Key figures").rows[0][1:] == ["40%", "44.5%", "+4.5 pts"]
    assert table(report, "Not compared").rows == [["MFA", "Not read then"]]
    summary = owner.of(report)
    assert summary.story.headline == "2 new, 0 fixed" and "Getting better: Secure Score." in summary.text


def test_a_long_list_of_changes_says_how_many_are_not_printed():
    report = documents.changes(changed(500), "What changed")
    shown, rest = printed(report, "Changes in each report")
    assert shown < 200 and shown + rest == 500


def test_nothing_to_compare_with_is_never_no_change():
    report = documents.changes(changed(0, baseline=None), "What changed")
    assert "nothing to compare" in report.notice and owner.of(report).story.headline == "Nothing to compare yet"
    empty = TenantChanges(CLIENT, NOW, NOW, [], [], [], [], [], None)
    assert set(said(documents.changes(empty, "What changed")).values()) == {"–"}


def test_a_comparison_has_every_client_and_every_column():
    columns = [Column(f"c{i}", f"Column {i}") for i in range(12)] + [Column("sev", "Findings", "sev")]
    rows = [
        RollupRow({"id": i, "name": f"T{i}", "tenant_ref": ""}, {c.key: i for c in columns[:-1]}, attention=i % 2)
        for i in range(25)
    ]
    rows[0].values["sev"] = {"critical": 1, "high": 0, "medium": 4, "low": 0}
    rows[1].note = "Never collected"
    report = documents.rollup(Rollup("mfa", "MFA", "", columns, rows, NOW), "All clients")
    assert said(report) == {"Clients": 25, "Clients to review": 12, "Clients with no data": 1}
    assert table(report, "No data").rows == [["T1", "Never collected"]]
    made = next(s for s in detailed.of(report, Links(None)).pages if s.table == "Clients")
    assert len(made.columns) == 14 and printed(report, "Clients") == (24, 0)
    assert table(report, "Clients").rows[0][-1] == "1 critical, 4 medium"
    assert dict(table(report, "All of them together").rows)["Column 3"] == str(sum(range(25)) - 1)


def test_all_clients_says_which_could_not_be_compared():
    late = Summary(CLIENT, 0, 0, 0, 0, {}, False, [], pending=True)
    here = Summary(
        {"id": 2, "name": "Bravo"}, 5, 3, 1, 2, {}, True, ["Accounts"], collected="2026-12-01", since="2026-11-01"
    )
    totals = {"changed": 1, "compared": 1, "new_severe": 1, "new": 3, "fixed": 2, "score": None, "pending": 1}
    report = documents.all_changes([here, late], totals, 30, "All clients", NOW)
    assert "1 client still being worked out" in report.notice
    assert [r[0] for r in table(report, "Clients").rows] == ["Bravo"]
    assert table(report, "Not compared").rows == [["Alpha Ltd", "Is still being worked out"]]


def work() -> OurWork:
    return OurWork(
        [MonthWork(date(2026, 10, 1), 3, 1, 1)],
        datetime(2026, 10, 1, tzinfo=UTC),
        NOW,
        [ClientWork(CLIENT, 3, 1, 1)],
        [CheckWork("admin_mfa", "Administrators without MFA", "critical", 3, {1})],
        [PersonWork("Sam Field", 3, 1, {1})],
        (),
    )


def test_our_work_without_names_has_none():
    for named in (True, False):
        report = documents.our_work(work(), named, "All clients", NOW)
        made, summary = detailed.of(report, Links(None)), owner.of(report)
        whole = repr((report.title, report.tenant, report.sections, made, summary))
        assert ("Alpha Ltd" in whole and "Sam Field" in whole) is named
        assert re.search(r"Client 1\b", whole) or named
        assert summary.story.headline == "3 problems fixed"
