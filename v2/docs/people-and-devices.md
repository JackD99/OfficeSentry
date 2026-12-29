# People, devices, mailboxes, groups and sites

Every account, computer, mailbox, team, group and SharePoint site has a page of its own. Names in reports and in search open
them, and a client's *People* tab lists them all. Each page downloads as PDF and XLSX, and only has what you can open.

## Read a page

It opens with the answer: whether somebody can sign in, how full a mailbox is and where its mail is forwarded, whether anyone
active owns a group, or whether people outside can open something on a site. Then come what needs attention and its open findings.

- Each problem is there once, with the day it was first seen. Accepted risks are counted apart.
- Everything else is folded to a line that says what's inside. *Open all* opens every part.
- Something that couldn't be read is named, and never counts as fine. *Nothing needs attention* is only said when
  everything was read and nothing is left out for you.
- Data that's missing or more than a week old reads *Not known*.

**Copy for a ticket** copies a short summary: who or what it is, what needs attention, how to fix it and when the data was read.

| Page | What's on it |
|---|---|
| Person | Sign-in and MFA, admin roles, licences and their use, mailbox, devices, sharing, and a *Timeline* of what happened to the account in the last 90 days |
| Device | Who uses it, whether it's compliant and encrypted, saved recovery keys, updates, antivirus, known weaknesses and when to replace it |
| Mailbox | Size and growth, forwarding and rules, who can open or send from it, protocols, automatic reply and phones syncing it |
| Group or team | Owners, members and nested groups, and what membership gives: policies, admin roles and licences |
| Site | Storage, libraries and largest files, sharing settings, shared files and the team behind it |

<!-- since 2.32.0 -->
## When an account may be stolen

When the signs say so, the person's page opens by saying it, with the signs and what to do in Microsoft, in order. If your
role can't open one of the reports the signs come from, the page says which. A client who can open the page is told to contact you
instead, with the support contact on *Branding* or their own.
<!-- /since -->

## Compare with someone else, or an earlier day

For "it works for them but not for me" and "it worked last week". *Compare with someone else, or an earlier day* on an account's
page shows only what's different: teams and groups, licences, admin roles, MFA and Conditional Access policies, the mailbox,
devices and apps. Under that is what's the same and what couldn't be compared. It's for your team only.

## Follow one person or thing

*Needs attention* also has the lines reports flag about them, each with the report it comes from. A report opened from there shows
only that person or thing, with a strip to go to the next report that names them. *Checked, and not named in* lists the
main reports that don't name them, and *Couldn't check* the ones with nothing to go on. Neither is an all-clear.

The details of an app, a guest, an inbox rule or an outside forwarding address also show which of **your other clients** have the
same one. Only exact matches count, at clients and in reports you can open. Clients never see it.

## Somebody is leaving

**Before they go:** *Set a leaving date* on their page takes their last day, a note for your team and who looks after it. They go on
Coming up with what they'd leave behind. The first time the client's accounts are read after the last day, Office Sentry checks
whether they can still sign in. If they can, they move to *Act now* and whoever looks after it is emailed once. If the
accounts couldn't be read, it says it isn't known. The day ends at midnight in the time zone chosen in *Settings → Branding*.
Setting one needs *Accept risks and annotate* and *People* on that client.

**When you close the account:** a blocked account's page, or any account's after *Leaving? Show what to tidy up*, has **Before you
close this account**: licences and what they cost, the mailbox and who can open it, forwarding, phones, OneDrive and shared files,
devices, teams and groups only they own, and admin roles. Each has what to do. *Copy checklist for a ticket* copies it as a list to
tick off, and the PDF has a line for the client to sign.

**Afterwards:** *What was done, and when* is a dated record of what was closed and by whom, from the client's audit log, or from the
nightly readings where the log can't say.

It changes nothing in the client's Microsoft 365, and clients never see the date. It's forgotten 90 days after the last
day, once the account is closed.

## A new starter

An account's page says what a new starter still needs, with a one-page PDF to work through.

## Everybody at once

*Download* on *People* gives the overall picture: who needs attention and why, what to do about each reason, and a line for each
person. Above 150 accounts the PDF lists the 100 to look at first, and the XLSX has everybody.
