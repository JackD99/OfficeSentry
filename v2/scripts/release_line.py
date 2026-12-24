"""Where a release may come from and which names its image gets; the release workflow runs this.

    python scripts/release_line.py branches v3.0.1       # the branches it may be released from, main first
    python scripts/release_line.py check v3.0.1          # in a maintenance branch's checkout: is it only a fix?
    python scripts/release_line.py names v3.0.1          # latest=, major= and minor= for the image, from git's tags

Releases come from main. A fix to a long-term version (officesentry/release_lines.py) can also come from its
maintenance branch, once main has moved on. ``check`` holds such a release to what makes it safe to install on
that version and to leave it later:
- it builds on the version's first release (v3.0.0), so nothing from later versions comes with it;
- it changes no database migration. Migrations are numbered in one series: one added here would get a number
  main has given to another, and a server on 3.0.1 that then moved to 3.1.0 would never get main's.

``names`` keeps an older line from taking over the names people pull. 3.0.5 made after 3.1.0 gets 3.0.5 and
3.0, while 3 and latest stay on 3.1.0. Standard library only.
"""

from __future__ import annotations

import importlib.util
import os
import re
import subprocess
import sys
from pathlib import Path

V2 = Path(__file__).resolve().parent.parent
MIGRATIONS = "v2/officesentry/migrations"


def _load():
    """officesentry/release_lines.py by its path: the runner has none of Office Sentry's packages."""
    spec = importlib.util.spec_from_file_location("release_lines", V2 / "officesentry" / "release_lines.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up
    spec.loader.exec_module(module)
    return module


lines = _load()


class NotAllowed(Exception):
    pass


def version(tag: str):
    """The release a tag is or, for a candidate (v3.0.1-rc.1), leads to."""
    found = lines.Version.parse(re.sub(r"-(alpha|beta|rc)\.\d+$", "", tag))
    if found is None or not tag.startswith("v"):
        raise NotAllowed(f"{tag} isn't a release tag, such as v3.0.1.")
    return found


def branches(tag: str) -> list[str]:
    branch = lines.maintenance_branch(version(tag))
    return ["main", branch] if branch else ["main"]


def _git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], capture_output=True, text=True, cwd=V2.parent)  # noqa: S603, S607


def check(tag: str) -> str:
    fix = version(tag)
    if not lines.maintenance_branch(fix):
        raise NotAllowed(f"{fix} isn't a fix to a long-term version, so it's released from main.")
    first = f"v{fix.major}.{fix.minor}.0"
    if _git("merge-base", "--is-ancestor", f"refs/tags/{first}", "HEAD").returncode != 0:
        raise NotAllowed(f"This commit doesn't build on {first}, so it isn't a fix to it.")
    changed = _git("diff", "--name-only", "--no-renames", f"refs/tags/{first}", "HEAD", "--", MIGRATIONS)
    if changed.returncode != 0:
        raise NotAllowed(f"Couldn't compare this commit's migrations with {first}'s: {changed.stderr.strip()[:200]}")
    if files := changed.stdout.split():
        raise NotAllowed(
            f"A fix to {first[1:]} can't change database migrations, and this one changes {', '.join(files)}. The "
            "number would clash with main's, and servers that move to a later version would miss main's migration."
        )
    return f"{tag} builds on {first} and changes no migration."


def names(tag: str, tags: list[str]) -> dict[str, bool]:
    """Which names besides its own number the image takes: each only when no higher release would lose it."""
    new = version(tag)
    if tag != f"v{new}":  # a candidate
        return {"latest": False, "major": False, "minor": False}
    others = [v for v in (lines.Version.parse(t) for t in tags if t.startswith("v")) if v and v > new]
    return {
        "latest": not others,
        "major": not any(v.major == new.major for v in others),
        "minor": not any(v.line == new.line for v in others),
    }


def main(argv: list[str]) -> int:
    if len(argv) != 2 or argv[0] not in ("branches", "check", "names"):
        print(__doc__, file=sys.stderr)
        return 2
    command, tag = argv
    try:
        if command == "branches":
            print(" ".join(branches(tag)))
        elif command == "check":
            print(check(tag))
        else:
            listed = _git("tag", "--list", "v*")
            if listed.returncode != 0 or not listed.stdout.strip():
                raise NotAllowed("Couldn't read the release tags, so the image's names can't be worked out.")
            text = "".join(f"{k}={str(v).lower()}\n" for k, v in names(tag, listed.stdout.split()).items())
            sys.stdout.write(text)
            if output := os.environ.get("GITHUB_OUTPUT"):
                with open(output, "a", encoding="utf-8") as fh:
                    fh.write(text)
    except NotAllowed as exc:
        print(f"::error::{exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
