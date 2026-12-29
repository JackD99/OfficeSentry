# Client portal

Give your clients' people their own sign-in, and choose what they see. Each account only ever sees its own company.

1. **Choose the pages.** Open **Settings → Client portal** and tick the default pages, detail reports and evidence schemes
   for all clients.
2. **Check it as they'd see it.** Open a client's **Settings → Client portal → See as this client**.
3. **Let people in.** Add an account under **Settings → Users**, or let them
   [sign in with their own Microsoft account](client-sign-in.md).

These settings only decide what's shown. They never give anyone a role or access to a client.

## What you can choose

| Page | What the client sees | On from the start |
|---|---|---|
| Monthly review | The review on the web and as a PDF, with your note and recommendations. If you approve reviews first, it's the last one you approved | Yes |
| Their grade | Their grade, A to E, how it moved, what was fixed and what stands before the next letter, also in their reports and emails | Yes |
| Findings | Every open finding and what was fixed, with downloads | Yes |
| Mark done or ask | Replying to your recommendations | Yes |
| Report history | Every report you've sent them, exactly as it was sent | Yes |
| What changed | Month-over-month changes to their settings, findings and figures | No |
| People, mailboxes, groups and sites | A page for each account, mailbox, group and SharePoint site | No |
| Emailed reports | Which reports are emailed to them, and when | No |

**Reports.** Pick detail reports and evidence schemes one by one, or choose **All**, which includes reports added later.

Some reports have a part you choose by itself: *Risk detections* is part of *Risky users*, for example, and says so under its name. Tick both and the client sees them on one page. Tick one and that's all they see, on the page and in its downloads. A choice you made before the reports were joined shows them exactly what it did.
**All** leaves out *Routes to admin*, which lists ways to become an admin: a client sees that only when you choose **Only
those selected** and tick it. Until you do, the check behind it, *Nobody can give themselves admin rights*, is left out of
their pages, their downloads and what you email them. When an alert goes to the client's own contacts and to your team, and
it has something from this check, the client's email leaves it out and your team gets an email of its own with everything.
The alert's preview shows both. If only the client's contacts are on the alert, nobody is emailed about it: put somebody
from your team on it too, or use *Alerts for every client* on To send, which goes to your team only. Reviews, and
the Monthly review as your team sees it, say when this check has found something.
Six more checks work the same way, each with the report it goes with: antivirus with *Laptop protection*, known attacks and
software past its support date with *Software weaknesses*, data loss policies in test mode with *Data protection*, and Azure
backups and open ports with *Azure backup and updates* and *Azure security and access*. **All** includes these reports; on
the list a new install starts with, they're off until you tick them.

**Full evidence packs need two of these reports.** *Laptop protection* and *Software weaknesses* are where packs get their
answers on antivirus, supported software and updates. Neither is on the list a new install starts with. Until you tick both,
the client's own copy of a pack, and one you email them, says it leaves out what the data shows for those controls. It says
so whether or not there's a problem, and never says that everything passes. Tick them if you want the client to have the
full pack. An answer you write yourself is in every copy.

Your team's copy always has what the data shows, so it can say *Fail* where the client's says *Your evidence*. A pack you
download, or share with an [auditor link](evidence.md#auditor-links), is your team's copy. While a client's copy leaves something
out, its people don't see the files made for an auditor in *Report history*, older ones included. Your team still does, and
you can send one.

**A person's page follows the same choice.** If you show *People, mailboxes, groups and sites*, an account's page has what a
report says about that person only when you show that report too. So a route to admin rights is there only if you ticked
*Routes to admin*.

**A device's page comes with the *Devices* report.** It follows the same choice: its antivirus is there only if you show
*Laptop protection*, for example. Selecting a row of any report shows the columns that table shows them, and nothing it
leaves out.
**Only those selected** keeps to your list. A new install starts with every evidence scheme and ten detail reports: MFA
coverage, Admins and roles, Inactive accounts, Guests and sharing, Mail forwarding, Email domains, Devices, Secure Score
trend, Licences and subscriptions, and Licence waste.

A person's, mailbox's, group's or site's page shows what it is and has: its details, licences, roles, settings and size. What
it repeats from a log or from the files people share is there only with the report it comes from: *Sign-in activity*, *Legacy
sign-ins*, *Risky users*, *Admin activity*, *Files and mailbox access* or *Shared files*. On a person's Timeline, that goes for
every event. The page says when it left something out.

The Timeline also has events from *Risk detections*, *What email protection stopped* (dangerous
links clicked), *Quarantine and threats*, *Security alerts* and *Phishing simulations and training*, each only with that report.

An install that already had client accounts when it was upgraded keeps every page those accounts could open.

**How they compare** puts a client's grade and key figures beside the usual range of your other clients, on their home
page. It's off until you tick it. No other client is named, and a figure needs at least five others that have it.
[Client grades](client-grades.md#showing-a-client-how-they-compare) says exactly what it shows.

**Hiding a report doesn't recall a file you already sent.** Turn off Report history as well to hide those files from the
portal.

A check you leave out of a client's month-end report is also left out of their Findings and What changed pages, of
their lists of people, mailboxes, groups and sites, and of the page for each one, with the downloads, for that month. So
they agree with their home page and review. Your team's own pages still list it.

When something your team found is kept from a client this way, or because nobody picked its report, their home page, review
and Findings page say *This copy doesn't list everything we found. Ask us, and we'll go through the rest with you.* They never say what it was, and
never call things in good shape because of what they leave out. Before a month is approved, somebody decides about each
critical or high problem the client won't see: put it in that month's review, or leave it out and say why. The reason is
for your team only.

Leaving a check out hides the finding, not the facts behind it. They can still show under **Needs attention** on a
person's, mailbox's, group's or site's page, in detail reports and in evidence packs.

Leaving a check out doesn't change *Questionnaire answers* in a custom report: those rest on every check, or they wouldn't be true.

For an auditor or insurer who has no account, use an [auditor link](evidence.md#auditor-links) to one evidence pack instead.

<!-- since 2.32.0 -->
## When a client sees a review

It depends on the client's [report plan](sending-reports.md#send-it-every-month):

| The client's plan | What they see on their pages |
|---|---|
| Waits for approval, or only publishes to the portal | The last review you approved. It doesn't change until you approve the next one |
| Waits for approval, and nothing approved yet | *Your first review is on its way*, with any reports you've sent them before |
| Sends by itself, or no plan | The review as it is now |

- **It covers every way in:** the home page and grade, the review on the web, its PDF, spreadsheet and CSV, and any email
  with the review, its summary or a custom report in it.
- **A scheduled email waits.** If its day comes before you've approved the month, it stays put, *Delivery history* says why, and
  it goes by itself once you approve. Emails that only go to your team don't wait. One with only detail reports goes on
  time, and says nothing about the review.
- **Your team sees today's review**, with a line at the top saying which one the client sees. *See as this client* shows
  theirs.
- **Findings, What changed, detail reports and evidence packs are always up to date**, and so are the parts of a custom report
  drawn from them or from the quarter. If you want nothing to reach a client
  before you've looked, untick those pages.
- **After updating to 2.32**, a client whose month you had already approved or sent sees what they saw before. The others
  see that their review is on its way until you approve one, and still have the reports you sent them.
<!-- /since -->

## What they read about your team

Clients read that your company did something, never which of your staff: who accepted a risk, wrote a note for them,
confirmed a change or gave an answer. It's the name under **Settings → Branding**, or *your IT provider* until you set one.
That goes for the portal, reviews, downloads and emails. Your own pages and the activity log still say who. A contact you
put in your branding, and anything you type yourself, is shown as you wrote it.

## Different choices for some clients

- **For a group:** select it on the default page.
- **For one client:** open its **Settings → Client portal**. You can switch it back to the inherited settings there.

A client's own choice wins. Without one, a client in several groups that have choices sees only the items those groups
share. A client in no such group gets the default.

If a saved choice can't be read, after a damaged restore for example, the client sees only the home page until you save it
again.

## What their people see now

A client's **Settings → Client portal** opens with what each of its people is really shown, not just what's ticked. That
depends on their role, their own access and how they sign in too. It says when a role keeps back something you've ticked, and
when a report needs the audit log or Azure, and it's off. Only people who manage users see the names; everyone else sees how many.

## Before anyone sees more, or less

If a change would show a client's people something new, or take something away, you're asked first. Office Sentry lists each
client affected and what would change, and saves it once you agree. That covers a client's own choice, a group's, the
default, going back to inherited settings, and moving clients in or out of a group or deleting one. Clients with no client
accounts aren't counted.

It also asks once when you change the default or a group's choice, or drop a saved choice, even if nobody would see anything
different.

The default page lists the clients and groups with a choice of their own.

## Check the client view

**See as this client**, on a client's **Settings → Client portal**, shows you the portal as its people see it. It lasts
until you select **Back to staff**, in every tab of that browser session. It blocks changes, and doesn't sign you in as a
client.

It shows what a Client viewer sees, limited by your own permissions on that client. A particular person may see less, if
you've customised their access. The activity log records who started and left a preview, and for which client.

## Respond to recommendations

Clients can mark a recommendation done on their side, or ask about it. Open replies appear on **Today**, and on the client's
**Client portal** page. Answer there, or leave the answer blank to acknowledge it. Your answer appears beside the
recommendation while it's on the client's home page.

- **Marking work done doesn't close the finding**, or change anything in Microsoft 365. The next collection shows whether
  it's fixed.
- Other people with access to that client's recommendations can see the conversation. Its author can withdraw a reply you
  haven't answered.
- Staff-only notes and commentary you haven't approved stay out of the client's copy.
- If you approve reviews before they go out, the client is asked about a month only once you've approved it.
- Beside each suggestion the client reads who does it, what you need from them and the cost. Office Sentry doesn't know what you charge, so the cost reads *Ask us about the cost*, and a date is there only if you gave one.
- A question can be up to 2,000 characters. Each client account can ask 20 a day, and mark 100 recommendations done.

### Yes or no

When all you need is a go-ahead, the client sees **Yes, go ahead** and **No, leave it as it is**, with room for a reason.
Neither changes anything in Microsoft 365, closes a finding or accepts a risk.

- You see who answered, when, what they were asked and why, on **Today** and the client's **Client portal** page.
- After a no, **Accept risk** on that finding starts with the client's reason. Change it, or don't accept the risk.
- If what you're asking changes, the client is asked again. Their earlier answer stays, marked as being about something
  else.
- After a yes, the client's page says when the check has passed on newer data.
- Each client account can answer 100 times a day.

### Requests that use what you already know

Some requests ask only what Office Sentry can't tell. This works from the reports the client sees in their portal, so a
report you haven't picked is never mentioned.

| The check found | The report it needs | What changes |
|---|---|---|
| Administrators MFA doesn't cover | *Admins and roles* | An emergency account you've confirmed isn't asked about |
| Apps that can read mail or files | *Unused apps* | Each app is named with when it was last used |
| Devices that break your rules | *Devices* | Only devices with no check-in for more than 30 days are asked about |
| Too many Global Administrators | *Admin activity* | Says how many made a change lately, and asks about the rest |

*Unused apps* and *Admin activity* aren't in the suggested set, so requests about apps and Global Administrators only get
shorter for clients you've picked those reports for. For everyone else, and when something is missing, such as a date, the
client reads the usual request.

**Confirm an emergency account** on the client's month-end review, under *not covered by MFA*. It shows accounts that look
like one, with when each was created and last used. Attackers use names like *breakglass* too, so check with whoever set it
up. The finding stays open, and what the client reads doesn't name the account. An account with no second sign-in step is
still asked about, because a password alone gets into it, and so is any account while the client can't see *Admins and
roles*. The review says which it is.

## Who can change it

| To | You need |
|---|---|
| Set the default, or a group's choice | *Settings* |
| Set one client's choice | *Manage clients* and *Security findings and reviews* on that client |
| See as this client | *Security findings and reviews* on that client |
| Answer a reply | *Review month-end reports* and *Security findings and reviews* on that client |
| Confirm an emergency account | *Review month-end reports*, *Accept risks and annotate* and *Identity and access reports* on that client |
