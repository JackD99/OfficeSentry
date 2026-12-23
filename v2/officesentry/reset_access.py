"""Ending everyone's access at once: every browser, and every way in that doesn't need one.

Used by a lockdown, by "Reset every sign-in" on the Something's wrong page after a server break-in, and by a restore
from before one (a restored database holds the sessions, tokens and passwords of the day it was copied).
"""

from __future__ import annotations

from .api import tokens
from .db import audit, transaction
from .share_links import revoke_every
from .sso import NO_PASSWORD
from .text import plural
from .totp import KEY_SETTING

# What the activity log says of a restore that did this too, by which ``key_checklist`` knows it from one that brought
# the copy's passwords and tokens back.
WITH_RESTORE = "Every sign-in was reset"


def end_sessions(conn, actor: str, keep: int | None = None) -> int:
    """Sign out every browser but session ``keep``. Returns how many."""
    ended = conn.execute("DELETE FROM sessions WHERE id IS NOT ?", (keep,)).rowcount
    audit(conn, actor, "everyone_signed_out", detail=plural(ended, "browser"))
    return ended


def reset_every_sign_in(conn, actor: str, way_in: int | None = None) -> dict[str, int]:
    """Assume everything the server knew about signing in was copied. Every browser is signed out, and every API token
    and auditor link revoked. Nobody's password or two-step code works again, an Administrator's included: with
    two-step gone, a password someone copied would be enough. Accounts that sign in with Microsoft keep doing so.

    ``way_in`` is the account of the Administrator doing it, who has just confirmed it's them. They choose a new
    password on the browser they're on (``web.auth.start_again``) and then set one for each person. Without it, or
    if they don't finish, the way back is a new Administrator made on the server (``create-admin``)."""
    with transaction(conn):
        done = {"sessions": end_sessions(conn, actor), "tokens": 0}
        for user in conn.execute("SELECT id FROM users").fetchall():
            done["tokens"] += tokens.revoke_all(conn, user["id"], actor, "every sign-in reset")
        done["links"] = revoke_every(conn, actor)
        done["passwords"] = conn.execute(
            "UPDATE users SET password_hash = ? WHERE password_hash != ?", (NO_PASSWORD, NO_PASSWORD)
        ).rowcount
        # Only ``way_in`` may choose a password without one, and an earlier reset's may not any more.
        conn.execute("UPDATE users SET must_change_password = id IS ?", (way_in,))
        conn.execute(
            "UPDATE users SET totp_secret_enc = NULL, totp_pending_enc = NULL, totp_enabled_at = NULL,"
            " totp_last_step = NULL, session_version = session_version + 1"
        )
        conn.execute("DELETE FROM user_recovery_codes")
        conn.execute("DELETE FROM settings WHERE key = ?", (KEY_SETTING,))  # a new one is made with the next codes
        audit(
            conn,
            actor,
            "every_sign_in_reset",
            detail=f"{plural(done['sessions'], 'browser')}, {plural(done['tokens'], 'API token')}, "
            f"{plural(done['links'], 'auditor link')}, "
            f"{plural(done['passwords'], 'password')}",
        )
    return done
