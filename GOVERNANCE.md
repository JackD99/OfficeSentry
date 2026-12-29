# Governance

Who decides what in Office Sentry, who can reach what, and what happens if the maintainer can't carry on.

## How decisions are made

Office Sentry has one maintainer, [@JackD99](https://github.com/JackD99), who decides its scope, direction, design and
releases, and has the final say when people disagree.

- **Ideas and questions** go in [Discussions](https://github.com/JackD99/OfficeSentry/discussions), and bugs and requests in
  [issues](https://github.com/JackD99/OfficeSentry/issues/new/choose). What other MSPs ask for shapes what comes next.
- **What's planned**, and what never will be, is in the [roadmap](ROADMAP.md).
- **Every change** is a pull request that has to pass the same checks, the maintainer's own included
  ([How changes are checked](CONTRIBUTING.md#how-changes-are-checked)). With one maintainer, nobody else has to approve it.
- **A pull request that's turned down** gets the reason.

This page changes the same way as the code: by a pull request anyone can read.

## Roles

| Role | What they do | Who |
|---|---|---|
| Maintainer | Decides scope and direction, reviews and merges pull requests, publishes releases, answers issues, and enforces the [code of conduct](CODE_OF_CONDUCT.md) | [@JackD99](https://github.com/JackD99) |
| Security contact | Receives private vulnerability reports, fixes them and publishes the advisory ([SECURITY.md](SECURITY.md#reporting-a-vulnerability)) | [@JackD99](https://github.com/JackD99) |
| Contributor | Opens issues and pull requests, signs off their commits and keeps to [CONTRIBUTING.md](CONTRIBUTING.md) | Anyone |

## Who can reach what

| What | Who has access |
|---|---|
| Merging to `main`, repository settings and secrets, private vulnerability reports | [@JackD99](https://github.com/JackD99) |
| Publishing releases and images | [@JackD99](https://github.com/JackD99), through the release workflow |
| The website, the public demo, their server and the domain name | [@JackD99](https://github.com/JackD99) |

Nobody working on the project can reach an installation that somebody else runs, or its clients' data.

**Giving somebody more access.** Contributing needs none: pull requests come from forks. Anyone given access to the
repository or its server has first had good changes merged over some time, uses two-factor authentication on GitHub, gets
the least access their work needs, and is added to the table above. Access that's no longer needed is taken away.

## If the maintainer can't carry on

Somebody the maintainer trusts has sealed instructions for getting into the project's accounts. With them, issues can be
answered, changes merged and new versions released within a week of it being known that the maintainer can't.

Nothing that's already installed depends on that. Office Sentry runs on your own server, needs no licence key and
sends the project nothing. The code is under the [AGPL-3.0](LICENSE), so anyone may carry it on, and everything needed to build and release
it is in this repository.
