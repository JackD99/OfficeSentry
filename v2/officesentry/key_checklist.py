"""Replacing every key: a checklist of everything secret this installation holds or depends on, in the order to
replace it, for after a break-in or as a yearly tidy-up. Settings → Something's wrong → Replace every key.

The order matters: whoever still has the server or its keys can read each new key as it's made, so those come first.

**A step is done when the old key no longer works**, not when there's a new one. Office Sentry ticks what it can see
for itself (``Seen.done``): its own keys changed, every sign-in reset, a certificate gone from the app registration.
Where it can't see that, a person answers ``Step.ask``, and their name is kept with it. A certificate can't be ticked
while the one from the start is still in use (``Seen.blocks``).

Nothing here shows or stores a secret. ``baseline`` holds the thumbprints and the worker's public key ID as they were
at the start, and which recovery key and storage key the cloud backups used. ``Step.covers`` names what each step
replaces, and ``tests/test_key_checklist.py`` fails when something encrypted, a kind of token or a key in a key file
has no step.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from . import (
    alerts,
    autotask,
    cloud_backups,
    mailer,
    new_rows,
    outside_services,
    own_app,
    reset_access,
    sso,
    store,
    system_health,
    tenant_keys,
    totp,
)
from .auditlog import addon
from .db import audit, transaction, utcnow

SERVER, LEAK, ROUTINE = "server", "leak", "routine"
REASONS = {
    SERVER: "The server was broken into",
    LEAK: "A key or password may have leaked",
    ROUTINE: "It's time for new ones",
}

OUTSIDE, KEYS, SIGN_INS, APPS, REST = "outside", "keys", "sign_ins", "apps", "rest"
GROUPS = {
    OUTSIDE: ("Around the server", "Whoever still has these can read every new key you make, so they come first."),
    KEYS: ("The server's own keys", "They protect everything Office Sentry stores, the new certificates included."),
    SIGN_INS: ("Every sign-in", "So nobody is still in when the rest is replaced."),
    APPS: ("Your apps in Microsoft Entra", "The old certificate works until it's deleted there."),
    REST: ("Everything else", "What Office Sentry sends with, and where it posts."),
}

# Encrypted for a few minutes and useless after, so there's nothing to replace.
SHORT_LIVED = ("column setup_sign_ins.device_code_enc",)
# Lets nobody in and reads nothing: with the database as well, it only says whether a row somebody already knows of was
# on a list (``new_rows``). A new one would start every one of those lists again.
OPENS_NOTHING = tuple(f"setting {k}" for k in new_rows.ENCRYPTED_KEYS)


@dataclass(frozen=True)
class Seen:
    """What Office Sentry can tell about a step by itself."""

    done: bool = False
    text: str = ""
    blocks: bool = False  # it can see the old one still works, so nobody can tick it


@dataclass(frozen=True)
class Step:
    key: str
    group: str
    title: str
    how: tuple[str, ...]
    ask: str = ""  # what ticking it says; "" when only Office Sentry can tell
    command: str = ""
    link: tuple = ()  # (endpoint, its arguments, the button's words)
    covers: tuple[str, ...] = ()  # "column table.name", "setting key", "file entry", "token kind"
    seen: Seen = Seen()


@dataclass(frozen=True)
class Line:
    """A step and where it stands: ``state`` is done, left_out or open."""

    step: Step
    state: str
    by: str = ""  # "" when Office Sentry saw it for itself
    at: str = ""


def _setting(conn, key: str) -> str:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return (row["value"] if row else "") or ""


def _since_restore(conn, began: str) -> str:
    """When this began, or the last restore since: a backup brings back passwords and tokens from before it, so what
    was done earlier proves nothing. One that reset every sign-in itself doesn't count."""
    row = conn.execute(
        "SELECT MAX(ts) FROM audit_log WHERE ts >= ? AND action = 'backup_restored' AND instr(detail, ?) = 0",
        (began, reset_access.WITH_RESTORE),
    ).fetchone()
    return row[0] or began


def _logged(conn, since: str, *actions: str) -> str:
    """When one of ``actions`` was last logged after ``since``, or ""."""
    marks = ",".join("?" * len(actions))
    row = conn.execute(
        f"SELECT MAX(ts) FROM audit_log WHERE ts >= ? AND action IN ({marks})", (since, *actions)
    ).fetchone()
    return row[0] or ""


def baseline(conn) -> dict:
    """What tells an old key from a new one later. All of it public: thumbprints, and the ID of a public key."""
    public = tenant_keys.published(conn)
    mail = mailer.mail_settings(conn)
    cloud = cloud_backups.destination(conn)
    return {
        "worker": tenant_keys.key_id(public) if public else "",
        "certificates": {str(c["id"]): c["thumbprint"] for c in store.list_connections(conn, None)},
        "sso": sso.settings(conn).get("sso_thumbprint") or "",
        "mail": mail.get("graph_thumbprint") or "",
        "recovery": cloud["recovery_public"] if cloud else "",
        "storage": cloud["key_id"] if cloud else "",
        "services": {c["service"].key: c["change"] for c in outside_services.connected(conn)},
    }


# -- The steps ------------------------------------------------------------------------------------------------------


def _around() -> list[Step]:
    return [
        Step(
            "hosting",
            OUTSIDE,
            "The hosting account",
            (
                "Change its password, check its two-step sign-in is yours, and sign out its other sessions.",
                "Delete its old API keys, and any people or server consoles you don't know.",
            ),
            "The old password and API keys no longer work",
        ),
        Step(
            "ssh",
            OUTSIDE,
            "The server's SSH keys",
            (
                "Make a new key on your own computer and add it to the server.",
                "Then take every other line out of authorized_keys, for each account on the server that has one.",
            ),
            "Only new SSH keys can sign in to the server",
        ),
        Step(
            "github",
            OUTSIDE,
            "GitHub, and any deploy key on the server",
            (
                "If you deploy from your own copy on GitHub: change that account's password and two-step sign-in, and "
                "delete its old access tokens.",
                "Make a new deploy key, and new secrets for the workflows that sign in to the server. Delete the old.",
            ),
            "The old deploy keys and tokens are deleted",
        ),
    ]


def _recovery_key(d, was: dict) -> Step:
    """Before the server's own keys: each copy sent to the cloud carries those, opened by this one."""
    same = d["recovery_public"] == was.get("recovery")
    return Step(
        "recovery",
        KEYS,
        "The recovery key for cloud backups",
        (
            "Make a new one under Backups, and say whether somebody else may have the old one. Print its sheet, and "
            "keep it away from the server.",
            "The old key still opens every copy made with it. Once you have good copies made with the new one, delete "
            "the older ones at your storage provider.",
        ),
        "The copies the old key opens are deleted, or nobody else can reach them",
        link=("backups.recovery_key", {}, "Change the recovery key"),
        seen=Seen(text="Still the key from when you started", blocks=True)
        if same
        else Seen(text="A new one is in use"),
    )


def _own_keys(conn, began: str, was: dict, distrust: bool) -> list[Step]:
    at = _logged(conn, began, "keys_rotated")
    cloud = cloud_backups.destination(conn)
    steps = [
        *([_recovery_key(cloud, was)] if cloud else []),
        Step(
            "encryption",
            KEYS,
            "The encryption and session keys",
            (
                "Run this on the server, in the folder with docker-compose.yml. Everyone has to sign in again.",
                "It changes the worker's keys too, which is the next step. Then restart, and save new copies of "
                "secrets.json and tenant-keys.json away from the server.",
                "If your keys are in environment variables, change them there instead (DEPLOY.md, Rotating keys).",
            ),
            "The old keys are gone from the server's settings",
            command="docker compose exec worker python -m officesentry rotate-keys --new"
            + (" --distrust-old-backups" if distrust else "")
            + "\ndocker compose restart",
            covers=("file secret_key", "file encryption_keys"),
            seen=Seen(True, "Office Sentry made new ones") if at else Seen(),
        ),
    ]
    if public := tenant_keys.published(conn):
        changed = tenant_keys.key_id(public) != was.get("worker")
        both = _logged(conn, began, "worker_keys_rotated")
        steps.append(
            Step(
                "worker",
                KEYS,
                "The worker's keys",
                (
                    "They open the certificates and sign the backups. The command above changes both.",
                    "If they're in OFFICESENTRY_TENANT_KEYS and OFFICESENTRY_BACKUP_SIGNING_KEY, change them there.",
                ),
                "The old ones are gone from the server's settings",
                covers=("file tenant_keys", "file backup_signing"),
                seen=Seen(True, "The worker made new ones")
                if changed and both
                else Seen(text="A new one is in use")
                if changed
                else Seen(text="Still the key from when you started", blocks=True),
            )
        )
    return steps


def _sign_ins(conn, began: str) -> Step:
    at = _logged(conn, _since_restore(conn, began), "every_sign_in_reset")
    return Step(
        "sign_ins",
        SIGN_INS,
        "Every password, two-step code, API token and auditor link",
        (
            "Reset every sign-in on Something's wrong. Everyone is signed out, and nothing that let them in works "
            "again. You choose a new password straight away, then set one for each person who has one.",
        ),
        link=("trouble.index", {"_anchor": "server"}, "Reset every sign-in"),
        covers=(
            "column users.totp_secret_enc",
            "column users.totp_pending_enc",
            *(f"setting {k}" for k in totp.ENCRYPTED_KEYS),
            "token api",
            "token inv",
            "token link",
            "token mcp",
            "token team",
        ),
        seen=Seen(True, "Every sign-in was reset") if at else Seen(text="Not reset since you started"),
    )


def _registered(conn) -> dict[str, tuple[str, list[str]]]:
    """Client ID -> (when, the thumbprints on the app registration), from the last nightly look at each."""
    found = {}
    rows = conn.execute(
        "SELECT MAX(id) AS id, MAX(finished_at) AS at FROM runs WHERE collector = ?"
        " AND status IN ('succeeded', 'partial') GROUP BY tenant_id",
        (own_app.COLLECTOR,),
    ).fetchall()
    for run in rows:
        for o in store.run_objects(conn, run["id"], own_app.STATUS):
            if o.get("registration") == own_app.READ and o.get("certificates") is not None:
                found[o["_id"].lower()] = (run["at"], o["certificates"])
    return found


def _certificates(conn, began: str, was: dict) -> list[Step]:
    steps = []
    registered = _registered(conn)
    for c in store.list_connections(conn, None):
        if not c["client_id"]:
            continue
        name = addon.AUDIT_NAME if c["kind"] == store.AUDIT else c["name"]
        before = was.get("certificates", {}).get(str(c["id"]))
        at, there = registered.get(c["client_id"].lower(), ("", []))
        if before is None:
            seen = Seen(True, "Added since you started")
        elif c["thumbprint"] == before:
            seen = Seen(text="Still the certificate from when you started", blocks=True)
        elif at > (c["switched_at"] or began) and before.upper() in there:
            seen = Seen(text="The new one is in use, but the old one was still in Entra at the last look", blocks=True)
        elif at > (c["switched_at"] or began):
            seen = Seen(True, "The old one is gone from Entra")
        elif not c["old_thumbprint"]:
            seen = Seen(True, "Someone said on App connection that the old one is deleted")
        else:
            seen = Seen(text="The new one is in use")
        steps.append(
            Step(
                f"certificate:{c['id']}",
                APPS,
                f"The certificate of {name}",
                (
                    "Choose Replace certificate, and follow its steps: add the new one in Entra, test it, switch.",
                    "Then delete the old one in Entra, under App registrations, the app, Certificates & secrets. "
                    "Delete anything else there that you don't know.",
                ),
                "The old certificate is deleted in Entra",
                link=("admin.connections", {"_anchor": f"conn-{c['id']}"}, "Open App connection"),
                covers=("column app_connections.key_enc", "column app_connections.next_key_enc"),
                seen=seen,
            )
        )
    return steps


def _changed(now: str, before: str | None) -> Seen:
    if now == before:
        return Seen(text="Still the certificate from when you started", blocks=True)
    return Seen(text="The new one is in use")


def _other_apps(conn, was: dict) -> list[Step]:
    steps = []
    s = sso.settings(conn)
    if s.get("sso_client_id"):
        steps.append(
            Step(
                "sso",
                APPS,
                "The certificate of the app people sign in with",
                (
                    "Make a new certificate under Microsoft sign-in, add it to the app in Entra and switch to it.",
                    "Then delete the old one from the app in Entra.",
                ),
                "The old certificate is deleted in Entra",
                link=("sso.settings_page", {}, "Open Microsoft sign-in"),
                covers=tuple(f"setting {k}" for k in sso.ENCRYPTED_KEYS),
                seen=_changed(s.get("sso_thumbprint") or "", was.get("sso")),
            )
        )
    m = mailer.mail_settings(conn)
    link = ("email.settings", {}, "Open Email delivery")
    if m.get("graph_key_enc"):
        steps.append(
            Step(
                "mail_certificate",
                APPS,
                "The mail app's certificate",
                (
                    "Make a new certificate under Email delivery and add it to the mail app in Entra.",
                    "Then delete the old one from the app in Entra.",
                ),
                "The old certificate is deleted in Entra",
                link=link,
                covers=("setting graph_key_enc",),
                seen=_changed(m.get("graph_thumbprint") or "", was.get("mail")),
            )
        )
    if m.get("graph_secret_enc"):
        steps.append(
            Step(
                "mail_secret",
                APPS,
                "The mail app's client secret",
                ("Add a new secret to the mail app in Entra, save it under Email delivery, then delete the old one.",),
                "The old secret is deleted in Entra",
                link=link,
                covers=("setting graph_secret_enc",),
            )
        )
    return steps


def _cloud_storage(d, was: dict) -> Step:
    same = d["key_id"] == was.get("storage")
    return Step(
        "cloud_storage",
        REST,
        "The key to your cloud backup storage",
        (
            f"Make a new key for {d['bucket']} at {cloud_backups.provider_name(d)}, with the same rights as the one "
            "before, and save it under Backups.",
            "Then delete the old key there.",
        ),
        "The old storage key is deleted",
        link=("backups.cloud", {}, "Open cloud backups"),
        covers=("column backup_destinations.secret_enc",),
        seen=Seen(text="Still the key from when you started", blocks=True)
        if same
        else Seen(text="A new one is in use"),
    )


def _the_rest(conn, began: str, was: dict) -> list[Step]:
    steps = []
    if cloud := cloud_backups.destination(conn):
        steps.append(_cloud_storage(cloud, was))
    m = mailer.mail_settings(conn)
    if m.get("smtp_password_enc"):
        steps.append(
            Step(
                "smtp",
                REST,
                "The mail account's password",
                (
                    f"Change the password of {m.get('smtp_user') or 'the account'} on {m.get('smtp_host') or 'it'}, "
                    "then save the new one under Email delivery.",
                ),
                "The old password no longer works",
                link=("email.settings", {}, "Open Email delivery"),
                covers=("setting smtp_password_enc",),
            )
        )
    a = alerts.settings(conn)
    if a["alerts.url_enc"] or a["alerts.secret_enc"]:
        steps.append(
            Step(
                "webhook",
                REST,
                "The alert webhook and its signing secret",
                (
                    "Delete the webhook in Teams, Slack or wherever it posts. Make a new one and save it under Alerts.",
                    "If your receiver checks signatures, make a new signing secret and give it to them.",
                ),
                "The old webhook is deleted, and the old signing secret isn't accepted",
                link=("alerts.settings", {}, "Open Alerts"),
                covers=tuple(f"setting {k}" for k in alerts.ENCRYPTED_KEYS),
            )
        )
    if autotask.credentials_saved(autotask.settings(conn)):
        steps.append(
            Step(
                "autotask",
                REST,
                "The Autotask API user",
                ("Give the API user a new secret in Autotask, and save it here.",),
                "The old secret no longer works",
                link=("autotask.settings", {}, "Open Autotask PSA"),
                covers=tuple(f"setting {k}" for k in autotask.ENCRYPTED_KEYS),
            )
        )
    for c in outside_services.connected(conn):
        s = c["service"]
        steps.append(
            Step(
                f"service_{s.key}",
                REST,
                s.held,
                s.revoke,
                "The old one no longer works",
                link=(s.page, {}, f"Open {s.name}"),
                covers=("column service_keys.value_enc",),
                seen=Seen(text="Still the one from when you started", blocks=True)
                if c["change"] == (was.get("services") or {}).get(s.key)
                else Seen(text="A new one is in use"),
            )
        )
    since = max(began, _logged(conn, began, "backup_restored"))  # which brings the copy's token back
    made = _logged(conn, since, "health_token_created", "health_token_removed")
    if system_health.has_token(conn) or made:
        steps.append(
            Step(
                "monitoring",
                REST,
                "The monitoring token",
                ("Make a new one on System status and give it to your uptime monitor. The old one stops at once.",),
                link=("system.status", {}, "Open System status"),
                covers=(f"setting {system_health.TOKEN_KEY}",),
                seen=Seen(True, "Replaced or removed") if made else Seen(text="Not replaced since you started"),
            )
        )
    return [
        *steps,
        Step(
            "storage",
            REST,
            "Any other key to off-site copies",
            (
                "If you copy the backups yourself, with restic or rclone, make a new key at your storage provider, put "
                "it on the server, and delete the old one.",
                "If you use restic, its password opens every copy already made. Start a new repository with a new "
                "password, and delete the old one once you no longer need it.",
            ),
            "The old storage key is deleted",
        ),
    ]


def steps(conn, began: str, was: dict, reason: str = ROUTINE) -> list[Step]:
    """Every step for this installation, in order. ``began`` and ``was`` (``baseline``) are from the start of it."""
    return [
        *_around(),
        *_own_keys(conn, began, was, distrust=reason != ROUTINE),
        _sign_ins(conn, began),
        *_certificates(conn, began, was),
        *_other_apps(conn, was),
        *_the_rest(conn, began, was),
    ]


# -- One checklist at a time ------------------------------------------------------------------------------------------


class ChecklistError(ValueError):
    """Why something can't be done, in words for the person."""


def current(conn):
    return conn.execute("SELECT * FROM key_replacements WHERE finished_at IS NULL").fetchone()


def start(conn, reason: str, by: str) -> None:
    if reason not in REASONS:
        raise ChecklistError("Say why you're replacing them.")
    try:
        with transaction(conn):
            conn.execute(
                "INSERT INTO key_replacements (reason, started_at, started_by, baseline) VALUES (?, ?, ?, ?)",
                (reason, utcnow(), by, json.dumps(baseline(conn))),
            )
            audit(conn, by, "key_checklist_started", detail=REASONS[reason])
    except sqlite3.IntegrityError as exc:
        raise ChecklistError("There's already one under way.") from exc


def lines(conn, checklist) -> list[Line]:
    ticks = {
        r["step"]: r
        for r in conn.execute("SELECT * FROM key_replacement_steps WHERE replacement_id = ?", (checklist["id"],))
    }
    found = []
    for s in steps(conn, checklist["started_at"], json.loads(checklist["baseline"]), checklist["reason"]):
        tick = ticks.get(s.key)
        if tick and tick["state"] == "left_out":
            found.append(Line(s, "left_out", tick["done_by"], tick["done_at"]))
        elif s.seen.done:
            found.append(Line(s, "done"))
        elif tick and not s.seen.blocks:
            found.append(Line(s, "done", tick["done_by"], tick["done_at"]))
        else:
            found.append(Line(s, "open"))
    return found


def mark(conn, key: str, state: str, by: str) -> None:
    """Tick a step ("done"), leave it out ("left_out"), or put it back ("open")."""
    checklist = current(conn)
    step = next((x.step for x in lines(conn, checklist) if x.step.key == key), None) if checklist else None
    if step is None or state not in ("done", "left_out", "open"):
        raise ChecklistError("That step isn't on the list any more.")
    if state == "done" and (step.seen.blocks or not step.ask):
        raise ChecklistError(f"{step.title}: {step.seen.text or 'Office Sentry ticks this one itself'}.")
    with transaction(conn):
        conn.execute("DELETE FROM key_replacement_steps WHERE replacement_id = ? AND step = ?", (checklist["id"], key))
        if state != "open":
            conn.execute(
                "INSERT INTO key_replacement_steps (replacement_id, step, state, done_at, done_by)"
                " VALUES (?, ?, ?, ?, ?)",
                (checklist["id"], key, state, utcnow(), by),
            )
        action = {"done": "key_step_done", "left_out": "key_step_left_out", "open": "key_step_reopened"}[state]
        audit(conn, by, action, detail=step.title)


def finish(conn, by: str) -> bool:
    """Close the checklist, keeping how each step stood. Whether every one was done or left out."""
    checklist = current(conn)
    if checklist is None:
        raise ChecklistError("There's no checklist under way.")
    stood = lines(conn, checklist)
    still = sum(x.state == "open" for x in stood)
    record = [{"title": x.step.title, "state": x.state, "by": x.by, "at": x.at} for x in stood]
    with transaction(conn):
        conn.execute(
            "UPDATE key_replacements SET finished_at = ?, finished_by = ?, record = ? WHERE id = ?",
            (utcnow(), by, json.dumps(record), checklist["id"]),
        )
        done = sum(x.state == "done" for x in stood)
        audit(conn, by, "key_checklist_finished", detail=f"{done} of {len(stood)} replaced")
    return not still


def past(conn, limit: int = 10) -> list[dict]:
    """The finished ones, newest first, each with how its steps stood."""
    rows = conn.execute(
        "SELECT * FROM key_replacements WHERE finished_at IS NOT NULL ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [{**dict(r), "why": REASONS[r["reason"]], "record": json.loads(r["record"])} for r in rows]
