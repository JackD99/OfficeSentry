"""A client's stored data with something changed, to run the checks on: what would close if one thing were put right."""

from __future__ import annotations

import copy
from collections.abc import Callable

from officesentry.snapshot import TenantSnapshot

Edit = Callable[[list[dict]], list[dict] | None]  # change the records given, or return others in their place


class Changed(TenantSnapshot):
    """The latest snapshot with ``edits`` made to it: {(collector, kind): what to do to its records}."""

    def __init__(self, conn, tenant, edits: dict[tuple[str, str], Edit]):
        super().__init__(conn, tenant)
        self.edits = edits
        self.made: dict[tuple[str, str], list[dict]] = {}

    def objects(self, collector: str, kind: str) -> list[dict] | None:
        if (edit := self.edits.get((collector, kind))) is None:
            return super().objects(collector, kind)
        if (collector, kind) not in self.made:
            rows = copy.deepcopy(super().objects(collector, kind) or [])
            changed = edit(rows)
            self.made[collector, kind] = rows if changed is None else changed
        return self.made[collector, kind]


def each(object_id: str, **values) -> Edit:
    """Set these fields on one record."""

    def edit(rows: list[dict]) -> None:
        for row in rows:
            if row.get("_id") == object_id:
                row.update(values)

    return edit
