<!-- since 2.9.0 -->
# If someone gets in

What to do when an account, a client or the server may have been broken into,
and what to set up now so you hear about it. Stop it first, then work out what
happened.

Office Sentry only ever reads your clients' Microsoft 365, so nobody can
change anything there through it. What an intruder can do is read what it has
collected, and leave themselves a way back in.

Everything here is under *Settings → Something's wrong*, for Administrators.

## Set up now

Ten minutes on a quiet day:

1. **Add your email address** on your *My account* page, under *Security alerts*.
   Every Administrator should.
2. **Save the recovery sheet** (*Something's wrong → Recovery sheet*). Print
   it or keep it in your password manager, never only on the server. It has
   the app IDs, the steps and who to call, and no password or key. The page
   says when it has gone out of date.
3. **Have two Administrators**, so one can shut the other's account out.
4. **Keep an [off-site copy](backups.md#off-site-backups) of your backups**
   and of [the keys](keys.md), away from the server.

## Security alerts

Office Sentry tells every Administrator with an address, and your alert
webhook, within a minute or two when:

- someone on your team signs in from an address they haven't used in 90 days;
- someone becomes an Administrator, or can now manage users or settings, or an
  Administrator is disabled, deleted or given another role;
- two-step sign-in is reset or turned off, a password is set for someone, a
  team member changes their own, or a recovery code is used;
- the API, AI assistants or auditor links are turned on, AI assistants are let
  read more clients, or an API token or auditor link is made;
- where alerts go is changed (the old address and webhook hear about it first).
  Someone who stops getting these alerts, whatever the reason, is told so in
  one last email;
- data is set to be kept for less time;
- someone is refused many pages in an hour;
- someone downloads far more than they usually do;
- Office Sentry is locked down, or that is lifted;
- cloud backups are turned on or off, or where they go or their recovery key is
  changed. For a day nothing goes to the new place, and the email has a **Stop
  cloud backups** button that works without signing in
  ([Cloud copies](backups.md#cloud-copies));
- a backup is restored from *Settings → Backups*;
- a part of these alerts stops working (*System status* says so too).

Choose which under *Settings → Alerts*, "Signs of a break-in". The last four
above are always sent. They need *Email delivery* or a webhook to be set up, and the
worker to be running.

## An account may be compromised

1. *Something's wrong →* choose the person *→ Open the account → Shut out*.
   This disables the account, signs it out everywhere, revokes its API tokens
   and auditor links, and ends its password and two-step sign-in. If the
   account had a password, a Microsoft account connected to it is disconnected
   too, since it may be the intruder's.
2. Go through **Still in place** on the same page: accounts, email contacts,
   scheduled emails and settings it made or changed in the last 30 days. These
   keep working after the account is shut out, so remove what shouldn't be
   there.
3. Look at what it **downloaded** and where it **signed in from**. The
   activity log records every download, not pages someone only read.
4. To let the person back in, set a new password on their page under
   *Settings → Users* and untick *Disable this account*. If they sign in with
   Microsoft, secure that account in Entra first.

You can't shut your own account out. Change your password and choose *Sign out
everywhere else* on your My account page. Either one also ends any copy of your
browser's sign-in cookie.

If the account changed more than you can put right by hand, an Administrator
can restore a copy from before it happened: *Settings → Backups → Restore*,
then **Someone broke in**. That also resets every password, two-step sign-in,
API token and auditor link, and keeps the activity log as it is today. It works
during a lockdown, which stays on until you end it
([Restoring a backup](restoring.md)).

## A client, or your app in it, may be compromised

*Cut off now*, on the client's *Settings → Manage* page, stops collection,
emails and its people's access, revokes its auditor links, and deletes nothing. You then get text to send
the client's administrator, who blocks your app in their own Microsoft 365:

1. *Microsoft Entra admin centre → Enterprise applications →* the app.
2. *Properties → Enabled for users to sign in? → No → Save*.

New sign-ins stop. Access already given out can last up to about 90 minutes.
To undo it, they choose **Yes**, and you restore the client and resume
collection.

If only the client's own Microsoft 365 was broken into, keep collecting: the
history shows what changed.

If your app's certificate may have been copied, it's every client, not one.
Deactivate the app (below) and follow
[If a certificate or key leaks](../../SECURITY.md#if-a-certificate-or-key-leaks).

## Someone may be taking data out

**Lock down** (below) stops every download at once. For one person, take
*Download files* away on their page under *Settings → Users*. If an API token
may be used, turn the API off under *Settings → API*, which stops AI assistants
too. If an auditor link may be, revoke it or turn them off under *Settings →
Auditor links*.

## Lockdown

*Lock down* signs everyone else out, and until an Administrator lifts it:

- only Administrators can sign in, or only you if you tick that;
- downloads, the API, AI assistants and auditor links are off, for
  Administrators too (the activity log, the
  recovery sheet, certificates and the support package still download);
- nothing is emailed or posted except security alerts and problems with Office
  Sentry itself. What came due goes out once when you lift it;
- clients are still collected and backups still run, unless you also tick
  *Stop reading clients too*;
- everyone else sees a page saying it's closed for now.

If you tick *Let only me sign in* and that account is later disabled or loses
its Administrator role, every Administrator can sign in again, so a lockdown
never locks out everyone.

A lockdown is for an account, a client or data on its way out. Someone who got
into the server itself can get round it, so then close the server's firewall and
follow [the steps below](#the-server-may-be-compromised). Locking down also takes
out anything in the database that Office Sentry didn't put there, and says so:
that's a sign of someone on the server too.

### Locked out

Someone with a shell on the server can always lift it, without signing in. In
the folder with `docker-compose.yml`:

```
docker compose exec web python -m officesentry lockdown --off
```

`lockdown` alone says whether it's on, and `lockdown --on` turns it on
(`--stop-collecting` too, to stop reading clients). If no Administrator can
sign in at all, make a new one with
`docker compose exec web python -m officesentry create-admin NAME`.

A lockdown is kept in a file beside the database (`closed/lockdown.json` in
the data volume), so restoring a backup doesn't lift it.

## The server may be compromised

Then nothing Office Sentry shows can be trusted. Work from another computer,
with your recovery sheet.

1. **Deactivate the apps.** In your own Entra: *App registrations →* the app
   *→ Deactivate*, for each app on the sheet. It stops new sign-ins to every
   client at once, needs the Cloud Application Administrator role, and can be
   undone. Access already given out can last up to about 90 minutes. If the
   app has owners you don't trust, remove them first: an owner can turn it back
   on.
2. **Close the server's firewall** to everyone and take a snapshot of it as
   evidence. Don't delete it yet.
3. **Replace the key to your backup storage.**
4. **Build a new server** and restore a backup from *before* the break-in, from
   your off-site copy rather than from the old server. Restoring on the old
   server, from *Settings → Backups* or otherwise, doesn't make it safe again
   ([Moving to a new server](restoring.md#moving-to-a-new-server)).
5. **Make new keys and certificates there.** `rotate-keys --new`
   ([Rotating keys](keys.md#rotating-keys)), then a new certificate for
   each app. Delete the old certificates in Entra.
6. **Reset every sign-in** (*Something's wrong → Reset every sign-in*). It
   signs everyone out, revokes every API token and auditor link, and ends
   everyone's password and two-step sign-in, other Administrators' included.
   Only you keep a way in: the next page has you choose a new password and set
   up two-step sign-in. Finish it there and then. If you close it, make a new
   Administrator on the server with
   `docker compose exec web python -m officesentry create-admin NAME`. Then set
   a password for each person who has one. Microsoft sign-in is turned off:
   under *Settings → Microsoft sign-in*, check that the tenant and the app are
   yours, then turn it on again. Look through *Settings → Users* for an
   account nobody knows, and through email contacts, scheduled emails, alerts
   and cloud storage for an address that isn't yours. If it says that nothing
   was reset, the backup you restored was made after the database had been
   changed: close the firewall again and go back to step 4 with an earlier one.
7. **Reactivate the apps**, at least 90 minutes after step 1. Test one client,
   then the rest.
8. **Replace what the old server knew**: the mail and webhook details, and the
   rest of the list on your recovery sheet.
9. **Tell your clients, insurer and legal adviser.** Data protection deadlines
   are short, often 72 hours.

## Confirm it's you

A signed-in browser alone isn't enough to make a change an intruder would
want. Office Sentry asks for your password and authenticator code again (or
for Microsoft sign-in, if you have no password) before you change accounts and
roles, who can see a client, which clients AI assistants may read, where emails and
alerts go, API tokens, auditor links,
sign-in settings, app connections and certificates, data retention, the backup
schedule, updates or a lockdown, or delete
a client. That browser isn't asked again for 10 minutes. Five wrong answers
sign it out, without locking your account. Confirming also gives your browser a
new sign-in cookie, so a copy someone took earlier stops working. Taking access
away never asks, so nothing holds it up: revoking a token or an auditor link,
leaving a client out of AI assistants, or cutting a client off.
<!-- /since -->
