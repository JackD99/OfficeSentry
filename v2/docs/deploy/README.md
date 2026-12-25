# Deploy guides

Office Sentry runs on anything that can run two containers and give them a disk. Pick the guide for what you
already have.

**Not sure? Use a small Linux server with Docker.** It's the simplest and the best tested:
[Running it on your own server](../../DEPLOY.md#first-start).

## Pick a guide

| You run | Guide | Tested |
|---|---|---|
| A Linux server with Docker | [Running it on your own server](../../DEPLOY.md#first-start) | Yes: the project's own server runs it |
| Portainer | [Portainer](portainer.md) | The stack file, yes; Portainer's screens, not yet |
| Dockge, Komodo, Coolify or Dokploy | [Other container managers](container-managers.md) | The stack file, yes; the managers, not yet |
| Unraid, Synology or TrueNAS | [Unraid, Synology and TrueNAS](nas.md) | The stack file, yes; the NAS systems, not yet |
| Kubernetes (AKS, EKS, GKE, k3s and others) | [Kubernetes](kubernetes.md) | The files, against a Kubernetes 1.32 API server; not yet on a full cluster |
| Microsoft Azure | [Microsoft Azure](azure.md) | The Docker setup it builds, yes; Azure's screens, not yet |
| Amazon Web Services | [Amazon Web Services](aws.md) | The Docker setup it builds, yes; AWS's screens, not yet |
| DigitalOcean, Google Cloud, Linode, Vultr, Oracle Cloud, Hetzner or another VPS | [Other clouds and VPS hosts](other-clouds.md) | The Docker setup it builds, yes; each host's screens, not yet |
| A domain on Cloudflare | [Cloudflare](cloudflare.md) | DNS only: yes. Proxied: Caddy's side. Tunnel: not yet |
| Any of these, kept off the internet | [Keep it off the internet](private.md) | Your own network, and a public server that only answers you: Caddy and the portal, yes. Tailscale: not yet | <!-- since 2.21.0 -->
| Windows Server without Docker | [Running on Windows without Docker](../../DEPLOY.md#running-on-windows-without-docker) | Yes |

"Not yet" means the steps follow the platform's own documentation, but nobody has run them end to end for this
guide. If one doesn't work as written, please
[open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose) and say where it went wrong.

## What every platform needs

The guides take care of these. Read this part if you're adapting one, or setting up somewhere that isn't
listed.

- **One image, two containers.** Both use
  [`ghcr.io/jackd99/officesentry`](https://github.com/JackD99/OfficeSentry/pkgs/container/officesentry), for
  Intel, AMD and arm64 machines. The **portal** (`web`) is what people open, on port 8000. The **worker** runs
  `python -m officesentry worker` and does the collecting, scheduled emails and backups. Run exactly one of
  each.
- **A real disk, never a network share.** Both containers open the same SQLite database in `/data`, so it needs a
  local disk or block storage: the server's own disk, Azure Disk, Amazon EBS, Google Persistent Disk or a NAS's
  own volume. On NFS, SMB, Azure Files or Amazon EFS the database can be damaged
  ([SQLite explains why](https://www.sqlite.org/wal.html)).
- **Two sets of keys, kept apart from the data.** The portal and worker share one that decrypts stored passwords
  and secrets: `secrets.json` in a volume at `/keys`. The worker has one of its own, for the certificates that
  sign in to your clients: `tenant-keys.json` in a volume at `/tenant-keys`, which the portal must never be given.
  Both are made on first start. Save a copy of each somewhere safe, away from the backups
  ([Where the keys are](../keys.md)).
- **HTTPS in front.** Signing in only works over HTTPS. Put a reverse proxy, ingress or tunnel in front of port
  8000 and set `OFFICESENTRY_TRUSTED_PROXIES` to how many there are, usually 1
  ([Behind a reverse proxy](../securing-the-portal.md#behind-a-reverse-proxy)).
- **At least 2 CPUs and 4 GB of memory** for the two together. The disk depends on how many clients you have
  ([How much disk](../server-size.md)).
- **User ID 10001.** The containers run as this user, with a read-only system disk and a writable `/tmp`. Docker
  and Kubernetes volumes just work. A folder on the host must belong to it (`chown 10001 <folder>`), or the portal
  stops with `PermissionError: [Errno 1] Operation not permitted: '/data'`.
- **Outgoing HTTPS.** To Microsoft (sign-in, Graph, Exchange Online and each client's SharePoint, plus
  `manage.office.com` for the audit log add-on), to `ghcr.io` for updates, and once a day to `api.github.com` for
  the list of releases, which *Settings → Updates* can turn off.
  Data protection reports read Microsoft Purview at `ps.compliance.protection.outlook.com` and the address of each client's region, such as `eur01b.ps.compliance.protection.outlook.com`: allow `*.ps.compliance.protection.outlook.com`.
  The Defender app reads Defender for Endpoint at `api.security.microsoft.com`.
  Domain lookups, if you turn them on, ask each registry at the address *Settings → Domain lookups* lists.
- **Very little incoming.** Only people using the portal need to reach it, plus a client's administrator coming
  back from Microsoft's consent page (`/consent/callback`). Microsoft never connects to it.
<!-- since 2.21.0 -->
- **It doesn't have to be on the internet.** [Keep it off the internet](private.md) has three ways, and what each one stops.
<!-- /since -->

**Health checks.** Use `/health` for a platform's liveness and readiness checks: it answers 200 while the portal
runs. Use `/health/ready` for an
[uptime monitor](../../DEPLOY.md#hear-about-problems-without-signing-in): it also answers 503 when the worker, the
database or the disk has a problem. Don't use it as the liveness check, or the platform will restart a healthy
portal because the worker stopped. The worker's own check is the command
`python -m officesentry healthcheck worker`.

**Updating.** Change the release and redeploy; each guide says how. The
[Update button](../updating.md#the-update-button) in *Settings → Updates* needs Docker Compose run from a folder on
the server, so it works on a plain Docker server and in the Azure, AWS and other cloud guides. It doesn't work under
Portainer, another container manager, a NAS or Kubernetes.

**The first admin.** On first start the portal's log has a line starting **No admin account yet**, with a one-time
link. To print it again, run `python -m officesentry setup-link` in the portal's container.

## Keys from a secret store

This is optional. If your platform stores secrets (Kubernetes Secrets, a container manager's secret variables), you
can keep the keys there instead of in volumes. Decide before the first start.

**The shared keys.** Set both of these on both containers. No `secrets.json` is written then.

| Variable | What it is |
|---|---|
| `OFFICESENTRY_SECRET_KEY` | signs sign-in cookies: any long random text |
| `OFFICESENTRY_ENCRYPTION_KEYS` | encrypts stored passwords and secrets: a Fernet key (32 random bytes, URL-safe Base64) |

Make them on any machine with OpenSSL:

```bash
openssl rand -base64 48 | tr -d '\n'; echo         # OFFICESENTRY_SECRET_KEY
openssl rand -base64 32 | tr '+/' '-_'              # OFFICESENTRY_ENCRYPTION_KEYS
```

No OpenSSL? Docker can make the encryption key:
`docker run --rm ghcr.io/jackd99/officesentry:2 python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"`

**The worker's key.** Set `OFFICESENTRY_TENANT_KEYS` to the output of `openssl rand -base64 32`, on the worker's
container only. Don't put it in an `.env` file that both containers are given.

**Save a copy of all three in your password manager.** Without the encryption key a backup can't be read, and without
the worker's key the worker can't use the certificates in it.

Already running with a `secrets.json`? It stays in use until both shared variables are set. To move, copy its two
values into them.

**Changing a key later:** put the new one first (`new,old`) and restart. Then:

- For the encryption key, run `python -m officesentry rotate-keys` in the portal's container.
- For the worker's key, wait until `python -m officesentry tenant-keys` in the worker's container says everything is
  sealed to the new one.

Then remove the old key and restart again ([Rotating keys](../keys.md#rotating-keys)).

## Running commands

The other guides write commands for Docker Compose. On any other platform, run the part from `python` onwards in the
right container, using its console, `docker exec` or `kubectl exec`:

- `docker compose exec web ...` means the portal's container.
- `docker compose exec worker ...` means the worker's container. Backups are here.

**Restoring is different**, because nothing else may be using the database. Stop both containers, run `restore` in a
one-off container with the same volumes, then start them again. [Portainer](portainer.md#keys-and-backups) has the
`docker run` command, which works on any Docker host. [Kubernetes](kubernetes.md#restoring-a-backup) has its own
steps.

## Not supported, and why

- **Serverless containers:** Azure Container Apps, Azure App Service, AWS Fargate (ECS), AWS App Runner, Google Cloud
  Run and similar. They only offer a network share for lasting storage, or none, and that can damage the database. Use
  a small virtual machine on the same cloud ([Azure](azure.md), [AWS](aws.md),
  [Google Cloud](other-clouds.md#google-cloud)), or its Kubernetes service with block storage
  ([Kubernetes](kubernetes.md)).
- **More than one copy.** Two workers would collect everything twice, and two portals can't share the database across
  machines. One server copes with hundreds of clients ([How fast](../server-size.md#how-fast)).
- **Docker Swarm stacks.** Swarm ignores the order the containers start in, and the portal has to upgrade the database
  before the worker starts. It can also put them on different machines. Use a standalone Docker host.
