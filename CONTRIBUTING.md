# Contributing to Office Sentry

All code lives in `v2/`. Its [README](v2/README.md) lists the guides to what
the product does and [CLAUDE.md](v2/CLAUDE.md) covers the conventions (adding
collectors, checks, reports and migrations). New here? Start with the
[developer guide](DEVELOPING.md): running it locally, how it fits together,
tests and simulated Microsoft responses. What's planned is in
[ROADMAP.md](ROADMAP.md).

## Development setup

Requires Python 3.11 or newer.

```bash
cd v2
python -m venv .venv && . .venv/bin/activate
pip install -e '.[dev]'
OFFICESENTRY_INSECURE_COOKIES=1 python -m officesentry web   # http://127.0.0.1:8000
python -m officesentry worker                                 # second terminal
```

On a new data folder the portal prints a one-time link for creating the
first admin (`python -m officesentry setup-link` prints it again). To work
with fictional clients instead of an empty portal, load the demo data as the
[developer guide](DEVELOPING.md#run-it-locally) shows.

Use a virtual environment as above: on Debian or Ubuntu, installing into the
system Python fails on the apt-installed `blinker` (if you must, add
`--ignore-installed blinker`).

PDF export needs the Pango libraries (WeasyPrint); on Debian or Ubuntu,
`apt install libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0`. On
Windows everything else works natively (`.venv\Scripts\activate`), and PDF
buttons open a print-ready page instead; use Docker if you're working on PDF
layout. Tests that need real PDF rendering skip themselves without Pango.

### Running it in Docker

`docker-compose.yml` runs the published release image. To run your working
copy instead, add the build file:

```bash
cd v2
cp .env.example .env    # set COMPOSE_PROFILES= and OFFICESENTRY_BASE_URL=http://localhost:8000
docker compose -f docker-compose.yml -f docker-compose.build.yml up -d --build
```

or put `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` in `.env`.
The local image is called `officesentry:local`, so it is never mistaken for
a release.

The Python package comes out the same, byte for byte, each time it's built from
the same commit with the same tools (`pip install build`, then from `v2/`):

```bash
SOURCE_DATE_EPOCH=$(git log -1 --format=%ct) python -m build --wheel
```

The Docker image doesn't: its layers hold the time they were made.

### Dependencies

`pyproject.toml` lists what Office Sentry needs. What it actually installs
is pinned, with hashes, in two lock files made from it with
[pip-tools](https://pip-tools.readthedocs.io/):

- `v2/requirements.txt`: the Docker image;
- `v2/requirements-dev.txt`: CI, the same versions plus the test tools.

CI's dependency audit (`pip-audit`) checks both, and the browser and nightly
tests', the website's and CI's own locks. The tools CI installs for itself
(`.github/requirements-ci.txt`) are locked the same way, from
`.github/requirements-ci.in`: from `.github/`, `pip-compile --generate-hashes
--strip-extras --output-file requirements-ci.txt requirements-ci.in`.

Add a dependency only when Python itself, or one that's already here, can't do
the job well. It has to be maintained, come from PyPI and have a licence that
fits the AGPL-3.0. The lock files record every package, version and hash, and
the image's SBOM lists what a release really holds.

Dependabot refreshes both every Monday. To change a dependency yourself, edit
`pyproject.toml`, then from `v2/` with Python 3.12 (the image's):

```bash
pip install pip-tools
pip-compile --generate-hashes --allow-unsafe --strip-extras --extra pdf --build-deps-for wheel \
  --output-file requirements.txt pyproject.toml
pip-compile --generate-hashes --allow-unsafe --strip-extras --extra pdf --extra dev --build-deps-for wheel \
  --constraint requirements.txt --output-file requirements-dev.txt pyproject.toml
```

Add `--upgrade-package <name>` to move one package, or `--upgrade` for all.
CI fails (`pip check`, `tests/test_release.py`) when a lock no longer
matches `pyproject.toml`. CI's Windows tier installs from
`requirements-dev.txt` too: since the locks are made on Linux, the `dev`
extra lists what only Windows installs (waitress, tzdata and colorama)
without its marker, so the lock keeps it.

The updater's two helper images, Docker's command line and cosign
(`COMPOSE_IMAGE` and `COSIGN_IMAGE` in `v2/officesentry/updater.py`), are
pinned by digest in the code, where Dependabot doesn't look. Move them by
hand when Docker or cosign publish a release worth having, with the digest of
the multi-platform image (`docker buildx imagetools inspect docker:<version>-cli`),
and try an update and a rollback with the new ones before merging. Each release
brings its own pins, so a change reaches people with their next update.

## Before opening a pull request

```bash
cd v2
ruff format .       # CI fails on unformatted code (ruff format --check)
ruff check .
pytest -n auto      # plain `pytest` runs one test at a time, easier for debugging
```

Python follows [PEP 8](https://peps.python.org/pep-0008/), as Ruff's formatter and
the rules chosen in `v2/pyproject.toml` apply it (mistakes, import order, likely
bugs, security and outdated syntax). JavaScript has no linter: match the file
you're in.

A change to a shell script (`v2/deploy/`, `.github/scripts/`) is also checked
with [ShellCheck](https://www.shellcheck.net) at its strictest level:
`shellcheck --severity=style <file>` (`tests/test_deploy_hardening.py` runs it
too when it's installed).

CI runs the same on Python 3.12 and 3.14 for every pull request, with the
Docker image built as a release builds it (with its SBOM and build
provenance), a dependency audit (`pip-audit`) and a subset on Windows, and on
3.11 and 3.13 too once it's merged (and on a pull request that changes the
version, the dependencies or the CI workflow). Changes that only touch
Markdown, `docs/`, `examples/` or `website/` skip the tests, and the **CI
passed** check sums it all up. The Python 3.14 run measures coverage, which
costs almost nothing there and doubles the time on 3.12, and fails under 90%;
`pytest -n auto --cov=officesentry` shows it locally. To finish in minutes,
each Python's tests run in two parts on separate machines at once
(`pytest --shard 2/2` runs the second, and every test is in exactly one), and
a final check fails unless the parts together ran every test.

After the merge, `main` doesn't repeat what the pull request passed on exactly
the same files. That needs a branch that was up to date with `main`, so merge
`main` into yours last; otherwise `main` tests everything again
(`.github/scripts/tested_already.py` decides, and tests in full whenever it
can't be sure). A branch built on the last release's own may lack the commit that
merged it, as that one changed no file.

- Keep changes small and finished end to end. When behaviour changes, update
  the docs it affects in the same pull request (`README.md`, `v2/docs/`, the
  website's pages and `v2/CLAUDE.md`; a new guide also goes in `v2/README.md`
  and in `SECTIONS` in `website/build.py`), and add a line to
  [CHANGELOG.md](CHANGELOG.md) under the Unreleased heading: Added, Changed,
  Fixed or Security, written for the people who run it, plus **Action
  required**, **New Microsoft permissions** or **Database upgrade** when they
  have to do something.
- `tests/test_guides.py` fails when a guide names a page, setting or command
  that doesn't exist, or a link leads nowhere. `scripts/fill_counts.py` writes
  how many reports and checks there are into the docs, so nobody types it.
- The website shows the docs from `main`, but only what's released. Mark
  what the next release adds with `<!-- since 2.4.0 -->` (a block up to
  `<!-- /since -->`, or one line), and the site leaves it out until that
  version is released ([website/README.md](website/README.md#not-released-yet)).
- New features come with automated tests in the same pull request, and a bug
  fix comes with a test that fails without it.
- When a page or report looks different, regenerate the README screenshots
  and the example reports with `python scripts/screenshots.py` (from `v2/`;
  needs `pip install playwright pillow`, a Chromium for Playwright and
  `pdftoppm`) and look at them before committing.
- [DESIGN.md](DESIGN.md) describes the look: colour, type, shape and how components use them. <!-- since 2.4.0 -->
- Styles use the tokens in `v2/officesentry/web/static/tokens.css`; `/styleguide`
  in a running portal shows them and every shared component. Pull requests
  that touch templates or CSS also run the browser tests (screenshots against
  baselines, and axe-core); `v2/tests/browser/README.md` says how to run them.
  They also run the layout checks, which open every page at three laptop
  widths and on a phone with long names and empty data, and fail on a page
  that scrolls sideways, cuts text off, overlaps or pushes controls off the
  screen (`v2/tests/layout/README.md`).
- A page that lists clients, or something every client has, opens with its first rows and *Show more* (`v2/officesentry/web/first_rows.py`), after its counts are worked out from all of them. `v2/tests/test_page_sizes.py` opens every page with 150 clients and fails on one that's too big.
- When a screenshot or an example PDF changes because you meant it to, add
  the label `refresh-baselines` to the pull request: a workflow retakes the
  screenshots in the pinned browser and redraws the PDF pages (from your
  branch merged with main, as the checks compare them), commits what
  changed to the branch, takes the label off and compares the new images
  again. GitHub holds the pull request's checks for that commit until
  someone with write access approves them ("Approve workflows to run" on
  the pull request), so approve them or push once more before it can
  merge. It only works for branches of this repository, never main or a
  fork. From a fork, retake them with `--update` as
  `v2/tests/browser/README.md` and `v2/tests/nightly/README.md` say, and
  commit them. Look at the new images in the pull request before merging.
- Mock Microsoft Graph at the HTTP layer with `responses`, never by
  replacing the client class. `tests/seed.py` answers every list a page at
  a time with a next link, as Microsoft does, so a collector that reads one
  page loses most of the seed and its tests fail.
- Tests ignore any `OFFICESENTRY_*` variables in your shell, fail if they
  leave a database connection open, and fail after two minutes if they
  hang (six on CI's Windows runners), logging every thread's stack just
  before. Coverage counts branches as well as lines.
- Never add a write call to a tenant or a non-read-only permission.
- Every route says what it needs with `@needs(...)`: the capabilities
  (`permissions.py`) a person must hold, or `kind="staff"` for a page
  clients never see. The few pages anyone signed in may open use
  `@login_required` and are listed in `ANYONE` in `tests/test_roles.py`,
  which opens every route as every built-in role and expects a refusal
  exactly where the role lacks what the route declared. Client pages load
  the client through the access gate in `web/access.py`.
  `tests/test_isolation_walk.py` opens every client route with another
  client's IDs; a new POST route goes in its `FORMS` (the form the route
  accepts) so the walk sends a form the route would act on, not an empty
  one.

- A collection run that fails for a reason waiting fixes (`worker.passing`:
  Microsoft busy, throttling or out of reach, the database locked; or a
  worker that stopped mid-run, `store.expire_run_leases`) gets a `retry_at`
  (`store.plan_retry`, `RETRY_DELAYS`). Housekeeping queues it again as a
  run whose `retry_of` is the first failure (`store.queue_retries`), unless
  something newer of that data source was queued or the client is paused.
  `alerts.after_run` waits for the last try, and pages show such a failure
  as being tried again (`store.retry_pending`, the `retrying` filter). A new
  kind of failure that passes by itself goes in `worker.passing`.
- The worker's nightly database backup is the `backup` task
  (`nightly_backup.py`, at `cfg.backup_cron`). It leaves a night to a copy
  the `backup` command made in the last 25 hours, wherever it wrote (the
  command's record in `backup-status.json`, or the backups folder), and
  makes one itself if no newer copy comes `nightly_backup.LATE` after it.
  It only deletes its own copies (`nightly_backup.MINE`), never one a
  server's job made in the same folder.

## Signing off your commits

Office Sentry uses the [Developer Certificate of Origin](https://developercertificate.org)
(DCO): by adding a `Signed-off-by` line to a commit, you confirm you wrote
it, or otherwise have the right to submit it, under the project's licence
(AGPL-3.0). There is no agreement to sign. Add the line with `-s`:

```bash
git commit -s -m "Add a column for the mailbox's archive size"
```

It must name the commit's author email. The **Sign-off (DCO)** check on your
pull request lists any commit without one; to fix them all at once, run
`git rebase --signoff origin/main` and push again with
`git push --force-with-lease`. Pull requests from the maintainer don't need
it.

## How changes are checked

The same gates apply to every change, whoever wrote it:

- Every change is a pull request against `main`; nothing is pushed to `main`
  directly.
- CI runs `ruff check` and `ruff format --check`, ShellCheck over the shell
  scripts, the full test suite on Python 3.12 and 3.14 (with a 90% floor on
  line and branch coverage), a Windows subset, a Docker build and `pip-audit`
  over every lock file on every pull request, and a pull request isn't merged
  until it's green. Every commit on `main` is tested on Python 3.11 and 3.13
  as well, and a release needs all of it to have passed on exactly the files
  it's made from. The pull request template's checklist
  covers migrations, new permissions, the access gate and read-only access.
- Tests simulate Microsoft Graph and Exchange at the HTTP level, and
  `tests/test_live_fixture.py` replays responses recorded from a real
  Microsoft 365 Business Premium test tenant (names, emails, domains and IDs
  scrubbed), so collectors are checked against what Microsoft actually
  returns.
- One name means one number. `test_one_name_gives_one_number` in
  `tests/test_public_demo_data.py` builds the demo clients' pages, PDFs,
  emails and API answers, and fails when a figure's name gives two answers.
  Give a figure that counts something else a name of its own, and put its old
  name in `officesentry/reports/names.py` so links and the API keep working.
- Rules that matter for safety are enforced by tests, not just by review:
  every page requires a login, every page is opened as every built-in role
  and refuses the roles that lack what it needs, client pages go through the
  access gate (walked with another client's IDs, by GET and by POST with a
  valid form, against a second client whose data is marked so that any of
  it showing up is caught), and the Graph client has no write methods.
- Pages and reports that change are checked in a real browser, with
  screenshots, before they're merged, and CI compares about 34 pages with
  their screenshots and runs an accessibility check on them, and opens every
  page at four widths to catch layouts that break.

The project's direction, scope and releases are decided by its maintainer,
[@JackD99](https://github.com/JackD99). [GOVERNANCE.md](GOVERNANCE.md) says how,
and who can reach what.

## Issues, labels and conduct

Use the [issue forms](https://github.com/JackD99/OfficeSentry/issues/new/choose)
for bugs (with the support package from the portal's Settings), report
requests, check requests and other feature requests; questions go in
[Discussions](https://github.com/JackD99/OfficeSentry/discussions). Issues are
public: remove tenant names and IDs, domains, user names and email
addresses, and IP addresses from anything you paste. [SUPPORT.md](SUPPORT.md)
has the full list of where to go for what.

Labels are defined in [`.github/labels.yml`](.github/labels.yml) and synced
to GitHub by the Labels workflow when that file changes on `main`; edit the
file, not the label on GitHub. **good first issue** and **help wanted** mark
issues a new contributor could take; **needs info** means an issue is
waiting for its reporter.

Everyone taking part agrees to the [code of conduct](CODE_OF_CONDUCT.md).

## Releases

Versions follow [semantic versioning](https://semver.org): `2.1.0` adds
features, `2.1.1` only fixes. The [release workflow](.github/workflows/release.yml)
does the work. To make a release:

1. Open a pull request that sets `__version__` in
   `v2/officesentry/__init__.py` (`2.1.0`) and gives the `## [2.1.0]` section of
   [CHANGELOG.md](CHANGELOG.md) its date (`## [2.1.0] - 2026-11-02`), with its
   compare link at the foot of the file. Fill in
   **Action required**, **New Microsoft permissions** and **Database upgrade**
   even when the answer is "None" or "No". Move the exact release named in
   `v2/deploy/kubernetes/` (`newTag` and `maintenance.yaml`) and in the
   examples in `v2/docs/deploy/` on to it as well
   (`tests/test_deploy_platforms.py` fails until they match). For a feature release, the
   website's line about it (`WHATS_NEW` in `website/build.py`, see
   [website/README.md](website/README.md#whats-new)) should be written
   by now. The `<!-- since x.y.z -->` markers for this version can go, and
   text on the website that the release changes (rather than adds) is changed
   here. Check Microsoft's
   [licensing news](https://www.microsoft.com/en-us/licensing/news) while
   you're there: if its list prices have moved, update `PRICES` and `AS_OF` in
   `v2/officesentry/list_prices.py` in the same pull request. Merge `main` into
   it last, and merge it once CI is green: changing the version makes CI test
   it on every Python, so `main` has nothing left to test again.
2. On GitHub: **Actions** → **Release** → **Run workflow**, leave "Use
   workflow from" on `main`, type the version (`2.1.0`) and press **Run
   workflow**. (Pushing a tag, `git push origin v2.1.0`, does the same.)
3. The run checks the version matches `__version__` and the changelog, and
   that the commit passed its full CI run on `main`, which it waits for if it's
   still going (a couple of minutes after a release's pull request that was up
   to date with `main`, about ten otherwise) and reuses rather than testing
   again.
   It builds the amd64 and arm64 images (arm64 natively on GitHub's Arm
   runner) with an SBOM and build provenance, starts each once, scans them,
   signs their provenance, publishes `ghcr.io/jackd99/officesentry:2.1.0` (and `2.1`,
   `2` and `latest`) and signs that published image's provenance too (what
   `gh attestation verify` checks; SECURITY.md, "Checking a release"),
   signs the install files the same way, creates the `v2.1.0` tag and the GitHub release with
   the notes and install files, and removes images older than the last three
   releases. Nothing is published until the checks and the scan have passed.
   A run takes about 5 Actions minutes, which are free for a public repository.
4. Open a pull request that moves `__version__` on to the next development
   version (`2.2.0.dev0`) and adds a `## [2.2.0] - Unreleased` section.

To try the pipeline without releasing, run a release candidate: run the
workflow with `2.1.0-rc.1`. It can come straight from the development version
(`2.1.0.dev0`; the image then reports `2.1.0rc1`), gets only its own image
tag, is marked as a pre-release, and its changelog section may still say
"unreleased".

If the scan fails, there is no release and no version tag on the image (it
stays in the registry under its digest only). Fix the cause, usually by
merging Dependabot's newer base image or dependency, and run it again.

### Fixes to the long-term version

3.0 is kept going with fixes while `main` moves on to 3.1 and later. The first release of a long-term version, 3.0.0,
comes from `main` like any other. Its fixes come from a branch called `maintenance-3.0`. The updater, the release
workflow and the image clean-up all read which versions are long-term from `LONG_TERM` in
`v2/officesentry/release_lines.py`.

**Setting the branch up, on the day 3.0.0 comes out.** Don't leave it until the first fix: until the branch and its rule
exist, anyone who can push here could make the branch first. Servers refuse a release from one that isn't protected.

1. On GitHub, make the branch `maintenance-3.0` from the tag `v3.0.0`. Do the next steps straight away.
2. **Settings** → **Rules** → **Rulesets** → **New ruleset** → **New branch ruleset**. Name it and set **Enforcement
   status** to **Active**.
3. Under **Target branches**, include by pattern: `maintenance-*`.
4. Turn on **Restrict creations**, **Restrict deletions**, **Require a pull request before merging**, **Require status
   checks to pass** (choose the ones `main` asks for) and **Block force pushes**, then press **Create**.
5. Check it: `gh api repos/JackD99/OfficeSentry/rules/branches/maintenance-3.0 --jq '.[].type'` lists `creation`,
   `deletion`, `non_fast_forward`, `pull_request` and `required_status_checks`.

**When the next long-term version is coming.** Add it to `LONG_TERM` (`(4, 0)`) in a 3.0 fix, and on `main`, before 4.0.0
comes out. A server only takes a fix from `maintenance-4.0` when the version it runs lists 4.0. A long-term version is always
the first of a major one, because that's what the Updates page offers someone on the one before.

**Making a fix.**

1. Fix it on `main` first, then open a pull request with the same change against `maintenance-3.0`. CI tests it there as
   on `main`.
2. Don't change a database migration. Their numbers are one series shared with `main`, so the release workflow refuses a
   maintenance release that adds or changes one.
3. Release as above, from a pull request against `maintenance-3.0`, choosing `maintenance-3.0` under "Use workflow from".
   The images get `3.0.1` and `3.0`. `3` and `latest` stay with the newest version, and so does GitHub's *Latest* mark.
4. Copy the release's changelog section to `main`.
5. If the later versions need the fix too, release it in them **after** the 3.0 one (3.0.5, then 3.1.2). A server never
   moves to a version published before its own, so the other way round leaves servers on 3.0.5 waiting for 3.1.3.

The clean-up of old images keeps the newest three releases of each long-term version, and the newest of each major version.

## Reporting security issues

See [SECURITY.md](SECURITY.md). Please don't open a public issue.

## Licence

Office Sentry is licensed under the [GNU Affero General Public License v3.0](LICENSE). By contributing, you agree
that your contributions are licensed under the same terms.
