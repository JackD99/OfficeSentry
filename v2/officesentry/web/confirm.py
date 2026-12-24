"""Confirming it's you before a change an intruder would want: ``confirm_first`` on a view, and the password and
two-step code checks behind it."""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from urllib.parse import urlparse

from flask import flash, g, redirect, render_template, request, url_for
from werkzeug.security import check_password_hash

from .. import sso, totp
from ..db import audit, utcnow
from . import sessions
from .access import safe_next
from .current import app_config, app_vault

MAX_FAILURES = 5  # wrong answers before this browser is signed out; at sign-in, wrong codes before auth.LOCKOUT


def _use_totp(user, secret: str, value: str) -> bool:
    """Check an authenticator code and claim its time step, so the same code can't sign in twice.

    The claim is one conditional UPDATE: of two requests carrying the same code,
    only the first to write gets the step.
    """
    step = totp.verify(secret, value, user["totp_last_step"])
    return (
        step is not None
        and g.db.execute(
            "UPDATE users SET totp_last_step = ? WHERE id = ? AND (totp_last_step IS NULL OR totp_last_step < ?)",
            (step, user["id"], step),
        ).rowcount
        == 1
    )


def use_code(user, value: str) -> str | None:
    """Check and use up a second-step code: "app" for one from the authenticator, "recovery" for a recovery code,
    None when it's wrong."""
    if not totp.looks_like_recovery_code(value):
        return "app" if _use_totp(user, app_vault().decrypt(user["totp_secret_enc"]), value) else None
    # Claimed in one statement, so two requests can't both use the same code.
    claimed = g.db.execute(
        "UPDATE user_recovery_codes SET used_at = ? WHERE user_id = ? AND code_hash IN (?, ?) AND used_at IS NULL",
        (
            utcnow(),
            user["id"],
            *totp.recovery_code_hashes(value, totp.recovery_key(g.db, app_vault())),
        ),
    ).rowcount
    if not claimed:
        return None
    audit(g.db, user["username"], "recovery_code_used")
    return "recovery"


def confirm_first(
    what: str,
    when: Callable[[], bool] | None = None,
    again: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
):
    """The view makes a change an intruder would want, so a signed-in browser isn't enough for a POST to it: the
    person confirms it's them first, with their password and two-step code, or by signing in to Microsoft again if
    they have no password. That counts on this browser for ``sso.CONFIRM_MINUTES``.

    ``what`` finishes "Confirm it's you to ..." on the page that asks. That page carries the form they sent and
    sends it again with the answer, so nothing typed is lost. That includes a new password or secret somebody has
    just typed: the page goes only to the browser that sent it and is never stored (``no-store``). ``again`` names
    fields it asks for once more instead, and what to call them. So does ``secrets``, only for somebody with no
    password: they confirm in another tab, and the page mustn't hold a key meanwhile. ``when`` limits it to some of
    the view's posts.
    Goes under ``needs`` or ``login_required``. ``tests/test_confirm_first.py`` lists every POST route without it,
    and why."""

    def decorator(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            asks = (
                request.method == "POST" and (when is None or when()) and not app_config().extra.get("disable_confirm")
            )
            if asks and not confirmed():
                if g.user is None:  # signed out after too many wrong answers
                    return redirect(url_for("auth.login"))
                return ask_to_confirm(what, again=again, secrets=secrets)
            return view(*args, **kwargs)

        wrapper.confirms = what
        wrapper.typed_again = frozenset({**(again or {}), **(secrets or {})})
        return wrapper

    return decorator


# The last is sent by the page that waits while somebody confirms with Microsoft in another tab.
CONFIRM_FIELDS = ("confirm_password", "confirm_code", "confirm_microsoft")


def confirmed_lately() -> bool:
    """Whether ``confirm_first`` won't ask now. A form can ask along with its own fields (``confirm_here`` in
    ``_macros.html``) where the page in between would be a nuisance."""
    return bool(app_config().extra.get("disable_confirm")) or sessions.recently_confirmed(
        g.session_row, sso.CONFIRM_MINUTES
    )


def microsoft_first() -> bool:
    """Whether to ask somebody who has no password to confirm with Microsoft before they're shown a form they would
    lose something by leaving, such as a key their browser has just made."""
    return not sso.has_password(g.user) and not confirmed_lately()


def confirmed(minutes: int = sso.CONFIRM_MINUTES) -> bool:
    """Whether they confirmed it's them on this browser in the last ``minutes``, or do so with this form."""
    if sessions.recently_confirmed(g.session_row, minutes):
        return True
    if CONFIRM_FIELDS[0] not in request.form or not sso.has_password(g.user):
        return False
    two_step = bool(g.user["totp_enabled_at"])

    def right() -> bool:
        password, code = (request.form.get(f, "") for f in CONFIRM_FIELDS[:2])
        if not check_password_hash(g.user["password_hash"], password):
            return False
        return not two_step or use_code(g.user, code) is not None

    wrong = (
        "That password or code isn't right. A code works once, so if you've just used it, wait for the next one."
        if two_step
        else "That password isn't right."
    )
    if not _checked(right, wrong):
        return False
    sessions.confirm()
    return True


def ask_to_confirm(
    what: str,
    lead: str = "",
    fields: list | None = None,
    microsoft_back: str = "",
    minutes: int = sso.CONFIRM_MINUTES,
    again: dict[str, str] | None = None,
    secrets: dict[str, str] | None = None,
):
    """The page that asks, which posts back to this address with ``fields`` (by default, the form just sent).
    ``microsoft_back`` is where to go on to after confirming with Microsoft, for a page with nothing to keep. Without
    it Microsoft opens in another tab, since this page has the form in it (``sso.confirmed_page``).
    ``again`` and ``secrets`` name the fields to be typed again, and what each one is (``confirm_first``)."""
    has_password = sso.has_password(g.user)
    again = (again or {}) | ({} if has_password else secrets or {})
    if request.form.get(CONFIRM_FIELDS[2]):
        flash("Microsoft hasn't confirmed it's you yet. Confirm there first, then continue here.", "error")
    ref = urlparse(request.referrer or "")
    back = ref.path + (f"?{ref.query}" if ref.query else "") if ref.netloc == request.host else None
    if fields is None:
        left_out = (*CONFIRM_FIELDS, "csrf_token", *again)
        fields = [(k, v) for k, v in request.form.items(multi=True) if k not in left_out]
    return render_template(
        "confirm.html",
        what=what,
        lead=lead,
        fields=fields,
        again={k: label for k, label in again.items() if request.form.get(k)},
        back=safe_next(back),
        microsoft_back=microsoft_back,
        two_step=bool(g.user["totp_enabled_at"]),
        has_password=has_password,
        minutes=minutes,
    )


def confirm_password(field: str = "password", wrong: str = "That password isn't right.") -> bool:
    """The signed-in person's password alone, asked with their new password or first authenticator. Everything else
    that needs them to confirm it's them uses ``confirm_first``."""
    if not sso.has_password(g.user):
        if sessions.recently_confirmed(g.session_row, sso.CONFIRM_MINUTES):
            return True
        flash("Confirm it's you with Microsoft first, then make the change.", "error")
        return False
    return _checked(lambda: check_password_hash(g.user["password_hash"], request.form.get(field, "")), wrong)


def _checked(right: Callable[[], bool], wrong: str) -> bool:
    """Whether an answer from someone signed in is ``right``.

    Wrong answers are counted on this browser's session, and the MAX_FAILURESth
    signs it out, so a stolen session can't be used to guess the password here.
    They never lock the account: whoever holds a stolen session can't keep its
    owner from signing in and ending it.
    """
    # Counted before the password is checked, in one statement, so parallel requests get no more guesses.
    counted = g.db.execute(
        "UPDATE sessions SET wrong_passwords = wrong_passwords + 1 WHERE id = ? AND wrong_passwords < ?"
        " RETURNING wrong_passwords",
        (g.session_row["id"], MAX_FAILURES),
    ).fetchone()
    if counted is not None and right():
        g.db.execute("UPDATE sessions SET wrong_passwords = 0 WHERE id = ?", (g.session_row["id"],))
        return True
    if counted is not None:
        audit(g.db, g.user["username"], "password_confirm_failed")
    if counted is None or counted["wrong_passwords"] >= MAX_FAILURES:
        audit(g.db, g.user["username"], "logout", detail="after too many wrong passwords")
        sessions.end()
        g.user = g.session_row = None
        flash("That was wrong too many times, so this browser was signed out.", "error")
        return False
    flash(wrong, "error")
    return False
