"""The demo clients who have been told about extra data (``officesentry/extra_data.py``), ticked just before their last
collection, so that keeps it."""

from __future__ import annotations

from officesentry import extra_data


def tell(db, tenant_id: int, who: str) -> None:
    if items := extra_data.offered(db, tenant_id):
        extra_data.told(db, tenant_id, [i.key for i in items], who)
