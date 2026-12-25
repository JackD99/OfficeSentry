# The two key files

**Save both files in your password manager, away from the server and its backups.** A backup is no use on a new server
without them.

| File | What it opens | Print it with |
|---|---|---|
| `secrets.json` | Two-step sign-in secrets, mail passwords, the staff sign-in certificate and the other stored secrets | `docker compose exec web cat /keys/secrets.json` |
| `tenant-keys.json` | The certificates that sign in to your clients | `docker compose exec worker cat /tenant-keys/tenant-keys.json` |

Run each command in the folder with `docker-compose.yml` and save the line it prints.

**Save them again** whenever they change:

- after `rotate-keys --new`, which changes both;
- after updating to 2.8.0, which makes `tenant-keys.json`.
- after updating to 2.10.0, once the first backup is made: it adds the key that signs backups to `tenant-keys.json`;
- on the day you connect cloud storage for backups, which adds a key to `tenant-keys.json` too.

**Keep them apart from the backups.** Anyone with a backup and the keys can read what's in it. Without the keys, they
can't read the passwords and certificates, though your clients' collected data is still readable.

<!-- since 2.19.0 -->
**Once they're saved, say so** under *Settings → System status → Ready for real clients*. It shows the commands for your
server, never the keys, and asks again when there's a new key to save.
<!-- /since -->

## Where the keys are

Each file is in a Docker volume of its own, so the data volume and the backups on the server never hold a key.

- `secrets.json` is in the volume `officesentry-keys`, at `/keys/secrets.json`.
- `tenant-keys.json` is in the volume `officesentry-tenant-keys`, at `/tenant-keys/tenant-keys.json`. Only the worker is
  given it.

An install from before 2.1.0 kept `secrets.json` in the data volume. The portal moves it the first time it starts on a
newer version, and logs **Moved the key file**.

[Cloud copies](backups.md#cloud-copies) are the one exception. Each has the `secrets.json` from the same time with it,
encrypted so that only your recovery key opens it. The copies on the server and the restic ones never have it.

**Without Docker**, `secrets.json` stays in the data folder unless `OFFICESENTRY_SECRETS_FILE` names another place. The
portal and the worker run as the same user there, so a second file would hide nothing from the portal, and `secrets.json`
opens everything.

## The worker's own keys

Whoever has the private key of the certificate that signs in to your clients can read every client that approved the
app, from anywhere. Only the background worker needs it. So from 2.8.0 it's encrypted to a key only the worker has.
Someone who breaks into the portal, the part that faces the internet, doesn't get it from there.

There's nothing to set up beyond using the release's own `docker-compose.yml`. The worker makes the file the first time
it starts on 2.8.0, and encrypts the keys you already have. To see how they're kept now:

```bash
docker compose exec worker python -m officesentry tenant-keys
```

**Never give the portal this file.** Don't put `OFFICESENTRY_TENANT_KEYS` or `OFFICESENTRY_TENANT_KEYS_FILE` in `.env`:
both containers are given `.env`, so the portal would have the key too. *Settings → System status* warns you if the
portal can see it. If it ever could, put that right, then [change the keys](#rotating-keys).

**The staff sign-in and mail apps** have certificates of their own. Their keys stay under `secrets.json`, because the
portal uses them to sign staff in and to send mail.

**Services you connect** (a PSA or a documentation tool) have their keys encrypted to the worker as well, each tied to its
service and address. If `tenant-keys.json` is lost, enter those keys again on the service's settings page.

**Older backups.** Backups made before 2.8.0, and the `pre-upgrade-*` copy, still hold the certificate keys encrypted
with `secrets.json`. To make sure those keys can't sign in to anything, replace the certificate once you're on 2.8.0
(*Settings → App connection → Replace this certificate*), and remove the old one from the app registration at its last
step. Those copies still hold your clients' data, so protect or delete them as before.

## Lost keys

**Lost `tenant-keys.json`, with no copy?** Nothing collected is lost, but the certificates have to be replaced. The
worker won't start until they are, and its log (`docker compose logs worker`) names the key it needs. With the portal
running:

1. Stop the worker, and see which app connections are affected. This changes nothing yet:

   ```bash
   docker compose stop worker
   docker compose run --rm --no-deps worker python -m officesentry tenant-keys --lost
   ```

2. Run the second command again with `--yes` at the end. It makes each connection a new certificate.
3. Download each one (*Settings → App connection → Download .cer*) and add it to the app registration in Entra
   (*Certificates & secrets → Certificates → Upload certificate*).
4. Start the worker with `docker compose up -d`, and save a copy of the new `tenant-keys.json`.

Your clients don't have to approve anything again.

**Lost `secrets.json` as well?** Then you also enter or make again the passwords and keys for mail, alerts, Autotask and
Microsoft sign-in, and everyone sets up two-step sign-in again.

## Rotating keys

If a key may have leaked, such as a lost backup together with `secrets.json`, replace both keys:

```bash
docker compose exec worker python -m officesentry rotate-keys --new
docker compose restart
```

Then **save both files again**. Everyone has to sign in again.

This makes new keys, re-encrypts every stored secret with them and drops the old ones. If the database holds an
encrypted value the command doesn't recognise, it stops and changes nothing. Three things it doesn't do:

- **It doesn't stop a leaked certificate.** Anyone who has its private key can sign in until the certificate is deleted
  from the app registration in Entra. Replace it too (*Settings → App connection → Replace certificate*), as in
  [If a certificate or key leaks](../../SECURITY.md#if-a-certificate-or-key-leaks).
- **It doesn't change old backups.** They're still encrypted with the old key.
- **In the portal's container it does half the job.** Run with `web` in place of `worker`, it changes everything except
  the clients' certificate keys, and says so. Before 2.8.0 there was only the one key file, and `web` was right.

It also changes the key that signs backups and the one the weekly test of cloud copies uses. Copies signed with the old
key are still accepted. If that key may have been stolen, add `--distrust-old-backups`:
[Signed backups](backups.md#signed-backups) says what that does.

**Keys in environment variables?** Put the new key first in `OFFICESENTRY_ENCRYPTION_KEYS`, run `rotate-keys` without
`--new`, then remove the old key. For the worker's keys, put a new one first in `OFFICESENTRY_TENANT_KEYS`, restart the
worker, and remove the old one a few minutes later.

**Rotated the keys on a very early version?** It left the alert webhook out. Enter the webhook's URL and secret again
under *Settings → Alerts*.
