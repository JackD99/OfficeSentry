# Read-only API

Use the API from staff reporting tools to read the collections Office Sentry already holds. It makes no changes in Microsoft 365. The public demo and client accounts cannot use it.

1. An administrator opens **Settings → API**, confirms it's them and turns access on. It starts off.
2. A staff member with **API tokens** opens **My account → API tokens**, names the integration, chooses an expiry and confirms it's them. Use the narrowest role and client grants the integration needs.
3. Copy the token once into a secret store. Send it over HTTPS in the Authorization header. Do not put it in a URL, script, log or source file.

```sh
curl --fail --silent --show-error -H "Authorization: Bearer $OFFICESENTRY_TOKEN" "$OFFICESENTRY_URL/api/v1/me"
```

Use the same header with `GET /api/v1/clients` and `GET /api/v1/clients/{client_id}/reports`. Use the report key to open `GET /api/v1/clients/{client_id}/reports/{key}`. The authenticated OpenAPI document at `/api/v1/openapi.json` lists the routes and parameters. A [static copy](openapi.json) uses a relative server address.

## What you can read

Every address starts with `/api/v1` and only answers `GET`.

| Address | What it returns |
|---|---|
| `/me` | The token's owner and the token's own details |
| `/groups` | Client groups you can see |
| `/clients` | Clients you can see, with their review figures; `group` narrows it to one group |
| `/clients/{client_id}` | One client's summary and collection health |
| `/clients/{client_id}/findings` | Its security findings, by `status` and `severity` |
| `/clients/{client_id}/reports` | The detail reports available for it |
| `/clients/{client_id}/reports/{key}` | One detail report, now or `on` an earlier day |
| `/clients/{client_id}/changes` | What changed, over 7, 30 or 90 `days`, or between `from` and `to` |
| `/clients/{client_id}/evidence` | Its evidence schemes |
| `/clients/{client_id}/evidence/{scheme}` | One scheme, control by control; `since` compares it with an earlier day |
| `/reports` | The report catalogue |
| `/across` | The reports that compare clients |
| `/across/{key}` | One of them, a row for each client |
| `/upcoming` | What falls due in the next 90 days |
| `/openapi.json` | The full description, for tools that read OpenAPI |

A detail report opens on your team's default view, if it has one; `default=off` shows every row. To get a filtered view, set it up on the report's page in the portal and copy the filter part of its address.

<!-- since 2.21.0 -->
`with=<table>:<report>/<column>` adds a column from another report to a table, as *Add a column from another report* does on the page. The owner of the token has to be able to open that report for the client.
<!-- /since -->

## Reading the answers

List responses include `data`, `total` and a relative `next` URL. Follow it on the same origin until it is null. Reports page each table separately. The default limit is 100 rows, up to 500. Use `on=YYYY-MM-DD` for a historical report. Check availability and source dates before interpreting empty results.

<!-- since 2.26.0 -->
A client's summary has two times for each of its `data_sources`. `last_read_at` says how old the data is: when it was last read with success, by night or [through the day](how-often-clients-are-read.md). `finished_at` is when its last full collection ended, also one that failed, so it doesn't move with the reads through the day.
<!-- /since -->

Report data needs the **Download files** capability, as downloading the same data from the portal does: findings, detail reports, What changed, evidence, comparisons across clients and Coming up. Without it, on every client or on that one, they return 403 with the code `no_download_access`. The client list, headline figures, collection health and report catalogue stay available. A finding's `team_note` is the team's own, so it's null unless the owner may accept risks and annotate on that client.

A figure that couldn't be worked out is `null`, never 0, with the reason in a `note` beside it: a client's open, new and fixed findings before any check could run, and licence waste before its users have been collected. A client's findings list has the same `note` when no check could run, so an empty list isn't read as a clean client.

When fewer than half of a client's checks could run, the `note` says how many did ("Only 2 of 85 checks could run"), and a severity nothing was found at is `null` in its open findings.

The evidence scheme `microsoft-baseline` has settings nobody could read. `not_read` lists the ones Office Sentry can't read for any client, with the reason and where to look, and `not_applicable` those about something this client doesn't have. Neither is in `control_counts`, so don't take those counts for the whole of Microsoft's list. A setting that couldn't be read this time is `Not collected`, with its `reason`. Who a setting would affect is only in the portal. Both lists are empty for the other schemes. <!-- since 2.21.0 -->

<!-- since 2.23.0 -->
A finding has two names for its check. `problem` says what's wrong ("Admins haven't set up MFA"), so show that in a list of findings. `title` is how things should be ("Every admin has MFA registered") and stays as it was. Match on `check`, which never changes: either name may be reworded.
<!-- /since -->

### Reports that joined another one

Five reports are now part of another one's page. A report's answer is the same as before, and `parts` lists the reports its page shows with it and where to ask for each. Ask for each by its own name, or add `parts=all` to have them in the same answer: then each of `parts` has its own figures and notes, and their tables come after the report's own, each naming its part in `part`.

| Report | Its parts |
|---|---|
| `conditional-access` | `ca-sessions`, `ca-history` |
| `risky-users` | `risk-detections` |
| `mailbox-size` | `mailbox-trend` |
| `service-health` | `message-revisions` |
| `ai-tools` | <!-- since 2.20.0 --> `agents` |

The old names still answer on their own, with the same tables and figures as before, in `/clients/{client_id}/reports/{key}`, `/across/{key}` and `report=` in `/clients/{client_id}/changes`. The lists of reports still have an entry for each, and its `part_of` names the report it's part of. For anything new, use that report with `parts=all`, because 3.0 doesn't promise the old names.

### Asking for a day, a filter or a table

A request the API can't do gets a 400 that names the problem, so a typing mistake never comes back as an ordinary answer:

| Code | When |
|---|---|
| `unknown_parameter` | The address doesn't take that parameter. The message lists the ones it does. |
| `bad_date` | A day isn't written `YYYY-MM-DD`, is in the future, or `to` came without `from`. Days are UTC days. |
| `bad_days` | `days` isn't 7, 30 or 90, or came together with `from`. |
| `bad_parts` | `parts` isn't `all`. |
| `bad_view` | A filter or sort can't be read, or names a table or column the report doesn't have. |

A report from `on` a day before Office Sentry's data starts is the first day there is: `on` in the answer says which, and `notes` says why.

Each table in a report has a `key`. Use it in `table=` to read one table, and in filters and sorts. The table's `number` works too, but moves when a table is left out. A table has the same columns for every client: a column with nothing in it is `null` in each row, and so is a blank cell.

Many reports say what they show in a sentence or two, as their pages do. That's `answer`: its `text`, and in `counts` each number in it, with the `tables` it counts in and the `query` that keeps them to those rows. Add that query to the report's own address; when it's empty, the number is every row. The words change with the client's data, so read them to people rather than matching on them. `answer` is null for any other report, and when the data can't support a sentence.

Fields named `_4_weeks` now cover the last 30 days, as What changed and the portal's pages do. The names stay the same through 2.x.

<!-- since 2.21.0 -->
`/clients/{client_id}/changes` says what changed in words in `summary`, as What changed does. It's `null` when there are no key changes. The words change with the client's data, so read them to people rather than matching on them. Each new finding has `on_something_new`: `true` when it's about an account, device, group, site or domain that wasn't there at the start of the period. Each fixed one has `how`: `put_right`, `removed` (with what it was about), `not_applicable`, or `null` when it isn't known.

A detail report's comparison has the column `to_review_change_30_days` after `flagged`: how many more (or, below zero, fewer) each client has to review than 30 days ago. It's `null` for a client that can't be compared, and the column isn't there when no client has had anything to review.
<!-- /since -->

<!-- since 2.23.0 -->
Each figure in a report's answer has a `key`, as a column in a comparison does. Match on that: `label` is the words on the page, which can change. In 2.23 some figures that shared a name got clearer ones, such as `Lists without an owner`, but each `key` stays what it was in 2.22, here `without_an_owner`. Two numbers did change their meaning. Forwarding outside and Forwarding inside in `mailboxes` now count mailboxes, not forwards.
<!-- /since -->

In a comparison, a column's `kind` is `number`, `percent`, `money`, `severity`, `status` or `text`. A column of numbers can still say "Not known" for one client.

### Names that changed in 2.12

Some answers used two names for one thing, or one name for two. If you built something on 2.7 to 2.11, check it against this list before you update.

**Fields**

| Was | Is now |
|---|---|
| `clients`, in `/me`, `/groups` and `/upcoming` | `clients_total` |
| `figures` of one client, a list | `figure_details`. Its `figures` is now by name, as in `/clients`. |
| `grade` of one client, an object | `grade_details`. Its `grade` is now the letter, as in `/clients`. |
| `"better": "none"`, for one client | `"better": null` |
| `note` of a finding | `team_note` |
| `verdict` of an evidence scheme | `overall` |
| `controls` of an evidence scheme | `control_counts` |
| `since` in a scheme's answer | `comparison` |

A theme's own `verdict` and `controls` haven't changed, and the parameter is still `since`.

**Figures**, in `/across/review` and in `/clients/{client_id}/changes`

| Was | Is now |
|---|---|
| `open` | `open_findings` |
| `new` | `new_findings_4_weeks` |
| `resolved` | `fixed_findings_4_weeks` |
| `stale` | `inactive_90_days` |
| `waste` | `licence_waste_per_month` |
| `secure_score.pct` | `secure_score_percent` |
| `mfa.registered_pct` | `mfa_registered_percent` |
| `admins.privileged_principals` | `privileged_accounts` |
| `admins.global_admins` | `global_admins` |
| `users.licensed` | `licensed_users` |
| `licences.unassigned_paid` | `unassigned_paid_licences` |
| `apps.third_party` | `third_party_apps` |
| `mailboxes.forwarding` | `mailboxes_forwarding` |
| `ca.policies_enabled` | `conditional_access_policies_on` |
| `devices.noncompliant` | `noncompliant_devices` |
| `groups.ownerless` | `groups_without_owner` |

**Other comparisons**, in `/across/{key}`

| Was | Is now |
|---|---|
| `_flagged` | `flagged` |
| `c:Fully protected`, and so on | `fully_protected`, and so on |
| A column's `kind`: `num`, `pct`, `sev` | `number`, `percent`, `severity` |
| `kind` was `text` for every headline figure | What the figure holds |

**`counts` in `/upcoming`**

| Was | Is now |
|---|---|
| `Now` | `now` |
| `This week` | `days_0_to_7` |
| `8 to 30 days` | `days_8_to_30` |
| `31 to 60 days` | `days_31_to_60` |
| `61 to 90 days` | `days_61_to_90` |
| `No date` | `no_date` |
| `Next 30 days` | Gone: add `days_0_to_7` and `days_8_to_30` |

People who are leaving a client are in the portal only. `/upcoming` never lists or counts them, and neither does an AI assistant. <!-- since 2.21.0 -->

<!-- since 2.22.0 -->
The rows' `When` has the page's own words: Act now, This week, This month, Later or No date. The counts still go by the
day: `now` is what the page says to act on now, the rest go by the days left, and what has no date is in `no_date`.
<!-- /since -->

**Every answer**

| Was | Is now |
|---|---|
| A flag column only when a row had a flag | Always there, and `null` in a row without one |
| `""` in a blank cell | `null` |
| `4.0` for a whole number | `4` |

### Long lists, and code written from the OpenAPI document

`/clients/{client_id}/changes` gives up to `limit` changes for each report. When a report has more, it has a `next` link to the rest, and `report=` with a report's key keeps to that one. Key changes and findings are always complete. `/clients/{client_id}/evidence` now follows `limit` and `cursor` like the other lists.

The OpenAPI document describes every field of every answer, with its type and whether it can be `null`, so a tool that writes code from it gets something to work with.

The OpenAPI document calls the client's id in an address `client_id`. It was `tenant_id`; the addresses themselves are the same.

Requests use the owner's current permissions and client grants. A missing or invalid token returns 401. Missing permissions return 403. A hidden client, the disabled API and the public demo return 404. For 429 or 503 wait for the number of seconds in Retry-After. Quote the request ID when reporting an error.

Revoke individual tokens in My account or Settings. Turning off the API pauses access. Turning it back on restores unexpired tokens that have not been revoked.

An administrator also revokes all of someone's tokens when they reset that person's password or two-step sign-in, sign them out everywhere, or disable the account. The tokens stay revoked if the account is enabled again, so the person makes new ones. Someone changing their own password keeps their tokens; **Revoke all my tokens** on the token page ends them.

Disable the account in Office Sentry when someone leaves, even if they sign in with Microsoft. Blocking them in Microsoft Entra stops them signing in, but Office Sentry doesn't hear about it and their tokens work until they expire.

The same tokens let an AI assistant read reports through the MCP server at `/mcp`, once an administrator turns that on separately and chooses which clients assistants may read. See [Connect an AI assistant](mcp.md).

A connection made under **AI assistants** (in Settings or your account) has a token of its own, which starts `os_mcp_` or `os_team_` and only works at `/mcp`. The API answers it with the same 401 as a token that doesn't exist. An API token keeps working in both places.

A report's answer carries its `footnote`, and each table its `intro`: the sentences the page shows under the report and above each table, such as how far behind Microsoft's figures run. When the server is already answering two API requests, one more waits up to three seconds for a place before it gets a 503.

That choice doesn't apply to the API. A tool you build on it, or one you give a token to, can pass what it reads to an AI as well. If a client objects to that, make the token from an account that doesn't have the client.
