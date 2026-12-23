"""Telling the Administrators about a change to where alerts go, before it's saved (``portal_alerts.warn_first``)."""

from __future__ import annotations

from flask import current_app, g, request

from .. import portal_alerts


def warn_first(change: str, leaving: list[str] | tuple = ()) -> None:
    """Send "<who> <change>" through the channels as they are now. Call it before saving the change. ``leaving`` is
    the addresses it takes off the list of who is told."""
    portal_alerts.warn_first(
        current_app._get_current_object(),
        g.db,
        current_app.extensions["officesentry.vault"],
        current_app.extensions["officesentry.config"].base_url,
        g.user["username"],
        request.remote_addr,
        change,
        leaving,
    )
