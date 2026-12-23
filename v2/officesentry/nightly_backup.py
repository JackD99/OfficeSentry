"""The worker's own database backups (DEPLOY.md, "Backups"): every night, and when someone presses "Back up now".

Every install backs itself up without a crontab line. When, and how many copies to keep, are set on Settings >
Backups; until then they're ``OFFICESENTRY_BACKUP_CRON`` (03:30 in the install's timezone, ``off`` for none) and
``OFFICESENTRY_BACKUP_KEEP`` (7). The worker makes its copy whatever else is in the backups folder: the portal can
write there too, so a file that looks like last night's backup is no reason to skip one. Which nights are done,
and which copies are the worker's, is in its own record, and making and checking them is ``backup_copies.py``.
"""

from __future__ import annotations

import logging

from . import backup_copies, backup_signing, backups, schedule, tasks

log = logging.getLogger(__name__)

NOW = "backup:now"  # the task's key: one at a time, however often the button is pressed


@schedule.periodic("nightly_backup")
def _queue(ctx) -> None:
    try:
        found = backup_copies.look(ctx.conn, ctx.cfg)
    except backup_signing.SigningKeyError as exc:  # told on Settings > Backups and System status
        log.error("No backups are made. %s", exc)
        return
    if slot := backup_copies.due(ctx.conn, ctx.cfg, ctx.now, found):
        # Asked for every minute until the record says it was done: the queue is in the database, which the portal
        # can write, so a task that's gone from it isn't taken to have run. (Queued already, it isn't added again.)
        tasks.enqueue(ctx.conn, "backup", key=f"backup:{slot}")


@tasks.handler("backup")
def _backup(ctx) -> dict:
    # Nothing about which backup this is comes from the task, for the same reason: ``make`` knows what's due.
    try:
        dest, removed = backup_copies.make(ctx.conn, ctx.cfg, "asked")
    except backups.BackupFailed as exc:
        raise tasks.TaskFailed(str(exc)) from exc
    log.info("Saved %s%s", dest.name, f" (removed {len(removed)} older)" if removed else "")
    return {"file": dest.name, "removed": len(removed)}


def back_up_now(conn, user: str) -> int:
    """Queue a copy for the worker to make now, ahead of everything else."""
    return tasks.enqueue(conn, "backup", key=NOW, priority=tasks.PRIORITY_WAITING, user=user)
