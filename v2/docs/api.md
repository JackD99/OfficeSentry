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

Requests use the owner's current permissions and client grants. A missing or invalid token returns 401. Missing permissions return 403. A hidden client, the disabled API and the public demo return 404. For 429 or 503 wait for the number of seconds in Retry-After. Quote the request ID when reporting an error.

Revoke individual tokens in Account or Settings. Turning off the API pauses access. Turning it back on restores unexpired tokens that have not been revoked.

<!-- since 2.8.0 -->
The same tokens let an AI assistant read reports through the MCP server at `/mcp`, once an administrator turns that on separately. See [Connect an AI assistant](mcp.md).
<!-- /since -->
