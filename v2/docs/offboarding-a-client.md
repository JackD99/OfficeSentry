# Pausing, archiving and offboarding a client

Everything here is on the client's **Manage** page (open the client, then **Settings → Manage**), for people who can
manage clients.

| You want to | Use | What happens to their data |
|---|---|---|
| Stop collecting for a while | **Pause collection** | Kept |
| Hide a client who may come back | **Archive** | Kept |
| Shut a client off at once, if it may be compromised | **Cut off now** ([what it does](if-someone-gets-in.md#a-client-or-your-app-in-it-may-be-compromised)) | Kept |
| Remove a client for good | **Offboard…** | Deleted, and can't be undone |

## Pausing and archiving

**Pause collection** suits a contract on hold. Nothing is collected, and no reports or alert emails go out. The client
still shows in lists, marked *Paused*, and their own people can still sign in to see their reports.

**Resume** picks up at the next nightly collection. An emailed report that came due in the meantime isn't sent late; the
next one goes as usual. You can still approve and send a month from **Reviews**.
An email that goes only when there's something new keeps what was on its list, so afterwards it tells you what was added meanwhile.

**Archive** also pauses the client, and hides them from your lists, reports and digests and from their own people. Find
them again under *Settings → Client settings → Archived*. **Restore** brings them back still paused, so press **Resume**
when you're ready. Everyone's access is kept.

## Offboarding a client

Press **Offboard…** and work down the page:

1. **Download a final copy** of the monthly review and the insurance evidence. Detail reports download from their own
   pages, and past reports from the client's **Report history**. None of these can be made again afterwards.
2. **Remove Office Sentry from the client's Microsoft 365.** Office Sentry can't do this for you, because it only reads.
   A Global Administrator of the client's tenant removes the Global Reader assignment, then deletes the Office Sentry app
   under *Enterprise applications*. The page has the steps as text to send them. If they also approved client sign-in or
   the audit log add-on, those apps are deleted the same way.
   So is the [Defender app](defender-app.md).
   If they gave it a role in [Azure](azure.md), deleting the app ends that too. They can remove what's left of it under
   *Access control (IAM)*.
3. **Check what will be deleted**: everything collected, findings and accepted risks, emailed reports, contacts, report
   history, and which of your team lose access to this client.
4. **Delete permanently.** Tick any of the client's own accounts that should go too, type the client's name and press
   *Delete … permanently*.

If the client has a record in [Hudu or IT Glue](hudu-and-it-glue.md), the page also asks what happens to it: it's marked as no
longer updated, or emptied if you tick that. Office Sentry never deletes it there.

If the client is still in your own tools, the page has one more step, **Stop it in your own tools**. It covers tickets that may
still be open in Autotask, ConnectWise or HaloPSA, the record in Hudu or IT Glue, and the seats you agreed. Office Sentry
won't close those tickets or change your bills, so do that yourself.

The client's lines on your [distributors' bills](distributor-bills.md) are deleted too, once their name was matched. <!-- since 2.18.0 -->

It's all or nothing: if anything of the client's would be left behind, nothing is deleted.

### What's left afterwards

If the client has asked for their data to be erased, these are the places to know about:

- **Backups.** Copies made before the delete still hold the client until they're replaced by newer ones (the last 7
  are kept unless you changed that). So do any copies you took off the server. Delete those yourself if it can't wait
  ([Deleted clients stay in backups](backups.md#deleted-clients-stay-in-backups)).
- **The activity log.** It still says who did what and when, including who deleted the client. Details that name the
  client's people are removed, and their deleted accounts show as *deleted client account #N*. The offboarding entry
  lists those accounts' usernames, as the record of what was erased.
- **The activity log's copy**, if you turned that on. It keeps the names for up to a year ([A copy of the activity log](../DEPLOY.md#a-copy-of-the-activity-log)).
- **The database.** Deleted data is overwritten, not just hidden.
- **Hudu or IT Glue**, if the client had a record there. It stays, and so do its earlier versions if you had it emptied. Delete
  it there.

### From the command line

Whoever runs the server can delete a client without the portal. Make a backup first. In the folder with
`docker-compose.yml`:

```bash
docker compose exec worker python -m officesentry backup
docker compose exec web python -m officesentry delete-tenant <number>   # asks you to type the client's name
```

Add `--delete-client-users` to delete the client accounts that can't see any other client too. The number is the one in the client's address,
`/tenants/<number>`. Without Docker, run the same `python -m officesentry ...` commands in the virtual environment.
