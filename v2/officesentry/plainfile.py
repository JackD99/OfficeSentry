"""Opening files in folders the portal and the worker both write (the data folder, ``/keys``).

The worker has something the portal mustn't: its own keys (``tenant_keys.py``). A link to that file, left by
someone in the portal where the worker expects a file of its own, would have the worker read it into a backup or
write over it. So whatever the worker opens there by name goes through ``plain``, which refuses a link and
anything else that isn't an ordinary file. (SQLite's own opens don't need it: it reads and writes nothing that
isn't a database.)
"""

from __future__ import annotations

import errno
import hashlib
import os
import stat
from pathlib import Path

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)  # neither exists on Windows, where making a link takes an administrator
NONBLOCK = getattr(os, "O_NONBLOCK", 0)


def plain(path, flags: int) -> int:
    """An ``opener`` for ``open()``: the file at ``path`` itself, 0600 if this makes it. OSError when it's a
    link, a folder, or a named pipe (which would never answer)."""
    fd = os.open(path, flags | NOFOLLOW | NONBLOCK, 0o600)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise OSError(errno.EINVAL, "not an ordinary file", str(path))
    return fd


def read(path: Path) -> str:
    with open(path, encoding="utf-8", opener=plain) as f:
        return f.read()


def create(path: Path) -> tuple[int, int]:
    """A new, empty file only its owner can read, in place of whatever was at ``path``. Returns which file it
    is, for ``same``."""
    path.unlink(missing_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | NOFOLLOW, 0o600)
    try:
        return _identity(os.fstat(fd))
    finally:
        os.close(fd)


def folder(path: Path) -> None:
    """Make ``path`` a folder only its owner can use, unless it is one. OSError when there's a link in its place:
    whatever is written or deleted "in" it would be somewhere else."""
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not stat.S_ISDIR(os.lstat(path).st_mode):
        raise OSError(errno.ENOTDIR, f"{path} is a link to another folder, so nothing is saved there. Remove the link")


class Hashing:
    """An open file, and the size and SHA-256 of what was read from or written to it from start to end. The bytes
    themselves, so nobody can put another file in between them and their hash."""

    def __init__(self, f):
        self._file, self._sha256, self.count = f, hashlib.sha256(), 0

    def read(self, size: int = -1) -> bytes:
        return self._seen(self._file.read(size))

    def write(self, block) -> int:
        self._seen(block)
        return self._file.write(block)

    def flush(self) -> None:
        self._file.flush()

    def _seen(self, block):
        self._sha256.update(block)
        self.count += len(block)
        return block

    @property
    def sha256(self) -> str:
        return self._sha256.hexdigest()


def write_new(path: Path, text: str) -> None:
    """``text`` in a new file only its owner can read, flushed to the disk. FileExistsError when there's
    anything at ``path``, a link included."""
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | NOFOLLOW, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())


def replace(path: Path, text: str, beside: str = ".tmp") -> None:
    """``text`` as the file at ``path``, in one step and 0600."""
    tmp = path.with_name(path.name + beside)
    tmp.unlink(missing_ok=True)
    write_new(tmp, text)
    os.replace(tmp, path)


def _identity(found: os.stat_result) -> tuple[int, int]:
    return found.st_dev, found.st_ino


def same(path: Path, made: tuple[int, int]) -> None:
    """OSError unless ``path`` is still the file ``create`` made. A link never is, even with the same number: the
    number of a file that's deleted goes to the next one made."""
    found = os.lstat(path)
    if not stat.S_ISREG(found.st_mode) or _identity(found) != made:
        raise OSError(errno.EINVAL, "something else was put in its place", str(path))
