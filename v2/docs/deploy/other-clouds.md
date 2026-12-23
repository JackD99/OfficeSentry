# Other clouds and VPS hosts

Any host that rents Ubuntu servers can run Office Sentry, and the steps are the same everywhere: paste a start-up file,
open two ports, point your domain at the server. The file installs Docker, downloads the newest release and starts it
with automatic HTTPS.

What you end up with is the Docker setup in [Running it on your own server](../../DEPLOY.md), so everything there works
too.

> **Tested:** the start-up file, whose install script brings up a healthy portal, worker and Caddy from the published
> release, with a working nightly backup. Each host's own screens: not yet. If a step doesn't match what you see, please
> [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## The recipe

[Where each host keeps these](#where-each-host-keeps-these) has the names your host uses for each step.

1. **Get the start-up file ready.** Copy [`v2/deploy/cloud-init-server.yaml`](../../deploy/cloud-init-server.yaml) and
   change the two lines marked `yours`: your domain, such as `sentry.yourmsp.com`, and your timezone.
2. **Create the server.** Ubuntu 24.04, at least 2 vCPUs and 4 GB of memory, a disk from
   [How much disk](../server-size.md), in the region where your clients' data should stay. Add your SSH key, and paste the
   file where the host takes *user data* or *cloud-init*.
3. **Set the firewall** for incoming traffic:

   | Port | Who can reach it |
   |---|---|
   | TCP 443 | your office and home addresses, and those of any client users who sign in |
   | TCP 80 | anyone: Let's Encrypt checks here before issuing the certificate, and everyone else is just sent to 443 |
   | SSH | your own address, or nobody if the host has a web console |

   A phone on mobile data changes address often. Add its current address while you need it, and remove it after.
4. **Point your domain at it** with an **A** record for the server's IPv4 address. On Cloudflare, keep the proxy off
   ([Cloudflare](cloudflare.md)). Add an **AAAA** (IPv6) record only if the firewall lists your IPv6 addresses too, or
   browsers that prefer IPv6 won't get in.
5. **Create the first admin.** A few minutes after the server starts, on its console or over SSH:

   ```bash
   cd /opt/officesentry && sudo docker compose logs web | grep "No admin account yet"
   ```

   Open the link, create the admin with two-step sign-in, and carry on from step 6 of
   [First start](../../DEPLOY.md#first-start). Nothing shown? `cloud-init status` says whether the install is still
   running.
6. **Save both keys** in your password manager ([what they are](../keys.md)):

   ```bash
   sudo docker exec officesentry-web-1 cat /keys/secrets.json
   sudo docker exec officesentry-worker-1 cat /tenant-keys/tenant-keys.json
   ```

7. **Turn on the host's own backups** or snapshots. Office Sentry already backs up its database every night at 03:30, and
   [Off-site backups](../backups.md#off-site-backups) adds copies with another provider.

**To update,** turn on [the Update button](../updating.md#the-update-button), or do it by hand: run
`sudo sh /opt/officesentry/install.sh` first, which downloads the newest `docker-compose.yml` and `Caddyfile` and keeps
your `.env`, then follow [Updating](../updating.md) in `/opt/officesentry`.

## Where each host keeps these

| Host | Server | 2 vCPUs, 4 GB | Where the start-up file goes | Firewall | Backups |
|---|---|---|---|---|---|
| DigitalOcean | Droplet | Basic, 2 vCPUs / 4 GB | **Advanced options → Add initialization scripts** | **Networking → Firewalls**, applied to the Droplet | **Backups** (daily or weekly) on the Droplet |
| Google Cloud | Compute Engine VM | `e2-medium` | **Advanced options → Management → Metadata**, key `user-data` | **VPC network → Firewall**, a rule for the VM's network tag | **Snapshot schedule** on the boot disk |
| Linode (Akamai) | Linode | Shared CPU, Linode 4 GB | **Add User Data** (regions with the Metadata service) | **Cloud Firewalls** | **Backups** on the Linode |
| Vultr | Cloud Compute | 2 vCPUs / 4 GB | **Additional Features → Cloud-Init User-Data** | **Network → Firewall**, a group linked to the instance | **Automatic Backups** |
| Oracle Cloud | Compute instance | `VM.Standard.A1.Flex` (Ampere, arm64), 2 OCPUs / 12 GB | **Show advanced options → Management → Cloud-init script** | the subnet's **Security List** or a **Network Security Group** | **Boot volume backup policy** |
| Hetzner | Cloud server | shared vCPU, 2 vCPUs / 4 GB | **Cloud config** | **Firewalls** | **Backups** |

### Google Cloud

- **Keep the address.** The VM's external address changes on restart unless you reserve it: **VPC network → IP addresses
  → Reserve external static address**, attached to the VM.
- **Tag the VM.** Firewall rules reach VMs through network tags. Give the VM a tag such as `officesentry`, and create the
  two rules (443 from your addresses, 80 from anywhere) for that tag.
- **Connect** with **SSH** on the VM's page.
- **On GKE,** use the [Kubernetes](kubernetes.md) guide with the `standard-rwo` storage class. Cloud Run
  [isn't supported](README.md#not-supported-and-why).

### Oracle Cloud

Oracle's Always Free allowance includes Ampere (arm64) capacity, which runs Office Sentry.

Oracle's Ubuntu images have a second firewall, on the server itself, that blocks every port but SSH. If the portal
doesn't answer once the Security List allows 80 and 443, open them there too, as Oracle's documentation describes.

### Hetzner

In the [Hetzner Cloud console](https://console.hetzner.cloud):

1. **Firewalls → Create firewall**, with the rules for ports 443 and 80 from step 3.
2. **Servers → Add server**: Ubuntu 24.04, a shared vCPU type with 2 vCPUs and 4 GB (x86 or Arm64), your SSH key, and the
   firewall you just made.
3. Tick **Backups** (Hetzner keeps a copy of the whole server for 7 days) and paste the start-up file into **Cloud
   config**.

Hetzner's servers sign in as `root`, so for step 5 use `ssh root@<address>`. Add an SSH rule for your own address to the
firewall while you do, and remove it afterwards.

### A host without cloud-init

Some hosts, and virtual machines in your own office, don't take a start-up file.
[Install Docker](https://docs.docker.com/engine/install/), then follow [First start](../../DEPLOY.md#first-start) on the
server. You end up in the same place.
