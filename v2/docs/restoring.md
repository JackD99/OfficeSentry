# Restoring a backup

Which of these is it?

| What happened | What to do |
|---|---|
| The portal won't start, or you're on the server already | [Restore on the server](#from-the-server) |
| The server is gone, and you send off-site copies with `deploy/jobs.sh` | [Restore from the off-site copy](#restoring-from-the-off-site-copy) |
| An update went wrong | [Roll back the update](updating.md#rolling-back-an-update) |
| Nothing is broken, but you want a different server | [Move to a new server](#moving-to-a-new-server) |

**Something was lost, but the portal works?** [Restore from the portal](#from-the-portal), with nothing to type on the
server.

**The server is gone, and you have cloud copies?** [Restore from the cloud](#restoring-from-the-cloud).

**Someone broke in?** Start with [If someone gets in](if-someone-gets-in.md). If the server itself was taken over, build
a new one rather than restoring on it.

You'll need the [two key files](keys.md) you saved for anything but a restore on the same server. Your clients' Microsoft
365 isn't touched by any of this.

## From the portal

This works for copies the worker made and signed, on the server or in your [cloud storage](backups.md#cloud-copies). You
need to be an Administrator.

1. On *Settings → Backups*, press **Restore** beside a copy, then **Look into it**. The worker opens the copy, checks it
   and tries the whole restore to one side. Then it lists what you'd lose (clients and accounts added, notes, sent reports
   and settings changed since) and who could see or do more than they can today. Nothing is changed yet.
2. Say why you're restoring:
   - **Something was lost or went wrong** keeps everyone's password, role and clients, and what your clients' own people
     see, as they are today.
   - **Someone broke in** puts access back to what it was in the copy, and resets every password, two-step sign-in, API
     token and auditor link. Choose a copy from before the break-in.

   Clients you've deleted since stay deleted unless you tick them.
3. Type `restore` and give your password. The worker makes a safety copy of today's data, closes Office Sentry for a few
   minutes (everyone sees a page that says so), puts the copy in place and signs everyone out. After a break-in, the
   browser you asked from is taken to choose a new password.
4. Go down the list it shows afterwards. It tries signing in to Microsoft 365 for each client. You look over who has
   access and who gets emails they didn't get just before, and choose which of the emails that came due meanwhile still go.
   After a break-in it also links to *Replace every key*, because the keys in the copy (mail, webhooks, ticketing and the
   rest) are in use again.
   After one, or on a new server, check which company each client goes to in Hudu or IT Glue too, if you connected one. <!-- since 2.13.0 -->
5. Press **Turn them back on**. Until you do, no email, alert or ticket goes out and nothing is deleted for being old.
   Clients are collected as usual.

If the worker stops part way, nothing is changed, the page says so, and you can try again.

### Changed your mind?

The safety copy is listed under *Before a restore* for 30 days, with **Undo**. That restores it the same way, and
everyone keeps today's password. If you've turned off the API, AI assistants, auditor links or Microsoft sign-in
meanwhile, they stay off. A client added since the copy keeps its sign-ins and admin activity on disk for those 30 days, in
case you undo.

If you restored because someone broke in, or you've reset every sign-in since, the safety copy may hold what the intruder
left. So undoing it resets every sign-in again, keeps everyone's access as it is by then, and disables the accounts that
come back with it.

### What is never put back

Some things stay as they are today, because putting them back would undo what you've closed since, or because the world
outside has moved on:

- the activity log, and the sign-ins and admin activity read from Microsoft;
- accounts you've disabled or deleted, and API tokens and auditor links you've ended;
- clients you've left out of AI assistants;
- your apps in Entra, with their certificates;
- where backups go, except after a break-in, when it's the copy's;
- your ticketing settings, and which company each client's tickets go to. After a break-in they're the copy's, but a match
  that isn't the same today is taken out, for you to choose again; <!-- since 2.13.0 -->
- a [lockdown](if-someone-gets-in.md#lockdown), which stays on;
- [your connection to Hudu or IT Glue](hudu-and-it-glue.md#after-a-restore), except after a break-in, when it's the copy's. <!-- since 2.13.0 -->

Two-step sign-in is never required of fewer people than today. Data and backups are kept for the longer of the copy's time
and today's, client by client where one has its own.

### When you can't restore here

- **Office Sentry is being updated.** Wait for it to finish. An update doesn't start during a restore either.
- **The keys changed.** A copy made before the keys in `secrets.json` were last changed needs the steps below, with the
  `secrets.json` from its time.

A copy from an older version is fine: it's upgraded as it's restored.

## From the server

Use this when the portal won't start, nobody can sign in, or the copy isn't one the worker made.

Run everything in the folder with `docker-compose.yml`.

1. **Stop the portal and the worker.** The restore refuses while the worker is running:

   ```bash
   docker compose stop web worker
   ```

2. **Find the copy.** This lists the ones on the server:

   ```bash
   docker compose run --rm --no-deps web ls /data/backups
   ```

   If you mounted a `/backups` folder, look there instead. For a file from somewhere else, see
   [A single file](#a-single-file-from-elsewhere).
3. **Restore it**, with its own name:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry restore /data/backups/officesentry-20261005-033000.db.gz
   ```

   It checks that the file is a sound Office Sentry database, and saves the database it replaces as
   `/data/backups/pre-restore-<time>.db.gz`. If anything goes wrong it says so, and names the copy of the old database.
4. **Put back the key files if they've changed since the backup.** Same server, and you haven't rotated the keys? Skip
   this. Otherwise, with the saved `secrets.json` in the current folder:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'umask 077 && cat > /keys/secrets.json' < secrets.json
   ```

   and, for a backup made on 2.8.0 or later, `tenant-keys.json` too:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   ```

   Not sure? `docker compose run --rm --no-deps worker python -m officesentry check-backup <file>` says whether the key
   here opens the backup's certificate keys.
5. **Start again** with `docker compose up -d`. A backup from an older version is upgraded when the portal starts.

Data is kept for the longer of the backup's time and what was set until now, and the command says when that isn't the
backup's. The sign-ins and admin activity of clients added since the backup stay on disk for 30 days, in case you restore
the `pre-restore` file.

### The old database was damaged

That's the usual reason for a restore. When it's too damaged to copy, it's moved aside whole as
`/data/backups/pre-restore-<time>-damaged.db`, with its `-wal` file, and the restore goes ahead.

### A single file from elsewhere

Put it into the volume first, then restore `/data/restore.db.gz` in step 3:

```bash
docker compose run --rm --no-deps -T --entrypoint sh web -c 'cat > /data/restore.db.gz' < officesentry-20261005-033000.db.gz
```

Don't use `docker compose cp`: it leaves the file owned by root, which the portal can't read.

**Restore from the backups folder when you can.** The activity history only comes back from the `events` folder beside the
backup. A file restored without it says so, and the history starts again from what Microsoft still keeps (30 days).

Older, uncompressed `.db` backups restore the same way. Versions from before 2.0.0, the first release, can't read `.db.gz`
files: unpack one first with `gunzip -k <file>`, and restore the `.db`.

## Moving to a new server

1. **On the old server**, stop the worker, make a last backup and stop the portal:

   ```bash
   docker compose stop worker
   docker compose run --rm --no-deps worker python -m officesentry backup --dir /backups
   docker compose stop
   ```

   No `/backups` folder? Leave out `--dir /backups`, and copy the backups out of the volume with
   `docker compose cp web:/data/backups ./officesentry-backups`.
2. **Copy the whole backups folder** to the new server (`scp -r` or `rsync -a`), say to `/srv/officesentry-backups`. Take
   all of it, because its `events` folder is the activity history. Then give it to the container's user there:
   `sudo chown -R 10001 /srv/officesentry-backups`.
3. **Copy the folder with `docker-compose.yml`** to the same place on the new server, such as `/opt/officesentry`:
   `docker-compose.yml`, `Caddyfile` and `.env`, and any of `.env.backup`, `.env.uptime`, `docker-compose.override.yml` and
   `deploy/jobs.sh` that you have. Without the override, make the one in
   [Another folder or disk](backups.md#another-folder-or-disk), which mounts the backups at `/backups`.
4. **Start Office Sentry once, then stop it**, and put back both key files as in step 4 of
   [From the server](#from-the-server). A new server needs them every time: its first start makes new ones, and the worker
   won't start on a backup its own key can't open.

   ```bash
   docker compose up -d
   docker compose stop web worker
   ```

5. **Restore the newest backup** from the folder. It says how many activity history files it put back:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry restore /backups/officesentry-20261005-033000.db.gz
   ```

6. **Start it** with `docker compose up -d`, then point your domain at the new server.
7. **Did the old server run `deploy/jobs.sh`?** Schedule it on the new one (`OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh
   schedule`), and take the lines out of the old server's crontab (`crontab -e`), so that both don't send copies to the same
   storage.

## Restoring from the off-site copy

For when the server is lost and you had [off-site backups](backups.md#off-site-backups). You need the backup password and
both key files from your password manager. We've tested these steps on a fresh server.

1. **Make a new server** and install as in [First start](../DEPLOY.md#first-start), steps 1 to 4. Don't create an admin.
   Add `.env.backup` and `deploy/jobs.sh` as in [Off-site backups](backups.md#off-site-backups).
2. **Open a terminal** on it in that folder, such as `/opt/officesentry`, and stop both containers:

   ```bash
   docker compose stop web worker
   ```

3. **Put back `secrets.json`.** Run `nano secrets.json`, paste the saved line and save (Ctrl+O, Enter, Ctrl+X). Then:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'umask 077 && cat > /keys/secrets.json' < secrets.json
   rm secrets.json
   ```

   Do the same with `tenant-keys.json`:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   rm tenant-keys.json
   ```

4. **Restore the newest copy:**

   ```bash
   OFFICESENTRY_DIR=$PWD bash deploy/jobs.sh restore
   ```

   It fetches the newest database copy and the activity history, restores them (keeping the empty database it replaces as
   `pre-restore-*`) and starts Office Sentry. If it fails, it says why and leaves everything stopped, so nothing starts on
   a half-restored database. Fix the problem and run it again.
5. **Sign in** with your usual account, and point your domain at the new server if you haven't yet.

**Need an older copy?** The storage holds the last nights too. For a list, run
`docker compose --profile offsite run --rm offsite snapshots`.

## Restoring from the cloud

For when the server is lost and you had [cloud copies](backups.md#cloud-copies). You need the note you saved with your
recovery key, and a key for the storage (a new one from your provider is fine). The saved `tenant-keys.json` saves work if
you have it.

### In the browser

Install the new server as in [First start](../DEPLOY.md#first-start), up to the page
that creates the first admin, and don't create one: choose *Restore from a backup
instead*. Then:

1. Paste the note you saved with your recovery key. It fills in where the copies
   are, in your browser. Add the storage key. One that can only read is enough.
2. Say what happened to the old server, and choose a copy. If someone broke in, or
   you aren't sure, say so, and choose a copy from before they got in.
3. Enter the recovery key. The worker downloads the copy, checks it and puts it in
   place. If anything fails, the new server stays as it was.
4. Sign in. After a loss, use the password you had. After a break-in every password
   and two-step sign-in is reset: the same browser asks which Administrator you are
   and has you choose a new password. Microsoft sign-in is off until you've checked
   whose tenant and app it uses.
5. Work through the page that opens. Emails, alerts and tickets stay paused until
   you've finished it.
   <!-- since 2.13.0 -->
   So do [domain lookups](domain-names.md), if the copy had them on.
   <!-- /since -->

Who can do this: only a browser that opened the one-time setup link (or typed the
code in it), only over https or on the server itself, and only while the server has
no account and no client. As soon as it has either, the page is gone for good.

What doesn't come back, because the old server or whoever had it may still know it:
browsers that were signed in, API tokens and auditor links, all of which stop
working. Download limits are the copy's or the usual ones, whichever is lower, and
Office Sentry learns afresh which addresses and certificates are its own. Copies
from this server go to a folder of their own in the storage once you've entered a
storage key under *Settings → Backups*. The old server's stay where they are.

The certificates that sign in to your clients were on the old server alone, so each
app gets a new one, to add in Microsoft Entra. If the old server was only lost and
you saved its `tenant-keys.json`, put that back first (step 3 below, with the worker
stopped, then `docker compose up -d`): the certificates come back too.

If you don't have the note's signature check, nothing shows that a copy really came
from your server. The page says so, shows when each copy was stored, and asks you
to tick that you know. For such a copy every sign-in is reset, as after a break-in.

Cloud backups go on only when the copy has them encrypted to the recovery key you
entered. Otherwise they're off until you connect your storage again.

### On the command line

This does the same without a browser, except that it trusts the old server when the copy fits your signature check:
people's sessions and API tokens carry on. After a break-in, use the page.

1. **Make a new server** and install as in [First start](../DEPLOY.md#first-start), steps 1 to 4. Don't create an admin.
   Open a terminal on it in that folder, such as `/opt/officesentry`.
2. **Stop the portal and the worker:**

   ```bash
   docker compose stop web worker
   ```

3. **Put back `tenant-keys.json`, if you have it.** Run `nano tenant-keys.json`, paste the saved line and save. Then:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh worker -c 'umask 077 && cat > /tenant-keys/tenant-keys.json' < tenant-keys.json
   rm tenant-keys.json
   ```

   Without it everything comes back except the certificates that sign in to your clients. You replace those in step 5.
4. **Fetch and restore a copy:**

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry cloud-restore
   ```

   It asks for each part of the note, then lists the copies. It changes nothing until you've chosen one and it has been
   downloaded, opened and checked. The `secrets.json` from the same time comes back with it, and the database it replaces
   is kept as `pre-restore-*`.
5. **Only without the old `tenant-keys.json`:** make new certificates. It says what to do with them in Entra:

   ```bash
   docker compose run --rm --no-deps worker python -m officesentry tenant-keys --lost --yes
   ```

6. **Start again** with `docker compose up -d`, sign in with your usual account, and point your domain at the new server if
   you haven't yet.
7. **Look at *Settings → Backups*.** If it says the storage key can't be opened, which it will without the old
   `tenant-keys.json`, enter the storage key again under *Change*. Copies the old server sent stay in the storage until you
   delete them at your provider.

### The signature check in your note

It shows which copies your server really made, because someone with the storage key could put others in the bucket. It
changes when you change the worker's keys, so save the note again then (*Settings → Backups*, *What to keep with it*). If
it's lost, press Enter at that question. The copies are then listed as unchecked, with the time each was stored.

Don't do that because no copy fits the check you have: those copies may be somebody else's. Try the check in your other
notes first.

Whoever made an unchecked copy may have put an account of theirs in it, so nobody in
it can sign in afterwards. Every password, two-step sign-in, API token and auditor
link in it stops working, and Microsoft sign-in is off until you turn it on again.
The server keeps its own `secrets.json`, and cloud backups are off unless they're
encrypted to your recovery key. In place of step 6, make yourself a new
Administrator before you start it again, with a name that isn't in the copy:

```bash
docker compose run --rm web python -m officesentry create-admin NAME
```

Emails, alerts and tickets stay paused, as after a restore in the browser. Every page says so to an Administrator: press
*Look things over*, look for accounts nobody knows, check where emails, backups and alerts go, then turn them back on.

If you're certain the copy is yours, because nobody else has had the storage key, say, `cloud-restore --keep-sign-ins`
leaves the accounts and Microsoft sign-in as they were. The rest is the same.

### Opening a copy without Office Sentry

Any age tool opens the files with the recovery key: `age -d -i key.txt officesentry-....db.gz.age > backup.db.gz`.

### A known limit

Someone with the storage key can't touch a locked copy, but can store files of their own. `cloud-restore` reads the 5,000
files stored first and the 5,000 stored last that look like copies, so it finds yours on either side of theirs. Past 10
million files in the bucket it can't list them at all. Your copies are still intact then: fetch one with your provider's
own tools, by the date in its name (`officesentry-<id>/copies/officesentry-<date>-<time>.db.gz.age`), and open it with age
as above. The worker's alert about files it didn't store comes the first night, long before that.
