# The website and public demo

The project's own Hetzner server runs three things side by side:

| Address (example) | What | Who can open it |
|---|---|---|
| `reports.yourmsp.example` | the private portal, with real tenants | only the addresses in the `PORTAL_ALLOWED_IPS` secret |
| `officesentry.co.uk` | the website: the project page and the docs ([`website/`](../../../website/README.md)) | everyone |
| `demo.officesentry.co.uk` | the public demo: a fictional MSP with 32 clients, read-only | everyone |

The Deploy workflow sets all three up (`.github/workflows/deploy.yml`). Nothing here is needed to run
Office Sentry yourself; it's how the project shows itself.

## How the demo is kept apart from the portal

- **Its own container, network and data.** The demo is a separate service (`demo` in `compose.yml`) on its
  own Docker network, which only Caddy shares with it, so it can't reach the portal. It doesn't read `.env`,
  has no volume and never sees the portal's database, `secrets.json` or keys.
- **No way out.** That network is internal: the demo can't reach the internet at all, so it can't send email,
  call Microsoft or post to a webhook, whatever a visitor tries. It has no worker either, so nothing is ever
  scheduled, collected or sent. Its mail, alert and Autotask settings are made up
  (`scripts/demo_settings.py`): every address is under `.example`, which nobody can register, and every
  secret is random and thrown away with the night's data.
- **Fictional data in memory.** At every start, `demo.sh` makes a fictional MSP's clients with
  `scripts/demo_data.py --public` (`scripts/demo_msp.py`) in a memory-only folder: 32 clients of different
  sizes, licences and grades with a year of history, and one still waiting for its approval. That takes a
  minute or two, so the demo answers a little after a deploy, not at once. From 04:00 UTC it makes a new set
  beside the old one and then swaps them, which takes a few seconds: whatever visitors did is gone and the
  dates are current again. If the new set can't be made, the old one stays until the next night.
- **Read-only, and never an admin.** With `OFFICESENTRY_PUBLIC_DEMO=1` and a database made by
  `--public`, every visitor is the `demo` analyst without signing in, and anything other than reading is
  refused by the server with a plain message (`officesentry/web/public_demo.py`). Visitors get no
  server-side session, so the client group and the layout, colour and light or dark a visitor picks (on
  the My account page, as in a real portal) are kept in their own browser's cookie. Both switches are needed,
  so the setting alone does nothing to a real portal, and an admin account called `demo` signs nobody in.
- **Settings to look at, not to use.** Visitors can open the settings pages an Administrator sees
  (clients, users and roles, branding, email, alerts, ticketing, the API, AI assistants, backups, system
  status, Something's wrong, updates and the rest) and a client's own defaults and overrides, filled with
  the fictional MSP's settings. The `demo` account still holds none of that: the pages
  are a fixed list (`SETTINGS_PAGES`), each only reads, and the extra access lasts for one request that
  reads one of them. Saving, sending, testing, connecting and every download on those pages are refused
  like any other change. A new settings page stays shut until it's added to the list. What the pages say
  about the server itself (system status, the support page's figures, disk space, the log folder, its
  backups, who can reach it, who can lock it down) is made up too, never read from the machine. The support
  package, certificates, consent links, the recovery key and sheet, restoring a backup and the steps for a
  break-in can't be opened. The activity log shows only what the demo was made with, never what visitors did.
- **Tours.** The first page offers three tours that follow a real job (Monday morning, a client meeting, a month end) and
  a short one for someone checking it's safe. They only lead to pages a visitor can open anyway, and which stop someone
  is at stays in their own browser's cookie (`officesentry/web/demo_tours.py`).
- **What a client sees.** One stop shows a client's own portal, with the same checks as *See as this client*. It only
  takes access away: one client, reading only, until the visitor moves on or leaves the tour. The cookie names the
  stop, never the client, and nothing is stored on the server.
- **Limits.** The demo gets at most one CPU and 1 GB of memory, so a busy demo can't starve the portal or
  its worker. It works on six pages and two PDFs at a time. The rest wait in Caddy, which forgets a request
  whose sender has left and, after 15 seconds (60 for a PDF), answers with a short "The demo is busy" page.
  Somebody who stops reading an answer half-way doesn't keep a place.
  Each address may open about 120 pages at once and two more every second (`demo_visitors.py`), so one
  visitor going through everything doesn't keep the others out. It can't collect (its tenants aren't real)
  and sends no email.
- **Kept out of search engines.** Every page says `noindex`, `robots.txt` asks crawlers to stay away, and
  those that say what they are get a refusal: its filters and dates make more addresses than a crawler can
  finish. The website stays open to them.

It is the same machine, though, so a flaw that let someone break out of the demo's container would reach
the server. Moving the demo to a server of its own later is a matter of running this compose file there.

## Turning it on

The steps for the project's server, in order. Each takes a minute or two.

1. **DNS.** Point each name at the server's IPv4 address with an **A** record (proxy off, "DNS only", if
   the domain is on Cloudflare): the portal's name (such as `reports` under your company's own domain), the website's
   (`@` and `www` under `officesentry.co.uk`) and the demo's (`demo` under `officesentry.co.uk`).
2. **GitHub variables** (the repository's *Settings → Secrets and variables → Actions → Variables*):
   - `OFFICESENTRY_WEBSITE_DOMAIN`: `officesentry.co.uk`
   - `OFFICESENTRY_DEMO_DOMAIN`: `demo.officesentry.co.uk`, and `DEMO_ENABLED`: `true`
   - `OFFICESENTRY_WEBSITE_CONTACT` (optional): where interested MSPs get in touch, an email address or an
     `https://` link. The website shows "Get in touch" and "Ask for early access" with it. On
     officesentry.co.uk it's `hello@officesentry.co.uk` unless this is set.
3. **GitHub secrets** (same page, *Secrets* tab): `OFFICESENTRY_DOMAIN`, the portal's name
   (`reports.yourmsp.example`), a secret so it stays out of the public run logs, and `PORTAL_ALLOWED_IPS`,
   the addresses that may open the portal, separated by commas (`203.0.113.7, 198.51.100.0/24`). Someone
   whose address isn't on that list gets a bare "Not found" on every page. If that's you, a VPN or iCloud Private Relay is
   probably giving you another address: turn it off for the portal, or add the address you have now and deploy. Without
   `PORTAL_ALLOWED_IPS` anyone can reach the portal's sign-in page (two-step sign-in still protects it). The old `DEMO_PASSWORD` secret isn't used any more;
   delete it.
4. **Microsoft Entra**, only if the portal's name changed: in the Entra admin centre, *App registrations →*
   your Office Sentry app *→ Authentication*, add the redirect URI
   `https://reports.yourmsp.example/consent/callback` (Web). Without it, consent links for new clients
   fail with `AADSTS50011`.
5. **Deploy**: *Actions → Deploy → Run workflow*, action **deploy**.
6. **Hetzner firewall**: in the Hetzner console, *Firewalls →* the server's firewall *→ Inbound rules*, let
   **TCP 80** and **TCP 443** in from **Any IPv4** and **Any IPv6**. Leave SSH (22) closed; the workflow
   opens it for itself.
7. Run the Deploy workflow once more with action **restart**, so Caddy gets the new certificates straight
   away, then open the three addresses.

## Letting an AI assistant in

With `PORTAL_ALLOWED_IPS` set, an assistant that connects from its provider's servers, such as Claude on the
web or Microsoft Copilot Studio, is turned away with everyone else. To let one reach the
[MCP server](../../docs/mcp.md), and nothing else:

1. Find the addresses the provider connects from. Anthropic publishes
   [Claude's](https://platform.claude.com/docs/en/api/ip-addresses).
2. Add them as the repository **variable** `ASSISTANT_ALLOWED_IPS`, separated by spaces, commas or new lines
   (`203.0.113.0/24 198.51.100.0/24`). If the list holds an address of your own, make it a **secret** of the
   same name instead, so it stays out of the public run logs. A secret wins when both are set.
3. Run *Actions → Deploy → Run workflow*, action **deploy**.

From one of those addresses the portal's name then answers `POST /mcp` and nothing else. Caddy rewrites the
request to exactly that path with no query, drops any cookie, and answers every other path and method with
the same 404 a stranger gets, so the sign-in page, the pages and the API stay closed to it. Deploy stops,
before it changes anything, on an entry that isn't an address or a range, or that covers the whole internet.

A provider's addresses are shared by all its customers, so this isn't what keeps a stranger out of your
data: the assistant's token is, with AI assistants turned on in *Settings → AI assistants* and the clients
ticked there. Leave the variable empty to close it again. Assistants that run on your own computers, such
as Claude Code or VS Code, connect from addresses already in `PORTAL_ALLOWED_IPS` and need none of this.

## Keeping them up to date

Nothing changes on the server by itself: merges to `main` don't deploy, so they use no Actions minutes
here.

| Deploy action | Website | Demo | Portal |
|---|---|---|---|
| **deploy** (a branch, or a release tag such as `v2.2.0`) | updated | rebuilt from that code | updated |
| **website-and-demo** | updated | rebuilt from that code | stays |

With the `AUTO_DEPLOY` variable set to `true`, every merge whose tests pass runs **deploy** on `main`.

The demo builds from its own copy of the code (`/opt/officesentry/demo-src`), so it can run newer code than
the portal; the Caddy setup and this compose file come from the portal's copy, so a change to them reaches
the server with the next portal deploy. The portal's settings files (`.env`, `.env.backup` with the off-site
backup password, `.env.uptime`) are never copied there.

To turn the demo off, set `DEMO_ENABLED` to `false` and deploy. To take the website down, delete the
`OFFICESENTRY_WEBSITE_DOMAIN` variable and deploy.

## Files

| File | |
|---|---|
| `compose.yml` | added to the portal's compose files on this server: the demo service, and Caddy's site list and website folder |
| `Caddyfile` | Caddy's sites: the portal (allow-listed), the website and the demo |
| `demo_visitors.py` | the portal as the demo runs it: with a limit on how much one visitor can use |
| `Dockerfile`, `demo.sh` | the demo image: the portal's image (built from the same code) plus the fictional data maker, and its start script |
| `build-demo.sh` | builds that image on the server from its own copy of the code; `deploy/start.sh demo` then restarts the demo alone |

To try the demo on your own computer without Docker:

```bash
cd v2
python scripts/demo_data.py --data-dir /tmp/os-public --public
OFFICESENTRY_DATA_DIR=/tmp/os-public OFFICESENTRY_PUBLIC_DEMO=1 OFFICESENTRY_INSECURE_COOKIES=1 \
  OFFICESENTRY_REQUIRE_MFA=off python -m officesentry web
```
