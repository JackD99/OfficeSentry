# The audit log add-on

After something goes wrong, clients ask: **who deleted, downloaded or shared that file? Who opened someone else's mailbox?
Who created that inbox rule?** The answers are in the client's Microsoft 365 unified audit log, which the main Office Sentry
app can't read. This add-on reads it, for the clients you choose and who approve it.

It's off until you set it up, and nothing about it shows anywhere until then.

## Before you start

- **It's a second app**, "Office Sentry audit log add-on", with its own certificate and one permission: `ActivityFeed.Read`
  on the Office 365 Management APIs. A client who doesn't approve it loses nothing they have today.
- **It never reads** email, attachments, file contents, chats or channel messages. The audit log says *that* a file was
  downloaded and by whom, not what was in it. Email subjects are never stored.
- **It isn't quite read-only.** Two of its calls to Microsoft start and stop the client's audit feed. Neither touches a user,
  mailbox, file, group, policy or setting ([The two calls that aren't reads](#the-two-calls-that-arent-reads)).
- **It starts from the day you switch it on.** Microsoft doesn't give the past through the feed.
- **It isn't available in China** (21Vianet), because Microsoft doesn't offer the feed there.

[What Office Sentry reads](what-office-sentry-reads.md#the-audit-log-add-on-if-you-approve-it) says the same in your
client's words.

## 1. Create the add-on's app

You do this once. You need a Global Administrator, Application Administrator or Cloud Application Administrator of your own
(the MSP's) tenant.

1. Open **Settings → Audit log add-on**.
2. Press **Sign in to Microsoft**, enter the code on Microsoft's page and sign in. Office Sentry uses that sign-in once and
   doesn't keep it.

Office Sentry creates the app and switches the add-on on. Nothing is read from any client yet: it only adds an **Audit log
add-on** page to each client's Settings tab.

**GCC High or DoD clients?** Create the app in that cloud too (**More options** before signing in).

**Is your server's outbound traffic limited?** Allow `manage.office.com` (in the commercial cloud) as well as the others in
[What every platform needs](deploy/README.md#what-every-platform-needs).

<details>
<summary>If your Conditional Access blocks signing in with a code</summary>

1. Open **Create the app by hand instead** on the same page and press **Generate certificate**. Office Sentry takes you to
   the add-on's card on **App connection**, where **Download .cer** saves the certificate.
2. Create the app in the Entra admin centre as the page describes: multi-tenant, the redirect URI it shows, the `.cer` file,
   and `ActivityFeed.Read` under *Office 365 Management APIs → Application permissions* and nothing else.
3. Paste its client ID into the same card on **App connection**. Saving it switches the add-on on.

</details>

## 2. Ask a client

The client has to be [connected to the main app](onboarding-a-client.md) first.

A client's page lists what has to be in place first (the add-on's app, the client's approval and nightly collection) and what
its reports are missing until then. **Your team's add-on setup** opens the settings page, with a button back to that client.

1. Open the client, then **Settings → Audit log add-on**. If the client can't be asked yet, the page says why.
2. Send their Global Administrator the link, with the email text and the **Add-on pack PDF** from the same page. The pack
   says what the add-on reads and never reads, how long it's kept, and how they remove it.
3. **Press *Mark as sent*.** This also tells Office Sentry to start by itself once they approve. Without it, an approved
   client stays *Approved* and nothing is read until an admin presses **Switch on**.
4. The client approves on Microsoft's page. Office Sentry confirms it by signing in as the add-on, starts the feed and queues
   the first collection.

**You should see** the first records within about 12 hours of the feed starting, which is how long Microsoft can take.

**If the client's audit log itself is off**, there's nothing to read. The **Audit log** column of the
[onboarding tracker](onboarding-many-clients.md#the-audit-log-column) shows it, and the check *The Microsoft 365 audit log is
on* fails. Have them turn it on in Microsoft Purview (*Audit → Start recording user and admin activity*).

**Settings → Audit log add-on** lists every client and where each has got: Not asked, Sent, Approved, On or Off.

<details>
<summary>When Office Sentry checks for an approval</summary>

- When the client's administrator comes back from Microsoft's page, then every 2 minutes for an hour, then every 30 minutes
  for 7 days.
- Every hour for 30 days after you press **Mark as sent**, while nobody has come back through the link.
- Straight away when you press **Check now** on the client's page.

A link that isn't marked as sent, and that nobody has come back through, isn't checked. **Mark as not sent** takes the mark
back, until the approval is confirmed. The tracker shows *Approved, confirming* while Office Sentry hasn't signed in to
confirm it yet.

Once an approval is confirmed, a feed that Microsoft wouldn't start is tried again every 20 minutes for 7 days. A paused
client isn't signed in to, and its feed isn't started, until it's resumed.

</details>

## 3. What you get

- **Files and mailbox access**, a report under *Alerts and activity*. It leads with the last 30 days (files deleted and
  downloaded, anyone links created, mailboxes opened by someone else, inbox rules changed, forwarding set). Then **Needs
  attention**, a table per kind of activity, who did most, and OneDrive sync per person and day.
- **Alerts**, under *Settings → Alerts*, "Files and mailboxes": a Teams, Slack or webhook post, a ticket in your PSA or an
  email to your team.
- **Each person's Timeline** lists what they did to files, sharing and mailboxes, and what someone else did to their mailbox,
  for whoever can open *Files and mailbox access* for that client.
- **The client's Activity history page** says how many records are kept and where the add-on is up to.

The report has filters, saved views, schedules, PDF, XLSX and CSV like any other, and one row per client on the Clients page.
It's only there for clients you've asked, or switched on.

**What needs attention:** an admin opening someone else's mailbox; forwarding; inbox and mail flow rules that forward,
redirect, copy or delete mail; anyone links; auditing turned off; mailbox exports; malware; and 100 files or more deleted by
one person in an hour. A file counts once when it's deleted, not again when a recycle bin is emptied.

**In *Who did most*, Shared** counts links created and people given access. SharePoint also records changes it makes itself
while somebody sets up a site or a list; those are under *Rules and permissions*, and anything it records under its own
account is listed as "SharePoint itself".

**What sends an alert:** mail forwarding set or a rule that forwards or deletes mail, a mass delete, an admin opening someone
else's mailbox, auditing turned off, a mailbox export, malware or (if you tick it) an Anyone link. Each is posted once, by
the collection that first reads it. A mailbox an admin keeps opening is posted again only after a day without.
What can't wait is looked for [through the day](#alerts-through-the-day).

**The records are read every night.** Microsoft keeps them in the feed for 7 days. If a client isn't collected for longer
than that, or its first collection comes more than 7 days after the feed started, the report says which hours couldn't be
read.

### What it keeps

About 70 kinds of record out of the thousand or so Microsoft logs for SharePoint, OneDrive and Exchange:

- files deleted, restored, downloaded, moved and copied, and sharing links and invitations;
- mail read, sent or deleted by someone other than the mailbox's owner;
- inbox rules, forwarding and mail flow rules;
- mailbox and folder permissions, and mailbox exports;
- changes to auditing itself.

Files opened or edited, and mail read by its owner, are left out. OneDrive sync downloads and uploads are counted per person
and day rather than kept one by one.

<!-- since 2.29.0 -->
**Once you've ticked that a client has been told**, under **Extra data** on its Settings tab, about 230 more kinds are kept:
changes to sites, lists and labels, mailboxes and distribution lists, email protection, connectors and admin roles in
Exchange.

- They're in the report library under Activity, for your team only. They aren't on Timelines, and send no alerts.
- They start from when you ticked it. Nothing earlier is kept.
- They say who changed what and when, and which settings. What a setting became is only kept where it can't be a password,
  a message or somebody's address, though people added to a list and senders you allow or block are named. An automatic
  reply's words are never kept, only that it was set.
- Microsoft's own changes come in thousands, so 20 of a kind are kept a day.
- They're kept as long as the rest, and deleted with it.

<!-- /since -->

### Alerts through the day

By default Office Sentry also reads each client's audit log **every 30 minutes**, so you hear about what can't wait
**usually within about two hours**. Microsoft takes 60 to 90 minutes to list most activity, sometimes longer, and
promises nothing, so it's never instant.

| Sent straight away | In the night's message |
|---|---|
| Mail forwarded anywhere that isn't one of the client's own mailboxes, by a setting or a rule | Mail forwarded to one of their own mailboxes |
| A rule that deletes or moves mail and looks like a hacked mailbox: it looks for words like "invoice", has a name that's hardly there, marks mail as read, or uses a folder nobody opens, such as RSS Feeds | Other rules that delete mail |
| One person deleting 100 files or more in an hour, and again if they go on to delete more than that alert said | An admin opening someone else's mailbox |
| Auditing turned off, or a mailbox left out of it | An Anyone link, if you tick it |
| A mailbox export, or malware in a file | |

A contact or a guest can look like someone inside the client, so an address Office Sentry doesn't know as one of the
client's mailboxes counts as outside.

- **One message per client each time**, with identical changes on one line ("3 times"). It shows at least one of
  each kind and says how many more there were, so a flood of harmless changes can't hide the one that matters.
- **If the audit log can't be read any more**, because someone removed the add-on or stopped the feed, you get an
  alert that says so, after three to four hours of refusals or as soon as the nightly collection finds out. Reading
  through the day never switches a client off by itself.
- **If your webhook, email or PSA doesn't answer**, Office Sentry tries again for 3 days, then gives up and
  says so under *Recent alerts*. Alerts wait during a lockdown, and that time doesn't count.
- **Who's read through the day:** clients the add-on is on for, while alerts have somewhere to go and at least one of
  the kinds on the left is ticked for them. To go back to once a night, change *Check for them* under
  *Settings → Alerts*, "Files and mailboxes".

It reads nothing it didn't before, only sooner, with the same one permission. The client's **Audit log add-on** page
says when it was last read and, if that's failing, why.

## 4. How long it's kept

**2 years** by default, from 6 months to 7 years or forever: *Files and mailbox events* under **Settings → Data retention**.
They're stored with the rest of the activity history, in monthly files beside the database, and backed up and restored with
it.

A client can have its own period, on its **Settings → Defaults and overrides** page. The request email and the pack give the
client's own, so send the pack again if you change it afterwards.

<!-- since 2.29.0 -->
**Records from before 2.27.** The first night after the update to 2.29, records the add-on stored before 2.27 are brought in
line with what it stores now. No event is deleted, and who did what and when stay as they were. The activity log says how
many before it starts, and again when it's done.

- **It can't be undone.** Backups made before that night keep the older records until they expire. So do alerts already
  raised, for up to 30 days.
- After restoring a backup, it looks again by itself: the next night after the restore command, or once you've finished
  looking over a restore made on the Backups page.
- Each month's file needs about twice its own size free. If there isn't room, it tries again the next day.

<!-- /since -->
## 5. Switching it off

**For one client:** **Settings → Audit log add-on → Switch off** on the client. Nothing more is collected. What was collected
stays until retention removes it, unless you tick **Also delete the events collected**.

**Changed your mind?** **Switch on again** starts it without asking the client, as long as they haven't removed the app. It
waits while Office Sentry is still telling Microsoft to stop. If Microsoft refuses a stop at your end (the add-on app's
certificate, an outage), the page says why, and Office Sentry sends it again every hour for a week.

**Everywhere:** the switch on **Settings → Audit log add-on** hides its report, pages and people's Timelines. Custom reports,
scheduled emails and month-end plans that include it go out without it. It can't be switched off while any client's feed is
on or being started, archived clients included. The page names them: switch those off first.

**It also goes off when:**

- **the client removes the app** from *Enterprise applications* in their tenant. Office Sentry notices at the next
  collection and shows the client as Off with the reason. Their approval went with the app, so send the link again to switch
  it back on;
- **someone turns the feed off at Microsoft** for one kind of record. Office Sentry stops the other kind too, so nothing is
  left on that nobody reads;
- **you delete the client.** That stops its feed and deletes what was collected with everything else.

## When something goes wrong

The client's **Audit log add-on** page says what Microsoft answered, in words. The usual ones:

| What it says | What to do |
|---|---|
| The client hasn't approved the add-on yet, or has removed it from their tenant | Send the link again. If they've only just approved, wait for the next check or press **Check now** |
| Microsoft's audit log feed refused, and Office Sentry tries again in 20 minutes | Usually nothing. If it keeps happening, check the tracker's **Audit log** column: Microsoft won't start a feed for a client whose audit log is off. Turning it on in Microsoft Purview can take a few hours to take effect |
| Office Sentry couldn't reach Microsoft's audit log feed | Nothing: it tries again shortly |
| Office Sentry can't read this client's audit log any more (an alert) | Ask the client whether they removed the add-on. If nobody meant to, treat it as suspicious: it's what someone would do to keep the other alerts quiet. Then send the link again |
| A problem with the add-on app's certificate | Replace the certificate on **App connection**, as for the shared app |

**The add-on's certificate** is on **App connection** beside the shared app's, with the same expiry warnings. Its test only
signs in; it reads nothing.

**Don't change the add-on app's client ID** unless you have to. Every client would have to approve the new app: they're all
shown as Off, with the reason, until you send them the link again.

## The two calls that aren't reads

Everything else the add-on sends only reads. These two are the only exception to Office Sentry's "GET only" rule, and both are
in `tests/test_no_writes.py`'s allow-list with the reason.

| Call | When Office Sentry sends it | What it does |
|---|---|---|
| `POST .../activity/feed/subscriptions/start` | Once per kind of record (SharePoint and OneDrive, Exchange) for a client you asked for, after Office Sentry has confirmed the client approved the add-on | Asks Microsoft to make the client's new audit records available to the add-on's app |
| `POST .../activity/feed/subscriptions/stop` | For each kind of record that may still be on, when you switch the add-on off for a client or delete the client, or when Microsoft says the client's feed is off for one kind (the other is stopped too) | Asks Microsoft to stop |

The audit log itself carries on as before. A nightly collection never sends either: when it finds part of a feed off, a task
sends the stop for the rest afterwards. Both are in Office Sentry's activity log (`audit_feed_started`,
`audit_feed_stopped`), and in the client's own logs at Microsoft.
