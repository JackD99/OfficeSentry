"""The updater: the one part of Office Sentry that can restart it, for the Update button (Settings → Updates).

It runs as its own container, the ``updater`` service in ``docker-compose.yml`` (off until an admin turns it
on), from the same signed image as the portal, and it is the only container given the Docker socket and the
folder with ``docker-compose.yml``. The portal never gets either: it asks for a release through
``<data dir>/updates/request.json`` and reads this module's progress from ``updater.json`` (``updates.py``).
So the most a compromised portal can do is ask for a newer, genuine, signed release.

Installing release X.Y.Z, each step shown on the Updates page:

1. **check**: X.Y.Z is a published GitHub release of this repository, newer than the one running by number and
   by date, of the same major version or the next, its tag is on a commit in main's history (or, for a fix to a
   long-term version, in the history of its maintenance branch, while GitHub's rules protect that branch), and
   there's room to copy the database and to go back (looked at again after the download).
2. **verify**: the image digest GHCR gives for the tag has build provenance signed by this repository's own
   release workflow, run from a branch or tag X.Y.Z may come from (``signer``), naming the commit the release
   tag points at (cosign, as a helper container pinned by digest, so the image gains no tools).
3. **download**: pull that digest. Docker checks every layer against it. The image carries the release's
   ``docker-compose.yml`` and ``Caddyfile``: ones that changed are installed too, but only over a copy that
   is exactly the one the running release came with (``server_files``). A file edited on the server, or kept
   from an earlier release, is left to a hand update. With a new compose file, also pull the new pinned
   image of any other service that runs here (Caddy), so nothing is downloaded once it's down.
4. **switch**: stop the portal and the worker. The ``OFFICESENTRY_VERSION`` line in ``.env`` becomes
   ``X.Y.Z@<digest>`` (the file as it was is kept as ``.env.before-update``), and the new files replace the old
   (kept as ``<file>.before-update``). The new version's ``upgrade-database`` command then copies the database to
   ``backups/pre-upgrade-*`` and upgrades it, when the release changes it. The portal can write that folder but isn't
   running, and the updater keeps the copy's hash in its own volume, so what goes back later is that copy or nothing.
   The copy's name carries a token made after the stop, by which an updater cut off before it kept the hash finds it.
   The token is no secret (it's in the name); it's new, so nothing could be left under it before the stop.
   Then ``docker compose up -d web worker`` in a pinned Docker CLI helper, and Caddy is recreated or restarted when
   its settings or its file changed. The portal is down from the stop until the new one passes its health check.
5. **health**: the portal and the worker report healthy on exactly the pulled image (and Caddy runs, when
   its settings changed).
6. **finish**: the updater restarts itself on the new version.

When 4 or 5 fails it goes back by itself: stop both, put ``.env`` and the files back, restore the
pre-upgrade copy with the old version's ``restore`` command when the database was upgraded, start the old
version (and Caddy as it was) and wait for it to be healthy. An update cut off part way (the server
restarted) is finished or rolled back the same way when the updater starts again. Nothing here runs
unless an admin asked, and a request older than ten minutes is refused rather than acted on late.

The updater doing all this is the old version's, so a release answers to the ones before it, 3.0 to 2.12
included. It has to keep the ``release-files`` and ``upgrade-database --token`` commands and what they print, the
services' names and health checks, and the format of ``updater.json``, which the new updater reads to finish off.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import logging
import os
import re
import secrets
import shutil
import signal
import socket
import sqlite3
import stat
import time
from base64 import b64decode, b64encode
from dataclasses import asdict, dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import requests

from . import __version__, backups, updates
from .docker_api import Docker, DockerError
from .formatting import parse as parse_time
from .release_lines import Version, maintenance_branch
from .updates import IMAGE, REPOSITORY, Job, Step

log = logging.getLogger(__name__)

PROJECT = Path("/project")  # where docker-compose.yml's folder is mounted
SOCKET = "/var/run/docker.sock"  # where the Docker socket is mounted
STATE = Path("/state")  # the updater's own volume, out of the portal's reach: its record of the last update
# The helpers, pinned by digest (CONTRIBUTING.md, "Dependencies"). Each release brings its own.
COMPOSE_IMAGE = "docker:29.9.0-cli@sha256:1a4c7cb63513f349bdad01fcc6e0f3f2f67d37b9da86f14dc0d4a0942eecda00"
COSIGN_IMAGE = (
    "ghcr.io/sigstore/cosign/cosign:v3.0.2@sha256:b29487e48205d875c324c79583e2806d9d269c0fa299e0861bbec023d8430c8b"
)
# Who must have signed the image's build provenance (with ``signer``): GitHub's own sign-in for workflows.
OIDC_ISSUER = "https://token.actions.githubusercontent.com"
# The rules GitHub must enforce on a maintenance branch before a release from it is installed. They're what keeps
# main's history to reviewed, tested pull requests, and "creation" stops someone who can push but isn't an admin
# from making the branch themselves.
BRANCH_RULES = frozenset({"creation", "deletion", "non_fast_forward", "pull_request", "required_status_checks"})
PROVENANCE = "https://slsa.dev/provenance/v1"
GITHUB_API = f"https://api.github.com/repos/{REPOSITORY}"
REGISTRY = "https://ghcr.io"
INDEX_TYPES = (
    "application/vnd.oci.image.index.v1+json",
    "application/vnd.docker.distribution.manifest.list.v2+json",
)
COMPOSE_FILE = "docker-compose.yml"
CADDYFILE = "Caddyfile"
# The files a release comes with besides the image (release.yml attaches them). Its image carries them too
# (the Dockerfile's RELEASE_DIR), so the signature on the image covers them. The updater installs a release's
# new ones only over the copies the running release came with.
RELEASE_FILES = (COMPOSE_FILE, CADDYFILE)
RELEASE_DIR = Path("/app/release")
MAX_FILE_BYTES = 256 * 1024
# release.yml writes the release into the compose file's default version, so that alone isn't a change.
DEFAULT_VERSION = re.compile(r"\$\{OFFICESENTRY_VERSION:-[^}]*\}")
# An image a compose file pins by digest (Caddy's, restic's), on an ``image:`` line of its own.
PINNED_IMAGE = re.compile(r"^\s*image:\s*[\"']?([^\s\"'$]+@sha256:[0-9a-f]{64})[\"']?\s*$", re.MULTILINE)
PROXY_VARIABLES = ("HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY")
LABEL = "com.docker.compose."
VERSION_LABEL = "org.opencontainers.image.version"
ENV_KEPT = ".before-update"
DATABASE = "officesentry.db"
# Escape sequences (colours, cursor moves, window titles) and control characters other than line ends.
TERMINAL_CODES = re.compile(
    r"\x1b(\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(\x07|\x1b\\)?|[@-_])|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]"
)

POLL_SECONDS = 3
HEARTBEAT = timedelta(seconds=30)
COMPOSE_TIMEOUT = 20 * 60  # the portal's health check allows 15 minutes for a database upgrade
ONE_OFF_LABEL = "officesentry.updater.one-off"
ONE_OFF = ("run", "--rm", "--no-deps", "--pull", "never", "-T", "--label", f"{ONE_OFF_LABEL}=1", "web")
STOP_TIMEOUT = 5 * 60  # the worker gets 2 minutes to finish a collection
VERIFY_TIMEOUT = 5 * 60
PULL_TIMEOUT = 30 * 60
FILES_TIMEOUT = 60
# Free space an update needs, in databases. Going back takes the most: 2.6 of them, measured with the copy it restores.
ROOM_IN_DATABASES = 3
HEALTHY_WITHIN = timedelta(minutes=6)  # once compose is done: the worker's first health check is a minute in
SETTLE = timedelta(seconds=30)  # a container without a health check counts as healthy once up this long
SELF_RESTART_WAIT = timedelta(minutes=2)
REQUEST_TIMEOUT = 20

STEPS = (
    ("check", "Check the release"),
    ("verify", "Verify its signature"),
    ("download", "Download it"),
    ("switch", "Restart on the new version"),
    ("health", "Check it's working"),
    ("finish", "Restart the updater"),
)
NAMES = {"web": "the portal", "worker": "the worker", "caddy": "Caddy"}


class Refused(Exception):
    """The update stopped before anything changed; the message says why, for people."""


class Broken(Exception):
    """Something went wrong once the switch had started, so the update is rolled back."""


@dataclass
class Install:
    """The install this updater belongs to, read from Docker: compose's labels on the updater's own container
    and on the portal's."""

    project: str
    working_dir: str  # on the server
    config_files: list[str]  # on the server
    env_file: str  # on the server
    env_path: Path  # the same file, as this container sees it
    socket: str  # the Docker socket's path on the server
    image: str  # the portal's image, as docker-compose.yml names it
    image_id: str  # the image the portal runs
    current: Version | None

    def summary(self) -> dict:
        return {"project": self.project, "folder": self.working_dir, "image": self.image}


def _under(path: str, folder: str) -> bool:
    return os.path.commonpath([os.path.normpath(path), os.path.normpath(folder)]) == os.path.normpath(folder)


def service(docker: Docker, project: str, name: str) -> dict | None:
    """The newest container of a compose service, running ones first."""
    found = docker.containers({f"{LABEL}project": project, f"{LABEL}service": name, f"{LABEL}oneoff": "False"})
    found.sort(key=lambda c: (c.get("State") == "running", c.get("Created", 0)), reverse=True)
    return docker.container(found[0]["Id"]) if found else None


def discover(docker: Docker, project_dir: Path = PROJECT, hostname: str | None = None) -> Install:
    """What the updater needs to know about the install, or Refused saying what to fix."""
    if not docker.ping():
        raise Refused(
            "The updater can't reach Docker: its service in docker-compose.yml mounts the Docker socket "
            "(/var/run/docker.sock, or OFFICESENTRY_DOCKER_SOCKET in .env when it's elsewhere)."
        )
    me = docker.container(hostname or socket.gethostname()) or {}
    labels = me.get("Config", {}).get("Labels") or {}
    project, working_dir = labels.get(f"{LABEL}project"), labels.get(f"{LABEL}project.working_dir")
    if not project or not working_dir:
        raise Refused(
            "The updater wasn't started by docker compose, so it can't tell which install it belongs to. "
            "Start it with docker compose in the folder with docker-compose.yml."
        )
    mounts = {m.get("Destination"): m.get("Source") for m in me.get("Mounts") or []}
    sock = mounts.get(SOCKET)
    if not sock:
        raise Refused("The updater's container doesn't have the Docker socket mounted (see docker-compose.yml).")
    if mounts.get(str(project_dir)) != working_dir:
        raise Refused(
            f"The updater can't see the folder with docker-compose.yml: its service mounts it as {project_dir} (\".:"
            f'{project_dir}" in docker-compose.yml).'
        )
    files = [f for f in labels.get(f"{LABEL}project.config_files", "").split(",") if f]
    if not files or not all(_under(f, working_dir) for f in files):
        raise Refused("Keep docker-compose.yml, and any override file, in one folder, as DEPLOY.md does.")
    env_path = project_dir / ".env"
    if env_path.is_symlink() or not env_path.is_file():
        raise Refused(f"The updater can't find .env next to docker-compose.yml in {working_dir}.")
    web = service(docker, project, "web")
    if not web:
        raise Refused("The updater can't find the portal's container. Start Office Sentry with docker compose up -d.")
    image = str(web.get("Config", {}).get("Image") or "")
    if not image.startswith((f"{IMAGE}:", f"{IMAGE}@")):
        raise Refused(
            "This server builds Office Sentry from its source (docker-compose.build.yml) or runs another image, "
            "so the Update button can't install releases here. Update the way you set it up (DEPLOY.md, "
            '"Updating").'
        )
    return Install(
        project=project,
        working_dir=working_dir,
        config_files=files,
        env_file=os.path.join(working_dir, ".env"),
        env_path=env_path,
        socket=sock,
        image=image,
        image_id=str(web.get("Image") or ""),
        current=Version.parse((web.get("Config", {}).get("Labels") or {}).get(VERSION_LABEL)) or tag_version(image),
    )


def tag_version(image: str) -> Version | None:
    """The release an image name names exactly (``...officesentry:2.2.0``, with or without ``@sha256:...``)."""
    name = image.split("@", 1)[0].rsplit("/", 1)[-1]
    return Version.parse(name.split(":", 1)[1]) if ":" in name else None


# -- .env ----------------------------------------------------------------------------------------------------

ASSIGNMENT = re.compile(r"^(\s*(?:export\s+)?)OFFICESENTRY_VERSION\s*=(.*)$")


def set_version(text: str, value: str) -> str:
    """``.env`` with ``OFFICESENTRY_VERSION`` set to ``value``: the last line that sets it (the one compose
    uses) changes and nothing else does, line endings included; without one, a line is added."""
    newline = "\r\n" if "\r\n" in text else "\n"
    lines = text.split(newline)
    for i in range(len(lines) - 1, -1, -1):
        match = ASSIGNMENT.match(lines[i])
        if match:
            lines[i] = f"{match[1]}OFFICESENTRY_VERSION={value}"
            return newline.join(lines)
    if text and not text.endswith(newline):
        text += newline
    return f"{text}# Set by the Update button (Settings > Updates).{newline}OFFICESENTRY_VERSION={value}{newline}"


def open_folder(path: Path) -> int:
    """A descriptor for the folder at ``path`` itself. The shared folder is in the portal's data volume, so
    the portal could put a link (or a file) in its place at any moment: this raises OSError then, rather than
    have root follow it."""
    return os.open(path, os.O_RDONLY | os.O_DIRECTORY | updates.NOFOLLOW)


def rewrite(path: Path, data: bytes) -> None:
    """Write ``data`` into the file in place, so it keeps its owner and permissions: it can hold secrets, and
    the admin who made it must still be able to edit it."""
    fd = os.open(path, os.O_WRONLY | os.O_TRUNC | updates.NOFOLLOW)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())


def _write_like(path: Path, data: bytes, original: Path) -> None:
    """Put ``data`` at ``path`` in one step (a temporary file beside it, then a rename), with ``original``'s
    owner and permissions: there's always a whole file there, the old or the new."""
    st = os.stat(original, follow_symlinks=False)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    tmp.unlink(missing_ok=True)
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | updates.NOFOLLOW, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chown(tmp, st.st_uid, st.st_gid)
        except OSError:  # not root (tests): the file is ours, like the original
            pass
        os.chmod(tmp, st.st_mode & 0o777)
        os.replace(tmp, path)
        _sync_folder(path.parent)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _sync_folder(folder: Path) -> None:
    """Put a rename in ``folder`` on the disk, so a power cut can't bring back an older update's kept copy."""
    if os.name == "nt":  # tests only: Windows can't open a folder
        return
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def keep_copy(path: Path) -> Path:
    """``<file>.before-update``: the file as it was, with its owner and permissions. It replaces the last
    update's copy in one step, so there's always a whole copy."""
    copy = path.with_name(path.name + ENV_KEPT)
    _write_like(copy, path.read_bytes(), path)
    return copy


def install_file(path: Path, data: bytes) -> None:
    """Replace a release file whole. Never through a link: only a plain file is replaced."""
    if path.is_symlink() or not path.is_file():
        raise OSError(f"{path.name} isn't a plain file")
    _write_like(path, data, path)


# -- The release ---------------------------------------------------------------------------------------------


@dataclass
class Checked:
    """A release that passed every check, and what was checked."""

    version: Version
    digest: str  # the multi-platform image's
    commit: str

    @property
    def reference(self) -> str:
        return f"{IMAGE}@{self.digest}"

    @property
    def pin(self) -> str:
        """What ``OFFICESENTRY_VERSION`` becomes: the version people read, and the digest Docker uses."""
        return f"{self.version}@{self.digest}"


def signer(version: Version) -> str:
    """Who must have signed the build provenance of ``version``, as the pattern cosign matches: this repository's
    release workflow, run from main, from this version's own tag, or from its maintenance branch if it has one."""
    refs = ["heads/main", f"tags/v{version}"]
    if branch := maintenance_branch(version):
        refs.append(f"heads/{branch}")
    workflow = f"https://github.com/{REPOSITORY}/.github/workflows/release.yml"
    return f"^{re.escape(workflow)}@refs/({'|'.join(re.escape(ref) for ref in refs)})$"


class GitHub:
    """The public, read-only calls the checks make: GitHub's release and tag, and GHCR's manifest."""

    def __init__(self, session=None):
        self.session = session or requests.Session()

    def _get(self, url: str, headers: dict | None = None, **kwargs):
        headers = {"User-Agent": f"OfficeSentry-updater/{__version__}", **(headers or {})}
        try:
            return self.session.get(url, timeout=REQUEST_TIMEOUT, headers=headers, **kwargs)
        except requests.RequestException as exc:
            raise Refused(f"The updater couldn't reach {url.split('/')[2]} ({type(exc).__name__}).") from exc

    def _github(self, path: str, kind: type = dict):
        response = self._get(f"{GITHUB_API}{path}", {"Accept": "application/vnd.github+json"})
        try:
            data = response.json() if response.status_code == 200 else None
        except ValueError:
            data = None
        return response.status_code, data if isinstance(data, kind) else None

    def release(self, version: Version) -> dict:
        code, data = self._github(f"/releases/tags/v{version}")
        if code == 404:
            raise Refused(f"There's no published release {version} of Office Sentry on GitHub.")
        if data is None:
            raise Refused(f"GitHub answered {code} when asked about release {version}; try again later.")
        if data.get("draft") or data.get("prerelease"):
            raise Refused(f"{version} is a draft or a pre-release, which the Update button doesn't install.")
        return data

    def tag_commit(self, version: Version) -> str:
        """The commit the release's tag points at (through an annotated tag, when it's one)."""
        _, data = self._github(f"/git/ref/tags/v{version}")
        target = (data or {}).get("object") or {}
        for _ in range(3):
            if target.get("type") == "commit" and re.fullmatch(r"[0-9a-f]{40}", str(target.get("sha"))):
                return target["sha"]
            if target.get("type") != "tag" or not re.fullmatch(r"[0-9a-f]{40}", str(target.get("sha"))):
                break
            _, data = self._github(f"/git/tags/{target['sha']}")
            target = (data or {}).get("object") or {}
        raise Refused(f"GitHub didn't say which commit release {version} was built from.")

    def released_from(self, version: Version, commit: str) -> str:
        """The branch whose history ``commit`` is in, of those ``version`` may be released from, or "". A tag can be
        pushed on any commit, and a tag's release runs release.yml as that commit has it, so the signature alone
        doesn't say the code was ever merged. A maintenance branch counts only while GitHub protects it like main."""
        if self._in_history("main", commit):
            return "main"
        branch = maintenance_branch(version)
        return branch if branch and self._protected(branch) and self._in_history(branch, commit) else ""

    def _in_history(self, branch: str, commit: str) -> bool:
        code, data = self._github(f"/git/ref/heads/{branch}")
        if code == 404:
            return False
        target = (data or {}).get("object") or {}
        # The branch by its full name, then its commit: a tag called "main" can't stand in for the branch.
        if (data or {}).get("ref") != f"refs/heads/{branch}" or not re.fullmatch(
            r"[0-9a-f]{40}", str(target.get("sha"))
        ):
            raise Refused(f"GitHub answered {code} when asked about the {branch} branch; try again later.")
        code, data = self._github(f"/compare/{target['sha']}...{commit}?per_page=1")
        if data is None:
            raise Refused(f"GitHub answered {code} when asked whether {commit[:7]} is on {branch}; try again later.")
        return data.get("status") in ("behind", "identical")  # the branch is the base: the commit is behind it

    def _protected(self, branch: str) -> bool:
        """GitHub lists only the rules it enforces, not ones being tried out or turned off."""
        code, rules = self._github(f"/rules/branches/{branch}?per_page=100", kind=list)
        if rules is None:
            raise Refused(f"GitHub answered {code} when asked how the {branch} branch is protected; try again later.")
        return BRANCH_RULES <= {rule.get("type") for rule in rules if isinstance(rule, dict)}

    def digest(self, version: Version) -> str:
        """The digest of the multi-platform image GHCR holds under the release's tag, worked out from the
        manifest itself rather than taken on trust."""
        path = IMAGE.removeprefix("ghcr.io/")
        token = self._get(f"{REGISTRY}/token", params={"service": "ghcr.io", "scope": f"repository:{path}:pull"})
        try:
            bearer = token.json().get("token") if token.status_code == 200 else None
        except ValueError:
            bearer = None
        if not bearer:
            raise Refused("GHCR, where the release images are, didn't answer; try again later.")
        response = self._get(
            f"{REGISTRY}/v2/{path}/manifests/{version}",
            {"Authorization": f"Bearer {bearer}", "Accept": ", ".join(INDEX_TYPES)},
        )
        if response.status_code == 404:
            raise Refused(f"There's no image for {version} on GHCR.")
        if response.status_code != 200:
            raise Refused(f"GHCR answered {response.status_code} about {version}; try again later.")
        digest = "sha256:" + hashlib.sha256(response.content).hexdigest()
        stated = response.headers.get("Docker-Content-Digest")
        if stated and stated != digest:
            raise Refused(f"GHCR's image for {version} doesn't match its own digest.")
        if (response.headers.get("Content-Type") or "").split(";")[0].strip() not in INDEX_TYPES:
            raise Refused(f"GHCR's image for {version} isn't the multi-platform image a release publishes.")
        return digest


def comparable(data: bytes) -> str:
    """A compose file or Caddyfile as it's compared: line endings and the default version don't count."""
    text = data.decode("utf-8", "replace").replace("\r\n", "\n")
    return DEFAULT_VERSION.sub("${OFFICESENTRY_VERSION}", text).strip()


def fingerprint(data: bytes) -> str:
    """The hash a file is compared by (of ``comparable``), shortened for the record of the update."""
    return hashlib.sha256(comparable(data).encode("utf-8")).hexdigest()[:12]


def release_files(folder: Path = RELEASE_DIR) -> str:
    """The files this release came with, as the one line of JSON ``read_release_files`` takes apart. The
    ``release-files`` command prints it inside an image, for the updater."""
    files = {n: b64encode((folder / n).read_bytes()).decode() for n in RELEASE_FILES if (folder / n).is_file()}
    return json.dumps({"format": 1, "files": files})


def read_release_files(output: str) -> dict[str, bytes]:
    """What ``release-files`` printed in an image: file name to content, only the names expected here."""
    for line in reversed(output.splitlines()):
        if not line.strip().startswith("{"):
            continue
        try:
            files = json.loads(line)["files"]
            found = {n: b64decode(files[n], validate=True) for n in RELEASE_FILES if n in files}
        except (ValueError, KeyError, TypeError):
            continue
        return {n: data for n, data in found.items() if 0 < len(data) <= MAX_FILE_BYTES}
    return {}


def release_copy(name: str, data: bytes, version: Version) -> bytes:
    """A file as the release attaches it: release.yml writes the release into the compose file's default
    version, so the server ends up with the same file as someone who downloaded it."""
    if name != COMPOSE_FILE:
        return data
    text = data.decode("utf-8")
    return DEFAULT_VERSION.sub(lambda _m: "${OFFICESENTRY_VERSION:-" + str(version) + "}", text).encode("utf-8")


def pinned_images(text: str) -> list[str]:
    """The images a compose file pins by digest (``caddy:2@sha256:...``)."""
    return PINNED_IMAGE.findall(text)


def repository(ref: str) -> str:
    """An image reference without its tag and digest (``caddy:2@sha256:...`` is ``caddy``)."""
    name = ref.split("@", 1)[0]
    head, _, last = name.rpartition("/")
    last = last.split(":", 1)[0]
    name = f"{head}/{last}" if head else last
    return name.removeprefix("docker.io/").removeprefix("library/")


@dataclass
class FileChange:
    """A file the release brings that replaces the server's copy."""

    name: str  # in the install's folder
    data: bytes  # as the release attaches it
    old: str  # fingerprints, for the record
    new: str


def provenance(output: str) -> list[dict]:
    """The in-toto statements in cosign's output: each verified one is a JSON envelope on a line of its own."""
    statements = []
    for line in output.splitlines():
        line = line.strip()
        if not line.startswith("{"):
            continue
        try:
            statement = json.loads(b64decode(json.loads(line)["payload"]))
        except (ValueError, KeyError, TypeError):
            continue
        if isinstance(statement, dict):
            statements.append(statement)
    return statements


def matches(statement: dict, digest: str, commit: str) -> bool:
    """A statement that this image (``digest``) was built from ``commit``."""
    if statement.get("predicateType") != PROVENANCE:
        return False
    subjects = [s for s in statement.get("subject") or [] if isinstance(s, dict)]
    if not any(
        s.get("name") == IMAGE and f"sha256:{(s.get('digest') or {}).get('sha256')}" == digest for s in subjects
    ):
        return False
    build = (statement.get("predicate") or {}).get("buildDefinition") or {}
    sources = [d for d in build.get("resolvedDependencies") or [] if isinstance(d, dict)]
    return any((d.get("digest") or {}).get("gitCommit") == commit for d in sources)


# -- Docker's view of the install ------------------------------------------------------------------------------


def health(container: dict, now: datetime) -> str:
    """healthy, unhealthy or starting, from Docker's own health check (or, without one, from how long the
    container has been up)."""
    state = container.get("State") or {}
    if state.get("Restarting") or state.get("Status") in ("exited", "dead"):
        return "unhealthy"
    if not state.get("Running"):
        return "starting"
    checked = (state.get("Health") or {}).get("Status")
    if checked:
        return checked
    started = parse_time(state.get("StartedAt"))
    return "healthy" if started and now - started >= SETTLE else "starting"


def database_version(path: Path) -> int | None:
    if not path.exists():
        return None
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, timeout=10)
        try:
            return int(conn.execute("PRAGMA user_version").fetchone()[0])
        finally:
            conn.close()
    except sqlite3.Error:
        return None


# A name ``backups.before_upgrade`` gives a copy made with the updater's token.
COPY_NAME = re.compile(
    re.escape(backups.PRE_UPGRADE_PREFIX) + r"v\d+-to-v\d+-\d{8}-\d{6}-([0-9a-f]{16})(-from-[0-9A-Za-z.+-]+)?\.db"
)
NO_COPY = "none"


def is_copy(name: str, token: str) -> bool:
    """``name`` is what a copy made with ``token`` is called."""
    m = COPY_NAME.fullmatch(name)
    return bool(m and token and m[1] == token)


def token_copies(data_dir: Path, token: str) -> list[str]:
    """The names in the backups folder of copies made with ``token``."""
    try:
        folder = open_folder(Path(data_dir) / "backups")
    except OSError:
        return []
    try:
        return sorted(name for name in os.listdir(folder) if is_copy(name, token))
    finally:
        os.close(folder)


def copy_hash(data_dir: Path, name: str, alone: bool = False) -> str | None:
    """The SHA-256 of a copy in the backups folder, or None when it isn't there. The portal writes that folder, so
    neither it nor the copy may be a link. With ``alone``, first remove the files SQLite would read along with it
    (a log beside a database changes what a reader of it sees), and count one that won't go as no copy."""
    try:
        folder = open_folder(Path(data_dir) / "backups")
        try:
            for side in backups.SIDE_FILES if alone else ():
                with contextlib.suppress(FileNotFoundError):
                    os.unlink(name + side, dir_fd=folder)
            fd = os.open(name, os.O_RDONLY | os.O_NONBLOCK | updates.NOFOLLOW, dir_fd=folder)
        finally:
            os.close(folder)
        with os.fdopen(fd, "rb") as f:
            return hashlib.file_digest(f, "sha256").hexdigest() if stat.S_ISREG(os.fstat(fd).st_mode) else None
    except OSError:
        return None


def upgrade_result(output: str) -> dict:
    """What ``upgrade-database`` said, among what compose and the logs did."""
    for line in reversed(output.splitlines()):
        try:
            said = json.loads(TERMINAL_CODES.sub("", line))
        except ValueError:
            continue
        if isinstance(said, dict) and said.get("format") == 1:
            return said
    raise Broken("the new version didn't say how the database upgrade went")


def last_line(output: str) -> str:
    """The last thing a helper said, without the terminal codes Docker's CLI writes to its terminal."""
    output = TERMINAL_CODES.sub("", output)
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    return lines[-1][:300] if lines else "no output"


def sentence(text: str) -> str:
    """``text`` ending in a full stop, so another sentence can follow it."""
    text = text.strip()
    return text if text.endswith((".", "!", "?")) else f"{text}."


def sentence_case(text: str) -> str:
    return text[:1].upper() + text[1:]


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


# -- The updater -----------------------------------------------------------------------------------------------


class Updater:
    def __init__(
        self,
        docker: Docker,
        data_dir: Path,
        project_dir: Path = PROJECT,
        github: GitHub | None = None,
        clock=lambda: datetime.now(UTC),
        sleep=time.sleep,
        hostname: str | None = None,
        state_dir: Path = STATE,
    ):
        self.docker = docker
        self.data_dir = Path(data_dir)
        self.project_dir = Path(project_dir)
        self.github = github or GitHub()
        self.clock = clock
        self.sleep = sleep
        self.hostname = hostname
        self.state_dir = Path(state_dir)
        self.folder = updates.folder(self.data_dir)
        self.job: Job | None = None
        self.ready = False
        self.problem = ""
        self.install: Install | None = None
        self.last_seen: datetime | None = None
        self.handled: set[str] = set()
        self.changes: list[FileChange] = []  # the files the update under way installs

    # -- The status file -----------------------------------------------------------------------------------------

    def prepare(self) -> None:
        """The shared folder, owned like the data folder so the portal can write its request into it, and the
        last update, if there was one. That comes from the updater's own volume: the copy in the data folder
        is for the portal to show, and the portal could have changed it."""
        try:
            self.folder.mkdir(mode=0o700)
            made = True
        except FileExistsError:
            made = False
        try:
            fd = open_folder(self.folder)
        except OSError:
            raise SystemExit(f"{self.folder} isn't a folder; the updater won't write through it.") from None
        try:
            if made:
                # By the folder opened, not its name: a link swapped in after mkdir would hand its target over.
                st = self.data_dir.stat()
                try:
                    os.fchown(fd, st.st_uid, st.st_gid)
                except OSError:  # not root (tests)
                    pass
        finally:
            os.close(fd)
        if self.state_dir.is_dir():
            self.job = Job.load((updates.read_json(self.state_dir / updates.STATUS_FILE) or {}).get("job"))
        if self.job:
            self.handled.add(self.job.id)

    def save(self) -> None:
        self.last_seen = self.clock()
        status = {
            "format": updates.FORMAT,
            "seen_at": _stamp(self.last_seen),
            "version": __version__,
            "ready": self.ready,
            "next_major": True,
            "problem": self.problem,
            "install": self.install.summary() if self.install else {},
            "job": asdict(self.job) if self.job else None,
        }
        if self.state_dir.is_dir():
            updates.write_json(self.state_dir / updates.STATUS_FILE, status, mode=0o600)
        # The portal's copy, to show. It's written inside the shared folder itself, never through a link put in
        # its place, and only the page misses it when it can't be written (a full data volume): the copy above
        # is the one the updater goes by, so an update, or going back from one, never stops for this.
        try:
            fd = open_folder(self.folder)
            try:
                updates.write_json(updates.STATUS_FILE, status, dir_fd=fd)
            finally:
                os.close(fd)
        except OSError as exc:
            log.warning("The updater couldn't write its status for the portal (%s): %s", self.folder, exc)

    def refresh(self) -> None:
        """Look at the install again (its containers change with every update) and check in."""
        try:
            if not self.state_dir.is_dir():
                raise Refused(f"The updater's service needs its own volume on {self.state_dir} (docker-compose.yml).")
            self.install = discover(self.docker, self.project_dir, self.hostname)
            self.ready, self.problem = True, ""
        except Refused as exc:
            self.install, self.ready, self.problem = None, False, str(exc)
        except (OSError, DockerError) as exc:
            self.install, self.ready, self.problem = None, False, f"The updater can't read Docker's state: {exc}"
        self.save()

    def _step(self, key: str) -> Step:
        return next(s for s in self.job.steps if s.key == key)

    def begin(self, key: str, detail: str = "") -> None:
        step = self._step(key)
        step.state, step.detail = "running", detail
        self.save()

    def end(self, key: str, detail: str, state: str = "done") -> None:
        step = self._step(key)
        step.state, step.detail = state, detail
        self.save()

    def finish(self, state: str, message: str) -> None:
        """The job is over: the step under way failed (unless it's done), and what never started is skipped."""
        for s in self.job.steps:
            if s.state == "running":
                s.state = "done" if state == "done" else "failed"
            elif s.state == "pending":
                s.state = "skipped"
        self.job.state, self.job.message, self.job.finished_at = state, message, _stamp(self.clock())
        (log.info if state == "done" else log.warning)("Update to %s: %s", self.job.target, message)
        self.save()

    # -- The loop ------------------------------------------------------------------------------------------------

    def tick(self) -> None:
        if self.last_seen is None or self.clock() - self.last_seen >= HEARTBEAT:
            self.refresh()
        request = updates.read_request(self.data_dir)
        if request and request.id not in self.handled:
            self.handled.add(request.id)
            self.handle(request)

    def run_forever(self) -> None:
        self.prepare()
        with os.fdopen(self._lock_file(), "ab") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)  # a second updater waits here rather than act twice
            self.refresh()
            self.resume()
            if self.ready:
                log.info("The updater is ready for %s", self.install.working_dir)
            else:
                log.warning("The updater can't update this install: %s", self.problem)
            while True:
                self.tick()
                self.sleep(POLL_SECONDS)

    def _lock_file(self) -> int:
        """The file a second updater waits on: in the updater's own volume, or without one (when it can't
        update anyway) in the shared folder itself. Never through a link."""
        flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | updates.NOFOLLOW
        if self.state_dir.is_dir():
            return os.open(self.state_dir / ".updater.lock", flags, 0o600)
        fd = open_folder(self.folder)
        try:
            return os.open(".updater.lock", flags, 0o600, dir_fd=fd)
        finally:
            os.close(fd)

    # -- One update ----------------------------------------------------------------------------------------------

    def handle(self, request: updates.Request) -> None:
        self.changes = []
        self.job = Job(
            id=request.id,
            target=request.version[:20],
            requested_by=request.by[:64],
            started_at=_stamp(self.clock()),
            steps=[Step(key, title) for key, title in STEPS],
        )
        log.info("%s asked for %s", request.by or "Someone", request.version[:20])
        try:
            checked, install = self.check(request)
            self.switch(install, checked)
        except Refused as exc:
            self.finish("refused", str(exc))
        except Exception as exc:
            if self._step("switch").state == "pending":  # before the switch nothing has changed, so this only reports
                log.exception("The update stopped before anything was changed")
                self.finish("failed", f"Something unexpected stopped the update before anything was changed: {exc}")
                return
            # Out of the switch itself, which goes back by itself: so going back is what failed.
            log.exception("The update stopped part way")
            self.finish(
                "failed",
                f"Something unexpected stopped the update part way: {sentence(str(exc))} Check the portal works; if "
                'it doesn\'t, follow "Rolling back an update" in DEPLOY.md, or ask for help with a support package.',
            )

    def check(self, request: updates.Request) -> tuple[Checked, Install]:
        """Steps 1 to 3. Refused when anything doesn't hold; nothing on the server has changed by then."""
        self.begin("check")
        at = parse_time(request.at)
        if not at or self.clock() - at > updates.REQUEST_MAX_AGE:
            raise Refused(
                "The request was more than ten minutes old when the updater saw it, so it wasn't acted on. "
                "Press Update again."
            )
        target = Version.parse(request.version)
        if target is None:
            raise Refused(f"{request.version[:20]!r} isn't a release number.")
        self.no_restore()
        self.refresh()
        install = self.install
        if install is None:
            raise Refused(self.problem)
        current = install.current
        if current is None:
            raise Refused("The version the portal runs couldn't be read from its image. Update by hand (DEPLOY.md).")
        self.job.current = str(current)
        if target <= current:
            raise Refused(f"{target} isn't newer than {current}, the version running.")
        if target.major > current.major + 1:
            raise Refused(
                f"{target} is more than one major version ahead of {current}. Install {current.major + 1}.0 first, or "
                "read its release notes and update by hand (DEPLOY.md)."
            )
        release = self.github.release(target)
        self.not_older(target, release, current)
        commit = self.github.tag_commit(target)
        if not self.github.released_from(target, commit):
            branch = maintenance_branch(target)
            where = f"main or on a protected {branch} branch" if branch else "main"
            raise Refused(
                f"The v{target} tag points at a commit that isn't on {where}, so it isn't a release made the usual "
                "way. Nothing was installed."
            )
        self.room()
        self.end("check", f"Release {target}, published {str(release.get('published_at') or '')[:10]}")

        self.begin("verify", "Checking its image's signature…")
        checked = Checked(target, self.github.digest(target), commit)
        self.verify(checked)
        self.end(
            "verify",
            f"Signed by Office Sentry's release workflow on GitHub, built from the commit tagged v{target} "
            f"({checked.commit[:7]})",
        )

        self.begin("download", f"Downloading {target}…")
        try:
            self.docker.pull(checked.reference, timeout=PULL_TIMEOUT)
            image = self.docker.image(checked.reference)
            if not image:
                raise Refused(f"{target} didn't arrive.")
            try:
                self.docker.tag(image["Id"], IMAGE, str(target))  # a name for people: the digest is what runs
            except DockerError:
                pass
            self.docker.ensure(COMPOSE_IMAGE)  # to switch, and to go back
            self.changes = self.server_files(install, current, target, image["Id"])
            self.job.files = ",".join(c.name for c in self.changes)
            for ref in self.service_images(install):
                self.docker.ensure(ref, timeout=PULL_TIMEOUT)
        except DockerError as exc:
            raise Refused(f"Docker couldn't download {target}: {exc}") from exc
        self.job.image, self.job.previous_image = image["Id"], install.image_id
        brings = f", with a new {' and '.join(self.files())}" if self.changes else ""
        self.end("download", f"Downloaded {target}{brings}")
        return checked, install

    def not_older(self, target: Version, release: dict, current: Version) -> None:
        """Refuse a higher number that came out before the release running. Fixes to the long-term version come out
        beside later versions, so 3.1.0 can be older than 3.0.5 and lack what it fixed: a portal someone broke into
        could ask for it to bring a hole back. On one line of releases the numbers go by date already."""
        if target.line == current.line:
            return
        try:
            ours = parse_time(self.github.release(current).get("published_at"))
        except Refused as exc:
            raise Refused(f"The updater couldn't tell whether {target} came out after {current}: {exc}") from exc
        theirs = parse_time(release.get("published_at"))
        if not ours or not theirs:
            raise Refused(f"GitHub didn't say when {target} and {current} came out, so nothing was installed.")
        if theirs < ours:
            raise Refused(
                f"{target} came out before {current}, the version running, so it may not have all of its fixes. Wait "
                "for the next release after it."
            )

    def image_files(self, image_id: str) -> dict[str, bytes]:
        """The release files inside an image, read by running its ``release-files`` command with no network,
        no powers and nothing mounted. {} for an image from before it carried them."""
        result = self.docker.run(
            image_id,
            ["python", "-m", "officesentry", "release-files"],
            network="none",
            read_only=True,
            cap_drop=["ALL"],
            labels={"officesentry.updater": "files"},
            timeout=FILES_TIMEOUT,
        )
        return read_release_files(result.output) if result.code == 0 else {}

    def server_files(self, install: Install, current: Version, target: Version, image_id: str) -> list[FileChange]:
        """The release's docker-compose.yml and Caddyfile that differ from the install's, to install with it.
        They're read from its verified image (``image_id``), and the ones to compare with from the running one.

        A file the release changes only replaces the server's copy when that copy is exactly the one the
        running release came with (compared as ``comparable`` text, so line endings and the default version
        don't count): one edited on the server, or kept from an earlier release, is the admin's, so the
        release is refused with the hand steps. A file the release doesn't change stays as it is, edited or
        not. The Caddyfile only counts where Caddy runs (not behind a reverse proxy of the server's own):
        elsewhere an edited one is left alone, and an unedited one is still kept in step."""
        caddy = service(self.docker, install.project, "caddy") is not None
        new = self.image_files(image_id)
        if set(new) != set(RELEASE_FILES):
            raise Refused(
                f"The files {target} comes with couldn't be read from its image. Update by hand this time (DEPLOY.md, "
                '"Updating").'
            )
        mine = {name: self._read(name) for name in RELEASE_FILES}
        differ = [n for n in RELEASE_FILES if mine[n] is None or comparable(mine[n]) != comparable(new[n])]
        old = self.image_files(install.image_id) if differ else {}
        changes, kept = [], []
        for name in differ:
            if name in old and comparable(new[name]) == comparable(old[name]):
                continue  # the release doesn't change it: the server's copy, edits and all, is kept
            if mine[name] is not None and name in old and comparable(mine[name]) == comparable(old[name]):
                data = release_copy(name, new[name], target)
                changes.append(FileChange(name, data, fingerprint(mine[name]), fingerprint(new[name])))
            elif name != CADDYFILE or caddy:
                kept.append(name)
        if kept:
            many = len(kept) > 1
            raise Refused(
                f"{target} changes {' and '.join(kept)}, and the {'ones' if many else 'one'} on this server "
                f"{'aren' if many else 'isn'}'t the {'ones' if many else 'one'} {current} came with (changed here, "
                f"or kept from an earlier release), so the Update button won't replace {'them' if many else 'it'}. "
                'Update by hand this time, with the files attached to the release (DEPLOY.md, "Updating"), and '
                "keep changes of your own in docker-compose.override.yml."
            )
        return changes

    def _read(self, name: str) -> bytes | None:
        """The install's copy of a file, or None when it isn't a plain file the updater may write in place."""
        path = self.project_dir / name
        if path.is_symlink() or not path.is_file():
            return None
        return path.read_bytes()

    def service_images(self, install: Install) -> list[str]:
        """The pinned images a new compose file names for the services that run here besides Office Sentry's
        own (Caddy): it starts them with ``--pull never``, so any not here yet are downloaded before any downtime.
        A service that doesn't run here (restic's, run by deploy/jobs.sh) gets its image when it's next run."""
        compose = next((c for c in self.changes if c.name == COMPOSE_FILE), None)
        if compose is None:
            return []
        used = set()
        for found in self.docker.containers({f"{LABEL}project": install.project, f"{LABEL}oneoff": "False"}):
            c = self.docker.container(found["Id"]) or {}
            name = (c.get("Config", {}).get("Labels") or {}).get(f"{LABEL}service")
            if name not in ("web", "worker", "updater"):
                used.add(repository(str(c.get("Config", {}).get("Image") or "")))
        return [ref for ref in pinned_images(compose.data.decode("utf-8")) if repository(ref) in used]

    def room(self) -> None:
        """Refuse, before any downtime, when there's no room for the update to go back by itself: for the copy of
        the database an upgrade makes, the upgraded one a restore keeps, and what the restore writes as it goes."""
        db = self.data_dir / DATABASE
        if not db.exists():
            return
        size = sum(p.stat().st_size for p in (db, db.with_name(DATABASE + "-wal")) if p.exists())
        needed = ROOM_IN_DATABASES * size + backups.SPARE_BYTES
        free = shutil.disk_usage(self.data_dir).free
        if free < needed:
            raise Refused(
                f"There isn't enough disk space to update safely, so nothing was installed. It needs about "
                f"{needed // 2**20:,} MB free, enough to copy the database and to go back if the new version doesn't "
                f"start, and there's {free // 2**20:,} MB. Free some and press Update again."
            )

    def verify(self, checked: Checked) -> None:
        try:
            self.docker.ensure(COSIGN_IMAGE)
            result = self.docker.run(
                COSIGN_IMAGE,
                [
                    "verify-attestation",
                    "--new-bundle-format",
                    "--type",
                    "slsaprovenance1",
                    "--certificate-oidc-issuer",
                    OIDC_ISSUER,
                    "--certificate-identity-regexp",
                    signer(checked.version),
                    checked.reference,
                ],
                env=[f"{k}={v}" for k, v in os.environ.items() if k.upper() in PROXY_VARIABLES] + ["HOME=/tmp"],
                tmpfs={"/tmp": "rw,size=64m"},  # noqa: S108 (the helper container's own, in memory)
                read_only=True,
                cap_drop=["ALL"],
                labels={"officesentry.updater": "verify"},
                timeout=VERIFY_TIMEOUT,
            )
        except DockerError as exc:
            raise Refused(f"The signature couldn't be checked: {exc}") from exc
        if result.code != 0:
            log.warning("cosign refused %s:\n%s", checked.reference, result.output[-2000:])
            raise Refused(
                f"The image for {checked.version} isn't signed by Office Sentry's release workflow, or the signature "
                "couldn't be checked (the server needs to reach ghcr.io and tuf-repo-cdn.sigstore.dev). Nothing "
                "was installed."
            )
        if not any(matches(s, checked.digest, checked.commit) for s in provenance(result.output)):
            raise Refused(f"The signed record for {checked.version} doesn't name the commit its release tag points at.")

    # -- Switching, and going back -------------------------------------------------------------------------------

    def _compose_command(self, install: Install, args: list[str]) -> tuple[list[str], dict]:
        cmd = ["docker", "compose", "--project-name", install.project, "--project-directory", install.working_dir]
        for f in install.config_files:
            cmd += ["--file", f]
        cmd += ["--env-file", install.env_file, *args]
        options = {
            "binds": [f"{install.socket}:{SOCKET}", f"{install.working_dir}:{install.working_dir}"],
            "workdir": install.working_dir,
            "network": "none",
        }
        return cmd, options

    def compose(self, install: Install, args: list[str], timeout: float = COMPOSE_TIMEOUT):
        """``docker compose <args>`` for this install, as an admin would run it in its folder."""
        cmd, options = self._compose_command(install, args)
        return self.docker.run(COMPOSE_IMAGE, cmd, labels=self.helper_labels(install), timeout=timeout, **options)

    @staticmethod
    def helper_labels(install: Install) -> dict[str, str]:
        return {"officesentry.updater": "compose", "officesentry.updater.project": install.project}

    def switch(self, install: Install, checked: Checked) -> None:
        """Steps 4 to 6, going back by itself when 4 or 5 fails."""
        self.unchanged()
        self.no_restore()  # asked for during the download, say; one asked for from here on waits for the update
        self.room()  # the download took some
        # Before the step starts, so going back always finds this update's copies.
        text = install.env_path.read_bytes().decode("utf-8")
        keep_copy(install.env_path)
        files = self.files()
        for name in files:
            keep_copy(self.project_dir / name)
        self.begin("switch", "Stopping the portal and the worker. The portal is unavailable until it's back.")
        try:
            self.stop(install, "the portal and the worker")
            # Both made now, when nothing that writes the data volume is running.
            schema = database_version(self.data_dir / DATABASE)
            self.job.schema = "" if schema is None else str(schema)
            self.job.copy_token, self.job.stopped_at = self.new_token(), _stamp(self.clock())
            self.save()
            rewrite(install.env_path, set_version(text, checked.pin).encode("utf-8"))
            for change in self.changes:
                install_file(self.project_dir / change.name, change.data)
                log.info("Installed %s %s (was %s)", change.name, change.new, change.old)
            self.upgrade_database(install, checked)
            self.begin("switch", f"Starting {checked.version}…")
            self.start_new(install, str(checked.version))
            self.start_caddy(install, files)
            self.end("switch", f"Started {checked.version}" + (f" with its new {' and '.join(files)}" if files else ""))
            self.begin("health", "Waiting for the portal and the worker to report healthy…")
            self.wait_healthy(install, self.job.image, also=self.caddy(install, files))
            self.end("health", f"The portal and the worker are healthy on {checked.version}")
        except Exception as exc:
            reason = str(exc) if isinstance(exc, Broken) else f"Something unexpected went wrong: {exc}"
            self.rollback(install, reason)
            return
        self.job.state, self.job.message = "done", f"Office Sentry {checked.version} is running."
        self.job.finished_at = _stamp(self.clock())
        self.restart_self(install)

    def start_new(self, install: Install, version: str) -> None:
        result = self.compose(install, ["up", "-d", "--no-build", "--pull", "never", "web", "worker"])
        if result.code != 0:
            raise Broken(f"{version} didn't start: {last_line(result.output)}")

    def start_the_rest(self, install: Install) -> None:
        """After a power cut Docker starts what was running, not what compose had only created: the worker, which
        compose starts once the portal is healthy. Nothing else would, so the update would go back after waiting for
        it, and lose what people did in the new portal meanwhile. Only when the database step is over and both
        containers are the new version's: anything less is left for the wait to settle."""
        both = [service(self.docker, install.project, name) for name in ("web", "worker")]
        if not self.job.copy or any(c is None or c.get("Image") != self.job.image for c in both):
            return
        if not any((c.get("State") or {}).get("Status") == "created" for c in both):
            return
        log.info("Starting the rest of %s, which was cut off as it started", self.job.target)
        self.remove_leftovers(self.helper_labels(install))  # still at it, if only the updater was cut off
        self.start_new(install, self.job.target)

    def stop(self, install: Install, what: str) -> None:
        """The portal, the worker, and whatever an updater that was cut off left running: its compose helper first,
        which could still start the others, and last its commands at the database, which compose's stop leaves."""
        self.remove_leftovers(self.helper_labels(install))
        stopped = self.compose(install, ["stop", "web", "worker"], timeout=STOP_TIMEOUT)
        if stopped.code != 0:
            raise Broken(f"{what} wouldn't stop ({last_line(stopped.output)})")
        self.remove_leftovers({f"{LABEL}project": install.project, ONE_OFF_LABEL: "1"})

    def remove_leftovers(self, labels: dict[str, str]) -> None:
        for c in self.docker.containers(labels):
            log.warning("Removing a container an earlier step left behind (%s)", c["Id"][:12])
            self.docker.remove(c["Id"])

    def upgrade_database(self, install: Install, checked: Checked) -> None:
        """Have the new version copy the database and upgrade it while nothing else runs, and keep the copy's hash
        out of the portal's reach: going back only uses that copy (``copy_to_restore``)."""
        self.begin("switch", "Copying the database, and upgrading it if this release changes it…")
        command = ["python", "-m", "officesentry", "upgrade-database", "--token", self.job.copy_token]
        result = self.compose(install, [*ONE_OFF, *command])
        if result.code != 0:
            raise Broken(f"the database couldn't be upgraded: {last_line(result.output)}")
        name = str(upgrade_result(result.output).get("copy") or "")
        if name:
            made = is_copy(name, self.job.copy_token) and copy_hash(self.data_dir, name)
            if not made:
                raise Broken(f"the copy of the database made before upgrading it wasn't found ({name[:100]})")
            self.job.copy_hash = made
        self.job.copy = name or NO_COPY
        self.save()

    def new_token(self) -> str:
        return secrets.token_hex(8)

    def started_since(self, install: Install, when: datetime | None) -> str:
        """The portal or the worker, if Docker says its container started after ``when``; else "". A start time
        that can't be read counts as after."""
        for name in ("web", "worker"):
            container = service(self.docker, install.project, name)
            started = parse_time(((container or {}).get("State") or {}).get("StartedAt"))
            if when is None or (container is not None and (started is None or started > when)):
                return NAMES[name]
        return ""

    def copy_to_restore(self, install: Install) -> str:
        """The name of the copy going back puts back, or "" when there's nothing to put back. Called with the
        portal and the worker stopped. The copy this update made always goes back, whatever version the database
        says it is now: the new version could write that number."""
        job = self.job
        if job.copy_restored:
            return ""  # put back already, before being cut off: the old version may have run on it since
        if job.copy and job.copy != NO_COPY:
            if copy_hash(self.data_dir, job.copy, alone=True) != job.copy_hash:
                raise Broken(f"{job.copy}, the copy made before the upgrade, has changed since or is gone")
            return job.copy
        if not job.copy and job.copy_token:
            # Cut off before the copy's name was kept: it's the one with the token, so long as nothing that writes
            # the folder has run since the stop (someone starting the portal by hand on finding it down, say).
            found = token_copies(self.data_dir, job.copy_token)
            if found and (started := self.started_since(install, parse_time(job.stopped_at))):
                raise Broken(
                    f"{started} was started while the update was cut off, so the copy of the database made before "
                    "the upgrade can't be told from one left since, and none was put back"
                )
            if len(found) > 1:
                raise Broken("more than one copy of the database carries this update's name, so none was put back")
            if found:
                made = copy_hash(self.data_dir, found[0], alone=True)
                if not made:
                    raise Broken(f"{found[0]}, the copy made before the upgrade, can't be read")
                job.copy, job.copy_hash = found[0], made
                return found[0]
        # No copy of this update's making, so the database must still be as it was.
        schema = int(job.schema) if job.schema.isdigit() else None
        now = database_version(self.data_dir / DATABASE)
        if schema is not None and now is not None and now != schema:
            raise Broken(f"the database was upgraded and the copy made before (version {schema}) wasn't found")
        return ""

    def no_restore(self) -> None:
        if updates.restore_under_way(self.data_dir, self.clock()):
            raise Refused("A backup is being restored, so nothing was installed. Press Update again once that's done.")

    def unchanged(self) -> None:
        """The files the update replaces are still what was compared. The downloads since can take minutes, long
        enough for someone to edit one, and an edited file is never replaced."""
        edited = []
        for change in self.changes:
            mine = self._read(change.name)
            if mine is None or fingerprint(mine) != change.old:
                edited.append(change.name)
        if edited:
            names = " and ".join(edited)
            raise Refused(
                f"{names} on this server changed while the update was downloading, so nothing was installed. If you "
                "meant to change it, update by hand this time, with the files attached to the release (DEPLOY.md, "
                '"Updating"), and keep changes of your own in docker-compose.override.yml.'
            )

    def files(self) -> list[str]:
        """The files the update under way installs (from the job, so also after a restart part way)."""
        return [name for name in (self.job.files or "").split(",") if name in RELEASE_FILES]

    def caddy(self, install: Install, files: list[str]) -> tuple[str, ...]:
        """("caddy",) when Caddy runs here and the update changes what it runs, else ()."""
        return ("caddy",) if files and service(self.docker, install.project, "caddy") else ()

    def start_caddy(self, install: Install, files: list[str]) -> None:
        """Caddy, when it runs here and the update changes what it runs: recreated when its settings in
        docker-compose.yml changed (compose leaves it alone otherwise), and restarted to read a new Caddyfile,
        which it only reads when it starts."""
        if not self.caddy(install, files):
            return
        result = self.compose(install, ["up", "-d", "--no-deps", "--no-build", "--pull", "never", "caddy"])
        if result.code == 0 and CADDYFILE in files:
            result = self.compose(install, ["restart", "caddy"])
        if result.code != 0:
            raise Broken(f"Caddy didn't start: {last_line(result.output)}")

    def wait_healthy(self, install: Install, image_id: str, also: tuple[str, ...] = ()) -> None:
        """The portal and the worker healthy on ``image_id``, and the services in ``also`` (Caddy) healthy on
        whatever they run."""
        deadline = self.clock() + HEALTHY_WITHIN
        while True:
            states = {}
            for name in ("web", "worker", *also):
                c = service(self.docker, install.project, name)
                if not c:
                    raise Broken(f"{sentence_case(NAMES[name])}'s container is missing.")
                if name in ("web", "worker") and c.get("Image") != image_id:
                    raise Broken(f"{sentence_case(NAMES[name])} isn't running the image it should.")
                states[name] = health(c, self.clock())
            bad = [NAMES[n] for n, s in states.items() if s == "unhealthy"]
            if bad:
                raise Broken(f"{sentence_case(' and '.join(bad))} reported unhealthy.")
            if all(s == "healthy" for s in states.values()):
                return
            if self.clock() >= deadline:
                slow = " and ".join(NAMES[n] for n, s in states.items() if s != "healthy")
                raise Broken(
                    f"{sentence_case(slow)} didn't report healthy within {HEALTHY_WITHIN.seconds // 60} minutes."
                )
            self.sleep(5)

    def rollback(self, install: Install, reason: str) -> None:
        """Back to the version before: stop both, put .env and the files back, put the database back if it was
        upgraded, start the old version (and Caddy as it was) and wait for it to be healthy."""
        before = self.job.current or "the version before"
        log.warning("The update to %s failed (%s); going back to %s", self.job.target, reason, before)
        for s in self.job.steps:
            if s.state == "running":
                s.state = "failed"
        step = next((s for s in self.job.steps if s.key == "rollback"), None)  # going back again, after a restart
        if step is None:
            step = Step("rollback", f"Go back to {before}")
            self.job.steps.append(step)
        step.state, step.detail = "running", "Stopping the new version…"
        self.save()
        restored = ""
        try:
            self.stop(install, "the new version")
            kept = install.env_path.with_name(install.env_path.name + ENV_KEPT)
            rewrite(install.env_path, kept.read_bytes())
            files = self.files()
            for name in files:
                install_file(self.project_dir / name, (self.project_dir / (name + ENV_KEPT)).read_bytes())
            if copy := self.copy_to_restore(install):
                step.detail = f"Putting the database back from {copy}…"
                self.save()
                result = self.compose(
                    install,
                    [*ONE_OFF, "python", "-m", "officesentry", "restore", f"/data/backups/{copy}", "--force"],
                )
                if result.code != 0:
                    raise Broken(f"putting the database back failed ({last_line(result.output)})")
                self.job.copy_restored = "yes"
            if self.job.copy_restored:
                restored = f" The database was put back from {self.job.copy}; the upgraded one is kept in backups."
            self.job.copy = self.job.copy or NO_COPY  # settled before anything that writes the folder starts
            step.detail = f"Starting {before} again…"
            self.save()
            result = self.compose(install, ["up", "-d", "--no-build", "--pull", "never", "web", "worker"])
            if result.code != 0:
                raise Broken(f"{before} didn't start again ({last_line(result.output)})")
            self.start_caddy(install, files)
            self.wait_healthy(install, self.job.previous_image, also=self.caddy(install, files))
        except Exception as exc:
            self.finish(
                "failed",
                f"{sentence(reason)} Going back to {before} didn't work either: {sentence(str(exc))} "
                'Follow "Rolling back an update" in DEPLOY.md, or ask for help with a support package.',
            )
            return
        step.state, step.detail = "done", f"Back on {before}.{restored}"
        self.finish("rolled_back", f"Back on {before}: {sentence(reason)}{restored}")

    def restart_self(self, install: Install) -> None:
        """Last, the updater restarts on the new version too. The helper outlives this container, which compose
        replaces; if this one is still here once the helper has gone, it didn't work."""
        try:
            me = self.docker.container(self.hostname or socket.gethostname()) or {}
            if me.get("Image") == self.job.image:
                self.job.restarted_updater = "done"
                self.end("finish", "The updater already runs the new version.")
                return
            self.job.restarted_updater = "pending"
            self.begin("finish", "Restarting the updater on the new version…")
            cmd, options = self._compose_command(
                install, ["up", "-d", "--no-deps", "--no-build", "--pull", "never", "updater"]
            )
            cid = self.docker.start(COMPOSE_IMAGE, cmd, labels={"officesentry.updater": "restart"}, **options)
            deadline = self.clock() + SELF_RESTART_WAIT
            while self.clock() < deadline and self.docker.container(cid):
                self.sleep(2)
        except Exception as exc:  # the update itself worked: only this last step failed
            log.warning("The updater couldn't restart itself: %s", exc)
        self.job.restarted_updater = "failed"
        self.end(
            "finish",
            "The updater couldn't restart itself on the new version. Run docker compose up -d updater.",
            state="failed",
        )

    def resume(self) -> None:
        """An update cut off part way: the server or Docker restarted, or this is the updater it just restarted."""
        job = self.job
        if not job:
            return
        if job.state == "done" and job.restarted_updater == "pending":
            ok = Version.parse(__version__) == Version.parse(job.target)
            job.restarted_updater = "done" if ok else "failed"
            self.end(
                "finish",
                "The updater runs the new version too."
                if ok
                else "The updater didn't restart on the new version. Run docker compose up -d updater.",
                state="done" if ok else "failed",
            )
            return
        if job.finished:
            return
        states = {s.key: s.state for s in job.steps}
        if states.get("switch", "pending") == "pending":
            self.finish("failed", "The update was cut off before anything was installed. Press Update again.")
            return
        if self.install is None:
            self.finish(
                "failed",
                f"The update was cut off part way and the updater can't look at the install now ({self.problem}). "
                'Check the portal works; if it doesn\'t, follow "Rolling back an update" in DEPLOY.md.',
            )
            return
        if "rollback" not in states:
            try:
                try:
                    self.start_the_rest(self.install)
                except Broken:
                    raise
                except Exception as exc:  # Docker itself failed: go back, as switch does
                    raise Broken(f"Something unexpected went wrong starting {job.target}: {exc}") from exc
                self.wait_healthy(self.install, job.image)
                # It may have been cut off before Caddy took the new files, and the old Caddy looks healthy.
                if files := self.files():
                    try:
                        self.start_caddy(self.install, files)
                    except Broken:
                        raise
                    except Exception as exc:  # Docker itself failed: go back, as switch does
                        raise Broken(f"Something unexpected went wrong starting Caddy: {exc}") from exc
                    self.wait_healthy(self.install, job.image, also=self.caddy(self.install, files))
            except Broken as exc:
                self.rollback(self.install, f"The update was cut off part way ({exc})")
                return
            try:  # the helper that was starting it, which nothing else removes now
                self.remove_leftovers(self.helper_labels(self.install))
            except Exception as exc:
                log.warning("Couldn't remove a helper container left behind: %s", exc)
            job.state, job.message = "done", f"Office Sentry {job.target} is running."
            job.finished_at = _stamp(self.clock())
            for key in ("switch", "health"):
                self._step(key).state = "done"
            self.restart_self(self.install)
            return
        self.rollback(self.install, "The update was cut off while going back")


def main() -> None:
    """``python -m officesentry updater``: watch for requests until stopped."""

    def stop(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, stop)
    data_dir = Path(os.environ.get("OFFICESENTRY_DATA_DIR", "/data"))
    Updater(Docker(SOCKET), data_dir).run_forever()
