# Read-only API

Use the API from staff reporting tools to read the collections Office Sentry already holds. It makes no changes in Microsoft 365. The public demo and client accounts cannot use it.

1. An administrator opens **Settings → API**, confirms their identity and turns access on. It starts off.
2. A staff member with **API tokens** opens **Account → API tokens**, names the integration, chooses an expiry and confirms their identity. Use the narrowest role and client grants the integration needs.
3. Copy the token once into a secret store. Send it over HTTPS in the Authorization header. Do not put it in a URL, script, log or source file.

```sh
curl --fail --silent --show-error -H "Authorization: Bearer $OFFICESENTRY_TOKEN" "$OFFICESENTRY_URL/api/v1/me"
```

Use the same header with `GET /api/v1/clients` and `GET /api/v1/clients/{tenant_id}/reports`. Use the report key to open `GET /api/v1/clients/{tenant_id}/reports/{key}`. The authenticated OpenAPI document at `/api/v1/openapi.json` lists the routes and parameters. A [static copy](openapi.json) uses a relative server address.

List responses include `data`, `total` and a relative `next` URL. Follow it on the same origin until it is null. Reports page each table separately. The default limit is 100 rows, up to 500. Use `on=YYYY-MM-DD` for a historical report. Check availability and source dates before interpreting empty results.

<!-- since 2.8.0 -->
Report data needs the **Download files** capability, as downloading the same data from the portal does: findings, detail reports, What changed, evidence, comparisons across clients and Coming up. Without it, on every client or on that one, they return 403 with the code `no_download_access`. The client list, headline figures, collection health and report catalogue stay available. A finding's `note` is the team's own, so it's null unless the owner may accept risks and annotate on that client.
<!-- /since -->

Requests use the owner's current permissions and client grants. A missing or invalid token returns 401. Missing permissions return 403. A hidden client, the disabled API and the public demo return 404. For 429 or 503 wait for the number of seconds in Retry-After. Quote the request ID when reporting an error.

Revoke individual tokens in Account or Settings. Turning off the API pauses access. Turning it back on restores unexpired tokens that have not been revoked.

<!-- since 2.8.0 -->
An administrator also revokes all of someone's tokens when they reset that person's password or two-step sign-in, sign them out everywhere, or disable the account. The tokens stay revoked if the account is enabled again, so the person makes new ones. Someone changing their own password keeps their tokens; **Revoke all my tokens** on the token page ends them.

Disable the account in Office Sentry when someone leaves, even if they sign in with Microsoft. Blocking them in Microsoft Entra stops them signing in, but Office Sentry doesn't hear about it and their tokens work until they expire.
<!-- /since -->
