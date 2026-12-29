# Troubleshooting

Find your problem below, or search this page for the error's words. Run the commands in the folder with
`docker-compose.yml` on the server, such as `/opt/officesentry`. Without Docker, run the same `python -m officesentry ...`
part in the virtual environment.

**Not here?**

- A failed collection: [Errors on failed runs](client-connection.md#errors-on-failed-runs).
- Your team signing in with Microsoft: [Staff sign-in errors](staff-sign-in.md#common-errors).
- Your clients' people signing in: [Client sign-in errors](client-sign-in.md#common-errors).
- The same thing failing at most of your clients: [Known problems](known-problems.md).
- Anything else: [Getting help](getting-help.md).

**Three commands that show what's going on**

| To see | Run |
|---|---|
| Whether both parts are up | `docker compose ps` (`web` and `worker` should say *healthy*) |
| What the portal logged | `docker compose logs --tail 100 web` |
| What the worker is doing | `docker compose logs -f worker` |

## Contents

- [The address doesn't load, or the browser warns about the certificate](#the-address-doesnt-load-or-the-browser-warns-about-the-certificate)
- [The first-admin link doesn't work](#the-first-admin-link-doesnt-work)
- [Office Sentry doesn't start](#office-sentry-doesnt-start)
- [Signing in fails with "The CSRF session token is missing"](#signing-in-fails-with-the-csrf-session-token-is-missing)
- [Creating the app fails](#creating-the-app-fails)
- [Adding clients from Partner Center fails](#adding-clients-from-partner-center-fails)
- [Two app connections, one marked "Needs client ID"](#two-app-connections-one-marked-needs-client-id)
- [AADSTS50011 on the consent page](#aadsts50011-on-the-consent-page)
- [Consent was granted but Office Sentry didn't record it](#consent-was-granted-but-office-sentry-didnt-record-it)
- [Mailboxes fail: Global Reader is missing](#mailboxes-fail-global-reader-is-missing)
- [The background worker isn't running](#the-background-worker-isnt-running)
- [The server's disk is full](#the-servers-disk-is-full)
- [The server stopped in the middle of the night](#the-server-stopped-in-the-middle-of-the-night)
- [An email says Not confirmed](#an-email-says-not-confirmed)
- [Other sign-in errors (AADSTS codes)](#other-sign-in-errors-aadsts-codes)
- [The Update button isn't offered, or an update didn't happen](#the-update-button-isnt-offered-or-an-update-didnt-happen)
- ["Open in Microsoft" opens the wrong page, or asks for access](#open-in-microsoft-opens-the-wrong-page-or-asks-for-access)
- [PDF buttons open a print window instead of a file](#pdf-buttons-open-a-print-window-instead-of-a-file)
- [Asking for help](#asking-for-help)

## The address doesn't load, or the browser warns about the certificate

With `COMPOSE_PROFILES=https` in `.env` ([First start](../DEPLOY.md#first-start)), Caddy asks Let's Encrypt
for a certificate for `OFFICESENTRY_DOMAIN` when it starts, and Let's Encrypt checks the domain by
connecting to the server on port 80. Until that works, the address doesn't load or the browser warns that
the connection isn't private. `docker compose logs caddy` says why; the usual causes are:

- **Caddy isn't running.** `docker compose ps` should list `caddy`. If it doesn't, `.env` has no
  `https` on its `COMPOSE_PROFILES` line (add it and run `docker compose up -d`).
- **The domain doesn't point at the server yet.** `nslookup sentry.yourmsp.com` should give the
  server's public address. A new DNS record can take a while to reach everyone; Caddy keeps trying.
- **Ports 80 and 443 are closed.** Open both to the internet in the cloud's firewall (Azure's network
  security group, an AWS security group) or the router in front of the server. Docker opens them on the
  server itself, past `ufw`.
- **`OFFICESENTRY_DOMAIN` isn't the address people type.** It's the domain alone (`sentry.yourmsp.com`,
  no `https://`). If `.env` has an `OFFICESENTRY_BASE_URL` line too, as installs from before 2.10.0 do, that's the same
  with `https://` in front. Change it, then run `docker compose up -d`.

Once the cause is fixed, `docker compose restart caddy` tries again at once.

Before the first admin exists, `docker compose exec web python -m officesentry setup-link` checks all of this from the
server and says which one it is.

## The first-admin link doesn't work

The link on the **No admin account yet** line in `docker compose logs web` is
built from `OFFICESENTRY_DOMAIN` in `.env`, or from `OFFICESENTRY_BASE_URL` if that's there. If that isn't the
address you open Office Sentry on, the link points to the wrong place.

1. Set `OFFICESENTRY_DOMAIN` in `.env` to the exact name, for example `sentry.yourmsp.com`. If there's an
   `OFFICESENTRY_BASE_URL` line, set it to match: `https://sentry.yourmsp.com`, with no trailing slash.
2. Run `docker compose up -d` to restart with it.
3. Print a fresh link: `docker compose exec web python -m officesentry setup-link`.

The link stops working once the first admin exists. To add more people, sign
in as that admin and use **Settings → Users**.

## Office Sentry doesn't start

`docker compose up -d` says *dependency failed to start: container officesentry-web-1 is unhealthy*. That's nearly
always a setting in `.env`. `docker compose logs --tail 5 web` names it, on a line starting **Office Sentry can't
start**. Fix it in `.env` and run `docker compose up -d` again. The usual one is the timezone: it's a name such as
`Europe/London`, not `London` or `GMT+1`.

## Signing in fails with "The CSRF session token is missing"

The sign-in cookie is marked *Secure*, so browsers only keep it over https.
Opened over plain `http://` on a server's address, the browser drops it and
every form says *Bad Request: The CSRF session token is missing*.

Open the portal at its https address (Caddy, from [First start](../DEPLOY.md#first-start),
or your own reverse proxy). For a test on your own computer only,
`OFFICESENTRY_INSECURE_COOKIES=1` turns the *Secure* flag off; never set it on
a server other people reach.

## Creating the app fails

*Sign in to Microsoft* on the App connection page, and the `create-app`
command, both sign you in with a code (device sign-in) through Microsoft's
own *Microsoft Graph Command Line Tools* app, then register Office Sentry's
app in **your own** (MSP) tenant. The page says what went wrong in plain
words; these are the usual causes.

- **Sign in to your own tenant, not a client's.** If your account is a guest
  in your tenant, enter the tenant under *More options* (or `--tenant` for the
  command), as a domain (`yourmsp.onmicrosoft.com`) or tenant ID.
- **The account needs to be able to create app registrations and approve
  the sign-in tool's access**: Application Administrator, Cloud Application
  Administrator or Global Administrator. Without one of these, Microsoft
  shows *Need admin approval* during sign-in, or the command stops with a
  Graph `403` error.
- **Microsoft may ask to approve "Microsoft Graph Command Line Tools"** for
  the `Application.ReadWrite.All` permission. That's the sign-in tool, not
  Office Sentry. If your account can't approve it, ask a Global
  Administrator of your tenant to sign in instead.
- **The device code expires after about 15 minutes.** Press *Sign in to
  Microsoft* again (or run the command again) for a new one.
- **"A Conditional Access policy in your tenant blocked this sign-in"** (AADSTS53003):
  many tenants block device code sign-in, as Microsoft recommends. Another
  policy can cause it too, such as one that asks for a managed device, a known
  location or a stronger sign-in. In the Entra admin centre, open the sign-in
  under *Sign-in logs* and look at *Conditional Access* to see which policy it
  was. Ask whoever manages it to let your account through for a few minutes, or
  create the app by hand.
- **Microsoft asks for a passkey and the browser can't give one.** Use Edge or
  Chrome if your organisation asks for a passkey. The same goes for *Confirm
  with Microsoft*. Copy the code or the address into one of them and carry on
  there.
- **"Setup was interrupted while the app was being created"**: the portal
  restarted in the middle. Look in the Entra admin centre under *App
  registrations* for an "Office Sentry (read-only)" app that no connection on
  the App connection page has the client ID of, delete it, and start again.

To create the app by hand (for example because device sign-in is blocked by
Conditional Access): **Settings → App connection → Other ways to create the
app**, generate a certificate, then follow the steps shown there.

## Adding clients from Partner Center fails

*Add from Partner Center* on Onboarding uses the same device sign-in as creating the app, in your own
(partner) tenant, and only reads your GDAP relationships. So the device code, Conditional Access and guest
notes above apply to it too. Besides those:

- **"That account can't read your GDAP relationships"**: Microsoft answered 401 or 403. Sign in with an
  account in your partner tenant that sees your GDAP relationships in Partner Center (an Admin agent, for
  example). Microsoft may also ask a Global Administrator of your tenant to approve *Microsoft Graph Command
  Line Tools* for `DelegatedAdminRelationship.Read.All`; that's the sign-in tool, not Office Sentry.
- **"No GDAP relationships found"**: the tenant you signed in to has none. Make sure you signed in to your
  partner tenant, not a client's, and that you have GDAP (not only the older DAP) relationships.
- **A customer shows "The client" under Who approves**: none of its active GDAP relationships includes
  Privileged Role Administrator or Global Administrator, the only roles that can approve Office Sentry's
  read-only application permissions. Add the role to the relationship in Partner Center, or send the client's
  Global Administrator their link.
- **The Approve page doesn't open the next client by itself**: it only does so after a client that worked, and
  only while the page is open. After one that didn't, it says why and waits. If the countdown stops with
  *Stopped*, someone pressed **Stop**; press **Approve for** *client* when you're ready.
- **Approving sends you back saying the link has expired**: each link works once, for an hour, in the browser
  that opened it, so one opened in another browser or left overnight records nothing. Reload the Approve page
  for fresh links.

## Two app connections, one marked "Needs client ID"

This does no harm. It happens when a certificate was generated twice by hand, or by an older version. When you add a client
and Office Sentry asks which app connection to use, choose the one marked **Ready**. The other one can't get consent.

## AADSTS50011 on the consent page

Microsoft says the reply address doesn't match. The consent link sends the
browser back to Office Sentry's address followed by `/consent/callback`, and that must be
one of the app registration's redirect URIs, exactly.

1. Open **Settings → App connection** and note the redirect URI it shows.
2. In **your own** tenant's Entra admin centre, open *App registrations →
   (the Office Sentry app) → Authentication*. Under the **Web** platform, add
   that redirect URI exactly (https, same host name, no trailing slash) and
   save.
3. Open a fresh consent link (reload the client's page first).

It usually means Office Sentry's address in `.env` was different when the app was
created (*Sign in to Microsoft* and `create-app` use it for the redirect URI;
the App connection page warns when you open it at a different address), or the app was created
by hand with a different address. If the address in `.env` is wrong,
fix it there (`OFFICESENTRY_DOMAIN`, and `OFFICESENTRY_BASE_URL` if it's there), run `docker compose up -d`, and then update the redirect URI.

## Consent was granted but Office Sentry didn't record it

Press **Check connection now** on the client's checklist or **Manage** page. If Office Sentry can sign in, it records the
approval and starts the first collection.

This happens when the **Grant admin consent** link was opened in a different browser, by someone else, or more than an hour
later. That link only works for you. To have the client approve, use **Send to client** instead, which gives them a link of
their own ([Adding a client](onboarding-a-client.md#2-get-admin-consent)).

**Nothing ever arrived?** If the client's browser couldn't open your portal, because you
[keep it off the internet](deploy/private.md#when-a-client-approves), the approval still counts. Open the client's *Send to client* page
and press **Check now**.

## Mailboxes fail: Global Reader is missing

The **Mailboxes** data source fails with an `Exchange 401` or `Exchange 403`
error ending *Exchange refused access. In this tenant, assign the Global
Reader role to the Office Sentry app*, and the email checks that need it show
as *not checked*. Everything else, including inbox rules, still works.

Exchange Online only answers an app that holds an admin role in the tenant.
In the **client's** tenant:

1. *Microsoft Entra admin centre → Roles and admins → Global Reader → Add
   assignments*.
2. Select the Office Sentry app by name (the client's Manage page shows the
   name it has in that tenant).
3. Wait a few minutes: Microsoft takes a while to apply a new role
   assignment. Then press **Check again** on the checklist, and **Refresh**
   the Mailboxes data source once Global Reader shows as assigned.

If it still fails, check that consent included `Exchange.ManageAsApp`: the
Manage page lists any permission the tenant didn't grant. Don't give the app
Global Administrator or Exchange Administrator instead; they work, but give it
far more than reporting needs, and the Manage page warns about them.

## The background worker isn't running

Admins see this notice at the top of every page, collections stay *Queued*
and scheduled emails don't go out. The worker does all the background work,
so nothing new arrives until it's back.

1. Run `docker compose ps`. If `worker` isn't listed as running, start it with
   `docker compose up -d`.
2. If it is running but not healthy, look at `docker compose logs --tail 100
   worker` for an error, then restart it: `docker compose restart worker`.
   The worker only reports itself alive while it makes progress, so one
   collection stuck for more than four hours, or its main loop stalling for
   ten minutes, also shows as not running.
   *The certificate keys in this database are sealed to key ...* in the log means the worker's key file,
   `tenant-keys.json`, isn't the one this database was saved with, usually after a restore. Put the saved one
   back, or see [Lost keys](keys.md#lost-keys).
3. The worker waits for the portal to be healthy before it starts, and the
   portal upgrades the database first. Right after an update, give it a
   minute or two.

Run one worker only. Without Docker, run `python -m officesentry worker` as a
service (DEPLOY.md shows how on Windows), so it starts again after a reboot.

## The server's disk is full

With less than 200 MB left, Office Sentry stops reading your clients, so there's room to sign in, record what was sent
and email you about it. Pages still open, with the last figures read. *Settings → System status* says reading has
stopped.

1. Free some space: `docker image prune` for old images, old copies in the backups folder, or shorter periods under
   *Settings → Data retention*. Or give the server a bigger disk ([What size server?](server-size.md)).
2. Nothing else. Clients wait in the queue and are read once there's room.

If something else on the server fills the disk to the last byte, Office Sentry may not be able to start or tell you.
Keep an eye on the disk from outside too.

The API, AI assistants and the links you share with auditors don't answer while the disk is that full. Each use of them is
counted and goes in the activity log, and nothing can be written then.

## The server stopped in the middle of the night

You don't need to do anything. When the worker starts again, it carries on with what was left: clients not read yet, new
findings, reports, emails and the backup. A client being read as it stopped is read again, after about five minutes.

The one thing it leaves to you is an email that was being handed over at that moment:
[An email says Not confirmed](#an-email-says-not-confirmed).

If a client still couldn't be read, lists show the day it was last read under its name, and its figures are from that day.

## An email says Not confirmed

Office Sentry stopped, or the mail server went quiet, just as the email was handed over. It may have arrived, so it
isn't sent again by itself.

1. Look in the sending mailbox's *Sent Items* (Microsoft 365), or your mail server's log (SMTP), or ask someone it
   was for.
2. If it didn't arrive, press **Retry** beside it under the client's *Emails*.
3. For a month-end report, open the client's review under *Reviews*. Press **It arrived** to mark the month as
   sent, or **Send again** to send the same files.

If it keeps happening and Office Sentry isn't restarting, the connection to the mail server is dropping. Send a test
under *Settings → Email delivery*.

## Other sign-in errors (AADSTS codes)

Office Sentry explains the common sign-in errors in plain words on the run's
page and the Manage page. The ones met most during setup:

| Code | What's wrong | Fix |
|---|---|---|
| `AADSTS700016` | The tenant doesn't have the app yet. | Admin consent hasn't been granted there, or the client ID under *App connection* is wrong. |
| `AADSTS700027` | The app doesn't have Office Sentry's certificate. | Upload the `.cer` from *App connection* to the app registration (*Certificates & secrets → Certificates*). A client secret won't do. A new certificate can take 5 to 10 minutes to work. |
| `AADSTS50194` | The app only works in the tenant it was created in. | In the app registration, *Authentication → Supported account types*: *Accounts in any organizational directory*. |
| `AADSTS65001`, `AADSTS7000229` | Consent hasn't been granted in this tenant. | Send its Global Administrator the consent link. |
| `AADSTS90002`, `AADSTS900023` | Microsoft can't find the tenant. | Check the tenant ID or domain, and its Microsoft cloud. |
| `AADSTS53003` | A Conditional Access policy in the client's tenant blocks the app. | The client excludes Office Sentry's app from that policy, or allows your server's location. |
| `AADSTS7000112` | The client disabled the app. | *Enterprise applications → (the app) → Properties → Enabled for users to sign in: Yes*. |
| `AADSTS700024` | The server's clock is wrong. | Set the server's time to sync automatically. |

## The Update button isn't offered, or an update didn't happen

*Settings → Updates* says why under the release, and the updater's card says what it last saw. The
usual reasons:

| The page says | Fix |
|---|---|
| *Turn on the Update button* | The updater is off. Turn it on once ([The Update button](updating.md#the-update-button)). |
| *The updater isn't running* | It stopped, or the server restarted without it: `docker compose up -d updater`, then `docker compose logs --tail 50 updater` if it stops again. |
| *The updater can't reach Docker* | The socket isn't where `docker-compose.yml` mounts it from. With rootless Docker, set `OFFICESENTRY_DOCKER_SOCKET` in `.env` (usually `/run/user/1000/docker.sock`) and run `docker compose up -d`. |
| *This server builds Office Sentry from its source* | `COMPOSE_FILE` adds `docker-compose.build.yml`: update with `git pull` and `docker compose up -d --build` ([Updating](updating.md)). |
| *comes with a docker-compose.yml (or Caddyfile) that isn't the same as yours* | The updater is from before 2.8.0 and only changes the image. Update to 2.8.0 or later by hand once ([Updating](updating.md)); the button then installs new files by itself. |
| *changes docker-compose.yml (or Caddyfile), and the one on this server isn't the one ... came with* | Yours was edited, or kept from an earlier release, so the updater won't overwrite it. Update to this release by hand with the files attached to it ([Updating](updating.md)) and move changes of your own to `docker-compose.override.yml`; the button then installs new files by itself. |
| *The updater didn't pick up the request* | It wasn't running when Update was pressed. Start it and press Update again; a request is only acted on within ten minutes. |
| *isn't signed by Office Sentry's release workflow, or the signature couldn't be checked* | Usually the server can't reach `ghcr.io` or `tuf-repo-cdn.sigstore.dev`; `docker compose logs updater` has cosign's answer. Nothing was installed. If the server can reach both, report it as a security issue ([SECURITY.md](../../SECURITY.md)). |
| *The updater is still on ...* | The portal was updated by hand and the updater wasn't restarted, and an older updater can't install a new major version. Run `docker compose up -d updater`. |
| *... isn't offered: it came out before ...* | It has a higher number than your version but is older, so it may lack fixes yours has. The next release after it is offered as usual ([Updating](updating.md#what-it-wont-install)). |
| *It isn't offered because you follow the long-term version* | Choose **Every release** on the same page to be offered it ([Which releases to follow](updating.md#which-releases-to-follow)). |
| *Rolled back* | The new version didn't start, so the updater put the old one back, with the database from before. The message says what failed; `docker compose logs web` from the attempt has the rest. Tell us with a support package ([Getting help](getting-help.md)). |
| *Failed* | Going back didn't work either. Follow [Rolling back an update](updating.md#rolling-back-an-update) by hand. |

## "Open in Microsoft" opens the wrong page, or asks for access

The links use your own Microsoft sign-in, not Office Sentry's.

- **"You don't have access"**: your account needs a way in to that client: GDAP with a role for that admin centre, or an
  account in the client's tenant. Check which account the browser is signed in with.
- **A mailbox's link opens Entra instead of Exchange**: Exchange needs the client's first `.onmicrosoft.com` name, which
  Office Sentry learns when it collects *Tenant profile and licences*. Until then the link opens the client's Entra page
  and says where to go next.
- **It opens an admin centre's home page**: Microsoft may have moved the page. Use the *Not working?* line under the link,
  which starts from a page Microsoft documents, and please
  [report it](getting-help.md) with the kind of thing you opened it from. Don't include the address: it has the client's
  tenant ID in it.

## PDF buttons open a print window instead of a file

That's how Office Sentry works on Windows without Docker: WeasyPrint's
libraries aren't available there, so PDF buttons open a print-ready page.
Choose **Save as PDF** in the print window. Scheduled emails go out without
PDF attachments. Run it with Docker to get real PDF files.

## Asking for help

Download a support package from **Settings → Support** and attach it to a bug report. [Getting help](getting-help.md) has
the steps, and says what's in the package and what to leave out of a public issue. Security problems go through
[private vulnerability reporting](../../SECURITY.md) instead.
