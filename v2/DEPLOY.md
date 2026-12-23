# Running Office Sentry on your own server

Office Sentry runs as two containers from one image: the **portal** (the
website) and the **worker** (collects from clients, sends scheduled emails,
tidies old data). Everything it stores lives in one Docker volume, and the
keys that decrypt its stored certificates and passwords in two others
([Where the keys are](#where-the-keys-are)).

## What you need

- A Linux server or VM with [Docker](https://docs.docker.com/engine/install/)
  installed, with at least 2 CPUs and 4 GB of RAM. Disk use grows with the
  number of clients and users (see [How much disk](#how-much-disk)); page
  times grow mostly with the size of your biggest clients ([How fast](#how-fast)).
- A domain name for the portal, such as `sentry.yourmsp.com`, with its DNS
  pointing at the server, if you want the built-in HTTPS.

### How much disk

Measured on fictional data after a year of nightly collection, with the default
*Data retention* settings:

| Clients | Accounts in all | Database | Sign-in history | One nightly backup | Disk to plan for |
|---|---|---|---|---|---|
| 25 | 2,800 | 0.5 GB | about 0.3 GB | 0.2 GB | 20 GB |
| 100 | 19,000 | 3.9 GB | 1.6 GB | about 2 GB | 60 GB |
| 250 | 84,000 | 12 GB | 7.5 GB | 6.5 GB (6 minutes) | 150 GB |

The number of accounts matters more than the number of clients: use the row
nearest your total. The figures with "about" are worked out from the other
rows. "Disk to plan for" covers the operating system and Docker, the database,
the sign-in history and its own compressed copy, the 7 nightly backups the
[worker keeps](#backups), the room a backup needs while it's being made (about
one and a half times the database's size), and some room to grow. If you keep
more backups, add one backup's size for each.

Run history and trend figures are kept for good and grow by about 1.5 MB per
client a month, and the sign-in history grows with the number of sign-ins.

Early versions stored collected data uncompressed. An install that began on
one compresses its older data a few seconds a minute in the background after
updating; the file then stops growing for a long while but doesn't shrink by
itself. To get the space back
at once, run this at a quiet time (it pauses collections while it runs; on a
large database expect several minutes):

```bash
docker compose stop worker
docker compose run --rm --no-deps worker python -m officesentry compact
docker compose start worker
```

### How fast

Measured on the same installs, on 4 cores with nothing else running. "Normal" is what people get on
an ordinary day, after the worker's nightly work; "first" is a page nobody has opened since an
upgrade or a restore, when the portal builds what the worker hasn't yet. The 100-client figures are for
someone who looks after 100 of the 250 clients.

| Page | 25 clients, normal | 25, first | 100 clients, normal | 100, first | 250 clients, normal |
|---|---|---|---|---|---|
| Dashboard | 0.2 s | 1.6 s | 0.6 s | 9 s | 2 s |
| Today | 0.3 s | 0.5 s | 0.7 s | 1.5 s | 1.8 s |
| Accounts | 0.1 s | 4 s | 0.5 s | 24 s | 1.6 s |
| Clients: checks | 0.05 s | 0.7 s | 0.2 s | 6 s | 0.5 s |
| Clients: insurance evidence | 0.05 s | 1.5 s | 0.2 s | 11 s | 0.3 s |
| Clients: another report | 0.05 s | 0.3 s | 0.1 s | 1.9 s | 0.3 s |
| Clients: every row of a report | 0.3 s | 0.4 s | 1.7 s | 1.8 s | 7 s |
| What changed, every client | 0.5 s | 4 s | 0.6 s | 4 s | 1.8 s |
| Projects | 0.05 s | 0.8 s | 0.1 s | 6 s | 0.3 s |
| Coming up | 0.2 s | 0.3 s | 0.6 s | 1.4 s | 1.1 s |
| Month-end queue | 0.1 s | 2 s | 0.1 s | 9 s | 0.3 s |
| Search for a name or an IP address | 0.1 s | 0.3 s | 0.3 s | 1.4 s | 0.7 s |

After an upgrade at 250 clients, the worker has the home pages ready in about 3 minutes; before that,
Accounts can take a minute and a half. What changed takes the worker 15 to 20 minutes to finish. Until
then the page opens in about 7 seconds (up to 30 on a server that has just restarted), shows new and
fixed findings and scores for everyone, and says which clients' changes are still being worked out.

A client's own pages depend on that client's size, not on how many clients there are:

| One client | About 100 accounts | 2,000 accounts | 6,000 accounts |
|---|---|---|---|
| Overview | 0.1 s | 0.7 s | 2.7 s |
| Findings | 0.1 s | 0.4 s | 1.1 s |
| What changed | 0.1 s | 0.5 s | 1.5 s |
| What changed PDF | 5 s | 23 s | 26 s |
| Findings PDF | 6 s | 6 s | 9 s |
| Monthly review PDF | 2.4 s | 6 s | 6 s |

A PDF's time and memory are in the rendering, which is why PDFs keep 500 rows of a table
and say how many there are. The spreadsheet has every row.

| Worker job, at 250 clients | Time |
|---|---|
| Rebuild of every precomputed row (after each night's collection, and once a day) | 15 to 20 minutes in all: 1 to 2 s for most clients, about 50 s for one with 6,000 accounts |
| Retention pass | 8 s |
| Compressed backup | 6 minutes |

How long the night's collection takes depends on Microsoft's rate limits and each client's size, not
on the server: see `OFFICESENTRY_WORKER_CONCURRENCY` below.

**The night's collection** is set by how fast Microsoft answers, its limits and the size of each
client. In a simulated night for 200 small clients (`scripts/month_end_dry_run.py`, with Microsoft's
documented limits enforced as 429s and its random 429s and 503s thrown in), the worker made about
58,000 requests, roughly 290 a client. About 1,100 of them were throttled, and every one was retried
and recovered. Most of the throttling is on the sign-in log, under Microsoft's per-tenant limit on
identity reports, so clients with many sign-ins take longest. Each run's page (a client's *Data
collection*, then a data source) shows its requests, how many Microsoft throttled and how long it
waited; if the night isn't finished by morning, raise `OFFICESENTRY_WORKER_CONCURRENCY`.

## First start

Running Portainer, a NAS, Kubernetes, Azure, AWS or another cloud? The [deploy guides](docs/deploy/README.md)
start from there.

1. Make a folder on the server for Office Sentry, and download the newest
   [release](https://github.com/JackD99/OfficeSentry/releases)'s `docker-compose.yml`, `Caddyfile` and
   `env.example` into it, as a user who can run `docker`:

   ```bash
   sudo mkdir -p /opt/officesentry && sudo chown "$USER" /opt/officesentry && cd /opt/officesentry
   release=$(curl -fsSLI -o /dev/null -w '%{url_effective}' https://github.com/JackD99/OfficeSentry/releases/latest)
   release=${release##*/}
   for f in docker-compose.yml Caddyfile env.example; do
     curl -fsSLO "https://github.com/JackD99/OfficeSentry/releases/download/$release/$f"
   done
   ```

   They run that release: the image `ghcr.io/jackd99/officesentry`, built, tested and scanned by GitHub
   Actions, for amd64 (Intel and AMD) and arm64 (such as Ampere and Raspberry Pi 4 or 5) servers.
2. Create your settings file: `cp env.example .env`
3. Open `.env` in an editor (`nano .env`) and set at least:
   - `OFFICESENTRY_BASE_URL` to the address people will use, e.g. `https://sentry.yourmsp.com`
   - `OFFICESENTRY_DOMAIN` to the domain alone, e.g. `sentry.yourmsp.com`
   - `OFFICESENTRY_TIMEZONE` to your timezone, e.g. `Europe/London`

   and add this line, so that every `docker compose` command in this folder includes Caddy, which gets and
   renews the HTTPS certificate:

   ```
   COMPOSE_PROFILES=https
   ```

   Already have a reverse proxy (nginx, Traefik)? Leave that line out and point the proxy at
   `http://127.0.0.1:8000`. `OFFICESENTRY_VERSION` is already set to the release you downloaded.
4. Point your domain's DNS at the server and open ports 80 and 443 in its firewall (Let's Encrypt checks
   the domain on port 80), then start it:

   ```bash
   docker compose up -d
   ```

5. Create the first admin account. Run `docker compose logs web`, find the line
   starting **No admin account yet** and open the link on it (`docker compose exec
   web python -m officesentry setup-link` prints it again). Choose a username and
   password, scan the QR code with an authenticator app and save the recovery codes.
6. Your home page now shows a **Get started** checklist: the app connection, your first client, its
   consent and its first collection, each ticking itself off as it happens. Press **Set up the app
   connection** (or open **Settings → App connection**) and press **Sign in to Microsoft**. Enter the code it
   shows on Microsoft's page and sign in as an admin of your own tenant who can create app registrations.
   Office Sentry creates its read-only app and then offers to add your first client. No command needed.
7. Save the key that decrypts the stored passwords and secrets somewhere safe, away from the server
   and its backups, such as your password manager. `docker compose exec web cat /keys/secrets.json`
   prints it ([Where the keys are](#where-the-keys-are)). Without it, a backup can't be used on a new
   server.
   The background worker has a key file of its own, for the certificates that sign in to your clients. Save
   that one too: `docker compose exec worker cat /tenant-keys/tenant-keys.json`
   ([The worker's own keys](#the-workers-own-keys)).
8. Set up an off-site copy ([Off-site backups](#off-site-backups)), so that losing the server doesn't lose
   the data.

When something doesn't work, [Troubleshooting](docs/troubleshooting.md) covers the usual causes, and
[Getting help](docs/getting-help.md) says where to ask.

## Is it working?

`docker compose ps` should show `web` and `worker` as **healthy**. If the
worker stops, admins see a yellow notice at the top of every page.

To see what the worker is doing: `docker compose logs -f worker`

**Settings → System status** shows the whole picture, problems first: the
worker, the last collection, the last backup, disk space, the database and the
app certificates, each with what to do about it.

### Hear about problems without signing in

Office Sentry tells your team itself when the worker stops, a backup fails,
the disk is over 85% full or most clients fail to collect: an email to the
people under *Email reports → Your team* (once *Email delivery* is set up) and
a post to the Teams, Slack or webhook alert (once *Alerts* is set up). Each
problem is sent once when it starts, again every day it lasts, and once when
it's fixed. Turn them off under *Settings → Alerts*, "Problems with Office
Sentry".

Nothing on the server can tell you the server itself is down, so add a free
uptime monitor too. It checks this address every few minutes:

```
https://<your domain>/health/ready
```

It answers **200** while Office Sentry works and **503** when the database,
the worker or the disk has a problem. Anyone can read that much, so it's safe
to give to an outside service; it never names a client.

**Uptime Kuma** (self-hosted, on a different machine) or **UptimeRobot** /
**Better Stack** (free accounts):

1. Add a new monitor of type **HTTP(s)**.
2. URL: `https://<your domain>/health/ready`. Interval: 5 minutes.
3. Leave "accepted status codes" at 200-299, so a 503 alerts you.
4. Choose how it tells you (email, phone app) and save.

To let the monitor see *why* it failed, make a monitoring token on
*Settings → System status* ("Create monitoring token"). The page shows the
token once; set the monitor to send it as a header,
`Authorization: Bearer <token>` (in Uptime Kuma, under **Headers**). The token
only works as that header, never in the address, since addresses end up in
proxy and monitor logs. To try it:

```
curl -H "Authorization: Bearer <token>" https://<your domain>/health/ready
```

With the token the address returns every check as JSON:

```json
{"ok": true, "status": "warn", "version": "2.0.0", "checked_at": "2026-10-09T17:40:00Z",
 "checks": {"worker": {"status": "ok", "summary": "Checked in 20 seconds ago", "age_seconds": 20, ...},
            "backup": {"status": "warn", "summary": "No backup for 40 hours", ...}, ...}}
```

`status` is `ok`, `warn` (needs attention; still 200) or `fail` (503). In
Uptime Kuma, the **HTTP(s) - Json Query** type with the query `status` and
expected value `ok` alerts on warnings too. A monitor that can't send headers
still gets the 200 or 503. Replace or remove the token on the same page.

**Healthchecks.io** works the other way round: something on the server pings
it, and it alerts when the pings stop. Add a check with a 5-minute period,
then add this line with `crontab -e` on the server (your check's ping URL):

```
*/5 * * * * curl -fsS -m 10 http://127.0.0.1:8000/health/ready >/dev/null && curl -fsS -m 10 https://hc-ping.com/<your-check-id> >/dev/null
```

It pings only while Office Sentry is ready, so you hear when the server, the
portal or the worker stops.

### Signed webhooks

With a signing secret saved under *Settings → Alerts*, every webhook request
carries three headers, so your own receiver can tell it came from Office
Sentry and isn't a copy of an earlier one sent again:

- `X-OfficeSentry-Timestamp`: when it was sent, in seconds since 1970 (UTC).
- `X-OfficeSentry-Signature`: `v1=` and the hex HMAC-SHA256, with the secret
  as the key, of the timestamp, a full stop (`.`) and the request body exactly
  as received.
- `X-OfficeSentry-Key-Id`: the first 8 hex characters of the SHA-256 of the
  secret. To change the secret, let the receiver accept both secrets, picking
  the one whose key id matches, then save the new one in Office Sentry and
  remove the old one from the receiver.

Use a long random secret: Office Sentry refuses one shorter than 16
characters, since anyone who sees one signed request could find a short secret
by trying them all, then sign requests of their own. `openssl rand -hex 32`
makes a good one.

Refuse a request whose signature doesn't match or whose timestamp is more than
five minutes from your clock. In Python:

```python
import hashlib, hmac, time


def genuine(headers, body: bytes, secret: str) -> bool:
    stamp = headers.get("X-OfficeSentry-Timestamp", "")
    if not stamp.isdigit() or abs(time.time() - int(stamp)) > 300:
        return False
    mac = hmac.new(secret.encode(), stamp.encode() + b"." + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(headers.get("X-OfficeSentry-Signature", ""), "v1=" + mac)
```

Before 2.2.0 the signature was `sha256=` and the HMAC of the body alone, with
no timestamp, so a copied request could be sent again.

## Sign-in protection

**Staff can sign in with their Microsoft account** instead of a password and authenticator code: an admin
sets it up under *Settings → Microsoft sign-in* in about two minutes, and
[docs/staff-sign-in.md](docs/staff-sign-in.md) walks through it, including turning passwords off for staff
and turning them back on from the server (`python -m officesentry staff-sign-in --passwords on`) if
Microsoft sign-in ever breaks. **Your clients' people can too**, with their own work account from their own
company's tenant, once you turn client sign-in on ([docs/client-sign-in.md](docs/client-sign-in.md)). The
rest of this section is about password sign-ins.

Wrong passwords never lock an account, so nobody can keep you out just by
knowing your username. Instead, Office Sentry slows down **where** the
wrong passwords come from (15-minute sliding window):

- 5 wrong passwords for one username from one address: that address waits
  until the oldest of them is 15 minutes old. The same person signing in from
  anywhere else isn't affected.
- 20 wrong passwords from one address, whatever the usernames: that address
  waits too.
- 10 wrong passwords for one username from anywhere (a spread-out attack):
  addresses that haven't signed in to that account in the last 90 days get one
  attempt at a time, 5 seconds apart, doubling for each further 10 failures up
  to 5 minutes. Addresses the person has signed in from before are never slowed.
- 5 wrong two-step codes lock the two-step step of that account for 15
  minutes. Reaching it needs the right password, so if this happens, change
  the password.
- 5 wrong passwords where a signed-in browser is asked for the password again
  (to change it, turn two-step off, or reset someone else's) sign that browser
  out. They don't lock the account, so a stolen session can't keep its owner
  from signing in and ending it.

<!-- since 2.9.0 -->
**Locked out by a lockdown?** Whoever has a shell on the server can lift it
without signing in:
`docker compose exec web python -m officesentry lockdown --off`.

**Closed the page after *Reset every sign-in*?** Nobody's old password works,
so make a new Administrator with
`docker compose exec web python -m officesentry create-admin NAME` (a name no
account has), sign in as it and set your own account's password. The rest of
what to do when someone may have got in is in
[docs/if-someone-gets-in.md](docs/if-someone-gets-in.md).
<!-- /since -->

**Two-step sign-in** is required for everyone on a new install, client
accounts included. An install that was already in use before this release
keeps requiring it for staff only (everyone but client accounts), so client users aren't
suddenly asked to enrol; *Settings → Users* shows the current policy. To
require it for clients too, set `OFFICESENTRY_REQUIRE_MFA=all` in `.env` and
restart (tell your clients first: they set it up at their next sign-in).
`staff` and `off` are the other values; the variable always wins over the
install's default.

Unknown usernames are limited exactly like real ones. An admin can clear an
account's limits under *Settings → Users → (user) → Unlock now*.
Attempts are kept for two days (successful ones for 90, to recognise addresses).

These limits need the visitor's real address. Behind the bundled Caddy or your
own reverse proxy, set `OFFICESENTRY_TRUSTED_PROXIES=1` (one proxy) in `.env`;
with it at `0` the `X-Forwarded-For` header is ignored, everyone appears to come
from the proxy and shares its limits, and the portal logs a warning. Don't set
it higher than the number of proxies you really have, or visitors could choose
their own address.

## Clients in GCC High, DoD or China

Nothing on the server changes: the portal and worker reach each client's
cloud from the same install. The server needs outbound HTTPS to that cloud's
hosts (login.microsoftonline.us, graph.microsoft.us, outlook.office365.us for
GCC High; login.microsoftonline.us, dod-graph.microsoft.us, webmail.apps.mil
for DoD; login.chinacloudapi.cn, microsoftgraph.chinacloudapi.cn,
partner.outlook.cn for China), so allow them if outbound traffic is filtered.
The audit log add-on also reads manage.office365.us (GCC High) or manage.protection.apps.mil (DoD).
Microsoft Purview is at ps.compliance.protection.office365.us (GCC High), compliance.dod.microsoft.com (DoD) and ps.compliance.protection.partner.outlook.cn (China), or an address that ends with one of those. <!-- since 2.10.0 -->
The Defender app reads api-gov.securitycenter.microsoft.us (GCC High and DoD). <!-- since 2.10.0 -->

Each of those clouds needs its own app registration, made in that cloud, and
its own app connection in Office Sentry with the matching cloud: on **App connection**, open
*Create an app for another Microsoft cloud*, choose the cloud and sign in, or run
`docker compose run --rm worker python -m officesentry create-app --cloud gcc_high --tenant <your GCC High tenant>`
(or `dod`, `china`). The [README](README.md#national-clouds-gcc-high-dod-china)
explains choosing the cloud for a client and what Microsoft doesn't offer in
each cloud.

## When things run

| Setting in `.env` | Default | What it does |
|---|---|---|
| `OFFICESENTRY_COLLECT_CRON` | `0 2 * * *` | When every client is collected, as cron (minute hour day month weekday). The default is 02:00 every night. |
| `OFFICESENTRY_TIMEZONE` | `UTC` | The timezone for the collection time and for emailed reports. |
| `OFFICESENTRY_MAX_AGE_HOURS` | `12` | A collection is skipped if it already ran this recently (say, by hand that evening). Before a scheduled email goes out, anything older than this is collected again first, so the report is fresh. |
| `OFFICESENTRY_WORKER_CONCURRENCY` | `4` | How many clients are collected at once. Each client still runs one data source at a time. With many clients, raise it (8 suits about 200) so the night's collection finishes before morning. |

"Run now", a client's first collection and the refresh before an emailed
report go ahead of the nightly queue, so they don't wait for every client to
be collected.

A data source that failed for a reason that passes by waiting (Microsoft busy,
throttling or out of reach, or the worker restarted mid-run, as an update does)
is tried again by itself about 20 minutes later, and once more two hours after
that. Its *Data collection* page says when, and a collection-failure alert waits
for the last try. A failure someone has to fix first (a permission, a licence,
the certificate) isn't tried again until the next night.

Some cron examples: `0 2 * * *` nightly at 02:00, `0 2 * * 1-5` weeknights
only, `30 1,13 * * *` twice a day at 01:30 and 13:30.

Times on pages, in emails and in client reports are shown in `OFFICESENTRY_TIMEZONE`
too, until an admin picks another zone, or a date style, under *Settings → Branding*,
*Dates and times*.

## How long data is kept

Admins set this under *Settings → Data retention* (`/admin/retention`). The
page says what each period covers and roughly how much the next pass would
delete, and every change goes in the activity log. The worker applies it once
a day, deleting in small batches so the portal stays responsive; deleted rows
are overwritten in the database file where that costs no extra I/O
(`secure_delete = FAST`). Backups keep deleted data until they rotate out.

| Data | Default (today's behaviour) | Can be set to |
|---|---|---|
| Snapshots (every user, mailbox, device and policy from a run) | the last run of each of the last **30 days** (`OFFICESENTRY_KEEP_DAILY`) and of the last **12 months** (`OFFICESENTRY_KEEP_MONTHLY`) | any number of days and months, or every month forever |
| Daily history (each collected object, stored once per version, so any day can be rebuilt) | **25 months** (each data source's latest collection is always kept) | 1 to 1,200 months, or forever |
| Sign-in detail (accounts, IP addresses, countries and cities from the sign-in logs) | as long as its snapshot: about 13 months | 30 days or more |
| Activity history: every sign-in | **180 days** | 30 days to 10 years |
| Activity history: daily sign-in summaries | **25 months** | 1 to 120 months, or forever |
| Activity history: directory audit events | **7 years** | 1 year or more, or forever |
| Activity history: files and mailbox events (the audit log add-on) | **2 years** | 6 months to 7 years, or forever |
| Phone call totals per person and per number, by month <!-- since 2.10.0 --> | **3 months**, counting this one | 2 to 13 months |
| Resolved findings | forever | 30 days or more after they were resolved |
| Run log info lines (warnings and errors always stay) | 90 days | 7 days or more, or forever |
| Activity log | forever | 365 days or more |
| How many clients each API token read in an hour (counts only) | 60 days | not a setting | <!-- since 2.10.0 -->
| The server's own addresses, from its sign-ins to Microsoft | 90 days after they were last used | not a setting | <!-- since 2.10.0 -->
| Issued reports (files sent or approved for clients) | forever | 365 days or more |
| API tokens that have expired or been revoked (names, dates and last use) | 30 days | not a setting |

The settings page overrides the environment variables once saved. Trend
numbers are counts only, with no names or addresses, and are kept forever, so
run pages for cleared snapshots still show their numbers. The latest snapshot,
anything collected in the last day, open findings and accepted risks, each
client's first-scan findings (alert emails compare against them) and each
client's latest file of each issued report (month-end reporting compares
against it) are never deleted by retention. The activity log can't be set
under a year because it's the record of who changed what and signed in from
where, which security reviews and investigations look back over.

<!-- since 2.9.0 -->
A client can have its own period for everything kept about it (all of the
table except run logs, the activity log and API tokens), on its *Settings →
Defaults and overrides* page; the rest of its periods follow this page. The
daily pass applies each client's own. A change that would delete anything not
due to go already isn't saved until you've seen what would go and agreed,
whether it's for one client or for all of them. If a stored period can't be
read, nothing is deleted under it and the worker's log says so.
<!-- /since -->

<!-- since 2.10.0 -->
**Phone calls** are only ever stored as monthly totals. Those about people and
about each number are in the latest collection alone, never in older snapshots
or the daily history. A client's own totals, with no names in them, are kept
for 13 months; at a client where only one person makes calls, they still say
what that person spent. Restoring a backup keeps the shorter of its period and
today's, and deletes what has run out from the restored copy straight away.
Backups themselves keep the totals until they rotate out.
<!-- /since -->

The **daily history** keeps every collection, not one a day or a month, at a
fraction of the size of snapshots: an object is stored again only when it
changes. Measured with `scripts/scale_data.py --history` at 200 clients
(about 22,000 accounts): backfilling 40 days of snapshots took 12 minutes and
0.07 GB (the snapshots take 0.80 GB), and each night adds about 2.5 MB, so 25
months comes to about 2 GB. The command `python -m officesentry history
--dry-run` estimates it for your own data before you upgrade, and `history`
shows how far the backfill has got.

The **activity history** is each client's sign-in and directory audit logs,
kept beyond the 30 days Microsoft keeps them (7 days for audit events without
Entra ID P1). It lives in monthly files in `/data/events`, outside the
database, and a month older than its period is deleted as a whole file.
Deleting a client deletes its rows from every file.

The **activity log** (*Settings → Activity log*, admins only) records sign-ins
and every change, with the address it came from; filter it by user, action,
client and date, and download it as CSV. Failed and slowed-down sign-ins are
removed after 90 days; everything else is kept unless *Data retention* sets
a period. Failed sign-ins with
usernames that don't exist are counted per address and hour, without storing
what was typed.

## Backups

Everything is in the `officesentry-data` volume.

The worker backs the database up by itself every night at 03:30 (in
`OFFICESENTRY_TIMEZONE`) into `/data/backups`, keeping the last 7.
`OFFICESENTRY_BACKUP_CRON` in `.env` changes when (cron, as for collections, or
`off`) and `OFFICESENTRY_BACKUP_KEEP` how many it keeps. It makes its own copy
whatever else is in that folder, so a job of yours that runs the `backup`
command as well makes a second one. The worker only ever deletes copies it
made itself.

<!-- since 2.9.0 -->
*Settings → Backups* shows whether backups are working, each copy on the server
and when the next one is due. Anyone whose role includes *System* can press
**Back up now**. An Administrator can change how often it backs up, when, and
how many copies to keep; what's saved there is used instead of the two settings
in `.env`. Copies made with the button are kept beside those, the last 3 of them,
so pressing it never pushes a nightly copy out. Copies can't be downloaded in the portal, because each holds every
client's data.

The team gets a system alert when a backup fails, is late or is less than half
the size of the one before, or when the newest copy is changed or goes missing.
After an unusually small copy, the worker deletes no older ones until a copy is
its usual size again.
<!-- /since -->

To save a safe copy of the database while it's running, from the server:

```bash
docker compose exec worker python -m officesentry backup
```

That writes to `/data/backups` inside the volume and keeps the last 7
(`--keep 14` keeps more). Each copy is checked, then compressed
(`officesentry-<time>.db.gz`, a third to a half of the database's size). While
it's being made, the uncompressed copy needs room next to it: the backup
stops with a plain message if the disk is short of about one and a half
times the database's size.

Each run also brings an `events` folder next to the copies up to date: a
compressed copy of each activity history file (`/data/events`), copied again
only when it changed, so a month that's over is copied once. `restore` puts
back any history file the data folder is missing from the `events` folder next
to the backup it restores. If you back up the volume some other way, include
`/data/events`.

<!-- since 2.9.0 -->
### Signed backups

The portal and the worker share the data volume, so someone who got into the
portal could leave a file of their own in the backups folder, or change one
that's there. So the worker signs each copy it makes with a key only it has. The
signature is a small file beside the copy (`<copy>.sig`) and covers its name,
when it was made and every byte of it. The worker also keeps its own list of its
copies, where the portal can't write.

- *Settings → Backups* lists files the worker didn't make apart from its own, and
  they never count as a backup.
- `check-backup` and `restore` say whether the worker made the file. `restore`
  refuses one that was changed or isn't signed, and activity history files the
  worker didn't make aren't put back. Copies from before 2.9.0 aren't signed: if
  you know where one came from, add `--unsigned`. A signed copy isn't restored
  without the key that checks it either: put back the newest `tenant-keys.json`
  you saved first.
- The [restore drill](#restore-drill) and the off-site restore take the newest
  copy by its signature, not by the date in its name. If the off-site copy has
  none that's signed, `bash deploy/jobs.sh restore --unsigned` goes by the name.
- The backups folder has to be a folder, not a link to one: the worker saves
  nothing through a link. To keep it elsewhere, mount it there.

Run these commands with `worker`, not `web`: only the worker's container has the key.

**The key** is in `tenant-keys.json`, the worker's own key file. The worker adds it
at its first backup on 2.9.0, so **save that file again** after updating:

```bash
docker compose exec worker cat /tenant-keys/tenant-keys.json
```

Where the worker's keys come from the environment (Kubernetes, a container
manager), give the worker one as `OFFICESENTRY_BACKUP_SIGNING_KEY`, and never the
portal. `openssl rand -base64 32` makes one. Without it, backups work but aren't
signed. To change it, put the new key first and keep the old one after a comma
while there are copies signed with it. If the old one may have been stolen, leave
it out, restart the worker and run `rotate-keys --distrust-old-backups` there.

`rotate-keys --new` in the worker's container changes this key too, and goes on
accepting copies signed with the old one. If the old key may have been stolen,
add `--distrust-old-backups`. Every copy on the server from before then shows as not
made by the worker and can't be restored from the portal, so make a new backup
straight away. Cloud copies the worker both made and stored, and the safety copy
from a restore, stay: it has its own record of those. Cloud copies it knew only by
their signature can't be restored from the portal either: ones it found in the
storage after cloud backups were turned off and on again, or sent from a file put
back in the backups folder.

A signature proves who made a copy and when, not that the data in it was good:
someone who could change the live database could change what the next copy
holds. After a break-in, pick a copy from before it.
<!-- /since -->

<!-- since 2.9.0 -->
### Cloud copies

Office Sentry can send every backup to cloud storage of your own as well, set up
entirely in the portal: *Settings → Backups → Connect cloud storage*
(Administrators only). It works with Backblaze B2, Wasabi, Amazon S3, Hetzner
Object Storage and other S3-compatible storage. Use a different company from the
one that runs your server, so one account problem can't take both.

Someone who takes over a server usually goes for its backups next. So:

- **Copies are locked.** Make the bucket with *Object Lock* on, and the storage
  itself refuses to delete or change a copy for 30 days, whoever asks. Most
  providers can only turn it on when the bucket is made. Without it copies still
  go up, and the page says they aren't locked.
- **Copies are encrypted before they leave the server**, with
  [age](https://age-encryption.org). The storage provider can't read them.
- **You hold the recovery key.** Your browser makes it when you connect, and only
  its public half reaches the server. *Copy* takes the key and everything else
  you'd need on a new server as one note. Save that in your password manager.
  Nobody can recover it for you.

The page has the steps for each provider. The storage key needs to list, read,
write and delete files in that one bucket, with their versions, and to read and
set how long they're locked. When you connect, the worker stores a small locked
file, reads it back and tries to delete it, so you see at once whether it works.
From a day later each backup goes up when it's made, and once a week the worker
downloads the newest cloud copy, opens it and checks the database in it. The team
gets a system alert when any of that fails.

Someone who has the storage key can't delete or change a locked copy, but can
store files of their own beside yours. Each night the worker looks for files in
its folder that say they're backups and that it didn't store. When it finds any,
the team gets a system alert: make a new key at your provider, delete the old
one there and enter the new one under *Change*. The alert ends with the next
backup after that.

**Nothing else goes there for the first day** after storage is connected or
changed. Someone signed in as an Administrator could otherwise have every client's
data sent to storage of theirs within a minute. The page says when the first copy
goes, backups go on being made on the server meanwhile, and every Administrator is
emailed straight away, whatever alerts are switched on. If it wasn't one of you,
press **Stop cloud backups** at the top of *Settings → Backups* or in that email,
then find out who was signed in. The button in the email works without signing in,
for that one change and until copies go, and does nothing else. Anyone who can read
the alert can press it, so send security alerts only to places your Administrators
read; turning cloud backups on again needs the storage key. To send the first copy
without waiting, run this on the server. It shows where copies would go, and asks:

```bash
docker compose exec worker python -m officesentry cloud-send-now
```

**What's in a copy:** the database, the activity history and `secrets.json`,
encrypted so that only your recovery key opens it. Without that file a new server
couldn't read the stored passwords and certificates. The worker's own
`tenant-keys.json` is never in any copy: keep that apart, as in
[Signed backups](#signed-backups).

**What's kept:** every copy for 30 days, then the first of each month for a year.
Your provider charges for the space. A deleted client stays in the copies made
before until they go, and a locked copy can't be deleted sooner.

**A new recovery key** (*Make a new one* on the page) opens the copies made from a
day after you save it. If you lost the old one, copies go on meanwhile under the
old key. If somebody else may have it, say so on the page: no new copy opens with
it, and nothing goes to the cloud until the day is over. Change the storage key at
your provider too, because the copies already there still open with the old
recovery key. Keep the old key for a year yourself, for the same reason.

**The worker's own key for these copies**, which the weekly test uses, is added to
`tenant-keys.json` when you connect, so **save that file again** the day you do.
Where the worker's keys come from the environment, make one with `age-keygen` and
give the worker, never the portal, its `AGE-SECRET-KEY-1...` line as
`OFFICESENTRY_BACKUP_OPENING_KEY`. Without one, copies still go up and aren't
tested. `rotate-keys --new` in the worker's container changes this key too.

To get a copy back, see [Restoring from the cloud](#restoring-from-the-cloud).
The restic jobs under [Off-site backups](#off-site-backups) do a similar job from
the command line; you don't need both.
<!-- /since -->

<!-- since 2.10.0 -->
### A copy of the activity log

Someone who takes over the server can also change its activity log. With cloud
storage connected, you can have each entry copied there as it's written: *Settings
→ Backups → Copy of the activity log → Turn it on* (Administrators only). It's off
until you do.

- **When:** once a minute, if there's anything new, also during a lockdown. In the
  first day after the storage is connected or changed nothing goes, and then all
  of it does.
- **What:** each entry's number, time, person, action, client, address and detail.
  Anything that looks like a password, token or key is taken out first. An entry
  that counts something, such as refused sign-ins, goes when it's written and again
  when its hour is over.
- **Who can read it:** only somebody with the recovery key. This server can't.
- **How long:** with Object Lock, nobody can delete a file for 90 days. After that,
  somebody in control of this server could, because its storage key may delete. The
  worker deletes files after a year. A lifecycle rule at your provider that does the
  same also covers a server that's gone.
- **Names stay in it** for up to a year after you delete a person or a client here.
  Say so in your own privacy notice if you turn it on.

Every Administrator is told when it's turned on or off. When it's turned off, the
entries up to that one still go. They're told within a minute when entries that were
already copied were changed or are gone from the log on the server, when an entry
has a number Office Sentry never gives, and when something in the database keeps the
copy from being made. They're told within a day when the last file is gone from the
storage. The team gets a system alert when the storage couldn't be reached for three
hours. New entries wait on the server meanwhile.

**What it can't do:** someone in control of the server can stop new entries, or have
false ones sent, from then on. An entry they take out within the minute, before it's
copied, may leave no trace: if it was the newest, its number is used again. What had
gone before stays as it was.

To read it, use any computer with Docker, not a server that may have been broken
into. Have the note you saved with your recovery key to hand:

```bash
docker run -it --name activity-log ghcr.io/jackd99/officesentry:2 python -m officesentry cloud-log /data/activity-log.csv
docker cp activity-log:/data/activity-log.csv .
docker rm -v activity-log
```

It asks for each part of the note and how many days back to look, and saves one file
that opens in Excel. It says when files are missing, were replaced or don't come
from your server, and when numbers are missing because entries were gone from the log
before they could be copied. The last thing it can't know: whether more happened after the last file. If
the worker's keys or the recovery key were changed in that time, it asks for the
ones from the older note too.
<!-- /since -->

**Keep backups off the data volume.** A copy in the same volume is lost with
the volume. Give the portal and the worker a second folder on the host (or a mounted network
share) and back up into it. Create the folder for the container's user
(uid 10001):

```bash
sudo mkdir -p /srv/officesentry-backups && sudo chown 10001 /srv/officesentry-backups
```

then add a `docker-compose.override.yml` next to `docker-compose.yml`:

```yaml
services:
  web:
    volumes: ["/srv/officesentry-backups:/backups"]
  worker:
    volumes: ["/srv/officesentry-backups:/backups"]
```

and run `docker compose up -d`. To back up every night at 03:30, add this
line with `crontab -e` (change the folder):

```
30 3 * * * cd /opt/officesentry && docker compose exec -T worker python -m officesentry backup --dir /backups --keep 14
```

Each run writes how it went to `/data/backup-status.json`, wherever the copy
goes. The team gets a system alert when one fails or is overdue. The [off-site copy](#off-site-backups) and
the [restore drill](#restore-drill) record themselves in the same file:

```json
{"local":         {"ok": true,  "last_attempt": "2026-10-09T03:45:02Z", "last_success": "2026-10-09T03:45:02Z",
                   "detail": "officesentry-20261009-034500.db.gz, 412 MB", "error": ""},
 "offsite":       {"ok": false, "last_attempt": "2026-10-09T03:46:10Z", "last_success": "2026-10-08T03:46:01Z",
                   "detail": "", "error": "restic couldn't reach the bucket"},
 "restore_check": {"ok": true,  "last_attempt": "2026-10-05T04:30:00Z", "last_success": "2026-10-05T04:30:00Z",
                   "detail": "the latest off-site copy restores and opens", "error": ""}}
```

A nightly copy (`local`, `offsite`) counts as overdue after 26 hours and the
weekly restore check after 8 days. A job that has never run isn't listed and
isn't alerted on.

### Where the keys are

`secrets.json` holds the keys that decrypt two-step secrets, mail passwords
and the staff sign-in certificate. Docker keeps it in a volume of its own,
`officesentry-keys` (`/keys/secrets.json`), so the data volume and every
backup made from it hold no key: someone who gets a backup can't read the
secrets in it. An install from before 2.1.0 kept it in the data
volume; the portal moves it to `/keys` the first time it starts on this
version and logs **Moved the key file**.

**Keep a copy somewhere safe and separate from the backups**, such as your
password manager. Print it with:

```bash
docker compose exec web cat /keys/secrets.json
```

and save the line it prints. Without it the stored secrets and mail
passwords can't be decrypted after losing the server; with it, anyone holding
a backup can. It only changes when you run `rotate-keys --new`, so save it
again after that. Running without Docker, it stays in the data folder unless
`OFFICESENTRY_SECRETS_FILE` names another place.

<!-- since 2.9.0 -->
[Cloud copies](#cloud-copies) are the one exception: each has the `secrets.json`
from the same time with it, encrypted to your recovery key alone. The copies on
the server and the restic ones never do.
<!-- /since -->

#### The worker's own keys

The certificate that signs in to your clients is different from the other
secrets: whoever has its private key can read every client that approved the
app, from anywhere. Only the background worker needs it. So from 2.8.0 it's
encrypted to a key only the worker has, in a second file,
`tenant-keys.json`, in a volume only the worker is given
(`officesentry-tenant-keys`, `/tenant-keys`). Someone who breaks into the
portal, the part that faces the internet, gets none of these keys from it.

The staff sign-in app and the mail app have certificates of their own. Their
keys stay under `secrets.json`, because the portal uses them: to sign staff in,
and to send mail.

The worker makes the file the first time it starts on 2.8.0 and encrypts the
keys you already have. There's nothing to set up beyond using the release's
`docker-compose.yml`. *Settings → System status* says if the portal can still
open them. **Save a copy of this file too**, next to `secrets.json`:

```bash
docker compose exec worker cat /tenant-keys/tenant-keys.json
```

A restore needs both files. The worker won't start on a database whose
certificate keys it can't open: its log (`docker compose logs worker`) then
names the key it needs. To see how the keys are kept now:

```bash
docker compose exec worker python -m officesentry tenant-keys
```

Never give the portal this file, and never put `OFFICESENTRY_TENANT_KEYS` or
`OFFICESENTRY_TENANT_KEYS_FILE` in `.env`: both containers are given `.env`, so
the portal would have the key too. *Settings → System status* warns if the
portal can see it. If it ever could, put that right and then change the keys
([Rotating keys](#rotating-keys)).

Backups made before 2.8.0, and the `pre-upgrade-*` copy, still hold the
certificate keys encrypted with `secrets.json`. To make sure those keys can't
sign in to anything, replace the certificate once you're on 2.8.0 (*Settings →
App connection → Replace this certificate*) and remove the old one from the app
registration at its last step. The copies still hold your clients' collected
data, so protect or delete them as before.

Without Docker, the portal and the worker run as the same user, so a second file
would keep nothing from the portal. Nothing changes there: `secrets.json`
opens everything.

#### Lost keys

`tenant-keys.json` gone, with no copy? Nothing collected is lost, but the
certificates have to be replaced. With the portal running and the worker
stopped:

```bash
docker compose stop worker
docker compose run --rm --no-deps worker python -m officesentry tenant-keys --lost
```

It says which app connections are affected and changes nothing until you add
`--yes`. Then it makes each one a new certificate. Download it (*Settings → App
connection → Download .cer*), add it to the app registration in Entra
(*Certificates & secrets → Certificates → Upload certificate*), start the worker
(`docker compose up -d`) and save a copy of the new `tenant-keys.json`. Clients
don't have to approve anything again.

`secrets.json` gone as well? Mail, alert, Autotask and Microsoft sign-in
passwords and keys have to be entered or made again too, and everyone sets up
two-step sign-in again.

### Off-site backups

The nightly copies are on the same server as the data. To keep encrypted
copies somewhere else from the command line, Office Sentry uses [restic](https://restic.net) with
any S3-compatible storage: Backblaze B2, Wasabi, Cloudflare R2, Hetzner Object
Storage, AWS S3 or MinIO. Pick a provider other than the one that runs your
server, so one account problem can't take both. restic encrypts everything
before it leaves the server with a password you choose; the storage provider
only ever sees scrambled data.

Every night at 03:45 (server time) `deploy/jobs.sh` makes the database copy
(or takes the one the worker made in the last hour), then sends the backups folder to the
storage. It keeps one copy a day for two weeks, one a week for two months and
one a month for a year. Only the backups folder goes: never the live
database, and never `secrets.json`, which lives in its own volume.

Costs are small: each night sends only what's new, the night's compressed
copy (see [How much disk](#how-much-disk)). With 100 clients and
19,000 accounts the copies kept come to about 70 GB, or about 50 cents a month
at B2's published price in December 2026.

To set it up:

1. Make the storage. On Backblaze B2 (backblaze.com, free to sign up): *B2
   Cloud Storage → Buckets → Create a Bucket*, a name such as
   `yourmsp-officesentry-backups`, **Private**, encryption off (restic
   encrypts already). Note the **Endpoint** shown on the bucket, such as
   `s3.eu-central-003.backblazeb2.com`.
2. Make a key for it: *Application Keys → Add a New Application Key*, name
   `officesentry`, **allow access to** that bucket only, **Read and Write**.
   Copy the **keyID** and **applicationKey**; B2 shows the second only once.
3. Make the backup password: a long random one from your password manager (no
   `'` in it). **Save it in the password manager, next to the copy of
   `secrets.json`.** Without it the off-site copies can't be read by anyone,
   you included.
4. Put the settings in a file named `.env.backup` next to
   `docker-compose.yml`, readable only by you (`chmod 600 .env.backup`), each
   value in single quotes. The repository is `s3:https://` + the endpoint +
   `/` + the bucket name + `/officesentry`:

   ```
   RESTIC_REPOSITORY='s3:https://s3.eu-central-003.backblazeb2.com/yourmsp-officesentry-backups/officesentry'
   RESTIC_PASSWORD='the password from step 3'
   AWS_ACCESS_KEY_ID='the keyID'
   AWS_SECRET_ACCESS_KEY='the applicationKey'
   ```

5. Put `jobs.sh` in a `deploy` folder next to it: from 2.4.0 it's one of the
   release's files (`mkdir -p deploy && curl -fsSL -o deploy/jobs.sh
   https://github.com/JackD99/OfficeSentry/releases/download/v<version>/jobs.sh`,
   with the version you run); before that, copy `v2/deploy/jobs.sh` from the
   release's source. Then run `OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh schedule`
   in that folder (as a user who can run `docker`) to add the nightly and
   weekly lines to your crontab. Its log is `jobs.log` in the same folder.
6. Run `OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh now`: the first run sets up
   the storage and ends with a line like `snapshot 1a2b3c4d saved`. Then run
   it with `drill` instead of `now` ([below](#restore-drill)). When that
   passes, the backup is proven to restore.

`docker compose exec web python -m officesentry backup-status` says when the
database copy, the off-site copy and the restore check last worked. *Settings →
System status* in the portal shows the same, and the team gets a system alert
when one fails or is overdue.

To hear about a failed backup even when the whole server is down, add a free
check at [Healthchecks.io](https://healthchecks.io) (period 1 day, grace 2
hours), and add its ping address to `.env.backup` as
`BACKUP_PING_URL='https://hc-ping.com/...'`. Every nightly run pings it, or its
`/fail` address when something failed.

The password and storage keys are only in `.env.backup`, which only restic's
own container reads; the portal never sees them.

### Restore drill

A backup is only proven once it has been restored. Every Sunday at 04:30
(server time) `deploy/jobs.sh drill` checks the off-site storage, restores the
newest database copy the worker signed from it into a scratch volume, and has Office Sentry open
it read-only, run SQLite's integrity check and count the clients. It never
touches the live database, and deletes the scratch volume afterwards. The
result is the **Restore check** line in `status` and on *System status*.

To run it now: `OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh drill` in the
folder with `docker-compose.yml`. A run that passes ends with a line like:

```
OK: officesentry-20261009-034500.db.gz opens and passes SQLite's integrity check; database version 26, 12 clients, newest collection 2026-10-09 02:14
```

Read the client count and the newest collection date: they should match what
the portal shows.

<!-- since 2.10.0 -->
It also looks for missing months of activity history (sign-ins, directory changes, files and mailbox events). The
drill compares the files in the off-site storage with the list the worker made when it backed them up, without
downloading them, and `check-backup` on the server also checks that each is unchanged. The check fails, and names the
months, when one is gone. The drill also fails when the off-site copy has no activity history at all, or no list of it,
though the logs were read. When a month was already gone from the server before the backup, the line after `OK` says
*There's nothing for sign-ins for August 2026*: look for it in an older copy, unless your clients really had nothing
that month. Every restore says the same about the copy it puts back, and one from *Settings → Backups* says it before
you start.
<!-- /since -->

Once a year, rehearse the whole recovery below on a scratch server, so the
steps are known before they're needed.

Before every upgrade that changes the database, the portal also saves a copy
as `/data/backups/pre-upgrade-v<old>-to-v<new>-<time>-from-<release>.db`, where
`<release>` is the Office Sentry version that copy goes with (the last 3 are
kept). It's made before the upgrade starts, while the portal is down (see
[Updating](#updating)). It isn't compressed, so the older version you'd
go back to can always restore it. If it can't (a full disk, say), it doesn't
upgrade and says why.

**Deleted clients stay in backups.** On the server itself, a deleted client's
data is erased from the database and activity history files by the worker
within minutes; *System status* shows **Deleted clients** as needing attention
(and the team is alerted) if that fails. Backups keep everything that was in the
database when they were made. After you delete a client, its data stays
in older backups until they rotate out (nightly ones after as many as you keep;
`pre-upgrade-*` and `pre-restore-*` copies only when 3 newer ones replace
them) and in any copies you took off the server; delete those too if the
client asks for their data to be erased.

## Restoring a backup

<!-- since 2.9.0 -->
### From the portal

An Administrator restores a copy on *Settings → Backups*, with nothing to type
on the server. It works for the copies the worker made and signed, on the
server or in your [cloud storage](#cloud-copies).

1. Press **Restore** beside a copy, then **Look into it**. The worker opens the
   copy, checks it and tries the whole restore to one side, then lists what
   you'd lose (clients and accounts added, notes, sent reports and settings
   changed since) and who could see or do more than they can today. Nothing is
   changed yet.
2. Say why. **Something was lost or went wrong** keeps everyone's password,
   role and clients, and what your clients' own people see, as they are today.
   **Someone broke in** puts access back to what it was in the copy and resets
   every password, two-step sign-in, API token and auditor link, so choose a
   copy from before the break-in. Clients you've deleted since stay deleted
   unless you tick them.
3. Type `restore` and give your password. The worker makes a safety copy of
   today's data, closes Office Sentry for a few minutes (everyone sees a page
   that says so), puts the copy in place and signs everyone out. After a
   break-in, the browser you asked from is taken to choose a new password.
4. Go down the list it shows afterwards. Sign-in to Microsoft 365 is tried for
   each client, you look over who has access and who gets emails they didn't
   just before, and you choose which of the emails that came due meanwhile still
   go. Until you press **Turn them back on**, no email, alert or ticket goes
   out and nothing is deleted for being old. Clients are collected as usual.

Some things are never put back, because that would undo what you've closed
since or because the world outside moved on: the activity log, the sign-ins and
admin activity read from Microsoft, accounts you've disabled or deleted, API
tokens and auditor links you've ended, clients you've left out of AI assistants,
and your apps in Entra with their certificates. Where backups go stays as it is
too, except after a break-in, when it's the copy's. Two-step sign-in is never
required of fewer people than today, and data and backups are kept for the
longer of the copy's time and today's, client by client where one has its own. A
[lockdown](docs/if-someone-gets-in.md) stays on.

The safety copy is listed under *Before a restore* for 30 days, with **Undo**,
which restores it the same way. Everyone keeps today's password. The API, AI
assistants, auditor links and Microsoft sign-in stay off if you've turned them
off meanwhile. A client added since the copy keeps its sign-ins and admin
activity on disk for those 30 days, in case you undo.

If the restore was made because someone broke in, or you've reset every sign-in
since, the safety copy may hold what the intruder left. Undoing it then resets
every sign-in again, keeps everyone's access as it is by then, and disables the
accounts that come back with it.

If the worker stops part way, nothing is changed, the page says so, and you can
try again.

A restore doesn't start while Office Sentry is being updated, and an update
doesn't start during a restore. A copy from an older version is upgraded as
it's restored. A copy made before the keys in `secrets.json` were last changed
can't be restored here: use the steps below, with the `secrets.json` from its
time.

### From the server

When the portal won't start, nobody can sign in, or the copy isn't one the
worker made:
<!-- /since -->

1. Stop the portal and the worker (the restore refuses while the worker is
   running):

   ```bash
   docker compose stop web worker
   ```

2. Restore it, naming a file in the volume (`docker compose run --rm --no-deps
   web ls /data/backups` lists them):

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry restore /data/backups/officesentry-20261005-033000.db.gz
   ```

   A backup in the `/backups` folder, if you mounted one, restores from there
   (`restore /backups/officesentry-20261005-033000.db.gz`). A single backup file
   kept elsewhere on the host goes in first with

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'cat > /data/restore.db.gz' < officesentry-20261005-033000.db.gz
   ```

   then restore `/data/restore.db.gz`. (`docker compose cp` leaves the file
   owned by root, which the portal can't read.) The activity history only comes
   back from the `events` folder beside the backup, so restore from the backups
   folder when you have it; a file restored without it says so, and the history
   then starts again from what Microsoft still keeps (30 days). Older,
   uncompressed `.db` backups restore the same way.
   Builds of Office Sentry from before its first release (2.0.0) can't read
   `.db.gz` files: unpack one first with `gunzip -k <file>` and restore the `.db`.

   It checks that the file is a sound Office Sentry database, saves the
   database it replaces as `/data/backups/pre-restore-<time>.db.gz`, and copies
   the backup in with SQLite's backup API (no stale `-wal` or `-shm` files are
   left behind). When the database it replaces is too damaged to copy (the
   usual reason for a restore), it's moved aside whole instead, as
   `/data/backups/pre-restore-<time>-damaged.db` with its `-wal` file, and the
   restore goes ahead. If anything goes wrong it says so and names the copy
   of the old database.
<!-- since 2.9.0 -->
   Data is kept for the longer of the backup's time and what was set until now,
   and the command says when that isn't the backup's. The sign-ins and admin
   activity of clients added since the backup stay on disk for 30 days, in case
   you restore the `pre-restore` file.
<!-- /since -->
3. Put back the `secrets.json` from the same time as the backup if the keys
   changed since: with `secrets.json` in the current folder,

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'umask 077 && cat > /keys/secrets.json' < secrets.json
   ```

   A backup made on 2.8.0 or later needs the worker's `tenant-keys.json` too,
   unless it hasn't changed since ([The worker's own keys](#the-workers-own-keys)):

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   ```

   `docker compose run --rm --no-deps worker python -m officesentry check-backup <file>`
   says whether the key here opens a backup's certificate keys.

4. Start again: `docker compose up -d`. A backup from an older version is
   upgraded when the portal starts.

### Moving to a new server

Move the whole backups folder, not just a database file: its `events` folder
is the activity history.

1. On the old server, stop the worker, make a last backup and stop the portal:

   ```bash
   docker compose stop worker
   docker compose run --rm --no-deps worker python -m officesentry backup --dir /backups
   docker compose stop
   ```

   (Without a `/backups` folder, leave out `--dir /backups` and copy the backups
   out of the volume with `docker compose cp web:/data/backups ./officesentry-backups`.)
2. Copy the folder to the new server (`scp -r` or `rsync -a`), say to
   `/srv/officesentry-backups`, and give it to the container's user there:
   `sudo chown -R 10001 /srv/officesentry-backups`.
3. Copy the folder with `docker-compose.yml` from the old server to the same place on the new one (such as
   `/opt/officesentry`): `docker-compose.yml`, `Caddyfile` and `.env`, and, when you have them,
   `.env.backup`, `.env.uptime`, `docker-compose.override.yml` and `deploy/jobs.sh`. If you don't have the
   override, make the one from [Backups](#backups) that mounts the backups folder at `/backups`.
4. Start Office Sentry (`docker compose up -d`), then stop both containers and put back `secrets.json` and,
   for a backup made on 2.8.0 or later, the worker's `tenant-keys.json`, as in step 3 of
   [Restoring a backup](#restoring-a-backup). A new server needs both every time: its first start makes new
   key files, and the worker won't start on a backup its own key can't open.
5. Restore the newest backup from the folder. It says how many activity history
   files it put back:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry restore /backups/officesentry-20261005-033000.db.gz
   ```

6. Start again: `docker compose up -d`, then point your domain at the new server.
7. If the old server ran `deploy/jobs.sh`, schedule it on the new one (`OFFICESENTRY_DIR=$PWD bash
   deploy/jobs.sh schedule`), and take the lines out of the old server's crontab (`crontab -e`) so that both
   don't send copies to the same off-site storage.

### Restoring from the off-site copy

When the server is lost. You need the backup password and the saved
`secrets.json` and `tenant-keys.json` from your password manager. Tested on a fresh server with
Office Sentry's own scripts.

1. Make a new server and install as in *First start* steps 1 to 4 (without
   creating an admin), plus `.env.backup` and `deploy/jobs.sh` as in
   *Off-site backups*.
2. Open a terminal on it in that folder (such as `/opt/officesentry`).
3. Put back `secrets.json`: `nano secrets.json`, paste the saved line, save
   (Ctrl+O, Enter, Ctrl+X), then:

   ```bash
   docker compose stop web worker
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'umask 077 && cat > /keys/secrets.json' < secrets.json
   rm secrets.json
   ```

   Then the same with the worker's `tenant-keys.json`:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   rm tenant-keys.json
   ```

4. Restore the newest off-site copy and start again:

   ```bash
   OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh restore
   ```

   It fetches the newest database copy and the activity history from the
   storage, stops the portal and worker, restores them (keeping the empty
   database it replaces as `pre-restore-*`) and starts them. Sign in with your usual account. If the
   restore fails, it says why and leaves the portal and worker stopped, so
   nothing starts on a missing or half-restored database; fix the problem and
   run it again.
5. Point your domain at the new server, if you haven't yet.

The off-site copies hold every database copy of the last nights too. To
restore an older one, ask restic for a list in step 4 instead:
`docker compose --profile offsite run --rm offsite snapshots`.

<!-- since 2.9.0 -->
### Restoring from the cloud

For [cloud copies](#cloud-copies), when the server is lost. You need the note you
saved with your recovery key and a key for the storage (a new one from your
provider is fine). The saved `tenant-keys.json` saves work if you have it.

1. Make a new server and install as in *First start* steps 1 to 4 (without
   creating an admin). Open a terminal on it in that folder, such as
   `/opt/officesentry`.
2. Stop the portal and the worker:

   ```bash
   docker compose stop web worker
   ```

3. If you have it, put back the worker's `tenant-keys.json` (`nano
   tenant-keys.json`, paste the saved line, save), then:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   rm tenant-keys.json
   ```

   Without it everything comes back except the certificates that sign in to your
   clients, which you replace in step 5.
4. Fetch and restore a copy:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry cloud-restore
   ```

   It asks for each part of the note, lists the copies, and changes nothing until
   you've chosen one and it has been downloaded, opened and checked. The database
   it replaces is kept as `pre-restore-*`. The `secrets.json` from the same time
   comes back with it.
5. Without the old `tenant-keys.json`, make new certificates. It says what to do
   with them in Entra:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry tenant-keys --lost --yes
   ```

6. Start again with `docker compose up -d` and sign in with your usual account.
   Point your domain at the new server, if you haven't yet.
7. Look at *Settings → Backups*. If it says the storage key can't be opened,
   which it will without the old `tenant-keys.json`, enter the storage key again
   under *Change*. Copies the old server sent stay in the storage until you delete
   them at your provider.

**The signature check** in the note shows which copies your server really made:
someone with the storage key could put others in the bucket. It changes when you
change the worker's keys, so save the note again then (*Settings → Backups*,
*What to keep with it*). If it's lost, press Enter at that question. The copies
are then listed as unchecked, with the time each was stored.

**Without Office Sentry**, any age tool opens the files with the recovery key:
`age -d -i key.txt officesentry-....db.gz.age > backup.db.gz`.

**A known limit:** someone with the storage key can't touch a locked copy, but
can store files of their own. `cloud-restore` reads the 5,000 files stored first
and the 5,000 stored last that look like copies, so it finds yours on either
side of theirs. Past 10 million files in the bucket it can't list them at all.
Your copies are still intact then: fetch one with your provider's own tools, by
the date in its name (`officesentry-<id>/copies/officesentry-<date>-<time>.db.gz.age`),
and open it with age as above. The worker's alert about files it didn't store
comes the first night, long before that.
<!-- /since -->

## Rotating keys

If you think the encryption key may have leaked (a lost backup together with
`secrets.json`, say), replace it, then save the new `secrets.json` as in
[Where the keys are](#where-the-keys-are):

```bash
docker compose exec web python -m officesentry rotate-keys --new
docker compose restart
```

That makes a new session key and a new encryption key, re-encrypts every
stored secret with it (certificate private keys, two-step secrets, the SMTP
password, the Graph mail secret, and the alert webhook URL and signing
secret), then drops the old key. Everyone signs in again. If the database
holds an encrypted value the command doesn't recognise, it stops and changes
nothing. With keys in environment variables instead, put the new key first in
`OFFICESENTRY_ENCRYPTION_KEYS`, run `rotate-keys`, then remove the old key.

From 2.8.0, run it in the worker's container, which has both key files, and
save both again afterwards:

```bash
docker compose exec worker python -m officesentry rotate-keys --new
docker compose restart
```

That also makes a new worker key and encrypts the certificate keys with it. Run
in the portal's container it changes everything else, leaves those as they are
and says so. With the worker's keys in `OFFICESENTRY_TENANT_KEYS`, put a new one
first there, restart the worker, and remove the old one a few minutes later.

Rotating keys doesn't stop a leaked *certificate* signing in: anyone holding
its private key can until it's deleted from the app registration in Entra.
Replace it too, as described under *If a certificate or key leaks* in
`SECURITY.md` (*Settings → App connection → Replace certificate*).

Ran `rotate-keys --new` before this release? It didn't re-encrypt the alert
webhook, so enter the webhook URL and secret again under *Settings → Alerts*.
Old backups are still encrypted with the old key.

## Updating

Read the release's notes first, above all **Action required**, **New Microsoft
permissions** and **Database upgrade**. *Settings → Updates* shows them for every
release since yours (Office Sentry asks GitHub for the list of releases once a
day; nothing about your server is sent, and the page can turn it off); they're
also on the [releases](https://github.com/JackD99/OfficeSentry/releases) page and
in `CHANGELOG.md`. Skipping releases (2.0.0 straight to 2.2.0, say) is fine; read
those parts for every release in between.

Then install it with the **Update button** (below), or by hand:

1. Download the new release's `docker-compose.yml` and `Caddyfile` over your
   copies, every time you update by hand: releases change them without always saying so (2.1.0
   gave the keys their own volume, 2.2.0 gave the portal longer to start and
   hardened Caddy). Keep changes of your own in `docker-compose.override.yml`,
   which a new download doesn't touch.
2. Set the new version in `.env`: `OFFICESENTRY_VERSION=` and the release's
   number, without its `v`.
3. Run:

   ```bash
   docker compose pull
   docker compose up -d
   docker compose restart caddy
   ```

   The last line makes Caddy read the new `Caddyfile`, which it only reads when
   it starts. Running your own reverse proxy (*First start*, step 3)? Leave out
   the last line.

   Installed before the `COMPOSE_PROFILES=https` line was in *First start*, and
   started Office Sentry with `docker compose --profile https up -d`? Add
   `COMPOSE_PROFILES=https` to `.env` once (or `COMPOSE_PROFILES=https,updater`
   with the updater). Without it, these commands leave Caddy on its old container
   and settings.

The portal upgrades the database on start, before the worker starts, after
saving a `pre-upgrade-*` copy (see Backups). Data in the volume is kept. The
portal is down from `up -d` until the copy and the upgrade finish: seconds
for a small database, minutes for a large one, so update at a quiet time. The portal's health check
allows it 15 minutes to come up before Docker calls it unhealthy; if `up -d` gives up on it before the
worker starts, run `docker compose up -d` again once the portal answers. The version now
running shows in the account menu (in the Compact layout, at the foot of the menu) and at `/health`.

Updated from a release before 2.1.0? `docker compose exec web cat
/keys/secrets.json` should now print the key. If it says *No such file*, the
`docker-compose.yml` is still the old one, which keeps the key in the data
volume: download the release's and run `docker compose up -d` again. The
portal's log then says **Moved the key file**.

Updated from a release before 2.8.0? `docker compose exec worker python -m
officesentry tenant-keys` should say that the portal's key opens 0 certificate
keys. If it says *Worker's keys here: none*, the `docker-compose.yml` is still the
old one: download the release's and run `docker compose up -d` again. Then save a
copy of the worker's new key file ([The worker's own keys](#the-workers-own-keys)).

### The Update button

From 2.3.0, *Settings → Updates* can install a release for you: it checks the
release is genuine, downloads it, restarts the portal and the worker on it, and
goes back to the version you had if the new one doesn't start. It does nothing
until someone with *Install updates* (Administrators) presses **Update**, and
never installs anything by itself.

The installing is done by the **updater**, a small extra container that is off
until you turn it on. It is the only part of Office Sentry given the Docker
socket, which is as good as root on the server, and the folder with
`docker-compose.yml`; the portal never gets either, and the updater takes
nothing from the portal but the release number asked for. If your policy rules
out giving a container the Docker socket, leave it off and update by hand.

To turn it on, once:

1. In the folder with `docker-compose.yml`, add `updater` to the `COMPOSE_PROFILES` line in `.env`
   (`COMPOSE_PROFILES=https,updater`), or add `COMPOSE_PROFILES=updater` if there isn't one. Still
   starting Office Sentry with `--profile https`? Put `COMPOSE_PROFILES=https,updater` in `.env` instead,
   and leave the flag out from now on: a `--profile` on the command line overrides the line in `.env`.
2. If your `docker-compose.yml` came with a release before 2.3.0, download the one attached to the
   newest release: it has the `updater` service.
3. Run `docker compose up -d`. Within a minute *Settings → Updates* shows the updater as *Ready*.

Pressing **Update** then:

1. **Checks the release**: it's a published release of this repository on GitHub (not a draft or
   pre-release), newer than yours with the same major version, its tag is on a commit in `main`'s history,
   any `docker-compose.yml` or `Caddyfile` it changes is one you haven't edited, and there's room on the disk
   for the copy of the database an upgrade makes.
2. **Verifies its signature**: the image GitHub's registry gives for that version must carry build
   provenance signed by Office Sentry's own release workflow, naming the commit the release's tag points
   at (checked with [cosign](https://github.com/sigstore/cosign)).
3. **Downloads it** by its digest, so Docker checks every byte against what was verified.
4. **Restarts on the new version**: the `OFFICESENTRY_VERSION` line in `.env` becomes the version and
   the exact image it checked (`<version>@sha256:...`), and the old file is kept as `.env.before-update`;
   then `docker compose up -d web worker`, the same as updating by hand. The portal is down until the new
   one is up, longer while the database is upgraded (a `pre-upgrade-*` copy is made first, as always).
5. **Checks it's working**: the portal and the worker must report healthy on exactly that image.
6. **Restarts the updater** on the new version too.

The page follows along, through the portal's restart, and the activity log records who asked for what
and how it ended.

If the new version doesn't start healthy, the updater **goes back by itself**: it stops both,
puts `.env` back, restores the `pre-upgrade-*` copy when the database was upgraded (the upgraded one
stays in `backups` as a `pre-restore-*` copy), starts the old version and waits for it to be healthy.
An update cut off part way, by the server restarting, is finished or gone back the same way when the
updater starts again. If going back fails too, the page says so: follow [Rolling back an
update](#rolling-back-an-update).

<!-- since 2.9.0 -->
From 2.9.0 the updater stops the portal and the worker first, and has the new version copy and upgrade
the database while nothing else is running. It keeps a fingerprint (SHA-256) of that copy where the
portal can't write, and going back only restores a copy that still matches it. The copy's name also has 16
random letters and digits after the time. The portal is down for a few seconds longer than before, about ten
more for each 3 GB of database.

It also needs more free disk space: about three times the size of the database, which is what going back
takes at its fullest. It looks before the download and again after it, and with less it installs nothing and
says how much it needs. If the disk fills up part way through an update all the same, free some space: the
updater then goes back by itself within a few minutes.

If the page says the copy *has changed since or is gone*, the updater restored nothing and Office Sentry
stays stopped. Follow [Rolling back an update](#rolling-back-an-update), but in step 4 restore your newest
backup from before the update instead: an [off-site](#off-site-backups) one if you keep them, or else the
newest `officesentry-*.db.gz` in the backups folder.
<!-- /since -->

It won't install:

- **a new major version** (3.0.0 on 2.x): read its notes and update by hand, since a major version
  can need new files next to `docker-compose.yml`;
- **a release that changes a `docker-compose.yml` or `Caddyfile` you've edited**: update to that one by
  hand with the files attached to the release, and keep your changes in `docker-compose.override.yml`;
- **an older version**: going back is [Rolling back an update](#rolling-back-an-update);
- anything **while a backup is being restored from the app**: press Update again once it's done. If it keeps saying so and no backup is being restored, update by hand; <!-- since 2.9.0 -->
- anything on a server that **builds Office Sentry from source** (`docker-compose.build.yml`) or runs
  another image, or that doesn't run Office Sentry in Docker.

**Releases that change `docker-compose.yml` or `Caddyfile`.** The updater installs the new file
too, from 2.8.0 on. The files come from inside the
release's image, so the signature it checked covers them. A new file only replaces yours when yours is
exactly the one your version came with (line endings and the version it names aside). The updater keeps the
old one as `docker-compose.yml.before-update` or `Caddyfile.before-update`, downloads a new Caddy before
the portal goes down, and recreates or restarts Caddy, if you run it. If the new version or Caddy doesn't
start, the old files go back along with `.env`.

If you edited a file that the release changes, or kept it from an earlier release, the page says which one
and nothing is installed: update by hand once, and keep changes of your own in
`docker-compose.override.yml`. A file the release doesn't change is left as it is, edited or not. The
updater starts the portal, the worker, Caddy and itself; a release that adds another service says so under
**Action required**.

The update *to* 2.8.0 is by hand, because the updater doing it is the older one, which only changes the
image.

**What it needs to reach.** The portal's daily check asks `api.github.com`. The updater asks
`api.github.com` and `ghcr.io` (and Docker downloads from `ghcr.io` and
`pkg-containers.githubusercontent.com`, as for any update), cosign reads Sigstore's keys from
`tuf-repo-cdn.sigstore.dev`, and the first update downloads two helper images, pinned by digest:
Docker's command line (which restarts the portal and the worker) from Docker Hub
(`registry-1.docker.io`), and cosign from `ghcr.io`. Behind a proxy, `HTTPS_PROXY` and `NO_PROXY` in `.env` are used by the updater and the
signature check; Docker's own downloads use Docker's proxy settings.

**Rootless Docker**, or a socket somewhere else: set `OFFICESENTRY_DOCKER_SOCKET` in `.env` to its
path (rootless Docker's is usually `/run/user/1000/docker.sock`).

To turn it off, take `updater` out of `COMPOSE_PROFILES` and run
`docker compose --profile updater rm --stop --force updater`. Updating by hand works the same with or
without it, and a version pinned by the button (`<version>@sha256:...`) can be replaced by a plain one.

### When a release adds permissions

Some releases ask Microsoft for new read-only permissions (the notes list
them under **New Microsoft permissions**), released together so each client
approves once. After updating:

1. **Update your app, once.** *Settings → App connection* shows "Update this
   app" on each app connection that doesn't ask for them yet. Press *Update the
   app* and sign in to your own (the MSP's) tenant as a Global Administrator,
   Application Administrator or Cloud Application Administrator: Office Sentry
   adds the new permissions to its app registration and keeps everything else.
   From the command line, `docker compose run --rm worker python -m officesentry
   update-app` does the same. Or add them by hand in the Entra admin centre and
   press *I've added them*.
2. **Ask each client to approve.** *Settings → Client settings → Onboarding*
   lists the clients with new permissions to approve. Each one's *What's new*
   page has the email to send, the same approval link as before and a PDF
   saying what each new permission reads and adds. Office Sentry re-reads a
   client's permissions when they come back from Microsoft's page.

Nothing breaks in the meantime: reports that need a new permission say they're
waiting for the client's approval, and clients stay *Healthy*.

Running your own build of the `v2` folder instead (a branch, or changes of
your own)? Add `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` to
`.env`, and update with `git pull` then `docker compose up -d --build`. With
`COMPOSE_FILE` set, Docker no longer reads `docker-compose.override.yml` by
itself, so if you have one (the `/backups` folder from Backups, say), add it:
`COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml:docker-compose.override.yml`.

### Rolling back an update

The Update button does this by itself when a new version doesn't start. These are the steps by hand: for
when it couldn't, for an update made by hand, or to go back later.

Database upgrades only go forward, so going back to an older version means
going back to the database from before the upgrade. Anything collected since
the upgrade is lost. An older version started on the upgraded database
refuses to start, and its log (`docker compose logs web`) names the copy to
restore.

1. `docker compose stop web worker`
2. Going back to 2.0.0, from before the keys moved to their own volume? It
   looks for `secrets.json` in the data volume, so copy it back now, before
   2.0.0 runs any command (it would make a new key of its own):
   `docker compose run --rm --no-deps -T --entrypoint sh web -c 'cp -p /keys/secrets.json /data/secrets.json'`.
3. Go back to the version you had: set it in `.env` (`OFFICESENTRY_VERSION=2.0.0`)
   and run `docker compose pull`. After the Update button, `.env.before-update` is `.env` as it was
   before, so `cp .env.before-update .env` does the first part. Building your own? `git checkout <commit>`
   and `docker compose build`.
   If that update also replaced `docker-compose.yml` or `Caddyfile` (the Updates page's *Download it* step
   says so), put those back the same way: `cp docker-compose.yml.before-update docker-compose.yml`. After
   an update by hand, download the files attached to the release you're going back to.
4. Restore the copy taken before the upgrade. Its name ends with the version
   that made it (`-from-2.0.0`), when it was made by 2.0.0 or later:

   ```bash
   docker compose run --rm --no-deps web ls /data/backups
   docker compose run --rm --no-deps worker python -m officesentry restore /data/backups/pre-upgrade-v8-to-v9-20261005-020000-from-2.0.0.db
   ```

   Versions from before the `restore` command: stop both containers, copy the
   backup over `/data/officesentry.db`, and delete `/data/officesentry.db-wal`
   and `/data/officesentry.db-shm` before starting.
5. `docker compose up -d`

## Stopping

`docker compose down` stops everything and keeps your data. A collection in
progress is given up to two minutes to finish. Never use `down -v` unless you
mean to delete all data.

<!-- since 2.9.0 -->
### If it stopped without warning

After a power cut, a crash or a full disk, start it again and leave it. It picks up where it was within about
five minutes:

- A collection that was cut off is marked as failed and tried again about 20 minutes later.
- Findings are brought up to date, and alerts that hadn't gone out yet are sent. A Teams, Slack or webhook message
  that was going out at that very moment can arrive twice. The generic webhook's `key` is the same both times.
- Reports that were being made or sent carry on. An email that was being handed over at that moment isn't sent
  again, since it may have arrived: it shows as *Not confirmed*
  ([what to do](docs/troubleshooting.md#an-email-says-not-confirmed)).
- A clean-up of old data that was cut off is finished, and the figures worked out from it are made again.
<!-- /since -->

## Removing Office Sentry

To take Office Sentry off a server for good, along with the access it was given:

1. **Clients' tenants.** Each client's admin takes Global Reader away from the app and deletes the
   enterprise application ("Office Sentry (read-only)" unless you named it otherwise) in the Entra admin
   centre. They do the same for the sign-in app ("Office Sentry sign-in") if their people sign in to the portal
   with Microsoft.
   They also delete the audit log add-on's app if they approved it.
   [What Office Sentry reads](docs/what-office-sentry-reads.md#how-to-remove-access) has the steps to send
   them.
2. **Your own tenant.** Under *Entra admin centre → App registrations*, delete the app registrations
   Office Sentry made or you made for it: the read-only app, and the sign-in and mail apps if you have them.
   The audit log add-on's app goes too.
3. **The server.** In the folder with `docker-compose.yml`, run `docker compose down -v` (this deletes
   the database, the keys and every backup inside the volumes), take the Office Sentry lines out of the
   crontab (`crontab -e`), and delete the folder.
4. **Copies elsewhere.** Delete the off-site storage bucket, any backup folder outside the volumes
   (such as `/srv/officesentry-backups`), and the copy of `secrets.json` you saved.

## Running on Windows without Docker

Docker is the supported way to run Office Sentry. A Windows server without
Docker works too, with one difference: PDF buttons open a print-ready page
(choose **Save as PDF** in the print window) and scheduled emails go out
without PDF attachments, because WeasyPrint's Pango libraries aren't
available on Windows.

1. Install Python 3.12 from python.org. From the newest
   [release](https://github.com/JackD99/OfficeSentry/releases), download
   **Source code (zip)** and copy the `v2` folder in it to the server (say
   `C:\OfficeSentry\v2`).
2. In PowerShell, in that folder:

   ```powershell
   python -m venv .venv
   .venv\Scripts\pip install .
   ```

3. Set the settings from `.env.example` as system environment variables
   (System Properties → Environment Variables), at least
   `OFFICESENTRY_BASE_URL`, `OFFICESENTRY_TIMEZONE` and
   `OFFICESENTRY_DATA_DIR` (say `C:\OfficeSentry\data`), and
   `OFFICESENTRY_SECRETS_FILE` (say `C:\OfficeSentry\keys\secrets.json`) so
   the keys stay out of the data folder and its backups. Only the service
   account should be able to read either folder.
4. Run two services that start at boot, for example with
   [NSSM](https://nssm.cc/) or Task Scheduler ("At startup", "Run whether
   user is logged on or not"):
   - the portal: `C:\OfficeSentry\v2\.venv\Scripts\python.exe -m officesentry serve`
     (waitress, on 127.0.0.1:8000)
   - the worker: `C:\OfficeSentry\v2\.venv\Scripts\python.exe -m officesentry worker`
5. Put HTTPS in front: IIS with URL Rewrite and Application Request Routing,
   or Caddy for Windows, forwarding to `http://127.0.0.1:8000`, and set
   `OFFICESENTRY_TRUSTED_PROXIES=1`.
6. Create the first admin from the link that
   `.venv\Scripts\python.exe -m officesentry setup-link` prints.
7. Back up with a scheduled task running
   `C:\OfficeSentry\v2\.venv\Scripts\python.exe -m officesentry backup --dir D:\OfficeSentryBackups --keep 14`
   every night (a different disk from the data), and keep a copy of `secrets.json` somewhere safe, away
   from the server.

To restore, stop both services, run `.venv\Scripts\python.exe -m officesentry restore <file>` in the `v2`
folder, and start them again.

To update, read the release's notes as in [Updating](#updating), then:

1. Stop both services.
2. Download the new release's **Source code (zip)**, and replace everything in `C:\OfficeSentry\v2`
   with its `v2` folder, except the `.venv` folder.
3. In PowerShell, in `C:\OfficeSentry\v2`, run `.venv\Scripts\pip install .` again.
4. Start both services. The portal upgrades the database when it starts, after saving a `pre-upgrade-*`
   copy in the data folder's `backups`.
