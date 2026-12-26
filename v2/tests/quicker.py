"""Work the tests would do again thousands of times, done once per process. Nothing here changes what a test checks:
each part gives back exactly what the real one worked out the first time it was asked the same thing.

* A new database is a copy of one that was upgraded from nothing, not 100 and more upgrades again.
* A page's template is compiled the first time any app of the process draws it.
* Flask writes a small function for each address the portal can link to: now when it's first linked to, as few tests
  link to more than some of the 600.
* The stand-in for Microsoft compares each request with every address it knows, and took each one apart every time.
"""

from __future__ import annotations

import shutil
from functools import lru_cache
from pathlib import Path

import responses
from flask import Flask
from jinja2 import BytecodeCache
from werkzeug.routing import Rule

from officesentry.db import connect, migrate


class _Compiled(BytecodeCache):
    """Every template compiled so far, by where it is and what's in it."""

    def __init__(self):
        self.code = {}

    def load_bytecode(self, bucket):
        bucket.code = self.code.get((bucket.key, bucket.checksum))

    def dump_bytecode(self, bucket):
        self.code[bucket.key, bucket.checksum] = bucket.code


_compile_builder = Rule._compile_builder


def _builder_when_asked(rule: Rule, append_unknown: bool = True):
    made = None

    def build(self, /, **values):
        nonlocal made
        if made is None:
            made = _compile_builder(rule, append_unknown)
        return made(self, **values)

    return build


def install() -> None:
    """Called once, by conftest.py."""
    Flask.jinja_options = {**Flask.jinja_options, "bytecode_cache": _Compiled()}
    Rule._compile_builder = _builder_when_asked
    for name in ("_has_unicode", "_clean_unicode", "_get_url_and_path"):  # each works on one string alone
        setattr(responses, name, lru_cache(maxsize=50_000)(getattr(responses, name)))


def new_database(path: Path, template: Path) -> None:
    """A database at this version with nothing in it, at ``path``; ``template`` is made if it isn't there."""
    if not template.exists():
        conn = connect(template)
        try:
            migrate(conn)
            assert conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0
        finally:
            conn.close()
    path.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(template, path)
    conn = connect(path)
    try:  # the one thing an upgrade makes up at random
        conn.execute("UPDATE settings SET value = lower(hex(randomblob(32))) WHERE key = 'routes.key'")
    finally:
        conn.close()
