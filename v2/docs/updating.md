# Updating

1. **Read the release's notes**, above all **Action required**, **New Microsoft permissions** and **Database upgrade**.
   *Settings → Updates* shows them for every release since yours. So do the
   [releases](https://github.com/JackD99/OfficeSentry/releases) page and `CHANGELOG.md`.
2. **Install it** with the [Update button](#the-update-button), or [by hand](#updating-by-hand).
3. **New permissions?** [Update your app and ask your clients to approve](#when-a-release-adds-permissions). Nothing
   breaks until they do.

Skipping releases is fine, 2.0.0 straight to 2.2.0 say. Read those three parts of the notes for every release in between.

**It's down for a moment.** The portal saves a copy of the database, upgrades it and starts: seconds for a small database,
minutes for a large one. So update at a quiet time. Your data is kept.

Office Sentry asks GitHub for the list of releases once a day. Nothing about your server is sent, and *Settings →
Updates* can turn it off.

## Updating by hand

In the folder with `docker-compose.yml`:

1. **Download the new release's `docker-compose.yml` and `Caddyfile`** over your copies, every time. Releases change them
   without always saying so. Keep changes of your own in `docker-compose.override.yml`, which a new download doesn't touch.
2. **Set the new version in `.env`**: `OFFICESENTRY_VERSION=` and the release's number, without its `v`.
3. **Run:**

   ```bash
   docker compose pull
   docker compose up -d
   docker compose restart caddy
   ```

   The last line makes Caddy read the new `Caddyfile`. Leave it out if you run your own reverse proxy.

**You should see** the new version in the account menu (in the Compact layout, at the foot of the menu) and at `/health`.

**`up -d` gave up on the portal?** A large database can take longer than the 15 minutes Docker allows. Run
`docker compose up -d` again once the portal answers.

### Coming from an older version

- **You start it with `docker compose --profile https up -d`:** add `COMPOSE_PROFILES=https` to `.env` once (or
  `COMPOSE_PROFILES=https,updater` with the updater). Without it, the commands above leave Caddy on its old container and
  settings.
- **From before 2.1.0:** `docker compose exec web cat /keys/secrets.json` should now print the key. If it says *No such
  file*, `docker-compose.yml` is still the old one, which keeps the key in the data volume. Download the release's and run
  `docker compose up -d` again. The portal's log then says **Moved the key file**.
- **From before 2.8.0:** `docker compose exec worker python -m officesentry tenant-keys` should say that the portal's key
  opens 0 certificate keys. If it says *Worker's keys here: none*, `docker-compose.yml` is still the old one: download the
  release's and run `docker compose up -d` again. Then [save the worker's new key file](keys.md).

### Running your own build

For a branch, or changes of your own: add `COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml` to `.env`, and update
with `git pull` then `docker compose up -d --build`. With `COMPOSE_FILE` set, Docker no longer reads
`docker-compose.override.yml` by itself, so if you have one, add it:
`COMPOSE_FILE=docker-compose.yml:docker-compose.build.yml:docker-compose.override.yml`.

## The Update button

From 2.3.0, *Settings → Updates* can install a release for you. It checks the release is genuine, downloads it, restarts
Office Sentry on it, and goes back to the version you had if the new one doesn't start. It never installs anything by
itself: someone with *Install updates* (Administrators) has to press **Update**.

### Turn it on

**Know what you're allowing.** The installing is done by the **updater**, a small extra container that is off until you
turn it on. It's the only part of Office Sentry given the Docker socket, which is as good as root on the server, and the
folder with `docker-compose.yml`. The portal never gets either, and the updater takes nothing from the portal but the
release number asked for. If your policy rules that out, leave it off and update by hand.

1. In `.env`, add `updater` to the `COMPOSE_PROFILES` line: `COMPOSE_PROFILES=https,updater`. No such line? Add
   `COMPOSE_PROFILES=updater`, or `COMPOSE_PROFILES=https,updater` if you've been starting it with `--profile https`. Leave
   that flag out from now on, because it overrides the line in `.env`.
2. Is your `docker-compose.yml` from before 2.3.0? Download the one attached to the newest release, which has the
   `updater` service.
3. Run `docker compose up -d`. Within a minute *Settings → Updates* shows the updater as *Ready*.

To turn it off, take `updater` out of `COMPOSE_PROFILES` and run
`docker compose --profile updater rm --stop --force updater`. Updating by hand works the same with or without it, and you
can replace a version the button pinned (`<version>@sha256:...`) with a plain one.

<!-- since 2.12.0 -->
### Which releases to follow

3.0 is the **long-term version**: it gets fixes and security updates for around two years, while new features go into 3.1,
3.2 and so on. *Settings → Updates → Which releases to follow* has two choices, and you can change it whenever you like:

- **The long-term version**, which is how it starts. The page offers every release up to 3.0, and after that only 3.0's own
  fixes (3.0.1, 3.0.2 and so on). When 4.0 comes out, you can stay on 3.0 for as long as it gets fixes. The page offers 4.0
  once you have the newest 3.0, and you're only moved to it if you read what changes and press Update.
- **Every release.** The page offers 3.1 and later too, as they come out. Once you've installed one there's no going back to
  3.0, except by [rolling back](#rolling-back-an-update) to the data from before.

Either way nothing installs by itself, and security fixes reach you. A later version you aren't being offered is still named
on the page, with how to switch to it.

### Moving to 3.0

From 2.12.0 the Update button installs 3.0 like any other release, with two differences. The page shows what changes and
what's removed, not only what the release asks of you, and you tick that you've read it before **Update** works.

1. If there's a newer 2.x release than yours, the page offers that first. Install it.
2. Check that your newest [backup](backups.md) is somewhere other than this server.
3. Read *What changes*, *Removed* and *Action required*, tick the box and press **Update to 3.0.0**.

If 3.0 doesn't start, the updater goes back to your 2.x by itself. To go back later, follow
[Rolling back an update](#rolling-back-an-update): it returns you to the data from just before the update.

**On a version before 2.12.0?** Install the newest 2.x first, then 3.0. An older updater refuses a new major version. You
can also go straight to 3.0 [by hand](#updating-by-hand).
<!-- /since -->

### What it won't install

- **A new major version** (3.0.0 on 2.x). Read its notes and update by hand, since it can need new files.
- **A release that changes a `docker-compose.yml` or `Caddyfile` you've edited**, or kept from an earlier release. The page
  says which file. Update by hand once, and keep your changes in `docker-compose.override.yml`.
- **An older version.** Going back is [Rolling back an update](#rolling-back-an-update).
<!-- since 2.12.0 -->
- **From 2.12.0, only a version two or more majors ahead** is by hand (4.0.0 on 2.x). It installs the next one, 3.0.0 on
  2.x, once you've read [what changes](#moving-to-30).
- **A later version that came out before yours.** 3.1.0 can be older than 3.0.5, and then it may lack what 3.0.5 fixed. The
  page says so and offers the next release after it.
<!-- /since -->
- **Anything on a server that builds Office Sentry from source**, runs another image, or doesn't run it in Docker.
- **Anything while a backup is being restored from the app.** Press Update again once it's done. If it keeps saying so and nothing is being restored, update by hand.

The update *to* 2.8.0 is by hand, because the updater doing it is the older one, which only changes the image.

### If the new version doesn't start

The updater goes back by itself. It stops both containers, puts `.env` back, restores the copy made before the upgrade if
the database was upgraded, starts the old version and waits for it to be healthy. The upgraded database stays in `backups`
as a `pre-restore-*` copy. An update cut off by the server restarting is finished, or gone back, when the updater starts
again. If going back fails too, the page says so: follow [Rolling back an update](#rolling-back-an-update).

**"The copy has changed since or is gone":** the updater restored nothing, and Office Sentry stays stopped. Follow
[Rolling back an update](#rolling-back-an-update), but in step 4 restore your newest backup from before the update instead:
an off-site one if you keep them, or else the newest `officesentry-*.db.gz` in the backups folder.

**Disk space.** An update needs about three times the size of the database free, which is what going back takes at its
fullest. The updater looks before the download and again after it. With less it installs nothing and says how much it needs.
If the disk fills up part way all the same, free some space, and the updater goes back by itself within a few minutes.

### What happens when you press Update

The page follows along, through the portal's restart, and the activity log records who asked for what and how it ended.

1. **Checks the release.** It's published in this repository on GitHub (not a draft or pre-release), newer than yours with
   the same major version, and its tag is on a commit in `main`'s history. Any `docker-compose.yml` or `Caddyfile` it
   changes is one you haven't edited, and there's room on the disk for the copy of the database.
2. **Verifies its signature.** The image must carry build provenance signed by Office Sentry's own release workflow, naming
   the commit the release's tag points at (checked with [cosign](https://github.com/sigstore/cosign)).
3. **Downloads it** by its digest, so Docker checks every byte against what was verified.
4. **Restarts on the new version.** `OFFICESENTRY_VERSION` in `.env` becomes the version and the exact image it checked
   (`<version>@sha256:...`), and the old file is kept as `.env.before-update`.
5. **Checks it's working.** The portal and the worker must report healthy on exactly that image.
6. **Restarts the updater** on the new version too.

From 2.10.0 the updater stops the portal and the worker first, and has the new version copy and upgrade the database while
nothing else is running. It keeps a fingerprint (SHA-256) of that copy where the portal can't write, and going back only
restores a copy that still matches it. The copy's name also has 16 random letters and digits after the time. The portal is
down for a few seconds longer than before, about ten more for each 3 GB of database.

**When a release changes `docker-compose.yml` or `Caddyfile`**, the updater installs the new file too, from 2.8.0 on. The
files come from inside the release's image, so the signature covers them. A new file only replaces yours when yours is
exactly the one your version came with (line endings and the version it names aside). The updater keeps the old one as
`docker-compose.yml.before-update` or `Caddyfile.before-update`, downloads a new Caddy before the portal goes down, and
recreates or restarts Caddy if you run it. If the new version or Caddy doesn't start, the old files go back along with
`.env`. A file the release doesn't change is left as it is, edited or not. The updater starts the portal, the worker, Caddy
and itself; a release that adds another service says so under **Action required**.

<!-- since 2.12.0 -->
From 2.12.0, step 1 also takes the next major version, refuses a version that came out before yours, and takes a fix to
3.0 from the `maintenance-3.0` branch as well as from `main`. It does that only while GitHub says the branch is protected
the way `main` is: no direct pushes, no rewritten history, and every change through a pull request that passed the tests.
<!-- /since -->

### What it needs to reach

| From | Addresses |
|---|---|
| The portal's daily check | `api.github.com` |
| The updater | `api.github.com`, `ghcr.io` |
| Docker's downloads, as for any update | `ghcr.io`, `pkg-containers.githubusercontent.com` |
| The signature check | `tuf-repo-cdn.sigstore.dev` |
| The first update, for two helper images pinned by digest | `registry-1.docker.io` (Docker's command line, which restarts the containers), `ghcr.io` (cosign) |

Behind a proxy, the updater and the signature check use `HTTPS_PROXY` and `NO_PROXY` from `.env`. Docker's own downloads
use Docker's proxy settings.

**Rootless Docker**, or a socket somewhere else: set `OFFICESENTRY_DOCKER_SOCKET` in `.env` to its path (rootless Docker's
is usually `/run/user/1000/docker.sock`).

## When a release adds permissions

Some releases ask Microsoft for new read-only permissions. The notes list them under **New Microsoft permissions**, and
they come together so each client approves once. After updating:

1. **Update your app, once.** *Settings → App connection* shows "Update this app" on each connection that needs it. Press
   *Update the app* and sign in to your own (the MSP's) tenant as a Global Administrator, Application Administrator or Cloud
   Application Administrator. Office Sentry adds the new permissions and keeps everything else.
2. **Ask each client to approve**, from the morning after the update: Office Sentry sees who hasn't approved when it collects
   that night. *Settings → Onboarding* lists the ones to ask. Each one's *What's new*
   page has the email to send, the approval link and a PDF saying what each new permission reads and adds. Office Sentry
   re-reads a client's permissions when they come back from Microsoft's page.

Nothing breaks in the meantime. Reports that need a new permission say they're waiting for the client's approval, and
clients stay *Healthy*.

**Can't use the button?** `docker compose run --rm worker python -m officesentry update-app` does step 1 from the command
line. Or add the permissions by hand in the Entra admin centre and press *I've added them*.

## Rolling back an update

The Update button does this by itself when a new version doesn't start. These are the steps by hand: for when it couldn't,
for an update made by hand, or to go back later.

**You lose anything collected since the upgrade.** Database upgrades only go forward, so going back to an older version
means going back to the database from before it. An older version started on the upgraded database refuses to start, and its
log (`docker compose logs web`) names the copy to restore.

1. **Stop both containers:** `docker compose stop web worker`
2. **Going back to 2.0.0?** Do this first, because it looks for `secrets.json` in the data volume and would make a new key of
   its own. Otherwise skip it:

   ```bash
   docker compose run --rm --no-deps -T --entrypoint sh web -c 'cp -p /keys/secrets.json /data/secrets.json'
   ```

3. **Go back to the version you had.**
   - After the Update button: `cp .env.before-update .env`. If that update also replaced `docker-compose.yml` or `Caddyfile`
     (the Updates page's *Download it* step says so), put those back the same way:
     `cp docker-compose.yml.before-update docker-compose.yml`.
   - After an update by hand: set the old version in `.env` (`OFFICESENTRY_VERSION=2.0.0`), and download the files attached
     to that release.

   Then run `docker compose pull`. Building your own? `git checkout <commit>` and `docker compose build` instead.
4. **Restore the copy taken before the upgrade.** Its name ends with the version that made it, such as `-from-2.0.0`, when it
   was made by 2.0.0 or later:

   ```bash
   docker compose run --rm --no-deps web ls /data/backups
   docker compose run --rm --no-deps worker python -m officesentry restore /data/backups/pre-upgrade-v8-to-v9-20261005-020000-from-2.0.0.db
   ```

5. **Start it:** `docker compose up -d`

**Versions from before the `restore` command:** stop both containers, copy the backup over `/data/officesentry.db`, and
delete `/data/officesentry.db-wal` and `/data/officesentry.db-shm` before starting.
