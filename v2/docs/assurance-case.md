<!-- since 2.32.0 -->
# Why you can trust Office Sentry with your clients' data

This page is for whoever has to decide whether Office Sentry is safe to run. It says what it promises, what could go
wrong, what stops it, and how each of those is checked. How every control works is in the
[security policy](../../SECURITY.md). The tests named here are in `v2/tests/`, and run before any release.

## What it promises

1. **It never changes anything in a client's Microsoft 365.** The audit log's own app, once a client approves it, also tells
   Microsoft to start or stop that client's audit feed. That changes nothing in the tenant.
2. **People only see the clients they've been given**, and only the reports their role may open.
3. **Stored secrets and private keys can't be read back** through a page, a download, the API or a support package. A new
   token, auditor link or recovery code is shown once, to whoever made it.
4. **The Update button only installs what this project published.** Installing by hand, you can
   [check it yourself](../../SECURITY.md#checking-a-release).
5. **A break-in can be noticed, contained and recovered from.**

## Who might attack it

| Who | What they might try |
|---|---|
| Somebody on the internet | Guess passwords, reuse a stolen session, get past sign-in, or get a signed-in person to send a form without knowing |
| Somebody at a client | Reach another client, or see more of their own than was shared |
| A member of staff with a limited role | Open clients or reports they weren't given, or give themselves a bigger role |
| A client's tenant that has been taken over | Send names, file names or titles that run as code in a page, PDF or spreadsheet |
| A service Office Sentry talks to, or somebody posing as one | Lead a request to an internal address, send an endless answer, or collect a key |
| Somebody with the backups or the cloud storage | Read them, change them, or have an old one restored to get back in |
| Somebody who takes over the portal | Use it to reach the certificates that sign in to clients |
| Somebody who tampers with a dependency or a release | Get their own code installed |

It doesn't defend against somebody who controls the server itself, its Docker or its disk: they can read what's stored.
Collected data isn't encrypted by Office Sentry, so the server's disk should be. Problems inside Microsoft 365 are
Microsoft's.

## Where trust changes hands

Whatever crosses one of these lines is checked on the side that has something to lose.

| Line | What's checked |
|---|---|
| Browser to portal | HTTPS, a session the server holds, a token on every form, and the person's role and clients on every request |
| API and AI assistants to portal | A personal token, checked against what its owner may see at that moment. Read-only, and off until switched on |
| Approval links sent to a client | Signed, and for one client only. They don't run out, so a printed copy keeps working. They show nothing collected, and nothing counts as approved until the worker has signed in to that client |
| Auditor links | A long secret, for one client's evidence and 30 days at most |
| Portal to worker | The two share the database. With Docker or Kubernetes, only the worker has the keys that open client certificates and sign backups |
| Worker to Microsoft | Read-only requests, signed in with a certificate. Everything that comes back is treated as untrusted text |
| Worker to connected services | A fixed list of requests to an address that's checked each time |
| Portal to updater | The updater is the only container that can reach Docker. It takes a request for a version, never a command or a file, and checks the release's signature itself |
| Server to backup storage | Encrypted before it leaves. With Docker or Kubernetes the worker also signs each backup, so a restore can tell one that was swapped or changed |
| Source code to release | Pinned dependencies, the full tests, a scan for known vulnerabilities, and a signature |

## Design principles it follows

- **Least privilege.** Microsoft permissions are read-only. The portal and worker run without root, with every Linux capability
  dropped and a read-only file system. With Docker or Kubernetes, the
  portal can replace the key that signs in to clients but not open it.
- **Closed by default.** A page has to say what it needs, or the tests fail. A client a person wasn't given answers "not
  found". Riskier parts, such as the API, auditor links and the updater, are off until somebody turns them on.
- **Every request is checked**, on the server, against what the person may see now and not when they signed in.
- **Separate keys.** With Docker or Kubernetes, the key for stored secrets is kept apart from the worker's keys, which open client
  certificates and cloud backups and sign every backup. Neither file opens everything.
- **More than one thing to get past.** Two-step sign-in, asking again before a sensitive change, and alerts to every
  Administrator each work when another fails.
- **Kept simple.** One database, one gate that loads every client, and fixed lists of what may be sent to Microsoft.
- **Open.** Nothing depends on the design being secret. The code, the tests and the
  [known limitations](../../SECURITY.md#known-limitations) are public.

## Common weaknesses, and what stops them

The headings follow the [OWASP Top 10](https://owasp.org/Top10/2021/) from 2021.

| Weakness | What stops it | What proves it |
|---|---|---|
| Broken access control | One gate for every client, and a role check on every page | `test_isolation_walk.py` opens every page with another client's IDs, `test_roles.py` opens every page as every built-in role, `test_report_areas_everywhere.py`, `test_client_portal.py`, `test_api_attacks.py` |
| Weak cryptography | Established libraries only. Passwords are kept as scrypt hashes, secrets are encrypted, and connections use HTTPS with certificates checked | `test_no_secrets_downloadable.py`, `test_tenant_keys.py`, `test_key_rotation.py` |
| Injection, including cross-site scripting | Pages escape text by themselves, a strict content security policy blocks scripts from elsewhere, database queries take values as parameters, and spreadsheets defuse formulas | `test_injection_walk.py` puts markup in every name a client's tenant sends |
| Insecure design | The promises above are rules in the code, each with a test that fails if a change breaks it | `test_no_writes.py`, `test_never_opened.py` |
| Wrong settings | Safe defaults, security headers on every answer, and a System status page that points out risky settings | `test_deploy_hardening.py`, `test_access.py` |
| Outdated components | Locked versions with hashes, checked for known vulnerabilities on every pull request and every week | `pip-audit`, Dependabot, and a scan of each release's image |
| Sign-in failures | Two-step sign-in, limits on wrong passwords, and sessions the server can end | `test_login_security.py`, `test_login_throttle.py`, `test_auth_attacks.py`, `test_client_sign_in_attacks.py` |
| Tampered updates or data | Signed releases and signed backups, both checked before use | `test_updater.py`, `test_restore_attacks.py`, `test_cloud_attacks.py` |
| Not noticing an attack | An activity log of every change and refusal, and alerts to every Administrator | `test_activity_log.py`, `test_portal_alerts.py` |
| Requests sent where they shouldn't go | Webhooks and connected services use HTTPS only, internal addresses are refused unless the server's owner allows one by name, and the connection is made to exactly the address that was checked | `test_outbound.py`, `test_pdf_fetcher.py` |

Forged forms (CSRF) aren't on that list any more, but they matter here: `test_auth_attacks.py` sends every form without the
browser's own token and expects a refusal.

## What this doesn't prove

- Tests show that known attacks fail, not that there are no others. No outside company has tested Office Sentry.
- One person maintains it, so changes aren't approved by a second person ([Governance](../../GOVERNANCE.md)).
- How safe an installation is also depends on its server. [Securing the portal](securing-the-portal.md) lists what's yours
  to do.

Found something that breaks a promise on this page? [Report it privately](../../SECURITY.md#reporting-a-vulnerability).
<!-- /since -->
