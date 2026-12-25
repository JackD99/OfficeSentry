# Other container managers

Dockge, Komodo, Coolify and Dokploy all run the same one-file stack as [Portainer](portainer.md):
[`v2/deploy/stack/compose.yaml`](../../deploy/stack/compose.yaml). Read the first section, then go to yours.

> **Tested:** the stack file, with Docker Compose 5.6. The managers' own screens: not yet. If a step doesn't match
> what you see, please [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## What every manager needs

- **A standalone Docker machine** with 2 CPUs and 4 GB of memory for Office Sentry, not a Swarm.
- **The stack file as it is.** Paste it into the compose editor and put your settings in the manager's environment
  variables, never in the file.
- **These variables:**

  ```text
  OFFICESENTRY_VERSION=2.25.0
  OFFICESENTRY_BASE_URL=https://sentry.yourmsp.com
  OFFICESENTRY_TIMEZONE=Europe/London
  ```

- **HTTPS.** Coolify and Dokploy bring their own. With Dockge or Komodo, add one of these pairs:

  | HTTPS from | Add |
  |---|---|
  | The stack's own Caddy | `COMPOSE_PROFILES=https` and `OFFICESENTRY_DOMAIN=sentry.yourmsp.com` |
  | [Cloudflare Tunnel](cloudflare.md#cloudflare-tunnel) | `COMPOSE_PROFILES=tunnel` and `CLOUDFLARE_TUNNEL_TOKEN=...` |

Once it's deployed:

1. **Create the first admin** with the link in the `web` container's log, on the line starting **No admin account
   yet**. `python -m officesentry setup-link`, run in that container, prints it again. Then carry on from step 6 of
   [First start](../../DEPLOY.md#first-start).
2. **Save both keys** in your password manager: `cat /keys/secrets.json` in the `web` container, and
   `cat /tenant-keys/tenant-keys.json` in the `worker` container.
3. **Check your address.** *Settings → Activity log* should show your sign-in from your own address
   ([Checking it worked](#checking-it-worked)).

Backups run by themselves every night and the last 7 are kept ([Backups](../backups.md)).

**To update,** read the [release notes](https://github.com/JackD99/OfficeSentry/releases), change
`OFFICESENTRY_VERSION`, and redeploy with a fresh pull of the image.

## Dockge

1. **+ Compose**, stack name `officesentry`.
2. Paste the stack file into `compose.yaml`, and the variables into the `.env` box under it.
3. **Deploy**. The stack page shows both containers' logs, and its terminal can run commands in `officesentry-web-1`.

The stack's files are in `/opt/stacks/officesentry` on the host, but the data and keys aren't: they're Docker volumes
named `officesentry_officesentry-data`, `officesentry_officesentry-keys` and `officesentry_officesentry-tenant-keys`.

## Komodo

1. **Stacks → New Stack**, name `officesentry`, on the server that should run it.
2. Choose a UI-defined compose file and paste the stack file. Or point it at the Git repository
   `JackD99/OfficeSentry`, branch `main`, file path `v2/deploy/stack/compose.yaml`.
3. Put the variables in the stack's **Environment**. Keep the tunnel token and any keys in Komodo's secret
   **Variables** and refer to them as `[[NAME]]`, so they stay hidden on screen and in logs.
4. **Deploy**. The stack's page shows the logs. Run commands with the container terminal, or `docker exec` on the
   server.

## Coolify

Coolify's own proxy handles HTTPS, so leave `COMPOSE_PROFILES` out.

1. In a project, **+ New → Docker Compose Empty**, and paste the stack file.
2. Under **Environment Variables**, fill in `OFFICESENTRY_BASE_URL`, `OFFICESENTRY_TIMEZONE` and
   `OFFICESENTRY_VERSION`. Leave `OFFICESENTRY_TRUSTED_PROXIES` at 1.
3. Give the **web** service your domain with the portal's port after it: `https://sentry.yourmsp.com:8000`. Give the
   worker none.
4. If another app on the server already uses port 8000 on `127.0.0.1`, set `OFFICESENTRY_PORT` to a free one, such as
   `127.0.0.1:8010`. Leave the port in step 3 as it is.
5. **Deploy**. Coolify's **Terminal** runs commands in a container.

## Dokploy

Dokploy's own proxy (Traefik) handles HTTPS, so leave `COMPOSE_PROFILES` out.

1. In a project, **Create Service → Compose**, then **Raw** as the provider, and paste the stack file.
2. Put the variables in the **Environment** tab. Leave `OFFICESENTRY_TRUSTED_PROXIES` at 1.
3. In **Domains**, add `sentry.yourmsp.com` for the service `web`, container port `8000`, with HTTPS and a Let's
   Encrypt certificate. Give the worker none.
4. **Deploy**.

If the domain says *Bad Gateway* while both containers are healthy, Traefik can't reach the `web` container. Dokploy's
documentation explains how to put a compose service on `dokploy-network`.

## Checking it worked

Sign in, then open *Settings → Activity log*. Your sign-in should show your own address. If it shows the proxy's,
`OFFICESENTRY_TRUSTED_PROXIES` doesn't match the number of proxies in front
([Behind a reverse proxy](../securing-the-portal.md#behind-a-reverse-proxy)).
