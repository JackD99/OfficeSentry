"""What looks like a secret in free text: for the support package, and for the copy of the activity log that leaves the
server (``cloud_log.py``)."""

from __future__ import annotations

import re
from collections.abc import Callable

from . import secret_tokens


def _quoted_removed(m: re.Match) -> str:
    """``password: "two words"`` keeps its quotes, and loses the whole value, not just its first word."""
    value = m.group(3)
    quote = value[0] if value[0] in "'\"" else ""
    return f"{m.group(1)}{m.group(2)}{quote}[removed]{quote}"


# (what it matches, what replaces it). Order matters: PEM blocks and tokens before the long-value sweep. Each takes
# time in proportion to the text, whatever is in it: anyone can have text of theirs written to the log.
Patterns = tuple[tuple[re.Pattern, str | Callable[[re.Match], str]], ...]
SECRETS: Patterns = (
    (re.compile(r"-----BEGIN [A-Z ]+-----.*?-----END [A-Z ]+-----", re.S), "[certificate or key removed]"),
    # A JWT, and the portal's own session cookie (whose middle part, a timestamp, is shorter).
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,1000}\.[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]*"), "[token removed]"),
    (re.compile(r"\bgAAAAA[A-Za-z0-9_=-]{20,}"), "[encrypted value removed]"),
    (re.compile(r"\bsealed1:[0-9a-f]+:[A-Za-z0-9_=-]+"), "[encrypted value removed]"),
    # 32 bytes in base64: an encryption key, or one of the worker's own keys (tenant-keys.json).
    (re.compile(r"(?<![\w+/-])[\w+/-]{43}=(?![\w=])"), "[key removed]"),
    # A header line, or a header in a printed dict: {'Authorization': 'Bearer …'}.
    (
        re.compile(r"(?i)\b(authorization['\"]?\s*[:=]\s*['\"]?)(?:(?:bearer|basic|negotiate)\s+)?[^\s'\",;]+"),
        r"\1[removed]",
    ),
    (re.compile(r"(?i)\b(bearer\s+)(?=[\w.~+/=-]*\d)[\w.~+/=-]{12,}"), r"\1[removed]"),
    (re.compile(r"(?i)\b((?:set-)?cookie\s*[:=]\s*)[^\r\n]+"), r"\1[removed]"),
    (
        re.compile(
            r"(?i)((?:password|passwd|pwd|secret|api[_-]?key|private_key|encryption_keys?|token|"
            r"device_code|sid))\b(['\"]?\s*[:=]\s*)(\"[^\"\r\n]*\"|'[^'\r\n]*'|['\"]?[^\s'\"&,;]+)"
        ),
        _quoted_removed,
    ),
    (
        re.compile(r"(?i)([?&](?:token|code|state|sig|signature|key|secret|password|access_token)=)[^&\s]+"),
        r"\1[removed]",
    ),
)
LONG: Patterns = ((re.compile(r"[A-Za-z0-9_\-+/=]{40,}"), "[long value removed]"),)


def without_secrets(text: str) -> str:
    """``text`` with anything that looks like a secret taken out, and who and where left in."""
    text = secret_tokens.redact(text)
    for pattern, replacement in (*SECRETS, *LONG):
        text = pattern.sub(replacement, text)
    return text
