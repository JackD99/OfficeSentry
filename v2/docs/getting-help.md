# Getting help

Something wrong? Most problems are explained somewhere in Office Sentry already. If yours isn't, one zip file tells us
what happened without telling us who your clients are.

## Where to look first

1. **Settings → System status**, for the worker, backups, disk space and the last collection. Problems are at the top,
   with the fix.
2. **The client's Manage page**, if it's about one client. It says what's wrong with the connection and where to fix it.
3. **[Troubleshooting](troubleshooting.md)**, for the setup and sign-in errors people meet most.

<!-- since 2.20.0 -->
## When it's most of your clients at once

If the same data stops coming in for most of your clients on the same night, it's probably Microsoft that changed
something, not your setup. Office Sentry says so in one message instead of one for each client.

1. Look at the [known problems](known-problems.md). If it's there, there's nothing to do but update when the fix is out.
2. If it isn't, open **Settings → Support**. The report is already written: what stopped, what Microsoft answered, and
   since when. It has no client names in it, and doesn't say how many clients you have.
3. Read it through, then press **Open it on GitHub**. That opens the bug form with the report filled in. Nothing is
   posted until you post it there.

Office Sentry collects no usage data, so nobody knows about it until somebody posts it. One report is enough for everyone.
<!-- /since -->

## Reporting a problem

Have a question, rather than a fault? Ask in
[Discussions, Q&A](https://github.com/JackD99/OfficeSentry/discussions/categories/q-a).

1. Look at *Settings → Updates*. Fixes only go into the newest release, so update if you're behind and try again.
2. Open **Settings → Support** and press **Download support package**.
3. Open an issue with the [Bug form](https://github.com/JackD99/OfficeSentry/issues/new?template=bug.yml) and attach the
   package. Say what you did, what you saw and what you expected.
4. If a page showed an error with a reference, such as `3f9a1c2b4d5e`, include it.

> **Issues are public.** The package is made to be safe there, but check anything else you add. Take client names, tenant
> IDs, domains, user names, email addresses and IP addresses out of text and screenshots.

Found a security problem? Don't post it. Use [private vulnerability reporting](../../SECURITY.md) instead.

## The support package

It's one zip of what Office Sentry has already stored and logged. Making one never contacts Microsoft. It goes straight to
your browser, and no copy is kept on the server. You need to be an admin, and the activity log records that you made one.

**If the portal won't open**, make it on the server. This works even when the database won't open or the settings are
broken:

```sh
# Docker: write it to the current folder on the server
docker compose run --rm -T web python -m officesentry support-package --out - > support.zip

# Without Docker, in the virtual environment
python -m officesentry support-package
```

## What's in it, and what isn't

**Never in it:** encryption keys, certificates, private keys, passwords, two-step secrets, session tokens, webhook
addresses, email addresses, IP addresses, or anything a report shows, such as users, mailboxes, devices and sign-ins. The
only mail server settings in it are the port and security mode.

Error messages and logs are cleaned first. Client names become `[client 3]`, prospects become `[prospect]`, user names become `[user]`, and anything that
looks like an address, a token, a key or an ID is replaced. Microsoft's error codes stay, because they help and identify
nobody.

Every file is plain text or JSON, so you can read it before you send it.

<details><summary>Every file in the package</summary>

| File | Holds |
|---|---|
| `README.txt` | what's inside, what was taken out, and where to send it |
| `summary.json` | Office Sentry's version, Python, the operating system, the database's version and size, disk space, errors logged in the last 24 hours |
| `environment.json` | every `OFFICESENTRY_*` variable (secrets shown only as set or not set) and the configuration in force |
| `health.json` | the System status checks, their results and suggested fixes |
| `database.json` | tables with row counts, applied and pending migrations, settings by name (values only for plain ones such as retention periods) |
| `clients.json` | each client as a number: cloud, state, consent, capabilities, and the last run of each data source |
| `failures.json` | failed collection runs and background tasks of the last 14 days, with their error text and the run log's error lines |
| `worker.json` | the worker's last heartbeat, what's queued and running |
| `connections.json` | each app connection's cloud and certificate dates |
| `updates.json` | whether the Update button's updater is running and can update, and its last update step by step, without the server's folders or who asked |
| `activity.json` | the last 150 actions in the activity log, without who did them or from where |
| `packages.txt` | every installed Python package and its version |
| `logs/web.log`, `logs/worker.log` | the last 512 KB of the portal's and the worker's own logs |

</details>

**Include client identifiers** keeps client names, tenant IDs, domains and user names, for when a problem needs following
by name. Only use it for a private conversation, never a public issue. It's only offered to people who see every client,
and the package says so in its first lines. On the command line it's `--include-identifiers`.

## The reference on an error page

When a page fails, it shows *Something went wrong on our side* and a reference. The same reference is on the error's line
in the portal's log (`req=3f9a1c2b4d5e`), so it takes us straight to what failed. Every response also carries it in the
`X-Request-ID` header, which a reverse proxy can log.

## Where the logs are

Run `docker compose logs web` for the portal and `docker compose logs worker` for the worker.

Both also keep a short copy in the data folder, `logs/web.log` and `logs/worker.log`, up to three files of 2 MB each. The
support package takes the newest part of those. In the logs, a client is the number in its address, `/tenants/<number>`.
