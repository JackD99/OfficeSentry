"""The shared readers of values whose type can't be taken for granted (values.py), and of stored times (times.py)."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from officesentry import devices, times, values
from officesentry.db import iso

ODD = (None, "", " a ", "7", 7, -7, 0, True, False, 1.5, ["a"], {"a": 1})


@pytest.mark.parametrize(
    ("read", "expected"),
    [
        (values.as_text, ("", "", " a ", "7", "", "", "", "", "", "", "", "")),
        (values.text_or_none, (None, None, " a ", "7", None, None, None, None, None, None, None, None)),
        (values.trimmed, ("", "", "a", "7", "", "", "", "", "", "", "", "")),
        (values.trimmed_or_none, (None, None, "a", "7", None, None, None, None, None, None, None, None)),
        (values.as_count, (0, 0, 0, 0, 7, -7, 0, 0, 0, 0, 0, 0)),
        (values.positive, (0, 0, 0, 0, 7, 0, 0, 0, 0, 0, 0, 0)),
        (values.to_int, (0, 0, 0, 7, 7, -7, 0, 1, 0, 1, 0, 0)),
    ],
    ids=lambda x: getattr(x, "__name__", ""),
)
def test_odd_values(read, expected):
    got = tuple(read(v) for v in ODD)
    assert got == expected and [type(g) for g in got] == [type(e) for e in expected]


def test_stored_times():
    when = datetime(2026, 10, 1, 9, 30, 5, tzinfo=UTC)
    stored = "2026-10-01T09:30:05Z"
    assert iso(when) == when.strftime(times.ISO) == times.from_unix(int(when.timestamp())) == stored
    assert times.parse_iso(stored) == when
    assert times.to_the_minute(stored) == "2026-10-01 09:30" and times.to_the_minute(None) == ""
    assert devices.iso_day(stored) == "2026-10-01" and devices.iso_day("not-a-date") == ""
