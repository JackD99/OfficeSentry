# Unraid, Synology and TrueNAS

If your NAS runs containers, it can run Office Sentry. All three use the same one-file stack,
[`v2/deploy/stack/compose.yaml`](../../deploy/stack/compose.yaml). Read *Before you start*, then go to your NAS.

> **Tested:** the stack file, with Docker Compose 5.6. Unraid, DSM and TrueNAS themselves: not yet. If a step doesn't
> match what you see, please [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## Before you start

- **Room to spare.** Office Sentry wants 2 CPUs and 4 GB of memory on top of what the NAS already uses. Intel, AMD and
  arm64 all work.
- **A way to get HTTPS.** Signing in needs it, and the NAS's own web page usually has ports 80 and 443, so the stack's
  Caddy can't use them. Two ways round that:
  - [Cloudflare Tunnel](cloudflare.md#cloudflare-tunnel) is the simplest if people need the portal from outside the
    office. It's in the stack, and opens no ports on your router.
  - The NAS's own reverse proxy works if it's only for the office network ([Synology](#synology) shows how). Microsoft
    never connects to the portal, so it doesn't have to be on the internet.
- **Somewhere safe for the keys.** They decrypt the stored certificates and passwords, so save a copy in your password
  manager and leave them out of your NAS backups where you can ([Where the keys are](../keys.md)).

Backups run by themselves every night at 03:30 and the last 7 are kept
([change when and how many](../backups.md)). Each section below shows how to get copies off the container's disk.

**To restore a backup when the portal won't start,** stop both containers, run the `docker run` command from
[Portainer](portainer.md#keys-and-backups), and start them again. On Unraid, use your folders in place of the volume
names: `-v /mnt/user/appdata/officesentry/data:/data -v /mnt/user/appdata/officesentry-keys:/keys`.

## Unraid

You need Unraid 6.12 or later with the **Docker Compose Manager** plugin (*Apps*, search "Compose Manager").

1. **Make the folders.** Open the terminal (the `>_` icon at the top right) and run:

   ```bash
   mkdir -p /mnt/user/appdata/officesentry/data /mnt/user/appdata/officesentry-keys
   chown 10001 /mnt/user/appdata/officesentry/data /mnt/user/appdata/officesentry-keys
   ```

   Keep `appdata` on a pool (the cache), as Unraid does by default. The database wants a fast disk, not the array.
2. **Add the stack.** *Docker → Compose → Add New Stack*, named `officesentry`. In its gear menu, choose
   **Edit Stack → Compose File**, paste the stack file and save. Then choose **Edit Stack → ENV File** and paste this
   with your own values:

   ```text
   OFFICESENTRY_VERSION=2.18.0
   OFFICESENTRY_BASE_URL=https://sentry.yourmsp.com
   OFFICESENTRY_TIMEZONE=Europe/London
   OFFICESENTRY_DATA=/mnt/user/appdata/officesentry/data
   OFFICESENTRY_KEYS=/mnt/user/appdata/officesentry-keys
   COMPOSE_PROFILES=tunnel
   CLOUDFLARE_TUNNEL_TOKEN=<the tunnel's token>
   ```

   Using a proxy container instead (Nginx Proxy Manager or SWAG)? Leave out the last two lines and follow
   [Behind your own proxy](portainer.md#behind-your-own-proxy).
3. **Compose Up**. The Docker tab shows `officesentry-web-1` and `officesentry-worker-1`.
4. **Create the first admin.** Open `officesentry-web-1`'s log (its icon → **Logs**), find the line starting **No admin
   account yet**, and open its link. Carry on from step 6 of [First start](../../DEPLOY.md#first-start).
5. **Save both keys** in your password manager:

   ```bash
   cat /mnt/user/appdata/officesentry-keys/secrets.json
   docker exec officesentry-worker-1 cat /tenant-keys/tenant-keys.json
   ```

6. **Copy the backups off the pool.** They're in `/mnt/user/appdata/officesentry/data/backups`, so an appdata backup
   (the **Appdata Backup** plugin) picks them up. Exclude `/mnt/user/appdata/officesentry-keys` from it.

**Don't run** *Tools → New Permissions* or "Docker Safe New Perms" over these folders. It gives them back to `nobody`,
and the portal stops with `PermissionError: [Errno 1] Operation not permitted: '/data'`. If that happens, run the
`chown` line from step 1 again.

**To update,** read the [release notes](https://github.com/JackD99/OfficeSentry/releases), change
`OFFICESENTRY_VERSION` in **Edit Stack → ENV File**, then press **Compose Pull** and **Compose Up**. If the release
changed the stack file, paste the new one in first.

## Synology

You need DSM 7.2 or later with **Container Manager** (*Package Center*). Its projects don't take environment variables,
so you write your settings into the stack file itself, which stays on the NAS.

1. In *File Station*, make a folder `officesentry` in the `docker` shared folder.
2. *Container Manager → Project → Create*: name `officesentry`, path `/docker/officesentry`, source
   **Create docker-compose.yml**. Paste the stack file, then change it:
   - **Your settings.** Under `x-settings` at the top, replace each `${...}` with a value:

     ```yaml
     x-settings: &settings
       OFFICESENTRY_BASE_URL: https://sentry.yourmsp.com
       OFFICESENTRY_TIMEZONE: Europe/London
       OFFICESENTRY_COLLECT_CRON: 0 2 * * *
       OFFICESENTRY_WORKER_CONCURRENCY: 4
       OFFICESENTRY_TRUSTED_PROXIES: 1
       OFFICESENTRY_SECRET_KEY: ""
       OFFICESENTRY_ENCRYPTION_KEYS: ""
       OFFICESENTRY_SECRETS_FILE: /keys/secrets.json
     ```

   - **The release.** On the `image:` line, put the release in place of `${OFFICESENTRY_VERSION:-2}`, such as
     `ghcr.io/jackd99/officesentry:2.18.0`.
   - **Cloudflare Tunnel, if you use it.** Under `cloudflared`, delete the `profiles: ["tunnel"]` line and put your
     token in place of `${CLOUDFLARE_TUNNEL_TOKEN:-}`.
   - Leave the data and keys as Docker volumes.
3. **Next**, **Done**. *Container* shows `officesentry-web-1` and `officesentry-worker-1`.
4. **Create the first admin.** Open `officesentry-web-1`'s **Log** tab, find the line starting **No admin account yet**,
   and open its link. Carry on from step 6 of [First start](../../DEPLOY.md#first-start).
5. **Save both keys** in your password manager. In each container's **Terminal** tab, press **Create** and run:
   - in `officesentry-web-1`: `cat /keys/secrets.json`
   - in `officesentry-worker-1`: `cat /tenant-keys/tenant-keys.json`
6. **Copy the backups to a shared folder.** *Control Panel → Task Scheduler → Create → Scheduled Task → User-defined
   script*, user **root**, daily at 04:30, with:

   ```bash
   mkdir -p /volume1/docker/officesentry/backups
   /usr/local/bin/docker cp officesentry-web-1:/data/backups/. /volume1/docker/officesentry/backups/
   find /volume1/docker/officesentry/backups -maxdepth 1 -name 'officesentry-*.db.gz*' -mtime +14 -delete
   ```

   **Hyper Backup** can then take them off the NAS. The last line deletes copies older than two weeks from that folder.
   The keys never go there.

**HTTPS on the office network:**

1. *Control Panel → Login Portal → Advanced → Reverse Proxy → Create*. Source: HTTPS, your hostname, port 443.
   Destination: HTTP, `localhost`, port 8000.
2. Give it a certificate under *Control Panel → Security → Certificate*.
3. Check it as in [Checking it worked](#checking-it-worked).

**To update,** change the release on the `image:` line (*Project → officesentry → YAML configurations*), then **Build**
the project again.

## TrueNAS

You need TrueNAS Community Edition (SCALE) 24.10 or later. Earlier SCALE releases ran apps on Kubernetes and aren't
covered.

1. *Apps → Discover Apps → Custom App* (the menu beside it) → **Install via YAML**. Name it `officesentry`.
2. Paste the stack file and change it exactly as in step 2 of [Synology](#synology).
3. **Save**. The app's page shows the containers and their logs.
4. **Create the first admin.** In the `web` container's log, find the line starting **No admin account yet** and open its
   link. Carry on from step 6 of [First start](../../DEPLOY.md#first-start).
5. **Save both keys** in your password manager. In *System → Shell*:

   ```bash
   docker exec ix-officesentry-web-1 cat /keys/secrets.json
   docker exec ix-officesentry-worker-1 cat /tenant-keys/tenant-keys.json
   ```

   TrueNAS puts `ix-` in front of the containers' names; `docker ps` shows them.
6. **Copy the backups to a dataset.** *System → Advanced Settings → Cron Jobs → Add*, user `root`, daily at 04:30, with:

   ```bash
   mkdir -p /mnt/tank/backups/officesentry && docker cp ix-officesentry-web-1:/data/backups/. /mnt/tank/backups/officesentry/ && find /mnt/tank/backups/officesentry -maxdepth 1 -name 'officesentry-*.db.gz*' -mtime +14 -delete
   ```

   Change `/mnt/tank/backups` to a dataset that a replication or Cloud Sync task already takes off the NAS. The end of
   the command deletes copies older than two weeks there.

   Does your job still begin with a `python -m officesentry backup` command, from an older version of this guide? Replace
   it with this one.

**To update,** edit the app's YAML (*Apps → officesentry → Edit*), change the release on the `image:` line and save.

## Checking it worked

1. Sign in through the HTTPS address and open *Settings → Activity log*. Your sign-in should show your own address, not
   the proxy's or `127.0.0.1`.
2. In the browser's developer tools, the page should have a `Strict-Transport-Security` header. If it doesn't, the proxy
   isn't telling the portal it's on HTTPS ([Behind a reverse proxy](../securing-the-portal.md#behind-a-reverse-proxy)).
