"""gunicorn's access log without the secrets some addresses carry.

A link for an auditor (``web/share.py``) has its secret in its path, and the access log prints paths. The Dockerfile's
gunicorn command and ``serve.py`` use this logger, so ``docker compose logs web`` says ``[os_link removed]`` instead.
A reverse proxy in front keeps its own log, which this can't change (docs/auditor-links.md).
"""

from __future__ import annotations

from gunicorn.glogging import Logger as GunicornLogger

from .secret_tokens import redact


class Logger(GunicornLogger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        return {k: redact(v) if isinstance(v, str) else v for k, v in atoms.items()}
