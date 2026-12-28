# HaloPSA

Get **a ticket in your HaloPSA for the Office Sentry alerts you choose**, for the right client. It works as
[Autotask tickets](autotask.md) do.

> **New, and not yet tried on a real account.** It's built from Halo's own API documentation, as it was in December 2026, and
> tested against a stand-in made from it. Start with a test ticket, and please
> [tell us](https://github.com/JackD99/OfficeSentry/issues) how it goes. [What we couldn't confirm](#what-we-couldnt-confirm)
> is listed below.

It's off until you connect it, and every Administrator is told when somebody does.

## Setting it up

1. **Make a role for it** in HaloPSA that can see your clients and add tickets, and no more. The application signs in as
   this role, so what the role can't do, a stolen key can't do either.
2. **Add an API application** in *Configuration › Integrations › Halo API › View Applications › New*:
   - Authentication method: **Client ID and Secret (Services)**. Copy both. The secret is shown once.
   - Agent to log in as: *Application identity*, with that role.
   - Permissions: `read:tickets`, `edit:tickets` and `read:customers`. Leave `all` off.
3. **Connect it.** In Office Sentry, open *Settings › HaloPSA* and enter the address you open HaloPSA at, the client ID and the
   client secret. Enter a tenant only if HaloPSA shows one beside its API details. Save, and Office Sentry reads your clients and the
   choices for a ticket.
4. **Choose the ticket defaults**: a ticket type, and a status and team if you want them. Pick your own company among
   the clients too, for problems with Office Sentry itself.
5. **Match clients**, as described [below](#matching-clients).
6. **Create a test ticket.** Look at it in HaloPSA, and check what a client would see in the self-service portal.
7. **Tick *Create tickets* and save.**

**Is your HaloPSA on your own network?** Then its address is refused until you name it on the server, in
`OFFICESENTRY_PRIVATE_SERVICES` ([DEPLOY.md](../DEPLOY.md)). It still needs a valid certificate.

## Matching clients

A ticket for the wrong client shows one client's problems to another, so Office Sentry never decides a match by itself.

- A HaloPSA client with the same name is offered beside an empty box. It counts once you tick it and save.
- If the names differ, or it's already matched to another client, you're asked again before it's saved.
- Before each ticket, the client is looked up again in HaloPSA. If it was deleted, made inactive or renamed since you matched it, the
  ticket waits. The page shows *Waiting for you*, and the ticket goes once you've confirmed the match or picked another.
- If you correct a match, the tickets already made for the wrong client are listed with links. Office Sentry doesn't touch them.
  Nothing more about what was found goes there: a private note that wasn't added yet is dropped, and a later one only says that the
  problem has cleared.
- A client that you rename later is pointed out with *Not the same name*, once. Tick it if the HaloPSA client is still right.

## What a ticket says

HaloPSA's documentation has no way to hide a ticket's own text from the client. So the ticket only has a title that counts ("Contoso: 3 new
findings"), one neutral sentence and a link. What was found goes in a **private note** on it, hidden from the client. No
acknowledgement or email is sent.

Choose *Only the title and the link* if you'd rather that nothing about the findings leaves Office Sentry.

Everything else is as with Autotask: [one ticket for each alert](autotask.md#what-happens), a priority that follows the
severity, one ticket for a problem however long it lasts, and new tries after 5 minutes, 30 minutes, 2 hours and 8 hours.
Each ticket carries a reference of its own (its third-party ID), which is looked for before the ticket is sent again, so a lost answer
doesn't make two. When that can't be checked, it isn't sent again, and the page says so. If only the note fails, only the note is
tried again.

<!-- since 2.31.0 -->
One client can have its own ticket fields, priorities, due time and ticket text. Open the client, then **Settings → Defaults and overrides** ([Defaults and overrides](client-overrides.md)).
<!-- /since -->

## When it doesn't work

| What you see | What to do |
|---|---|
| *HaloPSA refused the API application* | Check the client ID and secret, that the application is active, and its three permissions |
| *HaloPSA didn't let the API application read or add … (HTTP 403)* | Check its permissions, and what its role can see |
| *HaloPSA wasn't found at that address (HTTP 404)* | Enter the address you open HaloPSA at, without anything after it |
| *HTTP 400*, and a field that's required | The ticket type needs it: choose another type or a status, then *Try again* |
| *Waiting for you* | The client was renamed, deleted or made inactive in HaloPSA. Confirm the match or choose another |
| *Without its details* | The ticket is there, and its private note isn't. It's tried again, or press *Try again* |

## What it sends to HaloPSA

It adds tickets and notes in your own HaloPSA. **HaloPSA has no permission for adding tickets without being able to change
them**, so `edit:tickets` allows more than Office Sentry does. Office Sentry has a fixed list of the requests it may make and the
fields in them, and anything else is refused before it's sent. That list has no field that names an existing ticket or note to
change, and none that changes a status.

| Call | What it does |
|---|---|
| `POST /auth/token` | Signs in, asking for those three permissions only |
| `GET /api/Client`, `GET /api/Client/{id}` | Your clients' IDs and names |
| `GET /api/TicketType`, `Priority`, `Status`, `Team` | The choices for a ticket |
| `GET /api/Tickets` | Looks for a ticket by its reference, before sending it again |
| `GET /api/Actions` | Looks for the private note on a ticket Office Sentry made, before sending it again |
| `POST /api/Tickets` | Adds a ticket |
| `POST /api/Actions` | Adds a private note to a ticket Office Sentry made |

**The client ID and secret** are encrypted so that only the background worker can open them, and tied to the address. A new address needs
them again. They're never shown again, and never in the activity log or the support package. The access token is never
stored. *Remove the connection* deletes them here. Delete the application in HaloPSA as well.

Office Sentry also keeps your list of clients, each client's match, and a record of each ticket for 400 days. A lockdown stops
all of it.

## What we couldn't confirm

Halo's documentation doesn't say, and we had no account to look:

- Whether those three permissions are enough to read ticket types, priorities, statuses and teams.
- Whether tickets can be searched by their third-party ID, and whether the answer includes it. If not, a lost answer leaves the
  ticket for you to look at, and never makes two.
- Whether clients can see a ticket's text in every setup. That's why what was found isn't in it.
- That the link beside a ticket opens it on every installation.
- HaloPSA on your own server with a separate address for signing in isn't supported.
