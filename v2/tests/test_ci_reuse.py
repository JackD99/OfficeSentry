"""What a push to main may reuse from its pull request's CI run (.github/scripts/tested_already.py), and that
the workflow and the script agree on the names of the jobs."""

import copy
import importlib.util
import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path

import pytest
import yaml

GITHUB = Path(__file__).resolve().parents[2] / ".github"
_spec = importlib.util.spec_from_file_location("tested_already", GITHUB / "scripts" / "tested_already.py")
tested_already = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tested_already)

REPO = "JackD99/OfficeSentry"
BEFORE, HEAD, MERGE = "b" * 40, "c" * 40, "d" * 40
NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)
EVERY = ["3.11", "3.12", "3.13", "3.14"]


def _workflow(name):
    return yaml.safe_load((GITHUB / "workflows" / name).read_text(encoding="utf-8"))


def _jobs(pythons=EVERY, windows=True):
    names = ["What changed", "lint", "docker", "audit", *tested_already.MUST_PASS]
    names += [f"test (Python {p}, part {k} of 3)" for p in pythons for k in (1, 2, 3)]
    names += [f"test (Windows, no Pango, part {k} of 3)" for k in (1, 2, 3)] * windows
    return [{"name": name, "conclusion": "success"} for name in names]


class GitHub:
    """GitHub's answers about a release's pull request, up to date with main and merged; a test spoils one."""

    def __init__(self):
        self.pr = {
            "number": 299,
            "merge_commit_sha": MERGE,
            "merged_at": "2026-12-24T11:00:00Z",
            "base": {"ref": "main"},
            "head": {"sha": HEAD, "ref": "release", "repo": {"full_name": REPO}},
        }
        self.branch_prs = [self.pr]
        self.events = [{"event": "labeled"}, {"event": "merged"}]
        self.commits = {
            MERGE: {"tree": {"sha": "files"}, "parents": [{"sha": BEFORE}, {"sha": HEAD}]},
            HEAD: {"tree": {"sha": "files"}, "parents": [{"sha": "e" * 40}]},
        }
        self.compare = {"status": "ahead", "behind_by": 0}
        self.run = {
            "id": 1,
            "head_sha": HEAD,
            "head_branch": "release",
            "event": "pull_request",
            "path": ".github/workflows/v2.yml",
            "head_repository": {"full_name": REPO},
            "status": "completed",
            "conclusion": "success",
            "created_at": "2026-12-24T10:00:00Z",
            "html_url": "https://github.com/run/1",
        }
        self.jobs = _jobs()
        self.total = None
        self.other_runs = []

    def __call__(self, path):
        path, _, query = path.removeprefix(f"repos/{REPO}/").partition("?")
        if path == f"commits/{MERGE}/pulls":
            return [self.pr] if self.pr else []
        if path == "pulls":
            assert "head=JackD99:release" in query and "state=all" in query
            return self.branch_prs
        if path == "issues/299/events":
            return self.events
        if path.startswith("git/commits/"):
            return self.commits[path.removeprefix("git/commits/")]
        if path == f"compare/{BEFORE}...{HEAD}":
            return self.compare
        if path == "actions/workflows/v2.yml/runs":
            assert f"head_sha={HEAD}" in query and "event=pull_request" in query
            return {"workflow_runs": [*self.other_runs, self.run]}
        if path == "actions/runs/1/jobs":
            return {"total_count": len(self.jobs) if self.total is None else self.total, "jobs": self.jobs}
        raise AssertionError(path)


def _reusable(github):
    return tested_already.reusable(github, REPO, BEFORE, MERGE, NOW)


def test_a_release_merged_as_it_was_tested_isnt_tested_again():
    assert _reusable(GitHub()) == (EVERY, True, "https://github.com/run/1")


def test_a_squash_merge_counts_the_same():
    github = GitHub()
    github.commits[MERGE]["parents"] = [{"sha": BEFORE}]
    assert _reusable(github)[0] == EVERY


def test_an_ordinary_pull_request_leaves_the_pythons_it_didnt_run():
    github = GitHub()
    github.jobs = _jobs(["3.12", "3.14"])
    assert _reusable(github)[:2] == (["3.12", "3.14"], True)


def _lacks_mains_newest(github, newest="as it left it", left_at="as it left it", base=BEFORE, behind=1):
    """The branch was built on the last release's own branch, so it lacks the commit that merged that one."""
    github.compare = {
        "status": "diverged",
        "behind_by": behind,
        "base_commit": {"sha": base, "commit": {"tree": {"sha": newest}}},
        "merge_base_commit": {"sha": "a" * 40, "commit": {"tree": {"sha": left_at}}},
    }


def test_a_release_built_on_the_last_ones_branch_isnt_tested_again():
    github = GitHub()
    _lacks_mains_newest(github)
    assert _reusable(github)[:2] == (EVERY, True)


@pytest.mark.parametrize(
    "lacks",
    [{"newest": "something new"}, {"behind": 2}, {"base": "f" * 40}, {"newest": "", "left_at": ""}],
)
def test_a_branch_that_lacks_a_change_on_main_is_tested_in_full(lacks):
    github = GitHub()
    _lacks_mains_newest(github, **lacks)
    with pytest.raises(tested_already.Unclear, match="didn't hold everything on main"):
        _reusable(github)


@pytest.mark.parametrize("conclusion", ["failure", "cancelled", "skipped", None])
def test_a_part_that_didnt_pass_leaves_its_python_to_main(conclusion):
    github = GitHub()
    next(j for j in github.jobs if j["name"] == "test (Python 3.13, part 2 of 3)")["conclusion"] = conclusion
    next(j for j in github.jobs if j["name"] == "test (Windows, no Pango, part 1 of 3)")["conclusion"] = conclusion
    assert _reusable(github)[:2] == (["3.11", "3.12", "3.14"], False)


def test_a_part_that_is_missing_or_there_twice_leaves_its_python_to_main():
    github = GitHub()
    github.jobs = [j for j in github.jobs if j["name"] != "test (Python 3.11, part 3 of 3)"]
    github.jobs.append({"name": "test (Python 3.12, part 1 of 3)", "conclusion": "success"})
    github.jobs.append({"name": "test (Python 3.13, part 1 of 2)", "conclusion": "success"})
    assert _reusable(github)[:2] == (["3.14"], True)


def test_only_the_newest_run_on_the_commit_counts():
    github = GitHub()
    github.other_runs = [github.run | {"id": 2, "conclusion": "failure", "created_at": "2026-12-24T09:00:00Z"}]
    assert _reusable(github)[0] == EVERY  # it failed first, then passed
    github.other_runs[0]["created_at"] = "2026-12-24T10:30:00Z"
    with pytest.raises(tested_already.Unclear, match="the newest CI run"):
        _reusable(github)


def _set(*path_and_value):
    *path, last, value = path_and_value

    def spoil(github):
        at = getattr(github, path[0]) if path else github
        for key in path[1:]:
            at = at[key]
        if path:
            at[last] = value
        else:
            setattr(github, last, value)

    return spoil


def _second_pull_request(github):
    other = copy.deepcopy(github.pr) | {"number": 300, "base": {"ref": "another"}}
    github.branch_prs = [other, github.pr]


def _no_coverage(github):
    next(j for j in github.jobs if j["name"] == "Coverage and every test ran")["conclusion"] = "skipped"


@pytest.mark.parametrize(
    "spoil, why",
    [
        (_set("pr", None), "isn't the merge of one pull request"),
        (_set("pr", "merge_commit_sha", "f" * 40), "isn't the merge of one pull request"),
        (_set("pr", "merged_at", None), "wasn't merged into main"),
        (_set("pr", "base", "ref", "another"), "wasn't merged into main"),
        (_set("pr", "head", "repo", {"full_name": "someone/OfficeSentry"}), "came from a fork"),
        (_set("pr", "head", "repo", None), "came from a fork"),
        (_second_pull_request, "more than one pull request"),
        (_set("events", [{"event": "base_ref_changed"}]), "once for another branch"),
        (_set("events", [{"event": "base_ref_force_pushed"}]), "once for another branch"),
        (_set("events", [{"event": "automatic_base_change_succeeded"}]), "once for another branch"),
        (_set("events", [{"event": "labeled"}] * 100), "too many events"),
        (_set("commits", HEAD, "tree", "sha", "other files"), "main had moved on"),
        (_set("commits", MERGE, "parents", [{"sha": "f" * 40}]), "more than one commit"),
        (_set("compare", {"status": "diverged", "behind_by": 3}), "didn't hold everything on main"),
        (_set("run", "conclusion", "failure"), "the newest CI run on its last commit"),
        (_set("run", "conclusion", "action_required"), "the newest CI run on its last commit"),
        (_set("run", "status", "in_progress"), "the newest CI run on its last commit"),
        (_set("run", "head_repository", {"full_name": "someone/OfficeSentry"}), "the newest CI run on its last commit"),
        (_set("run", "event", "workflow_dispatch"), "the newest CI run on its last commit"),
        (_set("run", "path", ".github/workflows/other.yml"), "the newest CI run on its last commit"),
        (_set("run", "head_branch", "another"), "the newest CI run on its last commit"),
        (_set("run", "head_sha", "f" * 40), "the newest CI run on its last commit"),
        (_set("run", "created_at", "2026-12-10T10:00:00Z"), "the newest CI run on its last commit"),
        (_set("total", 101), "too many jobs"),
        (_set("jobs", []), "didn't pass"),
        (_no_coverage, "didn't pass"),
        (_set("jobs", _jobs([], windows=False)), "skipped the tests"),
    ],
)
def test_anything_unclear_is_tested_in_full(spoil, why):
    github = GitHub()
    spoil(github)
    with pytest.raises(tested_already.Unclear, match=why):
        _reusable(github)


@pytest.mark.parametrize("failure", [KeyError("tree"), OSError("no network"), tested_already.Unclear("no")])
def test_the_job_never_fails_and_reuses_nothing_when_github_cant_be_read(tmp_path, monkeypatch, failure):
    def broken(path):
        raise failure

    monkeypatch.setattr(tested_already, "_gh", broken)
    monkeypatch.setenv("GITHUB_REPOSITORY", REPO)
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(tmp_path / "summary"))
    assert tested_already.main([BEFORE, MERGE]) == 0
    assert (tmp_path / "output").read_text(encoding="utf-8") == "pythons=[]\nwindows=false\nrun=\n"
    assert "Everything is tested here" in (tmp_path / "summary").read_text(encoding="utf-8")


def test_the_script_knows_the_workflows_jobs():
    jobs = _workflow("v2.yml")["jobs"]
    name = jobs["test"]["name"].replace("${{ matrix.python }}", "3.12").replace("${{ matrix.part }}", "1")
    parts = jobs["test"]["strategy"]["matrix"]["part"]
    assert tested_already.PYTHON_JOB.fullmatch(name).groups() == ("3.12", "1", str(len(parts)))
    assert jobs["test"]["env"]["PARTS"] == len(parts) and parts == list(range(1, len(parts) + 1))
    name = jobs["windows"]["name"].replace("${{ matrix.part }}", "1")
    parts = jobs["windows"]["strategy"]["matrix"]["part"]
    assert tested_already.WINDOWS_JOB.fullmatch(name).groups() == ("1", str(len(parts)))
    assert tuple(jobs[key]["name"] for key in ("coverage", "ci")) == tested_already.MUST_PASS
    assert not any("continue-on-error" in job for job in jobs.values())


def _step(job, id_or_last):
    steps = _workflow("v2.yml")["jobs"][job]["steps"]
    return steps[-1]["run"] if id_or_last is None else next(s["run"] for s in steps if s.get("id") == id_or_last)


def _bash(script, tmp_path, **env):
    if not (shutil.which("jq") and shutil.which("bash")):
        pytest.skip("needs bash and jq")
    env = {"PATH": "/usr/local/bin:/usr/bin:/bin", "GITHUB_OUTPUT": str(tmp_path / "output"), **env}
    return subprocess.run(  # noqa: S603
        ["bash", "-e", "-c", script],  # noqa: S607
        env=env,
        capture_output=True,
        text=True,
    )


@pytest.fixture
def push(tmp_path):
    """What the "What changed" job decides for a push to main: ``push(change, answer)`` commits what ``change``
    does to a small repository, and ``answer`` is what GitHub says when asked how many runs passed before it."""
    repo, tools = tmp_path / "repo", tmp_path / "bin"
    for folder in (repo / "v2" / "officesentry", repo / "docs", tools):
        folder.mkdir(parents=True)

    def git(*args):
        who = ["-c", "user.name=a", "-c", "user.email=a@example.com"]
        return subprocess.run(  # noqa: S603
            ["git", *who, *args],  # noqa: S607
            cwd=repo,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    def decide(change, answer="1"):
        (tools / "gh").write_text(f"#!/bin/sh\necho '{answer}'\n", encoding="utf-8")
        (tools / "gh").chmod(0o755)
        git("init", "-q", "-b", "main")
        git("remote", "add", "origin", str(repo))
        git("config", "uploadpack.allowAnySHA1InWant", "true")
        (repo / "v2" / "officesentry" / "gate.py").write_text("\n".join(map(str, range(50))), encoding="utf-8")
        (repo / "docs" / "a.md").write_text("one", encoding="utf-8")
        git("add", ".")
        git("commit", "-qm", "1")
        change(repo)
        git("add", "-A")
        git("commit", "-qm", "2")
        result = _bash(
            f"cd '{repo}'\n" + _step("changes", "files"),
            tmp_path,
            PATH=f"{tools}:/usr/local/bin:/usr/bin:/bin",
            GITHUB_EVENT_NAME="push",
            GITHUB_REPOSITORY=REPO,
            GITHUB_SHA=git("rev-parse", "HEAD"),
            BEFORE=git("rev-parse", "HEAD~1"),
            PRIVATE="false",
            GITHUB_STEP_SUMMARY=str(tmp_path / "summary"),
        )
        assert result.returncode == 0, result.stderr
        return dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())[
            "code"
        ]

    return decide


def test_moving_code_into_docs_isnt_a_docs_only_push(push):
    assert push(lambda repo: (repo / "v2/officesentry/gate.py").rename(repo / "docs/gate.py")) == "true"


@pytest.mark.parametrize("answer, code", [("1", "false"), ("0", "true"), ("null", "true"), ("", "true")])
def test_a_docs_only_push_skips_the_tests_only_after_a_run_that_passed(push, answer, code):
    assert push(lambda repo: (repo / "docs" / "a.md").write_text("two", encoding="utf-8"), answer) == code


@pytest.mark.parametrize(
    "event, everywhere, done, windows_done, private, expected",
    [
        ("push", "true", EVERY, "true", "false", ([], "false")),
        ("push", "true", ["3.12", "3.14"], "true", "false", (["3.11", "3.13"], "false")),
        ("push", "true", [], "false", "false", (EVERY, "true")),
        ("pull_request", "false", [], "false", "false", (["3.12", "3.14"], "true")),
        ("pull_request", "true", [], "false", "false", (EVERY, "true")),
        ("pull_request", "false", [], "false", "true", (["3.12", "3.14"], "false")),
        ("schedule", "true", [], "false", "true", (EVERY, "true")),
    ],
)
def test_the_plan_is_everything_that_wasnt_already_passed(
    tmp_path, event, everywhere, done, windows_done, private, expected
):
    result = _bash(
        _step("changes", "plan"),
        tmp_path,
        GITHUB_EVENT_NAME=event,
        EVERYWHERE=everywhere,
        DONE=json.dumps(done),
        WINDOWS_DONE=windows_done,
        PRIVATE=private,
    )
    assert result.returncode == 0, result.stderr
    out = dict(line.split("=", 1) for line in (tmp_path / "output").read_text(encoding="utf-8").splitlines())
    assert (json.loads(out["pythons"]), out["windows"]) == expected


@pytest.mark.parametrize(
    "code, pythons, windows, skipped, passes",
    [
        ("true", EVERY, "true", [], True),
        ("true", [], "false", ["test", "coverage", "windows", "dco"], True),
        ("true", ["3.11", "3.13"], "false", ["windows", "dco"], True),
        ("false", EVERY, "true", ["lint", "test", "coverage", "windows", "docker", "audit"], True),
        ("true", EVERY, "true", ["test"], False),
        ("true", EVERY, "true", ["windows"], False),
        ("true", [], "false", ["test", "coverage", "windows", "docker"], False),
        ("", EVERY, "true", ["test"], False),
        ("true", EVERY, "", ["windows"], False),
    ],
)
def test_ci_passed_refuses_a_job_that_was_skipped_for_no_reason(tmp_path, code, pythons, windows, skipped, passes):
    needs = _workflow("v2.yml")["jobs"]["ci"]["needs"]
    results = {name: {"result": "skipped" if name in skipped else "success", "outputs": {}} for name in needs}
    results["changes"]["outputs"] = {
        "code": code,
        "pythons": json.dumps(pythons, separators=(",", ":")),
        "windows": windows,
    }
    result = _bash(_step("ci", None), tmp_path, FAILED="false", RESULTS=json.dumps(results))
    assert (result.returncode == 0) is passes, result.stderr
    assert _bash(_step("ci", None), tmp_path, FAILED="true", RESULTS=json.dumps(results)).returncode != 0
