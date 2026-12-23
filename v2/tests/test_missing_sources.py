"""Headline figures and tables never read as zero, or as good news, because a source was never collected; and
what a figure's link opens is what the figure counts.

Every report is built from a seeded tenant, then once more without each source it reads, so a report added
later is covered automatically. A figure or table names the sources it can't do without in ``needs``
(``data_reports.say_what_is_missing``).
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

import pytest

from officesentry import store
from officesentry.collectors import REGISTRY
from officesentry.db import connect, migrate
from officesentry.reports import data_reports, views
from officesentry.reports.data_reports import NOT_CHECKED, DataReport, Highlight, Rows, Section, Tile
from officesentry.reports.identity_reports import Money
from officesentry.snapshot import TenantSnapshot
from tests.seed import seed_tenant

# An empty table that says why: "Not checked: Users not collected yet.", "Named locations haven't been read yet."
SAYS_WHY = re.compile(r"not checked|collect|\bread\b", re.IGNORECASE)
# Good news even without the source: the deadline table moves what it couldn't check to a table of its own.
MOVED = {"microsoft-deadlines"}
# (report, source) still to be fixed: OneDrives of people who've left, without Users.
KNOWN: set[tuple[str, str]] = set()
# (report, figure) whose link deliberately opens something else, and says so under the figure: what the
# licences leave out rather than what they allow, and one row per kind of waste or per domain.
OTHER_ROWS = {
    ("licence-features", "Reports they allow"),
    ("licence-features", "Checks they allow"),
    ("licences", "Unused licences"),
    ("mail-flow", "Messages"),
}


class Recording(TenantSnapshot):
    """A snapshot that notes which sources a report reads."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.read = set()

    def objects(self, collector, kind):
        self.read.add(collector)
        return super().objects(collector, kind)

    def has(self, collector):
        self.read.add(collector)
        return super().has(collector)


@pytest.fixture(scope="module")
def seeded(tmp_path_factory):
    db = connect(tmp_path_factory.mktemp("missing") / "officesentry.db")
    migrate(db)
    tenant = store.get_tenant(db, store.create_tenant(db, "Contoso", "contoso.onmicrosoft.com", None))
    seed_tenant(db, tenant["id"])
    yield db, tenant
    db.close()


def build(seeded, key: str, without: str | None = None) -> tuple[DataReport, set[str]]:
    db, tenant = seeded
    snap = Recording(db, tenant)
    snap.runs.pop(without, None)
    return data_reports.build(db, tenant, key, snap=snap), snap.read


def nothing(value) -> bool:
    return bool(data_reports._NOTHING.match(str(value)))


@pytest.mark.parametrize("key", list(data_reports.REPORTS))
def test_a_source_never_collected_is_never_good_news(seeded, key):
    whole, read = build(seeded, key)
    figures = {f.label: f for f in whole.tiles + whole.highlights}
    tables = {s.title: s for s in whole.sections}
    wrong = []
    for source in sorted((read | set(data_reports.REPORTS[key][2])) & set(REGISTRY)):
        report, _ = build(seeded, key, without=source)
        if report.unavailable or (key, source) in KNOWN or key in MOVED:
            continue
        for f in report.tiles + report.highlights:
            before = figures.get(f.label)
            if before and nothing(f.value) and not nothing(before.value):
                wrong.append(f"without {source}, {f.label} is {f.value}, not {before.value}")
            if before and f.tone == "ok" and before.tone != "ok":
                wrong.append(f"without {source}, {f.label} looks fine ({f.value})")
        for s in report.sections:
            before = tables.get(s.title)
            if before and before.rows and not s.rows and not SAYS_WHY.search(s.empty):
                wrong.append(f'without {source}, {s.title} is empty and says "{s.empty}"')
        for item in [*report.tiles, *report.highlights, *report.sections]:
            if unknown := set(item.needs) - set(REGISTRY):
                wrong.append(f"{item} needs {unknown}")
    assert not wrong, "\n".join(wrong)


def _number(value) -> float | None:
    amount = views._amount(value)
    return amount[0] if amount and amount[1] in ("count", "number") else None


def _counts(section: Section, rows: list[list], value: int) -> bool:
    """Whether ``rows`` are what ``value`` counts: that many rows or different values in a column, or a column
    that adds up to it with no row that adds nothing."""
    if len(rows) == value:
        return True
    for i in range(len(section.columns)):
        cells = [r[i] for r in rows]
        if len({str(c) for c in cells}) == value:
            return True
        numbers = [_number(c) for c in cells]
        if cells and None not in numbers and sum(numbers) == value and (all(numbers) or len(rows) == 1):
            return True
    return False


@pytest.mark.parametrize("key", list(data_reports.REPORTS))
def test_a_figure_opens_the_rows_it_counts(seeded, key):
    report, _ = build(seeded, key)
    tables = {s.title: s for s in report.sections}
    slugs = dict(zip(tables, views.table_slugs(report), strict=True))
    wrong = []
    for f in report.tiles + report.highlights:
        part = re.fullmatch(r"(\d+) of \d+", str(f.value))
        value = int(part[1]) if part else f.value
        rows = f.rows or (Rows(f.label) if f.label in tables else None)
        if not isinstance(value, int) or isinstance(value, bool) or not rows or (key, f.label) in OTHER_ROWS:
            continue
        assert rows.table in tables, f"{f.label} opens {rows.table}, which isn't in the report"
        section, (view, _) = tables[rows.table], views.rows_view(report, rows)
        shown = views._matching_rows(section, slugs[rows.table], view, report.generated_at.date())
        if not _counts(section, [section.rows[i] for i in shown], value):
            wrong.append(f"{f.label} is {f.value} but opens {len(shown)} of {rows.table}")
    assert not wrong, "\n".join(wrong)


NOW = datetime(2026, 12, 1, tzinfo=UTC)


def _report(**kwargs) -> DataReport:
    report = DataReport("x", "Sample", "", {"name": "Contoso"}, NOW)
    for name, value in kwargs.items():
        setattr(report, name, value)
    return report


def test_what_a_missing_source_does_to_each_kind_of_figure(db, two_tenants):
    alpha, _ = two_tenants
    needs = ("users",)
    rows = Rows("People")
    report = _report(
        tiles=[
            Tile("None", 0, "All fine", "ok", rows, needs=needs),
            Tile("Share", "0 of 4", "", "ok", needs=needs),
            Tile("Money", Money(0, "GBP"), "", None, needs=needs),
            Tile("Some", 3, "Of 9 people", "ok", rows, needs=needs),
            Tile("Known", 0, "All fine", "ok", rows),
        ],
        highlights=[Highlight("Found", "None found", "All fine", "ok", needs=needs)],
        sections=[Section("People", ["Name"], empty="Nobody.", needs=needs), Section("Other", ["Name"])],
    )
    snap = TenantSnapshot(db, store.get_tenant(db, alpha))
    data_reports.say_what_is_missing(snap, report)
    by = {f.label: f for f in report.tiles + report.highlights}
    for label in ("None", "Share", "Money", "Found"):
        assert (by[label].value, by[label].foot) == (NOT_CHECKED, "Users not collected yet"), label
        assert by[label].tone is by[label].rows is None
    some = by["Some"]
    assert (some.value, some.tone, some.rows) == (3, None, rows)
    assert some.foot == "Of 9 people. Users not collected yet, so this may be wrong"
    assert (by["Known"].value, by["Known"].tone) == (0, "ok")
    assert [s.empty for s in report.sections] == ["Not checked: Users not collected yet.", Section("", []).empty]
    assert report.notes == [
        "Users not collected yet, so these may be missing something: None, Share, Money, Some, Found, People. "
        'Refresh "Users" on the client page.'
    ]


def test_a_past_day_says_what_was_missing_by_then(db, two_tenants):
    alpha, _ = two_tenants
    report = _report(tiles=[Tile("None", 0, "", "ok", needs=("users",))])
    data_reports.say_what_is_missing(TenantSnapshot(db, store.get_tenant(db, alpha), as_of=NOW), report)
    assert report.tiles[0].foot == "Users not collected by then"
    assert report.notes == ["Users not collected by then, so these may be missing something: None."]


def test_a_figure_that_adds_up_a_column_leaves_out_rows_with_nothing_in_it():
    sites = Section("Sites", ["Site", "Links"], rows=[["A", 2], ["B", 0], ["C", ""]], flags=[None] * 3)
    report = _report(sections=[sites])
    view, _ = views.rows_view(report, Rows("Sites", some=("Links",)))
    assert [r[0] for r in views.apply(report, view).sections[0].rows] == ["A"]
    sites.rows = sites.rows[:1]
    sites.flags = [None]
    view, _ = views.rows_view(report, Rows("Sites", some=("Links",)))
    assert not view.excluded  # nothing to leave out, so the table isn't shown as filtered
