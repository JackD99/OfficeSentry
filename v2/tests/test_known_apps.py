"""The list of apps recognised by their ID (``known_apps``)."""

import re
from collections import Counter

from officesentry import known_apps
from officesentry.collectors.apps import MICROSOFT_TENANTS


def test_every_app_can_be_checked_and_is_listed_once():
    ids = Counter(a.app_id for a in known_apps.APPS)
    assert [i for i, n in ids.items() if n > 1] == []
    for a in known_apps.APPS:
        assert re.fullmatch(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", a.app_id), a
        assert a.app_id not in MICROSOFT_TENANTS, a
        assert a.source.startswith("https://") and a.name and a.maker, a
        assert a.kind in (known_apps.AI, known_apps.BACKUP), a


def test_an_app_is_found_by_its_id_in_any_case_and_only_as_its_own_kind():
    app = next(a for a in known_apps.APPS if a.kind == known_apps.AI)
    assert known_apps.by_id(app.app_id.upper()) is app
    assert known_apps.by_id(app.app_id, known_apps.AI) is app
    assert known_apps.by_id(app.app_id, known_apps.BACKUP) is None
    assert known_apps.by_id(app.name) is known_apps.by_id(None) is known_apps.by_id("") is None
