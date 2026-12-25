# Securing the portal

Office Sentry holds the certificate that reads every client, so the portal is the thing to protect. **Treat its server like
a domain controller:** only the people who run it get a shell, and nothing else runs on it.

Most of the protection is on from the start. Your part is the checklist below.

Found a vulnerability, or want the security model? See [SECURITY.md](../../SECURITY.md).
Think someone has got in? Go to [If someone gets in](if-someone-gets-in.md).

## What you have to do

When you set it up:

- **HTTPS only.** Use the Caddy that comes with Office Sentry, or [your own reverse proxy](#behind-a-reverse-proxy).
  Signing in over plain HTTP doesn't work, by design. `OFFICESENTRY_INSECURE_COOKIES=1` is for development on a laptop and
  nothing else.
- **Say how many proxies are in front**, with `OFFICESENTRY_TRUSTED_PROXIES`: 1 for the bundled Caddy or one proxy of
  your own. At `0`, every visitor appears to come from the proxy and shares its sign-in limits. Never set it higher than the
  number you really have, or visitors could pick their own address.
- **Open only ports 80 and 443** in the firewall, and SSH from your own addresses. The portal's own port 8000 only answers
  on the server itself. Don't change that to put a proxy on another host without a private network between them.
<!-- since 2.21.0 -->
- **Decide whether it needs to be on the internet at all.** Most of it works from behind your VPN
  ([Keep it off the internet](deploy/private.md)).
<!-- /since -->
- **Save both key files** in your password manager, apart from the backups ([The two key files](keys.md)). Never give
  `tenant-keys.json` to the portal's container.
- **Keep an encrypted copy of the backups off the server**, and check that it restores ([Backups](backups.md)).
- **[Hear about problems](../DEPLOY.md#hear-about-problems-without-signing-in)** by email or in Teams or Slack, and add an
  uptime monitor.
- **Work through *Settings → System status → Ready for real clients***, which checks what it can of this list. <!-- since 2.19.0 -->

From then on:

- **Update.** A line under *Security* in a release's notes means update soon. The image is rebuilt with current base
  packages on every release ([Updating](updating.md)).
- **Give out the least access** ([below](#giving-out-the-least-access)), and remove accounts the day someone leaves.
  Disabling one ends their sessions at once.
- **Look at who is left out of emails.** Each time a scheduled email or alert goes, Office Sentry leaves out an address whose
  account is disabled, deleted or can't open everything in it. *Email reports* and *Today* list them. *Keep sending* is for a
  leaver's mailbox that somebody else reads now: it needs *Settings*, asks for your password and goes in the activity log.
  It goes by the username and the Microsoft sign-in name, so nothing here can tell who reads a shared mailbox.
- **Look at that list soon after updating to 2.14.0, and check the contacts for leavers yourself.** An email that has already
  gone isn't sent later to somebody you give access or keep on. Accounts deleted before the update are found by username
  only, so a leaver who signed in as `sam` still gets emails at `sam@example.com` until you remove the address.
- **Look at the activity log** now and then. *Settings → Activity log*, filtered by action, shows failed sign-ins, refused
  pages (someone opening a client they haven't been granted) and stale form tokens. Office Sentry tells you about signs of a
  break-in and its own problems, but not about failed sign-ins ([If someone gets in](if-someone-gets-in.md)).
- **Look at *Settings → Backups* after anything odd.** A copy marked *Changed* or *Gone*, or a file you don't recognise in
  the backups folder, can mean somebody got into the server.

## Giving out the least access

Pick the smallest role that does the job. *Settings → Roles* describes each one.

| Role | Which clients it sees |
|---|---|
| Administrator, Team leader | Every client |
| Second line, First line, Account manager, Auditor | Only the clients and client groups granted to them, unless *Every client* is ticked on their user page |
| Client viewer | Their own organisation only |

- **For one person**, add or take away single capabilities with *Customise* on their user page, rather than giving them a
  bigger role. Taking away always wins.
- **For someone who looks after several clients**, grant a client group rather than every client.
  When a client leaves the group, the portal says whose address is still one of its email contacts.

**Limited roles stay limited.** A custom role that sees only some clients can still manage clients, users or the activity
log, but only within those clients. Its holders don't see other clients' names, accounts or activity, and can't change
client groups or a role held by someone who sees or does more. *Settings*, *System status* and *Install updates* cover
every client, so they only work for someone who sees every client.

**A report area taken away stays away.** Someone who can't open a report area on a client can't schedule it by email,
download it from the report history or see it in a custom report. The home pages leave it out of their counts, and *What
changed* leaves out its changes (and findings, without *Security findings and reviews*). Every report email opens with the
client's security summary, so setting up, changing or previewing one needs *Security findings and reviews* on that client.
Pages don't link to what someone can't open: it shows as its name, and a button they can't use isn't shown.

Open findings also stay off the page of each person, mailbox, group and site, the lists of them and their downloads,
for someone without *Security findings and reviews* on that client. The page says so, whether there are any or not.

**Keep phone calls to those who need them.** *Phone calls* shows what each person's calls cost, so it's a capability apart
from the other reports. Administrator, Team leader and Account manager have it to start with; Second line, First line and
Auditor don't, and neither does a role you made. *Settings → Data retention* sets how long totals per person are kept and
whether phone numbers show in full; the activity log notes when either changes.

**Keep what you charge to those who bill.** *Seats to bill* shows what each client agreed to pay for, so seeing it and
changing it are two capabilities of their own. Administrator, Team leader and Account manager have both to start with. No
client role can be given either ([Seats to bill](seats-to-bill.md)).

<!-- since 2.19.0 -->
The same two open and save [Renewals to prepare](renewals.md), which shows what a client's licences cost.
<!-- /since -->

<!-- since 2.24.0 -->
They open and save a client's [Year plan](year-plan.md) too, which shows what it costs by your own prices.
<!-- /since -->

<!-- since 2.18.0 -->
**Keep what you pay to fewer still.** *Distributors' bills* shows your cost prices for every client, so only administrators
have it until you give it to another role, and it only works for someone who sees every client
([Distributors' bills](distributor-bills.md)).
<!-- /since -->

## Behind a reverse proxy

The portal expects a proxy in front of it that ends TLS and passes two headers:
`X-Forwarded-For` with the visitor's address and `X-Forwarded-Proto` with
`https`. With `OFFICESENTRY_TRUSTED_PROXIES=1` the portal trusts the last hop
of those headers and ignores anything the visitor put there themselves.
If you use the [read-only API](api.md), the proxy must also pass the `Authorization` header on, as each of the ones
below does unless you tell it not to.
The portal always runs at the root of its address, so it never takes a path
prefix from `X-Forwarded-Prefix`.

**Caddy** (the bundled `Caddyfile`, started by `COMPOSE_PROFILES=https` in
`.env`) does all of this by itself, including the certificate. Nothing to
configure beyond `OFFICESENTRY_DOMAIN` in `.env`.

**nginx**:

```nginx
server {
    listen 443 ssl;
    http2 on;
    server_name sentry.yourmsp.com;
    ssl_certificate     /etc/letsencrypt/live/sentry.yourmsp.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/sentry.yourmsp.com/privkey.pem;
    server_tokens off;
    client_max_body_size 2m;

    location / {
        proxy_pass http://127.0.0.1:8000;
        proxy_set_header Host              $host;
        proxy_set_header X-Forwarded-For   $remote_addr;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_read_timeout 120s;   # a long PDF can take a minute
    }
}
server {
    listen 80;
    server_name sentry.yourmsp.com;
    return 301 https://$host$request_uri;
}
```

Use `$remote_addr`, not `$proxy_add_x_forwarded_for`: the portal only wants the
address the proxy itself saw, and appending to a header the visitor sent lets
them choose what's logged.

**Traefik** passes both headers by default. Set `forwardedHeaders.insecure`
off (the default) and `trustedIPs` only to proxies you run, and give the
router a `websecure` entry point with a certificate resolver. No middleware is
needed for the headers.

**Cloudflare or another CDN in front of your proxy.** Each of these proxies
replaces the address the CDN passes on with the CDN's own, so every visitor
would look like the CDN until the proxy is told to trust the CDN's published
address ranges:

- **Caddy:** a `trusted_proxies static <ranges>` line in the Caddyfile's global
  `servers` block, and `OFFICESENTRY_TRUSTED_PROXIES=2` (the CDN, then Caddy).
  [Cloudflare](deploy/cloudflare.md#proxied) has the whole Caddyfile.
- **nginx:** the real IP module, so `$remote_addr` above becomes the visitor's
  address: `set_real_ip_from <range>;` once per range, `real_ip_header
  X-Forwarded-For;` and `real_ip_recursive on;`. `OFFICESENTRY_TRUSTED_PROXIES`
  stays 1.
- **Traefik:** the ranges in the entry point's `forwardedHeaders.trustedIPs`,
  and `OFFICESENTRY_TRUSTED_PROXIES=2`.

Then make the firewall accept 443 from the CDN's addresses only, or anyone
who finds the server's address can skip the CDN. The portal sets its own
security headers and `Cache-Control: no-store`, so leave the CDN's caching
and header rewriting off for this host; on Cloudflare, also Email Obfuscation
and Rocket Loader ([What Cloudflare must leave
alone](deploy/cloudflare.md#what-cloudflare-must-leave-alone)). A Cloudflare
Tunnel connects to the portal directly and needs none of this: 1 is right
there ([Cloudflare Tunnel](deploy/cloudflare.md#cloudflare-tunnel)).

**Checking it worked.** Sign in, then look at *Settings → Activity log*: the
sign-in's address should be yours, not `127.0.0.1` or the proxy's. The portal
also logs a warning the first time a forwarded header arrives while
`OFFICESENTRY_TRUSTED_PROXIES` is `0`. In the browser's developer tools, the response
should carry `Strict-Transport-Security`; if it doesn't, the proxy isn't
passing `X-Forwarded-Proto: https` and the portal thinks it's on plain HTTP.

## Without Docker

[Running on Windows without Docker](../DEPLOY.md#running-on-windows-without-docker)
covers the service. The same rules apply: a reverse proxy with TLS in front,
`OFFICESENTRY_TRUSTED_PROXIES` set, the data folder and `secrets.json`
readable by the service account only, and the port the portal listens on
reachable from the proxy alone.

## What it does by itself

The defaults are the secure ones. Nothing here needs switching on.

| | What |
|---|---|
| Sign-in | Passwords hashed with scrypt; 12 characters at least, and the 20,000 most common long passwords, the username and the product name are refused. Two-step codes from an authenticator app, required for everyone on a new install. Wrong passwords slow down the address they come from, never lock the account ([Sign-in protection](../DEPLOY.md#sign-in-protection)). Once an admin sets it up, staff can sign in with Microsoft instead, under your own Conditional Access and MFA ([Staff sign-in with Microsoft](staff-sign-in.md)), and so can your clients' people, from their own company's tenant only ([Client sign-in with Microsoft](client-sign-in.md)). |
| Sessions | Kept on the server: the cookie holds a random token. Two hours idle and eight in total, ended on sign-out and on any change to the account. `__Host-` cookie, HttpOnly, SameSite, Secure over HTTPS. |
| Who sees what | Every page and download checks on the server what the signed-in person's role and capabilities allow, and on which clients. Clients see their own organisation only. Certificates, private keys and the encryption key can't be downloaded by anyone. |
| Signs of a break-in | Every Administrator with an address, and the alert webhook, hear about a sign-in from a new address, a new Administrator, a changed alert address, unusual downloads and more. *Settings → Something's wrong* shuts out an account, cuts off a client or locks Office Sentry down ([If someone gets in](if-someone-gets-in.md)). |
| Downloads | After downloads about 25 clients in an hour, the next one asks for the password and code again. After 300 files in an hour they stop for that person, and Administrators are told. *Settings → Alerts* changes both ([Download limits](if-someone-gets-in.md#download-limits)). |
| Its own Microsoft app | Each night it checks in every client that nobody else can sign in, or did sign in, as Office Sentry's app ([Your own Microsoft app](if-someone-gets-in.md#your-own-microsoft-app)). |
| Confirm it's you | The changes an intruder would want ask for the password and code again, so a stolen browser session can't make them. |
| Forms | Every form and autosave carries an anti-forgery token. A missing or stale one is refused, explained, and counted in the activity log. |
| Browser headers | A nonce-based Content-Security-Policy with no external scripts, styles or fonts, HSTS over HTTPS, `X-Frame-Options: DENY`, nosniff, `Referrer-Policy: same-origin`, a Permissions-Policy, cross-origin opener and resource policies of `same-origin`, `X-Permitted-Cross-Domain-Policies: none`, and `Cache-Control: no-store` on every page and download. |
| Uploads | Requests over 1 MB are refused, which covers the only uploads: a logo and a tenant list to import. |
| Activity log | Every sign-in, refused page, change and download, with the address it came from. Admins read and export it under *Settings → Activity log*. |
| Secrets | The session key and the encryption key for two-step secrets, mail credentials and the staff sign-in certificate are generated into `secrets.json` (mode `0600`) in a volume of its own, apart from the data and its backups. |
| Certificate keys | The private keys that sign in to your clients are encrypted to a key only the background worker has, in a volume the portal isn't given. Someone who breaks into the portal can't take them. This is in Docker and Kubernetes; without Docker the portal and worker share one user, so it doesn't apply. |
| Error pages | The portal's own pages, with no stack traces, versions or server names. |
| Containers | The portal and worker run read-only, as a non-root user, with every Linux capability dropped, `no-new-privileges` and a process limit. The compose file binds the portal to `127.0.0.1` only. |
| Logs | The access log records the path, status and timing of each request, never the query string or the referer. |
| What's typed in a search box | Goes to the portal in the page's address, and can be a person's name. It's left out of the access log. A reverse proxy's own log can still have it: the included Caddy keeps no access log, but it logs the full address of a request that fails while the portal is down or restarting. If you use a proxy of your own, have it leave out the query string, or treat its logs as private. | <!-- since 2.22.0 -->
| Auditor link addresses | Left out of the access log, which says `[os_link removed]` instead. A reverse proxy's own log can still have them: the included Caddy logs the full address of a request that fails while the portal is down or restarting. Treat those logs as private until the links end. |
| PDFs | Rendered on the server from the app's own templates, with a fetcher that loads only the app's static files: no other files, no network. |
| Microsoft 365 | Read-only Graph permissions and `Get-` Exchange cmdlets only; the certificate's private key never leaves the server. [What Office Sentry reads](what-office-sentry-reads.md) lists every permission. Emailing reports through Microsoft 365 uses a separate app in your own tenant, with `Mail.Send` only. |
| Restoring a backup | For Administrators only. It asks for the password and code again, is in the activity log, which a restore never rewinds, and every Administrator is emailed ([Restoring a backup](restoring.md)). |
| Audit log add-on | A second app with one permission, `ActivityFeed.Read`, that only clients you ask approve. Its only calls that aren't reads start and stop that client's activity feed. |
| Defender app | A second app with four permissions to read Defender for Endpoint, that only clients you ask approve. It can't change anything. |
