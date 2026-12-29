"""Since when the demo clients' extra detail (``officesentry/extra_data.py``) has been kept, so its reports have
something in them. One client has it switched off, so its reports say so."""

from __future__ import annotations

from officesentry import extra_data


def leave_off(db, tenant_id: int, by: str, at: str) -> None:
    """Somebody switched it off for the client at ``at``, before anything was collected with it."""
    extra_data.stop(db, tenant_id, by)
    times = dict.fromkeys(("told_at", "stopped_at", "forget_at", "forgotten_at"), at)
    marks = ", ".join(f"{column} = ?" for column in times)
    db.execute(f"UPDATE extra_data_told SET {marks} WHERE tenant_id = ?", (*times.values(), tenant_id))
    db.execute(
        "UPDATE audit_log SET ts = ? WHERE tenant_id = ? AND action = 'extra_data_off'",
        (at, tenant_id),
    )


def keep(db, tenant_id: int, at: str) -> None:
    """All of it is kept for the client from ``at``, which has to be before what's collected with it."""
    before = extra_data.row_for(db, tenant_id)
    extra_data.ensure(db, tenant_id, at)
    if (row := extra_data.row_for(db, tenant_id)) is not None and (before is None or row["id"] != before["id"]):
        db.execute(
            "UPDATE audit_log SET ts = ? WHERE id ="
            " (SELECT MAX(id) FROM audit_log WHERE tenant_id = ? AND action = 'extra_data_on')",
            (at, tenant_id),
        )
