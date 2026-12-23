# Kubernetes

Run Office Sentry on any Kubernetes cluster (AKS, EKS, GKE, k3s, RKE2, Talos and others) from the files in
[`v2/deploy/kubernetes`](../../deploy/kubernetes/), with `kubectl apply -k`. The portal and worker run side by side in one
pod, with one disk.

This guide assumes you already run a cluster. If you don't, [a small Linux server](../../DEPLOY.md#first-start) is much
less work.

> **Tested:** the files are checked against a Kubernetes 1.32 API server and pass the `restricted` Pod Security level, and
> the two containers were run in Docker the way the pod runs them. Not yet run on a full cluster or behind a real ingress.
> If something differs on yours, please [open an issue](https://github.com/JackD99/OfficeSentry/issues/new/choose).

## What's in the folder

| File | What it is |
|---|---|
| `kustomization.yaml` | the release to run, your settings, and the list of files below |
| `namespace.yaml` | the `officesentry` namespace, enforcing the `restricted` Pod Security level |
| `pvc.yaml` | the data volume: 20 GiB, `ReadWriteOnce`, on your cluster's default storage class |
| `deployment.yaml` | one pod: `web` (the portal, port 8000) and `worker`, sharing the volume, as user 10001 with a read-only root |
| `service.yaml` | the portal inside the cluster, port 8000 |
| `ingress.yaml` | HTTPS from outside, through your ingress controller |
| `httproute.yaml` | the same through the Gateway API, instead of `ingress.yaml` |
| `maintenance.yaml` | not applied by default: a pod for restoring a backup |

Three things to leave as they are:

- **One replica, with `Recreate`.** The worker must run exactly once, and the volume must never be in two pods.
- **Both containers in one pod.** They share a database, which needs one disk on one machine. The worker waits for the
  portal, because the portal upgrades the database first.
- **Block storage only** (`ReadWriteOnce`): Azure Disk (`managed-csi`) on AKS, EBS (`gp3`) on EKS, Persistent Disk
  (`standard-rwo`) on GKE, Longhorn, or `local-path` on a single-node k3s. Never Azure Files, EFS, NFS or another network
  share, which [can damage the database](README.md#what-every-platform-needs).

The keys come from Secrets you create in step 2. They aren't in any of these files, or in the volume or its backups.

## 1. Get the files and set them

Copy the folder, for example into your own GitOps repository, and open it:

```bash
git clone --depth 1 https://github.com/JackD99/OfficeSentry.git
cp -r OfficeSentry/v2/deploy/kubernetes officesentry && cd officesentry
```

Then change three files:

| File | Set |
|---|---|
| `kustomization.yaml` | `newTag`: the [release](https://github.com/JackD99/OfficeSentry/releases) to run. Under `configMapGenerator`: `OFFICESENTRY_BASE_URL` (the address people will use) and `OFFICESENTRY_TIMEZONE`. Any other setting from [`.env.example`](../../.env.example) is one more line there |
| `pvc.yaml` | the size ([How much disk](../server-size.md)), and `storageClassName` if your default class isn't block storage |
| `ingress.yaml` | your domain (twice), your controller's `ingressClassName`, and the cert-manager issuer in the annotation. No cert-manager? Remove the annotation and put your own certificate in the `officesentry-tls` Secret |

Using the Gateway API? Set your Gateway in `httproute.yaml`, and list it in `kustomization.yaml` instead of
`ingress.yaml`.

## 2. Create the keys Secret

There are two Secrets: one both containers use, and one only the worker is given
([why](../keys.md#the-workers-own-keys)). If you use External Secrets, Sealed Secrets or your cloud's key vault, make the
same two from there instead.

```bash
kubectl create namespace officesentry
kubectl -n officesentry create secret generic officesentry-keys \
  --from-literal=OFFICESENTRY_SECRET_KEY="$(openssl rand -base64 48 | tr -d '\n')" \
  --from-literal=OFFICESENTRY_ENCRYPTION_KEYS="$(openssl rand -base64 32 | tr '+/' '-_')"
kubectl -n officesentry create secret generic officesentry-tenant-keys \
  --from-literal=OFFICESENTRY_TENANT_KEYS="$(openssl rand -base64 32)"
```

**Save all three values in your password manager now.** Without the encryption key, a backup or the volume can't be read on
a new cluster. These print them:

```bash
kubectl -n officesentry get secret officesentry-keys -o go-template='{{range $k, $v := .data}}{{$k}}={{$v | base64decode}}{{"\n"}}{{end}}'
kubectl -n officesentry get secret officesentry-tenant-keys -o go-template='{{range $k, $v := .data}}{{$k}}={{$v | base64decode}}{{"\n"}}{{end}}'
```

**Updating from before 2.8.0?** Create `officesentry-tenant-keys`, then apply the release's files. Without it Office Sentry
still runs, but the certificates that sign in to your clients are encrypted with the key both containers have.

## 3. Apply

```bash
kubectl apply -k .
kubectl -n officesentry rollout status deploy/officesentry --timeout=15m
```

Then get the first admin's link:

```bash
kubectl -n officesentry logs deploy/officesentry -c web | grep "No admin account yet"
kubectl -n officesentry exec deploy/officesentry -c web -- python -m officesentry setup-link   # prints it again
```

Open it, create the admin with two-step sign-in, and carry on from step 6 of [First start](../../DEPLOY.md#first-start).

## The ingress and the visitor's address

Sign in, then check that *Settings → Activity log* shows your own address. If it shows a node's or the load balancer's, fix
the ingress controller's Service: on a cloud load balancer it usually needs `externalTrafficPolicy: Local`, or the load
balancer has to pass the address on with the PROXY protocol. Don't raise `OFFICESENTRY_TRUSTED_PROXIES`; 1 is right for one
controller or gateway.

If your controller limits requests by default, allow 120 seconds (a long PDF can take a minute) and bodies of at least
2 MB.

## Everyday commands

The other guides write commands as `docker compose exec web python ...`. Here, that's:

```bash
kubectl -n officesentry exec deploy/officesentry -c web -- python -m officesentry <command>
```

| Task | How |
|---|---|
| A backup now | `kubectl -n officesentry exec deploy/officesentry -c worker -- python -m officesentry backup` |
| What the backups did | `... -c web -- python -m officesentry backup-status` |
| A copy of a backup on your machine | `kubectl -n officesentry cp -c web <pod>:/data/backups/<file>.db.gz ./<file>.db.gz` (`kubectl -n officesentry get pods` names the pod) |
| The support package | `kubectl -n officesentry exec deploy/officesentry -c web -- python -m officesentry support-package --out - > support.zip` |
| The worker's log | `kubectl -n officesentry logs deploy/officesentry -c worker` |

**Backups run by themselves** every night at 03:30 into `/data/backups`, and the last 7 are kept ([Backups](../backups.md)).
They're on the same volume as the data, so keep copies elsewhere too: volume snapshots (your cloud's, or Velero), or a
scheduled job of your own that copies the newest file out with `kubectl cp`.

<!-- since 2.9.0 -->
**To have the worker [sign them](../backups.md#signed-backups),** add a signing key to its own Secret, which the portal is
never given, then restart the pod:

```bash
kubectl -n officesentry patch secret officesentry-tenant-keys \
  -p "{\"stringData\":{\"OFFICESENTRY_BACKUP_SIGNING_KEY\":\"$(openssl rand -base64 32)\"}}"
kubectl -n officesentry rollout restart deploy/officesentry
```

[Cloud copies](../backups.md#cloud-copies) need that key. To have the worker test them each week, make a key with
`age-keygen` and add its `AGE-SECRET-KEY-1...` line to the same Secret as `OFFICESENTRY_BACKUP_OPENING_KEY`.

**Installed before 2.9.0?** These files used to have a CronJob for a nightly backup. The worker's own replaces it, so
delete it: `kubectl -n officesentry delete cronjob officesentry-backup`.
<!-- /since -->

## Updating

1. Read the [release notes](https://github.com/JackD99/OfficeSentry/releases), above all **Action required**, **New
   Microsoft permissions** and **Database upgrade**.
2. Change `newTag` in `kustomization.yaml`.
3. Apply again:

   ```bash
   kubectl apply -k .
   kubectl -n officesentry rollout status deploy/officesentry --timeout=15m
   ```

The portal is down while the database is upgraded: seconds for a small one, minutes for a large one, and the pod allows up
to 15. A running collection gets two minutes to finish first.

## Restoring a backup

An Administrator can restore a copy on *Settings → Backups* ([Restoring a backup](../restoring.md)). When the portal won't start: <!-- since 2.9.0 -->

1. Stop Office Sentry:

   ```bash
   kubectl -n officesentry scale deploy/officesentry --replicas=0
   ```

2. In `maintenance.yaml`, set `image:` to the release you run. Start that pod, and copy a backup in if it isn't already in
   `/data/backups`:

   ```bash
   kubectl apply -f maintenance.yaml
   kubectl -n officesentry wait --for=condition=Ready pod/officesentry-maintenance
   kubectl -n officesentry cp ./officesentry-20261005-033000.db.gz officesentry-maintenance:/data/restore.db.gz
   ```

3. Restore it ([what it checks and keeps](../restoring.md)):

   ```bash
   kubectl -n officesentry exec officesentry-maintenance -- python -m officesentry restore /data/restore.db.gz
   ```

4. Start again:

   ```bash
   kubectl -n officesentry delete pod officesentry-maintenance
   kubectl -n officesentry scale deploy/officesentry --replicas=1
   ```

**On a new cluster,** first create both Secrets with the values you saved, not new ones, and [apply](#3-apply). Then restore
as above. Without the right `officesentry-tenant-keys` value the worker won't start, and its log says which key it needs.

## Changing the keys

**The encryption key,** in `officesentry-keys`:

1. Put the new key in front of the old one (`new,old`).
2. Restart the pod: `kubectl -n officesentry rollout restart deploy/officesentry`.
3. Run `... -c web -- python -m officesentry rotate-keys`.
4. Remove the old key from the Secret and restart again.

**The worker's key,** in `officesentry-tenant-keys`:

1. Put the new key in front of the old one (`new,old`) and restart the pod.
2. Wait until `... -c worker -- python -m officesentry tenant-keys` says everything is sealed to the new key.
3. Remove the old key from the Secret and restart again.

Save the new value in your password manager either way ([Rotating keys](../keys.md#rotating-keys)).
