"""Ending everyone's access at once: every browser, and every way in that doesn't need one.

Used by a lockdown, by "Reset every sign-in" on the Something's wrong page after a server break-in, and by a restore
from before one (a restored database holds the sessions, tokens and passwords of the day it was copied).
"""

from __future__ import annotations

from . import own_schema
from .api import tokens
from .db import audit, transaction, utcnow
from .share_links import revoke_every
from .sso import NO_PASSWORD, save, settings, shown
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
    """Assume everything the server knew about signing in was copied, and that somebody could write to the database.
    So everything that can let somebody in ends, whatever its row says of itself, rather than what looks as if it still
    works: every browser, half-finished sign-in, API token, auditor link, password, two-step code and recovery code, an
    Administrator's included. With two-step gone, a password someone copied would be enough. Microsoft sign-in is
    turned off, because its settings may point at somebody else's tenant: an Administrator checks them and turns it on.

    ``way_in`` is the account of the Administrator doing it, who has just confirmed it's them. They choose a new
    password on the browser they're on (``web.auth.start_again``) and then set one for each person. Without it, or
    if they don't finish, the way back is a new Administrator made on the server (``create-admin``).

    Raises ``own_schema.Altered``, with nothing reset, when the database was changed in a way that can't be put right:
    what's reset here might not stay reset."""
    from .system_health import remove_token  # it needs the worker, which needs this module

    with transaction(conn):
        added = own_schema.keep_only_ours(conn)
        done = {"sessions": end_sessions(conn, actor), "tokens": 0}
        for user in conn.execute("SELECT id FROM users").fetchall():
            done["tokens"] += tokens.revoke_all(conn, user["id"], actor, "every sign-in reset")
        done["links"] = revoke_every(conn, actor)
        for table in ("api_tokens", "share_links"):  # those that say they've ended already, or are nobody's, too
            conn.execute(
                f"UPDATE {table} SET revoked_at = ?, revoked_by = ? WHERE revoked_at IS NULL"
                " OR typeof(revoked_at) != 'text' OR revoked_at NOT GLOB '2[0-9][0-9][0-9]-[0-9][0-9]-*'",
                (utcnow(), actor),
            )
        done["passwords"] = conn.execute(
            "UPDATE users SET password_hash = ? WHERE password_hash IS NOT ?", (NO_PASSWORD, NO_PASSWORD)
        ).rowcount
        # Only ``way_in`` may choose a password without one, and an earlier reset's may not any more.
        conn.execute("UPDATE users SET must_change_password = id IS ?", (way_in,))
        # A new number that can't be guessed: a half-finished sign-in is in the browser's cookie and carries the old
        # one, which could have been set to be one short.
        conn.execute(
            "UPDATE users SET totp_secret_enc = NULL, totp_pending_enc = NULL, totp_enabled_at = NULL,"
            " totp_last_step = NULL, session_version = random() & 1099511627775"
        )
        for table in ("user_recovery_codes", "consent_requests", "setup_sign_ins"):
            conn.execute(f"DELETE FROM {table}")
        for table in ("user_access", "user_tenants", "user_tenant_groups"):  # kept for whoever is added next
            conn.execute(f"DELETE FROM {table} WHERE user_id NOT IN (SELECT id FROM users)")
        done["microsoft"] = int(shown(settings(conn)))
        save(conn, {"sso_enabled": "", "sso_clients": ""})
        remove_token(conn)  # for monitoring: it only opens the checks on System status
        conn.execute("DELETE FROM settings WHERE key = ?", (KEY_SETTING,))  # a new one is made with the next codes
        audit(
            conn,
            actor,
            "every_sign_in_reset",
            detail=f"{plural(done['sessions'], 'browser')}, {plural(done['tokens'], 'API token')}, "
            f"{plural(done['links'], 'auditor link')}, "
            f"{plural(done['passwords'], 'password')}"
            + (", Microsoft sign-in turned off" if done["microsoft"] else "")
            + (
                f". Taken out of the database, as Office Sentry didn't put them there: {', '.join(added)}"
                if added
                else ""
            ),
        )
    return done
