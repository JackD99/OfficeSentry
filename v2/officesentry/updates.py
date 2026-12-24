"""New releases of Office Sentry, and asking the updater to install one (Settings → Updates).

The portal never touches Docker. Installing a release is the updater's job (``updater.py``, the optional
``updater`` service in ``docker-compose.yml``), and the two only talk through two small files in the data
volume:

* ``<data dir>/updates/request.json``, written here when an admin presses Update: an id, the release
  number, who asked and when. The updater re-checks all of it and trusts none of it.
* ``<data dir>/updates/updater.json``, written by the updater: when it last checked in, whether it can
  update this install (and why not), and the progress of the last update it ran.

The worker's ``updates`` periodic job looks at GitHub's list of releases once a day (``check``; an admin
can turn that off or press *Check now*) so the page can say what's new, and records each finished update
in the activity log. Nothing here ever starts an update by itself.

Which release is offered (``pick``) depends on what an admin chose to follow: the long-term version
(``release_lines.LONG_TERM``) or every release.
"""

from __future__ import annotations

import json
import logging
import os
import re
import secrets
import stat
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

from . import __version__
from .db import audit, transaction
from .formatting import parse as parse_time
from .release_lines import LONG_TERM, Version
from .schedule import periodic

log = logging.getLogger(__name__)

REPOSITORY = "JackD99/OfficeSentry"
IMAGE = "ghcr.io/jackd99/officesentry"
RELEASES_URL = f"https://api.github.com/repos/{REPOSITORY}/releases"
RELEASES_PAGE = f"https://github.com/{REPOSITORY}/releases"
DEPLOY_DOCS = "https://officesentry.co.uk/docs/install/"  # DEPLOY.md on the website

FOLDER = "updates"
REQUEST_FILE = "request.json"
STATUS_FILE = "updater.json"
FORMAT = 1  # of both files; a reader ignores a file of a format it doesn't know
MAX_FILE_BYTES = 256 * 1024
# The updater checks in every 30 seconds; a minute and a half without one means it isn't running.
FRESH = timedelta(seconds=90)
# A request the updater hasn't picked up in this long is refused rather than acted on later.
REQUEST_MAX_AGE = timedelta(minutes=10)
# The app's note, in the data folder, about a restore asked for or running, and how long each counts for.
RESTORE_FILE = "restore.json"
RESTORE_ASKED = timedelta(minutes=15)
RESTORE_BEAT = timedelta(minutes=5)

CHECK_KEY = "updates.check"  # "off" turns the daily release check off
RELEASES_KEY = "updates.releases"
CHECKED_KEY = "updates.checked_at"
ERROR_KEY = "updates.check_error"
AUDITED_KEY = "updates.audited_job"
CHECK_EVERY = timedelta(hours=24)
RETRY_EVERY = timedelta(hours=1)
KEEP_RELEASES = 15  # kept when the install isn't that far behind; every newer release is kept when it is
PER_PAGE = 100  # GitHub's most
PAGES = 5  # of the release list read at most: 500 releases
CUT_KEY = "updates.cut"  # "1": GitHub had more newer releases than were read
FOLLOW_KEY = "updates.follow"  # "every", or unset for the long-term version
FOLLOWS = ("long_term", "every")
SECTION_CHARS = 12_000
TIMEOUT = 10

JOB_ID = re.compile(r"[0-9a-f]{16}")
# The release notes' own sections, in the order the page shows them (CHANGELOG.md, "Action required" ...).
SECTIONS = {
    "action required": "action",
    "new microsoft permissions": "permissions",
    "database upgrade": "database",
    "security": "security",
}
# What a new major version's first release (3.0.0) also keeps of its notes, since the page shows what changes.
MAJOR_SECTIONS = {**SECTIONS, "what changes": "changes", "changed": "changed", "removed": "removed"}
FINISHED = ("done", "rolled_back", "failed", "refused")


def running() -> Version | None:
    """The version of this code, or None for a development build (``2.3.0.dev0``), which is never offered
    an update: it isn't a release."""
    return Version.parse(__version__)


# -- Releases ------------------------------------------------------------------------------------------------


@dataclass
class Release:
    version: str
    published_at: str
    url: str
    summary: str = ""
    sections: dict[str, str] = field(default_factory=dict)  # SECTIONS values -> the section's Markdown

    @property
    def parsed(self) -> Version:
        return Version.parse(self.version) or Version(0, 0, 0)

    @property
    def starts_major(self) -> bool:
        """The first release of a major version (3.0.0)."""
        return self.parsed.minor == self.parsed.patch == 0

    @property
    def action(self) -> str:
        return self.sections.get("action", "")

    @property
    def asks(self) -> bool:
        """The notes' Action required section asks something of people. Every release fills it in, saying
        "None" when there's nothing to do (CONTRIBUTING.md, "Releases"), in bold or italics or not."""
        text = _plain(self.action)
        return bool(text) and not re.match(r"none\b", text)  # "Nonetheless, ..." still asks

    @property
    def permissions(self) -> str:
        return self.sections.get("permissions", "")

    @property
    def database(self) -> str:
        return self.sections.get("database", "")

    @property
    def security(self) -> str:
        return self.sections.get("security", "")

    @property
    def upgrades_database(self) -> bool:
        """The notes' Database upgrade section says yes (it starts "No" when there's none)."""
        text = _plain(self.database)
        return bool(text) and not re.match(r"(no|none)\b", text)  # "Note: ..." is still an upgrade


def _plain(text: str) -> str:
    """A section's text in lower case, without bold or italics ("**None.**", "_None_")."""
    return re.sub(r"[*_]+", " ", text).strip().lower()


def _cap(text: str) -> str:
    text = text.strip()
    return text if len(text) <= SECTION_CHARS else text[:SECTION_CHARS].rsplit("\n", 1)[0] + "\n\n…"


def parse_notes(body: str, wanted: dict[str, str] = SECTIONS) -> tuple[str, dict[str, str]]:
    """A release's notes (its CHANGELOG.md section) as the opening summary and the sections people must read
    before updating; the rest (Added, Changed, Fixed) stays on GitHub. A heading below a section's own level
    ("#### Docker" under "### Action required") is part of that section."""
    summary_lines: list[str] = []
    sections: dict[str, list[str]] = {}
    current: list[str] | None = summary_lines
    level = 0  # of the heading the current section started with
    for line in (body or "").replace("\r\n", "\n").split("\n"):
        heading = re.match(r"(#{2,6})\s+(.*?)\s*$", line)
        if heading and not (current is not None and current is not summary_lines and len(heading[1]) > level):
            key = wanted.get(heading[2].rstrip(":").strip().lower())  # "Action Required:" too
            current = sections.setdefault(key, []) if key else None
            level = len(heading[1])
            continue
        if current is not None:
            current.append(line)
    return _cap("\n".join(summary_lines)), {k: _cap("\n".join(v)) for k, v in sections.items() if "".join(v).strip()}


def from_github(item: dict) -> Release | None:
    """One entry of GitHub's release list, if it's a published release (not a draft or a pre-release)."""
    if not isinstance(item, dict) or item.get("draft") or item.get("prerelease"):
        return None
    version = Version.parse(str(item.get("tag_name") or ""))
    if version is None:
        return None
    starts_major = version.minor == version.patch == 0
    summary, sections = parse_notes(str(item.get("body") or ""), MAJOR_SECTIONS if starts_major else SECTIONS)
    url = str(item.get("html_url") or "")
    return Release(
        version=str(version),
        published_at=str(item.get("published_at") or ""),
        url=url if url.startswith(f"https://github.com/{REPOSITORY}/") else f"{RELEASES_PAGE}/tag/v{version}",
        summary=summary,
        sections=sections,
    )


class CheckFailed(Exception):
    pass


def _page(session, url: str, params: dict | None, timeout: float):
    """One page of GitHub's release list: the response, and the releases on it."""
    try:
        response = (session or requests).get(
            url,
            params=params,
            headers={
                "Accept": "application/vnd.github+json",
                "X-GitHub-Api-Version": "2022-11-28",
                "User-Agent": f"OfficeSentry/{__version__}",
            },
            timeout=timeout,
        )
    except requests.RequestException as exc:
        raise CheckFailed(f"GitHub couldn't be reached ({type(exc).__name__}).") from exc
    if response.status_code in (403, 429):
        raise CheckFailed("GitHub's limit on checks from this server's address was reached; it tries again later.")
    if response.status_code != 200:
        raise CheckFailed(f"GitHub answered {response.status_code}.")
    try:
        items = response.json()
    except ValueError as exc:
        raise CheckFailed("GitHub's answer wasn't readable.") from exc
    if not isinstance(items, list):
        raise CheckFailed("GitHub's answer wasn't a list of releases.")
    return response, [r for r in (from_github(i) for i in items) if r]


def fetch(session=None, timeout: float = TIMEOUT, current: Version | None = None) -> tuple[list[Release], bool]:
    """Office Sentry's published releases, newest first, from GitHub: every one newer than ``current`` (the
    running version), so none of their Action required is missed however far behind the install is, and at
    least KEEP_RELEASES. Also whether those are all the newer ones: False when GitHub had more pages of them
    than ``PAGES``. The running release is kept too, for its date. Raises CheckFailed with words for people."""
    current = current or running()
    # GitHub's list goes by date, and a fix to the long-term version comes out among later versions. But every
    # release after 3.0.5 by number came out after 3.0.0, so once that one is seen there are no more to find.
    first = Version(current.major, current.minor, 0) if current else None
    found: list[Release] = []
    url, params, complete = RELEASES_URL, {"per_page": PER_PAGE}, True
    for _ in range(PAGES):
        response, page = _page(session, url, params, timeout)
        found += page
        url, params = (response.links.get("next") or {}).get("url", ""), None
        if not url.startswith(f"{RELEASES_URL}?"):  # the last page (or a link that isn't GitHub's list)
            break
        if current is None or any(r.parsed == first for r in page):
            break
    else:
        complete = False
    found.sort(key=lambda r: r.parsed, reverse=True)
    behind = sum(1 for r in found if current and r.parsed > current)
    return found[: max(KEEP_RELEASES, behind + 1)], complete


def _setting(conn, key: str) -> str | None:
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row[0] if row else None


def _put(conn, key: str, value: str | None) -> None:
    if value is None:
        conn.execute("DELETE FROM settings WHERE key = ?", (key,))
    else:
        conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )


def checking(conn) -> bool:
    """Whether the daily release check is on (it is unless an admin turned it off)."""
    return _setting(conn, CHECK_KEY) != "off"


def set_checking(conn, on: bool) -> None:
    _put(conn, CHECK_KEY, None if on else "off")


def check(conn, now: datetime | None = None, session=None) -> list[Release]:
    """Ask GitHub for the releases now and keep them. Raises CheckFailed (after recording why)."""
    now = now or datetime.now(UTC)
    stamp = now.strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        found, complete = fetch(session)
    except CheckFailed as exc:
        with transaction(conn):
            _put(conn, CHECKED_KEY, stamp)
            _put(conn, ERROR_KEY, str(exc))
        raise
    with transaction(conn):
        _put(conn, RELEASES_KEY, json.dumps([asdict(r) for r in found]))
        _put(conn, CHECKED_KEY, stamp)
        _put(conn, ERROR_KEY, None)
        _put(conn, CUT_KEY, None if complete else "1")
    return found


def releases(conn) -> list[Release]:
    """The releases from the last check, newest first."""
    try:
        items = json.loads(_setting(conn, RELEASES_KEY) or "[]")
    except ValueError:
        return []
    out = []
    for item in items if isinstance(items, list) else []:
        try:
            release = Release(**item)
        except TypeError:
            continue
        if Version.parse(release.version):
            out.append(release)
    return out


def following(conn) -> str:
    """What this install follows, one of FOLLOWS: the long-term version unless an admin chose every release."""
    return "every" if _setting(conn, FOLLOW_KEY) == "every" else "long_term"


def follow(conn, choice: str) -> None:
    _put(conn, FOLLOW_KEY, "every" if choice == "every" else None)


def long_term_line(current: Version) -> tuple[int, int] | None:
    """The long-term version ``current`` is on or leads to, or None when it's past the last one known."""
    return next((line for line in sorted(LONG_TERM) if line >= current.line), None)


def fits(release: Release, current: Version, choice: str) -> bool:
    """Whether ``release`` is one this install follows. Following the long-term version leaves out what comes
    after it (3.1.0), up to the next major version's first (4.0.x), which someone on 3.0 can move to; ``pick`` puts
    3.0's own fixes before it. An install already past it follows every release, since there's no going back."""
    line, theirs = long_term_line(current), release.parsed.line
    if choice == "every" or line is None or theirs <= line:
        return True
    return current.line == line and theirs == (line[0] + 1, 0)


def before_ours(release: Release, current: Version, ours: Release | None) -> bool:
    """A higher number that came out before the release running, on another line: 3.1.0, out before the fixes in
    3.0.5, doesn't have them, so it isn't an update. The updater checks the same with GitHub (``not_older``)."""
    if ours is None or release.parsed.line == current.line:
        return False
    theirs, mine = parse_time(release.published_at), parse_time(ours.published_at)
    return bool(theirs and mine and theirs < mine)


def pick(found: list[Release], current: Version, choice: str) -> Release | None:
    """The release to offer, of ``found`` (which can include the running one): the newest that this install
    follows with the running major version, and only once there's none, the newest of the next. So a new major
    version is always installed by the last release before it."""
    ours = next((r for r in found if r.parsed == current), None)
    able = [r for r in found if r.parsed > current and fits(r, current, choice) and not before_ours(r, current, ours)]
    if not able:
        return None
    major = min(r.parsed.major for r in able)
    return max((r for r in able if r.parsed.major == major), key=lambda r: r.parsed)


def available(conn, current: Version | None = None) -> Release | None:
    """The release to offer this install, when there's one."""
    current = current or running()
    return pick(releases(conn), current, following(conn)) if current else None


@dataclass
class CheckState:
    on: bool
    checked_at: str | None  # the last check, whether it worked or not
    error: str | None  # why the last check failed
    known: bool = False  # a check has worked, so the releases kept are GitHub's
    cut: bool = False  # GitHub had more newer releases than the check read


def check_state(conn) -> CheckState:
    return CheckState(
        checking(conn),
        _setting(conn, CHECKED_KEY),
        _setting(conn, ERROR_KEY),
        _setting(conn, RELEASES_KEY) is not None,
        _setting(conn, CUT_KEY) == "1",
    )


def due(conn, now: datetime) -> bool:
    if not checking(conn):
        return False
    last = parse_time(_setting(conn, CHECKED_KEY))
    if last is None:
        return True
    return now - last >= (RETRY_EVERY if _setting(conn, ERROR_KEY) else CHECK_EVERY)


# -- The request and the updater's status ---------------------------------------------------------------------

NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
NONBLOCK = getattr(os, "O_NONBLOCK", 0)


def folder(data_dir: Path) -> Path:
    return Path(data_dir) / FOLDER


def read_json(path: Path, dir_fd: int | None = None) -> dict | None:
    """A small JSON object of a format this version knows, or None (``read_object``)."""
    value = read_object(path, dir_fd)
    return value if value and value.get("format") == FORMAT else None


def read_object(path: Path, dir_fd: int | None = None) -> dict | None:
    """A small JSON object from ``path``, or None when it's missing, too big, not JSON, a symlink or not a
    regular file (a named pipe there is never waited on). With ``dir_fd``, ``path`` is a name in that folder."""
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW | NONBLOCK, dir_fd=dir_fd)
    except OSError:
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None
    with os.fdopen(fd, "rb") as f:
        data = f.read(MAX_FILE_BYTES + 1)
    if len(data) > MAX_FILE_BYTES:
        return None
    try:
        value = json.loads(data)
    except (ValueError, RecursionError):  # RecursionError: nested deeper than Python parses
        return None
    return value if isinstance(value, dict) else None


def write_json(path: Path, value: dict, mode: int = 0o644, dir_fd: int | None = None) -> None:
    """Replace ``path`` with ``value`` in one step (a reader never sees half a file), never following a link
    someone left in its place. With ``dir_fd``, ``path`` is a name in that folder."""
    path = Path(path)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, mode, dir_fd=dir_fd)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(value, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode, dir_fd=dir_fd)
        os.replace(tmp, path, src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
    except BaseException:
        try:
            os.unlink(tmp, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        raise


@dataclass
class Step:
    key: str
    title: str
    state: str = "pending"  # pending, running, done, failed, skipped
    detail: str = ""


@dataclass
class Job:
    id: str
    target: str
    current: str = ""
    requested_by: str = ""
    state: str = "running"  # running, then one of FINISHED
    message: str = ""
    started_at: str = ""
    finished_at: str = ""
    steps: list[Step] = field(default_factory=list)
    restarted_updater: str = ""  # "", "pending", "done" or "failed"
    # What going back needs if the updater itself restarts part way: the images before and after, the
    # database's version before the switch, and the files it replaced.
    image: str = ""
    previous_image: str = ""
    schema: str = ""
    # The release's files it installs besides the image ("docker-compose.yml,Caddyfile"), each kept as
    # <file>.before-update to go back to.
    files: str = ""
    # The copy of the database made with everything stopped: its name and SHA-256, or NO_COPY when the release
    # didn't change the database. Until it's known, the token asked for in its name, made once both were stopped
    # (at ``stopped_at``). ``copy_restored`` is "yes" once going back has put it back, which it does once.
    copy: str = ""
    copy_hash: str = ""
    copy_token: str = ""
    stopped_at: str = ""
    copy_restored: str = ""

    @property
    def finished(self) -> bool:
        return self.state in FINISHED

    @property
    def step(self) -> Step | None:
        """The step under way, or the one that failed."""
        return next((s for s in self.steps if s.state in ("running", "failed")), None)

    @classmethod
    def load(cls, data) -> Job | None:
        if not isinstance(data, dict):
            return None
        try:
            steps = [Step(**s) for s in data.get("steps") or [] if isinstance(s, dict)]
            values = {k: str(v) for k, v in data.items() if k in cls.__dataclass_fields__ and k != "steps"}
            return cls(**values, steps=steps)
        except TypeError:
            return None


@dataclass
class Status:
    """What the updater last said about itself (``updater.json``), as the Updates page reads it."""

    connected: bool = False
    seen_at: str | None = None
    version: str = ""
    ready: bool = False
    next_major: bool = False  # it can install the next major version (from 2.12.0 on)
    problem: str = ""
    install: dict = field(default_factory=dict)
    job: Job | None = None

    @property
    def running_job(self) -> Job | None:
        return self.job if self.job and not self.job.finished else None


def status(data_dir: Path, now: datetime | None = None) -> Status:
    data = read_json(folder(data_dir) / STATUS_FILE)
    if not data:
        return Status()
    now = now or datetime.now(UTC)
    seen = parse_time(data.get("seen_at"))
    install = data.get("install") if isinstance(data.get("install"), dict) else {}
    return Status(
        connected=bool(seen and now - seen <= FRESH),
        seen_at=data.get("seen_at") if seen else None,
        version=str(data.get("version") or ""),
        ready=data.get("ready") is True,
        next_major=data.get("next_major") is True,
        problem=str(data.get("problem") or ""),
        install={str(k): str(v) for k, v in install.items()},
        job=Job.load(data.get("job")),
    )


@dataclass
class Request:
    id: str
    version: str
    by: str
    at: str


def read_request(data_dir: Path) -> Request | None:
    data = read_json(folder(data_dir) / REQUEST_FILE)
    if not data:
        return None
    request = Request(*(str(data.get(k) or "")[:200] for k in ("id", "version", "by", "at")))
    return request if JOB_ID.fullmatch(request.id) else None


def restore_under_way(data_dir: Path, now: datetime) -> bool:
    """A backup is being restored from the app, or was asked for a moment ago: both would replace the database at
    once. The app's note about it goes stale, so a restore that died doesn't hold updates up for long."""
    note = read_object(Path(data_dir) / RESTORE_FILE) or {}
    for state, key, limit in (("asked", "asked_at", RESTORE_ASKED), ("running", "beat", RESTORE_BEAT)):
        if note.get("state") == state:
            at = parse_time(str(note.get(key) or ""))
            return bool(at) and -timedelta(minutes=1) <= now - at < limit
    return False


def request_update(data_dir: Path, version: Version, username: str, now: datetime | None = None) -> str:
    """Ask the updater to install ``version``; returns the request's id."""
    place = folder(data_dir)
    place.mkdir(mode=0o700, exist_ok=True)
    job_id = secrets.token_hex(8)
    stamp = (now or datetime.now(UTC)).strftime("%Y-%m-%dT%H:%M:%SZ")
    write_json(
        place / REQUEST_FILE,
        {"format": FORMAT, "id": job_id, "version": str(version), "by": username, "at": stamp},
    )
    return job_id


def waiting(data_dir: Path, state: Status, now: datetime | None = None) -> Request | None:
    """A request the updater hasn't picked up yet (and still may)."""
    request = read_request(data_dir)
    if not request or (state.job and state.job.id == request.id):
        return None
    at = parse_time(request.at)
    if not at or (now or datetime.now(UTC)) - at > REQUEST_MAX_AGE:
        return None
    return request


# -- The worker's part ----------------------------------------------------------------------------------------

AUDIT_ACTIONS = {
    "done": "update_installed",
    "rolled_back": "update_rolled_back",
    "failed": "update_failed",
    "refused": "update_refused",
}


def record_finished(conn, data_dir: Path) -> bool:
    """Put the updater's last finished update in the activity log, once."""
    job = status(data_dir).job
    if not job or not job.finished or _setting(conn, AUDITED_KEY) == job.id:
        return False
    detail = f"{job.current or '?'} to {job.target}" + (f": {job.message}" if job.message else "")
    with transaction(conn):
        if _setting(conn, AUDITED_KEY) == job.id:
            return False
        audit(conn, job.requested_by or None, AUDIT_ACTIONS[job.state], detail=detail[:500])
        _put(conn, AUDITED_KEY, job.id)
    return True


@periodic("updates")
def _job(ctx) -> None:
    """Registered with the worker through ``worker.JOB_MODULES``: the activity log line for a finished
    update, and the daily look at GitHub's releases."""
    if ctx.cfg.public_demo:
        return
    record_finished(ctx.conn, ctx.cfg.data_dir)
    # Tests never ask GitHub: tests/test_updates.py runs this with GitHub's answers mocked.
    if not ctx.cfg.testing and due(ctx.conn, ctx.now):
        try:
            check(ctx.conn, ctx.now)
        except CheckFailed as exc:
            log.info("Couldn't check for new releases: %s", exc)
