# Amazon Web Services

Run Office Sentry on one small Linux server. You paste a start-up file when you create it, and the server installs
Docker, downloads the newest release and starts it with automatic HTTPS.

**Lightsail** is the simplest: a fixed monthly price, with snapshots and the firewall on one page. **EC2** works the same
way if you already use it. Either way you end up with the Docker setup in
[Running it on your own server](../../DEPLOY.md), so everything there works too.

> **Tested:** the start-up file, whose install script brings up a healthy portal, worker and Caddy from the published
> release, with a working nightly backup. The AWS console steps: not yet. If a screen differs, please
> [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

**Already run EKS?** Use the [Kubernetes](kubernetes.md) guide with the EBS CSI driver add-on and a `gp3` storage class.
ECS on Fargate, App Runner and Elastic Beanstalk [aren't supported](README.md#not-supported-and-why), because they have
no disk of their own that lasts.

## Before you start

Copy [`v2/deploy/cloud-init-server.yaml`](../../deploy/cloud-init-server.yaml) into a text editor and change the two
lines marked `yours`:

- the domain people will open the portal on, such as `sentry.yourmsp.com`
- your timezone

## Lightsail

1. **Start an instance.** In the [Lightsail console](https://lightsail.aws.amazon.com), choose **Create instance**. Pick
   the region where your clients' data should stay (such as London), **Linux/Unix**, then **OS Only → Ubuntu 24.04 LTS**.
2. **Paste the start-up file** into **Add launch script**.
3. **Pick a plan** with at least 4 GB of memory and 2 vCPUs, and the disk from [How much disk](../server-size.md). Name it
   `officesentry`, and **Create instance**.
4. **Fix its address.** On the instance's **Networking** tab, **Create static IP** and attach it, so the address survives
   a restart.
5. **Set the firewall.** On the same tab, under **IPv4 Firewall**:

   | Rule | Who can reach it |
   |---|---|
   | **HTTPS (443)** (add it if missing) | **Restrict to IP address**: your office and home addresses |
   | **HTTP (80)** | anyone: Let's Encrypt checks here before issuing the certificate, and everyone else is just sent to 443 |
   | **SSH (22)** | **Lightsail browser SSH/RDP**, and your own address if you use your own SSH client |

   Do the same under **IPv6 Firewall**, or turn IPv6 off for the instance. If clients sign in to your portal, their
   addresses need to be on the 443 rule too.
6. **Point your domain at it.** At your DNS provider, add an **A** record for your domain with the static IP. On
   Cloudflare, keep the proxy off ([Cloudflare](cloudflare.md)).
7. **Turn on snapshots.** On the **Snapshots** tab, turn **Automatic snapshots** on. Lightsail then keeps a copy of the
   whole server each day.
8. **Create the first admin.** Open **Connect using SSH** (the browser terminal) and run:

   ```bash
   cd /opt/officesentry && docker compose logs web | grep "No admin account yet"
   ```

   Open the link, create the admin with two-step sign-in, and carry on from step 6 of
   [First start](../../DEPLOY.md#first-start).

**Nothing shown?** The install may still be running; `cloud-init status` says so. **Permission denied?** Log out and in
again, or put `sudo` in front.

## EC2

The same steps, with EC2's names for them:

| Step | In EC2 |
|---|---|
| Server | **Launch instance**, AMI **Ubuntu Server 24.04 LTS** |
| Size | **t3.medium** (2 vCPUs, 4 GiB), or **t4g.medium** with the Arm64 AMI. For hundreds of clients, one that doesn't burst: m7i.large or m7g.large |
| Disk | a `gp3` root volume of the size in [How much disk](../server-size.md) |
| Firewall | a **security group**: HTTPS (443) from your office and home addresses, HTTP (80) from anywhere, and SSH (22) only as *Connecting* says |
| Start-up file | **Advanced details → User data** |
| Fixed address | an **Elastic IP**, associated with the instance; point your domain at it |
| Connecting | **EC2 Instance Connect**, which needs an SSH (22) rule whose source is the `com.amazonaws.<region>.ec2-instance-connect` prefix list. Or **Session Manager**, which needs no SSH rule but an IAM role with `AmazonSSMManagedInstanceCore` on the instance. Then run the command in step 8 above |
| Snapshots | **AWS Backup**, or a Data Lifecycle Manager snapshot policy |

## Keep the key and the backups

**Save both keys** in your password manager, or in AWS Secrets Manager under an account only you can read
([what they are](../keys.md)). On the server:

```bash
docker exec officesentry-web-1 cat /keys/secrets.json
docker exec officesentry-worker-1 cat /tenant-keys/tenant-keys.json
```

**Backups are already on.** Office Sentry backs up its database every night at 03:30 in your timezone, and *Settings →
System status* alerts you when one fails or is overdue. Snapshots copy the whole server, keys included, so keep access to
them as tight as access to the server. For copies with another provider, add
[Off-site backups](../backups.md#off-site-backups).

## Everyday

Connect with the browser terminal (or Instance Connect) and work in `/opt/officesentry`.

**Updating.** The easy way is to turn on the [Update button](../updating.md#the-update-button) once, then update from
*Settings → Updates*. By hand:

1. Read the [release notes](https://github.com/JackD99/OfficeSentry/releases).
2. Run `sudo sh /opt/officesentry/install.sh`. It downloads the newest release's `docker-compose.yml` and `Caddyfile`, and
   keeps your `.env`.
3. Set `OFFICESENTRY_VERSION` in `.env` to the new release.
4. Run `docker compose pull && docker compose up -d && docker compose restart caddy`. Caddy only reads a new `Caddyfile`
   when it starts.

**Changing settings.** Edit `/opt/officesentry/.env` ([When things run](../../DEPLOY.md#when-things-run)), then run
`docker compose up -d`.
