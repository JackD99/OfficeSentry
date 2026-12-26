"""Which of CI's tests a push to main can skip, because its pull request passed them on exactly these files.

    python3 .github/scripts/tested_already.py BEFORE SHA

CI's "What changed" job (.github/workflows/v2.yml) runs this for a push to main: BEFORE is what main had,
SHA is what it has now. It writes `pythons` (a JSON list of the Pythons already tested), `windows` (true or
false) and `run` (the run that tested them) to $GITHUB_OUTPUT, and says why on the job's summary.

A pull request's run tests its branch merged with main. When the branch already holds everything main has,
that merge is the branch's own files, and merging it leaves main with those same files, so testing them again
tells nobody anything. This checks each part of that with GitHub's own records, never with something a run
says about itself:

  1. the push is the merge of one pull request, from a branch of this repository (never a fork) into main,
     which was never pointed at another branch;
  2. main's files after it are the files of the pull request's last commit, to the byte (the same git tree,
     which covers the workflow and this script too);
  3. that commit already held everything on main. Main only moves forward, so it also held whatever main had
     when the run started, and the run tested those files whichever moment it was. It may lack main's newest
     commit when that one changed no file, as the merge of the release this one was built on doesn't;
  4. the newest CI run for the pull request on that commit passed, no more than a week ago (a runner's own software
     moves on), and every part of a Python's tests, or of Windows', is a job in it that succeeded.

Anything else, an answer that can't be read included, means nothing is reused and main tests everything.
Lint, the Docker build and the dependency audit always run again: they take a minute, and the audit depends
on what is known today. Standard library only.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from urllib.parse import quote

WORKFLOW = ".github/workflows/v2.yml"
NEWEST = timedelta(days=7)
# The names v2.yml gives its jobs (tests/test_ci_reuse.py compares them with the workflow).
PYTHON_JOB = re.compile(r"test \(Python (3\.\d+), part (\d+) of (\d+)\)")
WINDOWS_JOB = re.compile(r"test \(Windows, no Pango, part (\d+) of (\d+)\)")
MUST_PASS = ("Coverage and every test ran", "CI passed")

Get = Callable[[str], object]


class Unclear(Exception):
    """Why nothing can be reused."""


def need(ok: bool, why: str) -> None:
    if not ok:
        raise Unclear(why)


def _whole(parts: list[tuple[int, int, str]]) -> bool:
    """Whether (part, of, conclusion) rows are parts 1 to N of one N, each there once and passed."""
    totals = {of for _, of, _ in parts}
    return (
        len(totals) == 1
        and sorted(part for part, _, _ in parts) == list(range(1, totals.pop() + 1))
        and all(conclusion == "success" for _, _, conclusion in parts)
    )


def passed(jobs: list[dict]) -> tuple[list[str], bool]:
    """The Pythons whose every part passed among a run's jobs, and whether Windows' did."""
    ended = defaultdict(list)
    for job in jobs:
        ended[job["name"]].append(job["conclusion"])
    for name in MUST_PASS:
        need(ended[name] == ["success"], f'its "{name}" job didn\'t pass')
    pythons, windows = defaultdict(list), []
    for job in jobs:
        if m := PYTHON_JOB.fullmatch(job["name"]):
            pythons[m[1]].append((int(m[2]), int(m[3]), job["conclusion"]))
        elif m := WINDOWS_JOB.fullmatch(job["name"]):
            windows.append((int(m[1]), int(m[2]), job["conclusion"]))
    return sorted(p for p, parts in pythons.items() if _whole(parts)), _whole(windows)


def reusable(get: Get, repo: str, before: str, sha: str, now: datetime) -> tuple[list[str], bool, str]:
    """(Pythons already tested, whether Windows was, the run's address). Raises Unclear when there's nothing."""
    # 1. One pull request of this repository's own, merged into main as this commit.
    merged = [pr for pr in get(f"repos/{repo}/commits/{sha}/pulls") if pr["merge_commit_sha"] == sha]
    need(len(merged) == 1, "this push isn't the merge of one pull request")
    pr = merged[0]
    head, branch = pr["head"]["sha"], pr["head"]["ref"]
    need(bool(pr["merged_at"]) and pr["base"]["ref"] == "main", "its pull request wasn't merged into main")
    need((pr["head"]["repo"] or {}).get("full_name") == repo, "its pull request came from a fork")
    owner = repo.split("/")[0]
    others = get(f"repos/{repo}/pulls?state=all&per_page=100&head={owner}:{quote(branch, safe='/')}")
    need(len(others) < 100, "its branch has had too many pull requests to read")
    same = [p["number"] for p in others if p["head"]["sha"] == head]
    need(same == [pr["number"]], "its last commit belongs to more than one pull request")
    events = get(f"repos/{repo}/issues/{pr['number']}/events?per_page=100")
    need(len(events) < 100, "its pull request has too many events to read")
    # base_ref_changed is a person choosing another base; GitHub does it itself when a base branch is deleted.
    moved = any(e["event"].startswith(("base_ref_", "automatic_base_change")) for e in events)
    need(not moved, "its pull request was once for another branch")

    # 2. The same files, to the byte.
    commit = get(f"repos/{repo}/git/commits/{sha}")
    tested = get(f"repos/{repo}/git/commits/{head}")
    need(
        bool(commit["tree"]["sha"]) and commit["tree"]["sha"] == tested["tree"]["sha"],
        "main had moved on, so its files differ from the ones the pull request tested",
    )

    # 3. The branch held everything main had.
    need([p["sha"] for p in commit["parents"]][:1] == [before], "the push added more than one commit to main")
    compared = get(f"repos/{repo}/compare/{before}...{head}?per_page=1")
    held = compared["behind_by"] == 0 and compared["status"] == "ahead"
    if compared["behind_by"] == 1 and compared["base_commit"]["sha"] == before:
        # The one commit it lacks is main's newest. With the same files as the commit the branch left main at, it
        # brings the branch nothing, so the run tested the branch's own files with it or without it.
        left_at = compared["merge_base_commit"]["commit"]["tree"]["sha"]
        held = bool(left_at) and compared["base_commit"]["commit"]["tree"]["sha"] == left_at
    need(held, "the branch didn't hold everything on main")

    # 4. The newest run of this workflow for that commit passed, and recently. An older one that passed doesn't
    #    make up for it.
    found = get(f"repos/{repo}/actions/workflows/v2.yml/runs?head_sha={head}&event=pull_request&per_page=100")
    run = max(found["workflow_runs"], key=lambda r: r["created_at"], default=None)
    need(
        run is not None
        and run["head_sha"] == head
        and run["head_branch"] == branch
        and run["event"] == "pull_request"
        and run["path"] == WORKFLOW
        and run["head_repository"]["full_name"] == repo
        and (run["status"], run["conclusion"]) == ("completed", "success")
        and now - datetime.fromisoformat(run["created_at"]) <= NEWEST,
        "the newest CI run on its last commit didn't pass, or isn't recent",
    )
    listed = get(f"repos/{repo}/actions/runs/{run['id']}/jobs?per_page=100")
    need(len(listed["jobs"]) == listed["total_count"], "its CI run has too many jobs to read")
    pythons, windows = passed(listed["jobs"])
    need(bool(pythons) or windows, "its CI run skipped the tests")
    return pythons, windows, run["html_url"]


def _gh(path: str) -> object:
    out = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=60)  # noqa: S603, S607
    need(out.returncode == 0, f"GitHub didn't answer {path.split('?')[0]}: {out.stderr.strip()[:200]}")
    return json.loads(out.stdout)


def main(argv: list[str]) -> int:
    before, sha = argv
    try:
        pythons, windows, url = reusable(_gh, os.environ["GITHUB_REPOSITORY"], before, sha, datetime.now(UTC))
        tests = [f"Python {p}" for p in pythons] + ["Windows"] * windows
        says = f"Already passed on exactly these files, so not run again: {', '.join(tests)} ([the run]({url}))."
    except Unclear as e:
        pythons, windows, url, says = [], False, "", f"Everything is tested here: {e}."
    except Exception as e:  # an answer in a shape this doesn't know is no reason to skip a test, or to fail
        pythons, windows, url, says = [], False, "", f"Everything is tested here: {type(e).__name__}: {e}."
    print(says)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as f:
        f.write(f"pythons={json.dumps(pythons)}\nwindows={str(windows).lower()}\nrun={url}\n")
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as f:
        f.write(says + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
