"""Dates in report cells are read as dates by the table views, whichever way a builder writes them."""

import copy
from datetime import UTC, date, datetime, timedelta

from officesentry.reports import views
from officesentry.reports.data_reports import _seen

TODAY = date(2026, 10, 2)


def test_seen_today_is_still_a_date():
    now = datetime(2026, 10, 2, 15, 0, tzinfo=UTC)
    cell = _seen("2026-10-02T09:00:00Z", now, now)
    assert cell == "2026-10-02 (today)"
    assert views._age_matches(cell, "lt30", TODAY) and not views._age_matches(cell, "none", TODAY)


def test_a_last_check_in_is_as_old_as_when_it_was_read():
    read = datetime(2026, 9, 28, 1, 0, tzinfo=UTC)
    late, quiet = (_seen(at, read, read + timedelta(days=4)) for at in ("2026-08-27T09:00:00Z", "2026-09-01T09:00:00Z"))
    assert (late, quiet) == ("2026-08-27 (35d)", "2026-09-01 (30d)")
    assert [views._age_matches(c, "gt30", TODAY) for c in (late, quiet, copy.deepcopy(late))] == [True, False, True]
    # The filter's own menu counts them the same way as it picks them.
    menu = views._options([late, quiet], ("t", "Last check-in"), views.View(), "/r", "t", "date", TODAY)
    assert {o.count for o in menu if o.label == views.AGES["gt30"]} == {1}
    assert views._age_matches("2026-08-27 (35d)", "gt30", TODAY)  # one stored as plain text goes by its date


def test_prose_dates_get_age_presets_and_sort_by_date():
    assert views.as_date("3 Sep 2026") == date(2026, 9, 3)
    assert views.as_date("31 Feb 2026") is None and views.as_date("Never") is None
    cells = ["3 Sep 2026", "12 Jan 2025", "Never"]
    assert views._kind(cells) == "date"
    assert views._age_matches("3 Sep 2026", "lt30", TODAY)
    assert views._age_matches("12 Jan 2025", "gt365", TODAY)
    assert sorted(cells[:2], key=views.sort_key) == ["12 Jan 2025", "3 Sep 2026"]


def test_a_date_is_read_the_same_with_or_without_a_time_after_it():
    """Dates are remembered by how they start, so what follows one mustn't change it or the next."""
    for cell, day in (
        ("2026-09-03", date(2026, 9, 3)),
        ("2026-09-03T10:00:00Z", date(2026, 9, 3)),
        ("2026-09-03T23:59:59Z", date(2026, 9, 3)),
        ("3 Sep 2026", date(2026, 9, 3)),
        ("13 Sep 2026", date(2026, 9, 13)),
        ("13 Sep 2026, 10:00", date(2026, 9, 13)),
        ("13 Sep 20261", None),
        ("3 Sep 2026x", None),
        ("2026-13-45", None),
        ("31 Feb 2026", None),
        ("20 GB", None),
        ("Never", None),
        (None, None),
        (20260903, None),
    ):
        assert views.as_date(cell) == day, cell
