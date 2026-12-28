"""Which demo clients have been told about the extra data (``officesentry/extra_data.py``), so its reports have
something in them. Callers leave a few out, whose reports say they haven't been."""

from __future__ import annotations

from officesentry import extra_data


def tell(db, tenant_id: int, at: str) -> None:
    """The client was told about all of it at ``at``, which has to be before its first demo collection."""
    if not (keys := [i.key for i in extra_data.offered(db, tenant_id)]):
        return
    extra_data.told(db, tenant_id, keys, "demo")
    db.execute("UPDATE extra_data_told SET told_at = ? WHERE tenant_id = ?", (at, tenant_id))
    db.execute("UPDATE audit_log SET ts = ? WHERE tenant_id = ? AND action = 'extra_data_on'", (at, tenant_id))
