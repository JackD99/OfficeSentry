# Backups

Office Sentry backs itself up every night without being asked, and keeps the last 7 copies. But those copies are on the
same server as the data. So do three things once:

1. **[Save the two key files](keys.md)** in your password manager. A backup is no use on a new server without them.
2. **[Send a copy somewhere else](#keep-a-copy-somewhere-else)**, so losing the server doesn't lose the data.
3. **[Check that it restores](#restore-drill).** A backup is only proven once it has been restored.

<!-- since 2.19.0 -->
*Settings → System status → Ready for real clients* keeps these three on a list until they're done, with the rest of what a
safe server needs.
<!-- /since -->

Need to put one back? [Restoring a backup](restoring.md).

## What happens by itself

The worker backs up the database at 03:30 every night (in `OFFICESENTRY_TIMEZONE`) into `/data/backups`, in the
`officesentry-data` volume. Each copy is checked, then compressed to a third to a half of the database's size.

To change when, or how many it keeps, set these in `.env` and run `docker compose up -d`:

| Setting | Default | What it does |
|---|---|---|
| `OFFICESENTRY_BACKUP_CRON` | `30 3 * * *` | When, as cron (minute hour day month weekday), or `off` |
| `OFFICESENTRY_BACKUP_KEEP` | `7` | How many copies the worker keeps |

It only ever deletes copies it made itself, and makes its own copy whatever else is in the folder.

**Is it working?** *Settings → System status* says when the last backup worked, and
`docker compose exec web python -m officesentry backup-status` says the same on the server. Your team gets a system
alert when a backup fails or is overdue.

*Settings → Backups* shows each copy on the server and when the next one is due. An Administrator can change how often it
backs up, when, and how many copies to keep. What's saved there is used instead of the two settings in `.env`.

The team also gets an alert when a copy is less than half the size of the one before, or when the newest copy is changed
or goes missing. After an unusually small copy, the worker deletes no older ones until a copy is its usual size again.

### What's in a backup

The database, and an `events` folder beside the copies: a compressed copy of each activity history file, copied again
only when it changed. Keep the two together, because a restore takes the history from that folder. If you back up the
volume some other way, include `/data/events`.

<!-- since 2.24.0 -->
The rows the worker keeps ready for *Every row* are left out. It makes them again after a restore.
<!-- /since -->

**Room on the disk.** While a copy is being made, the uncompressed one needs room next to it. If the disk is short of
about one and a half times the database's size, the backup stops and says so.

## Make one now

Press **Back up now** on *Settings → Backups*. Anyone whose role includes *System* can. The last 3 of these are kept
beside the nightly ones, so pressing it never pushes a nightly copy out. Copies can't be downloaded in the portal,
because each holds every client's data.

Or, on the server:

```bash
docker compose exec worker python -m officesentry backup
```

It's safe while Office Sentry is running. The command keeps the last 7 copies; `--keep 14` keeps more.

## Keep a copy somewhere else

Pick one of these. For the first two, use a different company from the one that runs your server, so one account problem
can't take both.

- **[Cloud copies](#cloud-copies)**: set up in the portal, and locked so that nobody can delete them. Start here.
- **[Off-site backups](#off-site-backups)**: encrypted copies sent by a job on the server, set up on the command line.
- **[Another folder or disk](#another-folder-or-disk)**: a folder on the server or a network share, such as a NAS.

<!-- since 2.19.0 -->
*Settings → Backups* warns you while every copy is on the server. It sees cloud copies and off-site backups for itself. If
you copy the folder yourself, say so under *Settings → System status → Ready for real clients*.
<!-- /since -->

## Cloud copies

Every backup also goes to cloud storage of your own: Backblaze B2, Wasabi, Amazon S3, Hetzner Object Storage or other
S3-compatible storage. Someone who takes over a server usually goes for its backups next, so:

- **Copies are locked.** With *Object Lock* on, the storage itself refuses to delete or change a copy for 30 days,
  whoever asks.
- **Copies are encrypted before they leave the server**, with [age](https://age-encryption.org). The storage provider
  can't read them.
- **You hold the recovery key.** Your browser makes it when you connect, and only its public half reaches the server.

Cloud copies are new in 2.10. Connecting, locking, sending a copy and opening it again have been tried on a real account at
Azure. The other providers have only been tested with a stand-in, and nobody has restored a whole server from a real provider
yet. Keep another copy off the server until *Settings → Backups* says one of yours was tested.

### Set it up

You need to be an Administrator.

1. **Make a bucket with *Object Lock* on.** Most providers can only turn it on when the bucket is made. Without it copies
   still go up, and the page says they aren't locked.
2. **Make a storage key for that one bucket.** It has to list, read, write and delete files with their versions, and read
   and set how long they're locked. *Settings → Backups → Connect cloud storage* has the steps for each provider. Enter
   the bucket and the key on that page.
3. **Press *Copy* there and save the note in your password manager.** It has the recovery key and everything else you'd
   need on a new server. Nobody can recover the key for you.
4. **Press *Connect*.** The worker stores a small locked file, reads it back and tries to delete it, so you see at once
   whether it works.
5. **Save `tenant-keys.json` again** the same day, because connecting adds a key to it:

   ```bash
   docker compose exec worker cat /tenant-keys/tenant-keys.json
   ```

The file is locked for 30 days, as a copy is, and the worker also stores another over it, to see that the first is still
there. Then it deletes the other one, which isn't locked. If the storage refuses that too, it may not be the lock that
protects the first, so the page says the lock isn't confirmed. This check is new in 2.10. It has been tried on a real
Azure account, and at the other providers only on a stand-in. If the page says *not confirmed* on a bucket you know is locked, copies still go up:
please [say so](https://github.com/JackD99/OfficeSentry/issues/new/choose).

**The first copy goes a day later.** Otherwise someone signed in as an Administrator could have every client's data sent
to storage of theirs within a minute. The page says when it goes, and backups on the server carry on meanwhile. To send
it without waiting, run this on the server. It shows where copies would go, and asks first:

```bash
docker compose exec worker python -m officesentry cloud-send-now
```

*Settings → Backups* shows the same command, with a *Copy* button, for as long as there's a wait.

After that each backup goes up when it's made. Once a week the worker downloads the newest cloud copy, opens it and
checks the database in it. The team gets a system alert when any of that fails.

To try one without waiting for the week, press *Test the newest copy* under *Cloud storage*. It's the same test.
It downloads the whole copy, so one that passed isn't tested again within the hour.

**Back up now** asks where to once cloud storage is connected:

- **Server and cloud** makes a backup on the server and sends it to the cloud when it's done. In the first day it stays on
  the server, and the newest backup is sent when the day is over.
- **Server only** makes one that isn't sent, now or later. The list of copies marks it *Server only*. The scheduled
  backups still go to the cloud. If a scheduled one was due at that moment, this one takes its place and is sent.
- **Send the newest to the cloud** makes no new backup. It's there when the newest isn't in the cloud yet, and also sends
  one that was made for the server only.

### Azure Blob Storage

Tried on a real Azure account in December 2026, with version-level immutability and the Cool tier: Office Sentry connected,
confirmed the lock, sent a copy, and downloaded and opened it again. Restoring a whole server from Azure hasn't been tried
yet. When you connect, Office Sentry checks your container and says what it can't confirm.

Use a storage account of your own company's,
never one in a client's subscription, with versioning for blobs on and without a
hierarchical namespace. Its word for a bucket is a container, and for Object Lock
*version-level immutability support*: turn that on under *Advanced* when you make
the container. Instead of a key ID and a secret key it takes a *SAS token* for that
container alone, which you make in Cloud Shell in the Azure portal:

```bash
az storage container generate-sas --account-name <account> --name <container> --permissions rwdxli --expiry 2028-12-31 --https-only --auth-mode key -o tsv
```

The storage account's own key isn't accepted, because it opens everything else in
the account too. A token has an end date. A month before it, the team gets a
system alert: make a new one and enter it under *Change*. To withdraw one sooner,
regenerate the account key it was made with (`key1`, unless you chose the other),
which ends every token made with that key.

### If you get an email that you didn't expect

Every Administrator is emailed straight away when storage is connected or changed, whatever alerts are switched on.
**If it wasn't one of you, press *Stop cloud backups*** in that email or at the top of *Settings → Backups*, then find
out who was signed in.

The button in the email works without signing in, for that one change and until copies go, and does nothing else. Anyone
who can read the alert can press it, so send security alerts only to places your Administrators read. Turning cloud
backups on again needs the storage key.

**An alert about files Office Sentry didn't store** means someone else may have your storage key. They can't delete or
change a locked copy, but they can store files of their own beside yours, and the worker looks for those each night. Make
a new key at your provider, delete the old one there and enter the new one under *Change*. The alert ends with the next
backup after that.

### What's in a copy, and for how long

Each copy has the database, the activity history and `secrets.json`, encrypted so that only your recovery key opens it.
The worker's own `tenant-keys.json` is never in any copy, so [keep that yourself](keys.md).

Every copy is kept for 30 days, then the first of each month for a year. Your provider charges for the space. A deleted
client stays in the copies made before until they go, and a locked copy can't be deleted sooner.

### Changing the recovery key

Every recovery key has a short *key code*, such as `x7q2-9mfa-t4ke`. It's in the note you saved and under *Recovery key* on
*Settings → Backups*. If the two are the same, your note is for the key in use. A note saved before 2.14 has no code: use
*Check I still have it* on the page, which checks the key itself in your browser. The code is no secret.

Press *Make a new one* on the page. The new key opens the copies made from a day after you save it.

- **You lost the old one:** copies go on meanwhile under the old key.
- **Somebody else may have it:** say so on the page. No new copy opens with the old key, and nothing goes to the cloud
  until the day is over. Change the storage key at your provider too, because the copies already there still open with the
  old recovery key.

Keep the old key for a year yourself, for the same reason.

### Keys from the environment

Where the worker's keys come from the environment (Kubernetes, a container manager), make one for the weekly test with
`age-keygen`. Give the worker, never the portal, its `AGE-SECRET-KEY-1...` line as `OFFICESENTRY_BACKUP_OPENING_KEY`.
Without one, copies still go up and aren't tested. `rotate-keys --new` in the worker's container changes this key too.

To get a copy back: [Restoring from the cloud](restoring.md#restoring-from-the-cloud).

## A copy of the activity log

Someone who takes over the server can also change its activity log. With cloud
storage connected, you can have each entry copied there as it's written: *Settings
→ Backups → Copy of the activity log → Turn it on* (Administrators only). It's off
until you do. It's new in 2.10 and hasn't been tried on a real provider's storage
yet, only on a stand-in.

- **When:** once a minute, if there's anything new, also during a lockdown. In the
  first day after the storage is connected or changed nothing goes, and then all
  of it does.
- **What:** each entry's number, time, person, action, client, address and detail.
  Anything that looks like a password, token or key is taken out first. An entry
  that counts something, such as refused sign-ins, goes when it's written and again
  when its hour is over.
- **Who can read it:** only somebody with the recovery key. This server can't.
- **How long:** with Object Lock, nobody can delete a file for 90 days. After that,
  somebody in control of this server could, because its storage key may delete. The
  worker deletes files after a year. A lifecycle rule at your provider that does the
  same also covers a server that's gone.
- **Names stay in it** for up to a year after you delete a person or a client here.
  Say so in your own privacy notice if you turn it on.

Every Administrator is told when it's turned on or off. When it's turned off, the
entries up to that one still go. They're told within a minute when entries that were
already copied were changed or are gone from the log on the server, when an entry
has a number Office Sentry never gives, and when something in the database keeps the
copy from being made. They're told within a day when the last file is gone from the
storage. The team gets a system alert when the storage couldn't be reached for three
hours. New entries wait on the server meanwhile.

**What it can't do:** someone in control of the server can stop new entries, or have
false ones sent, from then on. An entry they take out within the minute, before it's
copied, may leave no trace: if it was the newest, its number is used again. What had
gone before stays as it was.

To read it, use any computer with Docker, not a server that may have been broken
into. Have the note you saved with your recovery key to hand:

```bash
docker run -it --name activity-log ghcr.io/jackd99/officesentry:2 python -m officesentry cloud-log /data/activity-log.csv
docker cp activity-log:/data/activity-log.csv .
docker rm -v activity-log
```

It asks for each part of the note and how many days back to look, and saves one file
that opens in Excel. It says when files are missing, were replaced or don't come
from your server, and when numbers are missing because entries were gone from the log
before they could be copied. The last thing it can't know: whether more happened after the last file. If
the worker's keys or the recovery key were changed in that time, it asks for the
ones from the older note too.

## Off-site backups

A job on the server sends encrypted copies to any S3-compatible storage, such as Backblaze B2, Wasabi, Cloudflare R2,
Hetzner Object Storage, AWS S3 or MinIO. It uses [restic](https://restic.net), which encrypts everything with a password
you choose before it leaves the server. The provider only ever sees scrambled data.

It costs little: with 100 clients and 19,000 accounts, about 70 GB in all, or about 50 cents a month at B2's published
price in December 2026.

### Set it up

1. **Make the storage.** On Backblaze B2 (backblaze.com, free to sign up): *B2 Cloud Storage → Buckets → Create a Bucket*,
   a name such as `yourmsp-officesentry-backups`, **Private**, encryption off (restic encrypts already). Note the
   **Endpoint** shown on the bucket, such as `s3.eu-central-003.backblazeb2.com`.
2. **Make a key for it.** *Application Keys → Add a New Application Key*, name `officesentry`, **allow access to** that
   bucket only, **Read and Write**. Copy the **keyID** and **applicationKey**. B2 shows the second only once.
3. **Make the backup password**: a long random one from your password manager, with no `'` in it. **Save it there, next to
   your key files.** Without it nobody can read the off-site copies, you included.
4. **Put the settings in a file** named `.env.backup` next to `docker-compose.yml`, each value in single quotes. The
   repository is `s3:https://`, the endpoint, `/`, the bucket name and `/officesentry`:

   ```
   RESTIC_REPOSITORY='s3:https://s3.eu-central-003.backblazeb2.com/yourmsp-officesentry-backups/officesentry'
   RESTIC_PASSWORD='the password from step 3'
   AWS_ACCESS_KEY_ID='the keyID'
   AWS_SECRET_ACCESS_KEY='the applicationKey'
   ```

   Then make it readable only by you: `chmod 600 .env.backup`. Only restic's own container reads it; the portal never
   sees it.
5. **Get the job.** In the same folder, with the version you run in place of `<version>`:

   ```bash
   mkdir -p deploy
   curl -fsSL -o deploy/jobs.sh https://github.com/JackD99/OfficeSentry/releases/download/v<version>/jobs.sh
   ```

   Releases have this file from 2.4.0. Before that, copy `v2/deploy/jobs.sh` from the release's source.
6. **Send the first copy**, as a user who can run `docker`:

   ```bash
   OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh now
   ```

   **You should see** a line like `snapshot 1a2b3c4d saved`.
7. **Prove it restores**, with `drill` in place of `now` ([Restore drill](#restore-drill)).
8. **Schedule it**, with `schedule` in place of `now`. That adds the nightly and weekly lines to your crontab. Its log is
   `jobs.log` in the same folder.

### What it does

Every night at 03:45, server time, it takes the copy the worker made in the last hour, or makes one, and sends the
backups folder to the storage. It keeps one copy a day for two weeks, one a week for two months and one a month for a
year. Only the backups folder goes: never the live database, and never `secrets.json` or `tenant-keys.json`.

**To hear about a failed backup even when the whole server is down**, add a free check at
[Healthchecks.io](https://healthchecks.io) (period 1 day, grace 2 hours). Put its ping address in `.env.backup` as
`BACKUP_PING_URL='https://hc-ping.com/...'`. Every nightly run pings it, or its `/fail` address when something failed.

Lost the server? [Restoring from the off-site copy](restoring.md#restoring-from-the-off-site-copy).

## Another folder or disk

A copy in the data volume is lost with the volume. To back up into a folder on the server, or a network share mounted on
it:

1. Create the folder for the container's user (uid 10001):

   ```bash
   sudo mkdir -p /srv/officesentry-backups && sudo chown 10001 /srv/officesentry-backups
   ```

2. Add a `docker-compose.override.yml` next to `docker-compose.yml`, then run `docker compose up -d`:

   ```yaml
   services:
     web:
       volumes: ["/srv/officesentry-backups:/backups"]
     worker:
       volumes: ["/srv/officesentry-backups:/backups"]
   ```

3. Back up into it every night at 03:30: add this line with `crontab -e`, with your own folder for `/opt/officesentry`:

   ```
   30 3 * * * cd /opt/officesentry && docker compose exec -T worker python -m officesentry backup --dir /backups --keep 14
   ```

The worker still makes its own nightly copy as well.

## Restore drill

Every Sunday at 04:30, server time, the off-site job checks the storage and restores the newest database copy the worker
signed into a scratch volume. Office Sentry opens it read-only, runs SQLite's integrity check and counts the clients. It
never touches the live database, and it deletes the scratch volume afterwards. The result is the **Restore check** on
*System status*.

To run it now, in the folder with `docker-compose.yml`:

```bash
OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh drill
```

**You should see** a last line like this one. The client count and the newest collection should match what the portal
shows:

```
OK: officesentry-20261009-034500.db.gz opens and passes SQLite's integrity check; database version 26, 12 clients, newest collection 2026-10-09 02:14
```

It also looks for missing months of activity history (sign-ins, directory changes, files and mailbox events). The
drill compares the files in the off-site storage with the list the worker made when it backed them up, without
downloading them, and `check-backup` on the server also checks that each is unchanged. The check fails, and names the
months, when one is gone. The drill also fails when the off-site copy has no activity history at all, or no list of it,
though the logs were read. When a month was already gone from the server before the backup, the line after `OK` says
*There's nothing for sign-ins for August 2026*: look for it in an older copy, unless your clients really had nothing
that month. Every restore says the same about the copy it puts back, and one from *Settings → Backups* says it before
you start.

Once a year, rehearse the whole [recovery](restoring.md) on a scratch server, so you know the steps before you need them.

## Deleted clients stay in backups

When you delete a client, the worker erases its data from the database and the activity history files on the server within
minutes. If that fails, *System status* shows **Deleted clients** as needing attention and the team is alerted.

Backups keep everything that was in the database when they were made. The client's data stays in them until they're
replaced: nightly copies after as many as you keep, `pre-upgrade-*` and `pre-restore-*` copies only when 3 newer ones
replace them. It also stays in any copies you took off the server. If the client asks for their data to be erased, delete
those copies too.

## Signed backups

The portal and the worker share the data volume, so someone who got into the portal could leave a file of their own in the
backups folder, or change one that's there. So the worker signs each copy with a key only it has. The signature is a small
file beside the copy (`<copy>.sig`), and covers its name, when it was made and every byte of it. The worker also keeps its
own list of its copies, where the portal can't write.

What that means for you:

- *Settings → Backups* lists files the worker didn't make apart from its own. They never count as a backup.
- `restore` refuses a copy that was changed or isn't signed, and `check-backup` says whether the worker made it. Activity
  history files the worker didn't make aren't put back.
- **Copies from before 2.10.0 aren't signed.** If you know where one came from, add `--unsigned`.
- **A signed copy isn't restored without the key that checks it.** Put back the newest `tenant-keys.json` you saved first.
- The restore drill and the off-site restore take the newest copy by its signature, not by the date in its name. If the
  off-site copy has none that's signed, `bash deploy/jobs.sh restore --unsigned` goes by the name.
- The backups folder has to be a folder, not a link to one: the worker saves nothing through a link. To keep it elsewhere,
  mount it there.
- Run backup commands with `worker`, not `web`, because only the worker's container has the key.

A signature proves who made a copy and when, not that the data in it was good. Someone who could change the live database
could change what the next copy holds, so after a break-in pick a copy from before it.

**The key** is in `tenant-keys.json`. The worker adds it at its first backup on 2.10.0, so
[save that file again](keys.md) after updating. Where the worker's keys come from the environment, give the worker, never
the portal, one as `OFFICESENTRY_BACKUP_SIGNING_KEY` (`openssl rand -base64 32` makes one). Without it, backups work but
aren't signed. To change it, put the new key first and keep the old one after a comma while there are copies signed with
it.

**If the key may have been stolen**, run `rotate-keys --new --distrust-old-backups` in the worker's container. If
the key comes from the environment, put only the new one there, restart the worker and leave out `--new`. Every copy
on the server from before then shows as not made by the worker and can't be restored from the portal, so make a new backup
straight away. Two kinds of copy stay, because the worker has its own record of them: cloud copies it both made and
stored, and the safety copy from a restore. Cloud copies it knew only by their signature can't be restored from the portal
either. Those are ones it found in the storage after cloud backups were turned off and on again, or sent from a file put
back in the backups folder.

## The copy made before an upgrade

Before an upgrade that changes the database, the portal saves a copy as
`/data/backups/pre-upgrade-v<old>-to-v<new>-<time>-from-<release>.db`, while it's down and before the upgrade starts.
`<release>` is the Office Sentry version that copy goes with. The last 3 are kept. It isn't compressed, so the older
version you'd go back to can always restore it. If the copy can't be made, on a full disk say, the portal doesn't upgrade
and says why.

## The status file

Every run writes how it went to `/data/backup-status.json`, wherever the copy goes, if you want your own monitoring to
read it:

```json
{"local":         {"ok": true,  "last_attempt": "2026-10-09T03:45:02Z", "last_success": "2026-10-09T03:45:02Z",
                   "detail": "officesentry-20261009-034500.db.gz, 412 MB", "error": ""},
 "offsite":       {"ok": false, "last_attempt": "2026-10-09T03:46:10Z", "last_success": "2026-10-08T03:46:01Z",
                   "detail": "", "error": "restic couldn't reach the bucket"},
 "restore_check": {"ok": true,  "last_attempt": "2026-10-05T04:30:00Z", "last_success": "2026-10-05T04:30:00Z",
                   "detail": "the latest off-site copy restores and opens", "error": ""}}
```

A nightly copy (`local`, `offsite`) counts as overdue after 26 hours, and the weekly restore check after 8 days. A job
that has never run isn't listed and isn't alerted on.
