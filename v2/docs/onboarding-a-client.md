# Adding a client

There are four steps: add the client, get their approval, give the app one role, and let the first collection
run. A checklist on the client's page ticks each one off as it happens, so you can stop and come back.

> Office Sentry reports on a client's Microsoft 365. It never changes anything in it. If your client asks what
> they're approving, send them [What Office Sentry reads](what-office-sentry-reads.md), which is written for them.

Adding a whole customer list? See [Adding many clients](onboarding-many-clients.md).

Using Office Sentry for **your own company**? The same four steps apply, and you're the client
([For your own company](#for-your-own-company)).

## Before you start

- **Office Sentry is set up.** *Settings → App connection* says **Ready**. If it doesn't, finish the
  [quick start](../../README.md#quick-start) first.
- **You're allowed to add clients.** Administrators and Team leaders are.
- **Someone can approve it.** That's a **Global Administrator** of the client's Microsoft 365, or you, if you
  reach the client [through Partner Center](#through-partner-center-gdap).

## 1. Add the client

Open *Clients → Add client* and fill in:

- **Client name**, as you want it to read on reports.
- **Tenant ID or domain.** Any domain the client uses in Microsoft 365 will do, such as `contoso.onmicrosoft.com`.
- **Microsoft cloud.** Leave it on *Commercial*, unless the client is in
  [GCC High, DoD or China](reading-microsoft-365.md#gcc-high-dod-and-china).

The client's page opens with the checklist at the top.

## 2. Get admin consent

"Admin consent" is Microsoft's name for the client agreeing that an app may read their tenant. Pick the way that
suits you:

| Who approves | What to press |
|---|---|
| **You**, with a Global Administrator account in the client's tenant | **Grant admin consent** on the checklist |
| **The client** | **Send to client** on the checklist |
| **You**, with your partner account | See [Through Partner Center](#through-partner-center-gdap) |

### Approving it yourself

1. Press **Grant admin consent**, in the browser where you're signed in to Office Sentry.
2. Sign in to Microsoft with your Global Administrator account **in the client's tenant**, not your own.
3. Check the permissions and accept. Microsoft sends you back, and the first collection starts by itself.

This link is only for you. It works once, within an hour, in the browser that opened it. Reload the page for a new
one, and don't forward it: the client has a link of their own.

### Sending the link to the client

1. Press **Send to client**. The page has a message ready to copy and a **Consent pack PDF** to attach. The pack
   says how to approve, what Office Sentry reads, and how to remove it later.
2. Email both to someone at the client who is, or can reach, a Global Administrator.
3. Press **Mark as sent**.

The person who decides at a client is often the owner, not somebody technical. The message starts with a link to one
plain page for them, made to be read on a phone in two minutes: what Office Sentry is, what it can and can't do, where
the information is kept, who sees it, how to switch it off and who to ring. The steps and every permission are folded
away underneath for their IT person. The PDF opens with the same page.

- **See the page they read** shows it to you first. Anyone with its address can open it without signing in, and it
  shows nothing collected from the client. Its address works for 90 days, or until you archive or
  delete the client. Copy the message again for a new one.
- The number to ring comes from *Settings → Branding*, *Who clients should contact*, or the client's own contact if it
  has one. The page tells you if there's nobody there yet.
- If your portal can't be reached from outside your network, the link won't open for the client. Send the PDF instead. With
  `OFFICESENTRY_REACH=private` the message leaves the link out and points at the PDF.

**Is your portal [kept off the internet](deploy/private.md#when-a-client-approves)?** The approval still works, but the client's
browser can't open the thank-you page. Once you've set `OFFICESENTRY_REACH`, the message says so. *Mark as sent* matters here: without
it, Office Sentry doesn't look for the approval by itself.

The client's link never expires. Once they approve, Office Sentry signs in to their tenant to make sure, then starts
the first collection. That's usually within minutes. **Check now** on the same page checks straight away.

### Through Partner Center (GDAP)

You can approve for the client with your own partner account if your GDAP roles there include
**Privileged Role Administrator** or Global Administrator. *Cloud Application Administrator* and
*Application Administrator* aren't enough for this app.

1. If your role is only active on request, activate it.
2. Open the client's link from Office Sentry and sign in with your partner account. Use the link as it is: it names
   the client's tenant, and a general Microsoft link would approve the app in your own tenant instead.
3. Accept, then press **Check now** on the client's **Send to client** page.

Tell the client before you do this. The approval shows in their audit log under your account.

These steps follow Microsoft's documentation but haven't been tried on a live GDAP relationship yet. The details are in [How GDAP approval works](onboarding-many-clients.md#how-gdap-approval-works).

### If it didn't work

- **`AADSTS50011`**: Office Sentry's address doesn't match the app's. Here's
  [the fix](troubleshooting.md#aadsts50011-on-the-consent-page).
- **Consent was not granted**: someone cancelled, or Microsoft refused. The reason follows the message.
- **Consent came from a different tenant**: you signed in to the wrong tenant, often your own. Nothing was recorded.
  Try again with an account in the client's tenant.
- **That consent link has already been used or has expired**: nothing was recorded. Open a new link from the client's
  page.
- **Office Sentry couldn't confirm the tenant ID**: nothing is wrong. The approval is recorded, and Office Sentry
  carries on using the domain. You can enter the tenant ID on the **Manage** page later.

## 3. Assign Global Reader (for mailbox data)

Exchange Online only answers an app that holds an admin role. **Global Reader** is the one to use: it can view
settings and can't change them. It can't open anyone's mailbox. It could open email held in quarantine, which Office
Sentry [never does](what-office-sentry-reads.md#what-office-sentry-never-opens).

In the **client's** tenant:

1. Open the *Microsoft Entra admin centre → Roles and admins → Global Reader*.
2. Press *Add assignments* and pick the Office Sentry app, usually called **Office Sentry (read-only)**.
3. Back in Office Sentry, press **Check again** on the checklist. Microsoft can take up to an hour to apply the role.

The checklist links to the client's Entra admin centre and gives the app's exact name to search for. Once **Check
again** finds the role, the mailbox data is collected straight away.

Skip this and most reports still work. You'll be missing mailboxes and their sizes, forwarding addresses, mobile
devices, distribution lists, mail flow, mail protection, quarantine and whether the client's audit log is on. The
checks that use them say *not checked*.

Don't give the app Global Administrator or Exchange Administrator instead. They work, but they let it do far more
than reporting needs, and Office Sentry warns you if it finds them.

## 4. First collection

There's nothing to press. Collection starts when the approval is recorded, and the first results appear within a few
minutes. A large tenant takes longer. After that, Office Sentry collects every night, at 02:00 unless you
[changed the time](../DEPLOY.md#when-things-run).

Still nothing after a while? See [The background worker isn't running](troubleshooting.md#the-background-worker-isnt-running).

The checklist's last step compares the permissions the client granted with the ones Office Sentry asks for. If any
are missing, it names them and gives you a link to approve again.

When the checklist is finished, open **Monthly review** at the top of the client's page. That's your first
report. Add your company's name under *Settings → Branding* before you download or send it: until then you can only read it.

### The client's first report

The first report a client gets is a **starting point**. It says where things stand today, the three things to do first
and what you plan to do about them. Every finding and figure is still in it.

1. Add your company name under **Settings → Branding**, if you haven't. The first report waits for it.
2. Open the client's **Emails** tab and press **Send now** on the report. Nothing goes yet: you see the email, its files
   and who gets it. If you approve reports before they go, open the client's review under **Reviews** instead.
3. Beside each of the three things, choose the month you plan to do it. Leave any you haven't agreed.
4. Press **Send now** on that page, or leave it to go when it's scheduled.

The first report also waits until the first collection has finished. A scheduled one goes by itself, once, when it's
ready. The second report then shows what has improved.

Did you already report to this client another way, or send the first one by hand? Say so under **First report** on their
**Emails** tab.

If something says **not checked**, the client's licence usually doesn't include it, or the data hasn't arrived yet.
The reason is always next to it.

## Your own tools

Under Microsoft's steps, the checklist has a second part, **Your own tools**. It only lists what you use:

| On the list | When it's there | What to do |
|---|---|---|
| **Autotask, ConnectWise or HaloPSA** | You've connected it and tickets are on | Match the client to its company, so its tickets go to the right place |
| **Hudu or IT Glue** | You've connected it | Match the client to its company and switch its record on |
| **Agreed seats** | You've agreed a number of seats with any client | Enter what you agreed with this one |
| **Domain lookups** | You've switched them on | Nothing. It says whether this client's domain names are looked up |

**Set up** opens the right page. If this client doesn't have one of them, press **Not needed** and it's no longer counted
as left. **It is needed** puts it back.

An item says **Check** when it was set up and something has changed since, such as a company that was renamed in Autotask.

Once Microsoft's side is finished, anything left stays at the top of the client's page. The whole list is always on
**Settings → Manage**. If you can't open a tool's settings, the list says so, and somebody who manages settings can do it.
The client's own people never see this part.

**Which clients were missed?** *Settings → Client settings → Something left to set up* lists every client with a step
left, in Microsoft 365 or in your own tools, and names what's left in your tools.

## What next

- <a id="5-connection-health-the-manage-page"></a><a id="6-read-the-data-collection-page"></a><a id="warnings-on-partial-runs"></a><a id="errors-on-failed-runs"></a><a id="checks-that-show-not-checked"></a>**A warning or an error on a client?**
  [Connection health and data collection](client-connection.md) lists each one and its fix.
- <a id="onboarding-many-clients"></a><a id="adding-clients-from-partner-center-gdap"></a><a id="approving-several-clients-yourself"></a>**More clients to add?**
  [Adding many clients](onboarding-many-clients.md) covers spreadsheets and Partner Center.
- <a id="re-consent-when-permissions-change"></a>**A new release asks for more permissions?**
  [Approving new permissions](client-connection.md#re-consent-when-permissions-change).
- <a id="pausing-and-archiving"></a><a id="offboarding-a-client"></a>**A client leaving, or on hold?**
  [Pausing, archiving and offboarding](offboarding-a-client.md).

## For your own company

Add your own tenant and approve it yourself. Choose *For our own company* in **Settings → Setup guide**, and with one tenant the menu
says *Your company*, opens straight on it, and leaves out what's only for looking after clients, such as To propose, client groups
and seats to bill. Pages, PDFs and your team's emails say *your company* where they'd say *client*. Some notes on reports, the
spreadsheets and these guides still say *client*.

Nothing is deleted and nobody approves anything again. *For clients we look after*, on the same page, brings everything back, and so
does adding a second tenant.
