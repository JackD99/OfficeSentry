"""Seeing a report of the library find its rows: what Microsoft said, changed for a moment, and the rows it has then."""

from __future__ import annotations

from datetime import UTC, datetime

from officesentry.reports import data_reports
from officesentry.reports.specific import ENTRIES
from officesentry.reports.specific.judge import judge
from officesentry.snapshot import TenantSnapshot


def tell(monkeypatch, changes: dict[str, dict[str, dict]]) -> None:
    """Has Microsoft say something else, or something more: ``{kind: {id: fields}}``. A new id is a new row, and starts
    as a copy of the one its ``like`` names, or empty with ``like=None``."""
    real = TenantSnapshot.objects

    def objects(snap, collector, kind):
        rows, new = real(snap, collector, kind), changes.get(kind)
        if rows is None or not new:
            return rows
        there = {r["_id"]: r for r in rows}
        for id_, fields in new.items():
            given = dict(fields)
            like = given.pop("like", id_)
            start = {} if like is None else there.get(like)
            assert start is not None, f"There's no {kind} {id_}"
            there[id_] = {**start, "_id": id_, **given}
        return list(there.values())

    monkeypatch.setattr(TenantSnapshot, "objects", objects)


def some(db, tenant, key: str, now: datetime | None = None) -> list[str]:
    """The names of a report's rows, which are never all of its table's."""
    entry = ENTRIES[key]
    built = data_reports.build(db, tenant, entry.report, now or datetime.now(UTC), opens=data_reports.everything)
    found = judge(built, entry)
    assert not found.problem, found.problem
    assert len(found.rows) < len(found.section.rows)
    return sorted(str(found.section.rows[r][0]) for r in found.rows)
