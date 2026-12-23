<!-- since 2.8.0 -->
# Connect an AI assistant

Office Sentry has a read-only MCP server, so your staff can ask an AI assistant such as Claude or Microsoft Copilot about the clients they look after: "Which clients have admins without MFA?", "What changed at Contoso this month?", "What renews in the next 30 days?". The assistant reads the same collected reports as the pages. It can't change anything in Office Sentry or in Microsoft 365.

[MCP](https://modelcontextprotocol.io) is the open standard assistants use to reach other tools. The server is at `/mcp` on your portal's address, for example `https://reports.example.com/mcp`.

## Before you turn it on

- **What the assistant reads leaves your server.** Names, email addresses, sign-ins and findings go to the company that provides the assistant. Check its terms on storing and training on data, and your agreements with your clients, first.
- **It's off until an administrator turns it on.** AI assistants have their own switch in **Settings → API**, below the [read-only API](api.md)'s, and need both on. Updating never turns it on, even if you already use the API. Turning the API off turns assistants off too, and they stay off until someone turns them on again.
- **You choose which clients assistants may read.** Some clients may object to AI reading their data. Turning assistants on asks you to tick the ones they may read, and nothing is ticked for you. See [Leave a client out](#leave-a-client-out).
- **An assistant sees what the token's owner sees.** It has their role and their clients, checked on every request. Make the token from an account with the narrowest role and fewest clients that do the job. Reports, findings, comparisons and search also need **Download files**, everywhere or on that client. Without it an assistant only gets the list of clients, their headline figures and the list of reports.
- **Client accounts and the public demo can't use it.**

## Connect it

1. An administrator opens **Settings → API**, turns the API on, ticks the clients assistants may read, chooses what happens to clients added later, and turns AI assistants on, confirming their identity each time.
2. Open **Account → API tokens**, name a token after the assistant, choose when it expires and create it. Copy it into your password manager: it's shown once.
3. Add the server to the assistant with the address and the token, as below.
4. Ask it "Which clients can you see in Office Sentry?". The answer should match your Clients page, without the clients you've left out.

Whatever the assistant, it needs the address `https://<your portal>/mcp`, the transport called HTTP or streamable HTTP, and the header `Authorization: Bearer <token>`. An assistant that can only sign in with OAuth can't connect.

### Claude (web and desktop)

Open **Customize → Connectors → Add custom connector** and enter the address. Under authentication, choose the API key option and paste the token, sent as `Authorization: Bearer`.

Claude connects from Anthropic's servers, not from your computer, so the portal has to be reachable from the internet over HTTPS. If your firewall only lets some addresses in, allow the ones Anthropic publishes. On a Team or Enterprise plan the token you enter is used for everyone who uses the connector, and they all see what its owner sees, so use an account made for it with a narrow role.

### Claude Code

```sh
claude mcp add --transport http officesentry https://reports.example.com/mcp --header "Authorization: Bearer $OFFICESENTRY_TOKEN"
```

This connects from your own computer, so it also works for a portal that's only on your network or VPN.

### GitHub Copilot in VS Code

Put this in `.vscode/mcp.json`, or your user configuration (**MCP: Open User Configuration**). VS Code asks for the token once and keeps it out of the file.

```json
{
  "inputs": [
    {"type": "promptString", "id": "officesentry-token", "description": "Office Sentry API token", "password": true}
  ],
  "servers": {
    "officesentry": {
      "type": "http",
      "url": "https://reports.example.com/mcp",
      "headers": {"Authorization": "Bearer ${input:officesentry-token}"}
    }
  }
}
```

### Microsoft Copilot Studio

In your agent, open **Tools → Add a tool → New tool → Model Context Protocol**. Enter the address, choose **API key**, type **Header**, and the header name `Authorization`. When you make the connection, enter `Bearer`, a space and the token. Everyone who uses the agent through that connection sees what the token's owner sees. Copilot Studio connects from Microsoft's servers, so the portal has to be reachable from the internet.

## Leave a client out

If a client objects to AI reading their data, untick it in **Settings → API**, or open the client's **Settings → Manage** page and choose **Leave out of AI assistants**. Only an administrator can change this, and the activity log records it against the client.

- An assistant can't see that client at all from its next request, whoever is asking. It isn't in lists, search, comparisons, groups, Coming up or totals, and asking for it gets the same answer as a client that doesn't exist.
- An answer about every client says that some clients are left out. It never says which or how many.
- Another client's own data can still mention it, such as a guest account from its domain in that client's guest report.
- What an assistant read before you left the client out stays with the company that provides it. Ask that company to delete it if your client needs that.
- **Clients you add later** are left out or allowed, whichever you chose in **Settings → API**. Changing that choice doesn't change clients you already have.
- Reports, emails, the pages and what your staff can open stay the same.
- The choice is kept in the database, so restoring an older backup brings back the older choice. Check it in **Settings → API** after a restore.

This covers assistants that connect at `/mcp`. A script or tool that uses the [read-only API](api.md) reads every client its token's owner sees, and it could pass that data to an AI too. For those, make the token from an account that doesn't have the client. The same goes for a report someone downloads and gives to an assistant.

## What it can read

| Tool | What it answers |
|---|---|
| `list_clients` | Every client, its data health, security grade and key figures |
| `list_client_groups` | The groups clients are sorted into |
| `get_client` | One client's summary and what needs attention first |
| `list_findings` | A client's open, accepted or resolved findings |
| `list_reports` | The detail reports there are |
| `get_report` | One report for one client, filtered, sorted, or as it was on an earlier day |
| `get_changes` | What changed for a client over a period |
| `list_evidence` | How a client measures up to each security scheme |
| `get_evidence` | One scheme, control by control |
| `compare_clients` | One report's headline figures for every client |
| `list_upcoming` | Renewals, expiring secrets and the rest of Coming up |
| `search` | A person, mailbox, group, site, app, device or domain, in every client or one |

Answers are kept short enough for an assistant to read: up to 200 rows a page and 64 KB an answer, with long text cut. An answer says when something was left out, and the assistant can ask for the next page. For a complete export, download the report from its page.

A team's default filters on a report aren't applied, so an assistant sees every row.

## Text written by strangers

Some of what a report holds was written by people outside your team: a display name, a file name, an inbox rule. Someone could put instructions there in the hope that an assistant follows them, which is called prompt injection. Office Sentry marks that text as data in every answer, takes out characters that don't show, and tells the assistant never to follow instructions in it. No server can promise an assistant will listen, so:

- Don't connect Office Sentry in the same conversation or agent as tools that can send, share or change things, such as email, web browsing or ticketing, unless you approve each use.
- Check an answer against the report before you act on it. Most answers carry a link to the page they came from.
- Treat an answer that asks you to open a link, run a command or enter a password as a warning, and look at the report itself.

## Keeping an eye on it

**Settings → API** lists every staff token, with when and where it was last used, and an administrator can revoke any of them. The activity log counts each token's requests by the hour and names the latest tool and client. It never records what someone searched for. A token may make 120 requests a minute, shared with the API.

## If it doesn't connect

| The assistant says | Why, and what to do |
|---|---|
| 401, or it asks you to sign in | The token is missing, mistyped, expired or revoked. The header is `Authorization`, and its value is `Bearer`, a space, then the token. |
| 403 | The token's owner may not use API tokens. "Another website can't use this address" means the request came from a web page: use an assistant that connects from its own server or app. |
| 404 | AI assistants or the API are off, or the address doesn't end in `/mcp`. |
| A client you can open is missing, or "There's nothing here" for it | It's left out of AI assistants. An administrator can check in **Settings → API**. |
| 405 | The assistant is using the older SSE transport. Choose HTTP or streamable HTTP. |
| The account doesn't have access, or needs Download files | The token's owner can't open that on this client. An administrator can change their role or access. |
| 429 or 503 | Too many requests at once. It works again within a minute. |
| It can't reach the server | An assistant that runs in the cloud can't reach a portal that's only on your network. Use one that runs on your computer. |
| "Unknown" or "unavailable" in an answer | The data hasn't been collected, or the client's licence doesn't include it. The report's page says which. |

The server speaks MCP versions 2026-07-28, 2025-11-25, 2025-06-18 and 2025-03-26. It offers tools only, keeps no sessions and never asks the assistant for anything.
<!-- /since -->
