<!-- since 2.21.0 -->
# Keep it off the internet

Office Sentry shows every client's weak spots, so it's fair to ask why it should be on the internet at all. **It doesn't
have to be.** Reading your clients, sending reports, alerts and updates all go *out* from the server. Nothing at Microsoft
ever connects to it.

What you give up is whatever somebody outside your network would open. [What stops working](#what-stops-working) is the
whole list.

## Pick a way

| | Who can open it | Good for | Tested |
|---|---|---|---|
| [1. Tailscale](#1-tailscale) | People signed in to your Tailscale network | A small team that works from anywhere. The quickest: no ports, DNS or certificate to look after | Not yet with a Tailscale account |
| [2. Your own network or VPN](#2-your-own-network-or-vpn) | Anyone on your office network or VPN | An MSP that already has a VPN, or a server in the office | Caddy and the portal, yes. Getting a certificate through a real DNS provider, not yet |
| [3. A public server that only answers you](#3-a-public-server-that-only-answers-you) | Your addresses. Everyone else gets the few pages clients need to approve | A cloud server you already have, and the smoothest approvals for clients | Yes, with a test certificate instead of Let's Encrypt's |

**Already use Cloudflare?** [Cloudflare Tunnel with Access](cloudflare.md#who-may-reach-it-cloudflare-access) does the same
job as the third way. Set `OFFICESENTRY_REACH=approvals` with it.

**Already running Office Sentry?** Ways 2 and 3 keep the address you have, so nothing changes for clients who have approved.
Way 1 changes the address: afterwards, add the new one to your Microsoft apps
([how](../troubleshooting.md#aadsts50011-on-the-consent-page)).

Whichever you pick, start from [First start](../../DEPLOY.md#first-start), and change the steps below as you go.

## 1. Tailscale

[Tailscale](https://tailscale.com) puts your team's computers and the server on a private network of their own. Its *Serve*
feature gives the portal an `https://` address, with a real certificate, that only that network can open.

1. In Tailscale's admin console, open **DNS**. Turn on **MagicDNS** and **HTTPS Certificates**.

   Tailscale's certificates are listed publicly, with the server's name in them. Call the server something dull, such as
   `reports`, not after a client.
2. [Install Tailscale](https://tailscale.com/download/linux) on the server and sign in with `sudo tailscale up`.
3. In the console's **Machines** list, open the server's menu and choose **Disable key expiry**. Otherwise the server drops off
   your network after 180 days, until somebody signs it in again.
4. Find the server's full name with `tailscale status --json | grep -m1 DNSName`. It looks like `reports.tail1234.ts.net`
   (leave off the last full stop).
5. In `.env`, set:

   ```
   COMPOSE_PROFILES=
   OFFICESENTRY_BASE_URL=https://reports.tail1234.ts.net
   OFFICESENTRY_TRUSTED_PROXIES=1
   OFFICESENTRY_REACH=private
   ```

   Keep `updater` in `COMPOSE_PROFILES` if you use the Update button. Caddy isn't needed.
6. Start Office Sentry, then share it with your Tailscale network:

   ```bash
   docker compose up -d
   sudo tailscale serve --bg 8000
   ```

   It carries on after a restart. `tailscale serve status` shows it, and `sudo tailscale serve reset` turns it off.
7. Moving from the built-in HTTPS? Run `docker compose --profile https rm --stop --force caddy`, and close ports 80 and 443 in
   your firewall.

**Don't use Tailscale *Funnel*.** It looks much the same and opens the portal to the whole internet.

Everyone your Tailscale access rules allow to reach the server gets the sign-in page. Limit it to your team there.

## 2. Your own network or VPN

The server has an address that only works on your network or over your VPN, such as `10.20.0.5`, and Caddy serves the portal
there. Any VPN will do.

**The name.** Point it at the private address in your own DNS, the one your VPN hands out. A public DNS record works too, but it
tells anyone who looks it up your internal address, and some routers refuse public names that point inside.

**The certificate.** Browsers need one they trust, and Let's Encrypt can't reach a private server to check it. Two ways round:

- **[Let Caddy prove it through DNS](#a-certificate-through-dns)**. Renews by itself. Your domain's DNS has to be at a provider
  Caddy has a module for.
- **[Bring your own](#your-own-certificate)**, from a company you buy from or from your own certificate authority.

### A certificate through DNS

This is for Cloudflare's DNS. Caddy has [modules for many others](https://github.com/caddy-dns): change the module's name and
the `dns` line.

1. In Cloudflare, make an API token with **Zone → Zone → Read** and **Zone → DNS → Edit**, for this domain only. It can change that
   domain's DNS, so treat it as a password.
2. Add `OFFICESENTRY_REACH=private` to `.env`. Put the token in a file of its own beside it, `.env.caddy`, so only Caddy is
   given it, then run `chmod 600 .env.caddy`:

   ```
   ACME_DNS_TOKEN=<the token>
   ```

3. Save this beside `docker-compose.yml` as `Caddyfile.private`:

   ```text
   {$SITE_ADDRESS} {
   	tls {
   		dns cloudflare {env.ACME_DNS_TOKEN}
   		resolvers 1.1.1.1
   	}
   	encode gzip
   	header -Server
   	reverse_proxy web:8000
   }
   ```

4. Save this as `docker-compose.override.yml`. It builds Caddy with the module in it:

   ```yaml
   services:
     caddy:
       image: officesentry-caddy:local
       build:
         dockerfile_inline: |
           FROM caddy:2-builder AS builder
           RUN xcaddy build --with github.com/caddy-dns/cloudflare
           FROM caddy:2
           COPY --from=builder /usr/bin/caddy /usr/bin/caddy
       env_file: .env.caddy
       volumes:
         - ./Caddyfile.private:/etc/caddy/Caddyfile:ro
   ```

5. Run `docker compose up -d --build`. `docker compose logs caddy` says when the certificate arrives.

You keep this Caddy up to date yourself. Every month or so, run `docker compose build --pull --no-cache caddy && docker
compose up -d`.

### Your own certificate

1. Put two files beside `docker-compose.yml`: `portal.pem`, the certificate followed by any intermediate ones, and `portal.key`,
   its private key. Let only root read the key: `sudo chown root:root portal.key && sudo chmod 600 portal.key`.
2. Add `OFFICESENTRY_REACH=private` to `.env`.
3. Save this as `Caddyfile.private`:

   ```text
   {$SITE_ADDRESS} {
   	tls /etc/caddy/portal.pem /etc/caddy/portal.key
   	encode gzip
   	header -Server
   	reverse_proxy web:8000
   }
   ```

4. Save this as `docker-compose.override.yml`, then run `docker compose up -d`:

   ```yaml
   services:
     caddy:
       volumes:
         - ./Caddyfile.private:/etc/caddy/Caddyfile:ro
         - ./portal.pem:/etc/caddy/portal.pem:ro
         - ./portal.key:/etc/caddy/portal.key:ro
   ```

From your own certificate authority? Every computer and phone your team uses has to trust it.

**Put its end date in your calendar.** Nothing renews this one. Replace the two files, then run `docker compose restart caddy`.

### If the server has a public address too

Caddy listens on every address the server has. Close ports 80 and 443 in the firewall *in front of* the server (your cloud's or
your router's). A firewall on the server itself, such as `ufw`, doesn't stop Docker's ports.

Or have Caddy listen on the private address only, by adding this under `caddy:` in `docker-compose.override.yml`:

```yaml
    ports: !override
      - "10.20.0.5:80:80"
      - "10.20.0.5:443:443"
```

## 3. A public server that only answers you

The server stays on the internet. Caddy opens the portal for the addresses you list, gives everyone else the few pages a client
needs to approve, and answers *Not found* to anything else.

**You need** a fixed public address for your office, or a VPN whose traffic leaves from one.

1. Add these to `.env`, with your own addresses and a space between two:

   ```
   OFFICESENTRY_REACH=approvals
   OFFICESENTRY_PORTAL_IPS=203.0.113.10 198.51.100.0/28
   ```

2. Save this beside `docker-compose.yml` as `Caddyfile.private`:

   ```text
   {$SITE_ADDRESS} {
   	encode gzip
   	header -Server

   	# Your own addresses: everything.
   	@us remote_ip {$PORTAL_ALLOWED_IPS}
   	handle @us {
   		reverse_proxy web:8000
   	}

   	# Everyone else: the pages a client needs to approve, to read only, and never as somebody signed in.
   	@approvals {
   		method GET HEAD
   		vars_regexp {path} ^/(consent/callback|brand\.css|brand/logo|approval/[A-Za-z0-9_-][A-Za-z0-9._-]*|static(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+)$
   	}
   	handle @approvals {
   		request_header -Cookie
   		request_header -Authorization
   		reverse_proxy web:8000
   	}

   	handle {
   		respond "Not found" 404
   	}
   }
   ```

3. Save this as `docker-compose.override.yml`, then run `docker compose up -d`:

   ```yaml
   services:
     caddy:
       environment:
         PORTAL_ALLOWED_IPS: ${OFFICESENTRY_PORTAL_IPS:?Set OFFICESENTRY_PORTAL_IPS in .env}
       volumes:
         - ./Caddyfile.private:/etc/caddy/Caddyfile:ro
   ```

4. Leave ports 80 and 443 open to everyone. Let's Encrypt needs port 80 to renew the certificate, and clients need 443.

**Don't list private ranges** such as `172.16.0.0/12` or Caddy's `private_ranges`. Docker can make a visitor from the internet
look like one of those, above all over IPv6. List only addresses you know are yours.

**What a stranger can still open:**

| Path | What it is |
|---|---|
| `/consent/callback` | The thank-you page a client's administrator comes back to. It needs a signed link, and records nothing by itself |
| `/approval/` | The page whoever decides at a client reads first, on a signed address |
| `/static/`, `/brand.css`, `/brand/logo` | Styles, icons and your logo. Nothing private |

<details>
<summary>Let auditor links or an uptime monitor through as well</summary>

Add to the end of the list in brackets on the `vars_regexp` line, just before the last `)`:

- **Auditor links:** `|shared(/[A-Za-z0-9_-][A-Za-z0-9._-]*)+`. Anyone who has a link can then open that one pack.
- **An uptime monitor:** `|health/ready`. It says only whether Office Sentry is working.

Then run `docker compose restart caddy`.

</details>

**Clients sign in to your portal?** That needs the whole portal, so it can't be let through on its own. Add their addresses to
the list, or leave the portal open and rely on [Sign-in protection](../../DEPLOY.md#sign-in-protection).

## Check it

1. **As yourself.** Open the address on a computer that should get in, and sign in. *Settings → Activity log* should show that
   computer's address, not the server's.
2. **As a stranger.** On a phone, turn off Wi-Fi and any VPN, and open the address. The sign-in page mustn't open. Nothing on the
   server can test this for you.
3. **From the server.** Open *Settings → Who can reach it* and press **Check now**. It says where the name points, whether the
   portal opens and whether each service it needs answers.

### What `OFFICESENTRY_REACH` does

It opens and closes nothing. It tells Office Sentry how you've set things up, so it stops sending clients to pages they can't
open.

| Value | Means | What changes |
|---|---|---|
| `private` | Only your network can open it | The messages and PDFs asking a client to approve say their browser won't open the last page, and that this is expected. Report emails that go to a client have no links to the portal |
| `approvals` | Your network, plus the approval pages | Report emails that go to a client have no links to the portal |
| `internet` | Anyone can open it | Nothing |

Left out, everything is sent as if anyone could open it.

## What stops working

| | Ways 1 and 2 | Way 3 |
|---|---|---|
| Collecting overnight and through the day | Works | Works |
| Emailed reports, alerts in Teams or Slack | Works | Works |
| Tickets and documentation tools | Works | Works |
| Updates, cloud copies of backups | Works | Works |
| Your team signing in, with a password or Microsoft | Works, on your network | Works, from your addresses |
| **Clients approving** | Works, with a dead page at the end ([below](#when-a-client-approves)) | Works |
| **The page a client reads before approving** | The PDF instead | Works |
| **Links in emails to your team** | Open on your network | Open from your addresses |
| **Clients signing in** | No. Email them reports instead | No, unless you list their address |
| **Auditor links** | No. Send the PDF | Only if you let them through |
| **AI assistants in the cloud**, such as the Claude app and Copilot Studio | No. Claude Code and VS Code work, on your network | No, unless you [let them reach `/mcp`](../mcp.md#let-claude-reach-your-portal). Claude Code and VS Code work |
| **An uptime monitor on the internet** | No. Run one inside, or use [Healthchecks.io](../../DEPLOY.md#hear-about-problems-without-signing-in) the other way round | Only if you let it through |

### When a client approves

The client approves on Microsoft's page, and Microsoft saves it there. Then Microsoft sends their browser back to your portal,
which won't open for them. The approval still counts.

With `OFFICESENTRY_REACH=private` the message you send them says to expect that. **Press *Mark as sent*** once you've sent it:
Office Sentry then signs in every hour to see whether they've approved, and starts the first collection by itself. *Check now*
looks straight away.

Approving for a client yourself, on your own network, works as it always does.

## What the server must reach

Nothing here connects *in*. If you filter outgoing traffic, allow HTTPS (port 443) to:

| For | Addresses |
|---|---|
| Signing in to Microsoft | `login.microsoftonline.com` |
| Most reports | `graph.microsoft.com` |
| Mailboxes and mail flow | `outlook.office365.com` |
| SharePoint permissions | `*.sharepoint.com` |
| Data protection reports | `*.ps.compliance.protection.outlook.com` and `ps.compliance.protection.outlook.com` |
| The audit log add-on, if you use it | `manage.office.com` |
| The Defender app, if you use it | `api.security.microsoft.com` |
| Azure reports, if you use them | `management.azure.com` |
| Updates | [What it needs to reach](../updating.md#what-it-needs-to-reach) |
| The certificate, ways 2 and 3 | Let's Encrypt (`acme-v02.api.letsencrypt.org`), and your DNS provider's API in way 2 |
| Email | Your mail server, on the port it uses. Sending through Microsoft 365 uses `graph.microsoft.com` |
| Alerts, tickets and cloud backups | Whichever services you've connected |

It also needs DNS: checks on a client's domains look up public records. Clients in GCC High, DoD or China use
[other addresses](../../DEPLOY.md#clients-in-gcc-high-dod-or-china).

A firewall that opens HTTPS traffic to inspect it breaks these. Leave Microsoft's addresses out of the inspection.
<!-- /since -->
