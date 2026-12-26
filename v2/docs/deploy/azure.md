# Microsoft Azure

Run Office Sentry on one small Linux virtual machine. You paste a start-up file when you create it, and the VM installs
Docker, downloads the newest release and starts it with automatic HTTPS.

What you end up with is the Docker setup in [Running it on your own server](../../DEPLOY.md), so everything there works
too.

> **Tested:** the start-up file, whose install script brings up a healthy portal, worker and Caddy from the published
> release. The Azure portal steps: not yet. If a screen differs, please
> [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

**Already run AKS?** Use the [Kubernetes](kubernetes.md) guide with the `managed-csi` (Azure Disk) storage class.
Azure Container Apps and App Service [aren't supported](README.md#not-supported-and-why), because they have no disk of
their own for the database.

<!-- since 2.27.0 -->
## The quick way: one form

1. Open **[Deploy to Azure](https://portal.azure.com/#create/Microsoft.Template/uri/https%3A%2F%2Fraw.githubusercontent.com%2FJackD99%2FOfficeSentry%2Fmain%2Fv2%2Fdeploy%2Fazure%2Fazuredeploy.json)**
   and sign in to Azure.
2. Make a new **Resource group**, such as `officesentry`, and choose the **Region** where your clients' data should stay.
3. Fill in the form:

   | Field | What to put |
   |---|---|
   | **Domain** | your own, such as `sentry.yourmsp.com`. Empty uses a free name from Azure |
   | **Timezone** | such as `Europe/London` |
   | **Update Button** | whether administrators may install updates from inside the portal ([what that allows](../updating.md#turn-it-on)) |
   | **Who Can Open It** | `*` for anyone, who still has to sign in, or your own addresses with commas between them |
   | The rest | leave as it is |

4. Press **Review + create**, then **Create**. When it's done, **Outputs** shows the portal's address and the server's IP
   address.
5. **Your own domain?** Add an **A** record for it with that IP address. The HTTPS certificate follows by itself, usually
   within minutes. If it hasn't after half an hour, restart the virtual machine.
6. Wait about five minutes for the install, then [create the first admin](#5-create-the-first-admin).

It makes one virtual machine with its own network, a fixed address and a firewall that opens only ports 443 and 80. SSH is
closed and the machine's password is random and locked, so [Run command](#everyday) is the way in. Azure charges you for the
machine, its disk and its address.

**A domain of your own is safer than Azure's free name.** Everyone on Azure shares Let's Encrypt's limit for those names, so a
certificate can be refused on a busy day. Clients also see the name when they approve access.

**Only your own addresses?** Clients who approve access come back to the portal, and can't open that last page. The approval
itself still counts. [Keep it off the internet](private.md#3-a-public-server-that-only-answers-you) has a way that lets
those pages through.

**Turn on backups of the machine**: on the virtual machine, **Backup + disaster recovery**. The form doesn't.

> **Tested:** the form's file with Azure's own template tools, and the install it starts on a new Ubuntu 24.04 server. Not
> yet in a real Azure subscription.

## Step by step instead

The rest of this page makes the same thing by hand. Used the form? Go to [step 5](#5-create-the-first-admin).

<!-- /since -->

## 1. Get the start-up file ready

Copy [`v2/deploy/cloud-init-server.yaml`](../../deploy/cloud-init-server.yaml) into a text editor and change the
lines marked `yours`:

- the domain people will open the portal on, such as `sentry.yourmsp.com`
- your timezone
- whether administrators may install updates from inside the portal ([what that allows](../updating.md#turn-it-on)). It
  starts as `no`

## 2. Create the virtual machine

In the [Azure portal](https://portal.azure.com): **Virtual machines → Create → Azure virtual machine**.

| Tab | Setting | Choose |
|---|---|---|
| **Basics** | Resource group, Virtual machine name | `officesentry` for both (a new group) |
| | Region | where your clients' data should stay, such as UK South |
| | Availability options | no infrastructure redundancy required |
| | Image | Ubuntu Server 24.04 LTS (x64) |
| | Size | 2 vCPUs and 4 GiB, such as **Standard_B2als_v2**, for a few dozen clients |
| | Authentication | SSH public key, user name `azureuser`; let Azure make a key pair, and download it |
| | Public inbound ports | None (step 3 opens only what's needed) |
| **Disks** | OS disk type | Standard SSD or Premium SSD |
| | OS disk size | at least the size in [How much disk](../server-size.md); 64 GiB is enough for about 100 clients |
| **Management** | Auto-shutdown | off |
| | Enable backup | on, with a daily policy in a new Recovery Services vault |
| **Advanced** | Custom data | paste the file from step 1 |

Then **Review + create → Create**. Once the VM is running, the install takes a few more minutes.

**Hundreds of clients?** Pick a size that doesn't burst, such as **Standard_D2als_v6**, so the nightly collection stays
steady. Arm64 sizes such as Standard_D2pls_v5 work too, with the Ubuntu Server 24.04 LTS Arm64 image.

## 3. Open the firewall

On the VM: **Networking → Network settings → Create port rule → Inbound port rule**, twice:

| Source | Port | Name | Why |
|---|---|---|---|
| IP Addresses: your office and home addresses, separated by commas, such as `203.0.113.10` | 443, TCP | `https-staff` | the portal |
| Any | 80, TCP | `http-certificate` | Let's Encrypt checks here before issuing the HTTPS certificate; everyone else is just sent to 443 |

Do clients sign in to your portal? Their addresses need to be on the port 443 rule too. Leave SSH (22) closed: step 5
doesn't need it.

## 4. Point your domain at it

1. On the VM's **Overview**, note the **Public IP address**.
2. At your DNS provider, add an **A** record for your domain with that address. On Cloudflare, keep the proxy off
   ([Cloudflare](cloudflare.md)).

The certificate arrives by itself within a minute of the record working.

**No domain yet?** The public IP's **Configuration** page can give it a name, `<label>.<region>.cloudapp.azure.com`,
which works as the domain. Put it in the start-up file before you create the VM.

## 5. Create the first admin

On the VM: **Operations → Run command → RunShellScript**, run:

```bash
cd /opt/officesentry && docker compose exec -T web python -m officesentry setup-link
```

Open the link it shows, choose a username and password, scan the QR code with an authenticator app and save the recovery
codes. Then carry on from step 6 of [First start](../../DEPLOY.md#first-start).

**An error instead?** The install may still be running. `cloud-init status` says so, and
`tail -50 /var/log/cloud-init-output.log` shows how far it got.

## 6. Keep the key and the backups

**Save both keys** in your password manager, or as secrets in an Azure Key Vault that only you can read
([what they are](../keys.md)). With Run command:

```bash
docker exec officesentry-web-1 cat /keys/secrets.json
docker exec officesentry-worker-1 cat /tenant-keys/tenant-keys.json
```

**Backups are already on.** Office Sentry backs up its database every night at 03:30 in your timezone, and *Settings →
System status* alerts you when one fails or is overdue. Azure Backup copies the whole VM each day, keys included, so
keep access to the vault as tight as access to the VM. For copies with another provider, add
[Off-site backups](../backups.md#off-site-backups).

## Everyday

Run commands with **Run command**, in `/opt/officesentry`. If you'd rather use SSH, open port 22 to your own address and
sign in as `azureuser`.

<!-- since 2.27.0 -->
Made with the form? That account is locked, so stay with Run command.
<!-- /since -->

**Updating.** The easy way is to turn on the [Update button](../updating.md#the-update-button) once, then update from
*Settings → Updates*. By hand:

1. Read the [release notes](https://github.com/JackD99/OfficeSentry/releases).
2. Follow [Updating by hand](../updating.md#updating-by-hand) in `/opt/officesentry`.

**Changing settings.** Edit `/opt/officesentry/.env` ([When things run](../../DEPLOY.md#when-things-run)), then run
`docker compose up -d`.

**Is it working?** `docker compose ps` shows `web` and `worker` as healthy. *Settings → System status* shows the rest.

## Before you delete it

Once the server's address is gone, somebody else can claim Azure's free name, so take the old address out first:

1. In [Microsoft Entra](https://entra.microsoft.com), open **App registrations** and each app you made for Office Sentry: the
   one that reads clients, and any for staff sign-in, client sign-in or the add-ons.
2. Under **Authentication**, remove the redirect addresses that start with this server's address.
3. Using your own domain? Delete its **A** record too.

Then delete the resource group. Moving to a new server instead? [Restore a backup there](../restoring.md) first.
