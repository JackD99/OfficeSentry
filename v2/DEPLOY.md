# Running Office Sentry on your own server

This is the full guide to a Linux server with Docker. In a hurry? The [quick start](../README.md#quick-start) has the
same steps with less detail. Using Portainer, a NAS, Kubernetes, Azure, AWS or another cloud? Start from
[its own guide](docs/deploy/README.md).

**Already running it?**

| You want to | Go to |
|---|---|
| Update it | [Updating](docs/updating.md) |
| Back it up, or keep a copy elsewhere | [Backups](docs/backups.md) |
| Put a backup back, or move to a new server | [Restoring a backup](docs/restoring.md) |
| Save or change its keys | [The two key files](docs/keys.md) |
| Fix something | [Troubleshooting](docs/troubleshooting.md) |

Office Sentry is two containers from one image. The **portal** is the website. The **worker** collects from your clients,
sends scheduled emails and tidies old data. Everything they store is in Docker volumes on your server.

## What you need

- A Linux server or VM with at least 2 CPUs and 4 GB of RAM. That was enough for 250 clients with eight people using it
  while the night's collection ran. Disk use grows with the number of clients and users (see
  [How much disk](#how-much-disk)); page times grow mostly with the size of your biggest clients ([How fast](#how-fast)).
- A domain name for the portal, such as `sentry.yourmsp.com`. Add an A record
  for it now, pointing at the server's public address: it can take a while to
  appear.
- Ports 80 and 443 open to the server, in your cloud's firewall or your router.
- For step 6, an account in your own Microsoft 365 that can create app
  registrations: Global Administrator, Application Administrator or Cloud
  Application Administrator.

No server or domain yet? [Try it on your own computer](#try-it-on-your-own-computer) first.

### How much disk

Plan for **20 GB** for 25 clients (2,500 accounts), **60 GB** for 100 clients (19,000 accounts) and **150 GB** for 250
clients (83,000 accounts), with 7 nightly backups. With the audit log add-on, add 1 GB for every 1,000 accounts it covers.
The number of accounts matters more than the number of clients. [What size server?](docs/server-size.md) has the full
figures.

### How fast

With 100 clients, most pages open in under a second on 4 cores. The slowest are a very large client's own pages, and lists
of every row for every client. [How fast](docs/server-size.md#how-fast) has every page's time.

## First start

Running Portainer, a NAS, Kubernetes, Azure, AWS or another cloud? The [deploy guides](docs/deploy/README.md)
start from there.

Want only your team to be able to open it? Read [Keep it off the internet](docs/deploy/private.md) first: it changes a few of
these steps.

### With one command

On a new Ubuntu 24.04 server, or any Linux server that already has Docker with its Compose plugin:

```bash
curl -fsSLo install.sh https://github.com/JackD99/OfficeSentry/releases/latest/download/install.sh
sudo bash install.sh
```

It asks three things: the portal's address, your timezone, and whether administrators may install updates from inside the
portal ([what that allows](docs/updating.md#turn-it-on)). If the address isn't in DNS yet, it says which record to add and
waits. Then it does steps 1 to 5 below for you: installs Docker, downloads the release, writes `.env`, starts Office Sentry
with HTTPS and prints the link that creates your admin account.

Open the link, then **carry on from step 6**. Everything is in `/opt/officesentry`, owned by root, so put `sudo` in front of
the `docker compose` commands in these guides.

- **Cut short?** Run it again: it finishes the install and keeps your settings. It doesn't update an install.
- **Your own reverse proxy?** Add `--own-proxy`. `sudo bash install.sh --help` lists the rest.
- **Want to read it first?** Open `install.sh` between the two commands.

### Step by step

1. Install Docker, if the server doesn't have it. On Ubuntu 24.04:

   ```bash
   sudo apt update && sudo apt install -y docker.io docker-compose-v2
   sudo usermod -aG docker "$USER"
   ```

   Then sign out and in again, so you can run `docker` without `sudo`. On anything else, follow
   [Docker's own steps](https://docs.docker.com/engine/install/).
2. Make a folder on the server for Office Sentry, and download the newest
   [release](https://github.com/JackD99/OfficeSentry/releases)'s `docker-compose.yml`, `Caddyfile` and
   `env.example` into it:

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
3. Create your settings file with `cp env.example .env`, open it (`nano .env`) and change the two settings at
   the top:
   - `OFFICESENTRY_DOMAIN`: your domain alone, such as `sentry.yourmsp.com`
   - `OFFICESENTRY_TIMEZONE`: your timezone, such as `Europe/London`

   HTTPS is already switched on: Caddy, which comes with Office Sentry, gets a certificate and renews it.
   Already have a reverse proxy (nginx, Traefik)? Change `COMPOSE_PROFILES=https` to `COMPOSE_PROFILES=` and
   point the proxy at `http://127.0.0.1:8000`.
4. Start it:

   ```bash
   docker compose up -d
   ```

5. Create the first admin account. This prints a one-time link:

   ```bash
   docker compose exec web python -m officesentry setup-link
   ```

   It also checks that the link will open and, if not, says what's missing: the DNS record, a port or the
   certificate. Open the link, choose a username and password, scan the QR code with an authenticator app
   and save the recovery codes.
6. Your home page now shows **Get started**, four steps that tick themselves off:
   1. **Connect Office Sentry to Microsoft 365.** Press *Sign in to Microsoft* and enter the code it shows on
      Microsoft's page. Sign in with your own (the MSP's) admin account. Office Sentry creates its read-only app.
   2. **Add your first client.** Start with your own tenant: you can approve it yourself, and see real reports
      in minutes.
   3. **Approve it.** Press *Grant admin consent* on the client's page. [Adding a client](docs/onboarding-a-client.md)
      covers this step, and the **Global Reader** role that mailbox reports need.
   4. **The first collection** runs by itself, usually in a few minutes. Then open **Monthly review** at the top
      of the client's page: that's your first report.

   A setup guide opens on top of it and takes you through the four, for your own company or for clients you look after.
   Press **Finish later** to put it away, and **Walk me through it** to open it again.
7. Save the key that decrypts the stored passwords and secrets somewhere safe, away from the server
   and its backups, such as your password manager. `docker compose exec web cat /keys/secrets.json`
   prints it ([The two key files](docs/keys.md)). Without it, a backup can't be used on a new
   server.
   The background worker has a key file of its own, for the certificates that sign in to your clients. Save
   that one too: `docker compose exec worker cat /tenant-keys/tenant-keys.json`
   ([The two key files](docs/keys.md)).
8. Set up an off-site copy ([Keep a copy somewhere else](docs/backups.md#keep-a-copy-somewhere-else)), so that losing the server doesn't lose
   the data.
9. Open **Settings → System status → Ready for real clients** and work through its seven steps. They cover the two above,
   and the rest of what keeps your clients' data safe.

When something doesn't work, [Troubleshooting](docs/troubleshooting.md) covers the usual causes, and
[Getting help](docs/getting-help.md) says where to ask.

### Try it on your own computer

No server, domain or certificate needed, only Docker (Docker Desktop is fine on Windows or a Mac). It's the real
thing, with your own Microsoft 365, but only you can open it, and only on that computer. The
[live demo](https://demo.officesentry.co.uk) needs nothing at all.

1. Put the newest [release](https://github.com/JackD99/OfficeSentry/releases)'s `docker-compose.yml`, `Caddyfile`
   and `env.example` in a folder, and copy `env.example` to `.env`.
2. In `.env`, change `COMPOSE_PROFILES=https` to `COMPOSE_PROFILES=`, and add this line:

   ```
   OFFICESENTRY_BASE_URL=http://localhost:8000
   ```

3. In that folder, run `docker compose up -d`, then carry on from step 5 above, in Chrome, Edge or Firefox.
   Safari may not keep you signed in without HTTPS.

Approve only tenants you can approve yourself, such as your own: a link you send a client would bring them back to
their own computer. Collection only runs while the computer is on. When you move to a server, start again there:
the app made here only knows this computer's address.

## Is it working?

`docker compose ps` should show `web` and `worker` as **healthy**. If the worker stops, admins see a yellow notice at the
top of every page.

**Settings → System status** shows the whole picture, problems first: the worker, the last collection, the last backup,
disk space, the database and the app certificates, each with what to do about it.

**Settings → System status → Ready for real clients** answers a different question: would you lose anything if this server
went today, and would anybody hear of it? It has seven steps:

1. The keys are saved somewhere else.
2. A backup is kept somewhere else.
3. A backup has been tried.
4. The server's disk is encrypted.
5. A second person can get in.
6. Someone gets the warnings.
7. Something watches the server.

Office Sentry ticks what it can see for itself, and takes a tick away when that stops being true. It asks you about the
rest, and keeps who said so. It never shows a key: it gives you the command that prints it on the server. *Leave this out* is
for a step that isn't for you. Until every step is done or left out, one line on an Administrator's home page says how many
are left.

To watch the worker: `docker compose logs -f worker`

### Hear about problems without signing in

**Your team is told by itself** when the worker stops, a backup fails, the disk is over 85% full or most clients fail to
collect. It goes by email to the people under *Email reports → Your team* (once *Email delivery* is set up), and to your
Teams, Slack or webhook alert (once *Alerts* is set up). Each problem is sent when it starts, again every day it lasts,
and once when it's fixed. To turn these off: *Settings → Alerts*, "Problems with Office Sentry".

**Add a free uptime monitor too**, because nothing on the server can tell you the server itself is down. Use
**Uptime Kuma** (self-hosted, on a different machine), **UptimeRobot** or **Better Stack** (free accounts):

1. Add a monitor of type **HTTP(s)** for `https://<your domain>/health/ready`, every 5 minutes.
2. Leave "accepted status codes" at 200-299.
3. Choose how it tells you (email, phone app) and save.

That address answers **200** while Office Sentry works, and **503** when the database, the worker or the disk has a
problem. Anyone can read that much, so it's safe to give to an outside service. It never names a client.

Then say so under *Settings → System status → Ready for real clients*. A monitor that sends a token (below) is ticked there
by itself after a few hours. If it stops asking, the tick goes.

<details>
<summary>Let the monitor see why it failed</summary>

Make a monitoring token on *Settings → System status* ("Create monitoring token"). The page shows it once. Set the monitor
to send it as a header, `Authorization: Bearer <token>` (in Uptime Kuma, under **Headers**). It only works as a header,
never in the address, since addresses end up in proxy and monitor logs. To try it:

```
curl -H "Authorization: Bearer <token>" https://<your domain>/health/ready
```

With the token the address returns every check as JSON:

```json
{"ok": true, "status": "warn", "version": "2.0.0", "checked_at": "2026-10-09T17:40:00Z",
 "checks": {"worker": {"status": "ok", "summary": "Checked in 20 seconds ago", "age_seconds": 20, ...},
            "backup": {"status": "warn", "summary": "No backup for 40 hours", ...}, ...}}
```

`status` is `ok`, `warn` (needs attention; still 200) or `fail` (503). In Uptime Kuma, the **HTTP(s) - Json Query** type
with the query `status` and expected value `ok` alerts on warnings too. A monitor that can't send headers still gets the
200 or 503. Replace or remove the token on the same page.

</details>

<details>
<summary>Healthchecks.io, which works the other way round</summary>

Something on the server pings it, and it alerts when the pings stop. Add a check with a 5-minute period, then add this line
with `crontab -e` on the server (your check's ping URL):

```
*/5 * * * * curl -fsS -m 10 http://127.0.0.1:8000/health/ready >/dev/null && curl -fsS -m 10 https://hc-ping.com/<your-check-id> >/dev/null
```

It pings only while Office Sentry is ready, so you hear when the server, the portal or the worker stops.

</details>

### What a Generic JSON alert holds

With *Generic JSON* chosen under *Settings → Alerts*, each alert is a `POST` with a body like this one:

```json
{
  "event": "findings.new",
  "title": "Contoso Ltd: 1 new finding",
  "text": "Office Sentry found 1 new or returning issue.",
  "url": "https://portal.example.com/tenants/12",
  "severity": "critical",
  "key": "findings.new:12:5d41402abc4b2a76",
  "resolves": false,
  "sent_at": "2027-01-14T03:12:09Z",
  "tenant": {
    "id": 12,
    "name": "Contoso Ltd",
    "tenant_ref": "contoso.onmicrosoft.com",
    "url": "https://portal.example.com/tenants/12"
  },
  "findings": [
    {
      "id": 4821,
      "check": "admin_mfa",
      "check_title": "Every admin has MFA registered",
      "problem": "Admins haven't set up MFA",
      "severity": "critical",
      "subject": "ann@contoso.com",
      "detail": "Global Administrator with no MFA method registered.",
      "first_seen": "2027-01-14T03:11:52Z",
      "reopened": false
    }
  ],
  "findings_total": 1,
  "findings_more": 0
}
```

| `event` | When | What else it carries |
|---|---|---|
| `findings.new` | A check found something new | `findings`, as above |
| `collection.failed` | A data source couldn't be collected | `collector`, `run_id` and `error` |
| `collection.recovered` | It works again | `collector` and `run_id` |
| `activity.changes` | Somebody made a change you asked to hear about | `changes`: who, what, when and from where |

- **`key`** is the same each time an alert is about the same problem, and when one is sent twice. **`resolves`** is true when
  the alert says that problem is over, so a ticket tool can close what the same `key` opened.
- **`problem`** says what's wrong, for a list people read. **`check_title`** is the same check's good name, how things
  should be, and stays as it was.
- **`tenant`** is `null` when the alert is about Office Sentry itself, such as a failed backup. Those events start `system.`, and
  the test message from *Settings → Alerts* is `test`.
- An alert lists 100 items at most. `findings_total` says how many there are, and `findings_more` how many aren't shown.
  For `activity.changes` they're `changes_total` and `changes_more`.
- Names and details come from your clients' Microsoft 365, where anyone may have written them. Treat them as text, not as
  HTML or a command.
- New events and fields can be added, so let your receiver ignore what it doesn't know. Answer with a 2xx
  within 10 seconds.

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

**Microsoft sign-in.** Your staff can sign in with their Microsoft account instead of a password and code
([Staff sign-in](docs/staff-sign-in.md)), and so can your clients' people, from their own company's tenant
([Client sign-in](docs/client-sign-in.md)). The rest of this section is about passwords.

**Two-step sign-in** is required for everyone on a new install, client accounts included. An install that was already in
use before October 2026 keeps requiring it for staff only. *Settings → Users* shows the current policy. To require it for clients
too, tell them first, then set `OFFICESENTRY_REQUIRE_MFA=all` in `.env` and restart: they set it up at their next sign-in.
`staff` and `off` are the other values, and the variable always wins over the install's default.

**Wrong passwords never lock an account**, so nobody can keep you out just by knowing your username. Instead, Office Sentry
slows down where they come from:

| What happens, within 15 minutes | What Office Sentry does |
|---|---|
| 5 wrong passwords for one username from one address | That address waits until the oldest is 15 minutes old. The same person signing in from anywhere else isn't affected |
| 20 wrong passwords from one address, any usernames | That address waits too |
| 10 wrong passwords for one username from anywhere | Addresses that haven't signed in to that account in 90 days get one try at a time, 5 seconds apart, doubling for each further 10 failures up to 5 minutes. Addresses the person has used before are never slowed |
| 5 wrong two-step codes | That account's two-step step locks for 15 minutes. Reaching it needs the right password, so change the password |
| 5 wrong passwords where a signed-in browser is asked again | That browser is signed out. The account isn't locked, so a stolen session can't keep its owner out |

Usernames that don't exist are limited exactly like real ones. An admin can clear an account's limits under
*Settings → Users → (user) → Unlock now*. Attempts are kept for two days, and successful ones for 90, to recognise
addresses.

**Behind a reverse proxy, set `OFFICESENTRY_TRUSTED_PROXIES`** in `.env` to the number of proxies you have: 1 for the Caddy
that comes with Office Sentry or a proxy of your own. At `0`, everyone appears to come from the proxy and shares its limits,
and the portal logs a warning. Don't set it higher than the number you really have, or visitors could choose their own
address.

**Locked out by a lockdown?** Whoever has a shell on the server can lift it without signing in:
`docker compose exec web python -m officesentry lockdown --off`.

**Closed the page after *Reset every sign-in*?** Nobody's old password works, so make a new Administrator with
`docker compose exec web python -m officesentry create-admin NAME` (a name no account has), sign in as it and set your own
account's password. [If someone gets in](docs/if-someone-gets-in.md) has the rest of what to do when someone may have got
in.

**Microsoft sign-in broken, and passwords off?** Turn passwords back on from the server:
`docker compose exec web python -m officesentry staff-sign-in --passwords on`.

## Clients in GCC High, DoD or China

The same install reaches these clouds. Each one needs its own app registration, made in that cloud, and its own app
connection in Office Sentry:

1. On **App connection**, open *Create an app for another Microsoft cloud*, choose the cloud and sign in. Or run
   `docker compose run --rm worker python -m officesentry create-app --cloud gcc_high --tenant <your GCC High tenant>`
   (or `dod`, `china`).
2. If you filter outbound traffic, allow HTTPS to that cloud:

   | Cloud | Addresses |
   |---|---|
   | GCC High | `login.microsoftonline.us`, `graph.microsoft.us`, `outlook.office365.us` |
   | DoD | `login.microsoftonline.us`, `dod-graph.microsoft.us`, `webmail.apps.mil` |
   | China | `login.chinacloudapi.cn`, `microsoftgraph.chinacloudapi.cn`, `partner.outlook.cn` |

   The audit log add-on also reads `manage.office365.us` (GCC High) or `manage.protection.apps.mil` (DoD).
   Data protection reports read Microsoft Purview at `ps.compliance.protection.office365.us` (GCC High), `compliance.dod.microsoft.com` (DoD) or `ps.compliance.protection.partner.outlook.cn` (China), or an address that ends with one of those.
   The Defender app reads `api-gov.securitycenter.microsoft.us` (GCC High and DoD).

[National clouds](README.md#national-clouds-gcc-high-dod-china) explains choosing the cloud for a client, and what
Microsoft doesn't offer in each.

## When things run

Every client is collected at 02:00 every night. To change that, set these in `.env` and run `docker compose up -d`:

| Setting | Default | What it does |
|---|---|---|
| `OFFICESENTRY_COLLECT_CRON` | `0 2 * * *` | When every client is collected, as cron (minute hour day month weekday). |
| `OFFICESENTRY_TIMEZONE` | `UTC` | The timezone for the collection time and for emailed reports. |
| `OFFICESENTRY_MAX_AGE_HOURS` | `12` | A collection is skipped if it already ran this recently (say, by hand that evening). Before a scheduled email goes out, anything older than this is collected again first, so the report is fresh. |
| `OFFICESENTRY_WORKER_CONCURRENCY` | `4` | How many clients are collected at once. Each client still runs one data source at a time. With many clients, raise it (8 suits about 200) so the night's collection finishes before morning. |

**A documentation tool or PSA on your own network.** Office Sentry only calls services at public addresses. If yours has an
internal one, name its host in `.env`, with a comma between two: `OFFICESENTRY_PRIVATE_SERVICES=hudu.yourmsp.local`. It still
needs https with a certificate the worker trusts.

Some cron examples: `0 2 * * 1-5` is weeknights only, and `30 1,13 * * *` is twice a day, at 01:30 and 13:30.

**Through the day.** Admin changes, risky users, risk detections, Defender alerts and Microsoft's own outages are also
read about every 15 minutes, and so are new sign-ins for clients with Entra ID P1.
*Settings → Data collection* turns that off for all clients, and a client can have its own choice
([How often clients are read](docs/how-often-clients-are-read.md)).

**What goes first.** "Run now", a client's first collection and the refresh before an emailed report go ahead of the
nightly queue.

**When a data source fails.** If waiting may fix it (Microsoft busy, throttling or out of reach, or the worker restarted
mid-run), it's tried again about 20 minutes later, and once more two hours after that. Its *Data collection* page says
when, and an alert waits for the last try. If someone has to fix it first (a permission, a licence, the certificate), it's
tried again the next night.

**Times on pages, in emails and in client reports** use `OFFICESENTRY_TIMEZONE` too, until an admin picks another zone, or
a date style, under *Settings → Branding*, *Dates and times*.

## How long data is kept

Set this under *Settings → Data retention*. The page says what each period covers and roughly how much the next pass would
delete. The worker applies it once a day, and every change goes in the activity log.

| Data | Default | Can be set to |
|---|---|---|
| Snapshots (every user, mailbox, device and policy from a run) | the last run of each of the last **30 days** (`OFFICESENTRY_KEEP_DAILY`) and of the last **12 months** (`OFFICESENTRY_KEEP_MONTHLY`) | any number of days and months, or every month forever |
| Daily history (each collected object, stored once per version, so any day can be rebuilt) | **25 months** (each data source's latest collection is always kept) | 1 to 1,200 months, or forever |
| Sign-in detail (accounts, IP addresses, countries and cities from the sign-in logs) | as long as its snapshot: about 13 months | 30 days or more |
| Activity history: every sign-in | **180 days** | 30 days to 10 years |
| Activity history: daily sign-in summaries | **25 months** | 1 to 120 months, or forever |
| Activity history: directory audit events | **7 years** | 1 year or more, or forever |
| Activity history: files and mailbox events (the audit log add-on) | **2 years** | 6 months to 7 years, or forever |
| Phone call totals per person and per number, by month | **3 months**, counting this one | 2 to 13 months |
| Names in the months recorded in Seats to bill | **25 months** | 2 months to 10 years, or forever |
| Distributors' bills: the lines read from each one, never the file | **25 months**, counting this one | 3 months to 10 years, or forever |
| Resolved findings | forever | 30 days or more after they were resolved |
| Earlier times a finding was open, before it came back | the same period as resolved findings, from the day each closed | with resolved findings |
| Secure Score controls that changed each day | the same period as the daily history | with the daily history |
| Run log info lines (warnings and errors always stay) | 90 days | 7 days or more, or forever |
| Activity log | forever | 365 days or more |
| How many clients each API token read in an hour (counts only) | 60 days | not a setting |
| The server's own addresses, from its sign-ins to Microsoft | 90 days after they were last used | not a setting |
| Issued reports (files sent or approved for clients) | forever | 365 days or more |
| API tokens that have expired or been revoked (names, dates and last use) | 30 days | not a setting |

The settings page overrides the environment variables once saved.

**One client can have its own periods**, on its *Settings → Defaults and overrides* page, for everything kept about it (all
of the table except run logs, the activity log and API tokens). The rest of its periods follow this page. A change that
would delete anything not due to go already isn't saved until you've seen what would go and agreed, whether it's for one
client or for all of them. If a stored period can't be read, nothing is deleted under it and the worker's log says so.

**Never deleted by these settings:**

- the latest snapshot, and anything collected in the last day;
- open findings, accepted risks, and each client's first-scan findings, which alert emails compare against;
- each client's latest file of each issued report, which month-end reporting compares against;
- trend numbers, which are counts only, with no names or addresses.

**Deleted data stays in backups** until they rotate out ([Deleted clients stay in
backups](docs/backups.md#deleted-clients-stay-in-backups)). In the database file, deleted rows are overwritten where that
costs no extra work for the disk (`secure_delete = FAST`).

### What each kind of history is

- **Daily history** keeps every collection, not one a day or a month, at a fraction of the size of snapshots, because an
  object is stored again only when it changes. At 200 clients (about 22,000 accounts), each night adds about 2.5 MB, so 25
  months comes to about 2 GB. Updating from a version without it fills it from your snapshots: 40 days of them took 12
  minutes and 0.07 GB. `python -m officesentry history --dry-run` estimates it for your own data, and `history` shows how
  far it has got.
<!-- since 2.28.0 -->
- **A few long lists aren't in the daily history**, because no report needs them for a day in between. Some are only ever in
  the client's latest collection, such as each known weakness on its devices, and the daily pass takes them out of older
  snapshots. Others stay in snapshots for as long as those are kept, such as each library's files by kind and age. A
  report opened for a day whose list has gone says there's no data for it, not that there was nothing.
<!-- /since -->
- **Activity history** is each client's sign-in and directory audit logs, kept beyond the 30 days Microsoft keeps them (7
  days for audit events without Entra ID P1). It's in monthly files in `/data/events`, outside the database, and a month
  older than its period is deleted as a whole file. Deleting a client deletes its rows from every file.
- **The activity log** (*Settings → Activity log*, admins only) records sign-ins to Office Sentry and every change, with the
  address it came from. Filter it by user, action, client and date, and download it as CSV. Failed and slowed-down sign-ins
  go after 90 days. Failed sign-ins with usernames that don't exist are counted per address and hour, without storing what
  was typed. It can't be set under a year, because security reviews and investigations look back over it.
- **Phone calls** are only ever stored as monthly totals. Those about people and about each number are in the latest
  collection alone, never in older snapshots or the daily history. A client's own totals, with no names in them, are kept
  for 13 months; where only one person makes calls, they still say what that person spent. Restoring a backup keeps the
  shorter of its period and today's, and deletes what has run out straight away. Backups themselves keep the totals until
  they rotate out.

## Backups

The worker backs everything up at 03:30 every night and keeps the last 7 copies, on the same server. **Save the two key
files and send a copy somewhere else too**: [Backups](docs/backups.md) has the steps.

### Where the keys are

In two files, `secrets.json` and `tenant-keys.json`, each in a volume of its own. **A backup is no use on a new server
without them.** [The two key files](docs/keys.md) has the commands to print and save them, and covers
[the worker's own keys](docs/keys.md#the-workers-own-keys) and [lost keys](docs/keys.md#lost-keys).

### Off-site backups

Encrypted copies in storage of your own, sent every night by a job on the server: [Off-site
backups](docs/backups.md#off-site-backups). Every Sunday the job also checks that the newest copy restores: [Restore
drill](docs/backups.md#restore-drill).

### Cloud copies

The same idea, set up in the portal and locked so that nobody can delete them: [Cloud
copies](docs/backups.md#cloud-copies).

### Signed backups

The worker signs each copy, so a file someone else left in the backups folder isn't restored by mistake: [Signed
backups](docs/backups.md#signed-backups).

### A copy of the activity log

Each entry can be copied to your cloud storage as it's written, so somebody who takes over the server can't take back what
has gone. It's off until you turn it on: [A copy of the activity log](docs/backups.md#a-copy-of-the-activity-log) says how,
and how to read it.

## Restoring a backup

[Restoring a backup](docs/restoring.md) starts with which steps you need. Straight to them:

- [On the server you have](docs/restoring.md#from-the-server)
- <a id="moving-to-a-new-server"></a>[Moving to a new server](docs/restoring.md#moving-to-a-new-server)
- <a id="restoring-from-the-off-site-copy"></a>[Restoring from the off-site copy](docs/restoring.md#restoring-from-the-off-site-copy)
- <a id="from-the-portal"></a>[From the portal](docs/restoring.md#from-the-portal)
- <a id="restoring-from-the-cloud"></a>[Restoring from the cloud](docs/restoring.md#restoring-from-the-cloud)

Restoring from the off-site copy, and the job says the backups aren't signed by this worker, or that it has no key to check
them? Put back the `tenant-keys.json` you saved, or see [Signed backups](docs/backups.md#signed-backups) to restore one
anyway.

## Rotating keys

If a key may have leaked: `docker compose exec worker python -m officesentry rotate-keys --new`, then
`docker compose restart`. Everyone signs in again, and you save both key files again. Read
[Rotating keys](docs/keys.md#rotating-keys) first: it doesn't stop a leaked certificate.

## Updating

Read the release's notes, then press **Update** or run three commands: [Updating](docs/updating.md) has the steps.

### The Update button

It checks the release is genuine, installs it, and goes back by itself if the new version doesn't start. It's off until you
turn it on: [The Update button](docs/updating.md#the-update-button).

### When a release adds permissions

Update your app once, then ask each client to approve. Nothing breaks until they do:
[When a release adds permissions](docs/updating.md#when-a-release-adds-permissions).

### Rolling back an update

The Update button does this by itself. By hand: [Rolling back an update](docs/updating.md#rolling-back-an-update).

## Stopping

`docker compose down` stops everything and keeps your data. A collection in progress is given up to two minutes to finish.

**Never use `down -v`** unless you mean to delete all data, keys and backups in the volumes.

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
   (such as `/srv/officesentry-backups`), and the copies of the key files you saved.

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

To update, read the release's notes as in [Updating](docs/updating.md), then:

1. Stop both services.
2. Download the new release's **Source code (zip)**, and replace everything in `C:\OfficeSentry\v2`
   with its `v2` folder, except the `.venv` folder.
3. In PowerShell, in `C:\OfficeSentry\v2`, run `.venv\Scripts\pip install .` again.
4. Start both services. The portal upgrades the database when it starts, after saving a `pre-upgrade-*`
   copy in the data folder's `backups`.
