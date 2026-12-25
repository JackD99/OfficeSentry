# Cloudflare

There are three ways to use Cloudflare with Office Sentry. Pick one:

- **On a cloud server?** Use [DNS only](#dns-only). It's the simplest, and the only one tested end to end.
- **On a NAS or an office server?** Use [Cloudflare Tunnel](#cloudflare-tunnel), which opens nothing on your router.
- **Want Cloudflare's firewall in front of a cloud server?** Use [Proxied](#proxied).

| | DNS only | Cloudflare Tunnel | Proxied |
|---|---|---|---|
| How it works | Cloudflare only answers DNS (grey cloud) | `cloudflared` beside the portal connects out to Cloudflare | Cloudflare's proxy sits in front of your server (orange cloud) |
| Ports open on the server | 80 and 443 | none | 443, to Cloudflare's addresses only |
| HTTPS certificate | Caddy's, from Let's Encrypt | Cloudflare's | Cloudflare's, and an Origin certificate on Caddy |
| Who may reach the portal is set in | your server's firewall | a Cloudflare Access policy | Cloudflare WAF or Access rules |
| `OFFICESENTRY_TRUSTED_PROXIES` | 1 | 1 | 2 |
| Tested | Yes | Not yet | Caddy and the portal's side, yes; Cloudflare's side, not yet |

Tunnel and Proxied send every page through Cloudflare, so with either one also do
[What Cloudflare must leave alone](#what-cloudflare-must-leave-alone).

## DNS only

In Cloudflare, open the domain, then **DNS → Records → Add record**:

- Type **A**, the name (such as `sentry`), and the server's IPv4 address.
- **Proxy status** off (grey cloud, "DNS only").

That's all. Caddy gets the certificate, and your server's firewall decides who gets in.

Don't switch the proxy on later without following [Proxied](#proxied). Every visitor would arrive from a Cloudflare
address, and your firewall would block them all.

## Cloudflare Tunnel

`cloudflared` runs next to the portal and keeps an outgoing connection to Cloudflare, which sends your visitors down it.
No ports to open, no certificate to manage, and the portal still sees each visitor's address.

1. **Create the tunnel.** In the Cloudflare dashboard: **Zero Trust → Networks → Tunnels → Create a tunnel**, type
   **Cloudflared**, named `officesentry`.
2. **Copy its token.** On the next page, it's the long text after `--token` in any of the install commands. Treat it as a
   password: anyone who has it can run your tunnel. Don't run the install command itself.
3. **Add a public hostname:** subdomain `sentry`, your domain, service type **HTTP**, URL `web:8000`.
4. **Run `cloudflared`,** in the way that matches your setup below.
5. **Check two settings** in Office Sentry. Its address is the tunnel's hostname: `OFFICESENTRY_BASE_URL` in the one-file
   stack and on Kubernetes (with `https://` in front), or `OFFICESENTRY_DOMAIN` in `.env` on your own server. And
   `OFFICESENTRY_TRUSTED_PROXIES` is 1.
6. **Try it.** The tunnel's dashboard should say **Healthy**. Open the hostname, sign in, and check that *Settings →
   Activity log* shows your own address.

**With the one-file stack** ([Portainer](portainer.md), [other managers](container-managers.md), [NAS](nas.md)), set
`COMPOSE_PROFILES=tunnel` and `CLOUDFLARE_TUNNEL_TOKEN=<the token>` in the stack's environment variables.

**On your own server** ([Running it on your own server](../../DEPLOY.md)):

1. Add `CLOUDFLARE_TUNNEL_TOKEN=<the token>` to `.env`.
2. Save this as `docker-compose.override.yml` next to `docker-compose.yml`:

   ```yaml
   services:
     cloudflared:
       image: cloudflare/cloudflared:2026.9.3@sha256:072c067d25ccbe61d46e18f0d0723255f2bb5304f7317caa95b27031520ff92c
       command: ["tunnel", "run"]
       environment:
         TUNNEL_TOKEN: ${CLOUDFLARE_TUNNEL_TOKEN:?Set CLOUDFLARE_TUNNEL_TOKEN in .env}
       depends_on: [web]
       restart: unless-stopped
       read_only: true
       cap_drop: [ALL]
       security_opt: ["no-new-privileges:true"]
   ```

3. Take `https` out of `COMPOSE_PROFILES` in `.env`, and `--profile https` out of your commands if you use it. Cloudflare
   provides HTTPS now, so Caddy isn't needed.
4. Run:

   ```bash
   docker compose up -d
   docker compose --profile https rm --stop --force caddy
   ```

5. Remove the firewall's rules for ports 80 and 443.

**On Kubernetes,** run `cloudflared` as its own Deployment, as Cloudflare's documentation describes, with the service URL
`http://officesentry.officesentry.svc.cluster.local:8000`.

### Who may reach it: Cloudflare Access

With a tunnel there's no firewall in front, so anyone can reach your sign-in page. Cloudflare Access lets you limit that.

1. **Zero Trust → Access → Applications → Add an application → Self-hosted**, for the tunnel's hostname. Give it a policy
   that allows your team: emails ending in your domain, your office addresses, or both.
2. Add a second self-hosted application with a **Bypass** policy for **Everyone**, for these paths on the same hostname.
   They have to work for people who aren't on your list:

   | Path | Who needs it |
   |---|---|
   | `/consent/callback` | a client's administrator, back from approving access on Microsoft's consent page ([Onboarding a client](../onboarding-a-client.md)) |
   | `/approval/` | whoever decides at a client, reading what they're asked to approve ([Sending the link to the client](../onboarding-a-client.md#sending-the-link-to-the-client)) <!-- since 2.20.0 --> |
   | `/static/`, `/brand.css`, `/brand/logo` | that page's styles and your logo (the same files as the sign-in page; nothing private) |
   | `/health/ready` | an uptime monitor outside your network ([Hear about problems without signing in](../../DEPLOY.md#hear-about-problems-without-signing-in)) |

<!-- since 2.21.0 -->
Then set `OFFICESENTRY_REACH=approvals` in `.env`, so clients aren't sent links they can't open.
[Keep it off the internet](private.md#what-stops-working) lists what else changes.
<!-- /since -->

**Do clients sign in to your portal?** They have to pass the Access policy too. Add their addresses to it (Access's
one-time PIN by email works for any address), or leave Access off and rely on the portal's own
[Sign-in protection](../../DEPLOY.md#sign-in-protection).

## Proxied

Cloudflare's proxy (orange cloud) sits in front of the server's Caddy, for its firewall and DDoS protection. Caddy ignores
the visitor's address that Cloudflare passes on unless you tell it otherwise, so this needs three changes to the
[server setup](../../DEPLOY.md). Using your own nginx or Traefik instead of Caddy?
[Behind a reverse proxy](../securing-the-portal.md#behind-a-reverse-proxy) says what each needs; steps 4 to 6 below are
the same.

1. **Make a certificate for the connection from Cloudflare.** In Cloudflare: **SSL/TLS → Overview**, mode **Full
   (strict)**. Then **SSL/TLS → Origin Server → Create Certificate** for your hostname. Save the two parts in the folder
   with `docker-compose.yml`, as `origin.pem` and `origin.key`, and let only root read the key:

   ```bash
   sudo chown root:root origin.pem origin.key && sudo chmod 600 origin.key
   ```

2. **Tell Caddy to trust Cloudflare's addresses.** Save this as `Caddyfile.cloudflare` in the same folder. The addresses
   are the ones Cloudflare publishes ([cloudflare.com/ips](https://www.cloudflare.com/ips/)); if they ever change, update
   the line and restart Caddy.

   ```text
   {
   	servers {
   		trusted_proxies static 173.245.48.0/20 103.21.244.0/22 103.22.200.0/22 103.31.4.0/22 141.101.64.0/18 108.162.192.0/18 190.93.240.0/20 188.114.96.0/20 197.234.240.0/22 198.41.128.0/17 162.158.0.0/15 104.16.0.0/13 104.24.0.0/14 172.64.0.0/13 131.0.72.0/22 2400:cb00::/32 2606:4700::/32 2803:f800::/32 2405:b500::/32 2405:8100::/32 2a06:98c0::/29 2c0f:f248::/32
   	}
   }

   {$SITE_ADDRESS} {
   	tls /etc/caddy/origin.pem /etc/caddy/origin.key
   	encode gzip
   	header -Server
   	reverse_proxy web:8000
   }
   ```

   Use it, with the certificate, through a `docker-compose.override.yml`:

   ```yaml
   services:
     caddy:
       volumes:
         - ./Caddyfile.cloudflare:/etc/caddy/Caddyfile:ro
         - ./origin.pem:/etc/caddy/origin.pem:ro
         - ./origin.key:/etc/caddy/origin.key:ro
   ```

3. **Say there are two proxies,** Cloudflare and Caddy. Set `OFFICESENTRY_TRUSTED_PROXIES=2` in `.env`, and run
   `docker compose up -d` (with `COMPOSE_PROFILES=https` in `.env`, as in *First start*).
4. **Turn the proxy on.** In Cloudflare, switch the DNS record to proxied (orange cloud).
5. **Close the way round it.** On the server's firewall, allow 443 from Cloudflare's addresses only (the same list), and
   close 80. Otherwise anyone who finds the server's address can skip Cloudflare.
6. **Move your allow-list to Cloudflare.** Add a **WAF custom rule** that blocks requests to the hostname from addresses
   outside your list, except the paths in the [Access](#who-may-reach-it-cloudflare-access) table above. Or use Cloudflare
   Access itself.

Sign in and check *Settings → Activity log*. Your own address means it works. Caddy's address or a Cloudflare one means
`OFFICESENTRY_TRUSTED_PROXIES` or the Caddyfile isn't in place.

## What Cloudflare must leave alone

With Tunnel or Proxied, add a **Configuration Rule** (**Rules → Configuration Rules**) for the portal's hostname that turns
off **Email Obfuscation** and **Rocket Loader**. Both add a script of Cloudflare's to pages, and the portal blocks scripts
that aren't its own. With Email Obfuscation on, addresses in reports would show as `[email protected]`.

Leave caching off for the hostname, which is Cloudflare's default for these pages, and don't add rules that rewrite the
portal's headers.

Cloudflare waits 100 seconds for an answer. The slowest PDFs take about a minute, so that's enough.
