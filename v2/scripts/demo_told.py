"""Which demo clients have been told about the extra data (``officesentry/extra_data.py``), so its reports have
something in them. Callers leave a few out, whose reports say they haven't been."""

from __future__ import annotations

from officesentry import extra_data


def tell(db, tenant_id: int, at: str) -> None:
    """The client was told about all of it at ``at``, which has to be before what's collected with it. Told again once
    there's more, such as with the audit log add-on on, the first tick ends as the longer one starts."""
    if not extra_data.not_told(db, tenant_id):
        return
    before = extra_data.row_for(db, tenant_id)
    extra_data.told(db, tenant_id, [i.key for i in extra_data.offered(db, tenant_id)], "demo")
    db.execute("UPDATE extra_data_told SET told_at = ? WHERE tenant_id = ? AND stopped_at IS NULL", (at, tenant_id))
    if before:
        db.execute("UPDATE extra_data_told SET stopped_at = ? WHERE id = ?", (at, before["id"]))
    db.execute(
        "UPDATE audit_log SET ts = ? WHERE id ="
        " (SELECT MAX(id) FROM audit_log WHERE tenant_id = ? AND action = 'extra_data_on')",
        (at, tenant_id),
    )
