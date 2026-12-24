"""The updater container (``updater.py``): what it checks before installing a release, the switch, going back
by itself when the new version doesn't start, and picking up after being cut off.

Docker is a fake that behaves like a small compose install (``FakeDocker``): ``docker compose up`` reads
``.env`` to choose the image, as compose does, and a start can upgrade the database the way ``db.migrate``
does, copy first. GitHub is ``responses`` for its own tests and a stand-in for the rest.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
import requests
import responses

from officesentry import updater as up
from officesentry import updates
from officesentry.docker_api import DockerError, Result
from officesentry.release_lines import Version
from officesentry.updater import COMPOSE_IMAGE, COSIGN_IMAGE, IMAGE, Refused

NOW = datetime(2026, 11, 2, 9, 0, tzinfo=UTC)
OLD_ID = "sha256:" + "1" * 64
NEW_ID = "sha256:" + "2" * 64
DIGEST = "sha256:" + "d" * 64
COMMIT = "c" * 40
CADDY_ID = "sha256:" + "c" * 64
LABEL = "com.docker.compose."


class Killed(BaseException):
    """What happens to the updater's process when compose replaces its container."""


def statement(digest: str = DIGEST, commit: str = COMMIT, name: str = IMAGE) -> dict:
    return {
        "_type": "https://in-toto.io/Statement/v1",
        "subject": [{"name": name, "digest": {"sha256": digest.removeprefix("sha256:")}}],
        "predicateType": up.PROVENANCE,
        "predicate": {
            "buildDefinition": {
                "resolvedDependencies": [
                    {
                        "uri": "git+https://github.com/JackD99/OfficeSentry@refs/tags/v2.4.0",
                        "digest": {"gitCommit": commit},
                    }
                ]
            }
        },
    }


def cosign_output(*statements: dict) -> str:
    lines = [
        json.dumps(
            {
                "payloadType": "application/vnd.in-toto+json",
                "payload": base64.b64encode(json.dumps(s).encode()).decode(),
            }
        )
        for s in statements
    ]
    return "Verification for ghcr.io/jackd99/officesentry@... --\nThe following checks were performed\n" + "\n".join(
        lines
    )


def schema(path: Path) -> int:
    conn = sqlite3.connect(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def set_schema(path: Path, version: int) -> None:
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.commit()
    conn.close()


TOKEN = "0123456789abcdef"  # what the updater names its copy with
COPY = f"pre-upgrade-v41-to-v42-20261102-090000-{TOKEN}-from-2.2.0.db"


class FakeDocker:
    """A compose install of 2.2.0 (web, worker, and the updater itself), and a registry holding ``offers``."""

    offers = "2.4.0"

    def __init__(self, project: Path, data_dir: Path):
        self.project = project
        self.data_dir = data_dir
        self.calls: list[tuple] = []
        self.up = True
        self.health = {OLD_ID: "healthy", NEW_ID: "healthy"}
        self.migrates = False  # the new version upgrades the database when it starts
        self.fail: set[str] = set()  # compose verbs that fail ("up", "stop", "run"); "up-new" fails only on 2.4.0
        self.cosign = Result(0, cosign_output(statement()))
        self.registry = {f"{IMAGE}@{DIGEST}": NEW_ID}
        # The install files each image carries, as its release-files command prints them.
        same = {"docker-compose.yml": COMPOSE.encode(), "Caddyfile": CADDYFILE.encode()}
        self.release_files = {OLD_ID: dict(same), NEW_ID: dict(same)}
        self.images = {OLD_ID: {"Id": OLD_ID, "Config": {"Labels": {up.VERSION_LABEL: "2.2.0"}}}}
        self.names = {f"{IMAGE}:2.2.0": OLD_ID}
        self.restarted: list[list[str]] = []
        self.kill_on_restart = True
        labels = {
            f"{LABEL}project": "officesentry",
            f"{LABEL}project.working_dir": str(project),
            f"{LABEL}project.config_files": str(project / "docker-compose.yml"),
            f"{LABEL}oneoff": "False",
        }
        self.box = {}
        for name in ("web", "worker", "updater"):
            self.box[name] = {
                "Id": f"{name}-id",
                "Created": 1,
                "Image": OLD_ID,
                "State": {
                    "Running": True,
                    "Status": "running",
                    "Health": {"Status": "healthy"},
                    "StartedAt": "2026-11-01T09:00:00.123456789Z",
                },
                "Config": {
                    "Image": f"{IMAGE}:2.2.0",
                    "Labels": {**labels, f"{LABEL}service": name, up.VERSION_LABEL: "2.2.0"},
                },
                "Mounts": [],
            }
        self.box["caddy"] = {  # the https profile's; restarted only when the update changes what it runs
            "Id": "caddy-id",
            "Created": 1,
            "Image": CADDY_ID,
            "State": {"Running": True, "Status": "running", "StartedAt": "2026-11-01T09:00:00Z"},
            "Config": {"Image": f"caddy:2@{OLD_CADDY}", "Labels": {**labels, f"{LABEL}service": "caddy"}},
            "Mounts": [],
        }
        self.bad_caddyfile = ""  # one Caddy can't start with
        self.box["updater"]["Mounts"] = [
            {"Destination": up.SOCKET, "Source": "/var/run/docker.sock"},
            {"Destination": str(project), "Source": str(project)},
            {"Destination": "/data", "Source": "/var/lib/docker/volumes/officesentry_officesentry-data/_data"},
        ]

    # -- Reading

    def ping(self) -> bool:
        return self.up

    def container(self, ref: str):
        """By id, or by the updater's own hostname, which is how it finds itself."""
        found = (
            self.box["updater"]
            if ref == "updater-host"
            else next((c for c in self.box.values() if c["Id"] == ref), None)
        )
        return json.loads(json.dumps(found)) if found else None

    def containers(self, labels: dict) -> list[dict]:
        return [
            {"Id": c["Id"], "State": c["State"]["Status"], "Created": c["Created"]}
            for c in self.box.values()
            if all(c["Config"]["Labels"].get(k) == v for k, v in labels.items())
        ]

    def image(self, ref: str):
        return self.images.get(self.names.get(ref, ref))

    # -- Changing

    def pull(self, ref: str, progress=None, timeout: float = 0) -> None:
        self.calls.append(("pull", ref))
        if ref not in self.registry:
            raise DockerError(404, "manifest unknown")
        self.images[self.registry[ref]] = {
            "Id": self.registry[ref],
            "Config": {"Labels": {up.VERSION_LABEL: self.offers}},
        }
        self.names[ref] = self.registry[ref]

    def ensure(self, ref: str, timeout: float = 0) -> None:
        self.calls.append(("ensure", ref))

    def tag(self, image_id: str, repo: str, tag: str) -> None:
        self.names[f"{repo}:{tag}"] = image_id

    def run(self, image: str, cmd: list[str], *, timeout: float = 600, **options) -> Result:
        if image == COSIGN_IMAGE:
            self.calls.append(("cosign", cmd[-1]))
            self.signer = cmd[cmd.index("--certificate-identity-regexp") + 1]
            return self.cosign
        if cmd[-1] == "release-files":
            assert options["network"] == "none" and options["read_only"] and options["cap_drop"] == ["ALL"]
            assert "binds" not in options
            self.calls.append(("release-files", image))
            files = self.release_files.get(image)
            if files is None:  # an image from before the command
                return Result(2, "officesentry: error: argument command: invalid choice: 'release-files'\n")
            packed = {n: base64.b64encode(data).decode() for n, data in files.items()}
            return Result(0, json.dumps({"format": 1, "files": packed}) + "\n")
        assert image == COMPOSE_IMAGE
        assert options["network"] == "none" and f"{self.project}:{self.project}" in options["binds"]
        args = cmd[cmd.index("--env-file") + 2 :]
        assert cmd[cmd.index("--env-file") + 1] == str(self.project / ".env")
        self.calls.append(("compose", *args))
        verb = args[0]
        if verb in self.fail:
            return Result(1, f"Error response from daemon: {verb} went wrong\n")
        if verb == "stop":
            for name in args[1:]:
                kept = {k: v for k, v in self.box[name]["State"].items() if k == "StartedAt"}  # as Docker keeps it
                self.box[name]["State"] = {"Running": False, "Status": "exited", **kept}
        elif verb == "up":
            value = self._env_version()
            if "@" in value:
                image_id = self.names.get(f"{IMAGE}@{value.split('@', 1)[1]}")
            else:
                image_id = self.names.get(f"{IMAGE}:{value}")
            if image_id is None:
                return Result(1, f"No such image: {IMAGE}:{value}")
            if image_id == NEW_ID and "up-new" in self.fail:  # as Docker's CLI writes it to its terminal
                return Result(
                    1,
                    "\x1b[?25l[+] Running 2/2\r\n \x1b[32m✔\x1b[0m Container officesentry-web-1  Started\r\n"
                    "\x1b[?25hdependency failed to start: container officesentry-web-1 is unhealthy\r\n",
                )
            version = self.images[image_id]["Config"]["Labels"][up.VERSION_LABEL]
            names = [a for a in args[1:] if not a.startswith("-") and a != "never"]
            if names == ["caddy"]:
                self._start_caddy()
                return Result(0, "done\n")
            for name in names:
                state = self.health.get(image_id, "healthy")
                self.box[name].update(
                    Image=image_id,
                    State={
                        "Running": True,
                        "Status": "running",
                        "Health": {"Status": state},
                        "StartedAt": "2026-11-02T09:30:00.5Z",  # whenever the updater starts one, it's after its stop
                    },
                )
                self.box[name]["Config"].update(Image=f"{IMAGE}:{value}")
                self.box[name]["Config"]["Labels"][up.VERSION_LABEL] = version
        elif verb == "restart":
            assert args[1:] == ["caddy"]
            self._start_caddy()
        elif verb == "run":
            assert not any(self.box[name]["State"]["Running"] for name in ("web", "worker"))
            if "upgrade-database" in args:
                assert args[-3:] == ["upgrade-database", "--token", TOKEN]
                return self._upgrade_database()
            assert args[-5:-2] == ["-m", "officesentry", "restore"] and args[-1] == "--force"
            copy = self.data_dir / "backups" / Path(args[-2]).name
            assert not list(copy.parent.glob(f"{copy.name}-*"))  # nothing beside it that SQLite would read too
            self.db.write_bytes(copy.read_bytes())
        return Result(0, "done\n")

    def _upgrade_database(self) -> Result:
        """The new version's command, run with nothing else running."""
        name = ""
        if self.migrates:
            backups = self.data_dir / "backups"
            backups.mkdir(exist_ok=True)
            name = COPY
            (backups / name).write_bytes(self.db.read_bytes())
            set_schema(self.db, 42)
        said = json.dumps({"format": 1, "from": 41, "to": schema(self.db), "copy": name})
        return Result(0, f" Container officesentry-web-run-1  Created\r\nINFO Backed up the database\n{said}\n")

    def remove(self, cid: str) -> None:
        self.calls.append(("remove", cid))
        self.box = {name: c for name, c in self.box.items() if c["Id"] != cid}

    def start(self, image: str, cmd: list[str], **options) -> str:
        assert image == COMPOSE_IMAGE
        self.restarted.append(cmd[cmd.index("--env-file") + 2 :])
        self.box["updater"]["Image"] = self.names.get(f"{IMAGE}@{self._env_version().split('@')[-1]}", OLD_ID)
        if self.kill_on_restart:
            raise Killed
        return "helper-id"

    def _start_caddy(self) -> None:
        """Caddy (re)started on the compose file and Caddyfile now in the folder, as compose would."""
        pinned = up.pinned_images((self.project / "docker-compose.yml").read_text(encoding="utf-8"))
        self.box["caddy"]["Config"]["Image"] = pinned[0] if pinned else "caddy:2"
        self.box["caddy"]["Caddyfile"] = (self.project / "Caddyfile").read_text(encoding="utf-8")
        self.box["caddy"]["State"] = (
            {"Running": True, "Status": "running", "StartedAt": "2026-11-02T09:00:00Z"}
            if self.box["caddy"]["Caddyfile"] != self.bad_caddyfile
            else {"Running": False, "Status": "exited"}
        )

    @property
    def db(self) -> Path:
        return self.data_dir / "officesentry.db"

    def _env_version(self) -> str:
        for line in reversed((self.project / ".env").read_text(encoding="utf-8").splitlines()):
            if line.startswith("OFFICESENTRY_VERSION="):
                return line.split("=", 1)[1]
        return "2"


# The install files as the repository keeps them; release.yml attaches the compose file with the release's
# number as its default version.
OLD_CADDY = "sha256:" + "a" * 64
NEW_CADDY = "sha256:" + "e" * 64
COMPOSE = (
    "services:\n  web:\n    image: ghcr.io/jackd99/officesentry:${OFFICESENTRY_VERSION:-2}\n"
    f"  caddy:\n    image: caddy:2@{OLD_CADDY}\n"
)
CADDYFILE = "{$OFFICESENTRY_DOMAIN} {\n\treverse_proxy web:8000\n}\n"
# What a release that changes them brings: a new volume for the worker, Caddy's next pin and a new setting.
NEW_COMPOSE = COMPOSE.replace(OLD_CADDY, NEW_CADDY) + "  worker:\n    volumes: [tenant-keys:/tenant-keys]\n"
NEW_CADDYFILE = CADDYFILE.replace("\treverse_proxy", "\theader -Server\n\treverse_proxy")


class FakeGitHub:
    def __init__(self):
        self.releases = {
            "2.2.0": {"published_at": "2026-10-20T10:00:00Z"},
            "2.3.0": {"published_at": "2026-10-25T10:00:00Z"},
            "2.4.0": {"published_at": "2026-11-01T10:00:00Z"},
        }
        self.digests = {"2.4.0": DIGEST}
        self.commit = COMMIT
        self.branch = "main"  # whose history the tag's commit is in

    def release(self, version: Version) -> dict:
        if str(version) not in self.releases:
            raise Refused(f"There's no published release {version} of Office Sentry on GitHub.")
        return self.releases[str(version)]

    def digest(self, version: Version) -> str:
        return self.digests[str(version)]

    def tag_commit(self, version: Version) -> str:
        return self.commit

    def released_from(self, version: Version, commit: str) -> str:
        assert commit == self.commit
        return self.branch


class Clock:
    def __init__(self):
        self.now = NOW

    def __call__(self) -> datetime:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += timedelta(seconds=seconds)


@pytest.fixture
def server(tmp_path):
    project = tmp_path / "project"
    project.mkdir()
    (project / "docker-compose.yml").write_text(COMPOSE.replace(":-2}", ":-2.2.0}"), encoding="utf-8")
    (project / "Caddyfile").write_text(CADDYFILE, encoding="utf-8")
    (project / ".env").write_text(
        "OFFICESENTRY_BASE_URL=https://sentry.example.com\nOFFICESENTRY_VERSION=2.2.0\n", encoding="utf-8"
    )
    (project / ".env").chmod(0o640)
    data = tmp_path / "data"
    data.mkdir()
    set_schema(data / "officesentry.db", 41)
    state = tmp_path / "state"
    state.mkdir()
    return tmp_path


@pytest.fixture
def docker(server):
    return FakeDocker(server / "project", server / "data")


@pytest.fixture
def clock():
    return Clock()


def make(server, docker, clock, github=None) -> up.Updater:
    """An updater starting up, as the container does."""
    u = up.Updater(
        docker,
        server / "data",
        project_dir=server / "project",
        github=github or FakeGitHub(),
        clock=clock,
        sleep=clock.sleep,
        hostname="updater-host",
        state_dir=server / "state",
    )
    u.new_token = lambda: TOKEN
    u.prepare()
    u.refresh()
    return u


def ask(server, version="2.4.0", at=NOW, by="admin") -> None:
    """What the portal writes when someone presses Update (any version: the updater trusts none of it)."""
    folder = updates.folder(server / "data")
    folder.mkdir(exist_ok=True)
    stamp = at.strftime("%Y-%m-%dT%H:%M:%SZ")
    request = {"format": updates.FORMAT, "id": hashlib.sha256(f"{version}{stamp}".encode()).hexdigest()[:16]}
    updates.write_json(folder / updates.REQUEST_FILE, {**request, "version": version, "by": by, "at": stamp})


def env(server) -> str:
    return (server / "project" / ".env").read_text(encoding="utf-8")


def steps(job) -> dict:
    return {s.key: s.state for s in job.steps}


# -- Finding the install -------------------------------------------------------------------------------------


def test_it_finds_the_install_from_composes_labels(server, docker, clock):
    u = make(server, docker, clock)
    assert u.ready and u.problem == ""
    i = u.install
    assert (i.project, i.working_dir, i.current, i.image_id) == (
        "officesentry",
        str(server / "project"),
        Version(2, 2, 0),
        OLD_ID,
    )
    assert i.env_file == str(server / "project" / ".env") and i.socket == "/var/run/docker.sock"
    published = updates.status(server / "data")
    assert published.ready and published.install["folder"] == str(server / "project")


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (lambda d, s: setattr(d, "up", False), "can't reach Docker"),
        (lambda d, s: d.box["updater"]["Config"]["Labels"].clear(), "wasn't started by docker compose"),
        (lambda d, s: d.box["updater"]["Mounts"].pop(0), "doesn't have the Docker socket"),
        (lambda d, s: d.box["updater"]["Mounts"].pop(1), "can't see the folder with docker-compose.yml"),
        (
            lambda d, s: d.box["updater"]["Config"]["Labels"].update(
                {f"{LABEL}project.config_files": "/etc/other.yml"}
            ),
            "in one folder",
        ),
        (lambda d, s: (s / "project" / ".env").unlink(), "can't find .env"),
        (lambda d, s: d.box.pop("web"), "can't find the portal's container"),
        (
            lambda d, s: d.box["web"]["Config"].update(Image="officesentry:local"),
            "builds Office Sentry from its source",
        ),
        (lambda d, s: (s / "state").rmdir(), "needs its own volume"),
    ],
)
def test_it_says_what_to_fix_when_it_cant_update(server, docker, clock, change, said):
    change(docker, server)
    u = make(server, docker, clock)
    assert not u.ready and said in u.problem
    assert said in updates.status(server / "data").problem


def test_the_version_comes_from_the_image_or_its_exact_tag(server, docker, clock):
    docker.box["web"]["Config"]["Labels"].pop(up.VERSION_LABEL)
    assert make(server, docker, clock).install.current == Version(2, 2, 0)  # from :2.2.0
    docker.box["web"]["Config"]["Image"] = f"{IMAGE}:2"
    assert make(server, docker, clock).install.current is None
    assert up.tag_version(f"{IMAGE}:2.3.1@{DIGEST}") == Version(2, 3, 1)
    assert up.tag_version("localhost:5000/officesentry") is None


# -- .env ----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("A=1\nOFFICESENTRY_VERSION=2.2.0\nB=2\n", "A=1\nOFFICESENTRY_VERSION=2.4.0@x\nB=2\n"),
        ("A=1\r\nOFFICESENTRY_VERSION = 2.2.0\r\n", "A=1\r\nOFFICESENTRY_VERSION=2.4.0@x\r\n"),
        ("export OFFICESENTRY_VERSION=2\n", "export OFFICESENTRY_VERSION=2.4.0@x\n"),
        # compose takes the last line, so that's the one changed; the commented example stays.
        (
            "# OFFICESENTRY_VERSION=2.0.0\nOFFICESENTRY_VERSION=2.1.0\nOFFICESENTRY_VERSION=2.2.0\n",
            "# OFFICESENTRY_VERSION=2.0.0\nOFFICESENTRY_VERSION=2.1.0\nOFFICESENTRY_VERSION=2.4.0@x\n",
        ),
        ("A=1", "A=1\n# Set by the Update button (Settings > Updates).\nOFFICESENTRY_VERSION=2.4.0@x\n"),
        ("", "# Set by the Update button (Settings > Updates).\nOFFICESENTRY_VERSION=2.4.0@x\n"),
    ],
)
def test_only_the_version_line_changes(before, after):
    assert up.set_version(before, "2.4.0@x") == after


def test_env_keeps_its_owner_and_permissions(server):
    path = server / "project" / ".env"
    copy = up.keep_copy(path)
    assert copy.name == ".env.before-update" and copy.read_text(encoding="utf-8") == path.read_text(encoding="utf-8")
    assert oct(copy.stat().st_mode & 0o777) == "0o640"
    inode = path.stat().st_ino
    up.rewrite(path, b"OFFICESENTRY_VERSION=2.4.0\n")
    assert path.stat().st_ino == inode and oct(path.stat().st_mode & 0o777) == "0o640"
    assert not list((server / "project").glob(".*.tmp"))


# -- The release's checks --------------------------------------------------------------------------------------


GH = "https://api.github.com/repos/JackD99/OfficeSentry"


@responses.activate
def test_github_release_and_tag():
    responses.get(f"{GH}/releases/tags/v2.4.0", json={"tag_name": "v2.4.0", "draft": False, "prerelease": False})
    responses.get(f"{GH}/releases/tags/v2.5.0", json={"tag_name": "v2.5.0", "draft": True})
    responses.get(f"{GH}/releases/tags/v2.6.0", status=404)
    gh = up.GitHub()
    assert gh.release(Version(2, 4, 0))["tag_name"] == "v2.4.0"
    with pytest.raises(Refused, match="draft or a pre-release"):
        gh.release(Version(2, 5, 0))
    with pytest.raises(Refused, match="no published release 2.6.0"):
        gh.release(Version(2, 6, 0))

    # An annotated tag is followed to its commit.
    responses.get(f"{GH}/git/ref/tags/v2.4.0", json={"object": {"type": "tag", "sha": "a" * 40}})
    responses.get(f"{GH}/git/tags/{'a' * 40}", json={"object": {"type": "commit", "sha": COMMIT}})
    assert gh.tag_commit(Version(2, 4, 0)) == COMMIT
    responses.get(f"{GH}/git/ref/tags/v2.5.0", json={"object": {"type": "commit", "sha": "not-a-sha"}})
    with pytest.raises(Refused, match="which commit"):
        gh.tag_commit(Version(2, 5, 0))


HEADS = {"main": "a" * 40, "maintenance-3.0": "b" * 40}
RULES = [{"type": t, "ruleset_id": 1} for t in sorted(up.BRANCH_RULES)]


def _branches(rsps, main: str = "behind", maintenance: str | None = None, rules: list | None = RULES) -> None:
    """GitHub's answers about the branches: how the tag's commit compares with each (None: no such branch), and
    the rules on the maintenance branch."""
    for branch, status in (("main", main), ("maintenance-3.0", maintenance)):
        if status is None:
            rsps.get(f"{GH}/git/ref/heads/{branch}", status=404)
            continue
        target = {"type": "commit", "sha": HEADS[branch]}
        rsps.get(f"{GH}/git/ref/heads/{branch}", json={"ref": f"refs/heads/{branch}", "object": target})
        rsps.get(f"{GH}/compare/{HEADS[branch]}...{COMMIT}", json={"status": status, "behind_by": 3})
    rsps.get(f"{GH}/rules/branches/maintenance-3.0", json=rules, status=200 if rules is not None else 500)


@responses.activate
@pytest.mark.parametrize(
    ("status", "branch"), [("behind", "main"), ("identical", "main"), ("ahead", ""), ("diverged", "")]
)
def test_github_says_whether_the_tags_commit_is_on_main(status, branch):
    """main is the base, the tag's commit the head: on main, it's behind main or the same commit."""
    _branches(responses, status)
    assert up.GitHub().released_from(Version(2, 4, 0), COMMIT) == branch
    responses.replace(responses.GET, f"{GH}/compare/{HEADS['main']}...{COMMIT}", status=404)
    with pytest.raises(Refused, match="whether"):
        up.GitHub().released_from(Version(2, 4, 0), COMMIT)
    # An answer about something else than the branch asked for isn't an answer.
    odd = {"ref": "refs/heads/main2", "object": {"type": "commit", "sha": HEADS["main"]}}
    responses.replace(responses.GET, f"{GH}/git/ref/heads/main", json=odd)
    with pytest.raises(Refused, match="about the main branch"):
        up.GitHub().released_from(Version(2, 4, 0), COMMIT)


@responses.activate
def test_a_fix_to_the_long_term_version_can_come_from_its_protected_branch():
    _branches(responses, "diverged", "identical")
    assert up.GitHub().released_from(Version(3, 0, 1), COMMIT) == "maintenance-3.0"


@responses.activate
@pytest.mark.parametrize("version", ["2.4.0", "2.12.1", "3.0.0", "3.1.0", "3.1.1", "4.0.1"])
def test_no_other_release_can(version):
    """The branch would vouch for the commit, but it's never asked about."""
    _branches(responses, "diverged", "identical")
    assert up.GitHub().released_from(Version.parse(version), COMMIT) == ""
    assert not [c for c in responses.calls if "maintenance" in c.request.url]


@responses.activate
@pytest.mark.parametrize("missing", [*sorted(up.BRANCH_RULES), "all"])
def test_a_maintenance_branch_without_mains_protection_vouches_for_nothing(missing):
    """Otherwise anyone who can push could make the branch, or push to it, and tag what they like."""
    _branches(responses, "diverged", "identical", [r for r in RULES if missing not in (r["type"], "all")])
    assert up.GitHub().released_from(Version(3, 0, 1), COMMIT) == ""


@responses.activate
def test_a_commit_on_neither_branch_or_no_answer_about_the_rules():
    _branches(responses, "diverged", "ahead")
    assert up.GitHub().released_from(Version(3, 0, 1), COMMIT) == ""
    responses.reset()
    _branches(responses, "diverged", None)  # no such branch yet
    assert up.GitHub().released_from(Version(3, 0, 1), COMMIT) == ""
    responses.reset()
    _branches(responses, "diverged", "identical", None)
    with pytest.raises(Refused, match="how the maintenance-3.0 branch is protected"):
        up.GitHub().released_from(Version(3, 0, 1), COMMIT)


@responses.activate
def test_the_digest_is_worked_out_from_the_manifest():
    manifest = json.dumps({"schemaVersion": 2, "manifests": []}).encode()
    digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
    responses.get("https://ghcr.io/token", json={"token": "anon"})
    index = "application/vnd.oci.image.index.v1+json"
    responses.get(
        "https://ghcr.io/v2/jackd99/officesentry/manifests/2.4.0",
        body=manifest,
        headers={"Docker-Content-Digest": digest, "Content-Type": index},
    )
    gh = up.GitHub()
    assert gh.digest(Version(2, 4, 0)) == digest
    assert responses.calls[1].request.headers["Authorization"] == "Bearer anon"

    responses.replace(
        responses.GET,
        "https://ghcr.io/v2/jackd99/officesentry/manifests/2.4.0",
        body=manifest,
        headers={"Docker-Content-Digest": "sha256:" + "0" * 64, "Content-Type": index},
    )
    with pytest.raises(Refused, match="doesn't match its own digest"):
        gh.digest(Version(2, 4, 0))
    responses.replace(
        responses.GET,
        "https://ghcr.io/v2/jackd99/officesentry/manifests/2.4.0",
        body=manifest,
        headers={"Content-Type": "application/vnd.oci.image.manifest.v1+json"},
    )
    with pytest.raises(Refused, match="isn't the multi-platform image"):
        gh.digest(Version(2, 4, 0))


def test_unreachable_github_is_a_refusal():
    with responses.RequestsMock() as rsps:
        rsps.get(f"{GH}/releases/tags/v2.4.0", body=requests.ConnectionError("down"))
        with pytest.raises(Refused, match="couldn't reach api.github.com"):
            up.GitHub().release(Version(2, 4, 0))


def test_the_signed_record_must_name_this_image_and_commit():
    good = statement()
    assert up.matches(good, DIGEST, COMMIT)
    assert not up.matches(good, "sha256:" + "e" * 64, COMMIT)
    assert not up.matches(good, DIGEST, "f" * 40)
    assert not up.matches(statement(name="ghcr.io/someone/else"), DIGEST, COMMIT)
    assert not up.matches({**good, "predicateType": "https://example.com/other"}, DIGEST, COMMIT)
    assert up.provenance(cosign_output(good, statement(commit="f" * 40))) == [good, statement(commit="f" * 40)]
    assert up.provenance("Error: no matching attestations\n{not json") == []


WORKFLOW = "https://github.com/JackD99/OfficeSentry/.github/workflows/release.yml@refs/"


@pytest.mark.parametrize(
    ("version", "refs"),
    [
        ("2.4.0", {"heads/main", "tags/v2.4.0"}),
        ("3.0.0", {"heads/main", "tags/v3.0.0"}),
        ("3.0.1", {"heads/main", "tags/v3.0.1", "heads/maintenance-3.0"}),
        ("3.1.1", {"heads/main", "tags/v3.1.1"}),
    ],
)
def test_the_signer_is_this_repositorys_release_workflow(version, refs):
    """Run from main, from the release's own tag, or for a fix to a long-term version, from its branch."""
    pattern = up.signer(Version.parse(version))
    every = {"heads/main", "heads/feature", "heads/maintenance-3.0", "heads/maintenance-3.1", "heads/maintenance-3x0"}
    every |= {"heads/main/x", "tags/main", "tags/maintenance-3.0"}
    every |= {f"tags/v{v}" for v in ("2.4.0", "2.4.1", "2.4.00", "3.0.0", "3.0.1", "3.0.10", "3.1.1")}
    assert {ref for ref in every if re.search(pattern, WORKFLOW + ref)} == refs
    ok = f"{WORKFLOW}heads/main"
    for bad in (
        ok.replace("JackD99/OfficeSentry", "JackD99/OfficeSentry-fork"),
        ok.replace("release.yml", "v2.yml"),
        ok.replace("release.yml", "releaseXyml"),
        f"https://example.com/?{ok}",
        ok + "x",
    ):
        assert not re.search(pattern, bad)


# -- One update ----------------------------------------------------------------------------------------------


def test_an_update_installs_the_checked_image_and_restarts_the_updater(server, docker, clock, monkeypatch):
    u = make(server, docker, clock)
    ask(server)
    request = updates.read_request(server / "data")
    with pytest.raises(Killed):  # compose replaced the updater's own container
        u.tick()
    assert ("pull", f"{IMAGE}@{DIGEST}") in docker.calls
    assert ("cosign", f"{IMAGE}@{DIGEST}") in docker.calls
    assert ("compose", "up", "-d", "--no-build", "--pull", "never", "web", "worker") in docker.calls
    assert docker.restarted == [["up", "-d", "--no-deps", "--no-build", "--pull", "never", "updater"]]
    # .env pins the version people read and the digest Docker uses; the old one is kept.
    assert f"OFFICESENTRY_VERSION=2.4.0@{DIGEST}\n" in env(server)
    assert "OFFICESENTRY_VERSION=2.2.0" in (server / "project" / ".env.before-update").read_text(encoding="utf-8")
    assert docker.box["web"]["Image"] == docker.box["worker"]["Image"] == NEW_ID
    job = updates.status(server / "data").job
    assert job.id == request.id and job.state == "done" and job.restarted_updater == "pending"
    assert job.message == "Office Sentry 2.4.0 is running." and job.current == "2.2.0"
    assert steps(job) == {
        "check": "done",
        "verify": "done",
        "download": "done",
        "switch": "done",
        "health": "done",
        "finish": "running",
    }

    # The new updater (2.4.0) finishes the job when it starts.
    monkeypatch.setattr(up, "__version__", "2.4.0")
    again = make(server, docker, clock)
    again.resume()
    job = updates.status(server / "data").job
    assert job.restarted_updater == "done" and steps(job)["finish"] == "done"
    again.tick()  # the same request is never handled twice
    assert docker.restarted == [["up", "-d", "--no-deps", "--no-build", "--pull", "never", "updater"]]


def test_a_failed_self_restart_is_shown_but_the_update_stands(server, docker, clock):
    docker.kill_on_restart = False
    docker.box["updater"]["Image"] = OLD_ID
    docker.start = lambda image, cmd, **kw: "helper-id"  # the helper ran, but the updater wasn't replaced
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "done" and job.restarted_updater == "failed"
    assert steps(job)["finish"] == "failed" and "docker compose up -d updater" in job.steps[-1].detail


@pytest.mark.parametrize(
    ("version", "at", "said"),
    [
        ("2.4.0", NOW - timedelta(minutes=11), "more than ten minutes old"),
        ("2.2.0", NOW, "isn't newer than 2.2.0"),
        ("2.1.0", NOW, "isn't newer than 2.2.0"),
        ("4.0.0", NOW, "more than one major version ahead"),
        ("2.5.0", NOW, "no published release 2.5.0"),
        ("latest", NOW, "isn't a release number"),
    ],
)
def test_requests_it_refuses(server, docker, clock, version, at, said):
    u = make(server, docker, clock)
    ask(server, version, at)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and said in job.message
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n")
    assert not [c for c in docker.calls if c[0] in ("pull", "compose")]


def test_an_unsigned_image_is_never_installed(server, docker, clock):
    docker.cosign = Result(1, "Error: no matching attestations: ...")
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "isn't signed by Office Sentry's release workflow" in job.message
    assert steps(job) == {
        "check": "done",
        "verify": "failed",
        "download": "skipped",
        "switch": "skipped",
        "health": "skipped",
        "finish": "skipped",
    }
    assert not [c for c in docker.calls if c[0] in ("pull", "compose")]


def test_a_tag_on_a_commit_that_isnt_on_main_is_refused(server, docker, clock):
    """A tag pushed on a branch's commit gets its own release.yml run, signed like a real release."""
    github = FakeGitHub()
    github.branch = ""
    u = make(server, docker, clock, github)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "isn't on main" in job.message
    assert steps(job)["check"] == "failed"
    assert not [c for c in docker.calls if c[0] in ("cosign", "pull", "compose")]


def _offer(docker, version: str, published: str) -> FakeGitHub:
    """GitHub and the registry with ``version`` in 2.4.0's place."""
    github = FakeGitHub()
    github.releases[version] = {"published_at": published}
    github.digests[version] = DIGEST
    docker.offers = version
    return github


def test_the_next_major_version_is_installed_like_any_other(server, docker, clock):
    docker.migrates = True
    new_files(docker)
    u = make(server, docker, clock, _offer(docker, "3.0.0", "2026-11-01T10:00:00Z"))
    ask(server, "3.0.0")
    with pytest.raises(Killed):
        u.tick()
    job = updates.status(server / "data").job
    assert job.state == "done" and job.message == "Office Sentry 3.0.0 is running."
    assert f"OFFICESENTRY_VERSION=3.0.0@{DIGEST}\n" in env(server) and schema(docker.db) == 42
    assert docker.signer == up.signer(Version(3, 0, 0)) and "maintenance" not in docker.signer
    assert updates.status(server / "data").next_major  # what the page goes by


def test_and_it_goes_back_from_it_like_any_other(server, docker, clock):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    new_files(docker)
    before = project_files(server)
    u = make(server, docker, clock, _offer(docker, "3.0.0", "2026-11-01T10:00:00Z"))
    ask(server, "3.0.0")
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and "Back on 2.2.0" in job.message
    assert project_files(server) == before and schema(docker.db) == 41
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n")


def test_a_fix_from_the_maintenance_branch_needs_that_branchs_signature(server, docker, clock):
    github = _offer(docker, "3.0.1", "2026-11-01T10:00:00Z")
    github.branch = "maintenance-3.0"
    u = make(server, docker, clock, github)
    ask(server, "3.0.1")
    with pytest.raises(Killed):
        u.tick()
    assert updates.status(server / "data").job.state == "done"
    assert re.search(docker.signer, f"{WORKFLOW}heads/maintenance-3.0")


@pytest.mark.parametrize(
    ("published", "ours", "said"),
    [
        ("2026-10-19T10:00:00Z", {"published_at": "2026-10-20T10:00:00Z"}, "came out before 2.2.0"),
        ("", {"published_at": "2026-10-20T10:00:00Z"}, "GitHub didn't say when 2.4.0 and 2.2.0 came out"),
        ("2026-10-21T10:00:00Z", {}, "GitHub didn't say when"),
        ("2026-10-21T10:00:00Z", None, "couldn't tell whether 2.4.0 came out after 2.2.0"),
    ],
)
def test_a_higher_number_that_came_out_before_is_refused(server, docker, clock, published, ours, said):
    """3.1.0 can be older than 3.0.5, and then lacks its fixes: a portal someone broke into can't ask for it."""
    github = _offer(docker, "2.4.0", published)
    if ours is None:
        del github.releases["2.2.0"]
    else:
        github.releases["2.2.0"] = ours
    u = make(server, docker, clock, github)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and said in job.message
    assert not [c for c in docker.calls if c[0] in ("cosign", "pull", "compose")]


def test_a_signature_for_another_commit_is_refused(server, docker, clock):
    docker.cosign = Result(0, cosign_output(statement(commit="f" * 40)))
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "doesn't name the commit" in job.message


# -- The files a release comes with ----------------------------------------------------------------------------


def project_files(server) -> dict[str, str]:
    folder = server / "project"
    return {n: (folder / n).read_text(encoding="utf-8") for n in ("docker-compose.yml", "Caddyfile")}


def new_files(docker, compose: str = NEW_COMPOSE, caddyfile: str = NEW_CADDYFILE) -> None:
    docker.release_files[NEW_ID] = {"docker-compose.yml": compose.encode(), "Caddyfile": caddyfile.encode()}


def composed(docker) -> list[tuple]:
    return [c[1:] for c in docker.calls if c[0] == "compose"]


def test_a_releases_new_files_are_installed_with_it(server, docker, clock, caplog):
    before = project_files(server)
    (server / "project" / "docker-compose.yml").chmod(0o640)
    new_files(docker)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    job = updates.status(server / "data").job
    assert job.state == "done" and job.files == "docker-compose.yml,Caddyfile"
    assert next(s for s in job.steps if s.key == "download").detail == (
        "Downloaded 2.4.0, with a new docker-compose.yml and Caddyfile"
    )
    # Exactly what someone who downloaded the release's files would have, with the old ones kept beside them.
    folder = server / "project"
    assert project_files(server) == {
        "docker-compose.yml": NEW_COMPOSE.replace(":-2}", ":-2.4.0}"),
        "Caddyfile": NEW_CADDYFILE,
    }
    assert (folder / "docker-compose.yml").stat().st_mode & 0o777 == 0o640
    for name, text in before.items():
        assert (folder / f"{name}.before-update").read_text(encoding="utf-8") == text
    assert not [p.name for p in folder.iterdir() if p.name.endswith(".tmp")]
    # Caddy's new image arrives before any downtime; the image is checked before its files are believed.
    kinds = [c[0] for c in docker.calls]
    assert kinds.index("cosign") < kinds.index("release-files") < kinds.index("compose")
    assert docker.calls.index(("ensure", f"caddy:2@{NEW_CADDY}")) < kinds.index("compose")
    up_never = ("--no-build", "--pull", "never")
    one_off = ("run", "--rm", "--no-deps", "--pull", "never", "-T", "--label", "officesentry.updater.one-off=1", "web")
    assert composed(docker) == [
        ("stop", "web", "worker"),
        (*one_off, "python", "-m", "officesentry", "upgrade-database", "--token", TOKEN),
        ("up", "-d", *up_never, "web", "worker"),
        ("up", "-d", "--no-deps", *up_never, "caddy"),
        ("restart", "caddy"),
    ]
    assert docker.box["caddy"]["Caddyfile"] == NEW_CADDYFILE
    assert "OFFICESENTRY_BASE_URL" not in caplog.text  # nothing from .env in the log


def test_only_the_file_that_changed_is_replaced(server, docker, clock):
    new_files(docker, caddyfile=CADDYFILE)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    assert updates.status(server / "data").job.files == "docker-compose.yml"
    assert not (server / "project" / "Caddyfile.before-update").exists()
    assert ("restart", "caddy") not in composed(docker)  # compose recreates it when its settings changed


def test_a_release_with_the_same_files_leaves_caddy_and_the_files_alone(server, docker, clock):
    before = project_files(server)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    assert project_files(server) == before and updates.status(server / "data").job.files == ""
    assert [c[0] for c in composed(docker)] == ["stop", "run", "up"]
    assert not list((server / "project").glob("docker-compose.yml.*"))


def test_an_edited_file_the_release_doesnt_change_is_kept(server, docker, clock):
    mine = COMPOSE + "  # mine\n"
    (server / "project" / "docker-compose.yml").write_text(mine, encoding="utf-8")
    new_files(docker, compose=COMPOSE)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    assert project_files(server) == {"docker-compose.yml": mine, "Caddyfile": NEW_CADDYFILE}


def _edit(name: str):
    def change(docker, project):
        path = project / name
        path.write_text(path.read_text(encoding="utf-8") + "# mine\n", encoding="utf-8")

    return change


def _link(docker, project):
    (project / "docker-compose.yml").rename(project / "real.yml")
    (project / "docker-compose.yml").symlink_to(project / "real.yml")


@pytest.mark.parametrize(
    ("change", "said"),
    [
        (_edit("docker-compose.yml"), "2.4.0 changes docker-compose.yml, and the one on this server isn't the one 2.2"),
        (_edit("Caddyfile"), "2.4.0 changes Caddyfile, and the one on this server isn't the one 2.2.0 came with"),
        (lambda d, p: (p / "Caddyfile").unlink(), "2.4.0 changes Caddyfile, and the one"),
        (_link, "2.4.0 changes docker-compose.yml, and the one"),
        # Running a release from before the images carried their files: nothing to compare with.
        (
            lambda d, p: d.release_files.pop(OLD_ID),
            "2.4.0 changes docker-compose.yml and Caddyfile, and the ones on this server aren't the ones 2.2.0",
        ),
        (lambda d, p: d.release_files.pop(NEW_ID), "couldn't be read from its image"),
        (lambda d, p: d.release_files[NEW_ID].pop("Caddyfile"), "couldn't be read from its image"),
        (lambda d, p: d.release_files[NEW_ID].update(Caddyfile=b"#" * (up.MAX_FILE_BYTES + 1)), "couldn't be read"),
    ],
)
def test_files_it_wont_replace_are_left_to_a_hand_update(server, docker, clock, change, said):
    new_files(docker)
    project = server / "project"
    change(docker, project)
    before = {p.name: p.read_bytes() for p in project.iterdir()}
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and said in job.message
    assert "Update by hand this time" in job.message and 'DEPLOY.md, "Updating"' in job.message
    assert steps(job)["download"] == "failed" and steps(job)["switch"] == "skipped"
    assert {p.name: p.read_bytes() for p in project.iterdir()} == before
    assert not composed(docker)


def test_line_endings_the_default_version_and_no_caddy_dont_count(server, docker, clock):
    project = server / "project"
    compose = project / "docker-compose.yml"
    compose.write_bytes(compose.read_bytes().replace(b"\n", b"\r\n"))
    (project / "Caddyfile").write_text("# not used here\n", encoding="utf-8")
    docker.box.pop("caddy")  # a server behind a reverse proxy of its own: its Caddyfile isn't used
    new_files(docker, compose=COMPOSE)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    assert updates.status(server / "data").job.state == "done"
    assert (project / "Caddyfile").read_text(encoding="utf-8") == "# not used here\n"
    assert up.comparable(b"image: x:${OFFICESENTRY_VERSION:-2.4.0}\r\n") == "image: x:${OFFICESENTRY_VERSION}"


@pytest.mark.parametrize("broken", ["portal", "caddy"])
def test_going_back_puts_the_files_back(server, docker, clock, broken):
    before = project_files(server)
    new_files(docker)
    if broken == "portal":
        docker.health[NEW_ID] = "unhealthy"
    else:  # a Caddyfile Caddy can't read: the portal is healthy, but nobody can reach it
        docker.bad_caddyfile = NEW_CADDYFILE
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back", job.message
    assert ("Caddy" in job.message) == (broken == "caddy")
    assert project_files(server) == before
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n") and "@" not in env(server)
    assert docker.box["web"]["Image"] == OLD_ID and docker.box["caddy"]["Caddyfile"] == CADDYFILE
    assert docker.box["caddy"]["Config"]["Image"] == f"caddy:2@{OLD_CADDY}"
    assert [c[0] for c in composed(docker)] == ["stop", "run", "up", "up", "restart", "stop", "up", "up", "restart"]


def test_cut_off_part_way_the_files_go_back_too(server, docker, clock):
    """The updater restarted between writing the files and starting the new version."""
    before = project_files(server)
    new_files(docker)
    u = make(server, docker, clock)
    ask(server)
    compose = u.compose

    def cut(install, args, timeout=0):
        if args[0] == "run":
            raise Killed
        return compose(install, args, timeout)

    u.compose = cut
    with pytest.raises(Killed):
        u.tick()
    assert project_files(server) != before
    again = make(server, docker, clock)
    again.resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and project_files(server) == before


@pytest.mark.parametrize("caddy", ["good", "broken", "docker failed"])
def test_cut_off_before_caddy_took_the_new_files(server, docker, clock, caddy):
    """The portal and the worker are on the new version, and the old Caddy still runs: healthy, on old files."""
    before = project_files(server)
    new_files(docker)
    u = make(server, docker, clock)
    ask(server)
    real = u.compose

    def cut(install, args, timeout=0):
        if args[-1] == "caddy":
            raise Killed
        return real(install, args)

    u.compose = cut
    with pytest.raises(Killed):
        u.tick()
    assert docker.box["web"]["Image"] == NEW_ID
    assert "restart" not in str(composed(docker)) and project_files(server) != before
    if caddy == "broken":
        docker.bad_caddyfile = NEW_CADDYFILE
        make(server, docker, clock).resume()
        job = updates.status(server / "data").job
        assert job.state == "rolled_back" and "Caddy" in job.message
        assert project_files(server) == before and docker.box["web"]["Image"] == OLD_ID
        assert docker.box["caddy"]["Caddyfile"] == CADDYFILE
        assert docker.box["caddy"]["Config"]["Image"] == f"caddy:2@{OLD_CADDY}"
        return
    if caddy == "docker failed":
        again = make(server, docker, clock)
        normal, failures = again.compose, [DockerError(500, "server error")]

        def fails_once(install, args, timeout=0):
            if args[-1] == "caddy" and failures:
                raise failures.pop()
            return normal(install, args)

        again.compose = fails_once
        again.resume()
        job = updates.status(server / "data").job
        assert job.state == "rolled_back" and "server error" in job.message
        assert project_files(server) == before and docker.box["web"]["Image"] == OLD_ID
        return
    with pytest.raises(Killed):  # it finishes, and restarts itself last
        make(server, docker, clock).resume()
    assert updates.status(server / "data").job.state == "done"
    assert docker.box["caddy"]["Caddyfile"] == NEW_CADDYFILE
    assert docker.box["caddy"]["Config"]["Image"] == f"caddy:2@{NEW_CADDY}"


@pytest.mark.parametrize("name", ["docker-compose.yml", "Caddyfile"])
@pytest.mark.parametrize("how", ["edited", "a link", "gone"])
def test_a_file_changed_during_the_download_is_never_replaced(server, docker, clock, name, how):
    new_files(docker)
    folder = server / "project"
    u = make(server, docker, clock)
    ask(server)
    real = docker.ensure

    def meanwhile(ref, *args, **kwargs):
        if ref.startswith("caddy:"):  # the last download, after the files were compared
            path = folder / name
            text = path.read_text(encoding="utf-8")
            path.unlink()
            if how == "edited":
                path.write_text(text + "# mine\n", encoding="utf-8")
            elif how == "a link":
                (folder / "elsewhere").write_text(text, encoding="utf-8")
                path.symlink_to(folder / "elsewhere")
        return real(ref, *args, **kwargs)

    docker.ensure = meanwhile
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and name in job.message and "changed while" in job.message
    assert steps(job)["switch"] == "skipped" and not composed(docker)
    assert not list(folder.glob("*.before-update"))
    if how == "edited":
        assert (folder / name).read_text(encoding="utf-8").endswith("# mine\n")
    else:
        assert (folder / name).is_symlink() == (how == "a link")


def test_a_release_carries_its_own_files(tmp_path):
    """The Dockerfile puts them where ``release-files`` looks, and what it prints reads back the same."""
    v2 = Path(__file__).parents[1]
    dockerfile = (v2 / "Dockerfile").read_text(encoding="utf-8")
    assert "WORKDIR /app\n" in dockerfile and "\nCOPY docker-compose.yml Caddyfile ./release/\n" in dockerfile
    assert up.RELEASE_DIR == Path("/app/release")
    printed = up.release_files(v2)
    assert "\n" not in printed
    files = up.read_release_files(f"a warning\n{printed}\n")
    assert files == {n: (v2 / n).read_bytes() for n in up.RELEASE_FILES}
    # The installed compose file is the one release.yml attaches.
    attached = up.release_copy("docker-compose.yml", files["docker-compose.yml"], Version.parse("2.10.0")).decode()
    assert "officesentry:${OFFICESENTRY_VERSION:-2.10.0}" in attached and ":-2}" not in attached
    # Caddy's pin is found, so its image is downloaded before the switch.
    assert "caddy" in {up.repository(ref) for ref in up.pinned_images(attached)}


@pytest.mark.parametrize("output", ["", "no json", "{}", '{"files": {"Caddyfile": "not base64!"}}', '{"files": []}'])
def test_odd_release_files_are_no_files(output):
    assert up.read_release_files(output) == {}


def test_image_names():
    assert up.repository(f"caddy:2@{OLD_CADDY}") == "caddy"
    assert up.repository("docker.io/library/caddy:2") == "caddy"
    assert up.repository("registry.example:5000/x/y:1") == "registry.example:5000/x/y"


def _restore(server, state: str, ago: timedelta) -> None:
    at = (NOW - ago).strftime("%Y-%m-%dT%H:%M:%SZ")
    note = {"state": state, "asked_at" if state == "asked" else "beat": at}
    (server / "data" / "restore.json").write_text(json.dumps(note), encoding="utf-8")


@pytest.mark.parametrize(
    ("state", "minutes", "waits"),
    [
        ("asked", 14, True),
        ("asked", 16, False),
        ("running", 4, True),
        ("running", 6, False),
        ("done", 0, False),
        ("running", -60, False),  # a time that hasn't come can't hold updates up for good
    ],
)
def test_no_update_while_a_backup_is_being_restored(server, docker, clock, state, minutes, waits):
    _restore(server, state, timedelta(minutes=minutes))
    assert updates.restore_under_way(server / "data", NOW) is waits
    docker.kill_on_restart = False
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == ("refused" if waits else "done")
    assert ("A backup is being restored" in job.message) is waits and bool(composed(docker)) is not waits


def test_a_restore_asked_for_during_the_download_stops_the_update(server, docker, clock):
    pull = docker.pull

    def slow(*args, **kw):
        pull(*args, **kw)
        _restore(server, "asked", timedelta(0))

    docker.pull = slow
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "A backup is being restored" in job.message
    assert not composed(docker) and "@" not in env(server)


@pytest.mark.parametrize("planted", ["[]", "not json", '{"state": "running", "beat": 5}', '{"state": "asked"}'])
def test_an_odd_restore_note_doesnt_count(server, planted):
    (server / "data" / "restore.json").write_text(planted, encoding="utf-8")
    assert not updates.restore_under_way(server / "data", NOW)


def test_no_room_to_copy_the_database_and_go_back_is_refused_before_any_downtime(server, docker, clock, monkeypatch):
    size = (server / "data" / up.DATABASE).stat().st_size
    needed = 3 * size + up.backups.SPARE_BYTES
    free = [needed - 1]
    monkeypatch.setattr(up.shutil, "disk_usage", lambda path: SimpleNamespace(free=free[0]))
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "isn't enough disk space" in job.message
    assert f"about {needed // 2**20:,} MB free" in job.message
    assert job.steps[0].state == "failed" and not composed(docker) and "@" not in env(server)


def test_a_download_that_uses_up_the_room_is_refused_before_any_downtime(server, docker, clock, monkeypatch):
    free = [2**40]
    monkeypatch.setattr(up.shutil, "disk_usage", lambda path: SimpleNamespace(free=free[0]))
    pull = docker.pull

    def filling(*args, **kwargs):
        free[0] = 2**20
        return pull(*args, **kwargs)

    monkeypatch.setattr(docker, "pull", filling)
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "there's 1 MB" in job.message
    assert not composed(docker) and "@" not in env(server)


def test_a_download_that_fails_changes_nothing(server, docker, clock):
    docker.registry.clear()
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "refused" and "couldn't download 2.4.0" in job.message
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n")


# -- Going back ------------------------------------------------------------------------------------------------


def test_an_unhealthy_new_version_is_rolled_back(server, docker, clock):
    docker.health[NEW_ID] = "unhealthy"
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back"
    assert job.message == "Back on 2.2.0: The portal and the worker reported unhealthy."
    assert steps(job) == {
        "check": "done", "verify": "done", "download": "done", "switch": "done",
        "health": "failed", "finish": "skipped", "rollback": "done",
    }  # fmt: skip
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n") and "@" not in env(server)
    assert docker.box["web"]["Image"] == docker.box["worker"]["Image"] == OLD_ID
    composed = [c[1] for c in docker.calls if c[0] == "compose"]
    assert composed == ["stop", "run", "up", "stop", "up"]  # no restore: the database wasn't upgraded
    assert not docker.restarted


def test_a_version_that_never_reports_healthy_is_rolled_back(server, docker, clock):
    docker.health[NEW_ID] = "starting"
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and "didn't report healthy within 6 minutes" in job.message


def test_the_database_goes_back_with_the_version(server, docker, clock):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and job.schema == "41"
    assert f"put back from {COPY}" in job.message
    assert schema(server / "data" / "officesentry.db") == 41
    upgrade, restore = [c for c in docker.calls if c[:2] == ("compose", "run")]
    assert "upgrade-database" in upgrade
    assert restore[-3:] == ("restore", f"/data/backups/{COPY}", "--force")
    assert restore[1:7] == ("run", "--rm", "--no-deps", "--pull", "never", "-T")
    assert [c[1] for c in docker.calls if c[0] == "compose"] == ["stop", "run", "up", "stop", "run", "up"]


def _after(docker, verb: str, do) -> None:
    """Do something to the server right after the updater's first ``verb``: what the portal could, or a crash."""
    original, done = docker.run, []

    def run(image, cmd, **kw):
        result = original(image, cmd, **kw)
        if verb in cmd and not done:
            done.append(True)
            do()
        return result

    docker.run = run


def _plant(server, name: str, version: int = 41) -> Path:
    """A database of someone else's making in the folder the portal can write."""
    path = server / "data" / "backups" / name
    path.parent.mkdir(exist_ok=True)
    set_schema(path, version)
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE planted (x)")
    conn.close()
    return path


def _tables(server) -> list[str]:
    conn = sqlite3.connect(server / "data" / "officesentry.db")
    try:
        return [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    finally:
        conn.close()


@pytest.mark.parametrize("how", ["changed", "swapped", "link", "linked folder"])
def test_a_copy_that_isnt_the_one_made_is_never_put_back(server, docker, clock, how):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    backups = server / "data" / "backups"

    def tamper():
        copy = backups / COPY
        if how == "changed":
            copy.write_bytes(copy.read_bytes() + b"x")
        elif how == "swapped":
            _plant(server, "mine.db").replace(copy)
        elif how == "link":
            copy.rename(backups / "same.db")  # what it points at is even the same
            copy.symlink_to("same.db")
        else:
            backups.rename(server / "data" / "elsewhere")
            backups.symlink_to("elsewhere")

    _after(docker, "up", tamper)
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "failed" and "has changed since or is gone" in job.message
    assert "restore" not in [arg for call in composed(docker) for arg in call]
    assert schema(server / "data" / "officesentry.db") == 42 and "planted" not in _tables(server)


def test_other_copies_in_the_folder_are_never_put_back(server, docker, clock):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    _plant(server, "pre-upgrade-v41-to-v42-20261102-085959-from-2.2.0.db")
    _plant(server, "pre-upgrade-v41-to-v42-20991231-235959-from-2.2.0.db")
    _after(docker, "up", lambda: _plant(server, "pre-upgrade-v41-to-v42-20261102-090001-from-2.2.0.db"))
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and f"put back from {COPY}" in job.message
    assert schema(server / "data" / "officesentry.db") == 41 and "planted" not in _tables(server)


def test_without_an_upgrade_no_copy_is_put_back(server, docker, clock):
    """The release didn't change the database, so there's no copy; one that turns up later isn't the updater's."""
    docker.health[NEW_ID] = "unhealthy"

    def pretend():
        _plant(server, COPY)
        set_schema(server / "data" / "officesentry.db", 42)

    _after(docker, "up", pretend)
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.copy == up.NO_COPY and job.state == "failed" and "wasn't found" in job.message
    assert "planted" not in _tables(server)


@pytest.mark.parametrize(
    ("said", "why"),
    [
        (Result(1, "Couldn't back up the database: no room\n"), "couldn't be upgraded: Couldn't back up the database"),
        (Result(0, "done\n"), "didn't say how the database upgrade went"),
        (Result(0, '{"format": 1, "copy": "../officesentry.db"}\n'), "wasn't found (../officesentry.db)"),
        (Result(0, '{"format": 1, "copy": "pre-upgrade-v41-to-v42-1.db"}\n'), "wasn't found (pre-upgrade-v41"),
        (Result(0, json.dumps({"format": 1, "copy": COPY.replace(TOKEN, "f" * 16)})), "wasn't found (pre-upgrade-v41"),
    ],
)
def test_an_upgrade_that_didnt_work_never_starts_the_new_version(server, docker, clock, said, why):
    docker._upgrade_database = lambda: said
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and why in job.message
    assert [c[0] for c in composed(docker)] == ["stop", "run", "stop", "up"]
    assert docker.box["web"]["Image"] == OLD_ID and docker.box["web"]["State"]["Running"]


def test_cut_off_before_the_copys_name_was_kept(server, docker, clock):
    docker.migrates = True
    _plant(server, "pre-upgrade-v41-to-v42-20991231-235959-from-2.2.0.db")

    def crash():
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    assert schema(server / "data" / "officesentry.db") == 42
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and f"put back from {COPY}" in job.message
    assert schema(server / "data" / "officesentry.db") == 41 and "planted" not in _tables(server)


def test_thousands_of_planted_names_and_a_cut_off(server, docker, clock):
    """The updater's record stays small, and still finds its copy, whatever the portal left in the folder."""
    docker.migrates = True
    folder = server / "data" / "backups"
    folder.mkdir()
    for i in range(5000):
        (folder / f"pre-upgrade-v41-to-v42-20261102-{i:06d}-{'9' * 16}-from-2.2.0.db").touch()

    def crash():
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and f"put back from {COPY}" in job.message
    assert docker.box["web"]["State"]["Running"] and schema(server / "data" / "officesentry.db") == 41


@pytest.mark.parametrize(
    ("started", "goes_back"),
    [("2026-11-02T08:00:00.123456789Z", True), ("2026-11-02T09:00:01.5Z", False), ("soon", False)],
)
def test_cut_off_and_the_portal_started_by_hand_since(server, docker, clock, started, goes_back):
    """Someone ran ``docker compose up -d`` on finding the portal down, so the folder may hold anything by now."""
    docker.migrates = True

    def crash():
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    docker.box["web"]["State"]["StartedAt"] = started
    (server / "data" / "backups" / COPY).write_bytes(_plant(server, "mine.db").read_bytes())
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == ("rolled_back" if goes_back else "failed")
    assert ("the portal was started while the update was cut off" in job.message) is not goes_back
    assert up.Updater.started_since(u, u.install, None) == "the portal"  # no stop time kept: refused too
    assert bool([c for c in composed(docker) if "restore" in c]) is goes_back


def test_a_copy_under_the_token_that_cant_be_read(server, docker, clock):
    docker.migrates = True

    def crash():
        copy = server / "data" / "backups" / COPY
        copy.rename(copy.with_name("elsewhere.db"))
        copy.symlink_to("elsewhere.db")
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "failed" and f"{COPY}, the copy made before the upgrade, can't be read" in job.message


def test_two_copies_with_the_token_are_nobodys(server, docker, clock):
    docker.migrates = True

    def crash():
        _plant(server, COPY.replace("090000", "085959"))
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "failed" and "more than one copy" in job.message and "planted" not in _tables(server)


def test_a_new_version_that_hides_the_upgrade_still_goes_back(server, docker, clock):
    """The new portal writes the old version number into the database, so nothing seems to need putting back."""
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    db = server / "data" / "officesentry.db"

    def hide():
        with sqlite3.connect(db) as conn:
            conn.execute("CREATE TABLE planted (x)")
        conn.close()
        set_schema(db, 41)

    _after(docker, "up", hide)
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and f"put back from {COPY}" in job.message and "planted" not in _tables(server)


@pytest.mark.parametrize("side", ["-wal", "-shm", "-journal"])
def test_files_sqlite_reads_beside_the_copy_go_first(server, docker, clock, side):
    """Left by the new portal: the copy itself still has its hash. (``FakeDocker`` asserts they're gone.)"""
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    folder = server / "data" / "backups"
    _after(docker, "up", lambda: (folder / (COPY + side)).write_bytes(b"pages"))
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    assert updates.status(server / "data").job.state == "rolled_back"


def test_a_side_file_that_wont_go_means_nothing_is_put_back(server, docker, clock):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    _after(docker, "up", lambda: (server / "data" / "backups" / f"{COPY}-wal").mkdir())
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "failed" and "has changed since or is gone" in job.message
    assert "restore" not in [arg for call in composed(docker) for arg in call]


def test_the_copy_goes_back_once(server, docker, clock):
    """Cut off after the database went back and the old version started: what it collected since stays."""
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    db = server / "data" / "officesentry.db"
    u = make(server, docker, clock)
    ask(server)
    compose = u.compose

    def cut(install, args, timeout=0):
        result = compose(install, args, timeout)
        if args[0] == "up" and docker.box["web"]["Image"] == OLD_ID:
            raise Killed
        return result

    u.compose = cut
    with pytest.raises(Killed):
        u.tick()
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE collected (x)")
    conn.close()
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and f"put back from {COPY}" in job.message
    assert "collected" in _tables(server)
    assert len([c for c in composed(docker) if "restore" in c]) == 1


@pytest.mark.parametrize("upgraded", [True, False])
def test_cut_off_again_once_the_old_version_is_back(server, docker, clock, upgraded):
    """Cut off during the upgrade, then again while going back, after the old portal started: what it has done to
    the copies since doesn't count."""
    docker.migrates = upgraded
    db = server / "data" / "officesentry.db"

    def crash():
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()

    def pretend():
        _plant(server, "mine.db").replace(server / "data" / "backups" / COPY)
        set_schema(db, 42)
        raise Killed

    _after(docker, "up", pretend)
    with pytest.raises(Killed):
        make(server, docker, clock).resume()
    make(server, docker, clock).resume()
    # Put back once already, so left alone (the real old version won't start on it), or never this update's to undo.
    assert updates.status(server / "data").job.state == ("rolled_back" if upgraded else "failed")
    assert "planted" not in _tables(server)


def test_containers_an_updater_left_behind_are_removed_before_going_back(server, docker, clock):
    """Only the updater restarted: its compose helper, and the upgrade it had started, are still running."""
    leftovers = {
        "helper": {"officesentry.updater": "compose", "officesentry.updater.project": "officesentry"},
        "upgrade": {f"{LABEL}project": "officesentry", up.ONE_OFF_LABEL: "1"},
        "someone else's": {"officesentry.updater": "compose", "officesentry.updater.project": "another"},
    }

    def crash():
        for name, labels in leftovers.items():
            docker.box[name] = {
                "Id": name,
                "Created": 2,
                "Image": NEW_ID,
                "State": {"Running": True, "Status": "running"},
                "Config": {"Labels": labels},
            }
        raise Killed

    _after(docker, "upgrade-database", crash)
    u = make(server, docker, clock)
    ask(server)
    with pytest.raises(Killed):
        u.tick()
    docker.calls.clear()
    make(server, docker, clock).resume()
    assert updates.status(server / "data").job.state == "rolled_back"
    assert [c[:2] for c in docker.calls][:4] == [
        ("remove", "helper"),
        ("compose", "stop"),
        ("remove", "upgrade"),
        ("compose", "up"),
    ]
    assert "someone else's" in docker.box


def test_compose_failing_to_start_it_is_rolled_back(server, docker, clock):
    docker.fail.add("up-new")
    u = make(server, docker, clock)
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back"
    said = "Back on 2.2.0: 2.4.0 didn't start: dependency failed to start: container officesentry-web-1 is unhealthy."
    assert job.message == said
    assert steps(job)["switch"] == "failed"


@pytest.mark.parametrize(
    ("output", "line"),
    [
        ("\x1b[?25hError: it went wrong\x1b[0m\r\n", "Error: it went wrong"),
        ("\x1b]0;docker\x07Starting\rStarted\n\n", "Started"),
        ("\x1b[1A\x1b[2K\x1b[31mno space left on device\x1b[39m", "no space left on device"),
        ("bell\x07 and\x00 nulls", "bell and nulls"),
        ("", "no output"),
    ],
)
def test_what_a_helper_said_is_plain_text(output, line):
    assert up.last_line(output) == line


def test_when_going_back_fails_too_the_page_has_the_manual_steps(server, docker, clock):
    docker.migrates = True
    docker.health[NEW_ID] = "unhealthy"
    u = make(server, docker, clock)
    for copy in (server / "data" / "backups").glob("*"):
        copy.unlink()
    original = docker.run

    def no_copy(image, cmd, **kw):  # deleted once the new version started
        result = original(image, cmd, **kw)
        for copy in (server / "data" / "backups").glob("*") if "up" in cmd else ():
            copy.unlink()
        return result

    docker.run = no_copy
    ask(server)
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "failed" and steps(job)["rollback"] == "failed"
    assert (
        f"{COPY}, the copy made before the upgrade, has changed since or is gone" in job.message
        and "Rolling back an update" in job.message
    )


# -- Cut off part way ---------------------------------------------------------------------------------------


def _cut_off(server, docker, clock, at_step: str):
    """An update that stopped (the server restarted) once ``at_step`` had begun."""
    u = make(server, docker, clock)
    ask(server)

    class Stop(BaseException):
        pass

    begin = u.begin

    def stop_at(key, detail=""):
        begin(key, detail)
        if key == at_step:
            raise Stop

    u.begin = stop_at
    with pytest.raises(Stop):
        u.tick()
    return updates.status(server / "data").job


def test_cut_off_before_the_switch_is_just_over(server, docker, clock):
    _cut_off(server, docker, clock, "download")
    u = make(server, docker, clock)
    u.resume()
    job = updates.status(server / "data").job
    assert job.state == "failed" and "before anything was installed" in job.message


def test_cut_off_during_the_health_check_finishes_when_healthy(server, docker, clock, monkeypatch):
    _cut_off(server, docker, clock, "health")
    u = make(server, docker, clock)
    with pytest.raises(Killed):
        u.resume()
    job = updates.status(server / "data").job
    assert job.state == "done" and steps(job)["health"] == "done" and job.restarted_updater == "pending"


def test_cut_off_but_running_tidies_the_helper_left_behind(server, docker, clock):
    _cut_off(server, docker, clock, "health")
    docker.box["helper"] = {
        "Id": "helper",
        "Created": 2,
        "Image": "cli",
        "State": {"Running": False, "Status": "exited"},
        "Config": {"Labels": {"officesentry.updater": "compose", "officesentry.updater.project": "officesentry"}},
    }
    u = make(server, docker, clock)
    with pytest.raises(Killed):
        u.resume()
    assert ("remove", "helper") in docker.calls and "helper" not in docker.box
    assert updates.status(server / "data").job.state == "done"


def test_a_helper_that_wont_go_doesnt_undo_a_running_update(server, docker, clock):
    _cut_off(server, docker, clock, "health")
    docker.box["helper"] = {
        "Id": "helper",
        "Created": 2,
        "Image": "cli",
        "State": {"Running": False, "Status": "exited"},
        "Config": {"Labels": {"officesentry.updater": "compose", "officesentry.updater.project": "officesentry"}},
    }

    def busy(cid):
        raise DockerError(500, "busy")

    docker.remove = busy
    u = make(server, docker, clock)
    with pytest.raises(Killed):
        u.resume()
    assert updates.status(server / "data").job.state == "done"


def test_cut_off_during_the_health_check_goes_back_when_not(server, docker, clock):
    _cut_off(server, docker, clock, "health")
    docker.box["web"]["State"] = {"Running": False, "Status": "exited"}
    u = make(server, docker, clock)
    u.resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and "cut off part way" in job.message
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n")


NEVER_STARTED = {"Running": False, "Status": "created", "StartedAt": "0001-01-01T00:00:00Z"}


def _power_cut_as_it_started(server, docker, clock) -> int:
    """Cut off with the new portal running and its worker only created, with something done in the portal since.
    Returns how many calls Docker had by then."""
    docker.migrates = True
    _cut_off(server, docker, clock, "health")
    docker.box["worker"]["State"] = dict(NEVER_STARTED)
    with sqlite3.connect(docker.db) as conn:
        conn.execute("CREATE TABLE since (x)")
    conn.close()
    return len(docker.calls)


def _has_what_was_done_since(docker) -> bool:
    conn = sqlite3.connect(docker.db)
    try:
        return bool(conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'since'").fetchone())
    finally:
        conn.close()


def test_a_worker_a_power_cut_left_unstarted_is_started(server, docker, clock):
    before = _power_cut_as_it_started(server, docker, clock)
    docker.box["helper"] = {
        "Id": "helper",
        "Created": 2,
        "Image": "cli",
        "State": {"Running": False, "Status": "exited"},
        "Config": {"Labels": {"officesentry.updater": "compose", "officesentry.updater.project": "officesentry"}},
    }
    began = clock()
    with pytest.raises(Killed):
        make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "done" and steps(job)["health"] == "done" and "rollback" not in steps(job)
    assert docker.calls[before:] == [
        ("remove", "helper"),  # first, so two of them never start things at once
        ("compose", "up", "-d", "--no-build", "--pull", "never", "web", "worker"),
    ]
    assert docker.box["worker"]["State"]["Running"] and docker.box["worker"]["Image"] == NEW_ID
    assert _has_what_was_done_since(docker) and clock() - began < timedelta(minutes=1)


def test_a_worker_that_wont_start_after_a_power_cut_goes_back(server, docker, clock):
    _power_cut_as_it_started(server, docker, clock)
    docker.fail.add("up-new")
    began = clock()
    make(server, docker, clock).resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and "2.4.0 didn't start" in job.message and clock() - began < up.HEALTHY_WITHIN
    assert schema(docker.db) == 41 and docker.box["worker"]["Image"] == OLD_ID


def test_docker_failing_as_the_worker_is_started_goes_back(server, docker, clock, monkeypatch):
    _power_cut_as_it_started(server, docker, clock)
    u, compose = make(server, docker, clock), docker.run

    def once(*args, **kwargs):
        monkeypatch.setattr(docker, "run", compose)
        raise DockerError(500, "busy")

    monkeypatch.setattr(docker, "run", once)
    u.resume()
    job = updates.status(server / "data").job
    assert job.state == "rolled_back" and "went wrong starting 2.4.0" in job.message


@pytest.mark.parametrize("left", ["an old worker", "no worker", "the database step not over"])
def test_only_a_new_version_that_was_starting_is_started(server, docker, clock, left):
    before = _power_cut_as_it_started(server, docker, clock)
    if left == "an old worker":
        docker.box["worker"]["Image"] = OLD_ID
    elif left == "no worker":
        del docker.box["worker"]
    u = make(server, docker, clock)
    if left == "the database step not over":
        u.job.copy = ""
    u.start_the_rest(u.install)
    assert docker.calls[before:] == []


def test_its_record_is_its_own_not_the_portals(server, docker, clock):
    """The copy in the data folder is for the portal to show; a portal that changed it changes nothing."""
    _cut_off(server, docker, clock, "health")
    published = server / "data" / "updates" / updates.STATUS_FILE
    data = json.loads(published.read_text(encoding="utf-8"))
    data["job"]["previous_image"] = "sha256:" + "6" * 64
    data["job"]["id"] = "0" * 16
    published.write_text(json.dumps(data), encoding="utf-8")
    u = make(server, docker, clock)
    assert u.job.previous_image == OLD_ID and u.job.id != "0" * 16


def test_main_runs_without_configuration(monkeypatch, tmp_path):
    """``python -m officesentry updater`` makes no secrets.json and opens no configuration."""
    from officesentry import __main__

    ran = []
    monkeypatch.setattr(up, "main", lambda: ran.append(True))
    monkeypatch.setattr(__main__, "load_config", lambda: pytest.fail("the updater loaded the configuration"))
    __main__.main(["updater"])
    assert ran == [True]


# -- The shared folder is the portal's -----------------------------------------------------------------------
#
# The updater runs as root and the portal owns the data volume, so whatever the updater does in
# <data>/updates, the portal may have put a link, a pipe or a file there first, or swap one in at any moment.


def _fd_path(fd: int) -> str:
    return os.readlink(f"/proc/self/fd/{fd}")


def test_the_shared_folder_is_handed_to_the_portal_by_the_folder_made(tmp_path, monkeypatch):
    """prepare() makes <data>/updates and gives it the data folder's owner through the folder it opened, so a
    link swapped in after mkdir (to the compose folder's .env, or the Docker socket) is never handed over."""
    data, victim = tmp_path / "data", tmp_path / "project" / ".env"
    data.mkdir()
    victim.parent.mkdir()
    victim.write_text("OFFICESENTRY_VERSION=2.2.0\n", encoding="utf-8")
    folder = updates.folder(data)
    owned = []
    monkeypatch.setattr(os, "fchown", lambda fd, uid, gid: owned.append(_fd_path(fd)))
    monkeypatch.setattr(os, "chown", lambda *a, **k: pytest.fail("chown by name"))

    up.Updater(None, data, project_dir=victim.parent, state_dir=tmp_path / "state").prepare()
    assert owned == [str(folder)]

    shutil.rmtree(folder)
    owned.clear()
    real_mkdir = Path.mkdir

    def racing_mkdir(self, *args, **kwargs):
        real_mkdir(self, *args, **kwargs)
        if self == folder:  # what a compromised portal does the moment the folder appears
            os.rename(self, data / "moved-aside")
            os.symlink(victim, self)

    monkeypatch.setattr(Path, "mkdir", racing_mkdir)
    with pytest.raises(SystemExit, match="isn't a folder"):
        up.Updater(None, data, project_dir=victim.parent, state_dir=tmp_path / "state").prepare()
    assert owned == []


def test_a_link_in_the_shared_folders_place_is_never_written_through(server, docker, clock, caplog):
    """Swapped for a link after start-up, the folder isn't written into (here the compose folder would get
    root's files); the updater's own record still is, and the update or going back carries on."""
    u = make(server, docker, clock)
    folder = updates.folder(server / "data")
    shutil.rmtree(folder)
    os.symlink(server / "project", folder)
    u.save()
    assert sorted(p.name for p in (server / "project").iterdir()) == [".env", "Caddyfile", "docker-compose.yml"]
    assert json.loads((server / "state" / updates.STATUS_FILE).read_text(encoding="utf-8"))["seen_at"]
    assert "couldn't write its status for the portal" in caplog.text


def test_a_full_data_volume_doesnt_stop_it_going_back(server, docker, clock, monkeypatch):
    """The portal's copy of the status failing to write (a full data volume) once the new version is running
    must not leave it there: going back still happens, and the updater's own record says so."""
    docker.health[NEW_ID] = "unhealthy"
    u = make(server, docker, clock)
    ask(server)
    real = updates.write_json

    def full(path, value, mode=0o644, dir_fd=None):
        if dir_fd is not None and any(c[:2] == ("compose", "up") for c in docker.calls):
            raise OSError(28, "No space left on device")
        return real(path, value, mode, dir_fd)

    monkeypatch.setattr(updates, "write_json", full)
    u.tick()
    job = updates.Job.load(json.loads((server / "state" / updates.STATUS_FILE).read_text(encoding="utf-8"))["job"])
    assert job.state == "rolled_back"
    assert env(server).endswith("OFFICESENTRY_VERSION=2.2.0\n")
    assert docker.box["web"]["Image"] == OLD_ID


def test_a_failure_after_the_switch_never_says_nothing_changed(server, docker, clock, monkeypatch):
    """Going back itself failing unexpectedly is reported as part way, with the manual steps."""
    docker.health[NEW_ID] = "unhealthy"
    u = make(server, docker, clock)
    ask(server)
    monkeypatch.setattr(up.Updater, "rollback", lambda self, install, reason: (_ for _ in ()).throw(OSError("disk")))
    u.tick()
    job = updates.status(server / "data").job
    assert job.state == "failed" and "part way" in job.message and "Rolling back an update" in job.message
    assert "before anything was changed" not in job.message


@pytest.mark.parametrize("planted", ["fifo", "nested", "folder"])
def test_a_request_the_portal_made_odd_is_ignored(server, docker, clock, planted):
    """A named pipe (which would block the updater in open()), JSON nested deeper than Python parses, or a
    folder: none is a request, and the updater keeps checking in."""
    u = make(server, docker, clock)
    request = updates.folder(server / "data") / updates.REQUEST_FILE
    if planted == "fifo":
        os.mkfifo(request)
    elif planted == "nested":
        request.write_text('{"format": 1, "a": ' + "[" * 100_000 + "]" * 100_000 + "}", encoding="utf-8")
    else:
        request.mkdir()
    assert updates.read_request(server / "data") is None
    u.tick()
    assert u.job is None
