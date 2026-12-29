# The website

The project's website (officesentry.co.uk): a page about Office Sentry, and the repository's own docs as
web pages with search. It's plain HTML made by `build.py`; there is no server code and nothing to sign in to.

## Changing the docs

Edit the Markdown file where it lives, on GitHub or in a pull request. Merging it to `main`
doesn't change the site by itself: the maintainer runs the Deploy workflow, usually from a release's tag, and
that rebuilds the site and copies it to the server.

Which files become pages is the `SECTIONS` list at the top of `build.py`:

| Menu section | Pages |
|---|---|
| Get started | the root README's "Quick start" section, `v2/DEPLOY.md`, `v2/docs/onboarding-a-client.md`, `v2/docs/troubleshooting.md`, `v2/docs/getting-help.md`, `v2/docs/known-problems.md` |
| Manage clients | `v2/docs/onboarding-many-clients.md`, `v2/docs/client-connection.md`, `v2/docs/client-portal.md`, `v2/docs/seats-to-bill.md`, `v2/docs/distributor-bills.md`, `v2/docs/our-standard.md`, `v2/docs/renewals.md`, `v2/docs/year-plan.md`, `v2/docs/report-covers.md`, `v2/docs/client-overrides.md`, `v2/docs/client-sign-in.md`, `v2/docs/offboarding-a-client.md` |
| Run your server | `v2/docs/updating.md`, `v2/docs/backups.md`, `v2/docs/restoring.md`, `v2/docs/keys.md`, `v2/docs/server-size.md`, `v2/docs/securing-the-portal.md`, `v2/docs/if-someone-gets-in.md` |
| Set up more | `v2/docs/staff-sign-in.md`, `v2/docs/audit-log-addon.md`, `v2/docs/defender-app.md`, `v2/docs/azure.md`, `v2/docs/how-often-clients-are-read.md`, `v2/docs/autotask.md`, `v2/docs/connectwise.md`, `v2/docs/halopsa.md`, `v2/docs/standard-answers.md`, `v2/docs/report-library.md`, `v2/docs/auditor-links.md`, `v2/docs/mcp.md` |
| Deploy | `v2/docs/deploy/README.md` (the list of platforms) and each guide in `v2/docs/deploy/` |
| Reference | `v2/README.md`, `v2/docs/checks.md`, `v2/docs/client-grades.md`, `v2/docs/api.md`, `v2/docs/what-office-sentry-reads.md`, `examples/README.md` |
| How-to | `website/pages/how-to/`: one page per job people search for (an MFA report, mail forwarding, mailbox permissions, inactive users, external sharing, unused licences and so on), the manual way first, then Office Sentry's report |
| Compare | `website/pages/compare/`: Office Sentry next to the other ways of reporting on Microsoft 365, and next to AdminDroid and CIPP. Each says when it was checked; keep them factual and fair, and correct them when a product changes |
| Project | `SECURITY.md`, `CHANGELOG.md`, `ROADMAP.md`, `DEVELOPING.md`, `CONTRIBUTING.md`, `SUPPORT.md` |
| Guides | any other file in `v2/docs/`, added by itself |

A new guide in `v2/docs/deploy/` isn't added by itself: list it under Deploy in `SECTIONS` and in the table
in `v2/docs/deploy/README.md` (`v2/tests/test_deploy_platforms.py` fails until both are done).

- A page's title is its file's first heading, unless `SECTIONS` gives one.
- Links between these files become links between pages, and headings keep GitHub's anchors, so a link
  that works on GitHub works on the site. A link to any other file in the repository goes to GitHub.
- Images in `docs/screenshots/` and the files in `examples/` are copied into the site.
- In `SECTIONS`, `lead` names a template shown above the page's own words, and `own_words` shows it instead of them.
  The security page's is `templates/_security_lead.html`: keep its answers in step with `SECURITY.md`.
- `fold` closes a page's long sections until someone opens them. A link into one opens it, and printing opens them all.
- On a phone, each row of a table in Compare and How-to becomes a block that names the columns again, so start each row
  with what it's about.
- To add a page somewhere other than Guides, or to rename one, add it to `SECTIONS`. The build stops with
  an error if a listed file is missing.

### Not released yet

Docs follow the code, so a pull request that adds a feature describes it on `main` straight away. But the site
should only show what people can install. Mark what the next release adds, and the site leaves it out until
`CHANGELOG.md` gives that version a date:

```markdown
<!-- since 2.4.0 -->
## The new section

Everything up to the closing line, headings, lists and tables included.
<!-- /since -->

| A table row the release adds | ... | <!-- since 2.4.0 -->
```

- A block runs from a `<!-- since x.y.z -->` line to a `<!-- /since -->` line. A line that carries the marker
  anywhere else (a table row, a one-line list item) is left out on its own.
- A page that's all one block, such as a new guide, isn't built at all, and links to it go to GitHub.
- GitHub hides the comments and shows everything, as it shows `main`. Once the version is released, the
  markers do nothing, and the release pull request can delete them.
- Text that a release *changes* can't be marked this way. Change it in the release pull request.
- The changelog page leaves out the "Unreleased" section, and the [What's new](#whats-new) line waits for
  the release too.
- The build stops on a marker naming a version with no heading in `CHANGELOG.md`, and on a block that isn't
  closed. `docs/checks.md` is generated, so a new check's row shows as soon as it merges.

To see the site as it will look once the next release is out, build it with `SITE_PREVIEW=true`.

## Changing the page about Office Sentry

`templates/home.html` is the front page, `templates/base.html` the header and footer, and
`assets/site.css` the styles: Source Sans 3, a navy masthead, teal actions, mint on dark slate, light and
dark, with the app's own fonts, which the build copies from `v2/officesentry/web/static/fonts/` into
`assets/fonts/`.

The front page answers a visitor's questions in this order, and leaves the rest to the docs: what it is and who it's
for, what a client gets, what an engineer gets, why it's safe, what it costs and how to try it, then the questions
people ask. Keep it short: under 7,000 pixels at 390 wide.

- **Words and figures from the app.** It opens with one finding, as the client reads it in their monthly review and as an
  engineer checks it (`templates/_finding.html`). Those words, and every number on the page, are in `example.json`,
  never typed in a template. `v2/scripts/screenshots.py` writes it with the example reports
  (`v2/scripts/website_example.py`) from the public demo's clients (`v2/scripts/demo_msp.py`), so the page, the PDFs and
  the demo agree. The demo's dates move on every night, so the page says how long ago something was instead of when.
  `v2/tests/test_public_demo_data.py` fails when the saved file and the demo say different things: if the demo is right,
  run `python scripts/website_example.py` in `v2/` and commit the file.
- **Pictures of the app.** Each is a pair in `docs/screenshots/`, one for a laptop and one for a phone, which
  `v2/scripts/screenshots.py` takes: `picture('clients', 'phone-clients', ...)` in `templates/home.html`. The page shows
  the top of each, and opens the whole picture when it's pressed.

Pages link the styles and script with a fingerprint of their contents
(`site.css?v=...`), so a browser that kept the last deploy's copy for a day fetches the new one. A new
stylesheet or script goes in `assets` in `build()` and is linked as `{{ assets['name'] }}`.

The other lists `build.py` keeps, each checked by the build:

- `START` is the four steps at the top of the docs page: install, connect, verify and maintain. A link to a page or
  heading that doesn't exist stops the build, and one to a page that isn't released is left out.
- `BADGE` is the project's OpenSSF Best Practices level, shown on the front page and the security page. Change it when the
  badge's own page does. It's a self-assessment, so don't call it an audit or a certification.
- `CLIENT_EXAMPLES` and `ENGINEER_EXAMPLES` give each file in `examples/` the question it answers. The front page shows
  the first four of each, and the examples page all of them. A new example needs a question.

### What's new

`WHATS_NEW` in `build.py` has a sentence for each feature release, newest first. The front page ends with the newest one
`CHANGELOG.md` gives a date, as "New in 2.3" with the date and a link to that version in the changelog. So the next
release's can be written on `main` before it's out: the site keeps showing the last release's until then (a
`SITE_PREVIEW` build shows it as "Coming in 2.4"). Drop the oldest once a newer one is released.

`assets/social-card.png` is the picture shown when someone shares a link to the site (LinkedIn, Reddit,
Teams, Slack and so on). To change it, replace it with another 1200×630 PNG. `assets/favicon.svg` is the tab
icon; `favicon.ico` and `apple-touch-icon.png` are the same icon for older browsers and phones, and the build
also puts those two at the site's root, where they're looked for.

## Search engines

Every page has a title, a description, its canonical address and link preview tags, all in
`templates/base.html`. A doc's description is its `blurb` in `SECTIONS`, so give every listed doc one.
Its title there is its heading, or its `search_title` when the heading alone doesn't say enough to somebody who hasn't
heard of Office Sentry ("Backups", "Azure"). The build stops if two pages would have the same one. The
front page also tells search engines the site's name and what Office Sentry is (`home_data` in `build.py`),
and each doc page says it sits under Docs (`breadcrumbs`). The build writes `sitemap.xml` with every page and
a `robots.txt` that points to it, and it uses `SITE_URL` with its host in lower case wherever it gives the
site's address. It also writes `/.well-known/security.txt` (`security_txt.py`), which takes where to report a
vulnerability from `SECURITY.md` (GitHub's private reporting form only once the repository is public) and
expires 350 days after the deploy, so a deploy at least once a year keeps it current.

## How the screenshots and example reports stay current

Every time the Deploy workflow updates the website, it first runs `v2/scripts/screenshots.py` on that
code: it fills throwaway portals with the fictional demo data (the public demo's takes about three minutes), then retakes every screenshot and example
report before building the site. So the site always shows what's on `main`, new pages included, with
nothing to commit. If that step fails, the deploy carries on with the copies in the repository.

The copies in `docs/screenshots/` and `examples/` are what GitHub shows in the README. Refresh them in a
pull request that changes how pages look (`python scripts/screenshots.py` in `v2/`).

To show a new page on the site, add a `Shot` to `SHOTS` in `v2/scripts/screenshots.py`, and one with `phone=True` for
phones, run it once so the images exist, and give both names to `picture` in `templates/home.html`. If the page needs data
the demo doesn't have, add it to `v2/scripts/demo_data.py`. The public demo has clients of its own, in `v2/scripts/demo_msp.py`. A picture
of them, rather than of the three in `demo_data.py`, also goes in `PUBLIC` in `screenshots.py`: every picture on the website must, so
its figures match the example reports and the demo.

## Trying it on your computer

```bash
pip install --require-hashes -r website/requirements.txt
python website/build.py
python -m http.server -d website/_site 8080
```

Then open http://localhost:8080. The build goes to `website/_site/`, which isn't committed.

Settings, all optional (the Deploy workflow sets them): `SITE_URL` (the site's address),
`SITE_DEMO_URL` (the public demo's address), `SITE_SOURCE_PUBLIC` (`true` shows the GitHub links and
calls the project open source, which the workflow sets once the repository is public; until then the page
says the source is coming) and `SITE_CONTACT` (an email address or `https://` link for "Get in touch" and
"Ask for early access", from the `OFFICESENTRY_WEBSITE_CONTACT` variable; without it they're left out).
`SITE_PREVIEW=true` shows what the next release adds as well ([Not released yet](#not-released-yet)); the
Deploy workflow never sets it.

## Dependencies

`requirements.in` lists them and `requirements.txt` pins them with hashes:
`pip-compile --generate-hashes website/requirements.in` after changing the first.

## How it's served

On the project's server, Caddy serves `_site` as static files with a strict Content Security Policy (no
scripts or styles from anywhere else), next to the private portal and the public demo. See
[`v2/deploy/public/README.md`](../v2/deploy/public/README.md).
