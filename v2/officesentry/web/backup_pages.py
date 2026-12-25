"""Settings > Backups: are they working, which copies are there, back up now, when and how many to keep, and the
cloud storage they also go to.

The page shows what the worker published (``backup_copies.published``) and queues work for it: the portal never
makes, reads or offers a copy for download itself, because a backup holds every client's data. It takes the
cloud storage's key and passes it to the worker, sealed: nothing here can read it back.
"""

from __future__ import annotations

import hmac
from datetime import UTC, datetime, timedelta

from flask import Blueprint, abort, current_app, flash, g, jsonify, redirect, render_template, request, url_for

from .. import (
    azure_blob,
    backup_copies,
    backups,
    cloud_backups,
    cloud_log,
    nightly_backup,
    real_clients,
    restoring,
    schedule,
    sso,
    system_health,
    tasks,
)
from ..db import audit, transaction
from ..text import plural
from . import public_demo
from .access import needs
from .confirm import confirm_first, confirmed_lately, microsoft_first
from .current import app_config

bp = Blueprint("backups", __name__, url_prefix="/admin")

EVERY = {1: "Every night", 2: "Twice a day", 4: "Four times a day"}
# Skips the first day's wait. Only for somebody at the server: a button here would do it for an intruder too.
SEND_NOW = "docker compose exec worker python -m officesentry cloud-send-now"
WHY = {"scheduled": "", "asked": "Made by hand", "command": "Made by a command on the server"}
STATES = {
    backup_copies.OK: ("ok", "Good"),
    backup_copies.CHANGED: ("bad", "Changed since it was made"),
    backup_copies.MISSING: ("bad", "Gone from the server"),
}


def _waiting() -> bool:
    return (
        g.db.execute("SELECT 1 FROM tasks WHERE kind = 'backup' AND status IN ('queued', 'running')").fetchone()
        is not None
    )


def _chosen(expr: str) -> tuple[int | None, str]:
    """A schedule as the form has it: how many times a day (None for one the form can't make) and the first."""
    if not backup_copies.EVERY_DAY.fullmatch(expr or ""):
        return None, "03:30"
    minute, hours = expr.split()[:2]
    hours = sorted(int(h) for h in hours.split(","))
    first = f"{hours[0]:02}:{int(minute):02}"
    return (len(hours) if _expression(len(hours), first) == _tidy(expr) else None), first


def _tidy(expr: str) -> str:
    minute, hours, *rest = expr.split()
    return " ".join([str(int(minute)), ",".join(str(h) for h in sorted(int(h) for h in hours.split(","))), *rest])


def _expression(times: int, first: str) -> str | None:
    """``times`` a day from ``first`` (HH:MM), as cron, or None when that isn't what the form sends."""
    try:
        at = datetime.strptime(first, "%H:%M")
    except ValueError:
        return None
    if times not in EVERY:
        return None
    hours = sorted((at.hour + n * 24 // times) % 24 for n in range(times))
    return f"{at.minute} {','.join(map(str, hours))} * * *"


def _cloud(told: dict, d=None) -> dict | None:
    """What the worker last said about the storage that's connected now (``d``, when it's been read already), or
    None when it hasn't said anything."""
    d, cloud = d or cloud_backups.destination(g.db), told.get("cloud") or {}
    return cloud if d and cloud.get("for") == cloud_backups.fingerprint(d) else None


def _failed_lately(cfg, now: datetime) -> dict | None:
    """The last restore, when it didn't work and nobody has restored since: for a day."""
    last = restoring.read(cfg.data_dir)
    at = system_health.parse_ts(last.get("finished_at")) if last.get("state") == restoring.FAILED else None
    return last if at and now - at < timedelta(days=1) else None


def _copies(told: dict, cloud: dict | None) -> list[dict]:
    """Every copy, newest first, once each: ``here`` is what the worker says of the one on this server, and
    ``there`` of the one in the cloud."""
    found = {c["name"]: {**c, "here": c, "there": None} for c in told["copies"]}
    for c in (cloud or {}).get("copies") or []:
        found.setdefault(c["name"], {**c, "here": None})["there"] = c
    tested = (cloud or {}).get("test") or {}
    for c in found.values():
        c["tested"] = tested["at"] if tested.get("ok") and tested.get("name") == c["name"] else None
    return sorted(found.values(), key=lambda c: c.get("made_at") or "", reverse=True)


def _found(cfg, now: datetime) -> dict:
    """Everything the page says about this server and its worker. The public demo makes its own up."""
    return {
        "told": backup_copies.published(g.db) or {"copies": [], "others": [], "last": {}, "signed": False},
        "storage": cloud_backups.destination(g.db),
        "jobs": {k: j for k, j in backups.read_status(cfg.data_dir).items() if not j.get("off")},
        "check": system_health.check_backup(g.db, cfg, now),
        "worker": system_health.check_worker(g.db, cfg, now),
        "expr": backup_copies.cron(g.db, cfg),
        "keep": backup_copies.keep(g.db, cfg),
        "timezone": cfg.timezone,
        "failed": _failed_lately(cfg, now),
        "waiting": _waiting(),
        "cloud_busy": tasks.pending(g.db, nightly_backup.CLOUD),
    }


@bp.get("/backups")
@needs("system.manage")
def index():
    now = datetime.now(UTC)
    found = public_demo.backups(now) if g.public_demo else _found(app_config(), now)
    told, jobs, storage, expr, keep = (found[k] for k in ("told", "jobs", "storage", "expr", "keep"))
    times, first = _chosen(expr)
    cloud = _cloud(told, storage)
    newest = next(iter(backup_copies.good(told)), None)
    return render_template(
        "backups.html",
        check=found["check"],
        worker=found["worker"],
        copies=_copies(told, cloud),
        cloud=cloud,
        cloud_busy=found["cloud_busy"],
        storage=storage,
        provider=cloud_backups.provider_name(storage) if storage else None,
        note=_sheet(storage, key=False) if storage else None,
        key_code=cloud_backups.key_code(storage["recovery_public"]) if storage else None,
        key_ends=_day(azure_blob.ends(storage["key_id"])) if storage else None,
        kept_days=cloud_backups.LOCKED.days,
        waits=cloud_backups.waits_until(cloud, now) if cloud else None,
        send_now=SEND_NOW,
        log_wanted=storage is not None and cloud_log.wanted(g.db),
        log_copied=(cloud or {}).get("log") or {},
        log_locked=cloud_log.LOCKED.days,
        others=told.get("others") or [],
        safety=sorted(told.get("safety") or [], key=lambda c: c["made_at"], reverse=True),
        restore_failed=found["failed"],
        signed=told.get("signed"),
        newest=newest,
        newest_sent=newest is not None and newest["name"] in [c["name"] for c in (cloud or {}).get("copies") or []],
        offsite=jobs.get("offsite"),
        copied_by_hand=real_clients.kept_elsewhere(g.db),
        tested=jobs.get("restore_check"),
        next_at=schedule.iso(schedule.next_fire(expr, found["timezone"], now)) if expr else None,
        expr=expr,
        when=backup_copies.when(expr) if expr else None,
        times=times,
        first=first,
        keep=keep,
        keep_asked=backup_copies.KEEP_ASKED,
        keep_choices=sorted({*backup_copies.KEEP_CHOICES, keep}),
        every=EVERY,
        states=STATES,
        why=WHY,
        waiting=found["waiting"],
        size=system_health.size_text,
        timezone=found["timezone"],
    )


def _day(when: datetime | None) -> str | None:
    return f"{when.day} {when:%B %Y}" if when else None


@bp.post("/backups/now")
@needs("system.manage")
def now():
    server_only = request.form.get("where") == "server" and cloud_backups.destination(g.db) is not None
    with transaction(g.db):
        if not _waiting():
            nightly_backup.back_up_now(g.db, g.user["username"], server_only)
            audit(g.db, g.user["username"], "backup_requested", detail="on this server only" if server_only else None)
    return redirect(url_for("backups.index"))


@bp.get("/backups/progress")
@needs("system.manage")
def progress():
    """Asked by the page while a backup is being made, to show the new copy when it's there."""
    return jsonify(done=not _waiting() and tasks.pending(g.db, nightly_backup.CLOUD) is None)


@bp.post("/backups/schedule")
@needs("system.manage", kind="admin")
@confirm_first("change when backups are made")
def save():
    if g.public_demo:
        abort(404)
    expr = _expression(request.form.get("times", type=int), request.form.get("first", ""))
    keep = request.form.get("keep", type=int)
    old_expr, old_keep = backup_copies.cron(g.db, app_config()), backup_copies.keep(g.db, app_config())
    if keep != old_keep and keep not in backup_copies.KEEP_CHOICES:
        keep = None
    if expr is None or keep is None:
        flash("Choose how often, a time and how many copies to keep.", "error")
        return redirect(url_for("backups.index"))
    changed = []
    if not old_expr or expr != _tidy_or(old_expr):
        changed.append(f"backs up {backup_copies.when(expr)}")
    if keep != old_keep:
        changed.append(f"keeps {plural(keep, 'copy', 'copies')} (was {old_keep})")
    with transaction(g.db):
        backup_copies.store_setting(g.db, backup_copies.CRON, expr)
        backup_copies.store_setting(g.db, backup_copies.KEEP, str(keep))
        if changed:
            audit(g.db, g.user["username"], "backup_schedule_updated", detail="; ".join(changed))
    flash("Backup schedule saved." if changed else "Nothing changed.", "success")
    return redirect(url_for("backups.index"))


def _tidy_or(expr: str) -> str:
    return _tidy(expr) if backup_copies.EVERY_DAY.fullmatch(expr) else expr


# -- Cloud storage ---------------------------------------------------------------------------------------

# How to make a bucket that can lock files, and a key for it alone, at each provider.
GUIDES = (
    (
        "Backblaze B2",
        "Buckets, Create a Bucket. Keep it Private, and set Object Lock to Enable.",
        "The bucket's Endpoint is the address to enter here.",
        "Application Keys, Add a New Application Key. Choose this bucket only, and Read and Write.",
        "The key can only be seen once. Its keyID and applicationKey go in here.",
    ),
    (
        "Wasabi",
        "Create Bucket. Turn on Bucket Versioning, then Object Locking.",
        "The address is s3.<region>.wasabisys.com, with the bucket's region.",
        "Make a user with programmatic access that can only use this bucket, and copy its access key and secret key.",
    ),
    (
        "Amazon S3",
        "Create bucket. Block all public access, and under Advanced settings turn on Object Lock.",
        "The address is s3.<region>.amazonaws.com, with the bucket's region.",
        "In IAM, make a user for this bucket alone that may use s3:ListBucketVersions, GetObject, GetObjectVersion, "
        "PutObject, PutObjectRetention, GetObjectRetention, DeleteObject and DeleteObjectVersion, then an access key.",
    ),
    (
        "Azure Blob Storage",
        "Use a storage account of your own company's, never a client's. Under Data protection, turn on versioning for "
        "blobs. It can't have a hierarchical namespace.",
        "Containers, Add container. Under Advanced, turn on version-level immutability support. Leave the default "
        "policy alone: Office Sentry locks each file itself.",
        "The address is <account>.blob.core.windows.net, with the storage account's name.",
        "Open Cloud Shell, at the top of the Azure portal, and run this with your own names and a date a year or more "
        "away:\naz storage container generate-sas --account-name <account> --name <container> --permissions rwdxli "
        "--expiry 2028-12-31 --https-only --auth-mode key -o tsv",
        "What it prints is the SAS token to enter here. It opens this container alone. Office Sentry tells you a month "
        "before it ends.",
    ),
    (
        "Hetzner",
        "Object Storage. Object Lock has to be on from the start: if Create Bucket doesn't offer it, make the bucket "
        "with the command on Hetzner's page about Object Lock.",
        "The address is <location>.your-objectstorage.com, such as fsn1.your-objectstorage.com.",
        "Security, S3 credentials, Generate credentials. They open every bucket in the project, so use one project "
        "for this bucket alone.",
    ),
)


def _sheet(stored=None, key: bool = True) -> str:
    """What Copy puts beside the recovery key: all that's needed to find and check the copies from a new server.
    ``{key}``, ``{code}`` and ``{where}`` (from the form's own fields) are filled in by the browser
    (``recovery.js``)."""
    signer = (backup_copies.published(g.db) or {}).get("signer")
    lines = ["Office Sentry cloud backups"]
    if key:
        lines += ["Recovery key: {key}", "Key code: {code}"]
    else:
        lines.append(f"Key code: {cloud_backups.key_code(stored['recovery_public'])}")
    if stored:
        lines += [f"Storage: {stored['endpoint']}", f"Bucket: {stored['bucket']}"]
        if stored["provider"] != "azure":
            lines.append(f"Region: {stored['region']}")
    else:
        lines.append("{where}")
    if signer:
        lines.append(f"Signature check: {signer}")
    lines.append("How to use it: DEPLOY.md, Restoring from the cloud")
    return "\n".join(lines)


def _connect_page(form: dict, stored, ask_first: bool = False) -> str:
    if cloud_backups.recipient_problem(form["recovery_public"]):
        form = {**form, "recovery_public": ""}  # a private key pasted there by mistake isn't sent back
    form = {**form, "endpoint": form["endpoint"].partition("?")[0]}  # nor a SAS token pasted with its address
    guides = [{"name": name, "steps": steps} for name, *steps in GUIDES]
    return render_template(
        "backup_cloud.html",
        form=form,
        stored=stored,
        guides=guides,
        sheet=_sheet(),
        ask_first=ask_first,
        ask_password=sso.has_password(g.user) and not confirmed_lately(),
        locked_days=cloud_backups.LOCKED.days,
        nightly_days=cloud_backups.NIGHTLY.days,
    )


FIELDS = ("endpoint", "bucket", "region", "key_id", "recovery_public")


@bp.get("/backups/cloud")
@needs("system.manage", kind="admin")
def cloud():
    stored = cloud_backups.destination(g.db)
    form = {k: stored[k] if stored else "" for k in FIELDS}
    form["endpoint"] = form["endpoint"].removeprefix("https://")
    return _connect_page(form, stored, ask_first=microsoft_first())


def _sent(stored) -> tuple[dict, dict, str | None, str | None]:
    """The connect form as it was sent: what was typed, the storage that makes, its key (None to keep the one stored)
    and what's wrong with it."""
    typed = {k: request.form.get(k, "").strip() for k in FIELDS}
    fields, secret = cloud_backups.filled_in(typed, request.form.get("secret", "").strip() or None)
    if stored:  # changed on its own page, because the browser has to make it
        fields["recovery_public"] = stored["recovery_public"]
    return typed, fields, secret, _problem(fields, secret, stored)


# The page that asks for a password carries the form it interrupts. So only a form that would be saved is
# interrupted: a private key pasted where the public one goes is refused by the view, and never sent back.
def _storage_is_right() -> bool:
    return _asked()[-1] is None


def _asked() -> tuple:
    """The stored row, and what the form asks for against it (``_sent``). Worked out once for a request, so what's
    saved is what was looked at before the password was asked for."""
    if "cloud_asked" not in g:
        stored = cloud_backups.destination(g.db)
        g.cloud_asked = (stored, *_sent(stored))
    return g.cloud_asked


REASONS = ("lost", "leaked")  # for a new recovery key


def _recovery_key_is_right() -> bool:
    public, why = (request.form.get(f, "").strip() for f in ("recovery_public", "why"))
    return cloud_backups.recipient_problem(public) is None and why in REASONS


@bp.post("/backups/cloud")
@needs("system.manage", kind="admin")
@confirm_first("change where backups go", when=_storage_is_right, again={"secret": "The storage's secret key, again"})
def save_cloud():
    if g.public_demo:
        abort(404)
    stored, typed, fields, secret, problem = _asked()
    if problem:
        flash(problem, "error")
        return _connect_page(typed, stored), 400
    same = stored and (stored["endpoint"], stored["bucket"]) == (fields["endpoint"], fields["bucket"])
    with transaction(g.db):
        cloud_backups.save(g.db, current_app.extensions["officesentry.vault"], fields, secret, g.user["username"])
        nightly_backup.check_cloud_now(g.db, g.user["username"])
        audit(
            g.db,
            g.user["username"],
            "backup_cloud_changed" if stored else "backup_cloud_connected",
            detail=f"{fields['bucket']} at {fields['endpoint']}",
        )
    said = "" if same else " Nothing else goes there for a day."
    flash(f"Saved. Office Sentry is checking the storage now.{said}", "success")
    return redirect(url_for("backups.index"))


def _problem(fields: dict, secret: str | None, stored) -> str | None:
    if problem := cloud_backups.storage_problem(fields, secret):
        return problem
    same = stored and all(fields[k] == stored[k] for k in ("endpoint", "bucket", "key_id"))
    if secret is None and not same:
        return "Enter the secret key too: the one saved only works for the storage it was saved for."
    return cloud_backups.recipient_problem(fields["recovery_public"])


@bp.post("/backups/cloud/check")
@needs("system.manage")
def check_cloud():
    if g.public_demo or cloud_backups.destination(g.db) is None:
        abort(404)
    nightly_backup.check_cloud_now(g.db, g.user["username"])
    return redirect(url_for("backups.index"))


@bp.post("/backups/cloud/send")
@needs("system.manage")
def send_newest():
    """The newest backup, when it isn't in the cloud yet. In the first day it waits like any other."""
    if g.public_demo or cloud_backups.destination(g.db) is None:
        abort(404)
    with transaction(g.db):
        nightly_backup.send_newest_now(g.db, g.user["username"])
        audit(g.db, g.user["username"], "backup_send_requested")
    return redirect(url_for("backups.index"))


@bp.post("/backups/cloud/test")
@needs("system.manage")
def test_cloud():
    if g.public_demo or cloud_backups.destination(g.db) is None:
        abort(404)
    if cloud_backups.just_tested((backup_copies.published(g.db) or {}).get("cloud") or {}, datetime.now(UTC)):
        flash("The newest cloud copy passed its test less than an hour ago.", "info")
        return redirect(url_for("backups.index"))
    with transaction(g.db):
        nightly_backup.test_cloud_now(g.db, g.user["username"])
        audit(g.db, g.user["username"], "backup_test_requested")
    return redirect(url_for("backups.index"))


@bp.post("/backups/cloud/off")
@needs("system.manage", kind="admin")
@confirm_first("turn off cloud backups")
def cloud_off():
    if g.public_demo or (stored := cloud_backups.destination(g.db)) is None:
        abort(404)
    with transaction(g.db):
        cloud_backups.disconnect(g.db)
        audit(
            g.db, g.user["username"], "backup_cloud_disconnected", detail=f"{stored['bucket']} at {stored['endpoint']}"
        )
    flash("Cloud backups are off. The copies already there stay until you delete them at your provider.", "success")
    return redirect(url_for("backups.index"))


@bp.post("/backups/cloud/log")
@needs("system.manage", kind="admin")
@confirm_first("copy the activity log to the cloud storage")
def cloud_log_on():
    return _switch_log(True, "On. The worker sends the first entries in a minute or two.")


@bp.post("/backups/cloud/log/off")
@needs("system.manage", kind="admin")
@confirm_first("turn off the copy of the activity log")
def cloud_log_off():
    return _switch_log(False, "Off, once this change has gone too. The copy already there stays until it's a year old.")


def _switch_log(on: bool, said: str):
    if g.public_demo or (stored := cloud_backups.destination(g.db)) is None:
        abort(404)
    with transaction(g.db):
        if cloud_log.wanted(g.db) != on:
            cloud_log.switch(g.db, on)
            where = f"{stored['bucket']} at {stored['endpoint']}"
            audit(g.db, g.user["username"], "backup_cloud_log_on" if on else "backup_cloud_log_off", detail=where)
    flash(said, "success")
    return redirect(url_for("backups.index"))


@bp.post("/backups/cloud/stop")
@needs("system.manage", kind="admin")
def cloud_stop():
    """For an Administrator who was told of a change that nobody on the team made. Quicker than ``cloud_off``: it
    doesn't ask who they are, since it only keeps data from leaving, and is only there for the first day."""
    if g.public_demo or cloud_backups.destination(g.db) is None:
        abort(404)
    cloud = _cloud(backup_copies.published(g.db) or {})
    if cloud and cloud_backups.waits_until(cloud, datetime.now(UTC)) is None:
        flash("Copies are going there already. Turn cloud backups off under Cloud storage.", "error")
        return redirect(url_for("backups.index"))
    _stop(g.user["username"])
    flash(
        "Cloud backups are stopped. Now find out who made the change, in the activity log, and reset their sign-in "
        "before you connect storage again.",
        "success",
    )
    return redirect(url_for("backups.index"))


def _stop(user: str | None) -> None:
    with transaction(g.db):
        if (stored := cloud_backups.destination(g.db)) is not None:
            cloud_backups.disconnect(g.db)
            audit(g.db, user, "backup_cloud_stopped", detail=f"{stored['bucket']} at {stored['endpoint']}")


@bp.route("/backups/stop/<code>", methods=["GET", "POST"])
def stop_from_alert(code: str):
    """The button in the alert every Administrator gets when cloud storage or the recovery key changes. It works
    without signing in, because whoever made the change may have locked them out, and all it can do is keep data from
    leaving. The code is good for that one change, and only until copies go. Opening the page does nothing, since
    mail filters open links too."""
    cloud = _cloud(backup_copies.published(g.db) or {})
    good = cloud and cloud_backups.waits_until(cloud, datetime.now(UTC)) is not None
    right = cloud_backups.stop_code(app_config(), cloud) if good else ""
    # Compared as bytes: a code can hold anything, and compare_digest refuses text that isn't plain letters.
    if g.public_demo or not good or not hmac.compare_digest(code.encode("utf-8", "replace"), right.encode()):
        return render_template("backup_stop.html", state="over"), 404
    if request.method == "POST":
        _stop(g.user["username"] if g.user else None)
        return render_template("backup_stop.html", state="stopped")
    return render_template("backup_stop.html", state="ask", key=cloud["changed"] == "key")


@bp.get("/backups/recovery-key")
@needs("system.manage", kind="admin")
def recovery_key():
    if (stored := cloud_backups.destination(g.db)) is None:
        abort(404)
    return _recovery_page(stored, ask_first=microsoft_first())


def _recovery_page(stored, ask_first: bool = False) -> str:
    why, public = (request.form.get(f, "").strip() for f in ("why", "recovery_public"))
    if cloud_backups.recipient_problem(public):  # a private key pasted there by mistake isn't sent back
        public = ""
    return render_template(
        "backup_recovery_key.html", sheet=_sheet(stored), why=why, public=public, ask_first=ask_first
    )


@bp.post("/backups/recovery-key")
@needs("system.manage", kind="admin")
@confirm_first("change the recovery key", when=_recovery_key_is_right)
def save_recovery_key():
    if g.public_demo or (stored := cloud_backups.destination(g.db)) is None:
        abort(404)
    public = request.form.get("recovery_public", "").strip()
    why = request.form.get("why")
    if problem := cloud_backups.recipient_problem(public):
        flash(problem, "error")
        return _recovery_page(stored), 400
    if why not in REASONS:
        flash("Choose why you're making a new key.", "error")
        return _recovery_page(stored), 400
    with transaction(g.db):
        vault = current_app.extensions["officesentry.vault"]
        fields = {**dict(stored), "recovery_public": public}
        cloud_backups.save(g.db, vault, fields, None, g.user["username"], leaked=why == "leaked")
        detail = "somebody else may have the one before" if why == "leaked" else None
        audit(g.db, g.user["username"], "backup_recovery_key_changed", detail=detail)
    if why == "leaked":
        said = "No copies go to the cloud for a day, then they open with this key alone. Change the storage key too."
    else:
        said = "Copies open with this key from a day from now, and with the one before until then."
    flash(f"Saved. {said}", "success")
    return redirect(url_for("backups.index"))
