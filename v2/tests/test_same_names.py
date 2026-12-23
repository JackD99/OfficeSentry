"""People who share a name stay two people in every report: nothing merges their rows, and each row still says which
one it is."""

from __future__ import annotations

from collections import Counter

import pytest

from officesentry import store
from officesentry.db import connect, migrate
from officesentry.reports import data_reports
from tests import seed

NAME = "Sam Taylor"


def _same_name(data, mark: str) -> None:
    if isinstance(data, dict):
        if data.get("displayName") and data.keys() & {"userPrincipalName", "UserPrincipalName"}:
            data["displayName"] = NAME
        for value in data.values():
            _same_name(value, mark)
    elif isinstance(data, list):
        for value in data:
            _same_name(value, mark)


@pytest.fixture(scope="module")
def two_sites(tmp_path_factory):
    """(database, a client as Microsoft sends it, the same client with everybody called Sam Taylor)."""
    db = connect(tmp_path_factory.mktemp("names") / "officesentry.db")
    migrate(db)
    usual = store.get_tenant(db, store.create_tenant(db, "Contoso", "contoso.onmicrosoft.com", None))
    same = store.get_tenant(db, store.create_tenant(db, "Fabrikam", "fabrikam.onmicrosoft.com", None))
    seed.seed_tenant(db, usual["id"])
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(seed, "mark_names", _same_name)
        seed.seed_tenant(db, same["id"], mark=NAME)
    yield db, usual, same
    db.close()


@pytest.mark.parametrize("key", list(data_reports.REPORTS))
def test_people_with_one_name_keep_a_row_each(two_sites, key):
    db, usual, same = two_sites
    a, b = data_reports.build(db, usual, key), data_reports.build(db, same, key)
    assert [(s.title, len(s.rows)) for s in a.sections] == [(s.title, len(s.rows)) for s in b.sections]
    for before, after in zip(a.sections, b.sections, strict=True):
        repeats = Counter(map(str, after.rows)) - Counter(map(str, before.rows))
        alike = [row for row, n in repeats.items() if n > 1 and NAME in row]
        assert not alike, (key, after.title, alike[:2])


def test_the_shared_name_really_is_in_the_reports(two_sites):
    db, _, same = two_sites
    named = [
        key
        for key in data_reports.REPORTS
        if any(NAME in map(str, r) for s in data_reports.build(db, same, key).sections for r in s.rows)
    ]
    assert len(named) > 5, named
