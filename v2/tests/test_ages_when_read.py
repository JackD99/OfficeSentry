"""How long something has gone unused is counted to when it was read, not to now: it may well have been used since.
With nothing collected for months, no phone, app, site or account turns "unused" by itself, and a figure still opens
exactly what it counts."""

import json
from datetime import UTC, datetime, timedelta

import pytest

from officesentry import store
from officesentry.reports import data_reports, group_page, site_page, user_profile, views
from tests import stored, test_group_page
from tests.seed import seed_tenant

LATER = timedelta(days=200)
REPORTS = (
    "auth-methods",
    "copilot",
    "distribution-lists",
    "inactive",
    "leavers",
    "licence-rightsizing",
    "mobile-devices",
    "new-starters",
    "outside-organisations",
    "teams",
    "unused-apps",
)


@pytest.fixture
def seeded(db, two_tenants):
    seed_tenant(db, two_tenants[0])
    return store.get_tenant(db, two_tenants[0])


def _build(db, tenant, key, later=timedelta()):
    report = data_reports.build(db, tenant, key, now=datetime.now(UTC) + later)
    assert not report.unavailable, key
    return report


@pytest.mark.parametrize("key", REPORTS)
def test_nothing_goes_unused_by_itself(db, seeded, key):
    fresh, old = _build(db, seeded, key), _build(db, seeded, key, LATER)
    assert [(h.label, h.value) for h in old.highlights] == [(h.label, h.value) for h in fresh.highlights]
    assert [(t.label, t.value) for t in old.tiles] == [(t.label, t.value) for t in fresh.tiles]
    assert [(s.title, s.rows, s.flags) for s in old.sections] == [(s.title, s.rows, s.flags) for s in fresh.sections]


@pytest.mark.parametrize(
    ("key", "tile"),
    [("mobile-devices", "Not synced in 90 days"), ("auth-methods", "Password over a year old")],
)
def test_the_figure_opens_what_it_counts_on_old_data(db, seeded, key, tile):
    report = _build(db, seeded, key, LATER)
    figure = next(t for t in (*report.tiles, *report.highlights) if t.label == tile)
    column, preset = figure.rows.age
    section = next(s for s in report.sections if s.title == figure.rows.table)
    today = (datetime.now(UTC) + LATER).date()
    cells = [row[section.columns.index(column)] for row in section.rows]
    assert figure.value == sum(views._age_matches(c, preset, today) for c in cells) < len(cells)


def test_a_site_is_inactive_as_of_when_it_was_read(db, seeded):
    def idle(later):
        report = _build(db, seeded, "sharepoint", later)
        tile = next(t for t in report.tiles if t.label == "Inactive sites")
        return tile.value, next(s for s in report.sections if s.title == "Inactive sites").rows

    assert idle(LATER) == idle(timedelta())

    def inactive(later):
        rows, _, _ = site_page.directory(db, seeded, datetime.now(UTC) + later)
        return {r.name: r.inactive for r in rows}

    assert inactive(LATER) == inactive(timedelta()) and not all(inactive(LATER).values())


def test_a_persons_and_a_lists_own_page_say_the_same(db, two_tenants):
    """The pages the reports open, so neither says "unused" while the report doesn't."""
    test_group_page._seed(db, two_tenants[0], exchange=test_group_page._list())
    seeded = store.get_tenant(db, two_tenants[0])
    now = datetime.now(UTC)
    day = (now - timedelta(days=3)).date().isoformat()
    for kind in ("user", "dl_activity"):
        stored.unpack(db, kind)
    db.execute(
        "UPDATE objects SET data = json_set(data, '$.successfulSignInKnown', 1, '$.lastSuccessfulSignInDateTime', ?) "
        "WHERE kind = 'user'",
        ((now - timedelta(days=120, hours=1)).isoformat(),),
    )
    db.execute(
        "UPDATE objects SET data = json_set(data, '$.watchedFrom', ?, '$.last', ?, '$.days', json(?)) "
        "WHERE kind = 'dl_activity'",
        ((now - timedelta(days=60)).isoformat(), f"{day}T09:00:00Z", json.dumps({day: 4})),
    )

    def said(build, id_, later):
        return [a.text for a in build(db, seeded, id_, now + later).attention]

    people = {u.id: said(user_profile.build, u.id, LATER) for u in user_profile.directory(db, seeded)[0]}
    assert "No sign-in for 120 days" in str(people)
    assert people == {id_: said(user_profile.build, id_, timedelta()) for id_ in people}
    lists = {g.id: said(group_page.build, g.id, LATER) for g in group_page.directory(db, seeded)[0]}
    assert lists == {id_: said(group_page.build, id_, timedelta()) for id_ in lists}
    page = group_page.build(db, seeded, "d1", now + LATER)
    assert ("Mail in the last 30 days", "4") in next(p for p in page.parts if p.key == "mail").facts
