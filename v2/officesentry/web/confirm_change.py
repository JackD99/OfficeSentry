"""The page that asks before saving a change that deletes data or shows a client more than before.

The form that made the change is sent again with everything it had, plus a token naming exactly what was shown
(``agreed``), so agreeing to one change never saves another. Nothing is saved until then.
"""

from __future__ import annotations

import hmac

from flask import render_template, request

from .confirm import CONFIRM_FIELDS

FIELD = "confirm"
EDIT = "edit"


def agreed(token: str) -> bool:
    """Whether the form was sent from the page that showed this very change."""
    return hmac.compare_digest(request.form.get(FIELD, "").encode(), token.encode())


def ask(
    title: str, *, token: str, button: str, back: str, tenant=None, active: str = "", danger: bool = False, **shown
):
    """The page itself. ``shown`` is what its template draws: ``losses``, ``effects`` or ``moved``, with ``lead`` and
    ``notes``. ``changes`` lists what was changed as (field, its name, was, now): its *Change* button sends the form
    back with ``edit`` naming the field, for the view to draw it again with everything typed."""
    form = [(k, v) for k, v in request.form.items(multi=True) if k not in (FIELD, EDIT, *CONFIRM_FIELDS, "csrf_token")]
    return render_template(
        "confirm_change.html",
        title=title,
        form=[*form, (FIELD, token)],
        action=request.full_path.rstrip("?"),
        button=button,
        back=back,
        tenant=tenant,
        active=active,
        danger=danger,
        **{"lead": "", "notes": (), "losses": (), "effects": (), "moved": (), "changes": (), **shown},
    )
