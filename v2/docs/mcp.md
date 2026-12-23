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

<!-- since 2.9.0 -->
### From 2.9: one page that walks you through it

AI assistants have their own page, **Settings → AI assistants**, and each person has **My account → AI assistants**. The steps on the page tick themselves as you go:

1. **Turn AI assistants on and choose the clients they may read.** One form does both, and turns the read-only API on as well if it was off. Nothing is ticked for you, and the page warns you while no client is ticked, because an assistant would connect and find nothing.
2. **Create a connection.** A connection is a token made for one assistant. Choose **For the team** or **Just for me** (see [A connection for the team, or your own](#a-connection-for-the-team-or-your-own)).
3. **Add it to your assistant.** The next page shows the token once, the address, and the steps for Claude, Claude Code, VS Code and Copilot Studio with your own address filled in.
4. **See that it worked.** Ask the assistant "Which clients can you see in Office Sentry?". The page updates by itself when its first request arrives, and says why if it doesn't. See [See that it worked](#see-that-it-worked).

You're asked to confirm it's you once, and that covers the whole setup for the next few minutes. Nobody is given an address or a token while AI assistants are off: the page says to turn them on first.

Tokens you made in 2.8 under **My account → API tokens** keep working for assistants, and show in the list of connections once an assistant has used them.
<!-- /since -->

1. An administrator opens **Settings → API**, turns the API on, ticks the clients assistants may read, chooses what happens to clients added later, and turns AI assistants on. They're asked to confirm it's them, once for the next ten minutes.
2. Open **My account → API tokens**, name a token after the assistant, choose when it expires and create it. Copy it into your password manager: it's shown once.
3. Add the server to the assistant with the address and the token, as below.
4. Ask it "Which clients can you see in Office Sentry?". The answer should match your Clients page, without the clients you've left out.

Whatever the assistant, it needs the address `https://<your portal>/mcp`, the transport called HTTP or streamable HTTP, and the header `Authorization: Bearer <token>`. An assistant that can only sign in with OAuth can't connect.

### Claude (web and desktop)

Open **Customize → Connectors → Add custom connector** and enter the address. Under authentication, choose the API key option and paste the token, sent as `Authorization: Bearer`.

Claude connects from Anthropic's servers, not from your computer, so the portal has to be reachable from the internet over HTTPS. If your firewall only lets some addresses in, allow the ones Anthropic publishes. On a Team or Enterprise plan the token you enter is used for everyone who uses the connector, and they all see what its owner sees, so use an account made for it with a narrow role.

<!-- since 2.9.0 -->
Claude's screens changed after the paragraph above was written. As they are now:

1. Open [claude.ai/customize/connectors](https://claude.ai/customize/connectors) in a browser. The desktop app doesn't show this page in its own menus. On a Team or Enterprise plan an Owner does this once, and it's there for every member.
2. Choose **+ Add**, then **Add custom connector**.
3. Paste the address as the **Server URL** and choose **Continue**.
4. For **Sign-in method**, pick **API key**, and paste the token as the key: the token alone, without the word Bearer.
5. Leave **Send as** on **Authorization: Bearer**.
6. Choose **Add**, then **Connect**.

If Claude says "Couldn't find an MCP server at this URL" or "Couldn't reach Office Sentry. You can check the server URL and verify the server is running", see [If it doesn't connect](#if-it-doesnt-connect).

#### Let Claude reach your portal

Claude on the web, in the desktop app and on a phone connects from Anthropic's servers, never from your computer. If your portal only lets listed addresses in, it has to let Anthropic's in as well, and only as far as `/mcp`. Anthropic publishes the [addresses it connects from](https://platform.claude.com/docs/en/api/ip-addresses).

- **Deployed with this repository's Deploy workflow:** add those ranges, separated by spaces, as the repository variable `ASSISTANT_ALLOWED_IPS` (**Settings → Secrets and variables → Actions → Variables**), then run **Deploy**. Use a secret of the same name instead if the list holds an address of your own that you'd rather keep private. The web server then lets those addresses send `POST /mcp` and nothing else: no sign-in page, no other path, and no cookie. See [the server's own guide](../deploy/public/README.md).
- **Behind your own firewall or reverse proxy:** allow the same ranges to `POST https://<your portal>/mcp` only.

Those addresses are shared by all of Anthropic's customers, so they aren't what keeps a stranger out: the token is. **Settings → AI assistants** shows, under **Who can reach this server**, whether any addresses are listed for assistants. It never shows the addresses.
<!-- /since -->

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

<!-- since 2.9.0 -->
## See that it worked

Ask the assistant: **"Which clients can you see in Office Sentry?"** A good answer names the clients you ticked, with their grade and a few figures, and none that you left out. Then try one client before you ask about all of them: "What needs attention first at Contoso?".

The connection's page in Office Sentry says what the server saw:

| The page says | What it means |
|---|---|
| Connected | The assistant's last request, when and from where. |
| Connected, but it can't read any client yet | No client it was given is ticked for AI assistants, so every answer is empty. An Administrator ticks clients in **Settings → AI assistants**. |
| AI assistants are turned off | Until an Administrator turns them on, an assistant is told there's nothing at the address. |
| A request arrived, but its token wasn't right | Paste the token again. In Claude, the sign-in method is **API key**, sent as **Authorization: Bearer**. Administrators only. |
| A request arrived without a token | An assistant does this once when you add the address, so carry on and give it the token. If it stays like this, the token isn't being sent. Administrators only. |
| Waiting for the assistant's first request | Nothing has reached Office Sentry with this token. The assistant can't reach the server, or the address is wrong. |
| This connection has stopped | The Administrator who made this team connection isn't one any more. Another Administrator replaces its token. |

The first time you ask something broad, the assistant may ask your permission for each tool, several times in a row. It may also be told that Office Sentry is busy if it asks many questions at once: nothing is wrong, and it asks again by itself. Starting with one client avoids both.

If no client may be read, every tool says so in its answer, so the assistant doesn't report "nothing is due" or "no findings" as good news.
<!-- /since -->

<!-- since 2.9.0 -->
## A connection for the team, or your own

| | A connection of your own | A team connection |
|---|---|---|
| Made by | Anyone on your staff who may use API tokens, under **My account → AI assistants** | An Administrator, under **Settings → AI assistants** |
| For | An assistant only you use | One that several people share, such as a connector an organisation's owner adds in Claude for every member, or a Copilot Studio agent |
| It reads | What you can open, as your role and clients are at each request | Only the kinds of report and the clients ticked for it, and nothing else: no settings, no accounts |
| It stops when | Your account is disabled or deleted, you turn it off, or it expires | Its token is turned off or expires, or the Administrator who made it is disabled, deleted or stops being an Administrator |

Use a team connection when more than one person's assistant uses the same token. Everyone who can use it sees the reports and clients ticked for it, whatever their own access in Office Sentry, so tick only what all of them may see. The activity log shows the connection, not which person asked.

- **It reads the least that works.** Nothing is ticked for you. Choose the kinds of report, then either the clients one by one, or **Every client assistants may read**, which follows the list in **Settings → AI assistants**. A client added later is only read by a connection that follows that list.
- **The per-client choice always wins.** A client left out of AI assistants can't be read by any connection, and isn't offered when you make one.
- **Letting it read more asks you to confirm it's you**, is recorded in the activity log and raises a security alert. Letting it read less doesn't ask.
- **Replace its token** if the token may have leaked or the person who made it has left. The old token stops at once and the new one reads the same reports and clients.
- **Its token only works for assistants.** It's refused by the [read-only API](api.md), as is a token made for an assistant under **My account → AI assistants**.
- **Restoring a backup turns every team connection off.** A backup may hold one that was turned off since, or that read more than it was later left with. Make it again after a restore.

**Settings → AI assistants** lists every connection anyone has made, who made it, what it reads, and when and from where it was last used. An Administrator can turn any of them off there, and it stops at once.
<!-- /since -->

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

<!-- since 2.9.0 -->
From 2.9 `get_report` answers with the report's figures, notes and footnote and the first 10 rows of each table, with how many rows each has, and the assistant asks for a table by number to read more of it. Each table comes with the sentence that explains it on the page. A filter that matches nothing is answered with the values that column does have, a report key that doesn't exist says so, and `compare_clients` names each figure by the label the page uses.
<!-- /since -->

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
| "Couldn't find an MCP server at this URL" (Claude) | AI assistants are turned off, which is the usual reason. Turn them on in **Settings → AI assistants** first. Otherwise the address doesn't end in `/mcp`, or Claude can't reach your portal. | <!-- since 2.9.0 -->
| "Couldn't reach Office Sentry. You can check the server URL and verify the server is running" (Claude) | The same: check the switch first. Then check that the portal lets Anthropic's addresses reach `/mcp` ([Let Claude reach your portal](#let-claude-reach-your-portal)). | <!-- since 2.9.0 -->
| It connects, but every answer is empty or says it can't read any client | No client is ticked for AI assistants, or none was given to this connection. An Administrator ticks them in **Settings → AI assistants**. | <!-- since 2.9.0 -->
| "Office Sentry is answering other questions right now" | The assistant asked many questions at once. Nothing is wrong, and it asks again in a few seconds. | <!-- since 2.9.0 -->
| A team connection shows **Stopped** | The Administrator who made it was disabled, deleted or is no longer an Administrator. Another Administrator opens it and chooses **Replace token**. | <!-- since 2.9.0 -->
| A client you can open is missing, or "There's nothing here" for it | It's left out of AI assistants. An administrator can check in **Settings → API**. |
| 405 | The assistant is using the older SSE transport. Choose HTTP or streamable HTTP. |
| The account doesn't have access, or needs Download files | The token's owner can't open that on this client. An administrator can change their role or access. |
| 429 or 503 | Too many requests at once. It works again within a minute. |
| It can't reach the server | An assistant that runs in the cloud can't reach a portal that's only on your network. Use one that runs on your computer. |
| "Unknown" or "unavailable" in an answer | The data hasn't been collected, or the client's licence doesn't include it. The report's page says which. |

The server speaks MCP versions 2026-07-28, 2025-11-25, 2025-06-18 and 2025-03-26. It offers tools only, keeps no sessions and never asks the assistant for anything.
