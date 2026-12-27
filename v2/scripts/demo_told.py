"""Which demo clients have been told about the extra data (``officesentry/extra_data.py``), so its reports have
something in them."""

from __future__ import annotations

from officesentry import extra_data


def tell(db, tenant_id: int, when: str) -> None:
    """The client was told about all of it at ``when``, which has to be before its first demo collection."""
    if keys := [i.key for i in extra_data.offered(db, tenant_id)]:
        extra_data.told(db, tenant_id, keys, "demo")
        db.execute("UPDATE extra_data_told SET told_at = ? WHERE tenant_id = ?", (when, tenant_id))
