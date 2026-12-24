"""The worker's own database backups (DEPLOY.md, "Backups"): every night, and when someone presses "Back up now".

Every install backs itself up without a crontab line. When, and how many copies to keep, are set on Settings >
Backups; until then they're ``OFFICESENTRY_BACKUP_CRON`` (03:30 in the install's timezone, ``off`` for none) and
``OFFICESENTRY_BACKUP_KEEP`` (7). The worker makes its copy whatever else is in the backups folder: the portal can
write there too, so a file that looks like last night's backup is no reason to skip one. Which nights are done,
and which copies are the worker's, is in its own record, and making and checking them is ``backup_copies.py``. With
cloud storage connected, each copy goes there too as soon as it's made (``cloud_backups.py``).
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from . import backup_copies, backup_signing, backups, cloud_backups, schedule, tasks

log = logging.getLogger(__name__)

CLOUD = "backup:cloud"  # likewise for what talks to the cloud storage
CLOUD_WORK = {"check": cloud_backups.check, "copy": cloud_backups.send, "test": cloud_backups.test}
NOW = "backup:now"  # the task's key: one at a time, however often the button is pressed


@schedule.periodic("nightly_backup")
def _queue(ctx) -> None:
    try:
        found = backup_copies.look(ctx.conn, ctx.cfg)
        if cloud_backups.due(ctx.conn, ctx.cfg, ctx.now):
            tasks.enqueue(ctx.conn, "cloud_backup", key=CLOUD)
    except cloud_backups.CloudError as exc:  # its own key can't be read, say: never why a night is missed
        log.error("%s", exc)
    except backup_signing.SigningKeyError as exc:  # told on Settings > Backups and System status
        log.error("No backups are made. %s", exc)
        return
    if slot := backup_copies.due(ctx.conn, ctx.cfg, ctx.now, found):
        # Asked for every minute until the record says it was done: the queue is in the database, which the portal
        # can write, so a task that's gone from it isn't taken to have run. (Queued already, it isn't added again.)
        tasks.enqueue(ctx.conn, "backup", key=f"backup:{slot}")


@tasks.handler("backup")
def _backup(ctx) -> dict:
    # Nothing about which backup this is comes from the task, for the same reason: ``make`` knows what's due, and only
    # listens to ``server_only`` for one that isn't.
    server_only = ctx.payload.get("server_only") is True
    try:
        dest, removed = backup_copies.make(ctx.conn, ctx.cfg, "asked", server_only=server_only)
    except backups.BackupFailed as exc:
        raise tasks.TaskFailed(str(exc)) from exc
    log.info("Saved %s%s", dest.name, f" (removed {len(removed)} older)" if removed else "")
    try:  # for the button, now rather than at the next minute: the page goes from the one to the other
        if ctx.task["key"] == NOW and cloud_backups.due(ctx.conn, ctx.cfg, datetime.now(UTC)):
            tasks.enqueue(ctx.conn, "cloud_backup", key=CLOUD, priority=ctx.task["priority"])
    except cloud_backups.CloudError as exc:  # it's looked at again every minute (``_queue``), and told there
        log.error("%s", exc)
    return {"file": dest.name, "removed": len(removed)}


@tasks.handler("cloud_backup")
def _cloud(ctx) -> dict:
    """What the cloud storage needs (``cloud_backups.due``), which may be more than one thing."""
    cloud_backups.clear_work(ctx.cfg)
    asked = ctx.payload.get("asked") if ctx.payload.get("asked") in CLOUD_WORK else ""
    if asked == "copy":
        cloud_backups.include_newest(ctx.conn, ctx.cfg)
    done, kind = [], "check" if asked == "check" else cloud_backups.due(ctx.conn, ctx.cfg, datetime.now(UTC), asked)
    while kind and kind not in done:
        done.append(kind)
        try:
            result = CLOUD_WORK[kind](ctx.conn, ctx.cfg, ctx.vault, ctx.progress)
        except cloud_backups.CloudError as exc:
            raise tasks.TaskFailed(str(exc)) from exc
        if kind != "copy" and not result["ok"]:
            raise tasks.TaskFailed(result["error"])
        kind = cloud_backups.due(ctx.conn, ctx.cfg, datetime.now(UTC), asked)
    return {"done": done}


def check_cloud_now(conn, user: str) -> int:
    """Queue a try of the cloud storage, and the first copy to it if that works."""
    return _cloud_now(conn, user, "check")


def send_newest_now(conn, user: str) -> int:
    """Queue the newest backup for the cloud storage, also one that was made for this server alone."""
    return _cloud_now(conn, user, "copy")


def test_cloud_now(conn, user: str) -> int:
    """Queue the weekly test of the newest cloud copy for now."""
    return _cloud_now(conn, user, "test")


def _cloud_now(conn, user: str, asked: str) -> int:
    priority = tasks.PRIORITY_WAITING
    return tasks.enqueue(conn, "cloud_backup", key=CLOUD, payload={"asked": asked}, priority=priority, user=user)


def back_up_now(conn, user: str, server_only: bool = False) -> int:
    """Queue a copy for the worker to make now, ahead of everything else. With ``server_only`` it doesn't go to cloud
    storage until somebody asks (``send_newest_now``)."""
    payload = {"server_only": True} if server_only else None
    return tasks.enqueue(conn, "backup", key=NOW, payload=payload, priority=tasks.PRIORITY_WAITING, user=user)
