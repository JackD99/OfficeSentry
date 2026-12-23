# Pausing, archiving and offboarding a client

## Pausing and archiving

On the **Manage** page, people who can manage clients can:

- **Pause collection**, for example while a client's contract is on hold.
  Nothing is collected (scheduled or manual), no emailed reports or alert
  emails go out, and the client drops out of the team digest. Its data, reports
  and findings stay, and the client still shows (marked *Paused*) in lists and
  to its client users. Month-end names it under the queue instead, since
  nothing goes out for it. **Resume** picks up at the next nightly collection.
- An emailed report that came due while the client was paused isn't sent the moment you resume it; the next one goes as usual, and a month-end month can still be approved and sent from **Month-end**.
- **Archive** a client you've stopped working with but who may come back. An
  archived client is also paused, and is hidden from the Clients page, All
  clients, What changed, the Reports page, digests and its client users.
  It's under *Settings → Client settings → Archived*, where
  **Restore** brings it back (still paused, so resume it when ready). Grants
  for your team and client users are kept.

## Offboarding a client

On the client's **Manage** page, choose **Offboard…** (needs *Manage clients*). The page
walks through it:

1. **Download a final copy**: the monthly review and insurance evidence pack
   as PDF and XLSX. Detail reports download from their own pages.
2. **Remove Office Sentry from the client's Microsoft 365.** Office Sentry
   can't do this itself; it only reads the tenant. A Global Administrator of
   the client's tenant removes the Global Reader assignment and deletes the
   Office Sentry enterprise app (*Enterprise applications → (the app) →
   Properties → Delete*). The page has the steps, with the app's name in their
   tenant, as text to send the client; they're also in
   [What Office Sentry reads](what-office-sentry-reads.md#how-to-remove-access).
   The steps also name the client sign-in app and the audit log add-on, deleted the same way, when the client may have approved them.
3. **Check what will be deleted**: collection runs and stored data, findings
   (including accepted risks), emailed reports, alert emails, client contacts,
   email history, the files in the client's **Report history** (the reports
   as they were sent or published, linked so you can download them first),
   and which Office Sentry users lose access, with their roles.
4. **Delete permanently**: tick any client accounts that had access to this
   client only, if they should go too (they'd see nothing afterwards), type the
   client's name and press *Delete … permanently*.

Everything is removed in one transaction, and Office Sentry checks that
nothing tenant-scoped is left before it commits; if anything would be, nothing
is deleted. Other users keep their accounts and just lose this client. The
activity log keeps an entry saying who deleted the client, when, and what was
removed.

Erasure, for a client's data-protection request:

- **Activity log**: entries about the client keep who did what and when, but
  details that name the client's people (accepted findings, which hold a
  user's sign-in name; contacts' email addresses; alert errors) are replaced
  with *(removed when the client was deleted)*. Client accounts deleted with
  the client are renamed *deleted client account #N* in the log and their
  addresses are cleared; the offboarding entry lists their usernames as the
  record of what was erased.
- **Database file**: the delete overwrites the removed rows
  (`secure_delete`), then compacts the file and empties the write-ahead log,
  so nothing can be read back from free space.
- **Backups**: copies made by the `backup` command before the
  delete still contain the client until they rotate out (the last 7 are
  kept), and so do any copies you took off the server. Delete those yourself
  if the client needs erasure sooner.

Whoever runs the server can do the same without the portal. With Docker, from
the `v2` folder on the server (back up first):

```bash
docker compose exec web python -m officesentry backup
docker compose exec web python -m officesentry delete-tenant <number>   # asks you to type the client's name
docker compose exec web python -m officesentry delete-tenant <number> --delete-client-users
```

Without Docker, run the same `python -m officesentry ...` commands in the
virtual environment. The number is the one in the client's address
(`/tenants/<number>`).
