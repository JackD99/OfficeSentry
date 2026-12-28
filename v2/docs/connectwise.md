# ConnectWise PSA

Get **a ticket in your ConnectWise PSA (ConnectWise Manage) for the Office Sentry alerts you choose**, in the client's own
company. It works as [Autotask tickets](autotask.md) do.

> **New, and not yet tried on a real account.** It's built from ConnectWise's own API definition, version 2026.11, and
> tested against a stand-in made from it. Start with a test ticket, and please
> [tell us](https://github.com/JackD99/OfficeSentry/issues) how it goes. [What we couldn't confirm](#what-we-couldnt-confirm)
> is listed below.

It's off until you connect it, and every Administrator is told when somebody does.

## Setting it up

1. **Make a security role for it** in *System › Security Roles*, with only these permissions:

   | Module | Permission | Level |
   |---|---|---|
   | Companies | Company Maintenance | Inquire: All |
   | Service Desk | Service Tickets | Add: All, Inquire: All |
   | System | Table Setup | Inquire: All, customised to allow only Service Board, Priority and Source |

2. **Add an API member** in *System › Members › API Members* with that role. On its *API Keys* tab, make a key and copy both
   halves. The private key is shown once.
3. **Get a client ID**, which ConnectWise wants from everything that uses its API. It's free: sign in at
   [developer.connectwise.com](https://developer.connectwise.com/ClientID) and register an integration for your own use.
4. **Connect it.** In Office Sentry, open *Settings › ConnectWise PSA* and enter:
   - **Address**: `api-na.myconnectwise.net` in North America, `api-eu` in Europe, `api-au` in Australia. If you run
     ConnectWise yourself, enter your server's address.
   - **Company**: the one you type to sign in to ConnectWise.
   - The **public key**, **private key** and **client ID**.

   Save, and Office Sentry reads your companies, boards, priorities and sources.
5. **Choose the ticket defaults.** Pick a service board and save. Its statuses, types and teams are read then. Use a board that
   your clients can't see in the portal, if you can. Pick your own company too, for problems with Office Sentry itself.
6. **Match clients to companies**, as described [below](#matching-clients).
7. **Create a test ticket.** Look at it in ConnectWise, and if your clients have a portal, check what they'd see.
8. **Tick *Create tickets* and save.**

**Is your ConnectWise on your own network?** Then its address is refused until you name it on the server, in
`OFFICESENTRY_PRIVATE_SERVICES` ([DEPLOY.md](../DEPLOY.md)). It still needs a valid certificate.

## Matching clients

A ticket in the wrong company shows one client's problems to another, so Office Sentry never decides a match by itself.

- A company with the client's name is offered beside an empty box. It counts once you tick it and save.
- If the names differ, or the company already belongs to another client, you're asked again before it's saved.
- Before each ticket, the company is looked up again. If it was deleted or renamed since you matched it, the ticket waits. The page
  shows *Waiting for you*, and the ticket goes once you've confirmed the match or picked another company.
- If you correct a match, the tickets already made in the old company are listed with links. Office Sentry doesn't touch them.
  Nothing more about what was found goes there: a note that's still to come only says that the problem has cleared.
- A client that you rename later is pointed out with *Not the same name*, once. Tick it if the ConnectWise company is still right.

## What a ticket says

The title only says whose it is and how many: "Contoso: 3 new findings". What was found goes in the ticket's **internal analysis**,
never in its discussion, which is what clients see. No contact is set and nobody is emailed. The note added when a
problem clears is internal analysis too.

Choose *Only the title and the link* if you'd rather that nothing about the findings leaves Office Sentry.

Everything else is as with Autotask: [one ticket for each alert](autotask.md#what-happens), a priority that follows the
severity, one ticket for a problem however long it lasts, and new tries after 5 minutes, 30 minutes, 2 hours and 8 hours.
Each ticket carries a reference of its own (its external reference), which is looked for before the ticket is sent again, so a lost
answer doesn't make two. When that can't be checked, it isn't sent again, and the page says so.

<!-- since 2.31.0 -->
One client can have its own ticket fields, priorities, due time and ticket text, though not its own board. Open the client, then **Settings → Defaults and overrides** ([Defaults and overrides](client-overrides.md)).
<!-- /since -->

## When it doesn't work

| What you see | What to do |
|---|---|
| *ConnectWise refused the API member (HTTP 401)* | Check the company, both keys and the client ID |
| *ConnectWise didn't let the API member do this (HTTP 403)* | Compare its security role with step 1 |
| *ConnectWise's API wasn't found at that address (HTTP 404)* | Check the address. In the cloud it starts with `api-` |
| *HTTP 400*, and a field that's required | Your board needs it: choose a type, status or team, then *Try again* |
| *Waiting for you* | The client's company was renamed, deleted or taken off. Confirm the match or choose another |
| *Couldn't look for a ticket an earlier try made* | Look in ConnectWise whether the ticket is there. If it isn't, *Try again* |

## What it sends to ConnectWise

It adds tickets and notes in your own ConnectWise. It never changes, closes or deletes anything there. Only these requests
can be made, with only these fields. Anything else is refused before it's sent.

| Call | What it does |
|---|---|
| `GET company/companies` | Your companies' IDs and names |
| `GET service/boards`, and a board's `statuses`, `types` and `teams` | The choices for a ticket |
| `GET service/priorities`, `GET service/sources` | The same |
| `GET service/tickets` | Looks for a ticket by its reference, before sending it again |
| `POST service/tickets` | Adds a ticket |
| `POST service/tickets/{id}/notes` | Adds an internal note to a ticket Office Sentry made |

**The keys** are encrypted so that only the background worker can open them, and tied to the address. A new address needs them again.
They're never shown again, and never in the activity log or the support package. *Remove the connection* deletes them here. Delete
the API member's key in ConnectWise as well.

Office Sentry also keeps your list of companies, each client's match, and a record of each ticket for 400 days. A lockdown stops
all of it.

## What we couldn't confirm

ConnectWise's documentation doesn't say, and we had no account to look:

- Whether internal analysis is hidden from clients in every portal and every setup. A board they can't see is safest.
- Which status a ticket gets when you leave it to ConnectWise.
- Whether the *Add* level is enough for the note on a ticket.
- Whether tickets can be searched by external reference on every version. If not, a lost answer leaves the ticket
  for you to look at, and never makes two.
- How many requests ConnectWise allows. A refusal for that reason is tried again later.
- That the link beside a ticket opens it on servers you run yourself.
