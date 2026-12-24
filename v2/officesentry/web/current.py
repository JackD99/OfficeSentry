"""What the running app was started with, for views."""

from __future__ import annotations

from flask import current_app


def app_config():
    return current_app.extensions["officesentry.config"]


def app_vault():
    return current_app.extensions["officesentry.vault"]
