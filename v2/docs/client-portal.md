# Client portal

Open **Settings → Clients → Client portal** to choose the default pages, detail reports and evidence schemes. Select a group to give its members a different set. On a client's **Settings → Client portal**, a client manager can set an individual choice or switch back to inherited settings.

A client's own choice takes precedence. Otherwise, if several groups have choices, the client sees only the items they share. Clients in no configured group get the default. An account still needs access to that client and the relevant report area. These settings never grant a role or add a client to an account.

A saved choice that can't be read, after a damaged restore for example, shows only the home page until you save it again.

## What you can choose

| Page | What the client sees |
|---|---|
| Monthly review | This month's review on the web and as a PDF, with your note and recommendations once the month is approved |
| Their grade | Their grade, A to E, and how it moved |
| Findings | Every open finding and what was fixed, with downloads |
| Mark done or ask | Replying to your recommendations |
| Report history | Every report you've sent them, exactly as it was sent |
| What changed | Month-over-month changes to their settings, findings and figures |
| People, mailboxes, groups and sites | A page for each account, mailbox, group and SharePoint site |
| Emailed reports | Which reports are emailed to them, and when |

<!-- since 2.9.0 -->
A check you leave out of a client's month-end report is also left out of their Findings and What changed pages, and the downloads of both, for that month, so they agree with their home page and review. Your team's own pages still list it.
<!-- /since -->

You pick detail reports and evidence schemes one by one, or choose **All**.

**How they compare** puts a client's grade and key figures beside the usual range of your other clients, on their home page. It's never on until you tick it, on new and upgraded installs alike. No other client is named, and a figure needs at least five others that have it. [Client grades](client-grades.md#showing-a-client-how-they-compare) says exactly what it shows.

To show one evidence pack to an auditor or insurer who has no account, use an [auditor link](auditor-links.md).

New installations start with the first five pages, every evidence scheme and ten detail reports: MFA coverage, Admins and roles, Inactive accounts, Guests and sharing, Mail forwarding, Email domains, Devices, Secure Score trend, Licences and subscriptions, and Licence waste. Upgrading an installation with client accounts keeps all existing pages available within their roles. Choosing **All** includes future reports in that category. Choose **Only those selected** for an explicit list. Hiding a live report does not recall a file already sent. Turn off Report history as well to hide those files from the portal.

## Who can change it

| To | You need |
|---|---|
| Set the default, or a group's choice | *Settings* |
| Set one client's choice | *Manage clients* and *Security findings and reviews* on that client |
| See as this client | *Security findings and reviews* on that client |
| Answer a reply | *Review month-end reports* and *Security findings and reviews* on that client |

<!-- since 2.9.0 -->
## What their people see now

A client's **Settings → Client portal** opens with what each of its people is really shown, worked out from their role, their own access and how they sign in, not from the ticked boxes. People who see the same are one line. It says when a role keeps back something you've ticked, and when a report is ticked but the add-on it comes from is off. Names show to people who manage users; everyone else sees how many.

## Before anyone sees more, or less

A change that would show a client's people something new, or take something away, isn't saved straight away. Office Sentry lists each client affected and what it would newly show or take away, and saves it once you agree. That covers a client's own choice, a group's, the default, going back to inherited settings, and moving clients in or out of a group or deleting one. Clients with no client accounts aren't counted.

It also asks once when you change the default or a group's choice, or drop a saved choice, even if nobody would see anything different.

The default page lists the clients and groups with a choice of their own.

<!-- /since -->

## Check the client view

Open a client's **Settings → Client portal → See as this client**. The preview lasts for this browser session until you select **Back to staff**. All tabs in that session share it. The preview uses the Client viewer role, limited by your own permissions on that client. A particular person's overrides may narrow their view further. It blocks changes and does not sign you in as a client.

The activity log records who started and left a preview, and for which client.

## Respond to recommendations

Clients can mark work done on their side or ask about a recommendation. Other people with access to that client's recommendations can see the conversation. An author can withdraw an unanswered reply. Marking work done does not close the finding or change Microsoft 365.

Open replies appear on **Today**. Open the client's **Client portal** page to review them. Staff with month-end review and security access can answer or leave the answer blank to acknowledge. A question can be up to 2,000 characters, and each client account can ask 20 a day. The answer appears beside the recommendation while it is on the client's home page. Staff-only notes and unapproved commentary stay out of the client copy.

A client account can mark 100 recommendations done in a day.
