"""The answer to a change that's saved as soon as it's chosen (``static/save.js``).

The page sends the form in the background and asks for JSON: it then draws itself again, says what was saved and offers
Undo, which sends the same form with what was chosen before. Without script the form has a Save button, and gets a page
with the same words on it."""

from __future__ import annotations

from flask import flash, jsonify, request

from .. import company_words


def answer(said: str, back, ok: bool = True):
    """``said`` to whoever made the change, and ``back`` (a response) where the browser is waiting for a page."""
    if request.accept_mimetypes.best == "application/json":
        said = company_words.said(said)  # as the page has it (``|ours``)
        return jsonify(ok=ok, said=said) if ok else (jsonify(ok=False, error=said), 400)
    flash(said, "success" if ok else "error")
    return back
