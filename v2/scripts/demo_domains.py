"""The demo's domain names: when each one runs out, as if their registries had answered.

Used by ``demo_data.py`` and ``demo_msp.py``. Every name ends in ``.example``, which nobody can register and no
registry answers for, so the answers are stored here and nobody is asked. The companies the names are registered with
are made up.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from officesentry import domain_lookups, domain_names, store
from officesentry.collectors.domain_registration import held

REGISTRARS = (
    "Harbour IT Domains",
    "Mapleway Names",
    "Quill & Dot",
    "Harbour IT Domains",
    "Northgate Registry Services",
)
STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _servers(who: str) -> list[str]:
    base = who.lower().replace(" & ", "-").replace(" ", "")
    return [f"ns1.{base}.example", f"ns2.{base}.example"]


def _row(
    found: domain_names.Lookup, covers: list[str], n: int, now: datetime, ends: int | None = None, **facts
) -> dict:
    """The stored answer about the demo's ``n``th name, which runs out ``ends`` days from now."""
    who = REGISTRARS[n % len(REGISTRARS)]
    ends = 110 + (n * 83) % 610 if ends is None else ends
    asked = (now - timedelta(days=n % 7 if ends > domain_names.SOON else 0, hours=5)).strftime(STAMP)
    return {
        **domain_names.EMPTY,
        "outcome": domain_names.READ,
        "reason": "",
        "names": covers,
        "ending": found.ending,
        "expires": (now + timedelta(days=ends)).date().isoformat(),
        "registered": (now + timedelta(days=ends - 365 * (4 + n % 14))).date().isoformat(),
        "registrar": who,
        "nameServers": _servers(who),
        "checkedAt": asked,
        "triedAt": asked,
        **facts,
    }


def _stories(now: datetime) -> list[dict]:
    """What there is to say about the first clients' main names. Every other name is in date."""
    moved = (now - timedelta(days=9)).date().isoformat()
    return [
        {"ends": 23},
        {"nameServersChanged": moved, "nameServersBefore": _servers("Old Mill Hosting")},
        {"ends": 352, "statuses": [domain_names.AUTO_RENEWED]},
        {"ends": 64},
        {},
        {"ends": -4},
        {"ends": 81},
    ]


def fill(db, ids: list[int]) -> None:
    """Lookups switched on, and every client's names looked up in the last week."""
    now = datetime.now(UTC)
    domain_lookups.switch(db, True, "demo")
    stories = _stories(now)
    known: dict[str, dict] = {}  # some clients share a parked name, which has one answer
    for client, tenant_id in enumerate(ids):
        rows = {}
        for i, (found, covers) in enumerate(held(db, tenant_id).items()):
            story = stories[client] if i == 0 and client < len(stories) else {}
            rows[found.name] = known.setdefault(found.name, _row(found, covers, len(known), now, **story))
        run = store.enqueue_run(db, tenant_id, domain_names.COLLECTOR)
        store.add_objects(db, run, domain_names.KIND, list(rows.items()))
        store.finish_run(db, run, "succeeded", None)
