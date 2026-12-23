# Read-only API

Use the API from staff reporting tools to read the collections Office Sentry already holds. It makes no changes in Microsoft 365. The public demo and client accounts cannot use it.

1. An administrator opens **Settings → API**, confirms their identity and turns access on. It starts off.
2. A staff member with **API tokens** opens **My account → API tokens**, names the integration, chooses an expiry and confirms their identity. Use the narrowest role and client grants the integration needs.
3. Copy the token once into a secret store. Send it over HTTPS in the Authorization header. Do not put it in a URL, script, log or source file.

```sh
curl --fail --silent --show-error -H "Authorization: Bearer $OFFICESENTRY_TOKEN" "$OFFICESENTRY_URL/api/v1/me"
```

Use the same header with `GET /api/v1/clients` and `GET /api/v1/clients/{tenant_id}/reports`. Use the report key to open `GET /api/v1/clients/{tenant_id}/reports/{key}`. The authenticated OpenAPI document at `/api/v1/openapi.json` lists the routes and parameters. A [static copy](openapi.json) uses a relative server address.

## What you can read

Every address starts with `/api/v1` and only answers `GET`.

| Address | What it returns |
|---|---|
| `/me` | The token's owner and the token's own details |
| `/groups` | Client groups you can see |
| `/clients` | Clients you can see, with their review figures; `group` narrows it to one group |
| `/clients/{tenant_id}` | One client's summary and collection health |
| `/clients/{tenant_id}/findings` | Its security findings, by `status` and `severity` |
| `/clients/{tenant_id}/reports` | The detail reports available for it |
| `/clients/{tenant_id}/reports/{key}` | One detail report, now or `on` an earlier day |
| `/clients/{tenant_id}/changes` | What changed, over 7, 30 or 90 `days`, or between `from` and `to` |
| `/clients/{tenant_id}/evidence` | Its evidence schemes |
| `/clients/{tenant_id}/evidence/{scheme}` | One scheme, control by control; `since` compares it with an earlier day |
| `/reports` | The report catalogue |
| `/across` | The reports that compare clients |
| `/across/{key}` | One of them, a row for each client |
| `/upcoming` | What falls due in the next 90 days |
| `/openapi.json` | The full description, for tools that read OpenAPI |

A detail report opens on your team's default view, if it has one; `default=off` shows every row. To get a filtered view, set it up on the report's page in the portal and copy the filter part of its address.

## Reading the answers

List responses include `data`, `total` and a relative `next` URL. Follow it on the same origin until it is null. Reports page each table separately. The default limit is 100 rows, up to 500. Use `on=YYYY-MM-DD` for a historical report. Check availability and source dates before interpreting empty results.

Report data needs the **Download files** capability, as downloading the same data from the portal does: findings, detail reports, What changed, evidence, comparisons across clients and Coming up. Without it, on every client or on that one, they return 403 with the code `no_download_access`. The client list, headline figures, collection health and report catalogue stay available. A finding's `note` is the team's own, so it's null unless the owner may accept risks and annotate on that client.

A figure that couldn't be worked out is `null`, never 0, with the reason in a `note` beside it: a client's open, new and fixed findings before any check could run, and licence waste before its users have been collected. A client's findings list has the same `note` when no check could run, so an empty list isn't read as a clean client.

<!-- since 2.9.0 -->
When fewer than half of a client's checks could run, the `note` says how many did ("Only 2 of 77 checks could run"), and a severity nothing was found at is `null` in its open findings.
<!-- /since -->

Requests use the owner's current permissions and client grants. A missing or invalid token returns 401. Missing permissions return 403. A hidden client, the disabled API and the public demo return 404. For 429 or 503 wait for the number of seconds in Retry-After. Quote the request ID when reporting an error.

Revoke individual tokens in My account or Settings. Turning off the API pauses access. Turning it back on restores unexpired tokens that have not been revoked.

An administrator also revokes all of someone's tokens when they reset that person's password or two-step sign-in, sign them out everywhere, or disable the account. The tokens stay revoked if the account is enabled again, so the person makes new ones. Someone changing their own password keeps their tokens; **Revoke all my tokens** on the token page ends them.

Disable the account in Office Sentry when someone leaves, even if they sign in with Microsoft. Blocking them in Microsoft Entra stops them signing in, but Office Sentry doesn't hear about it and their tokens work until they expire.

The same tokens let an AI assistant read reports through the MCP server at `/mcp`, once an administrator turns that on separately and chooses which clients assistants may read. See [Connect an AI assistant](mcp.md).

<!-- since 2.9.0 -->
From 2.9 a connection made under **AI assistants** (in Settings or your account) has a token of its own, which starts `os_mcp_` or `os_team_` and only works at `/mcp`. The API answers it with the same 401 as a token that doesn't exist. An API token keeps working in both places.

A report's answer carries its `footnote`, and each table its `intro`: the sentences the page shows under the report and above each table, such as how far behind Microsoft's figures run. When the server is already answering two API requests, one more waits up to three seconds for a place before it gets a 503.
<!-- /since -->

That choice doesn't apply to the API. A tool you build on it, or one you give a token to, can pass what it reads to an AI as well. If a client objects to that, make the token from an account that doesn't have the client.
