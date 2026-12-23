# Portainer

Run Office Sentry as a Portainer stack: paste one file, set a few variables, deploy.

> **Tested:** the stack file, with Docker Compose 5.6. Portainer's own screens: not yet. The steps follow
> Portainer CE 2.2x; if a screen differs, please
> [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## What you need

- **Portainer managing a standalone Docker machine** (CE or Business; local socket or the Portainer Agent), on
  Linux, with 2 CPUs and 4 GB of memory free. Swarm [isn't supported](README.md#not-supported-and-why), and
  Kubernetes has [its own guide](kubernetes.md).
- **A domain name** for the portal, such as `sentry.yourmsp.com`.
- **A way to get HTTPS**, one of:
  - the stack's own Caddy, if nothing else on the machine uses ports 80 and 443
  - a proxy you already run, such as Nginx Proxy Manager or Traefik
  - [Cloudflare Tunnel](cloudflare.md#cloudflare-tunnel), which opens no ports

## 1. Create the stack

1. In Portainer, pick the environment, then **Stacks → Add stack**.
2. **Name:** `officesentry`.
3. **Build method: Web editor.** Paste the whole of
   [`v2/deploy/stack/compose.yaml`](../../deploy/stack/compose.yaml). On GitHub, open it and use **Copy raw file**.
   Don't change anything in it; your settings go in the next step.

Would you rather Portainer fetched the file? Choose **Repository** instead, with URL
`https://github.com/JackD99/OfficeSentry`, reference `refs/heads/main` and compose path
`v2/deploy/stack/compose.yaml`. `OFFICESENTRY_VERSION` still decides which release you run.

## 2. Set its environment variables

Under **Environment variables**, switch to **Advanced mode** and paste this with your own values:

```text
OFFICESENTRY_VERSION=2.8.0
OFFICESENTRY_BASE_URL=https://sentry.yourmsp.com
OFFICESENTRY_TIMEZONE=Europe/London
```

`OFFICESENTRY_VERSION` is the [release](https://github.com/JackD99/OfficeSentry/releases) to run. An exact one is
safest.

Then add the lines for how you get HTTPS:

| HTTPS from | Add |
|---|---|
| The stack's own Caddy (ports 80 and 443 free, your domain pointing here) | `COMPOSE_PROFILES=https` and `OFFICESENTRY_DOMAIN=sentry.yourmsp.com` |
| [Cloudflare Tunnel](cloudflare.md#cloudflare-tunnel) | `COMPOSE_PROFILES=tunnel` and `CLOUDFLARE_TUNNEL_TOKEN=<the tunnel's token>` |
| A proxy you already run | nothing here; see [Behind your own proxy](#behind-your-own-proxy) |

Anyone who can edit the stack in Portainer can read these variables, so limit who can.

Need another setting from [`.env.example`](../../.env.example)? Add a line for it under `x-settings` at the top of
the stack, in the same pattern as the lines there, then set it here.

## 3. Deploy and create the first admin

1. Press **Deploy the stack**. The portal starts first, then the worker, in a minute or two. **Containers** shows
   both as *healthy*.
2. Open **Containers → officesentry-web-1 → Logs** and find the line starting **No admin account yet**. Open its
   link.
3. Choose a username and password, scan the QR code with an authenticator app, and save the recovery codes.
4. Carry on from step 6 of [First start](../../DEPLOY.md#first-start). The **Get started** checklist on your home
   page walks you through the app connection and your first client.

**Can't find the link?** Open **Console** on the same container, **Connect** with `/bin/sh`, and run
`python -m officesentry setup-link`.

**Set `COMPOSE_PROFILES` but see no `caddy` or `cloudflared` container?** Your Portainer doesn't pass it on. Open the
stack's **Editor**, delete the `profiles:` line under that service, and press **Update the stack**.

## Behind your own proxy

**A proxy installed on the machine itself** (nginx, Caddy) can use `127.0.0.1:8000`, where the portal already
listens ([what to set in it](../securing-the-portal.md#behind-a-reverse-proxy)).

**A proxy running in a container** (Nginx Proxy Manager, Traefik, SWAG) needs to share a Docker network with the
portal. In the stack's **Editor**, add the network your proxy uses (its name is under **Networks**) and attach `web`
to it:

```yaml
services:
  web:
    # ...everything already there, plus:
    networks: [default, proxy]

networks:
  proxy:
    external: true
    name: npm_default        # your proxy's network
```

Then point the proxy at `http://officesentry-web-1:8000`. In Nginx Proxy Manager that's **Add Proxy Host**, scheme
`http`, forward hostname `officesentry-web-1`, port `8000`, and on the **SSL** tab a Let's Encrypt certificate with
**Force SSL**.

Leave `OFFICESENTRY_TRUSTED_PROXIES` at 1. Sign in and check that *Settings → Activity log* shows your own address,
not the proxy's.

## Keys and backups

**Save both keys in your password manager today.** Without them a backup can't be used.

| In the **Console** of | Run |
|---|---|
| `officesentry-web-1` | `cat /keys/secrets.json` |
| `officesentry-worker-1` | `cat /tenant-keys/tenant-keys.json` |

[Where the keys are](../keys.md) says what each one does. To keep them in Portainer's variables instead, set them
before the first deploy ([Keys from a secret store](README.md#keys-from-a-secret-store)).

**Backups run by themselves** every night at 03:30, and the last 7 are kept. *Settings → System status* shows the last
one and alerts you when one fails or is overdue. `OFFICESENTRY_BACKUP_CRON` and `OFFICESENTRY_BACKUP_KEEP` change when
and how many ([Backups](../backups.md)).

**Copy them off this machine too.** They're on the host in
`/var/lib/docker/volumes/officesentry_officesentry-data/_data/backups`. Add that folder to whatever backs up the host,
or set `OFFICESENTRY_DATA` to a folder that's already backed up and belongs to user ID 10001.

**To restore one,** an Administrator can use *Settings → Backups*, with nothing to run here. <!-- since 2.9.0 -->

If the portal won't start, **Stop** both containers and run this on the Docker host:

```bash
docker run --rm -v officesentry_officesentry-data:/data -v officesentry_officesentry-keys:/keys \
  -e OFFICESENTRY_SECRETS_FILE=/keys/secrets.json ghcr.io/jackd99/officesentry:2.8.0 \
  python -m officesentry restore /data/backups/<file>.db.gz
```

Then **Start** them again. [Restoring a backup](../restoring.md) explains what it checks. A backup from another
install also needs the `tenant-keys.json` saved with it, put in the `officesentry_officesentry-tenant-keys` volume
before the worker starts.

## Updating

1. Read the [release notes](https://github.com/JackD99/OfficeSentry/releases), above all **Action required**, **New
   Microsoft permissions** and **Database upgrade**.
2. Open the stack and change `OFFICESENTRY_VERSION`.
3. Press **Update the stack** with **Re-pull image and redeploy** on.

To go back, you need the database from before the update
([Rolling back an update](../updating.md#rolling-back-an-update)).

## If it doesn't start

| You see | Fix |
|---|---|
| `required variable OFFICESENTRY_BASE_URL is missing a value` | Add `OFFICESENTRY_BASE_URL` under the stack's environment variables. |
| `PermissionError: [Errno 1] Operation not permitted: '/data'` in the portal's log | `OFFICESENTRY_DATA` or `OFFICESENTRY_KEYS` names a folder that doesn't belong to user ID 10001. On the host: `sudo chown 10001 <folder>`. |
| `Bind for 127.0.0.1:8000 failed: port is already allocated` | Something else uses port 8000. Set `OFFICESENTRY_PORT=127.0.0.1:8001`. |
| The worker stays *unhealthy* | Its log (**Containers → officesentry-worker-1 → Logs**) says why. [Troubleshooting](../troubleshooting.md) covers the common causes. |
| Signing in doesn't stick | Open the `https://` address, not `http://<host>:8000`. Sign-in only works over HTTPS. |
