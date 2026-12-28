# Autotask PSA

Get **a ticket in your Datto Autotask PSA for the Office Sentry alerts you choose**, in the client's own company. New
findings, risky changes and failing collections then land in the queue your technicians already work from.

It's off until you connect it. It works with or without the Teams, Slack or webhook alert: each alert goes to every place
that's set up.

## Setting it up

1. **Add an API user in Autotask.** In *Admin › Account Settings & Users › Resources/Users*, choose *New API User* (not a
   normal resource: an API user doesn't take a licence).
   - Security level: **API User (system)**.
   - *API Tracking Identifier*: *Integration vendor: Custom (Internal Integration)*. Copy the identifier it shows.
   - Set a secret, and copy that too.
2. **Connect it.** In Office Sentry, open *Settings › Autotask PSA*, enter the API user's user name, its secret and the
   tracking identifier, and save. Office Sentry then reads your active companies and the choices for a ticket.
3. **Choose the ticket defaults.** Your default status is picked for you, and a priority for each severity where yours are
   called Critical, High, Medium and Low. A queue, a ticket type (*Alert* suits) and a source (*Monitoring Alert*, if you
   have one) are optional. Without them the ticket category decides. If your category needs a due date, give one in hours.
4. **Match clients to companies.** Under *Clients and their companies*, a company whose name fits (leaving out "Ltd", "Inc" and
   punctuation) is offered beside an empty box. Tick the ones that are right, pick the rest, and press *Save matches*. You're
   asked again when the names differ, or when the company already belongs to another client.
5. **Test it.** *Create a test ticket* makes one in your own company, so you see straight away whether Autotask accepts
   your choices.
6. **Tick *Create tickets* and save.**

**Added a company or a queue in Autotask later?** Press *Check connection* to read them again.

## What happens

- **One ticket per alert.** All of a client's new findings from one collection go in one ticket, and so do the risky changes.
  The title only says whose it is and how many ("Contoso: 3 new findings"). Each finding or change is listed in the
  description, with a link back to the client in Office Sentry. Choose *Only the title and the link* to leave the list out.
- **In the client's company.** A client you haven't matched files its tickets in your own company, or gets none, as you
  choose. Problems with Office Sentry itself, such as a failed backup, go to your own company.
- **Held when the company isn't the one you matched.** Before each ticket the company is looked up again. If it was made inactive or
  renamed, the ticket waits, marked *Waiting for you*, until you confirm the match or choose another. It never goes elsewhere
  instead. If you correct a match, the tickets already made in the old company are listed with links, and left as they are.
- **The priority follows the severity.** A ticket takes the worst of its findings or changes. A failing collection is medium.
  Problems with Office Sentry are high, and an expired certificate is critical.
- **One ticket per problem, not one a day.** When a problem clears, Office Sentry adds a note saying so and leaves closing
  the ticket to you. For a failing collection, that needs *A failing collection works again* ticked under *Settings ›
  Alerts*. If the problem comes back later, it's a new ticket.
- **Tried again if Autotask doesn't answer**: after 5 minutes, 30 minutes, 2 hours and 8 hours. A ticket Autotask refused,
  because your category needs another field say, isn't. The error shows on the settings page, with *Try again* for once
  you've fixed it.
- **A lost answer doesn't make two tickets.** Each ticket carries a reference of its own (its external ID), which is looked for
  before the ticket is sent again. When that can't be checked, it isn't sent again, and the page says so.
- **Another user name is asked about.** If you change the API user's name, Autotask doesn't say whether it's still the same
  Autotask. No tickets are created until you answer, because in another one the same numbers are other companies. If the new user
  is in another Autotask zone, the matches are forgotten without asking.

**Which alerts make a ticket.** *Settings › Alerts* decides which alerts exist at all. The Autotask page picks which of them
make a ticket, and the least severe new finding that does. Alerts from the [audit log](audit-log-addon.md) can too: tick *Files and
mailbox alerts from the audit log*.

<!-- since 2.31.0 -->
One client can have its own queue, ticket fields, priorities, due time and ticket text. Open the client, then **Settings → Defaults and overrides** ([Defaults and overrides](client-overrides.md)).
<!-- /since -->

## When it doesn't work

| What you see | What to do |
|---|---|
| *Autotask doesn't know that user name* | Enter the API user's user name exactly as Autotask shows it (it looks like an email address) |
| *Autotask refused the API user (HTTP 401)* | Check the secret and the tracking identifier, and that the user is active and an API user |
| *Autotask didn't let the API user do this (HTTP 403)* | Give the API user the API User (system) security level |
| *Missing Required Field: dueDateTime* (or another field) | Your ticket category needs it: set *Due in*, or the queue, then *Try again* |
| *Autotask's limit on requests was reached (HTTP 429)* | Another integration is using your database's hourly limit; the ticket is tried again later |
| *Not the same name* | The client's Autotask company is called something else, and nobody has said that it's right. Tick it and save, or choose another |
| *Couldn't look for a ticket an earlier try made* | Look in Autotask whether the ticket is there. If it isn't, *Try again* |
| *Waiting for you* | The client's company was renamed or made inactive in Autotask. Confirm the match or choose another |
| No ticket for a client | Check *Which alerts make a ticket* and the severity, that the alert is on under *Settings › Alerts*, and whether clients without a company get tickets |

## What it sends to Autotask

**It only ever creates tickets and notes, in your own Autotask.** Nothing is changed, closed or deleted there, and nothing
about Autotask reaches a client's Microsoft 365.

Every request goes to Autotask's own servers (`webservices*.autotask.net`), with the API user's name, secret and tracking
identifier in the request headers:

| Call | What it does |
|---|---|
| `GET /atservicesrest/v1.0/zoneInformation?user=…` | Finds which Autotask zone your database is in. Needs no sign-in |
| `GET /v1.0/Tickets/entityInformation/fields` | The choices for a ticket's status, priority, queue, type and source |
| `GET /v1.0/TicketNotes/entityInformation/fields` | The choices for a note's type and who sees it |
| `GET /v1.0/Companies/query` | Your active companies: their IDs, names and types, nothing else. Before a ticket, only the one it's for |
| `GET /v1.0/Tickets/query` | Looks for a ticket by its reference, before sending it again |
| `POST /v1.0/Tickets` | Creates a ticket for an alert, or the test ticket |
| `GET /v1.0/Tickets/{id}` | Reads the new ticket's number (T20261024.0001) to show beside it |
| `POST /v1.0/TicketNotes` | Adds a note to a ticket when its problem clears |

Autotask allows 10,000 requests an hour for your whole database. Office Sentry makes a handful per alert.

## What's kept, and who sees it

- **The API user's secret and tracking identifier** are encrypted with Office Sentry's keys (`rotate-keys` re-encrypts them),
  never shown again after saving, and never in the support package.
- **Your company list** (IDs and names) and each client's match.
- **A record of each ticket**, for 400 days: when, which client, its title, the ticket as sent (so it can be sent again), and
  its number or the error. Deleting a client deletes its match and its records. The tickets themselves stay in Autotask.
- **In the activity log:** every ticket created or failed (*alert sent* or *alert failed*, "via autotask"), the settings
  changes and each change to a client's company.

The settings page needs the *Manage settings* capability, which only takes effect for someone who sees every client.
