"""Style files leave the server without their comments, which are nearly a third of what a browser would download.
The files keep them, for whoever changes a rule next; report.css is read from disk for PDFs and isn't touched here."""

from __future__ import annotations

import re
from functools import lru_cache

from flask import Flask

# A quoted string is kept whole, so "/*" inside one stays.
_PARTS = re.compile(r""""(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*'|/\*.*?\*/""", re.S)


@lru_cache(maxsize=32)
def without_comments(css: str) -> str:
    # A space, not nothing: "a/**/b" is two words.
    css = _PARTS.sub(lambda part: " " if part[0].startswith("/*") else part[0], css)
    return re.sub(r"\n\s*\n", "\n", css).strip() + "\n"


def install(app: Flask) -> None:
    """Whether a file is there, its age and "not modified" are Flask's to answer; only the text it sends is changed."""
    serve = app.view_functions["static"]

    def static(filename: str):
        response = serve(filename=filename)
        if filename.endswith(".css") and response.status_code == 200:
            response.direct_passthrough = False
            response.set_data(without_comments(response.get_data(as_text=True)))
        return response

    app.view_functions["static"] = static
