"""Names from a client's tenant in the body of an email.

A stranger can pick some of them: a guest's display name, the name of a file they shared, an app. Being added to a list
is also what sends some emails, so they'd pick the moment too, in a message the client trusts. So every such name is one
short line of plain text that a mail program can't turn into a link.
"""

from __future__ import annotations

import re

from .client_portal import plain

NAME_MAX = 80
DETAIL_MAX = 300
# A hair space: a mail program ends a web address there, and people hardly see it. Not a character with no width, which
# spam filters take for somebody hiding an address.
_GAP = "\u200a"
# The dots a mail program takes for one in a web address (the full-width and ideographic ones too), before a letter or a
# digit; what comes after "https:" or "tel:"; the two backslashes before a server's name; and the @ of an address.
_DOT = re.compile(r"(?<=\w)(?=[.\u3002\uff0e\uff61][^\W_])")
_SCHEME = re.compile(r"(?<=[A-Za-z]:)(?=[^\s])|(?<=\\)(?=\\)")
_FIGURE = re.compile(r"^\W{0,2}\d[\d,.]*[A-Z%]{0,2}\W{0,2}$")  # "105.4", "(3.5%)", "10.0.19045", "£1,204.50"


def _unlinked(word: str) -> str:
    if _FIGURE.match(word):
        return word
    return _SCHEME.sub(_GAP, _DOT.sub(_GAP, word))


def mail_name(value, limit: int = NAME_MAX) -> str:
    """``value`` as an email may show it: one line, without characters nobody sees, cut at ``limit``, and with anything
    that looks like a web or email address broken up. Templates still escape it."""
    text = " ".join(plain(str(value if value is not None else ""), 10 * DETAIL_MAX).split())
    if len(text) > limit:
        text = text[: limit - 1].rstrip() + "…"
    return " ".join(_unlinked(word) for word in text.split(" "))


def mail_detail(value) -> str:
    """The same for a longer line about it, with names in it."""
    return mail_name(value, DETAIL_MAX)
