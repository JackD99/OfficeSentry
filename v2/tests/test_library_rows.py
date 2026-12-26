"""Every question in the report library has been seen to find something: on the demo's clients, or in rows made up for
it (``library_rows``), some it should find and some it shouldn't. One that never has could be asking for a word its
report doesn't use, and would say "None found" for ever."""

import sys
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

from officesentry import store
from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge, table_of

from . import library_rows

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import demo_data  # noqa: E402


@pytest.fixture
def demo(db, vault):
    """The detail reports of each of the demo's clients, built when they're asked for."""
    tenants, now, made = [store.get_tenant(db, i) for i in demo_data.populate(db, vault)], datetime.now(UTC), {}

    def reports(key):
        if key not in made:
            made[key] = [data_reports.build(db, t, key, now, opens=data_reports.everything) for t in tenants]
        return made[key]

    return reports


def _made_up(report, table, rows):
    """A copy of the report where the table has only these rows."""
    section = table_of(report, table)
    lines, flags = [], []
    for row in rows:
        row = dict(row)
        flags.append(row.pop("flag", ""))
        assert (wrong := row.keys() - set(section.columns)) == set(), f"no column {wrong}: it has {section.columns}"
        lines.append([row.get(c, "") for c in section.columns])
    fake = replace(section, rows=lines, flags=flags, unread=(), keys=[], people=[], who=[], moved=[], was=[])
    return replace(
        report, notice="", gaps="", notes=[], sections=[fake if s is section else s for s in report.sections]
    )


def test_every_entry_has_been_seen_to_find_something(demo):
    (samples, tested), never, wrong = library_rows.every(), [], []
    assert not (samples.keys() | tested) - ENTRIES.keys(), "rows for an entry that isn't there"
    for e in ENTRIES.values():
        if e.key in samples:
            finds, leaves = samples[e.key]
            assert finds and leaves, f"{e.key} needs rows it should find and rows it shouldn't"
            report = next((r for r in demo(e.report) if table_of(r, e.table)), None)
            assert report, f"No demo client has the table {e.key} reads: add what it needs to the demo"
            got = judge(_made_up(report, e.table, [*finds, *leaves]), e)
            if got.problem or sorted(got.rows) != list(range(len(finds))):
                wrong.append((e.key, got.problem or got.rows))
        elif e.view.fewer_rows and e.key not in tested and not any(judge(r, e).rows for r in demo(e.report)):
            never.append(e.key)
    assert not wrong, "the rows found aren't the ones they should be"
    assert not never, "these have never found anything: add rows for them to library_rows"
