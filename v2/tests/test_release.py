"""Releases: the version people see, the lock files, pinned images and the release notes script."""

import importlib.util
import re
import subprocess
import tomllib
from contextlib import closing
from pathlib import Path

import pytest

from officesentry import __version__, backups, release_lines
from officesentry import db as db_module
from officesentry.db import connect, migrate, stored_app_version

from .conftest import login, make_user

V2 = Path(__file__).resolve().parent.parent


def _script(name):
    spec = importlib.util.spec_from_file_location(name, V2 / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _release_notes():
    return _script("release_notes")


def _pins(name):
    """``{package: version}`` from a pip-compile lock file."""
    text = (V2 / name).read_text(encoding="utf-8")
    return {m[1].lower(): m[2] for m in re.finditer(r"^([A-Za-z0-9_.-]+)==(\S+)", text, re.M)}


def test_health_and_the_menu_say_which_version_is_running(client, db):
    assert client.get("/health").json == {"ok": True, "version": __version__}
    # Strangers on the sign-in page don't see it.
    assert __version__ not in client.get("/login").get_data(as_text=True)
    make_user(db, "ann")
    login(client, "ann")
    page = client.get("/").get_data(as_text=True)
    assert f'Office Sentry <span class="app-version">{__version__}</span></p>' in page


def test_the_database_remembers_the_release_and_pre_upgrade_copies_name_it(cfg, monkeypatch):
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] <= 4])
    monkeypatch.setattr("officesentry.__version__", "2.0.0")
    conn = connect(cfg.db_path)
    migrate(conn)
    assert stored_app_version(conn) == "2.0.0"

    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    monkeypatch.setattr("officesentry.__version__", "2.1.0")
    migrate(conn)
    assert stored_app_version(conn) == "2.1.0"
    [saved] = (cfg.data_dir / "backups").glob("pre-upgrade-*.db")
    assert re.fullmatch(rf"pre-upgrade-v4-to-v{every[-1][0]}-\d{{8}}-\d{{6}}-from-2\.0\.0\.db", saved.name)
    # The copy is the database as 2.0.0 left it, so restoring it means going back to 2.0.0.
    with closing(connect(saved)) as copy:
        assert stored_app_version(copy) == "2.0.0"

    # Going back to 2.0.0's code without restoring: the refusal names the release that upgraded it,
    # and the copy to restore.
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] <= 4])
    with pytest.raises(db_module.DatabaseTooNew, match=r"upgraded by Office Sentry 2\.1\.0 .*" + re.escape(saved.name)):
        migrate(conn)
    conn.close()


def test_a_database_from_before_releases_gets_a_plain_pre_upgrade_name(cfg, monkeypatch):
    every = db_module.migration_files()
    monkeypatch.setattr(db_module, "migration_files", lambda: [m for m in every if m[0] <= 4])
    conn = connect(cfg.db_path)
    migrate(conn)
    conn.execute("DELETE FROM settings WHERE key = ?", (db_module.APP_VERSION_KEY,))
    monkeypatch.setattr(db_module, "migration_files", lambda: every)
    migrate(conn)
    [saved] = (cfg.data_dir / "backups").glob("pre-upgrade-*.db")
    assert re.fullmatch(rf"pre-upgrade-v4-to-v{every[-1][0]}-\d{{8}}-\d{{6}}\.db", saved.name)
    conn.close()


def test_rotation_keeps_the_newest_copies_whatever_their_database_version(tmp_path):
    names = [
        "pre-upgrade-v8-to-v9-20260101-000000.db",
        "pre-upgrade-v9-to-v10-20260201-000000.db",
        "pre-upgrade-v10-to-v11-20260301-000000.db",
        "pre-upgrade-v11-to-v12-20260401-000000-from-2.0.0.db",
    ]
    for name in names:
        (tmp_path / name).write_bytes(b"")
    deleted = backups.rotate(tmp_path, backups.PRE_UPGRADE_PREFIX, 2)
    assert sorted(p.name for p in deleted) == sorted(names[:2])
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(names[2:])


def test_the_lock_files_pin_every_dependency_with_hashes():
    image, dev = _pins("requirements.txt"), _pins("requirements-dev.txt")
    project = tomllib.loads((V2 / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    for requirement in project["dependencies"] + project["optional-dependencies"]["pdf"]:
        name = re.match(r"[A-Za-z0-9_.-]+", requirement)[0].lower()
        if "win32'" in requirement and "!=" not in requirement:
            # Windows only: not in the image, but CI's Windows job installs from the dev lock.
            assert name in dev, f"{name} is missing from requirements-dev.txt: add it to the dev extra"
            continue
        assert name in image, f"{name} is missing from requirements.txt: refresh the lock (CONTRIBUTING.md)"
    # CI tests the versions the image ships.
    assert {k: v for k, v in dev.items() if k in image} == image
    for name in ("requirements.txt", "requirements-dev.txt"):
        text = (V2 / name).read_text(encoding="utf-8")
        assert all(
            "--hash=sha256:" in block
            for block in re.split(r"\n(?=[A-Za-z])", text.split("\n\n", 1)[-1])
            if "==" in block
        ), f"every pin in {name} needs its hashes"


def test_images_are_pinned():
    dockerfile = (V2 / "Dockerfile").read_text(encoding="utf-8")
    assert re.search(r"^FROM public\.ecr\.aws/docker/library/python:3\.12-slim@sha256:[0-9a-f]{64}$", dockerfile, re.M)
    compose = (V2 / "docker-compose.yml").read_text(encoding="utf-8")
    assert "image: ghcr.io/jackd99/officesentry:${OFFICESENTRY_VERSION:-2}" in compose
    assert "build:" not in compose  # building is docker-compose.build.yml's job
    assert re.search(r"image: caddy:2@sha256:[0-9a-f]{64}$", compose, re.M)
    assert "build: ." in (V2 / "docker-compose.build.yml").read_text(encoding="utf-8")


@pytest.mark.parametrize(
    ("tag", "code", "release", "prerelease"),
    [
        ("v2.1.0", "2.1.0", "2.1.0", False),
        ("v2.1.0-rc.1", "2.1.0rc1", "2.1.0", True),
        ("v2.1.0-beta.2", "2.1.0b2", "2.1.0", True),
    ],
)
def test_release_notes_come_from_the_changelog(tag, code, release, prerelease):
    notes = _release_notes()
    changelog = (
        f"# Changelog\n\n## {release} (2026-11-02)\n\n### Added\n\n- Things.\n\n## 2.0.0 (2026-10-10)\n\n- Old.\n"
    )
    assert notes.notes(tag, changelog, code) == ("### Added\n\n- Things.\n", prerelease)


def test_release_notes_refuse_a_tag_that_doesnt_fit():
    notes = _release_notes()
    changelog = "## 2.1.0 (unreleased)\n\n- Things.\n"
    with pytest.raises(notes.ReleaseError, match="needs the code's version .* to be 2.1.0, but it is 2.0.0"):
        notes.notes("v2.1.0", changelog, "2.0.0")
    with pytest.raises(notes.ReleaseError, match="isn't a release tag"):
        notes.notes("v2.1", changelog, "2.1")
    with pytest.raises(notes.ReleaseError, match="still calls 2.1.0 unreleased"):
        notes.notes("v2.1.0", changelog, "2.1.0")
    # A release candidate may come before the date is known, and from the development version.
    assert notes.notes("v2.1.0-rc.1", changelog, "2.1.0rc1")[0] == "- Things.\n"
    assert notes.notes("v2.1.0-rc.1", changelog, "2.1.0.dev0") == ("- Things.\n", True)
    with pytest.raises(notes.ReleaseError, match="needs the code's version"):
        notes.notes("v2.1.0-rc.1", changelog, "2.0.0.dev0")
    with pytest.raises(notes.ReleaseError, match="needs the code's version"):
        notes.notes("v2.1.0", "## 2.1.0 (2026-11-02)\n\n- Things.\n", "2.1.0.dev0")
    with pytest.raises(notes.ReleaseError, match="no '## 2.2.0' section"):
        notes.notes("v2.2.0", changelog, "2.2.0")


def test_release_notes_read_keep_a_changelog_headings():
    # CHANGELOG.md's headings: "## [2.1.0] - 2026-11-02", "## [2.1.1] - Unreleased", links at the foot.
    notes = _release_notes()
    changelog = (
        "## [2.1.1] - Unreleased\n\n- Soon.\n\n## [2.1.0] - 2026-11-02\n\n### Fixed\n\n- Things.\n\n"
        "[2.1.1]: https://example.test/compare/v2.1.0...HEAD\n[2.1.0]: https://example.test/compare/v2.0.0...v2.1.0\n"
    )
    assert notes.notes("v2.1.0", changelog, "2.1.0") == (
        "### Fixed\n\n- Things.\n\n[2.1.1]: https://example.test/compare/v2.1.0...HEAD\n"
        "[2.1.0]: https://example.test/compare/v2.0.0...v2.1.0\n",
        False,
    )
    with pytest.raises(notes.ReleaseError, match="still calls 2.1.1 unreleased"):
        notes.notes("v2.1.1", changelog, "2.1.1")
    assert notes.notes("v2.1.1-rc.1", changelog, "2.1.1.dev0") == ("- Soon.\n", True)


def test_the_changelog_has_a_section_for_the_code_version():
    notes = _release_notes()
    version = notes.code_version()
    assert version == __version__
    release = re.match(r"\d+\.\d+\.\d+", version)[0]
    assert notes.section(notes.CHANGELOG.read_text(encoding="utf-8"), release, prerelease=True)


def _image(vid, when, *tags):
    return {
        "id": vid,
        "name": f"sha256:{vid}",
        "created_at": f"2026-{when}Z",
        "metadata": {"container": {"tags": list(tags)}},
    }


def test_the_images_people_stay_on_are_kept():
    """The long-term version's newest come out beside later versions, and 2.x's last is what 3.0 updates from."""
    prune = _script("prune_images")
    out = ["2.11.0", "2.12.0", "3.0.0", "3.0.1", "3.1.0", "3.0.2", "3.2.0", "3.0.3", "3.3.0", "3.4.0", "3.5.0"]
    images = [_image(n, f"{n:02}-10T10:00:00", v) for n, v in enumerate(out, start=1)]
    kept = prune.kept(list(reversed(images)), keep=3)
    assert {out[v["id"] - 1] for v in kept} == {"2.12.0", "3.0.1", "3.0.2", "3.0.3", "3.3.0", "3.4.0", "3.5.0"}
    assert [v["id"] for v in prune.to_delete(images, keep=3)] == [1]


# -- Which branch a release comes from (scripts/release_line.py) -------------------------------------------


@pytest.mark.parametrize(
    ("tag", "branches"),
    [
        ("v2.12.1", ["main"]),
        ("v3.0.0", ["main"]),
        ("v3.0.0-rc.1", ["main"]),
        ("v3.0.1", ["main", "maintenance-3.0"]),
        ("v3.0.1-rc.1", ["main", "maintenance-3.0"]),
        ("v3.1.1", ["main"]),
    ],
)
def test_only_a_fix_to_a_long_term_version_has_another_branch(tag, branches):
    assert _script("release_line").branches(tag) == branches


@pytest.mark.parametrize("tag", ["3.0.1", "v3.0", "v3.0.1-nightly", "v3.0.1;id", "main"])
def test_an_odd_tag_has_no_branch(tag):
    script = _script("release_line")
    with pytest.raises(script.NotAllowed, match="isn't a release tag"):
        script.branches(tag)


@pytest.mark.parametrize(
    ("tag", "taken"),
    [
        ("v3.2.0", {"latest", "major", "minor"}),
        ("v3.0.2", {"minor"}),  # 3 and latest stay on 3.1.0
        ("v2.12.1", {"major", "minor"}),  # 2 moves on, latest doesn't go back to 2.x
        ("v2.11.1", {"minor"}),
        ("v3.2.0-rc.1", set()),
    ],
)
def test_an_older_lines_fix_doesnt_take_the_names_people_pull(tag, taken):
    out = ["v2.11.0", "v2.12.0", "v3.0.0", "v3.0.1", "v3.1.0", "v3.3.0-rc.1", "other"]
    assert {k for k, v in _script("release_line").names(tag, out).items() if v} == taken


def _git(repo, *args):
    who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", *who, *args], cwd=repo, check=True, capture_output=True)  # noqa: S603, S607


def _commit(repo, path, text):
    file = repo / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-m", path)


def test_a_maintenance_release_is_only_a_fix(tmp_path, monkeypatch):
    script = _script("release_line")
    monkeypatch.setattr(script, "V2", tmp_path / "v2")
    _git(tmp_path, "init", "-b", "main")
    _commit(tmp_path, f"{script.MIGRATIONS}/0090_a.sql", "SELECT 1;")
    _git(tmp_path, "branch", "older")
    _commit(tmp_path, "v2/app.py", "one")
    _git(tmp_path, "tag", "v3.0.0")
    _git(tmp_path, "checkout", "-b", "maintenance-3.0")
    _commit(tmp_path, "v2/app.py", "one, fixed")
    assert "changes no migration" in script.check("v3.0.1")
    with pytest.raises(script.NotAllowed, match=r"3\.1\.0 isn't a fix"):
        script.check("v3.1.0")
    _commit(tmp_path, f"{script.MIGRATIONS}/0091_b.sql", "SELECT 2;")
    with pytest.raises(script.NotAllowed, match=r"can't change database migrations.*0091_b\.sql"):
        script.check("v3.0.1")
    _git(tmp_path, "checkout", "older")
    with pytest.raises(script.NotAllowed, match=r"doesn't build on v3\.0\.0"):
        script.check("v3.0.1")


def test_the_workflows_know_the_maintenance_branches():
    """The branch name is written in v2.yml, whose run on it a release needs, and worked out everywhere else."""
    ci = (V2.parent / ".github" / "workflows" / "v2.yml").read_text(encoding="utf-8")
    assert "branches: [main, 'maintenance-*']" in ci
    assert release_lines.maintenance_branch(release_lines.Version(3, 0, 1)).startswith("maintenance-")


def test_old_images_are_pruned_with_their_parts():
    prune, version = _script("prune_images"), _image
    versions = [
        version(1, "10-01T10:00:00", "2.0.0-rc.1"),
        version(2, "10-01T09:58:00"),  # its platform image
        version(3, "10-01T10:05:00", "sha256-1"),  # its signed attestation
        version(4, "10-15T10:00:00", "2.0.0", "2.0", "2", "latest"),
        version(5, "10-15T09:59:00"),
        version(6, "10-20T10:00:00"),  # a push whose scan failed: never tagged
        version(7, "11-02T10:00:00", "2.1.0"),
        version(8, "11-02T09:59:00"),
        version(9, "12-01T10:00:00", "2.2.0"),
        version(10, "12-01T09:59:00"),
    ]
    assert prune.to_delete(versions, keep=4) == []
    assert [v["id"] for v in prune.to_delete(versions, keep=3)] == [1, 2, 3]
    assert [v["id"] for v in prune.to_delete(versions, keep=1)] == [1, 2, 3, 4, 5, 6, 7, 8]


def test_every_file_a_release_attaches_is_signed_first():
    """``gh attestation verify install.sh`` (SECURITY.md) only passes for a file the signing step was given."""
    workflow = (V2.parent / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    job = workflow[workflow.index("\n  release:\n") :]
    sign, create = job.index("- name: Sign the install files"), job.index("- name: Create the release\n")
    assert sign < create and "id-token: write" in job[:sign] and "attestations: write" in job[:sign]
    assert "subject-path: ${{ runner.temp }}/files/*\n" in job[sign:create]
    command = job[job.index("gh release create", create) : job.index("- name: Remove old", create)]
    attached = re.findall(r'"([^"]*\.(?:yml|example|sh)|[^"]*Caddyfile)"', command)
    assert len(attached) == 5 and all(path.startswith("$RUNNER_TEMP/files/") for path in attached)
